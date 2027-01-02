"""First-run & resumable Turkish setup wizard backend.

Capabilities:
- Automatic read-only system & hardware detection (OS, KDE/Wayland, CPU, GPU/VRAM, RAM, disk, Btrfs/Limine/Snapper, PipeWire, sandbox).
- Strict component separation into Mandatory (Zorunlu), Recommended (Önerilen), and Optional (İsteğe bağlı) tiers.
- Safe user-space in-UI component installation with real progress, cancellation, error handling, and atomic rollback.
- Never runs sudo or triggers Polkit unattended; root/Polkit items are clearly labeled for manual approval.
- Persistent wizard state in `<profile>/setup-wizard-state.json` (0o600, atomic replace) with crash-safe resume from the last step.
- Real non-mocked operational self-verification at the final step, honestly reporting interactive/Polkit items as pending manual approval.
- Existing profiles without an in-progress wizard state are marked completed silently so the owner's working setup is never interrupted.
"""
from __future__ import annotations
from . import __version__ as APP_VERSION
from .paths import project_root as _yaver_root
from .paths import is_source_checkout
from .setup_info import COMPONENT_INFO, PRICE_DATE, SEARCH_GUIDES, distro, package_command, portal_backend

from datetime import datetime
import hashlib
import importlib.metadata as importlib_metadata
import importlib.util
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
import urllib.error
import urllib.request

import psutil
from PySide6.QtCore import Property, QObject, Qt, Signal, Slot

from . import system_packages
from .providers import cli_setup
from .time_format import TURKEY_TZ

_PROJECT = _yaver_root()
_STATE_FILENAME = "setup-wizard-state.json"
_ROLLBACK_DIRNAME = ".wizard-rollback"
STEP_TITLES = (
    "Hoş geldiniz",
    "Uyumluluk",
    "Sağlayıcı",
    "Bağlantı",
    "Arama",
    "Ses",
    "Ekran ve kontrol",
    "Muhafız",
    "Özet",
)
_STEP_COUNT = len(STEP_TITLES)
_STATE_VERSION = 4
# Sürüm 2 (6 adım: Sistem, Bileşenler, Yapay Zekâ, Ses, Muhafız, Doğrulama) → sürüm 3 (8 adım) karşılığı.
_V2_STEP_MAP = (1, 1, 2, 4, 6, 7)
# What the first setup shows as one line each: (name, catalogue rows, system parts).
SETUP_PARTS = (
    ("Temel program", ("core_runtime", "desktop_entry", "guardian", "guardian_feeds"), ("admin", "signature", "keys", "sandbox", "download", "notify", "apps")),
    ("Ekran ve masaüstü denetimi", ("computer_use", "ocr"), ("portal", "screen", "clipboard", "access", "desktop")),
    ("Ses", ("voice", "piper_model", "whisper_model"), ("media", "audio")),
    ("Belge ve web okuma", ("documents", "web"), ("pdf",)),
)
# Without these no key can be kept, so the later steps could not be finished either. Anything else may fail after it was tried:
# what needs the sandbox refuses to run without it, and an API key still works.
SETUP_CORE = frozenset({"core_runtime", "keys"})
SETUP_MINIMAL = frozenset({"core_runtime", *system_packages.MINIMAL})
# Sürüm 3 → sürüm 4: "Arama" adımı 5. sıraya girdi, sonrakiler birer kaydı.
_SEARCH_STEP = 4
_MAX_HISTORY = 30


def install_command(source_command: str) -> str:
    """Kaynak deposu komutunu kurulum biçimine uyarlar.

    Kaynak deposunda ``./kur.sh`` ve ``./yaver`` olduğu gibi kalır. Wheel/PyPI kurulumunda bu
    dosyalar yoktur: eklentiler Yaver'i çalıştıran Python ortamına ``pip`` ile, akış güncellemesi
    ``yaver`` komutuyla yapılır; yalnız depoda bulunan araçlar için komut gösterilmez (arayüzden kurulur).
    """
    cmd = str(source_command or "")
    if not cmd or is_source_checkout() or cmd.startswith(("sudo ", "curl ", "wget ")):
        return cmd
    if cmd.startswith("./kur.sh --extras "):
        extra = cmd.split("--extras ", 1)[1].strip()
        return f"{shlex.quote(sys.executable)} -m pip install 'yaver-linux[{extra}]'"
    if cmd.startswith("./yaver "):
        return "yaver " + cmd[len("./yaver "):]
    if cmd.endswith("tools/install_desktop_entry.py"):
        return f"{shlex.quote(sys.executable)} -m yaver_linux.desktop_entry"
    return ""


def later_install_hint() -> str:
    """İsteğe bağlı bileşenlerin sonradan nasıl kurulacağını kurulum biçimine göre anlatır."""
    where = "Ayarlar → Genel → Kurulum sihirbazını aç → 2. adım (Uyumluluk)"
    if is_source_checkout():
        return f"Ses, tarayıcı otomasyonu ve OCR gibi isteğe bağlı bileşenleri daha sonra {where} bölümünden veya proje klasöründe `./kur.sh --extras voice,browser,ocr` komutuyla kurabilirsiniz."
    return (
        f"Ses, tarayıcı otomasyonu ve OCR gibi isteğe bağlı bileşenleri daha sonra {where} bölümünden veya "
        f"`{install_command('./kur.sh --extras voice,browser,ocr')}` komutuyla kurabilirsiniz."
    )


def profile_has_user_history(profile_dir: Path) -> bool:
    """Profilde kayıtlı sohbet veya hafıza varsa True (salt okunur; dosya oluşturmaz)."""
    db = Path(profile_dir) / "memory.sqlite3"
    if not db.is_file() or db.is_symlink():
        return False
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=0.5)
    except sqlite3.Error:
        return False
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("conversations", "messages", "memories", "notes"):
            if table in tables and conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                return True
    except sqlite3.Error:
        return False
    finally:
        conn.close()
    return False


_PROVIDER_LABELS = {
    "codex": "ChatGPT (Codex)",
    "antigravity_acp": "Google (Antigravity · agy)",
    "openai_api": "OpenAI API",
    "openrouter_free": "OpenRouter (ücretsiz modeller)",
}


def connection_summary(
    provider: str,
    test_state: str,
    authenticated: bool,
    service_ready: bool,
    api_service: str = "",
) -> dict[str, Any]:
    """Sağlayıcı bağlantısının dürüst özeti.

    "Doğrulandı" yalnız gerçek denetimden sonra gösterilir: Codex/Antigravity için
    ``testAccountConnection`` sonucu (ok / quota_limited), API için anahtarla gerçek model
    listesi isteğinin başarısı (``authenticated`` ve ``serviceReady``). Oturumun açık
    görünmesi tek başına başarı sayılmaz.
    """
    provider = str(provider or "")
    state = str(test_state or "")
    key = "openrouter_free" if provider == "openai_api" and api_service == "openrouter_free" else provider
    label = _PROVIDER_LABELS.get(key, "")
    later = " İsterseniz şimdi atlayın; Ayarlar → Hesaplar ve Abonelikler bölümünden daha sonra bağlanabilirsiniz."
    if not label:
        return {"verified": False, "tone": "muted", "provider": "", "title": "Sağlayıcı seçilmedi",
                "detail": "Henüz bir yapay zekâ sağlayıcısı seçilmedi." + later}
    if provider in ("codex", "antigravity_acp"):
        if state == "ok":
            return {"verified": True, "tone": "success", "provider": label, "title": "Bağlantı doğrulandı",
                    "detail": f"{label}: gerçek bağlantı testi geçti (kimlik, model listesi ve kota okundu)."}
        if state == "quota_limited":
            return {"verified": True, "tone": "warning", "provider": label, "title": "Hesap doğrulandı · kota dolu",
                    "detail": f"{label}: kimlik ve bağlantı doğrulandı, ancak abonelik kotası şu an dolu."}
        if state == "testing":
            return {"verified": False, "tone": "muted", "provider": label, "title": "Bağlantı test ediliyor…",
                    "detail": f"{label}: kimlik, bağlantı ve kota denetleniyor."}
        if state:
            return {"verified": False, "tone": "danger", "provider": label, "title": "Bağlantı testi geçmedi",
                    "detail": f"{label}: test başarısız oldu; ayrıntı yukarıda." + later}
        if authenticated:
            return {"verified": False, "tone": "muted", "provider": label, "title": "Oturum açık · henüz test edilmedi",
                    "detail": f"{label}: 'Bağlantıyı test et' ile gerçek denetimi çalıştırın."}
        return {"verified": False, "tone": "muted", "provider": label, "title": "Henüz bağlanmadı",
                "detail": f"{label} seçildi ama bağlantı kurulmadı." + later}
    if authenticated and service_ready:
        return {"verified": True, "tone": "success", "provider": label, "title": "Bağlantı doğrulandı",
                "detail": f"{label}: kayıtlı anahtarla gerçek model listesi alındı."}
    return {"verified": False, "tone": "muted", "provider": label, "title": "Henüz bağlanmadı",
            "detail": f"{label} seçildi; anahtarı kaydedip 'Bağlan ve doğrula' deyin." + later}



def _now_iso() -> str:
    return datetime.now(TURKEY_TZ).isoformat(timespec="seconds")


def _module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    if path.is_symlink():
        raise ValueError(f"Sihirbaz durum dosyası sembolik bağlantı olamaz: {path}")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=".wizard-state-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.flush()
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _default_state() -> dict[str, Any]:
    return {
        "version": _STATE_VERSION,
        "status": "not_started",
        "currentStep": 0,
        "completedSteps": [],
        "installProfile": "normal",
        "components": {},
        "activeTransaction": None,
        "installHistory": [],
        "reopened": False,
        "lastError": "",
        "lastNotice": "",
        "lastVerification": None,
        "updatedAt": _now_iso(),
    }


class WizardStateStore:
    """Crash-safe atomic state persistence for setup wizard progress and rollback records."""

    def __init__(self, profile_dir: Path) -> None:
        self.profile_dir = Path(profile_dir)
        self.path = self.profile_dir / _STATE_FILENAME
        self.rollback_root = self.profile_dir / _ROLLBACK_DIRNAME

    def exists(self) -> bool:
        return self.path.is_file() and not self.path.is_symlink()

    def load(self) -> dict[str, Any]:
        state = _default_state()
        if not self.exists():
            return state
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return state
        if not isinstance(raw, dict):
            return state
        status = str(raw.get("status") or "not_started")
        if status not in ("not_started", "in_progress", "completed", "skipped"):
            status = "not_started"
        state["status"] = status
        try:
            step = int(raw.get("currentStep", 0))
        except (TypeError, ValueError):
            step = 0
        try:
            layout = int(raw.get("version", _STATE_VERSION))
        except (TypeError, ValueError):
            layout = _STATE_VERSION
        old_layout = layout < 3

        def _remap(idx: int) -> int:
            if old_layout and 0 <= idx < len(_V2_STEP_MAP):
                idx = _V2_STEP_MAP[idx]
            return idx + 1 if layout < 4 and idx >= _SEARCH_STEP else idx

        state["currentStep"] = max(0, min(_STEP_COUNT - 1, _remap(step)))
        completed = raw.get("completedSteps")
        if isinstance(completed, list):
            done = {_remap(int(x)) for x in completed if isinstance(x, int) and x >= 0}
            if old_layout and done:
                done.add(0)  # eski düzende "Hoş geldiniz" yoktu; ilerlemiş kullanıcı onu geçmiş sayılır
            state["completedSteps"] = sorted(x for x in done if 0 <= x < _STEP_COUNT)
        if isinstance(raw.get("components"), dict):
            state["components"] = dict(raw["components"])
        # Opened again from Settings, or left half-way in an older version, which had only the full wizard.
        state["reopened"] = bool(raw.get("reopened", state["completedSteps"]))
        prof = str(raw.get("installProfile") or "normal")
        state["installProfile"] = prof if prof in ("normal", "minimal") else "normal"
        if isinstance(raw.get("activeTransaction"), dict):
            state["activeTransaction"] = dict(raw["activeTransaction"])
        if isinstance(raw.get("installHistory"), list):
            state["installHistory"] = list(raw["installHistory"])[-_MAX_HISTORY:]
        state["lastError"] = str(raw.get("lastError") or "")[:400]
        state["lastNotice"] = str(raw.get("lastNotice") or "")[:400]
        if isinstance(raw.get("lastVerification"), dict):
            state["lastVerification"] = dict(raw["lastVerification"])
        state["updatedAt"] = str(raw.get("updatedAt") or _now_iso())
        return state

    def save(self, state: dict[str, Any]) -> None:
        state["version"] = _STATE_VERSION
        state["updatedAt"] = _now_iso()
        if isinstance(state.get("installHistory"), list) and len(state["installHistory"]) > _MAX_HISTORY:
            state["installHistory"] = state["installHistory"][-_MAX_HISTORY:]
        _atomic_write_json(self.path, state)


def _safe_within(path: Path, allowed_roots: list[Path]) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in allowed_roots:
        try:
            if resolved.is_relative_to(root.resolve()):
                return True
        except OSError:
            continue
    return False


def execute_file_rollback(
    tx: dict[str, Any],
    *,
    allowed_roots: list[Path],
) -> tuple[bool, str]:
    """Restore pre-existing files from backup and remove newly created / temporary files atomically."""
    restored = 0
    removed = 0
    errors: list[str] = []

    for raw_tmp in tx.get("tempPaths") or []:
        p = Path(str(raw_tmp))
        if _safe_within(p, allowed_roots):
            try:
                if p.is_file() or p.is_symlink():
                    p.unlink(missing_ok=True)
                    removed += 1
            except OSError as exc:
                errors.append(f"Geçici dosya silinemedi ({p.name}): {exc}")

    for raw_created in tx.get("createdPaths") or []:
        p = Path(str(raw_created))
        if _safe_within(p, allowed_roots):
            try:
                if p.is_file() or p.is_symlink():
                    p.unlink(missing_ok=True)
                    removed += 1
            except OSError as exc:
                errors.append(f"Yeni dosya kaldırılamadı ({p.name}): {exc}")

    for orig_str, backup_str in (tx.get("backups") or {}).items():
        orig = Path(str(orig_str))
        backup = Path(str(backup_str))
        if not (_safe_within(orig, allowed_roots) and _safe_within(backup, allowed_roots)):
            errors.append(f"Geri alma yolu izinli kapsam dışında: {orig.name}")
            continue
        try:
            if backup.is_file():
                orig.parent.mkdir(parents=True, exist_ok=True)
                tmp_restore = orig.with_name(orig.name + ".rollback.tmp")
                shutil.copy2(backup, tmp_restore)
                os.replace(tmp_restore, orig)
                restored += 1
        except OSError as exc:
            errors.append(f"Yedek geri yüklenemedi ({orig.name}): {exc}")

    backup_dir_raw = str(tx.get("backupDir") or "").strip()
    if backup_dir_raw:
        bdir = Path(backup_dir_raw)
        if _safe_within(bdir, allowed_roots) and bdir.is_dir():
            shutil.rmtree(bdir, ignore_errors=True)

    if errors:
        return False, "; ".join(errors)
    parts = []
    if restored:
        parts.append(f"{restored} dosya eski haline döndürüldü")
    if removed:
        parts.append(f"{removed} geçici/yeni dosya temizlendi")
    return True, ("Geri alma tamamlandı: " + ", ".join(parts) + ".") if parts else "Geri alma tamamlandı (ek dosya değişikliği yoktu)."


def detect_system_hardware() -> dict[str, Any]:
    """Read-only automatic OS, desktop, CPU, GPU, RAM, disk and security capability detection."""
    from .system_info import disk_inventory, plasma_version, read_cpu_identity, read_dmi_identity, software_info
    from .telemetry import TelemetryReader

    try:
        sw = software_info()
    except OSError:
        sw = {
            "distribution": "Bilinmiyor",
            "kernel": platform.release(),
            "desktop": os.environ.get("XDG_CURRENT_DESKTOP", "Bilinmiyor"),
            "session": os.environ.get("XDG_SESSION_TYPE", "Bilinmiyor"),
            "packageManager": "Doğrulanamadı",
            "bootloader": "Doğrulanamadı",
            "rootFilesystem": "Bilinmiyor",
            "snapshotTool": "Doğrulanamadı",
            "pythonVersion": platform.python_version(),
            "qtVersion": "6",
        }
    try:
        cpu = read_cpu_identity()
    except Exception:
        cpu = {"model": platform.processor() or "Doğrulanamadı", "physical_cores": psutil.cpu_count(logical=False), "logical_threads": psutil.cpu_count(logical=True)}
    try:
        dmi = read_dmi_identity()
    except Exception:
        dmi = {"motherboard": {"display": "Bilinmiyor"}, "bios": {"display": "Bilinmiyor", "boot_mode": "Bilinmiyor"}}
    try:
        gpu = TelemetryReader().gpu()
    except Exception:
        gpu = {"name": "Doğrulanamadı", "vramTotal": None}
    try:
        vm = psutil.virtual_memory()
        ram_gib = round(vm.total / (1024 ** 3), 1)
    except Exception:
        ram_gib = 0.0
    try:
        from .telemetry import system_root
        root_usage = psutil.disk_usage(system_root())
        free_gib = round(root_usage.free / (1024 ** 3), 1)
        total_gib = round(root_usage.total / (1024 ** 3), 1)
    except OSError:
        free_gib, total_gib = 0.0, 0.0
    try:
        disks = disk_inventory()
    except Exception:
        disks = []
    primary_disk = ""
    if disks:
        d0 = disks[0]
        primary_disk = f"{d0.get('model') or d0.get('name')} ({d0.get('type') or 'Disk'})"

    vram_gib = round(float(gpu["vramTotal"]) / (1024 ** 3), 1) if isinstance(gpu.get("vramTotal"), (int, float)) and gpu["vramTotal"] > 0 else None
    gpu_label = str(gpu.get("name") or "Doğrulanamadı")
    if vram_gib:
        gpu_detail = f"{vram_gib:.1f} GiB VRAM"
    else:
        gpu_detail = "Yerel DRM/sysfs algılandı" if gpu_label != "Doğrulanamadı" else "VRAM ölçülemedi"

    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR", "/nonexistent"))
    pipewire_ok = (runtime_dir / "pipewire-0").is_socket()
    wayland_ok = str(sw.get("session") or "").casefold() == "wayland"
    kde_ok = "kde" in str(sw.get("desktop") or "").casefold()
    bwrap_ok = bool(shutil.which("bwrap"))
    portal_ok = portal_backend() is not None
    secret_ok = bool(shutil.which("secret-tool"))
    p_ver = plasma_version()
    cores_txt = f"{cpu.get('physical_cores') or '?'} çekirdek / {cpu.get('logical_threads') or '?'} iş parçacığı"
    storage_detail = f"{free_gib:.1f} / {total_gib:.1f} GiB boş · {sw.get('rootFilesystem', '?')} · {sw.get('bootloader', '?')}"
    if sw.get("snapshotTool") and sw.get("snapshotTool") != "Doğrulanamadı":
        storage_detail += f" · {sw['snapshotTool']}"

    summary_cards = [
        {
            "id": "os",
            "label": "İşletim Sistemi",
            "value": str(sw.get("distribution") or "Linux"),
            "detail": f"Çekirdek {sw.get('kernel', '?')} · {sw.get('packageManager', '?')}",
            "ok": True,
            "icon": "layers",
        },
        {
            "id": "desktop",
            "label": "Masaüstü Oturumu",
            "value": f"{sw.get('desktop', 'Linux')} · {str(sw.get('session', '?')).capitalize()}",
            "detail": p_ver if p_ver != "Ölçülemiyor" else ("KDE Wayland önerilir" if not (kde_ok and wayland_ok) else "KDE Plasma Wayland"),
            "ok": kde_ok and wayland_ok,
            "icon": "screen",
        },
        {
            "id": "cpu",
            "label": "İşlemci",
            "value": str(cpu.get("model") or "Doğrulanamadı"),
            "detail": cores_txt,
            "ok": bool(cpu.get("model")),
            "icon": "chip",
        },
        {
            "id": "gpu",
            "label": "Ekran Kartı",
            "value": gpu_label,
            "detail": gpu_detail,
            "ok": gpu_label not in ("", "GPU", "Doğrulanamadı"),
            "icon": "gauge",
        },
        {
            "id": "ram",
            "label": "Bellek (RAM)",
            "value": f"{ram_gib:.1f} GiB" if ram_gib > 0 else "Ölçülemiyor",
            "detail": "Yerel ses ve Muhafız taraması için yeterli" if ram_gib >= 7.5 else "Hafif kip önerilir (Piper + isteğe bağlı antivirüs)",
            "ok": ram_gib >= 4.0,
            "icon": "server",
        },
        {
            "id": "storage",
            "label": "Depolama ve Açılış",
            "value": primary_disk or "Kök disk",
            "detail": storage_detail,
            "ok": free_gib >= 2.0,
            "icon": "disk",
        },
        {
            "id": "audio",
            "label": "Ses Altyapısı",
            "value": "PipeWire hazır" if pipewire_ok else "PipeWire soketi bulunamadı",
            "detail": "Mikrofon yalnızca siz başlattığınızda açılır",
            "ok": pipewire_ok,
            "icon": "mic",
        },
        {
            "id": "security",
            "label": "Güvenlik Altyapısı",
            "value": "Yalıtım ve anahtarlık hazır" if (bwrap_ok and secret_ok and portal_ok) else "Bazı sistem paketleri eksik",
            "detail": (
                f"bwrap: {'var' if bwrap_ok else 'yok'} · "
                f"KWallet: {'var' if secret_ok else 'yok'} · "
                f"KDE Portal: {'var' if portal_ok else 'yok'}"
            ),
            "ok": bwrap_ok and secret_ok and portal_ok,
            "icon": "shield",
        },
    ]

    return {
        "os": str(sw.get("distribution") or "Linux"),
        "kernel": str(sw.get("kernel") or ""),
        "desktop": str(sw.get("desktop") or ""),
        "plasmaVersion": p_ver,
        "session": str(sw.get("session") or ""),
        "packageManager": str(sw.get("packageManager") or ""),
        "bootloader": str(sw.get("bootloader") or ""),
        "rootFilesystem": str(sw.get("rootFilesystem") or ""),
        "snapshotTool": str(sw.get("snapshotTool") or ""),
        "pythonVersion": str(sw.get("pythonVersion") or platform.python_version()),
        "qtVersion": str(sw.get("qtVersion") or ""),
        "cpu": str(cpu.get("model") or "Doğrulanamadı"),
        "cpuCores": cores_txt,
        "motherboard": str((dmi.get("motherboard") or {}).get("display") or "Bilinmiyor"),
        "gpu": gpu_label,
        "vramGiB": vram_gib,
        "ramGiB": ram_gib,
        "primaryDisk": primary_disk,
        "freeDiskGiB": free_gib,
        "audioServer": "PipeWire" if pipewire_ok else "Bulunamadı",
        "pipewireReady": pipewire_ok,
        "sandboxReady": bwrap_ok,
        "portalReady": portal_ok,
        "keychainReady": secret_ok,
        "summaryCards": summary_cards,
        "detectedAt": _now_iso(),
    }


def _desktop_entry_path(profile_dir: Path, isolated_profile: bool) -> Path:
    if isolated_profile:
        return profile_dir / "xdg-data" / "applications" / "yaver-linux.desktop"
    xdg_data = Path(os.environ.get("XDG_DATA_HOME", "") or (Path.home() / ".local/share"))
    return xdg_data / "applications" / "yaver-linux.desktop"


def _effective_models_dir(project_root: Path, models_dir: Path | None) -> Path:
    return Path(models_dir) if models_dir is not None else (project_root / ".models")


def _guardian_feed_ready(profile_dir: Path) -> tuple[bool, str]:
    try:
        from .agent.guardian_feeds import GuardianFeedManager
        feeds = GuardianFeedManager(profile_dir)
        summary = feeds.signature_summary()
        if summary["yara_forge_rules"] > 0 or feeds.get_state_raw().get("last_success_at"):
            return True, f"Hazır · {summary['yara_rules']} YARA kuralı, {summary['ioc_records']} IOC kaydı, {summary['cve_records']} CVE kaydı"
        return False, "Yerel tehdit veritabanı henüz senkronize edilmedi (arayüzden güvenli kurulabilir)"
    except Exception:
        return False, "Guardian akış durumu okunamadı"


def _computer_use_ready(project_root: Path) -> tuple[bool, str]:
    try:
        from .computer_use import active_binary
        bin_path = active_binary(project_root / ".tools" / "computer-use")[1]
        if bin_path.is_file():
            return True, f"Aktif ikili hazır ({bin_path.parent.name})"
    except Exception:
        pass
    return False, "Masaüstü gözlemi ve Portal kontrolü için Ayarlar → Bileşen Güncellemeleri'nden kurulur"


def _root_helpers_status() -> tuple[bool, str]:
    admin_bin = Path("/usr/lib/yaver-linux/admin-helper")
    access_bin = Path("/usr/lib/yaver-linux/guardian-access-monitor")
    have_admin = admin_bin.is_file()
    have_access = access_bin.is_file()
    if have_admin and have_access:
        return True, "Kök yardımcısı ve çekirdek koruma yardımcısı kurulu (güncelleme gerekirse Polkit ister)"
    if have_admin or have_access:
        return False, "Kısmen kurulu · Güncelleme/kurulum için Polkit onayı gerekir (elle başlatılır)"
    return False, "İsteğe bağlı · Polkit onayı gerektirir, sihirbaz otomatik yetki istemez"


def component_catalog(
    values: dict[str, Any] | None = None,
    *,
    profile_dir: Path | None = None,
    models_dir: Path | None = None,
    project_root: Path | None = None,
    state: dict[str, Any] | None = None,
    isolated_profile: bool = False,
) -> list[dict[str, Any]]:
    """Return all Yaver components separated into Mandatory (required), Recommended, and Optional tiers."""
    from .audio.pocket import find_python
    from .audio.wake_word import wakeword_model_status

    values = values or {}
    root = Path(project_root or _PROJECT)
    mdir = _effective_models_dir(root, models_dir)
    pdir = Path(profile_dir) if profile_dir is not None else (root / ".runtime")
    comp_state = (state or {}).get("components") or {}

    from .audio.models import discover_models
    from .model_assets import PIPER_TR, present
    piper_ok = present(PIPER_TR, mdir)
    stt_ok = "sttModel" in discover_models(mdir)
    pocket_ok = find_python(values) is not None
    wake_info = wakeword_model_status(mdir)
    wake_ok = bool(wake_info.get("installed"))
    feed_ok, feed_detail = _guardian_feed_ready(pdir)
    desktop_ok = _desktop_entry_path(pdir, isolated_profile).is_file()
    cu_ok, cu_detail = _computer_use_ready(root)
    helpers_ok, helpers_detail = _root_helpers_status()

    has_codex = cli_setup.state("codex")["usable"]
    has_agy = cli_setup.state("antigravity_acp")["usable"]
    has_openai_key = bool(values.get("openaiApiConfigured"))
    has_free_key = bool(values.get("openrouterFreeConfigured"))
    chat_ok = has_codex or has_agy or has_openai_key or has_free_key
    chat_parts = []
    if has_codex:
        chat_parts.append("Codex CLI")
    if has_agy:
        chat_parts.append("Antigravity (agy)")
    if has_openai_key:
        chat_parts.append("OpenAI API")
    if has_free_key:
        chat_parts.append("OpenRouter")
    chat_ok_detail = ("Kurulu: " + " · ".join(chat_parts) + " (hesap bağlantısı 4. adımda gerçek testle doğrulanır)") if chat_parts else ""

    voice_pkg_ok = _module("faster_whisper") and _module("piper")
    web_ok = _module("trafilatura")
    guardian_ok = _module("yara_x")
    ocr_ok = _module("rapidocr") and _module("PIL")
    browser_ok = _module("playwright")
    clamav_ok = system_packages.present("clamav")
    keys_ok = system_packages.present("keys")
    bwrap_ok = system_packages.present("sandbox")
    portal_ok = portal_backend() is not None
    screen_ok = system_packages.present("screen")
    py_ok = sys.version_info >= (3, 12) and _module("PySide6")

    family = distro()[0]
    raw_items: list[dict[str, Any]] = [
        # ---- ZORUNLU (Mandatory) ----
        {
            "id": "core_runtime",
            "tier": "required",
            "tierLabel": "Zorunlu",
            "label": "Yaver çekirdeği (Python 3.12+ & Qt6)",
            "ok": py_ok,
            "detail": f"Python {platform.python_version()} ve PySide6 aktif" if py_ok else "Python 3.12+ ve PySide6 zorunludur.",
            "costLabel": "Ücretsiz · Yerel",
            "license": "LGPL / PSF",
            "sizeHint": "Kurulu",
            "installable": False,
            "requiresPolkit": False,
            "actionType": "",
            "manualCommand": "",
        },
        {
            "id": "keys",
            "tier": "required",
            "tierLabel": "Zorunlu",
            "label": "Güvenli anahtar deposu (KWallet / libsecret)",
            "ok": keys_ok,
            "detail": "KWallet/Secret Service hazır — API anahtarları şifreli saklanır" if keys_ok else "`secret-tool` eksik — API anahtarları güvenli kaydedilemez (sistem paketi, Polkit gerekir)",
            "costLabel": "Ücretsiz · Sistem paketi",
            "license": "LGPL-2.1",
            "sizeHint": "~1 MB",
            "installable": False,
            "requiresPolkit": True,
            "actionType": "",
            "manualCommand": package_command("keys", family),
        },
        {
            "id": "sandbox",
            "tier": "required",
            "tierLabel": "Zorunlu",
            "label": "Bubblewrap yalıtım ortamı (bwrap)",
            "ok": bwrap_ok,
            "detail": "Arka plan araçları ve sağlayıcılar yalıtılmış çalıştırılabilir" if bwrap_ok else "`bwrap` veya `xdg-dbus-proxy` bulunamadı — sağlayıcıları güvenle yalıtmak için zorunlu sistem paketi (Polkit gerekir)",
            "costLabel": "Ücretsiz · Sistem paketi",
            "license": "LGPL-2.0",
            "sizeHint": "~1 MB",
            "installable": False,
            "requiresPolkit": True,
            "actionType": "",
            "manualCommand": package_command("sandbox", family),
        },
        {
            "id": "portal",
            "tier": "required",
            "tierLabel": "Zorunlu",
            "label": "KDE Ekran ve Girdi İzni (Portal)",
            "ok": portal_ok,
            "detail": "KDE Portal hazır; ekran ve girdi izni her zaman KDE penceresinde sorulur" if portal_ok else "`xdg-desktop-portal-kde` eksik — ekran paylaşımı ve güvenli masaüstü izni çalışmaz",
            "costLabel": "Ücretsiz · Sistem paketi",
            "license": "LGPL-2.1",
            "sizeHint": "~5 MB",
            "installable": False,
            "requiresPolkit": True,
            "actionType": "",
            "manualCommand": package_command("portal", family),
        },
        {
            "id": "screen",
            "tier": "required",
            "tierLabel": "Zorunlu",
            "label": "Ekran görüntüsü aktarımı (GStreamer · PipeWire)",
            "ok": screen_ok,
            "detail": "Yaver paylaştığınız ekranı okuyabilir" if screen_ok else "GStreamer araçları veya PipeWire eklentisi eksik — Yaver ekranı göremez, bilgisayar kontrolü çalışmaz",
            "costLabel": "Ücretsiz · Sistem paketi",
            "license": "LGPL-2.1",
            "sizeHint": "~5 MB",
            "installable": False,
            "requiresPolkit": True,
            "actionType": "",
            "manualCommand": system_packages.shown_command("screen"),
        },
        # ---- ÖNERİLEN (Recommended) ----
        {
            "id": "chat",
            "tier": "recommended",
            "tierLabel": "Önerilen",
            "label": "Yapay zekâ sağlayıcısı (Codex / Gemini / API)",
            "ok": chat_ok,
            "detail": chat_ok_detail if chat_ok else "Codex CLI, Antigravity (agy) veya OpenAI API / OpenRouter anahtarı eklenebilir (3. adımda rehber var)",
            "costLabel": "Abonelik veya Ücretli API",
            "license": "Sağlayıcı koşulları",
            "sizeHint": "CLI / API",
            "installable": False,
            "requiresPolkit": False,
            "actionType": "",
            "manualCommand": cli_setup.shown_command("codex"),
        },
        {
            "id": "voice",
            "tier": "recommended",
            "tierLabel": "Önerilen",
            "label": "Sesli asistan motoru (Whisper + Piper)",
            "ok": voice_pkg_ok,
            "detail": ("Python ses motoru kurulu" if voice_pkg_ok
                       else "Ses paketi eksik — arayüzden güvenli kurulabilir (sudo gerekmez)"),
            "costLabel": "Ücretsiz · Yerel",
            "license": "MIT / GPL-3.0",
            "sizeHint": "~120 MB",
            "installable": not voice_pkg_ok,
            "requiresPolkit": False,
            "actionType": "pip_extra",
            "extra": "voice",
            "manualCommand": "./kur.sh --extras voice",
        },
        {
            "id": "piper_model",
            "tier": "recommended",
            "tierLabel": "Önerilen",
            "label": "Türkçe Piper ses modeli (SHA-256 doğrulamalı)",
            "ok": piper_ok,
            "detail": "tr_TR-dfki-medium.onnx yerel dizinde hazır" if piper_ok else "Çevrimdışı Türkçe konuşma için önerilir — tek tıkla SHA-256 doğrulamalı kurulabilir",
            "costLabel": "Ücretsiz · Çevrimdışı",
            "license": "CC BY-NC-SA 4.0",
            "sizeHint": "~63 MB",
            "installable": True,
            "requiresPolkit": False,
            "actionType": "piper_model",
            "manualCommand": ".venv/bin/python tools/fetch_voice_model.py",
        },
        {
            "id": "whisper_model",
            "tier": "recommended",
            "tierLabel": "Önerilen",
            "label": "Konuşma tanıma modeli (Whisper base, SHA-256 doğrulamalı)",
            "ok": stt_ok,
            "detail": ("Çok dilli Whisper modeli yerel dizinde hazır" if stt_ok
                       else "Mikrofonla konuşmak için gerekir — tek tıkla kurulabilir; ses cihazdan çıkmaz"),
            "costLabel": "Ücretsiz · Çevrimdışı",
            "license": "MIT",
            "sizeHint": "~148 MB",
            "installable": True,
            "requiresPolkit": False,
            "actionType": "whisper_model",
            "manualCommand": ".venv/bin/python tools/fetch_voice_model.py",
        },
        {
            "id": "web",
            "tier": "recommended",
            "tierLabel": "Önerilen",
            "label": "İnternet araştırması (trafilatura)",
            "ok": web_ok,
            "detail": "Web sayfası metin çıkarıcı hazır (ücretsiz kamu aramasıyla hemen çalışır)" if web_ok else "Web metin çıkarıcı eksik — arayüzden güvenli kurulabilir",
            "costLabel": "Ücretsiz · Yerel",
            "license": "Apache-2.0",
            "sizeHint": "~5 MB",
            "installable": True,
            "requiresPolkit": False,
            "actionType": "pip_extra",
            "extra": "web",
            "manualCommand": "./kur.sh --extras web",
        },
        {
            "id": "guardian",
            "tier": "recommended",
            "tierLabel": "Önerilen",
            "label": "Guardian dosya tarama motoru (YARA-X)",
            "ok": guardian_ok,
            "detail": "YARA-X motoru hazır" + (" · ClamAV kurulu" if clamav_ok else "") if guardian_ok else "YARA-X eksik — arayüzden kullanıcı ortamına güvenli kurulabilir",
            "costLabel": "Ücretsiz · Yerel",
            "license": "BSD-3-Clause",
            "sizeHint": "~15 MB",
            "installable": True,
            "requiresPolkit": False,
            "actionType": "pip_extra",
            "extra": "guardian",
            "manualCommand": "./kur.sh --extras guardian",
        },
        {
            "id": "guardian_feeds",
            "tier": "recommended",
            "tierLabel": "Önerilen",
            "label": "Guardian tehdit kuralları ve IOC veritabanı",
            "ok": feed_ok,
            "detail": feed_detail,
            "costLabel": "Ücretsiz · Açık kaynak",
            "license": "YARA-Forge / Açık",
            "sizeHint": "~5–15 MB",
            "installable": True,
            "requiresPolkit": False,
            "actionType": "guardian_feeds",
            "manualCommand": "./yaver --update-guardian-feeds",
        },
        {
            "id": "desktop_entry",
            "tier": "recommended",
            "tierLabel": "Önerilen",
            "label": "KDE Uygulama Menüsü kaydı",
            "ok": desktop_ok,
            "detail": "KDE menüsünde Yaver Linux başlatıcısı hazır" if desktop_ok else "Tek tıkla kullanıcı uygulama menüsüne eklenebilir (sudo gerekmez)",
            "costLabel": "Ücretsiz · Kullanıcı alanı",
            "license": "Yerel",
            "sizeHint": "<1 MB",
            "installable": True,
            "requiresPolkit": False,
            "actionType": "desktop_entry",
            "manualCommand": ".venv/bin/python tools/install_desktop_entry.py",
        },
        # ---- İSTEĞE BAĞLI (Optional) ----
        {
            "id": "wakeword_models",
            "tier": "optional",
            "tierLabel": "İsteğe bağlı",
            "label": "Uyandırma kelimesi modelleri ('Yaver uyan')",
            "ok": wake_ok,
            "detail": "openWakeWord ONNX modelleri kurulu (çevrimdışı)" if wake_ok else "İsteğe bağlı · 'Yaver uyan' çevrimdışı algılama için tek tıkla kurulabilir",
            "costLabel": "Ücretsiz · Çevrimdışı",
            "license": "CC BY-NC-SA 4.0",
            "sizeHint": "~2,6 MB",
            "installable": True,
            "requiresPolkit": False,
            "actionType": "wakeword_models",
            "manualCommand": "",
        },
        {
            "id": "ocr",
            "tier": "recommended",
            "tierLabel": "Önerilen",
            "label": "Görsel metin okuma (RapidOCR + Pillow)",
            "ok": ocr_ok,
            "detail": "Yerel ekran/görsel OCR motoru hazır" if ocr_ok else "Ekrandaki yazıları yerelde okumak için — tek tıkla kurulabilir",
            "costLabel": "Ücretsiz · Yerel",
            "license": "Apache-2.0",
            "sizeHint": "~40 MB",
            "installable": True,
            "requiresPolkit": False,
            "actionType": "pip_extra",
            "extra": "ocr",
            "manualCommand": "./kur.sh --extras ocr",
        },
        {
            "id": "documents",
            "tier": "recommended",
            "tierLabel": "Önerilen",
            "label": "Belge desteği (PDF metni okuma)",
            "ok": _module("pypdf"),
            "detail": "PDF metin çıkarımı hazır" if _module("pypdf") else "PDF'ler sınırlı yerleşik ayrıştırıcıyla okunur — tek tıkla kurulabilir",
            "costLabel": "Ücretsiz · Yerel",
            "license": "BSD-3-Clause",
            "sizeHint": "~2 MB",
            "installable": True,
            "requiresPolkit": False,
            "actionType": "pip_extra",
            "extra": "documents",
            "manualCommand": "./kur.sh --bilesen belgeler",
        },
        {
            "id": "browser",
            "tier": "optional",
            "tierLabel": "İsteğe bağlı",
            "label": "Tarayıcı otomasyonu (Playwright)",
            "ok": browser_ok,
            "detail": "Playwright tarayıcı motoru hazır" if browser_ok else "Dinamik web sayfaları ve etkileşimli web görevleri için isteğe bağlı",
            "costLabel": "Ücretsiz · Yerel",
            "license": "Apache-2.0",
            "sizeHint": "~40 MB",
            "installable": True,
            "requiresPolkit": False,
            "actionType": "pip_extra",
            "extra": "browser",
            "manualCommand": "./kur.sh --extras browser",
        },
        {
            "id": "computer_use",
            "tier": "recommended",
            "tierLabel": "Önerilen",
            "label": "Masaüstü kontrol motoru (Computer Use Linux)",
            "ok": cu_ok,
            "detail": cu_detail,
            "costLabel": "Ücretsiz · Yerel",
            "license": "MIT / Açık kaynak",
            "sizeHint": "~15 MB",
            "installable": platform.machine() == "x86_64",
            "requiresPolkit": False,
            "actionType": "computer_use",
            "manualCommand": ".venv/bin/python tools/install_computer_use.py",
        },
        {
            "id": "pocket_tts",
            "tier": "optional",
            "tierLabel": "İsteğe bağlı",
            "label": "Pocket TTS doğal Türkçe ses ortamı",
            "ok": pocket_ok,
            "detail": "Ayrı Python 3.12 Pocket TTS ortamı hazır" if pocket_ok else "İsteğe bağlı · Doğal ses için ayrı Python 3.12 ortamı kurar; yoksa Piper kullanılır",
            "costLabel": "Ücretsiz · Yerel",
            "license": "CC BY 4.0",
            "sizeHint": "~1 GB",
            "installable": False,
            "requiresPolkit": False,
            "actionType": "",
            "manualCommand": "./kur.sh --with-pocket",
        },
        {
            "id": "clamav",
            "tier": "optional",
            "tierLabel": "İsteğe bağlı",
            "label": "ClamAV antivirüs imza motoru",
            "ok": clamav_ok,
            "detail": "Kurulu (YARA-X ile birlikte ikinci katman tarama)" if clamav_ok else "İsteğe bağlı sistem paketi — kurulumda sistem parolanız sorulur",
            "costLabel": "Ücretsiz · Sistem paketi",
            "license": "GPL-2.0",
            "sizeHint": "~200 MB",
            "installable": False,
            "requiresPolkit": True,
            "actionType": "",
            "manualCommand": package_command("clamav", family),
        },
        {
            "id": "root_helpers",
            "tier": "optional",
            "tierLabel": "İsteğe bağlı",
            "label": "Yetkili Guardian kök yardımcıları (Polkit)",
            "ok": helpers_ok,
            "detail": helpers_detail,
            "costLabel": "Ücretsiz · Polkit onayı",
            "license": "Yerel",
            "sizeHint": "<5 MB",
            "installable": False,
            "requiresPolkit": True,
            "actionType": "",
            "manualCommand": "",
        },
    ]

    for item in raw_items:
        item["manualCommand"] = install_command(item.get("manualCommand") or "")
        item.update(COMPONENT_INFO.get(item["id"], {}))
        item["systemInstall"] = bool(not item["ok"] and item["id"] in system_packages.NEEDS and system_packages.can_install(item["id"]))
        saved = comp_state.get(item["id"]) or {}
        rb = saved.get("rollback")
        item["rollbackAvailable"] = bool(isinstance(rb, dict) and (rb.get("createdPaths") or rb.get("backups")))
        item["lastError"] = str(saved.get("error") or "")
        item["installStatus"] = str(saved.get("status") or ("installed" if item["ok"] else "missing"))
    return raw_items


def readiness_checks(values: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Backward-compatible plain-language status list covering core readiness checks. Read-only."""
    return component_catalog(values)


def provider_guides() -> list[dict[str, Any]]:
    """Sağlayıcı seçenekleri: abonelik (aylık sabit ücret) ve API (kullanım başına ücret) farkı açıkça yazılır.

    ``available`` yalnız ilgili CLI'nin kurulu olup olmadığını söyler; bağlantı başarısı değildir.
    Yerel model sağlayıcısı henüz yoktur; bu yüzden listede yer almaz.
    """
    codex, agy = cli_setup.state("codex"), cli_setup.state("antigravity_acp")
    return [
        {
            "id": "codex",
            "providerId": "codex",
            "apiService": "",
            "available": codex["usable"],
            "availability": codex["text"],
            "title": "ChatGPT aboneliği (Codex CLI)",
            "costBadge": "Abonelik · ek API ücreti yok",
            "costTone": "accent",
            "summary": "ChatGPT aboneliğinizin Codex kotasıyla çalışır; kullanım başına ücret alınmaz. Giriş tarayıcıda OpenAI'nin kendi sayfasında yapılır (`codex login` ile aynı akış); Yaver parolanızı görmez.",
            "url": "https://chatgpt.com",
            "keyService": "",
            "steps": [
                "Codex CLI yoksa “Kur” düğmesine basın; terminal gerekmez.",
                "“Hesabı bağla” deyin; OpenAI'nin giriş sayfası tarayıcıda açılır.",
                "ChatGPT hesabınızla giriş yapın; Yaver bağlantıyı kendisi doğrular.",
            ],
        },
        {
            "id": "antigravity_acp",
            "providerId": "antigravity_acp",
            "apiService": "",
            "available": agy["usable"],
            "availability": agy["text"],
            "title": "Google hesabı / Google AI Pro (Antigravity · agy)",
            "costBadge": "Abonelik · ek API ücreti yok",
            "costTone": "accent",
            "summary": "Google hesabınızla Antigravity CLI (`agy`) üzerinden Gemini modellerini kullanır; hesabınızın (ör. Google AI Pro) kotasıyla çalışır, kullanım başına ücret alınmaz.",
            "url": "https://antigravity.google",
            "keyService": "",
            "steps": [
                "Antigravity CLI (`agy`) yoksa “Kur” düğmesine basın; terminal gerekmez.",
                "“Hesabı bağla” deyin; Google'ın giriş sayfası tarayıcıda açılır.",
                "Giriş yapın, istenirse doğrulama kodunu karttaki alana yapıştırın; Yaver bağlantıyı kendisi doğrular.",
            ],
        },
        {
            "id": "openai_api",
            "providerId": "openai_api",
            "apiService": "openai",
            "available": True,
            "availability": "API anahtarı gerekir",
            "title": "OpenAI API (kullandıkça öde)",
            "costBadge": "Ücretli · kullanım başına",
            "costTone": "warning",
            "summary": "ChatGPT aboneliğinden ayrıdır: her istek API hesabınızdan ücretlendirilir. Zorunlu değildir. Yaver bütçe sınırı uygular ve ücretli API'ye kendiliğinden geçmez.",
            "url": "https://platform.openai.com/api-keys",
            "keyService": "openai-api",
            "steps": [
                "platform.openai.com/api-keys adresinde bütçe sınırınızı belirleyin.",
                "'Create new secret key' ile bir anahtar oluşturup kopyalayın (sk-...).",
                "Bağlantı adımında anahtarı KWallet'a kaydedin ve 'Bağlan ve doğrula' deyin; anahtar düz metin dosyasına yazılmaz.",
            ],
        },
        {
            "id": "openrouter_free",
            "providerId": "openai_api",
            "apiService": "openrouter_free",
            "available": True,
            "availability": "Ücretsiz OpenRouter anahtarı gerekir",
            "title": "OpenRouter (yalnız ücretsiz modeller)",
            "costBadge": "Ücretsiz · sınırlı kota",
            "costTone": "success",
            "summary": "Yaver OpenRouter'da yalnız ':free' modelleri kullanır ve ücretli modele istek göndermez. Günlük istek sınırı vardır; ağır görevler için abonelik seçenekleri daha uygundur.",
            "url": "https://openrouter.ai/keys",
            "keyService": "openrouter-free",
            "steps": [
                "openrouter.ai/keys adresinde ücretsiz bir anahtar oluşturun (sk-or-...).",
                "Bağlantı adımında anahtarı KWallet'a kaydedin.",
                "'Bağlan ve doğrula' ile ücretsiz model listesini gerçek istekle doğrulayın.",
            ],
        },
        {
            "id": "search_free_paid",
            "providerId": "",
            "apiService": "",
            "available": True,
            "availability": "",
            "title": "İnternet araştırması (ücretsiz, isteğe bağlı anahtar)",
            "costBadge": "Ücretsiz hazır · isteğe bağlı API",
            "costTone": "success",
            "summary": "Yaver ek anahtar olmadan da ücretsiz çalışır (kamu SearXNG, Open-Meteo, Steam, Wikipedia, RSS). Daha yüksek hız ve kapsam için ücretsiz kotalı/ücretli arama anahtarları isteğe bağlı eklenebilir.",
            "url": "https://serper.dev",
            "keyService": "serper-search",
            "steps": [
                "Google (Serper): serper.dev → ücretsiz başlangıç kredisiyle API anahtarı alın.",
                "Brave Search: api.search.brave.com → ücretsiz/ücretli plandan abonelik anahtarı alın.",
                "Exa (dashboard.exa.ai) veya Tavily (app.tavily.com) anahtarlarını da KWallet'a kaydedebilirsiniz.",
            ],
        },
    ]


def run_operational_verification(
    *,
    profile_dir: Path,
    values: dict[str, Any],
    models_dir: Path | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Execute real non-mocked, non-Polkit, non-interactive operational self-checks."""
    from .audio.models import discover_models, stt_files, tts_files
    from .audio.pocket import find_python
    from .system_info import read_cpu_identity, software_info
    from .telemetry import TelemetryReader

    root = Path(project_root or _PROJECT)
    mdir = _effective_models_dir(root, models_dir)
    results: list[dict[str, Any]] = []

    def _add(check_id: str, title: str, status: str, detail: str, started: float) -> None:
        results.append({
            "id": check_id,
            "title": title,
            "status": status,  # "pass" | "warn" | "pending_manual" | "fail"
            "detail": detail,
            "durationMs": int(round((time.monotonic() - started) * 1000)),
        })

    # 1. Real Profile & SQLite write/read + 0600 permission check
    t0 = time.monotonic()
    probe_db = profile_dir / ".wizard-verify-probe.sqlite3"
    try:
        profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        conn = sqlite3.connect(str(probe_db), timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("CREATE TABLE IF NOT EXISTS probe (k TEXT PRIMARY KEY, v TEXT)")
            conn.execute("INSERT OR REPLACE INTO probe (k, v) VALUES ('ok', 'jarvis-verify')")
            conn.commit()
            row = conn.execute("SELECT v FROM probe WHERE k = 'ok'").fetchone()
        finally:
            conn.close()
        os.chmod(probe_db, 0o600)
        mode = stat.S_IMODE(probe_db.stat().st_mode)
        if row and row[0] == "jarvis-verify" and (mode & 0o077) == 0:
            _add("profile_sqlite", "Profil ve SQLite yazma/okuma (0600)", "pass",
                 f"WAL modunda yazma/okuma doğrulandı; izinler {oct(mode)} (yalnız sahip erişimi).", t0)
        else:
            _add("profile_sqlite", "Profil ve SQLite yazma/okuma (0600)", "fail",
                 f"Doğrulama satırı veya dosya izni beklenenden farklı ({oct(mode)}).", t0)
    except Exception as exc:
        _add("profile_sqlite", "Profil ve SQLite yazma/okuma (0600)", "fail", f"SQLite doğrulaması başarısız: {exc}", t0)
    finally:
        for suffix in ("", "-wal", "-shm"):
            Path(str(probe_db) + suffix).unlink(missing_ok=True)

    # 2. Real Hardware & OS Telemetry check
    t0 = time.monotonic()
    try:
        sw = software_info()
        cpu = read_cpu_identity()
        vm = psutil.virtual_memory()
        gpu = TelemetryReader().gpu()
        ram_gib = round(vm.total / (1024 ** 3), 1)
        _add(
            "system_telemetry",
            "Donanım ve sistem telemetrisi",
            "pass",
            f"{sw.get('distribution', 'Linux')} · {cpu.get('model', 'CPU')} · {ram_gib:.1f} GiB RAM · {gpu.get('name', 'GPU')}",
            t0,
        )
    except Exception as exc:
        _add("system_telemetry", "Donanım ve sistem telemetrisi", "fail", f"Donanım okuması başarısız: {exc}", t0)

    # 3. Real Bubblewrap (bwrap) sandbox probe
    t0 = time.monotonic()
    bwrap = shutil.which("bwrap")
    if not bwrap:
        _add("sandbox_bwrap", "Bubblewrap (bwrap) yalıtım testi", "warn",
             "bwrap bulunamadı; güvenli araç yalıtımı için `bubblewrap` paketi önerilir.", t0)
    else:
        try:
            proc = subprocess.run(
                [bwrap, "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
                 "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
                 "--unshare-net", "--die-with-parent", "/usr/bin/true"],
                capture_output=True, text=True, timeout=5.0, check=False,
            )
            if proc.returncode == 0:
                _add("sandbox_bwrap", "Bubblewrap (bwrap) yalıtım testi", "pass",
                     "Ağdan yalıtılmış salt okunur kullanıcı alanı kapsayıcısı başarıyla çalıştı.", t0)
            else:
                err = (proc.stderr or "").strip().splitlines()[-1:] or ["çıkış kodu " + str(proc.returncode)]
                _add("sandbox_bwrap", "Bubblewrap (bwrap) yalıtım testi", "fail",
                     f"bwrap denemesi başarısız: {err[0][:160]}", t0)
        except Exception as exc:
            _add("sandbox_bwrap", "Bubblewrap (bwrap) yalıtım testi", "fail", f"bwrap çalıştırılamadı: {exc}", t0)

    # 4. Real Guardian YARA-X compile/scan & feed integrity probe
    t0 = time.monotonic()
    if not _module("yara_x"):
        _add("guardian_yara", "Guardian tarama motoru (YARA-X)", "warn",
             "yara-x kurulu değil; Bileşenler adımından arayüz üzerinden kurulabilir.", t0)
    else:
        try:
            import yara_x
            compiler = yara_x.Compiler()
            compiler.add_source('rule jarvis_setup_probe { strings: $s = "jarvis-verify-ok" condition: $s }')
            rules = compiler.build()
            scan_res = rules.scan(b"jarvis-verify-ok")
            matched = [m.identifier for m in scan_res.matching_rules]
            feed_ok, feed_msg = _guardian_feed_ready(profile_dir)
            if "jarvis_setup_probe" in matched:
                _add(
                    "guardian_yara",
                    "Guardian tarama motoru (YARA-X)",
                    "pass" if feed_ok else "warn",
                    f"YARA-X kural derleme ve tarama doğrulandı · {feed_msg}",
                    t0,
                )
            else:
                _add("guardian_yara", "Guardian tarama motoru (YARA-X)", "fail",
                     "YARA-X test kuralı beklenen eşleşmeyi üretmedi.", t0)
        except Exception as exc:
            _add("guardian_yara", "Guardian tarama motoru (YARA-X)", "fail", f"YARA-X doğrulaması başarısız: {exc}", t0)

    # 5. Real Voice asset & PipeWire readiness (read-only; NEVER opens mic or speaker)
    t0 = time.monotonic()
    pw_ok = (Path(os.environ.get("XDG_RUNTIME_DIR", "/nonexistent")) / "pipewire-0").is_socket()
    discovered = discover_models(mdir)
    tts_candidate = str(values.get("ttsModel") or discovered.get("ttsModel") or (mdir / "tr_TR-dfki-medium.onnx"))
    stt_candidate = str(values.get("sttModel") or discovered.get("sttModel") or "")
    piper_valid = False
    try:
        tts_files(tts_candidate)
        piper_valid = True
    except Exception:
        piper_valid = False
    stt_valid = False
    if stt_candidate:
        try:
            stt_files(stt_candidate)
            stt_valid = True
        except Exception:
            stt_valid = False
    pocket_valid = find_python(values) is not None
    voice_parts = [
        "PipeWire: hazır" if pw_ok else "PipeWire: yok",
        "TTS: " + ("Pocket + Piper" if (pocket_valid and piper_valid) else ("Pocket" if pocket_valid else ("Piper" if piper_valid else "eksik"))),
        "Yerel Whisper: hazır" if stt_valid else "Yerel Whisper: model seçilmedi/eksik",
    ]
    voice_status = "pass" if (pw_ok and (piper_valid or pocket_valid)) else "warn"
    _add("voice_assets", "Ses dosyaları ve PipeWire (sessiz kontrol)", voice_status, " · ".join(voice_parts), t0)

    # 6. Real AI provider & keychain status (read-only; NO OAuth login triggered)
    t0 = time.monotonic()
    codex_ok = cli_setup.state("codex")["usable"]
    agy_ok = cli_setup.state("antigravity_acp")["usable"]
    secret_ok = bool(shutil.which("secret-tool"))
    openai_cfg = bool(values.get("openaiApiConfigured"))
    free_cfg = bool(values.get("openrouterFreeConfigured"))
    prov_parts = [
        f"Codex CLI: {'var' if codex_ok else 'yok'}",
        f"agy CLI: {'var' if agy_ok else 'yok'}",
        f"OpenAI API: {'kayıtlı' if openai_cfg else 'yok'}",
        f"OpenRouter: {'kayıtlı' if free_cfg else 'yok'}",
        f"KWallet (secret-tool): {'hazır' if secret_ok else 'yok'}",
        "hesap bağlantısı ayrıca 4. adımdaki gerçek testle doğrulanır",
    ]
    _add(
        "providers_status",
        "Yapay zekâ ve anahtar deposu durumu",
        "pass" if (secret_ok and (codex_ok or agy_ok or openai_cfg or free_cfg)) else "warn",
        " · ".join(prov_parts),
        t0,
    )

    # 7. Honest list of items requiring physical / Polkit / browser interaction
    t0 = time.monotonic()
    pending_items = [
        "Tarayıcı üzerinden ChatGPT (Codex) / Google AI Pro hesap girişi",
        "Fiziksel mikrofon kayıt ve hoparlör ses önizleme testi",
        "İlk masaüstü kontrolünde KDE 'Uzaktan Denetim' Portal onayı",
        "İsteğe bağlı sistem paketleri / kök yardımcıları için Polkit parolası",
    ]
    _add(
        "manual_pending",
        "Fiziksel / Polkit onayı bekleyen adımlar",
        "pending_manual",
        "Otomatik atlanmaz — bilgisayar başındayken elle onaylanır: " + "; ".join(pending_items) + ".",
        t0,
    )

    counts = {"pass": 0, "warn": 0, "pending_manual": 0, "fail": 0}
    for r in results:
        st = r["status"]
        if st in counts:
            counts[st] += 1

    return {
        "ranAt": _now_iso(),
        "items": results,
        "counts": counts,
        "ok": counts["fail"] == 0,
        "summary": (
            f"{counts['pass']} geçti · {counts['warn']} uyarı · "
            f"{counts['pending_manual']} elle onay bekliyor · {counts['fail']} başarısız"
        ),
    }


class SetupWizardBridge(QObject):
    changed = Signal()
    _workerUpdate = Signal()
    _versionsRead = Signal()
    installed = Signal(list)  # ids of what was just added, on the interface thread

    def __init__(
        self,
        preferences,
        *,
        fresh_profile: bool,
        isolated_profile: bool | None = None,
        models_dir: Path | None = None,
        project_root: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._prefs = preferences
        self._project_root = Path(project_root or _PROJECT)
        self._profile_dir = Path(preferences.path).parent
        if isolated_profile is None:
            try:
                self._isolated_profile = self._profile_dir.resolve() != (self._project_root / ".runtime").resolve()
            except OSError:
                self._isolated_profile = True
        else:
            self._isolated_profile = bool(isolated_profile)
        self._models_dir = Path(models_dir) if models_dir is not None else (
            (self._profile_dir / "models") if self._isolated_profile and not (self._project_root / ".models").is_dir() else (self._project_root / ".models")
        )
        self._store = WizardStateStore(self._profile_dir)
        self._state = self._store.load()
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._active_proc: subprocess.Popen | None = None
        self._install_busy = False
        self._install_progress = 0
        self._install_component = ""
        self._install_stage = ""
        self._verify_busy = False
        self._resumed = False
        self._paused_this_session = False
        self._setup_tried = False
        self._checks: list[dict[str, Any]] = []
        self._hardware: dict[str, Any] = {}
        self._verification: dict[str, Any] = self._state.get("lastVerification") or {}
        self._install_handlers: dict[str, Any] = {}

        self._new_components: list[str] = []
        self._workerUpdate.connect(self._on_worker_update, Qt.ConnectionType.QueuedConnection)
        self._versionsRead.connect(self.changed, Qt.ConnectionType.QueuedConnection)

        # Crash recovery: if a previous install transaction was interrupted mid-flight, roll it back cleanly now.
        if isinstance(self._state.get("activeTransaction"), dict):
            self._recover_interrupted_transaction()

        skip_env = os.environ.get("YAVER_SKIP_SETUP_WIZARD") == "1"
        has_in_progress = (
            self._store.exists()
            and self._state.get("status") == "in_progress"
            and not bool(self._prefs.values.get("setupCompleted"))
        )

        # A profile that already holds conversations or memories is an existing installation even when
        # preferences.json is missing (for example after the owner removed it): never force the wizard on it.
        if fresh_profile and not has_in_progress and profile_has_user_history(self._profile_dir):
            fresh_profile = False

        if has_in_progress and not self._state["reopened"] and profile_has_user_history(self._profile_dir):
            self._state["reopened"] = True  # has been using Yaver: the first setup must not lock this profile
            self._safe_save_state()

        if has_in_progress and not skip_env:
            self._resumed = True
            if not self._state.get("lastNotice"):
                self._state["lastNotice"] = f"Kurulum kaldığınız yerden (Adım {self._state['currentStep'] + 1}) devam ediyor."
                self._safe_save_state()
        elif fresh_profile:
            self._state["status"] = "in_progress"
            self._state["currentStep"] = 0
            self._safe_save_state()
            if self._prefs.values.get("ttsEngine") == "pocket" and not self.pocketAvailable:
                self._prefs.set(ttsEngine="piper")
        else:
            if not self._prefs.values.get("setupCompleted") and self._state["status"] != "skipped":
                self._prefs.set(setupCompleted=True)  # existing installation: never interrupt it

    def _allowed_rollback_roots(self) -> list[Path]:
        roots = [self._profile_dir, self._models_dir]
        if not self._isolated_profile:
            xdg_data = Path(os.environ.get("XDG_DATA_HOME", "") or (Path.home() / ".local/share"))
            roots.append(xdg_data / "applications")
            roots.append(xdg_data / "icons")
        return roots

    def _safe_save_state(self) -> None:
        try:
            self._store.save(self._state)
        except OSError:
            pass

    def _append_history(self, component_id: str, action: str, ok: bool, detail: str) -> None:
        entry = {
            "at": _now_iso(),
            "componentId": component_id,
            "action": action,
            "ok": bool(ok),
            "detail": str(detail)[:260],
        }
        hist = list(self._state.get("installHistory") or [])
        hist.append(entry)
        self._state["installHistory"] = hist[-_MAX_HISTORY:]

    def _recover_interrupted_transaction(self) -> None:
        tx = self._state.get("activeTransaction")
        if not isinstance(tx, dict):
            return
        comp_id = str(tx.get("componentId") or "unknown")
        ok, msg = execute_file_rollback(tx, allowed_roots=self._allowed_rollback_roots())
        self._state["activeTransaction"] = None
        comps = dict(self._state.get("components") or {})
        comps[comp_id] = {
            "status": "rolled_back",
            "updatedAt": _now_iso(),
            "error": "Önceki kurulum tamamlanmadan kapandı ve otomatik geri alındı.",
            "rollback": None,
        }
        self._state["components"] = comps
        self._state["lastNotice"] = f"Yarım kalan '{comp_id}' kurulumu güvenli biçimde geri alındı. {msg}"
        self._append_history(comp_id, "crash_rollback", ok, msg)
        self._safe_save_state()

    @Slot()
    def _on_worker_update(self) -> None:
        self._checks = self._build_catalog()
        self.changed.emit()
        if self._new_components and not self._install_busy:
            added, self._new_components = self._new_components, []
            self.installed.emit(added)

    def _build_catalog(self) -> list[dict[str, Any]]:
        return component_catalog(
            self._prefs.values,
            profile_dir=self._profile_dir,
            models_dir=self._models_dir,
            project_root=self._project_root,
            state=self._state,
            isolated_profile=self._isolated_profile,
        )

    # ---- Qt Properties ----

    @Property(bool, notify=changed)
    def needed(self) -> bool:
        return not (self._paused_this_session or self._state["status"] == "skipped" or self._prefs.values.get("setupCompleted"))

    @Property(bool, notify=changed)
    def firstSetup(self) -> bool:
        """The very first setup has only what Yaver cannot work without and no way around it; the full wizard is for later."""
        return self.needed and not self._state.get("reopened")

    def _setup_missing(self) -> list[tuple[str, str, str, bool]]:
        """(group, id, label, can be installed here) for everything the first setup still lacks."""
        rows, gone = {row["id"]: row for row in self._checks}, system_packages.missing()
        out = []
        for group, ids, needs in SETUP_PARTS:
            for cid in ids:
                row = rows.get(cid)
                if row and not row["ok"] and (self.installProfile == "normal" or cid in SETUP_MINIMAL):
                    out.append((group, cid, row["label"], bool(row["installable"] and not row["requiresPolkit"])))
            out += [(group, need, system_packages.NEEDS[need][0], system_packages.can_install(need)) for need in needs
                    if need in gone and (self.installProfile == "normal" or need in SETUP_MINIMAL)]
        return out

    @Property("QVariantList", notify=changed)
    def setupParts(self) -> list[dict[str, Any]]:
        missing, system = self._setup_missing(), self._install_component == "system_base"
        out = []
        for group, ids, needs in SETUP_PARTS:
            mine = [m for m in missing if m[0] == group]
            working = self._install_busy and any(m[1] == self._install_component or (system and m[1] in needs) for m in mine)
            out.append({"name": group, "state": "done" if not mine else "working" if working else "waiting" if self._install_busy
                        else "manual" if not any(m[3] for m in mine) else "failed" if self._setup_tried else "missing", "missing": [m[2] for m in mine]})
        return out

    def _by_hand(self) -> list[str]:
        """System parts that cannot be installed from here, such as on a Debian without pkexec, or could not be when it was tried."""
        return [m[1] for m in self._setup_missing() if m[1] in system_packages.NEEDS and (self._setup_tried or not m[3])]

    @Property(str, notify=changed)
    def setupCommand(self) -> str:
        """One line for a terminal; empty where the package names are not known."""
        return system_packages.command_for(self._by_hand())

    @Property(str, notify=changed)
    def setupHelp(self) -> str:
        """What is missing and how to get it, so that nobody is left in front of a button that cannot help."""
        needs = self._by_hand()
        if not needs:
            return ""
        what, must = system_packages.look_for(needs), " Anahtar deposu olmadan kurulum sürdürülemez." if "keys" in needs else ""
        if self.setupCommand:
            return f"Eksik paketler: {what}. Bir terminalde şunu çalıştır, sonra yeniden denetle. Yönetici yetkin yoksa bilgisayarın yöneticisinden iste.{must}"
        return f"Bu dağıtımın paket adlarını Yaver bilmiyor. Eksik programlar: {what}. Dağıtımının yazılım merkezinden kur, sonra yeniden denetle.{must}"

    @Property(bool, notify=changed)
    def setupPartsReady(self) -> bool:
        """Installed, or tried and only parts are left that Yaver runs without; those are named on the last page."""
        if self._install_busy:
            return False
        left = self._setup_missing()
        if any(m[1] in SETUP_CORE for m in left):
            return False
        return self._setup_tried or not any(m[3] for m in left)

    @Slot()
    def installSetupParts(self) -> None:
        if self._install_busy:
            return
        self._setup_tried = True
        if self.installProfile == "normal":
            self.installRecommendedMissing()
            return
        needs = [m[1] for m in self._setup_missing() if m[3] and m[1] in system_packages.NEEDS]
        if needs:
            self._start_install_thread([{"id": "system_base", "label": "Sistem parçaları", "actionType": "system_base", "needs": needs}])
        else:
            self.refresh()

    @Property(bool, notify=changed)
    def resumed(self) -> bool:
        return self._resumed

    @Property("QVariantList", constant=True)
    def stepTitles(self) -> list[str]:
        return list(STEP_TITLES)

    @Property("QVariantList", constant=True)
    def searchGuides(self) -> list[dict[str, str]]:
        return [dict(g) for g in SEARCH_GUIDES]

    @Property(str, constant=True)
    def searchPriceDate(self) -> str:
        return PRICE_DATE

    @Property(str, constant=True)
    def laterInstallHint(self) -> str:
        return later_install_hint()

    @Property(bool, constant=True)
    def sourceCheckout(self) -> bool:
        return is_source_checkout()

    @Property(str, constant=True)
    def appVersion(self) -> str:
        return str(APP_VERSION)

    @Property(str, constant=True)
    def licenseSummary(self) -> str:
        lic_path = self._project_root / "LICENSE"
        head = ""
        if lic_path.is_file():
            try:
                head = "\n".join(lic_path.read_text(encoding="utf-8", errors="replace").splitlines()[:24]).strip()
            except OSError:
                head = ""
        intro = (
            "Yaver Linux — Özgür ve Açık Kaynak Yazılım\n"
            "Lisans: GNU Genel Kamu Lisansı v3 veya sonrası (GPL-3.0-or-later)\n"
            "Geliştirici: Enes Yücel\n\n"
            "Bu program özgür yazılımdır: Özgür Yazılım Vakfı tarafından yayımlanan GNU Genel Kamu Lisansı "
            "(3. sürüm veya isteğinize bağlı olarak sonraki herhangi bir sürüm) koşulları altında yeniden "
            "dağıtabilir ve/veya değiştirebilirsiniz. Hiçbir garanti verilmez."
        )
        return (intro + "\n\n---\n\n" + head) if head else intro

    @Property(str, constant=True)
    def releaseNotesSummary(self) -> str:
        cl_path = self._project_root / "CHANGELOG.md"
        if cl_path.is_file():
            try:
                lines = cl_path.read_text(encoding="utf-8", errors="replace").splitlines()
                out: list[str] = []
                capturing = False
                for line in lines:
                    if line.startswith("## ["):
                        if capturing:
                            break
                        if f"[{APP_VERSION}]" in line:
                            capturing = True
                    if capturing:
                        if line.startswith("### Teknik ayrıntılar"):
                            break
                        out.append(line)
                text = "\n".join(out).strip()
                if text:
                    return text
            except OSError:
                pass
        return f"Yaver Linux v{APP_VERSION}\n\n• Kurulum sihirbazı, MK v1 masaüstü kontrolü, Muhafız ve KDE Plasma Wayland entegrasyonu."

    @Property(int, notify=changed)
    def currentStep(self) -> int:
        return int(self._state.get("currentStep", 0))

    @Property("QVariantList", notify=changed)
    def completedSteps(self) -> list[int]:
        return list(self._state.get("completedSteps") or [])

    @Property(bool, notify=changed)
    def pocketAvailable(self) -> bool:
        from .audio.pocket import find_python
        return find_python(self._prefs.values) is not None

    @Property("QVariantList", notify=changed)
    def checks(self) -> list[dict[str, Any]]:
        return list(self._checks)

    @Property("QVariantMap", notify=changed)
    def hardwareInfo(self) -> dict[str, Any]:
        return dict(self._hardware)

    @Property("QVariantList", notify=changed)
    def hardwareCards(self) -> list[dict[str, Any]]:
        return list(self._hardware.get("summaryCards") or [])

    @Property("QVariantList", notify=changed)
    def providerGuides(self) -> list[dict[str, Any]]:
        return provider_guides()

    @Property("QVariantMap", notify=changed)
    def providerClis(self) -> dict[str, Any]:
        """The two subscription programs: what is installed, what is running for them now and how the last attempt ended."""
        done = self._state.get("components") or {}
        return {pid: {**cli_setup.state(pid), "installing": self._install_component == pid,
                      "error": str((done.get(pid) or {}).get("error") or "")} for pid in cli_setup.CLIS}

    @Slot()
    def readProviderVersions(self) -> None:
        def read() -> None:
            for pid in cli_setup.CLIS:
                cli_setup.read_version(pid)
            try:
                self._versionsRead.emit()
            except RuntimeError:
                pass  # the window closed meanwhile

        threading.Thread(target=read, name="yaver-cli-versions", daemon=True).start()

    @Slot(str)
    def installProvider(self, provider: str) -> None:
        if not self._install_busy and provider in cli_setup.CLIS:
            self._start_install_thread([{"id": provider, "label": cli_setup.CLIS[provider]["label"], "actionType": "provider_cli"}])

    @Slot(str)
    def installSystemPackage(self, need: str) -> None:
        """Reached only by a physical press on a consent button; the system then asks for the password itself."""
        if not self._install_busy and need in system_packages.NEEDS and system_packages.can_install(need):
            self._start_install_thread([{"id": need, "label": system_packages.NEEDS[need][0], "actionType": "system_package"}])

    @Property("QStringList", notify=changed)
    def missingParts(self) -> list[str]:
        """What the chosen installation still lacks; the last page names it instead of calling the setup complete."""
        rows = [row["label"] for row in self._build_catalog() if row["tier"] == "required" and not row["ok"] and row["id"] not in system_packages.NEEDS]
        return rows + [system_packages.NEEDS[need][0] for need in system_packages.missing()
                       if self.installProfile == "normal" or need in SETUP_MINIMAL]

    @Property(bool, notify=changed)
    def installBusy(self) -> bool:
        return self._install_busy

    @Property(int, notify=changed)
    def installProgress(self) -> int:
        return self._install_progress

    @Property(str, notify=changed)
    def installComponent(self) -> str:
        return self._install_component

    @Property(str, notify=changed)
    def installStage(self) -> str:
        return self._install_stage

    @Property(str, notify=changed)
    def lastError(self) -> str:
        return str(self._state.get("lastError") or "")

    @Property(str, notify=changed)
    def lastNotice(self) -> str:
        return str(self._state.get("lastNotice") or "")

    @Property("QVariantList", notify=changed)
    def installHistory(self) -> list[dict[str, Any]]:
        return list(reversed(self._state.get("installHistory") or []))[:10]

    @Property(bool, notify=changed)
    def verifyBusy(self) -> bool:
        return self._verify_busy

    @Property("QVariantMap", notify=changed)
    def verificationResult(self) -> dict[str, Any]:
        return dict(self._verification)

    @Property("QVariantList", notify=changed)
    def verificationItems(self) -> list[dict[str, Any]]:
        return list(self._verification.get("items") or [])

    @Property(str, notify=changed)
    def stateFilePath(self) -> str:
        return str(self._store.path)

    # ---- Navigation, Persistence & Lifecycle Slots ----

    @Slot()
    def refresh(self) -> None:
        self._hardware = detect_system_hardware()
        self._checks = self._build_catalog()
        self.changed.emit()

    @Slot(int)
    def setStep(self, step: int) -> None:
        clamped = max(0, min(_STEP_COUNT - 1, int(step)))
        prev = int(self._state.get("currentStep", 0))
        completed = set(self._state.get("completedSteps") or [])
        if clamped > prev:
            completed.add(prev)
        if clamped != prev and self._state.get("lastNotice"):
            self._state["lastNotice"] = ""
        self._state["currentStep"] = clamped
        self._state["completedSteps"] = sorted(completed)
        if self._state.get("status") != "completed":
            self._state["status"] = "in_progress"
        self._safe_save_state()
        self.changed.emit()

    @Slot(str, str, bool, bool, str, result="QVariantMap")
    def connectionSummary(self, provider: str, test_state: str, authenticated: bool, service_ready: bool, api_service: str) -> dict[str, Any]:
        return connection_summary(provider, test_state, authenticated, service_ready, api_service)

    @Slot()
    def pauseForLater(self) -> None:
        """Close the wizard temporarily while preserving exact step and progress for resume."""
        self._paused_this_session = True
        self._state["status"] = "in_progress"
        self._state["lastNotice"] = f"İlerleme kaydedildi (Adım {self.currentStep + 1}). Bir sonraki açılışta buradan devam edersiniz."
        self._safe_save_state()
        self.changed.emit()

    @Slot()
    def skip(self) -> None:
        """"Atla" in the full wizard: it does not open by itself again, but the setup is not called completed.
        The first setup has no way around it."""
        if self.firstSetup:
            return
        self._state["status"] = "skipped"
        self._state["lastError"] = ""
        self._safe_save_state()
        self.changed.emit()

    @Slot()
    def finish(self) -> None:
        completed = set(self._state.get("completedSteps") or [])
        completed.add(self.currentStep)
        self._state["completedSteps"] = sorted(completed)
        self._state["status"] = "completed"
        self._state["reopened"] = False
        self._state["lastError"] = ""
        self._safe_save_state()
        self._prefs.set(setupCompleted=True)
        self._resumed = False
        self._paused_this_session = False
        self.changed.emit()

    @Slot()
    def reopen(self) -> None:
        self._paused_this_session = False
        self._state["status"] = "in_progress"
        self._state["reopened"] = True
        self._safe_save_state()
        self._prefs.set(setupCompleted=False)
        self.refresh()

    @Slot()
    def clearNotices(self) -> None:
        self._state["lastError"] = ""
        self._state["lastNotice"] = ""
        self._safe_save_state()
        self.changed.emit()

    @Slot(str)
    def setNotice(self, message: str) -> None:
        txt = str(message or "").strip()[:400]
        self._state["lastNotice"] = txt
        self._safe_save_state()
        self.changed.emit()

    @Slot(str)
    def copyCommand(self, command: str) -> None:
        txt = str(command or "").strip()
        if not txt:
            return
        try:
            from PySide6.QtGui import QGuiApplication
            cb = QGuiApplication.clipboard()
            if cb is not None:
                cb.setText(txt)
                self._state["lastNotice"] = "Komut panoya kopyalandı (Yaver otomatik sudo çalıştırmaz)."
                self._safe_save_state()
                self.changed.emit()
        except Exception:
            pass

    # ---- Safe User-Space Component Install, Cancel & Rollback ----

    def _find_component(self, comp_id: str) -> dict[str, Any] | None:
        catalog = self._checks or self._build_catalog()
        for item in catalog:
            if item["id"] == comp_id:
                return item
        return None

    @Slot(str)
    def installComponentById(self, comp_id: str) -> None:
        comp_id = str(comp_id or "").strip()
        if self._install_busy:
            return
        item = self._find_component(comp_id)
        if item is None:
            self._state["lastError"] = f"Bilinmeyen bileşen: {comp_id}"
            self._safe_save_state()
            self.changed.emit()
            return
        if item.get("requiresPolkit") or not item.get("installable"):
            self._state["lastError"] = (
                f"'{item['label']}' otomatik kurulamaz; sistem yetkilendirmesi (Polkit) veya elle işlem gerektirir."
            )
            self._safe_save_state()
            self.changed.emit()
            return
        self._start_install_thread([item])

    @Property(str, notify=changed)
    def installProfile(self) -> str:
        prof = str(self._state.get("installProfile") or "normal")
        return prof if prof in ("normal", "minimal") else "normal"

    @Slot(str)
    def setInstallProfile(self, kind: str) -> None:
        """Selects 'normal' or 'minimal' profile preference without starting installation yet."""
        if self._install_busy or kind not in ("normal", "minimal"):
            return
        self._state["installProfile"] = kind
        self._safe_save_state()
        self.changed.emit()

    @Slot(str)
    def chooseProfile(self, kind: str) -> None:
        """"normal" adds everything standard that is missing; "minimal" adds nothing now. Either can be chosen again later."""
        if self._install_busy or kind not in ("normal", "minimal"):
            return
        self._state["installProfile"] = kind
        if kind == "normal":
            self._safe_save_state()
            self.installRecommendedMissing()
            return
        self._state["lastNotice"] = "Minimal kurulum seçildi. Eksik bileşenleri istediğinizde bu adımdan ekleyebilirsiniz."
        self._state["lastError"] = ""
        self._safe_save_state()
        self.changed.emit()

    @Slot()
    def installRecommendedMissing(self) -> None:
        if self._install_busy:
            return
        catalog = self._build_catalog()
        targets = [
            item for item in catalog
            if item["tier"] == "recommended"
            and not item["ok"]
            and item["installable"]
            and not item["requiresPolkit"]
        ]
        # Sistem paketleri tek seferde kurulur: parola sistemin kendi penceresinde bir kez istenir.
        needs = [need for need in system_packages.missing() if system_packages.can_install(need)]
        if needs:
            targets.append({"id": "system_base", "label": "Sistem parçaları", "actionType": "system_base", "needs": needs})
        if not targets:
            self._state["lastNotice"] = "Eksik kullanıcı alanı önerilen bileşen yok."
            self._state["lastError"] = ""
            self._safe_save_state()
            self.changed.emit()
            return
        self._start_install_thread(targets)

    @Slot()
    def cancelInstall(self) -> None:
        if not self._install_busy:
            return
        self._cancel_event.set()
        proc = self._active_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        self._install_stage = "İptal ediliyor ve değişiklikler geri alınıyor…"
        self.changed.emit()

    @Slot(str)
    def rollbackComponent(self, comp_id: str) -> None:
        comp_id = str(comp_id or "").strip()
        if self._install_busy:
            return
        comps = dict(self._state.get("components") or {})
        rec = comps.get(comp_id) or {}
        rb = rec.get("rollback")
        if not isinstance(rb, dict):
            self._state["lastError"] = f"'{comp_id}' için kayıtlı geri alma noktası bulunamadı."
            self._safe_save_state()
            self.changed.emit()
            return
        ok, msg = execute_file_rollback(rb, allowed_roots=self._allowed_rollback_roots())
        comps[comp_id] = {
            "status": "rolled_back" if ok else "rollback_failed",
            "updatedAt": _now_iso(),
            "error": "" if ok else msg,
            "rollback": None if ok else rb,
        }
        self._state["components"] = comps
        self._state["lastError"] = "" if ok else msg
        self._state["lastNotice"] = msg if ok else ""
        self._append_history(comp_id, "rollback", ok, msg)
        self._safe_save_state()
        self._checks = self._build_catalog()
        self.changed.emit()

    def _start_install_thread(self, targets: list[dict[str, Any]]) -> None:
        self._cancel_event.clear()
        self._install_busy = True
        self._install_progress = 2
        self._install_component = targets[0]["id"]
        self._install_stage = f"Hazırlanıyor: {targets[0]['label']}…"
        self._state["lastError"] = ""
        self._state["lastNotice"] = ""
        self._safe_save_state()
        self.changed.emit()

        def _worker() -> None:
            total = len(targets)
            installed_labels: list[str] = []
            errors: list[str] = []
            try:
                for idx, item in enumerate(targets):
                    if self._cancel_event.is_set():
                        self._state["lastNotice"] = "Kurulum kullanıcı tarafından iptal edildi."
                        break
                    base_pct = int((idx / total) * 100)
                    span_pct = max(1, int(100 / total))
                    self._install_component = item["id"]
                    self._install_progress = max(5, base_pct + 5)
                    self._install_stage = f"Kuruluyor ({idx + 1}/{total}): {item['label']}…"
                    self._workerUpdate.emit()

                    ok, msg = self._run_single_install(
                        item,
                        progress_cb=lambda frac, text: self._emit_progress(
                            min(98, base_pct + int(frac * span_pct)), text
                        ),
                    )
                    if ok:
                        installed_labels.append(item["label"])
                        self._new_components.append(item["id"])
                    else:
                        errors.append(msg)  # the others do not depend on it
                if errors or (installed_labels and not self._cancel_event.is_set()):
                    if installed_labels:
                        self._state["lastNotice"] = "Kuruldu: " + ", ".join(installed_labels) + "."
                    self._state["lastError"] = " · ".join(errors)
                    self._safe_save_state()
            finally:
                self._active_proc = None
                self._install_busy = False
                self._install_progress = 100 if not self._state.get("lastError") and not self._cancel_event.is_set() else 0
                self._install_component = ""
                self._install_stage = ""
                self._workerUpdate.emit()

        t = threading.Thread(target=_worker, name="jarvis-wizard-install", daemon=True)
        t.start()

    def _emit_progress(self, pct: int, stage: str) -> None:
        self._install_progress = max(0, min(100, int(pct)))
        self._install_stage = str(stage)[:180]
        self._workerUpdate.emit()

    def _begin_file_transaction(self, comp_id: str, planned_paths: list[Path]) -> dict[str, Any]:
        ts = int(time.time() * 1000)
        backup_dir = self._store.rollback_root / f"{comp_id}-{ts}"
        backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        backups: dict[str, str] = {}
        created: list[str] = []
        for idx, target in enumerate(planned_paths):
            if target.is_file():
                bfile = backup_dir / f"{idx}-{target.name}"
                shutil.copy2(target, bfile)
                os.chmod(bfile, 0o600)
                backups[str(target)] = str(bfile)
            else:
                created.append(str(target))
        tx = {
            "componentId": comp_id,
            "startedAt": _now_iso(),
            "backupDir": str(backup_dir),
            "backups": backups,
            "createdPaths": created,
            "tempPaths": [],
        }
        self._state["activeTransaction"] = tx
        self._safe_save_state()
        return tx

    def _commit_transaction(self, comp_id: str, tx: dict[str, Any] | None, detail: str) -> None:
        self._state["activeTransaction"] = None
        comps = dict(self._state.get("components") or {})
        comps[comp_id] = {
            "status": "installed",
            "updatedAt": _now_iso(),
            "error": "",
            "rollback": tx,
        }
        self._state["components"] = comps
        self._append_history(comp_id, "install", True, detail)
        self._safe_save_state()

    def _abort_transaction(self, comp_id: str, tx: dict[str, Any] | None, reason: str) -> str:
        rb_msg = ""
        if isinstance(tx, dict):
            rb_ok, rb_msg = execute_file_rollback(tx, allowed_roots=self._allowed_rollback_roots())
            self._append_history(comp_id, "rollback", rb_ok, rb_msg)
        self._state["activeTransaction"] = None
        comps = dict(self._state.get("components") or {})
        comps[comp_id] = {
            "status": "failed",
            "updatedAt": _now_iso(),
            "error": reason[:300],
            "rollback": None,
        }
        self._state["components"] = comps
        full_msg = f"{reason} {rb_msg}".strip()
        self._append_history(comp_id, "install", False, full_msg)
        self._safe_save_state()
        return full_msg

    def _run_single_install(self, item: dict[str, Any], *, progress_cb) -> tuple[bool, str]:
        comp_id = item["id"]
        action = str(item.get("actionType") or "")
        custom = self._install_handlers.get(comp_id)
        if callable(custom):
            return custom(item, progress_cb)

        if action == "desktop_entry":
            return self._install_desktop_entry(comp_id, progress_cb)
        if action == "piper_model":
            return self._install_piper_model(comp_id, progress_cb)
        if action == "whisper_model":
            return self._install_whisper_model(comp_id, progress_cb)
        if action == "computer_use":
            return self._install_computer_use(comp_id, progress_cb)
        if action == "wakeword_models":
            return self._install_wakeword_models(comp_id, progress_cb)
        if action == "guardian_feeds":
            return self._install_guardian_feeds(comp_id, progress_cb)
        if action in ("provider_cli", "system_package"):
            ok, said = (cli_setup.install(comp_id, progress_cb, self._cancel_event.is_set) if action == "provider_cli"
                        else system_packages.install(comp_id, progress_cb))
            if ok:
                self._commit_transaction(comp_id, None, said)
                return True, said
            return False, self._abort_transaction(comp_id, None, said)
        if action == "system_base":
            ok, said = system_packages.install_all(list(item["needs"]), progress_cb)
            if ok:
                self._commit_transaction(comp_id, None, said)
                return True, said
            return False, self._abort_transaction(comp_id, None, said)
        if action == "pip_extra":
            return self._install_pip_extra(comp_id, str(item.get("extra") or ""), progress_cb)
        return False, f"'{item['label']}' için desteklenen otomatik kurulum yöntemi yok."

    def _install_desktop_entry(self, comp_id: str, progress_cb) -> tuple[bool, str]:
        data_home = (self._profile_dir / "xdg-data") if self._isolated_profile else Path(
            os.environ.get("XDG_DATA_HOME", "") or (Path.home() / ".local/share")
        )
        desktop_dst = data_home / "applications" / "yaver-linux.desktop"
        icon_dst = data_home / "icons/hicolor/512x512/apps" / "yaver-linux.png"
        tx = self._begin_file_transaction(comp_id, [desktop_dst, icon_dst])
        try:
            progress_cb(0.35, "KDE menü başlatıcısı oluşturuluyor…")
            if self._cancel_event.is_set():
                return False, self._abort_transaction(comp_id, tx, "Kurulum iptal edildi.")
            from .desktop_entry import install_user_desktop
            d_path, i_path = install_user_desktop(data_home=data_home)
            progress_cb(0.9, "Masaüstü dosyası doğrulanıyor…")
            if not (d_path.is_file() and i_path.is_file()):
                return False, self._abort_transaction(comp_id, tx, "Masaüstü başlatıcı dosyaları doğrulanamadı.")
            self._commit_transaction(comp_id, tx, f"KDE başlatıcısı kuruldu: {d_path.name}")
            return True, f"KDE başlatıcısı kuruldu ({d_path})."
        except Exception as exc:
            return False, self._abort_transaction(comp_id, tx, f"KDE başlatıcısı kurulamadı: {exc}")

    def _install_piper_model(self, comp_id: str, progress_cb) -> tuple[bool, str]:
        from .model_assets import PIPER_TR
        return self._install_assets(comp_id, PIPER_TR, progress_cb)

    def _install_whisper_model(self, comp_id: str, progress_cb) -> tuple[bool, str]:
        from .model_assets import WHISPER_BASE
        return self._install_assets(comp_id, WHISPER_BASE, progress_cb)

    def _install_assets(self, comp_id: str, assets, progress_cb) -> tuple[bool, str]:
        from . import model_assets

        tx = self._begin_file_transaction(comp_id, model_assets.paths(assets, self._models_dir))

        def temporary(path: Path) -> None:
            tx["tempPaths"].append(str(path))
            self._state["activeTransaction"] = tx
            self._safe_save_state()

        try:
            model_assets.fetch(assets, self._models_dir, progress=progress_cb, cancelled=self._cancel_event.is_set,
                               temporary=temporary, opener=urllib.request.urlopen)
            self._commit_transaction(comp_id, tx, f"{assets.label} SHA-256 ile doğrulandı ve kuruldu.")
            return True, f"{assets.label} kuruldu."
        except model_assets.Cancelled:
            return False, self._abort_transaction(comp_id, tx, "İndirme iptal edildi.")
        except Exception as exc:
            return False, self._abort_transaction(comp_id, tx, f"{assets.label} kurulamadı: {exc}")

    def _install_computer_use(self, comp_id: str, progress_cb) -> tuple[bool, str]:
        from .component_updates import ComponentUpdates

        try:
            progress_cb(0.2, "Doğrulanmış masaüstü kontrol motoru indiriliyor (~15 MB)…")
            updates = ComponentUpdates(self._profile_dir, root=self._project_root / ".tools" / "computer-use")
            version = updates.install_first() if updates.first_install_available() else ""
            self._commit_transaction(comp_id, None, "Masaüstü kontrol motoru özeti ve kum havuzu denetimiyle kuruldu.")
            return True, f"Masaüstü kontrol motoru kuruldu ({version})." if version else "Masaüstü kontrol motoru zaten kurulu."
        except Exception as exc:
            return False, self._abort_transaction(comp_id, None, f"Masaüstü kontrol motoru kurulamadı: {exc}")

    def _install_wakeword_models(self, comp_id: str, progress_cb) -> tuple[bool, str]:
        from .audio.wake_word import install_openwakeword_models, wakeword_model_dir

        wdir = wakeword_model_dir(self._models_dir)
        planned = [wdir / name for name in ("melspectrogram.onnx", "embedding_model.onnx", "yaver_uyan_v0.1.onnx")]
        tx = self._begin_file_transaction(comp_id, planned)
        try:
            progress_cb(0.25, "openWakeWord ONNX modelleri indiriliyor (~2,6 MB)…")
            if self._cancel_event.is_set():
                return False, self._abort_transaction(comp_id, tx, "Kurulum iptal edildi.")
            res = install_openwakeword_models(self._models_dir, timeout=30.0)
            if not res.get("ok"):
                return False, self._abort_transaction(comp_id, tx, str(res.get("error") or "Uyandırma modelleri kurulamadı."))
            progress_cb(0.95, "Modeller doğrulandı.")
            self._commit_transaction(comp_id, tx, "openWakeWord ONNX modelleri kuruldu.")
            return True, "Uyandırma kelimesi modelleri kuruldu."
        except Exception as exc:
            return False, self._abort_transaction(comp_id, tx, f"Uyandırma modelleri kurulamadı: {exc}")

    def _install_guardian_feeds(self, comp_id: str, progress_cb) -> tuple[bool, str]:
        from .agent.guardian_feeds import GuardianFeedManager

        try:
            progress_cb(0.25, "Guardian tehdit kuralları senkronize ediliyor…")
            if self._cancel_event.is_set():
                return False, "Tehdit akışı güncellemesi iptal edildi."
            res = GuardianFeedManager(self._profile_dir).update_feeds(force=True, allow_network=True)
            if (res.get("ok") or res.get("offline_fallback")) and _guardian_feed_ready(self._profile_dir)[0]:
                msg = str(res.get("summary_tr") or "Guardian tehdit veritabanı güncellendi.")
                self._commit_transaction(comp_id, None, msg)
                return True, msg
            err = str(res.get("error") or res.get("summary_tr") or "Guardian tehdit akışı güncellenemedi.")
            return False, self._abort_transaction(comp_id, None, err)
        except Exception as exc:
            return False, self._abort_transaction(comp_id, None, f"Guardian tehdit veritabanı güncellenemedi: {exc}")

    def _install_pip_extra(self, comp_id: str, extra: str, progress_cb) -> tuple[bool, str]:
        if sys.prefix == sys.base_prefix:
            return False, "Sistem Python ortamına doğrudan paket kurulmaz; lütfen Yaver sanal ortamı (.venv) kullanın."
        if extra not in ("voice", "web", "ocr", "browser", "guardian", "documents"):
            return False, f"Desteklenmeyen eklenti grubu: {extra}"

        before_pkgs = {d.metadata["Name"].lower(): d.version for d in importlib_metadata.distributions() if d.metadata.get("Name")}
        progress_cb(0.2, f"Python eklentisi kuruluyor: [{extra}]…")
        # An environment made by uv has no pip of its own.
        uv = "" if _module("pip") else (shutil.which("uv") or "")
        if not uv and not _module("pip"):
            return False, self._abort_transaction(comp_id, None, "Bu ortamda pip veya uv bulunamadı; `./kur.sh --normal` komutunu çalıştırın.")
        tool = [uv, "pip"] if uv else [sys.executable, "-m", "pip"]
        flags = ["--quiet", "--python", sys.executable] if uv else ["--no-input", "--disable-pip-version-check"]
        # A wheel installation has no source at its root: the installed package's own extra is asked for.
        source = (self._project_root / "pyproject.toml").is_file()
        cmd = [*tool, "install", *flags, f"yaver-linux[{extra}]"]
        locked = None
        try:
            if source:  # the same rule as kur.sh: only archives whose sha256 is recorded in packaging/kilit
                fd, name = tempfile.mkstemp(prefix="yaver-kilit-", suffix=".txt")
                os.close(fd)
                locked = Path(name)
                pick = subprocess.run([sys.executable, str(self._project_root / "tools/locked_requirements.py"), "--extras", extra, "--output", name],
                                      capture_output=True, text=True, timeout=60, check=False)
                if pick.returncode != 0:
                    return False, self._abort_transaction(comp_id, None, f"Eklenti kurulamadı ({extra}): paket kilidi okunamadı.")
                cmd = [*tool, "install", *flags, "--require-hashes", "--no-deps", "--only-binary", ":all:", "-r", name]
                if pick.stdout.strip() == "0":
                    cmd = [sys.executable, "-c", ""]  # every package is already there; only the look below is left
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self._active_proc = proc
            ticks = 0
            while proc.poll() is None:
                if self._cancel_event.is_set():
                    proc.terminate()
                    break
                ticks += 1
                if ticks % 4 == 0:
                    frac = min(0.88, 0.22 + ticks * 0.02)
                    progress_cb(frac, f"[{extra}] paketleri indiriliyor ve kuruluyor…")
                time.sleep(0.15)
            _, stderr = proc.communicate(timeout=15)
            self._active_proc = None
            if self._cancel_event.is_set() or proc.returncode != 0:
                after_pkgs = {d.metadata["Name"].lower(): d.version for d in importlib_metadata.distributions() if d.metadata.get("Name")}
                added = sorted(set(after_pkgs) - set(before_pkgs))
                if added:
                    subprocess.run([*tool, "uninstall", *(["--python", sys.executable] if uv else ["-y"]), *added], capture_output=True, text=True, timeout=60, check=False)
                err_tail = (stderr or "").strip().splitlines()[-1:] or ["Kurulum iptal edildi veya hata verdi."]
                return False, self._abort_transaction(comp_id, None, f"Eklenti kurulamadı ({extra}): {err_tail[0][:180]}")
            if source:
                progress_cb(0.95, f"[{extra}] deneniyor…")
                if problem := self._extra_problem(extra):
                    return False, self._abort_transaction(comp_id, None, f"Eklenti kuruldu ama çalışmıyor: {problem}")
                self._remember_extra(extra)
            self._commit_transaction(comp_id, None, f"Python eklentisi [{extra}] kullanıcı ortamına kuruldu.")
            return True, f"[{extra}] bileşeni kuruldu."
        except Exception as exc:
            self._active_proc = None
            return False, self._abort_transaction(comp_id, None, f"Python kurulumu başarısız: {exc}")
        finally:
            if locked:
                locked.unlink(missing_ok=True)

    def _extra_problem(self, extra: str) -> str:
        """Loads it in a process of its own; what was just installed must work, not only be there."""
        look = subprocess.run([sys.executable, "-m", "yaver_linux.install_check", extra], capture_output=True, text=True, timeout=180, check=False,
                              env={**os.environ, "PYTHONPATH": str(self._project_root / "src")})
        return look.stdout.strip()[:200] if look.returncode == 0 else f"{extra} denetlenemedi"

    def _remember_extra(self, extra: str) -> None:
        """`kur.sh --guncelle` updates only the features recorded here."""
        record = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "yaver-linux/installed-extras"
        if self._isolated_profile or not record.is_file():
            return
        names = [e for e in record.read_text(encoding="utf-8").strip().split(",") if e]
        if extra not in names:
            fresh = record.with_name(".installed-extras.new")
            fresh.write_text(",".join([*names, extra]) + "\n", encoding="utf-8")
            os.replace(fresh, record)

    # ---- Final Stage: Real Operational Verification ----

    @Slot()
    def runVerification(self) -> None:
        if self._verify_busy:
            return
        self._verify_busy = True
        self.changed.emit()

        def _worker() -> None:
            try:
                res = run_operational_verification(
                    profile_dir=self._profile_dir,
                    values=dict(self._prefs.values),
                    models_dir=self._models_dir,
                    project_root=self._project_root,
                )
                self._verification = res
                self._state["lastVerification"] = res
                self._safe_save_state()
            finally:
                self._verify_busy = False
                self._workerUpdate.emit()

        t = threading.Thread(target=_worker, name="jarvis-wizard-verify", daemon=True)
        t.start()
