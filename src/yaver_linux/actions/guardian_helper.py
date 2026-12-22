"""Limited-privilege auditable Guardian helper, invoked ONLY via pkexec + Polkit.

Security boundary (mirrors `privileged_admin.py` and `privileged_packages.py`):
- Yaver itself NEVER runs as root.
- Closed read-only operation set (`smart_nvme_full`, `privileged_integrity_stat`).
- Zero shell execution; fixed `/usr/bin/smartctl` arguments on validated `/dev/nvme*` or `/dev/sd*` nodes.
- NEVER reads file contents of `/etc/shadow`, `/etc/sudoers`, or any secret file (stat metadata ONLY).
- Strips disk serial numbers from SMART reports before returning JSON.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
from typing import Any

_VALID_BLOCK_DEV_RE = re.compile(r"^/dev/(?:nvme\d+(?:n\d+)?|sd[a-z]{1,2})$")
_ROOT_INTEGRITY_PATHS = (
    "/etc/shadow",
    "/etc/gshadow",
    "/etc/sudoers",
    "/etc/sudoers.d",
    "/etc/ld.so.preload",
)


class GuardianHelperError(RuntimeError):
    pass


def _verify_trusted_root_chain(path: Path) -> None:
    resolved = path.resolve()
    for node in (resolved, *resolved.parents):
        info = node.stat()
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise GuardianHelperError("Yetkili Guardian yardımcısı güvenilir sistem konumunda değil.")


def run_smart_nvme_full(*, runner=subprocess.run) -> dict[str, Any]:
    """Read-only full SMART/NVMe inspection via `smartctl -j -H -A` (serial numbers redacted)."""
    smartctl = shutil.which("smartctl", path="/usr/bin:/usr/sbin")  # fixed system folders only
    if not smartctl:
        return {"ok": False, "error": "smartctl kurulu değil.", "devices": []}
    scan = runner([smartctl, "--scan"], capture_output=True, text=True, timeout=4.0, check=False)
    devs = [
        ln.split()[0].strip()
        for ln in (scan.stdout or "").splitlines()
        if ln.strip() and _VALID_BLOCK_DEV_RE.fullmatch(ln.split()[0].strip())
    ]
    devices: list[dict[str, Any]] = []
    for dev in devs[:8]:
        r = runner([smartctl, "-j", "-H", "-A", dev], capture_output=True, text=True, timeout=6.0, check=False)
        if not (r.stdout or "").strip():
            continue
        try:
            j = json.loads(r.stdout)
        except ValueError:
            continue
        nvme = j.get("nvme_smart_health_information_log") or {}
        ata_table = (j.get("ata_smart_attributes") or {}).get("table") or []
        reallocated = next((int(a.get("raw", {}).get("value", 0)) for a in ata_table if a.get("id") == 5), None)
        pending = next((int(a.get("raw", {}).get("value", 0)) for a in ata_table if a.get("id") == 197), None)
        devices.append({
            "device": dev,
            "model": str(j.get("model_name") or "").strip(),
            "protocol": str((j.get("device") or {}).get("protocol") or ""),
            "passed": (j.get("smart_status") or {}).get("passed"),  # None: the drive did not say
            "temperature_c": (j.get("temperature") or {}).get("current"),
            "power_on_hours": (j.get("power_on_time") or {}).get("hours"),
            "percentage_used": nvme.get("percentage_used"),
            "available_spare": nvme.get("available_spare"),
            "available_spare_threshold": nvme.get("available_spare_threshold"),
            "critical_warning": nvme.get("critical_warning", 0),
            "media_errors": nvme.get("media_errors", 0),
            "num_err_log_entries": nvme.get("num_err_log_entries"),
            "warning_temp_time": nvme.get("warning_temp_time"),
            "critical_temp_time": nvme.get("critical_temp_time"),
            "power_cycles": nvme.get("power_cycles"),
            "unsafe_shutdowns": nvme.get("unsafe_shutdowns"),
            "data_units_written": nvme.get("data_units_written"),
            "reallocated_sectors": reallocated,
            "pending_sectors": pending,
            "measured_at_epoch": int(time.time()),
            "source": "polkit_smartctl",
        })
    return {
        "ok": bool(devices),
        "verified": bool(devices),
        "authorized_via_helper": True,
        "devices": devices,
        "error": "" if devices else "SMART verisi okunabilecek doğrulanmış disk bulunamadı.",
    }


def run_privileged_integrity_stat() -> dict[str, Any]:
    """Metadata-only stat inspection of root-restricted integrity files (NEVER reads file contents!)."""
    meta: dict[str, dict[str, Any]] = {}
    for raw in _ROOT_INTEGRITY_PATHS:
        p = Path(raw)
        try:
            st = p.lstat()
            meta[raw] = {
                "exists": True,
                "size": int(st.st_size),
                "mtime": int(st.st_mtime),
                "mode": oct(st.st_mode & 0o7777),
                "uid": int(st.st_uid),
                "gid": int(st.st_gid),
            }
        except FileNotFoundError:
            meta[raw] = {"exists": False}
        except OSError as exc:
            meta[raw] = {"exists": None, "error": str(exc)[:80]}
    return {
        "ok": True,
        "verified": True,
        "content_read": False,
        "files": meta,
    }


def claim_nonce(nonce: str, uid: int, *, ledger: Path = Path("/run/yaver-linux")) -> None:
    """Record the approval id in a root-only folder; a second request with the same id is refused."""
    if not re.fullmatch(r"[a-f0-9]{32}", nonce):
        raise GuardianHelperError("Tek kullanımlık onay kimliği (nonce) geçersiz.")
    ledger.mkdir(exist_ok=True, mode=0o711)
    folder = ledger / f"guardian-{int(uid)}"
    folder.mkdir(exist_ok=True, mode=0o700)
    for path in (ledger, folder):
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise GuardianHelperError("Onay kayıt dizini güvenilir değil.")
    try:
        os.close(os.open(folder / nonce, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
    except FileExistsError:
        raise GuardianHelperError("Bu onay kimliği daha önce kullanıldı; yeniden onay gerekli.") from None


def handle_request(raw_request: dict[str, Any], *, clock=time.time) -> dict[str, Any]:
    if not isinstance(raw_request, dict) or not {"op", "issued", "nonce"}.issubset(raw_request):
        raise GuardianHelperError("Guardian yardımcı protokolü geçersiz.")
    issued = raw_request["issued"]
    if type(issued) not in (int, float) or not 0 <= clock() - issued <= 120:
        raise GuardianHelperError("Yetkili Guardian isteğinin 120 saniyelik süresi doldu.")
    nonce = str(raw_request["nonce"] or "")
    if not re.fullmatch(r"[a-f0-9]{32}", nonce):
        raise GuardianHelperError("Tek kullanımlık onay kimliği (nonce) geçersiz.")
    op = str(raw_request["op"] or "").strip()
    if op == "smart_nvme_full":
        return run_smart_nvme_full()
    if op == "privileged_integrity_stat":
        return run_privileged_integrity_stat()
    raise GuardianHelperError(f"Desteklenmeyen Guardian yardımcı işlemi: {op}")


def main() -> int:
    os.umask(0o077)
    if sys.argv[1:] == ["--check"]:
        print("Yaver guardian helper protocol 1")
        return 0
    if sys.argv[1:]:
        return 1
    if os.geteuid() != 0 or not os.environ.get("PKEXEC_UID", "").isdigit() or int(os.environ["PKEXEC_UID"]) == 0:
        return 1
    try:
        _verify_trusted_root_chain(Path(sys.argv[0]).resolve())
    except (OSError, GuardianHelperError):
        return 1
    uid = int(os.environ["PKEXEC_UID"])
    os.environ.clear()
    os.environ.update(PATH="/usr/bin:/bin", LC_ALL="C.UTF-8", HOME="/root")
    raw = sys.stdin.buffer.readline(65537)
    if not raw or len(raw) > 65536:
        return 1
    try:
        req = json.loads(raw)
        claim_nonce(str(req.get("nonce") or "") if isinstance(req, dict) else "", uid)
        res = handle_request(req)
        print(json.dumps(res, ensure_ascii=False), flush=True)
        return 0 if res.get("ok") else 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
