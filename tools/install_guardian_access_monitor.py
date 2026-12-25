"""Root installer/uninstaller for the Yaver Guardian access monitor (fanotify, detection only).

Run ONLY through pkexec after the owner's explicit approval; Yaver never runs it on its own.
Installs: /usr/lib/yaver-linux/guardian-access-monitor (0755 root), /etc/yaver-linux/guardian-access.json
(0644 root, paths only) and a hardened system unit. `--uninstall` removes all three and stops the unit.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile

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
    for t in doc.get("targets") or []:
        p = Path(str(t.get("path") or "")).resolve()
        t["path"] = str(p)  # the place that was approved, not a name that can lead elsewhere later
        if str(p) in SYSTEM_TARGETS:
            continue
        if home not in p.parents:
            raise SystemExit(f"İzin listesi dışı hedef reddedildi: {p}")
    return doc


def _systemctl(*args: str) -> None:
    subprocess.run(["systemctl", *args], check=False, timeout=30)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--artifact", type=Path)
    ap.add_argument("--sha256", default="")
    ap.add_argument("--config", type=Path)
    ap.add_argument("--uninstall", action="store_true")
    args = ap.parse_args()
    if os.geteuid() != 0:
        raise SystemExit("Yalnız sahibin Polkit onayıyla (pkexec) root olarak çalışır.")
    uid = int(os.environ.get("PKEXEC_UID", "-1"))
    if uid < 1000:
        raise SystemExit("PKEXEC_UID bulunamadı; kurulum yalnız pkexec ile yapılır.")
    if args.uninstall:
        _systemctl("disable", "--now", UNIT.name)
        for p in (UNIT, CONFIG, MONITOR):
            p.unlink(missing_ok=True)
        _systemctl("daemon-reload")
        print("Kaldırıldı: erişim izleyicisi, yapılandırması ve sistem birimi.")
        return 0
    data = args.artifact.read_bytes()
    if hashlib.sha256(data).hexdigest() != args.sha256.lower():
        raise SystemExit("SHA-256 uyuşmazlığı: kurulmadı.")
    doc = check_config(json.loads(args.config.read_text(encoding="utf-8")), uid)
    _atomic_write(MONITOR, data, 0o755)
    _atomic_write(CONFIG, (json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode(), 0o644)
    chk = subprocess.run([str(MONITOR), "--check"], capture_output=True, text=True, timeout=10, check=False)
    if "Yaver guardian access monitor protocol 1" not in chk.stdout:
        raise SystemExit(f"Kurulum doğrulaması başarısız: {chk.stdout} {chk.stderr}")
    _atomic_write(UNIT, UNIT_TEXT.encode(), 0o644)
    _systemctl("daemon-reload")
    _systemctl("enable", "--now", UNIT.name)
    _systemctl("restart", UNIT.name)
    print(f"Kuruldu: {MONITOR} ({hashlib.sha256(data).hexdigest()[:16]}), {CONFIG}, {UNIT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
