"""Qt presentation and idle scheduling for Component Updates."""
from __future__ import annotations
from .paths import project_root as _yaver_root

from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading

from PySide6.QtCore import QObject, Property, QTimer, Qt, Signal, Slot


def detect_codex_install_method(codex_bin: Path | None = None) -> dict[str, str]:
    """Auto-detect how Codex CLI is installed without touching accounts/auth/config."""
    resolved = codex_bin
    if resolved is None:
        found = shutil.which("codex")
        resolved = Path(found) if found else None
    if resolved is None or not resolved.exists():
        return {"method": "missing", "binary": "", "current_link": "", "prev_target": "", "label_tr": "Kurulu değil"}

    # Check standalone layout: ~/.local/bin/codex -> ~/.codex/packages/standalone/current/bin/codex
    try:
        link_chain = resolved
        if link_chain.is_symlink():
            first_target = Path(os.readlink(link_chain))
            if not first_target.is_absolute():
                first_target = (link_chain.parent / first_target)
            for parent in (first_target, *first_target.parents):
                if parent.name == "current" and parent.is_symlink() and (parent.parent / "releases").is_dir():
                    return {
                        "method": "standalone_codex",
                        "binary": str(resolved),
                        "current_link": str(parent),
                        "prev_target": os.readlink(parent),
                        "label_tr": "Codex bağımsız kurulumu (`codex update` + sembolik bağlantı yedeği)",
                    }
    except OSError:
        pass

    real = str(resolved.resolve())
    if "node_modules" in real or "/npm/" in real:
        return {
            "method": "npm_global",
            "binary": str(resolved),
            "current_link": "",
            "prev_target": "",
            "label_tr": "npm genel paketi (`npm install -g @openai/codex@latest`)",
        }
    if real.startswith("/usr/bin/"):
        return {
            "method": "pacman",
            "binary": str(resolved),
            "current_link": "",
            "prev_target": "",
            "label_tr": "Sistem paketi (pacman · tam sistem güncellemesiyle güncellenir)",
        }
    return {
        "method": "external",
        "binary": str(resolved),
        "current_link": "",
        "prev_target": "",
        "label_tr": "Haricî kurulum (`codex update`)",
    }

from .computer_use import INSTALL
from .component_updates import (PERFORMANCE_METHOD, ComponentUpdates, component_state_lock,
                                important_updates, inventory, utc, version_key, visible_rows)
from .plain_turkish import humanize_error
from .playwright_updates import ROOT as PLAYWRIGHT_ROOT, VERSION_RE, PlaywrightUpdates, _version_key


def computer_use_candidate_ready(row) -> bool:
    """A signed newer Computer Use build is a candidate only against a VERIFIED installed version: an unknown
    installed version (missing selector, isolated profile) must never trigger comparison or automatic install."""
    from .computer_use import DIGESTS
    tag = row.get("available")
    installed = version_key(row.get("installed"))
    return bool(installed and tag in DIGESTS and row.get("digest") == DIGESTS[tag] and not row.get("stale")
                and version_key(tag) > installed)


def component_failure_message(exc: BaseException) -> str:
    """Short Turkish outcome for the screen; raw errno/paths go to the event log only."""
    if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError):
        return f"İşlem tamamlanamadı: {exc}"  # Our own validation messages are already user-facing Turkish.
    if isinstance(exc, FileNotFoundError):
        reason = "gerekli bir dosya bulunamadı"
    elif isinstance(exc, PermissionError):
        reason = "dosya izinleri işleme izin vermedi"
    elif isinstance(exc, TimeoutError):
        reason = "işlem zaman aşımına uğradı"
    elif isinstance(exc, BlockingIOError):
        reason = "başka bir işlem sürüyor; daha sonra yeniden denenecek"
    else:
        reason = "beklenmeyen bir sistem hatası oluştu"
    return f"İşlem tamamlanamadı: {reason}. Önceki sürüm korundu; ayrıntı İşlem Kayıtlarında."


class ComponentUpdateBridge(QObject):
    changed = Signal()
    _completed = Signal(str)

    def __init__(self, profile, *, alternate, idle, preferences, log, parent=None):
        super().__init__(parent)
        isolated = profile / "managed-components"
        self._allowed = not alternate or (isolated.is_dir() and not isolated.is_symlink())
        test_py = None
        if alternate and self._allowed and os.environ.get("YAVER_COMPONENT_PYTHON"):
            cand_py = Path(os.environ["YAVER_COMPONENT_PYTHON"])
            if cand_py.is_file():
                test_py = cand_py
        self._browser_updates = PlaywrightUpdates(isolated / "playwright" if alternate and self._allowed else PLAYWRIGHT_ROOT)
        self._service = ComponentUpdates(
            profile,
            root=isolated if alternate and self._allowed else INSTALL,
            idle=idle,
            playwright_root=self._browser_updates.root,
            python_exe=test_py,
        )
        self._idle = idle
        self._preferences = preferences
        self._log = log
        self._busy = False
        self._closed = False
        self._message = ""
        self._attempt = ()
        self._browser_attempt = ()
        self._venv_attempt = ()
        self._verified_start = not bool(self._service.state["history"])
        self._verified_browser_start = False
        self._changing = False
        self._loaded_backups = False
        self._synced_runtime = False
        self._browser_backup = {}
        self._venv_backups = []
        self._restart_required: list[str] = []
        self._progress_text = ""
        self._progress_items: list[dict[str, str]] = []
        self._progress_signal_connected = False
        self._completed.connect(self._finish, Qt.ConnectionType.QueuedConnection)
        self._auto_tick_timer = QTimer(self)
        self._auto_tick_timer.setSingleShot(True)
        self._auto_tick_timer.timeout.connect(self.tick)
        if self._allowed and self._service.policies.get("automatic"):
            self._auto_tick_timer.start(4000)

    @Property(bool, notify=changed)
    def busy(self):
        return self._busy

    @Property(bool, notify=changed)
    def changing(self):
        return self._changing

    @Property(str, notify=changed)
    def message(self):
        return self._message

    @Property("QVariantList", notify=changed)
    def rows(self):
        return self._service.state["rows"]

    @Property("QVariantList", notify=changed)
    def visibleRows(self):
        return visible_rows(self._service.state["rows"])

    @Property("QVariantList", notify=changed)
    def history(self):
        return self._service.state["history"]

    @Property("QVariantList", notify=changed)
    def backups(self):
        return self._service.state.get("backups", [])

    @Property("QVariantMap", notify=changed)
    def browserBackup(self):
        return self._browser_backup

    @Property("QVariantList", notify=changed)
    def venvBackups(self):
        return self._venv_backups

    @Property("QVariantList", notify=changed)
    def restartRequiredComponents(self):
        return list(self._restart_required)

    @Property("QVariantMap", notify=changed)
    def policies(self):
        return self._service.policies

    @Property(bool, constant=True)
    def managedActions(self):
        return self._allowed

    @Property(bool, notify=changed)
    def candidateReady(self):
        return self._allowed and computer_use_candidate_ready(self._service._row())

    @Property(bool, notify=changed)
    def firstInstallReady(self):
        return self._allowed and self._service.first_install_available()

    @Slot()
    def installFirst(self):
        if self.firstInstallReady and self._idle():
            self._run("Masaüstü denetimi indiriliyor ve doğrulanıyor…", self._install_first, changing=True)

    def _install_first(self):
        return f"Masaüstü denetimi {self._service.install_first()} kuruldu ve doğrulandı."

    @Property(str, notify=changed)
    def browserUpdateReason(self):
        row = self._browser_row()
        if not row.get("available") or self.browserCandidateReady:
            return ""
        if row.get("stale"):
            return "Tarayıcı sürümlerini yeniden kontrol edin."
        if not self._allowed:
            return "Bu profil yalnızca sürümleri kontrol edebilir."
        available = self._browser_target()
        if not available:
            return "Yayımlanan sürüm kararlı bir Playwright sürümü olarak doğrulanamadı; kurulum önerilmiyor."
        return "Kurulu Playwright sürümü yayımlanan sürümle aynı veya daha yeni."

    def _browser_row(self):
        return next((row for row in self.rows if row["id"] == "playwright"), {})

    def _browser_target(self):
        """Stable published version newer than the active one, or ''. No version is hard-coded."""
        row = self._browser_row()
        available = str(row.get("available", "")).removeprefix("v")
        installed = str(row.get("installed", ""))
        if not (VERSION_RE.fullmatch(available) and VERSION_RE.fullmatch(installed)):
            return ""
        return available if _version_key(available) > _version_key(installed) else ""

    def _browser_base(self):
        try:
            return self._browser_updates.base_version()
        except (OSError, ValueError, ImportError):
            return ""

    @Property(str, notify=changed)
    def browserPairNote(self):
        """Plain note shown next to the button when the release also needs a new Chromium revision."""
        chromium = next((r for r in self.rows if r["id"] == "chromium"), {})
        current, target = chromium.get("installed"), chromium.get("available")
        if self._browser_target() and current and target and current != target and not chromium.get("stale"):
            return (f"Bu sürüm yeni Chromium gerektiriyor ({current} → {target}); ikisi birlikte indirilir, "
                    "denetlenir ve gerekirse birlikte geri alınır. Mevcut tarayıcı klasörü silinmez.")
        return ""

    @Property(bool, notify=changed)
    def browserCandidateReady(self):
        row = self._browser_row()
        return bool(self._allowed and not row.get("stale") and self._browser_target())

    @Property(bool, notify=changed)
    def browserCanRestore(self):
        installed = self._browser_row().get("installed")
        base = self._browser_base()
        return bool(self._allowed and installed and base and installed != base
                    and (self._browser_updates.root / "backup-manifest.json").is_file())

    @Property(str, notify=changed)
    def progressText(self):
        return self._progress_text

    @Property("QVariantList", notify=changed)
    def progressItems(self):
        return list(self._progress_items)

    def _codex_row(self):
        return next((row for row in self.rows if row.get("id") == "codex"), {})

    @Property(bool, notify=changed)
    def codexCandidateReady(self):
        if not self._allowed:
            return False
        row = self._codex_row()
        if not row or row.get("stale"):
            return False
        inst = version_key(row.get("installed"))
        avail = version_key(row.get("available"))
        if not (inst and avail and avail > inst):
            return False
        info = detect_codex_install_method()
        return info["method"] in ("standalone_codex", "npm_global", "external")

    @Property(str, notify=changed)
    def codexInstallMethodLabel(self):
        return detect_codex_install_method().get("label_tr", "")

    def set_app_update_manager(self, manager) -> None:
        self._service.app_update_manager = manager

    @Property("QVariantMap", notify=changed)
    def gpgKeyHealth(self):
        row = next((r for r in self.rows if r.get("id") == "yaver-helpers"), None)
        if row and isinstance(row.get("gpg_health"), dict):
            return dict(row["gpg_health"])
        return {}

    @Property(int, notify=changed)
    def eligibleCentralUpdateCount(self):
        if not self._allowed:
            return 0
        from .central_update_providers import CENTRAL_COMPONENT_IDS
        return sum(
            1 for r in self.rows
            if r.get("id") in CENTRAL_COMPONENT_IDS and bool(r.get("updatable"))
        )

    @Property(int, notify=changed)
    def eligibleVenvUpdateCount(self):
        if not self._allowed:
            return 0
        return sum(
            1 for r in self.rows
            if r.get("venv_managed") and (r.get("compatibility") or {}).get("eligible")
        )

    @Property(int, notify=changed)
    def totalUpdatableCount(self):
        if not self._allowed:
            return 0
        return (
            int(self.eligibleCentralUpdateCount)
            + (1 if self.candidateReady else 0)
            + (1 if self.browserCandidateReady else 0)
            + (1 if self.codexCandidateReady else 0)
            + int(self.eligibleVenvUpdateCount)
        )

    def _component_label(self, component_id: str) -> str:
        row = next((r for r in self.rows if r.get("id") == component_id), None)
        return str((row or {}).get("label") or component_id)

    def _update_central_one(self, component_id: str) -> str:
        from .central_update_providers import (
            update_guardian_feeds_atomic,
            update_muhafiz_erisim_service,
            update_yaver_helpers_signed,
        )
        lbl = self._component_label(component_id)
        row = next((r for r in self.rows if r.get("id") == component_id), {})
        old_v = str(row.get("installed") or "")
        try:
            if component_id == "yaver-app":
                mgr = self._service.app_update_manager
                if mgr is None:
                    raise ValueError("Ana uygulama güncelleme yöneticisi hazır değil.")
                info = mgr.check_for_updates(allow_network=True)
                if not (info.update_available and info.signature_verified):
                    raise ValueError("Yayımlanmış ve imzası doğrulanmış yeni bir Yaver sürümü bulunamadı.")
                res = mgr.download_and_apply_update(info)
                if not res.ok:
                    raise ValueError(res.error or res.message_tr or "Uygulama güncellenemedi; önceki sürüm korundu.")
                self._note_restart("Yaver Linux", bool(res.restart_required))
                msg = res.message_tr or f"Yaver Linux güncellendi ({res.old_version} → {res.new_version})."
                new_v = res.new_version or info.available_version
            elif component_id == "yaver-helpers":
                msg = update_yaver_helpers_signed()
                new_v = str(row.get("available") or "")
            elif component_id == "yaver-muhafiz-erisim":
                repo_root = _yaver_root()
                msg = update_muhafiz_erisim_service(repo_root, self._service.profile)
                new_v = "v1"
            elif component_id == "guardian-feeds":
                msg = update_guardian_feeds_atomic(self._service.profile)
                new_v = "güncel"
            else:
                raise ValueError(f"Desteklenmeyen merkezi bileşen: {component_id}")
        except Exception as exc:
            self._service._record(component=lbl, old=old_v, new=str(row.get("available") or ""), outcome="Güncelleme başarısız", error=str(exc))
            self._service.refresh_installed_state(save=True)
            raise
        self._service._record(component=lbl, old=old_v, new=new_v, outcome="Güncellendi ve doğrulandı")
        self._service.refresh_installed_state(save=True)
        return msg

    @Slot(str)
    def updateComponent(self, component_id):
        if not self._allowed:
            return
        if not self._idle():
            self._message = "Aktif bir görev sürerken bileşen güncellemesi başlatılmaz."
            self.changed.emit()
            return
        cid = str(component_id)
        lbl = self._component_label(cid)
        from .central_update_providers import CENTRAL_COMPONENT_IDS
        if cid in CENTRAL_COMPONENT_IDS:
            self._run(
                f"{lbl} doğrulanıyor ve güncelleniyor…",
                lambda: self._update_central_one(cid),
                changing=True,
            )
            return
        self._run(
            f"{lbl} yedekleniyor, doğrulanıyor ve güncelleniyor…",
            lambda: self._update_venv_one(cid),
            changing=True,
        )

    def _note_restart(self, label: str, required: bool) -> None:
        if required and label and label not in self._restart_required:
            self._restart_required.append(label)

    def _update_venv_one(self, component_id):
        lbl = self._component_label(str(component_id))
        res = self._service.update_venv_component(component_id, automatic=False)
        self._note_restart(lbl, bool(res.get("restart_required")))
        suffix = " Etkinleşmesi için Yaver'i yeniden başlatın." if res.get("restart_required") else ""
        return f"{lbl} güncellendi ve doğrulandı ({res['old']} → {res['new']}).{suffix}"

    @Slot(str)
    def rollbackComponent(self, component_id):
        if not self._allowed:
            return
        if not self._idle():
            self._message = "Aktif bir görev sürerken geri alma başlatılmaz."
            self.changed.emit()
            return
        cid = str(component_id)
        lbl = self._component_label(cid)
        if cid == "yaver-app":
            def _rb_app():
                mgr = self._service.app_update_manager
                if mgr is None or not mgr.has_rollback_backup():
                    raise ValueError("Yaver Linux için geri alma yedeği bulunamadı.")
                res = mgr.rollback_last_update()
                if not res.ok:
                    raise ValueError(res.error or res.message_tr or "Geri alma başarısız oldu.")
                self._note_restart("Yaver Linux", bool(res.restart_required))
                self._service._record(component="Yaver Linux", old=res.old_version, new=res.new_version, outcome="Geri alındı")
                self._service.refresh_installed_state(save=True)
                return res.message_tr or "Yaver Linux önceki sürüme geri alındı."
            self._run(f"{lbl} önceki sürüme geri döndürülüyor…", _rb_app, changing=True)
            return
        self._run(
            f"{lbl} önceki yedeğe geri döndürülüyor…",
            lambda: self._rollback_venv_one(cid),
            changing=True,
        )

    def _rollback_venv_one(self, component_id):
        lbl = self._component_label(str(component_id))
        res = self._service.rollback_venv_component(component_id)
        restored = res["restored"].get(component_id) or next(iter(res["restored"].values()), "")
        self._note_restart(lbl, bool(res.get("restart_required")))
        suffix = " Değişikliğin etkinleşmesi için Yaver'i yeniden başlatın." if res.get("restart_required") else ""
        return f"{lbl} önceki sürüme ({restored}) geri yüklendi ve doğrulandı.{suffix}"

    def _set_progress(self, text: str, items: list[dict[str, str]] | None = None) -> None:
        self._progress_text = str(text or "")
        if items is not None:
            self._progress_items = [dict(it) for it in items]
        self._message = self._progress_text or self._message
        QTimer.singleShot(0, self.changed.emit)

    @staticmethod
    def _verify_codex_runtime(codex_bin: str) -> str:
        """Real zero-quota runtime verification: --version and app-server --help must succeed."""
        v_proc = subprocess.run([codex_bin, "--version"], capture_output=True, text=True, timeout=15)
        if v_proc.returncode != 0:
            raise ValueError("Codex CLI sürüm doğrulaması başarısız oldu.")
        m = re.search(r"(\d+\.\d+\.\d+)", v_proc.stdout + " " + v_proc.stderr)
        if not m:
            raise ValueError("Codex CLI geçerli sürüm bildirmedi.")
        srv_proc = subprocess.run([codex_bin, "app-server", "--help"], capture_output=True, text=True, timeout=15)
        if srv_proc.returncode != 0:
            raise ValueError("Codex CLI app-server çalışma testi başarısız oldu.")
        return m.group(1)

    def _rollback_codex_symlink(self, current_link: str, prev_target: str, codex_bin: str) -> bool:
        if not current_link or not prev_target or not Path(prev_target).exists():
            return False
        tmp_link = Path(f"{current_link}.rollback-{os.getpid()}")
        try:
            if tmp_link.exists() or tmp_link.is_symlink():
                tmp_link.unlink()
            os.symlink(prev_target, tmp_link)
            os.replace(tmp_link, current_link)
            self._verify_codex_runtime(codex_bin)
            return True
        except Exception:
            if tmp_link.is_symlink():
                try:
                    tmp_link.unlink()
                except OSError:
                    pass
            return False

    def _update_codex_and_verify(self) -> str:
        info = detect_codex_install_method()
        method = info["method"]
        codex_bin = info["binary"]
        if method not in ("standalone_codex", "npm_global", "external") or not codex_bin:
            raise ValueError("Codex CLI bu kurulum yöntemiyle otomatik güncellenemiyor.")
        row = self._codex_row()
        old_ver = self._verify_codex_runtime(codex_bin)
        current_link = info.get("current_link", "")
        prev_target = info.get("prev_target", "")
        cmd = ["npm", "install", "-g", "@openai/codex@latest"] if method == "npm_global" else [codex_bin, "update"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            if proc.returncode != 0:
                raise ValueError("Codex CLI güncelleme komutu başarısız oldu.")
            new_ver = self._verify_codex_runtime(codex_bin)
            if version_key(new_ver) < version_key(old_ver):
                raise ValueError(f"Sürüm düşürme algılandı ({old_ver} → {new_ver}).")
        except Exception as exc:
            rolled = self._rollback_codex_symlink(current_link, prev_target, codex_bin)
            self._service._record(
                component="Codex CLI",
                old=old_ver,
                new=str(row.get("available") or ""),
                outcome="Geri alındı" if rolled else "Güncelleme başarısız",
                error=str(exc),
            )
            raise ValueError(
                f"Codex CLI güncellenemedi; önceki sürüm ({old_ver}) geri yüklendi."
                if rolled
                else f"Codex CLI güncellenemedi ({exc})."
            )
        if row:
            row.update(
                installed=new_ver,
                status="Kurulum doğrulandı" if version_key(new_ver) >= version_key(row.get("available")) else "Yeni sürüm var",
                stale=False,
            )
        self._service._record(component="Codex CLI", old=old_ver, new=new_ver, outcome="Güncellendi ve doğrulandı")
        self._service.save()
        return f"Codex CLI güncellendi ve doğrulandı ({old_ver} → {new_ver})."

    @Slot()
    def updateCodex(self):
        if not self._allowed:
            return
        if not self._idle():
            self._message = "Aktif bir görev sürerken bileşen güncellemesi başlatılmaz."
            self.changed.emit()
            return
        if self.codexCandidateReady:
            self._run("Codex CLI yedekleniyor, güncelleniyor ve doğrulanıyor…", self._update_codex_and_verify, changing=True)

    @Slot()
    def updateAllAndVerify(self):
        """Update and verify all pending supported components (Computer Use, Playwright/Chromium, Codex CLI, venv)."""
        if not self._allowed:
            return
        if not self._idle():
            self._message = "Aktif bir görev sürerken bileşen güncellemesi başlatılmaz."
            self.changed.emit()
            return
        if self.totalUpdatableCount <= 0:
            self._message = "Güncellenecek uyumlu bileşen bulunamadı."
            self.changed.emit()
            return
        self._run(
            "Desteklenen bileşenler yedeklenip sırayla güncelleniyor ve doğrulanıyor…",
            self._update_all_and_verify_worker,
            changing=True,
        )

    def _update_all_and_verify_worker(self) -> str:
        from .central_update_providers import CENTRAL_COMPONENT_IDS
        plan: list[tuple[str, str]] = []
        # Safe order: security feeds -> access monitor -> signed helpers -> external tools -> venv -> main app last
        central_order = ("guardian-feeds", "yaver-muhafiz-erisim", "yaver-helpers", "yaver-app")
        rows_by_id = {r.get("id"): r for r in self.rows}
        for cid in ("guardian-feeds", "yaver-muhafiz-erisim", "yaver-helpers"):
            r = rows_by_id.get(cid)
            if r and r.get("updatable"):
                plan.append((cid, str(r.get("label") or cid)))
        if self.candidateReady:
            plan.append(("computer-use", "Computer Use Linux"))
        if self.browserCandidateReady:
            plan.append(("playwright", "Playwright / Chromium"))
        if self.codexCandidateReady:
            plan.append(("codex", "Codex CLI"))
        if self.eligibleVenvUpdateCount > 0:
            plan.append(("venv", f"Python ortamı paketleri ({self.eligibleVenvUpdateCount})"))
        app_row = rows_by_id.get("yaver-app")
        if app_row and app_row.get("updatable"):
            plan.append(("yaver-app", str(app_row.get("label") or "Yaver Linux")))

        items = [{"id": cid, "label": lbl, "state": "pending", "detail": "Bekliyor"} for cid, lbl in plan]
        self._set_progress(f"0/{len(plan)} bileşen hazırlanıyor…", items)

        updated: list[str] = []
        failed: list[str] = []
        for idx, (cid, lbl) in enumerate(plan):
            if not self._idle():
                items[idx].update(state="skipped", detail="Aktif görev nedeniyle ertelendi")
                self._set_progress("Aktif görev başladığı için kalan bileşenler ertelendi.", items)
                break
            items[idx].update(state="running", detail="Güncelleniyor ve doğrulanıyor…")
            self._set_progress(f"{idx + 1}/{len(plan)} · {lbl} güncelleniyor ve doğrulanıyor…", items)
            try:
                if cid in CENTRAL_COMPONENT_IDS:
                    msg = self._update_central_one(cid)
                elif cid == "computer-use":
                    msg = self._install(automatic=False, accept_tradeoff=False)
                elif cid == "playwright":
                    msg = self._switch_browser(False, automatic=False, accept_tradeoff=False)
                elif cid == "codex":
                    msg = self._update_codex_and_verify()
                else:
                    msg = self._update_venv_bulk()
                items[idx].update(state="ok", detail=msg[:120])
                updated.append(lbl)
            except Exception as exc:
                items[idx].update(state="failed", detail=str(exc)[:140])
                failed.append(f"{lbl}: {exc}")
            self._set_progress(f"{idx + 1}/{len(plan)} tamamlandı · {lbl}", items)

        self._service.save()
        if failed and not updated:
            raise ValueError(" | ".join(failed)[:220])
        restart_note = " Bazı bileşenler için Yaver'i yeniden başlatın." if self._restart_required else ""
        if failed:
            return f"{len(updated)} bileşen güncellenip doğrulandı, {len(failed)} bileşen önceki sürümde korundu.{restart_note}"
        return f"Tüm desteklenen bileşenler ({len(updated)}/{len(plan)}) güncellendi ve doğrulandı.{restart_note}"

    @Slot()
    def updateAllEligible(self):
        if self._allowed and self._idle() and self.eligibleVenvUpdateCount > 0:
            self._run(
                "Uyumlu bileşenler yedeklenip toplu güncelleniyor…",
                self._update_venv_bulk,
                changing=True,
            )

    def _update_venv_bulk(self):
        res = self._service.update_eligible_venv_components(automatic=False)
        for item in res["updated"]:
            row = next((r for r in self._service.state["rows"] if r.get("id") == item["id"]), {})
            self._note_restart(item["id"], bool(row.get("restart_required")))
        u, f = len(res["updated"]), len(res["failed"])
        if f and not u:
            raise ValueError(f"{f} bileşen güncellenemedi; önceki sürümler korundu.")
        restart_note = " Bazı bileşenler için yeniden başlatma gerekir." if self._restart_required else ""
        if f:
            return f"Toplu güncelleme: {u} bileşen güncellendi, {f} bileşende önceki sürüm korundu.{restart_note}"
        return f"Toplu güncelleme tamamlandı: {u} bileşen güncellendi ve doğrulandı.{restart_note}"

    def close(self):
        self._closed = True
        self._auto_tick_timer.stop()

    @Slot(str, bool)
    def setPolicy(self, name, value):
        if not self._busy:
            self._set_policy(name, value)

    @Slot(int)
    def setRetention(self, number):
        if not self._busy:
            self._set_policy("retention", max(1, min(12, number)))

    def _set_policy(self, name, value):
        try:
            with component_state_lock(self._service.profile):
                backups = self._service.state.get("backups", [])
                self._service.reload()
                self._service.set_policy(name, value)
                self._service.state["backups"] = backups
            self._attempt = ()
            self._browser_attempt = ()
            self._venv_attempt = ()
        except OSError as exc:
            self._message = f"Tercih kaydedilemedi. {humanize_error(exc, fallback='Dosya erişim hatası oluştu.')}"
        self.changed.emit()
        if name == "automatic" and value and self._allowed and not self._closed:
            self._auto_tick_timer.start(250)

    @Slot()
    def populate(self):
        self._run("Kurulu sürümler çalışma ortamından okunuyor…", self._refresh_installed)

    def _refresh_installed(self):
        self._service.refresh_installed_state(self._preferences(), save=True)
        self._synced_runtime = True
        return "Kurulu bileşen sürümleri çalışma ortamından doğrulandı."

    def _inventory(self):
        self._service.refresh_installed_state(self._preferences(), save=True)
        self._synced_runtime = True
        return "Kurulu bileşenler okundu."

    @Slot()
    def check(self):
        self._run("Resmî sürüm kaynakları kontrol ediliyor…", self._check)

    def _check(self):
        service = self._service
        previous = {row["id"]: row.get("available") for row in service.state["rows"]}
        rows = service.check(self._preferences())
        self._refresh_browser_version()
        service.save()
        important = important_updates(rows, previous)
        if important and service.policies["notifications"] and self._preferences().get("desktopNotifications", True):
            from .agent.automation import send_kde_notification
            send_kde_notification(
                "Bileşen güncellemeleri",
                f"{len(important)} bileşen için yeni sürüm hazır.\nAyrıntılar Bileşen Güncellemelerinde.",
                category="jarvis.updates",
                route_page="settings",
                detail_id="updates",
            )
        misses = sum(bool(row.get("stale")) for row in rows)
        return f"Kaynak kontrolü tamamlandı. {misses} kaynağın sürümü doğrulanamadı." if misses else "Kaynak kontrolü tamamlandı."

    @Slot()
    def compare(self):
        if self._allowed:
            self._run("Eski ve yeni sürüm karşılaştırılıyor…", self._compare)

    def _compare(self):
        self._service.compare()
        return "Eski ve yeni sürüm karşılaştırması tamamlandı."

    def _refresh_browser_version(self):
        from .playwright_updates import read_active
        row = self._browser_row()
        if row and self._browser_updates.marker.is_file():
            try:
                _, version = read_active(self._browser_updates.root)
                if row["installed"] != version:
                    row.update(installed=version, owner="Yaver sürüm alanı",
                               status="Etkin Playwright sürümü doğrulandı")
            except (OSError, ValueError):
                row["status"] = "Etkin Playwright dosyaları doğrulanamadı"

    @Slot()
    def compareBrowser(self):
        if self.browserCandidateReady and self._idle():
            self._run("Playwright sürümleri yalıtılmış tarayıcıda karşılaştırılıyor…", self._compare_browser)

    def _compare_browser(self):
        report = self._browser_updates.compare(idle=self._idle)
        self._browser_row()["browserComparison"] = report
        self._service.note_verified_browser_revision(utc())
        self._service.save()
        return "Tarayıcı uyumluluk, Türkçe karakter ve güvenlik denetimlerini geçti."

    @Slot(bool)
    @Slot(bool, bool)
    def switchBrowser(self, restore, accept_tradeoff=False):
        if (self.browserCanRestore if restore else self.browserCandidateReady) and self._idle():
            self._run("Playwright sürümü doğrulanıyor…",
                      lambda: self._switch_browser(restore, accept_tradeoff=accept_tradeoff), changing=True)

    def _browser_manual_approval_required(self, row):
        return row.get("prerelease") or any(
            note.startswith(("Güvenlik", "Kritik", "Geriye uyumsuz", "Uyumluluk"))
            for note in row.get("highlights", []))

    def _switch_browser(self, restore, *, automatic=False, accept_tradeoff=False):
        row = self._browser_row()
        if automatic and (not self._service.policies["automatic"] or not self.browserCandidateReady
                          or self._browser_manual_approval_required(row)):
            raise ValueError("Playwright otomatik kurulumu için uygun aday yok veya açık onay gerekiyor.")
        old = row.get("installed")
        target = self._browser_base() if restore else self._browser_target()
        try:
            if not restore:
                self._compare_browser()
            result = self._browser_updates.switch(restore=restore, idle=self._idle, highlights=row.get("highlights", []),
                                                  accept_tradeoff=accept_tradeoff and not automatic)
        except (OSError, ValueError) as exc:
            self._service._record(component="Playwright", old=old, new=target,
                                  outcome="Geri dönüş / kurulum tamamlanamadı", error=str(exc))
            raise
        row.update(installed=result["new"], owner="Yaver sürüm alanı",
                   status="Etkin Playwright sürümü doğrulandı")
        self._service._record(component="Playwright", old=old, new=result["new"],
                              outcome="Geri dönüldü" if restore else "Güncellendi")
        return "Playwright önceki sürüme döndü ve doğrulandı." if restore else "Playwright güncellendi ve doğrulandı."

    @Slot()
    @Slot(bool)
    def install(self, accept_tradeoff=False):
        if self._allowed and self._idle():
            self._run("Yedek hazırlanıyor ve aday sürüm doğrulanıyor…",
                      lambda: self._install(accept_tradeoff=accept_tradeoff), changing=True)

    def _install(self, automatic=False, accept_tradeoff=False):
        self._service.install(automatic=automatic, accept_tradeoff=accept_tradeoff)
        return "Yeni sürüm etkinleştirildi ve doğrulandı."

    @Slot()
    def restore(self):
        if self._allowed and self._idle():
            self._run("Önceki sürüm geri yükleniyor…", self._restore, changing=True)

    def _restore(self):
        self._service.restore()
        return "Önceki sürüm geri yüklendi ve doğrulandı."

    @Slot()
    def prune(self):
        if self._allowed:
            self._run("Yedek saklama politikası uygulanıyor…", self._prune)

    def _prune(self):
        self._service.prune()
        return "Yedek saklama politikası uygulandı."

    @Slot()
    def tick(self):
        if self._closed or self._busy:
            return
        service = self._service
        if self._allowed and self._browser_updates.journal.is_file():
            if self._idle():
                self._run("Yarım kalan Playwright güncellemesi denetleniyor…",
                          self._recover_browser, changing=True)
            return
        if self._allowed and service.journal.is_file():
            if self._idle():
                self._run("Yarım kalan güncelleme denetleniyor…", self._recover, changing=True)
            return
        if self._allowed and not self._verified_browser_start and self._browser_updates.marker.is_file() and self._idle():
            self._verified_browser_start = True
            self._run("Etkin Playwright sürümü doğrulanıyor…", self._verify_browser, changing=True)
            return
        if self._allowed and not self._verified_start and self._idle():
            self._verified_start = True
            self._run("Son kurulan sürüm doğrulanıyor…", service.verify_installed_update, changing=True)
            return
        if not self._synced_runtime and self.rows:
            self._run("Kurulu bileşen sürümleri doğrulanıyor…", self._refresh_installed)
            return
        day = datetime.now().date().isoformat()
        if service.policies["discovery"] and service.state.get("day") != day:
            self._run("Günlük resmî sürüm kaynakları denetleniyor…", self._check_daily)
            return
        if not self._allowed or not self._idle():
            return
        row = service._row()
        policy = service.policies
        attempt = (day, row.get("installed"), row.get("available"), policy["comparison"], policy["automatic"])
        if (self.candidateReady and attempt != self._attempt
                and (policy["automatic"] or (policy["comparison"]
                     and (row.get("comparison") or {}).get("method") != PERFORMANCE_METHOD))):
            self._attempt = attempt
            if policy["automatic"]:
                self._run("Doğrulanmış adayın otomatik kurulumu…",
                          lambda: self._install(automatic=True), changing=True)
            else:
                self.compare()
            return
        if self.browserCandidateReady:
            row = self._browser_row()
            attempt = (day, row.get("installed"), row.get("available"), policy["comparison"], policy["automatic"])
            if attempt != self._browser_attempt:
                self._browser_attempt = attempt
                if policy["automatic"] and not self._browser_manual_approval_required(row):
                    self._run("Playwright adayı otomatik kuruluyor…",
                              lambda: self._switch_browser(False, automatic=True), changing=True)
                    return
                elif policy["comparison"] and (row.get("browserComparison") or {}).get("method") != PERFORMANCE_METHOD:
                    self.compareBrowser()
                    return
        # Automatic low-risk updates for compatible Yaver `.venv` components (never touches pacman, Computer Use v0.7.67, or CLI sessions)
        if policy["automatic"]:
            auto_ids = tuple(sorted(
                r["id"] for r in self.rows
                if r.get("venv_managed") and (r.get("compatibility") or {}).get("auto_eligible")
            ))
            venv_attempt = (day, auto_ids, policy["automatic"])
            if auto_ids and venv_attempt != self._venv_attempt:
                self._venv_attempt = venv_attempt
                self._run(
                    f"Uyumlu {len(auto_ids)} düşük riskli bileşen otomatik güncelleniyor…",
                    self._auto_update_venv,
                    changing=True,
                )

    def _auto_update_venv(self):
        res = self._service.update_eligible_venv_components(automatic=True)
        for item in res["updated"]:
            row = next((r for r in self._service.state["rows"] if r.get("id") == item["id"]), {})
            self._note_restart(item["id"], bool(row.get("restart_required")))
        u, f = len(res["updated"]), len(res["failed"])
        restart_note = " Etkinleşmesi için yeniden başlatma gerekir." if self._restart_required else ""
        return (
            f"Otomatik güncelleme: {u} bileşen güncellendi, {f} bileşende önceki sürüm korundu.{restart_note}"
            if f else f"Otomatik güncelleme tamamlandı: {u} düşük riskli bileşen güncellendi.{restart_note}"
        )

    def _recover(self):
        self._service.reconcile()
        return "Yarım kalan işlem güvenli sürüme döndürüldü."

    def _recover_browser(self):
        self._browser_updates.recover()
        self._refresh_browser_version()
        self._service.save()
        return "Yarım kalan Playwright işlemi güvenli sürüme döndürüldü."

    def _verify_browser(self):
        restored = self._browser_updates.verify_startup(
            recover=bool(self._service.policies["rollback"]), idle=self._idle)
        if restored:
            self._refresh_browser_version()
            self._service._record(component="Playwright", old="Doğrulanamayan sürüm", new=self._browser_base(),
                                  outcome="Başlangıçta geri dönüldü")
        return "Playwright güvenli sürüme döndürüldü." if restored else "Playwright başlangıç denetimi tamamlandı."

    def _check_daily(self):
        service = self._service
        if not service.policies["discovery"] or service.state.get("day") == datetime.now().date().isoformat():
            return "Günlük kaynak kontrolü zaten tamamlandı veya kapalı."
        return self._check()

    def _run(self, message, work, *, changing=False):
        if self._busy or self._closed:
            return
        self._busy = True
        self._changing = changing
        self._message = message
        self.changed.emit()
        def execute():
            try:
                with component_state_lock(self._service.profile):
                    self._service.reload()
                    outcome = work()
                    self._refresh_browser_version()
                    self._service.state["backups"] = self._service.backup_list()
                    self._venv_backups = self._service.venv_backup_summary()
                    if not self._loaded_backups or changing:
                        self._browser_backup = self._browser_updates.backup_summary()
                    self._loaded_backups = True
            except Exception as exc:
                outcome = component_failure_message(exc)
                if not isinstance(exc, ValueError) or isinstance(exc, (UnicodeError,)):
                    self._log("bileşen_güncelleme_teknik", f"{type(exc).__name__}: {exc}")
                try:
                    self._service.state["backups"] = self._service.backup_list()
                    self._venv_backups = self._service.venv_backup_summary()
                except Exception:
                    pass
            if not self._closed:
                self._completed.emit(outcome)
        threading.Thread(target=execute, name="jarvis-component-update", daemon=True).start()

    @Slot(str)
    def _finish(self, message):
        self._busy = False
        self._changing = False
        self._message = message
        self._log("bileşen_güncelleme", message)
        self.changed.emit()
