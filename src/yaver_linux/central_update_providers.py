"""Unified platform update providers for Yaver Linux's centralized update system.

Manages:
- `yaver-app`: Yaver Linux main application (Ed25519 signed GitHub Releases + mandatory security updates)
- `yaver-helpers`: Signed `yaver-linux-helpers` package via `yaver-local` (`SigLevel = Required`, public-key verified)
- `yaver-muhafiz-erisim`: `yaver-muhafiz-erisim.service` kernel access monitor (SHA-256 verified zipapp + Polkit)
- `guardian-feeds`: Muhafız security databases (atomic HTTPS feed refresh + rollback on error)
- Public GPG key validity & expiry verification (never touches private keys or asks for a passphrase during user checks).
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from typing import Any

CENTRAL_COMPONENT_IDS = frozenset({
    "yaver-app",
    "yaver-helpers",
    "yaver-muhafiz-erisim",
    "guardian-feeds",
})


def _mark_authorized_gpg(reason: str) -> None:
    try:
        from .agent.realtime_guardian import record_authorized_gpg_context
        record_authorized_gpg_context(reason=reason, gpg_exe=shutil.which("gpg") or "/usr/bin/gpg", ttl_s=15.0)
    except Exception:
        pass


def _public_keybox_snapshot(home: Path, scratch: Path) -> bool:
    """Keep GPG's dotlocks and trustdb writes out of the monitored user store.

    Only the default public KBX layout is portable. Preserve GPG's own lookup
    for custom configuration, keyboxd and legacy keyrings.
    """
    if any((home / name).exists() for name in (
        "common.conf", "gpg.conf", "options", "public-keys.d", "pubring.gpg",
    )):
        return False
    keybox = home / "pubring.kbx"
    try:
        fd = os.open(keybox, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return True
    with os.fdopen(fd, "rb") as src:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
                or before.st_nlink != 1 or before.st_size > 64 * 1024 * 1024):
            raise OSError("Unsafe public keybox")
        with (scratch / "pubring.kbx").open("xb") as dst:
            shutil.copyfileobj(src, dst)
        if os.fstat(fd).st_ctime_ns != before.st_ctime_ns:
            raise OSError("Public keybox changed during inspection")
    return True


def check_gpg_key_health(
    fingerprint: str | None = None,
    *,
    gnupg_home: Path | None = None,
    warn_days: int = 30,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Inspect public GPG key validity and expiry (NEVER requires passphrase or private key material)."""
    gpg = shutil.which("gpg")
    if not gpg:
        return {
            "ok": False,
            "status": "missing",
            "fingerprint_tail": "",
            "expires_iso": "",
            "days_remaining": None,
            "label_tr": "GPG aracı sistemde bulunamadı",
            "warning_tr": "İmzalı paket doğrulaması için `gnupg` kurulu olmalıdır.",
        }
    env = dict(os.environ)
    if gnupg_home is not None:
        env["GNUPGHOME"] = str(Path(gnupg_home).resolve())
    cmd = [gpg, "--list-keys", "--with-colons"]
    if fingerprint and fingerprint.strip():
        cmd.append(fingerprint.strip())
    try:
        home = Path(env.get("GNUPGHOME") or Path.home() / ".gnupg")
        with tempfile.TemporaryDirectory(prefix="yaver-public-gpg-") as td:
            if _public_keybox_snapshot(home, Path(td)):
                env["GNUPGHOME"] = td
                cmd[1:1] = ["--no-options", "--no-autostart", "--batch"]
            elif gnupg_home is None:
                _mark_authorized_gpg("check_gpg_key_health")
            r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return {
            "ok": False,
            "status": "error",
            "fingerprint_tail": "",
            "expires_iso": "",
            "days_remaining": None,
            "label_tr": "GPG anahtar durumu okunamadı",
            "warning_tr": "GPG anahtarlığı sorgulanırken hata oluştu.",
        }
    if r.returncode != 0 or not r.stdout.strip():
        return {
            "ok": False,
            "status": "missing",
            "fingerprint_tail": "",
            "expires_iso": "",
            "days_remaining": None,
            "label_tr": "İmzalama anahtarı bulunamadı",
            "warning_tr": "",
        }

    # Parse first matching `pub` record and its `fpr`
    pub_validity = ""
    pub_expiry_raw = ""
    fpr = ""
    in_pub = False
    for line in r.stdout.splitlines():
        parts = line.split(":")
        if not parts:
            continue
        if parts[0] == "pub":
            if in_pub and fpr:
                break
            in_pub = True
            pub_validity = parts[1] if len(parts) > 1 else ""
            pub_expiry_raw = parts[6] if len(parts) > 6 else ""
            fpr = ""
        elif in_pub and parts[0] == "fpr" and len(parts) > 9 and not fpr:
            fpr = parts[9].strip()

    if not in_pub:
        return {
            "ok": False,
            "status": "missing",
            "fingerprint_tail": "",
            "expires_iso": "",
            "days_remaining": None,
            "label_tr": "İmzalama anahtarı bulunamadı",
            "warning_tr": "",
        }

    tail = fpr[-8:] if len(fpr) >= 8 else fpr
    now = float(now_ts) if now_ts is not None else datetime.now(timezone.utc).timestamp()
    expires_iso = ""
    days_remaining: int | None = None
    if pub_expiry_raw.isdigit():
        exp_ts = int(pub_expiry_raw)
        expires_iso = datetime.fromtimestamp(exp_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        days_remaining = int((exp_ts - now) // 86400)

    if pub_validity == "r":
        return {
            "ok": False,
            "status": "revoked",
            "fingerprint_tail": tail,
            "expires_iso": expires_iso,
            "days_remaining": days_remaining,
            "label_tr": f"GPG anahtarı iptal edilmiş (…{tail})",
            "warning_tr": "İptal edilmiş GPG anahtarıyla paket imzalanamaz veya doğrulanamaz.",
        }
    if pub_validity == "e" or (days_remaining is not None and days_remaining < 0):
        return {
            "ok": False,
            "status": "expired",
            "fingerprint_tail": tail,
            "expires_iso": expires_iso,
            "days_remaining": days_remaining,
            "label_tr": f"GPG anahtarının süresi dolmuş (…{tail}, {expires_iso})",
            "warning_tr": f"GPG imzalama anahtarının ({expires_iso}) süresi doldu; yeni veya yenilenmiş anahtar gerekir.",
        }
    if days_remaining is not None and days_remaining <= warn_days:
        return {
            "ok": True,
            "status": "expiring_soon",
            "fingerprint_tail": tail,
            "expires_iso": expires_iso,
            "days_remaining": days_remaining,
            "label_tr": f"GPG anahtarı yakında sona erecek (…{tail}, {days_remaining} gün)",
            "warning_tr": f"GPG imzalama anahtarının süresi {days_remaining} gün içinde ({expires_iso}) dolacak; yenilemeniz önerilir.",
        }
    exp_note = f", son kullanma: {expires_iso}" if expires_iso else ", süresiz"
    return {
        "ok": True,
        "status": "valid",
        "fingerprint_tail": tail,
        "expires_iso": expires_iso,
        "days_remaining": days_remaining,
        "label_tr": f"GPG anahtarı geçerli (…{tail}{exp_note})",
        "warning_tr": "",
    }


def _pacman_repo_pkg_version(repo_name: str, pkg_name: str) -> str:
    pacman = shutil.which("pacman")
    if not pacman:
        return ""
    try:
        r = subprocess.run([pacman, "-Si", f"{repo_name}/{pkg_name}"], capture_output=True, text=True, timeout=6, check=False)
        if r.returncode != 0:
            return ""
        m = re.search(r"^(?:Version|Sürüm)\s*:\s*(\S+)", r.stdout, re.MULTILINE)
        return m.group(1).strip() if m else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _vercmp_newer(candidate: str, installed: str) -> bool:
    if not candidate:
        return False
    if not installed:
        return True
    vercmp = shutil.which("vercmp")
    if vercmp:
        try:
            out = subprocess.run([vercmp, candidate, installed], capture_output=True, text=True, timeout=4, check=False).stdout.strip()
            return int(out or "0") > 0
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return candidate != installed


def inspect_yaver_app_component(app_manager: Any | None, *, allow_network: bool = False) -> dict[str, Any]:
    """Build a unified ComponentUpdates row for the main Yaver Linux application."""
    from . import __version__ as APP_VERSION
    from .app_updates import GITHUB_RELEASES_PAGE_URL

    installed = str(getattr(app_manager, "current_version", "") or APP_VERSION)
    info = None
    if app_manager is not None:
        info = app_manager.check_for_updates() if allow_network else app_manager.last_release_info

    available = installed
    status = "Güncel"
    updatable = False
    _mra = getattr(app_manager, "is_mandatory_restriction_active", None) if app_manager else None
    mandatory = bool(_mra() if callable(_mra) else _mra)
    _hrb = getattr(app_manager, "has_rollback_backup", None) if app_manager else None
    has_backup = bool(_hrb() if callable(_hrb) else _hrb)
    stale = False
    highlights: list[str] = []
    notes_tr = ""
    checked = ""

    if info is not None:
        checked = str(getattr(info, "checked_at", "") or "")
        notes_tr = str(getattr(info, "notes_tr", "") or "")
        if getattr(info, "update_available", False) and getattr(info, "signature_verified", False):
            available = str(info.available_version)
            updatable = True
            level = str(getattr(info, "level", "normal") or "normal")
            if level == "mandatory" or mandatory:
                status = "Zorunlu güvenlik güncellemesi var"
                highlights.append("Güvenlik: Zorunlu Ed25519 imzalı güvenlik güncellemesi.")
            elif level == "important":
                status = "Yeni sürüm var (Önemli)"
                highlights.append("Kritik: Önemli kararlı sürüm güncellemesi.")
            else:
                status = "Yeni sürüm var"
        elif getattr(info, "error", ""):
            stale = bool(getattr(info, "offline", False))
            err = str(info.error)
            # Never show unpublished/missing GitHub Release as an available update
            if "404" in err or "yayımlanmış" in err.lower() or "kararlı sürüm bulunamadı" in err.lower():
                status = "Güncel (yeni kararlı sürüm yok)"
                stale = False
            else:
                status = f"Kontrol edilemedi ({err[:45]})"
        else:
            status = "Güncel"

    return {
        "id": "yaver-app",
        "label": "Yaver Linux",
        "purpose": "Ana masaüstü uygulaması, sohbet, ses, otomasyon ve Muhafız çekirdeği",
        "installed": installed,
        "available": available,
        "owner": "Yaver imzalı sürüm yöneticisi",
        "ownership_kind": "yaver_app",
        "dependencies": "Ed25519 güven kökü, SHA-256 doğrulama, atomik yedek ve geri alma",
        "managed": True,
        "central_managed": True,
        "venv_managed": False,
        "updatable": updatable,
        "mandatory": mandatory,
        "has_backup": has_backup,
        "stale": stale,
        "checked": checked,
        "highlights": highlights,
        "summary": notes_tr[:220] if notes_tr else "",
        "source_label": "GitHub Releases (yafes1923/yaver-linux) · Ed25519 imzalı",
        "update_reason_tr": "Ed25519 imzalı kararlı sürümler · Yalnız yayımlanmış sürümler sunulur; atomik yedek ve geri alma korunur",
        "url": GITHUB_RELEASES_PAGE_URL,
        "status": status,
        "compatibility": {"tier": "compatible", "eligible": updatable, "reason_tr": ""},
    }


def inspect_yaver_helpers_component(*, check_gpg: bool = True) -> dict[str, Any]:
    """Build a unified ComponentUpdates row for signed `yaver-linux-helpers` via `yaver-local`."""
    from .actions.native_alpm import helper_repository_status

    st = helper_repository_status()
    installed = str(st.get("package_version") or ("Kurulu değil" if not st.get("package_installed") else ""))
    repo_ready = bool(st.get("ready"))
    repo_name = str(st.get("repo_name") or "yaver-local")
    pkg_name = str(st.get("package_name") or "yaver-linux-helpers")
    available = _pacman_repo_pkg_version(repo_name, pkg_name) if repo_ready else ""
    if not available and st.get("package_installed"):
        available = installed

    gpg_health = check_gpg_key_health() if check_gpg else {"ok": True, "status": "valid", "label_tr": "", "warning_tr": ""}
    gpg_blocked = gpg_health.get("status") in ("expired", "revoked")

    updatable = False
    stale = False
    highlights: list[str] = []
    if not repo_ready:
        status = "İmzalı yerel depo yapılandırılmamış"
        stale = True
    elif gpg_blocked:
        status = gpg_health["label_tr"]
        highlights.append(f"Güvenlik: {gpg_health['warning_tr']}")
        stale = True
    elif not st.get("package_installed"):
        status = "Yeni sürüm var (kuruluma hazır)"
        updatable = bool(available)
    elif available and _vercmp_newer(available, installed):
        status = "Yeni sürüm var"
        updatable = True
    else:
        status = "Güncel (imzalı depo ile eşleşiyor)"

    if gpg_health.get("status") == "expiring_soon":
        highlights.append(f"Güvenlik: {gpg_health['warning_tr']}")

    reason_parts = [
        "İmzalı yaver-local deposu (SigLevel = Required) · Açık anahtar doğrulamalı, Snapper ön/son anlık görüntü ile korunur",
    ]
    if gpg_health.get("label_tr"):
        reason_parts.append(gpg_health["label_tr"])
    if st.get("error_tr"):
        reason_parts.append(str(st["error_tr"]))

    return {
        "id": "yaver-helpers",
        "label": "Yetkili Yardımcılar",
        "purpose": "Polkit ve Snapper destekli paket/sistem yönetimi yardımcıları (yaver-linux-helpers)",
        "installed": installed or "Kurulu değil",
        "available": available or "—",
        "owner": f"İmzalı {repo_name} deposu (pacman)",
        "ownership_kind": "yaver_signed_helpers",
        "dependencies": "pacman SigLevel = Required, GPG açık anahtar doğrulaması, Snapper",
        "managed": True,
        "central_managed": True,
        "venv_managed": False,
        "updatable": updatable,
        "mandatory": False,
        "has_backup": bool(st.get("snapper_configs")),
        "stale": stale,
        "highlights": highlights,
        "gpg_health": gpg_health,
        "source_label": f"İmzalı {repo_name} deposu (/var/lib/yaver-repo · SigLevel = Required)",
        "update_reason_tr": " · ".join(p for p in reason_parts if p),
        "url": "file:///var/lib/yaver-repo",
        "status": status,
        "compatibility": {"tier": "compatible", "eligible": updatable, "reason_tr": ""},
    }


def _file_sha256_short(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:10]
    except OSError:
        return ""


def inspect_muhafiz_erisim_component() -> dict[str, Any]:
    """Build a unified ComponentUpdates row for `yaver-muhafiz-erisim.service`."""
    from .agent.guardian_access_client import MONITOR_PATH, monitor_status

    ms = monitor_status()
    installed_flag = bool(ms.get("installed"))
    active_flag = bool(ms.get("active"))
    outdated = bool(ms.get("outdated"))
    legacy = bool(ms.get("legacy_service"))
    sha8 = _file_sha256_short(MONITOR_PATH) if installed_flag and not legacy else ""

    if not installed_flag:
        installed = "Kurulu değil"
        available = "v1 (kuruluma hazır)"
        status = "Yeni sürüm var (kuruluma hazır)"
        updatable = True
    elif legacy:
        installed = "Eski Jarvis servisi"
        available = "Yaver v1"
        status = "Yeni sürüm var (Yaver servisine yükseltilebilir)"
        updatable = True
    elif outdated:
        installed = f"v1 ({sha8})" if sha8 else "v1 (eski)"
        available = "v1 (güncel)"
        status = "Yeni sürüm var"
        updatable = True
    elif not active_flag:
        installed = f"v1 ({sha8}, pasif)" if sha8 else "v1 (pasif)"
        available = "v1 (etkin)"
        status = "Servis etkin değil — yeniden kurulabilir"
        updatable = True
    else:
        installed = f"v1 ({sha8})" if sha8 else "v1"
        available = installed
        status = "Güncel (etkin)"
        updatable = False

    return {
        "id": "yaver-muhafiz-erisim",
        "label": "Muhafız Erişim Servisi",
        "purpose": "Parola kasası ve hassas dosya erişim kimliğini çekirdek düzeyinde (fanotify) izler",
        "installed": installed,
        "available": available,
        "owner": "systemd (yaver-muhafiz-erisim.service)",
        "ownership_kind": "yaver_access_monitor",
        "dependencies": "SHA-256 doğrulamalı zipapp, Polkit onayı, fanotify soketi",
        "managed": True,
        "central_managed": True,
        "venv_managed": False,
        "updatable": updatable,
        "mandatory": False,
        "has_backup": False,
        "stale": False,
        "highlights": [],
        "source_label": "Yerel Yaver kurulumu (SHA-256 doğrulamalı · Polkit)",
        "update_reason_tr": str(ms.get("label_tr") or "SHA-256 doğrulamalı erişim izleyicisi · Yalnız kendi servisini yeniden başlatır"),
        "url": "",
        "status": status,
        "compatibility": {"tier": "compatible", "eligible": updatable, "reason_tr": ""},
    }


def inspect_guardian_feeds_component(runtime_dir: Path, *, allow_network: bool = False) -> dict[str, Any]:
    """Build a unified ComponentUpdates row for Muhafız threat & vulnerability databases."""
    from .agent.guardian_feeds import GuardianFeedManager

    _ = allow_network
    mgr = GuardianFeedManager(runtime_dir)
    st = mgr.get_state()
    feeds = st.get("feeds") or {}
    enabled_feeds = [
        meta for name, meta in feeds.items()
        if isinstance(meta, dict) and (name != "yara_forge_core" or st.get("yara_forge_enabled", True)) and str(meta.get("status") or "") not in (
            "disabled", "skipped", "optional_key_required", "not_installed", "not_checked")
    ]
    total = len(enabled_feeds) or len(feeds) or 6
    fresh = sum(1 for meta in enabled_feeds if str(meta.get("status") or "") == "ok")
    stale_count = max(0, total - fresh)
    latest_ts = str(st.get("last_success_at") or st.get("last_attempt_at") or "")

    # The background service renews these on its own; only a real failure or delay asks for the owner's attention.
    late = mgr.overdue_tr()
    due = bool(late or stale_count > 0 or fresh == 0)
    installed = f"{fresh}/{total} kaynak" + (f" · {latest_ts[:10]}" if latest_ts else "")
    available = f"{total}/{total} güncel" if due else installed
    status = "Yeni sürüm var" if due else "Güncel"

    return {
        "id": "guardian-feeds",
        "label": "Güvenlik Veritabanları",
        "purpose": "Muhafız güvenlik açığı ve tehdit istihbaratı veritabanları (Arch, CISA KEV, YARA-Forge, yerleşik kurallar)",
        "installed": installed,
        "available": available,
        "owner": "Yaver Muhafız (atomik HTTPS güncelleme)",
        "ownership_kind": "guardian_feeds",
        "dependencies": "HTTPS alan adı izin listesi, EICAR öz-testi ve otomatik geri alma",
        "managed": True,
        "central_managed": True,
        "venv_managed": False,
        "updatable": due,
        "mandatory": False,
        "has_backup": bool(st.get("has_previous_backup", True)),
        "stale": stale_count > 0 and fresh == 0,
        "checked": latest_ts,
        "highlights": [late or f"Güvenlik: {stale_count} kaynak yenilenemedi; saatlik yeniden deneniyor."] if due else [],
        "source_label": "Arch Security Tracker, CISA KEV, URLhaus, ThreatFox, Feodo, OpenPhish",
        "update_reason_tr": "Atomik güncelleme, öz-test ve hata durumunda otomatik geri alma · Yeniden başlatma gerektirmez",
        "url": "https://security.archlinux.org/",
        "status": status,
        "compatibility": {"tier": "compatible", "eligible": due, "reason_tr": ""},
    }


def update_yaver_helpers_signed() -> str:
    """Update `yaver-linux-helpers` from the signed `yaver-local` repo via Polkit (public key verification ONLY)."""
    from .actions.native_alpm import helper_repository_status

    st = helper_repository_status()
    if not st.get("ready"):
        raise ValueError(st.get("error_tr") or "İmzalı yaver-local deposu yapılandırılmamış.")
    gpg_health = check_gpg_key_health()
    if gpg_health.get("status") in ("expired", "revoked"):
        raise ValueError(gpg_health.get("warning_tr") or "GPG imza anahtarı geçersiz.")

    old_ver = str(st.get("package_version") or "yok")
    script = "\n".join([
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        'PRE_SNAP=""',
        'if command -v snapper >/dev/null 2>&1 && [[ -f /etc/snapper/configs/root ]]; then',
        '  PRE_SNAP="$(snapper -c root create -t pre -d "yaver-linux-helpers guncelleme" --print-number || true)"',
        '  echo "SNAPPER_PRE_ID=${PRE_SNAP}"',
        "fi",
        "pacman -Sy --needed --noconfirm yaver-linux-helpers",
        'if [[ -n "${PRE_SNAP}" ]]; then',
        '  POST_SNAP="$(snapper -c root create -t post --pre-number "${PRE_SNAP}" -d "yaver-linux-helpers guncellendi" --print-number || true)"',
        '  echo "SNAPPER_POST_ID=${POST_SNAP}"',
        "fi",
        "/usr/lib/yaver-linux/management-helper --check",
        "/usr/lib/yaver-linux/admin-helper --check",
    ]) + "\n"
    with tempfile.TemporaryDirectory(prefix="yaver-helper-upd-") as td:
        sp = Path(td) / "update-helpers.sh"
        os.chmod(td, 0o700)
        sp.write_text(script, encoding="utf-8")
        os.chmod(sp, 0o700)
        r = subprocess.run(["/usr/bin/pkexec", "/usr/bin/bash", str(sp)], capture_output=True, text=True, timeout=300, check=False)
        if r.returncode in (126, 127):
            raise ValueError("Polkit yetkilendirmesi iptal edildi; değişiklik yapılmadı.")
        if r.returncode != 0:
            tail = (r.stderr.strip() or r.stdout.strip()).splitlines()[-1:] or ["bilinmeyen hata"]
            raise ValueError(f"Yetkili yardımcı güncellenemedi: {tail[0][:140]}")
    new_st = helper_repository_status()
    new_ver = str(new_st.get("package_version") or old_ver)
    return f"Yetkili Yardımcılar doğrulandı ve güncellendi ({old_ver} → {new_ver})."


def update_muhafiz_erisim_service(repo_root: Path, runtime_dir: Path) -> str:
    """Build SHA-256 verified zipapp, install via Polkit, restart ONLY access & guardian services, verify socket."""
    from .agent.guardian_access_client import SOCKET_PATH, build_access_config, monitor_status

    tools_dir = repo_root / "tools"
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    from build_guardian_access_monitor import build

    stage = Path(tempfile.mkdtemp(prefix="yaver-access-upd-", dir=str(runtime_dir)))
    os.chmod(stage, 0o700)
    try:
        installer = stage / "installer.py"
        shutil.copyfile(tools_dir / "install_guardian_access_monitor.py", installer)
        artifact = build(stage / "guardian-access-monitor")
        cfg = build_access_config(os.getuid(), Path.home())
        (stage / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        sha = hashlib.sha256(artifact.read_bytes()).hexdigest()
        r = subprocess.run(
            [
                "/usr/bin/pkexec", "/usr/bin/python3", "-I", str(installer),
                "--artifact", str(artifact), "--sha256", sha, "--config", str(stage / "config.json"),
            ],
            capture_output=True, text=True, timeout=300, check=False,
        )
        if r.returncode in (126, 127):
            raise ValueError("Polkit yetkilendirmesi iptal edildi; servis değiştirilmedi.")
        if r.returncode != 0:
            tail = (r.stderr.strip() or r.stdout.strip()).splitlines()[-1:] or ["bilinmeyen hata"]
            raise ValueError(f"Muhafız Erişim Servisi güncellenemedi: {tail[0][:140]}")
    finally:
        shutil.rmtree(stage, ignore_errors=True)

    # Restart ONLY the user guardian daemon so it reconnects to the updated socket immediately
    subprocess.run(["systemctl", "--user", "restart", "yaver-muhafiz.service"], capture_output=True, timeout=15, check=False)

    ms = monitor_status()
    if not (ms.get("installed") and ms.get("active") and not ms.get("legacy_service")):
        raise ValueError("Muhafız Erişim Servisi kuruldu ancak etkin soket doğrulanamadı.")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(3.0)
        s.connect(str(SOCKET_PATH))
        line = s.recv(65536).decode("utf-8", "replace").splitlines()[0]
        hello = json.loads(line)
        if hello.get("kind") != "hello":
            raise ValueError("Muhafız Erişim Servisi protokol el sıkışması doğrulanamadı.")
    return f"Muhafız Erişim Servisi güncellendi ve doğrulandı ({sha[:10]} · {len(hello.get('targets') or [])} hedef)."


def update_guardian_feeds_atomic(runtime_dir: Path) -> str:
    """Atomically refresh Muhafız threat databases with self-test & automatic rollback on error."""
    from .agent.guardian_feeds import GuardianFeedManager

    res = GuardianFeedManager(runtime_dir).update_feeds(force=True, allow_network=True)
    if not res.get("ok") and not res.get("offline_fallback"):
        raise ValueError(str(res.get("error_tr") or "Güvenlik veritabanları güncellenemedi; önceki sürüm korundu."))
    if res.get("skipped") or res.get("offline"):
        raise ValueError("Güvenlik veritabanları şimdi yenilenmedi (anahtarlık kilitli veya ağ kapalı); önceki sürüm korundu.")
    rows = [r for r in res.get("source_results") or [] if isinstance(r, dict)]
    failed = [str(r.get("label_tr") or r.get("id")) for r in rows if r.get("status") == "failed"]
    if rows and len(failed) == len(rows):
        raise ValueError("Hiçbir güvenlik kaynağına ulaşılamadı; önceki sürüm korundu.")
    done = sum(1 for r in rows if r.get("status") == "ok")
    return f"Güvenlik veritabanları yenilendi ve doğrulandı ({done}/{len(rows)} kaynak)." + (
        f" Yenilenemeyen: {', '.join(failed)}; eski verisi korunuyor." if failed else "")
