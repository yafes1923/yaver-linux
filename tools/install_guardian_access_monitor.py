"""Root installer/uninstaller for the Yaver Guardian access monitor (fanotify, detection only).

Not runnable on its own: it is bundled into the root-owned /usr/lib/yaver-linux/setup-helper, which pkexec starts
only after the owner's explicit approval. Writes /etc/yaver-linux/guardian-access.json (0644 root, paths only) and a
hardened system unit for the packaged /usr/lib/yaver-linux/guardian-access-monitor.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import pwd
import subprocess
import tempfile
import time

MONITOR = Path("/usr/lib/yaver-linux/guardian-access-monitor")
CONFIG = Path("/etc/yaver-linux/guardian-access.json")
UNIT = Path("/etc/systemd/system/yaver-muhafiz-erisim.service")
SYSTEM_TARGETS = {"/etc/shadow", "/etc/gshadow", "/etc/sudoers"}
UNIT_TEXT = """[Unit]
Description=Yaver Guardian access monitor (who opens secret stores; metadata only, no file contents)
After=local-fs.target

[Service]
Type=simple
ExecStart=/usr/lib/yaver-linux/guardian-access-monitor --config /etc/yaver-linux/guardian-access.json
Restart=on-failure
RestartSec=10
RuntimeDirectory=yaver-muhafiz-erisim
RuntimeDirectoryMode=0755
CapabilityBoundingSet=CAP_SYS_ADMIN CAP_SYS_PTRACE CAP_DAC_READ_SEARCH CAP_CHOWN CAP_FOWNER
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=yes
PrivateNetwork=yes
PrivateDevices=yes
IPAddressDeny=any
RestrictAddressFamilies=AF_UNIX
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes
LockPersonality=yes
ProtectKernelModules=yes
ProtectKernelTunables=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
SystemCallArchitectures=native
MemoryMax=96M
CPUQuota=15%
Nice=10

[Install]
WantedBy=multi-user.target
"""


def _atomic_write(dst: Path, data: bytes, mode: int) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    fd, tmp = tempfile.mkstemp(prefix=f".{dst.name}-", dir=dst.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chown(tmp, 0, 0)
        os.chmod(tmp, mode)
        os.replace(tmp, dst)
    except Exception:
        Path(tmp).unlink(missing_ok=True)
        raise


def check_config(doc: dict, uid: int) -> dict:
    """Only the approving user's own home and the fixed /etc secrets may be watched."""
    if doc.get("owner_uid") != uid:
        raise SystemExit("Yapılandırmadaki kullanıcı, onayı veren kullanıcıyla aynı değil.")
    home = Path(pwd.getpwuid(uid).pw_dir).resolve()
    if not isinstance(doc.get("targets"), list) or not 1 <= len(doc["targets"]) <= 64:
        raise SystemExit("İzlenecek hedef listesi boş veya çok uzun; mevcut izleyici değiştirilmedi.")
    for t in doc["targets"]:
        p = Path(str(t.get("path") or "")).resolve()
        t["path"] = str(p)  # the place that was approved, not a name that can lead elsewhere later
        if str(p) in SYSTEM_TARGETS:
            continue
        if home not in p.parents:
            raise SystemExit(f"İzin listesi dışı hedef reddedildi: {p}")
    return doc


def _systemctl(*args: str) -> bool:
    return subprocess.run(["systemctl", *args], check=False, timeout=30).returncode == 0


def _stays_up() -> bool:
    """It reads its configuration right after the start and ends when it cannot use it."""
    for _ in range(4):
        time.sleep(.5)
        if not _systemctl("is-active", "--quiet", UNIT.name):
            return False
    return True


def install(doc: dict, uid: int) -> str:
    """Enable the packaged monitor for the approving user; the binary itself only ever comes from the signed package."""
    doc = check_config(doc, uid)
    if not MONITOR.is_file():
        raise SystemExit("Erişim izleyicisi kurulu değil; imzalı yardımcı paketiyle gelir.")
    chk = subprocess.run([str(MONITOR), "--check"], capture_output=True, text=True, timeout=10, check=False)
    if "Yaver guardian access monitor protocol 1" not in chk.stdout:
        raise SystemExit(f"Kurulum doğrulaması başarısız: {chk.stdout} {chk.stderr}")
    before = CONFIG.read_bytes() if CONFIG.is_file() else None
    _atomic_write(CONFIG, (json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode(), 0o644)
    _atomic_write(UNIT, UNIT_TEXT.encode(), 0o644)
    _systemctl("daemon-reload")
    _systemctl("enable", "--now", UNIT.name)
    _systemctl("restart", UNIT.name)
    if not _stays_up():
        if before is None:
            uninstall()
            raise SystemExit("Erişim izleyicisi bu ayarla çalışmadı; kurulum geri alındı.")
        _atomic_write(CONFIG, before, 0o644)
        _systemctl("restart", UNIT.name)
        raise SystemExit("Erişim izleyicisi yeni ayarla çalışmadı; önceki ayar geri konup izleyici yeniden başlatıldı.")
    return f"Kuruldu: {CONFIG}, {UNIT}"


def uninstall() -> str:
    _systemctl("disable", "--now", UNIT.name)
    for p in (UNIT, CONFIG):
        p.unlink(missing_ok=True)
    # A copy left by the old installer belongs to no package; the packaged one is pacman's to remove.
    owned = subprocess.run(["/usr/bin/pacman", "-Qqo", str(MONITOR)], capture_output=True, timeout=10, check=False)
    if owned.returncode != 0:
        MONITOR.unlink(missing_ok=True)
    _systemctl("daemon-reload")
    return "Kaldırıldı: erişim izleyicisi yapılandırması ve sistem birimi."
