"""Root-owned controlled administration zipapp, invoked ONLY through pkexec.

Mirrors the strict security boundary of `privileged_packages.py`:
- No arbitrary shell execution.
- Verifies euid == 0, non-zero PKEXEC_UID, immutable root-owned executable & parent chain.
- Validates closed request schema, 120s TTL, digest match, and single-use nonce ledger.
- Performs atomic backup, primary syntax verification, auto-revert on error, and JSON receipt.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import pwd
import re
import stat
import sys
import time

from .admin_policy import AdminError, admin_plan_digest, apply_admin_operation


def _verify_trusted_root_chain(path: Path) -> None:
    resolved = path.resolve()
    for node in (resolved, *resolved.parents):
        info = node.stat()
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise AdminError("Yetkili yönetim yardımcısı güvenilir sistem konumunda değil.")


def handle_request(raw_request: dict, *, clock=time.time, root_prefix: Path | None = None, backup_base: Path | None = None) -> dict:
    """Validate envelope (plan, digest, issued, nonce) and execute one controlled admin op."""
    if not isinstance(raw_request, dict) or set(raw_request) != {"plan", "digest", "issued", "nonce"}:
        raise AdminError("Yönetim işlem protokolü geçersiz.")
    plan = raw_request["plan"]
    if not isinstance(plan, dict):
        raise AdminError("Yönetim planı geçersiz.")
    if str(plan.get("mode") or "") != "Root":
        raise AdminError("Ayrıcalıklı sistem yönetimi yalnızca Root modunda yürütülebilir.")
    issued = raw_request["issued"]
    if type(issued) not in (int, float) or not 0 <= clock() - issued <= 120:
        raise AdminError("Yönetim işleminin 120 saniyelik onay süresi doldu.")
    nonce = str(raw_request["nonce"] or "")
    if not re.fullmatch(r"[a-f0-9]{32}", nonce):
        raise AdminError("Onay kaydı (nonce) geçersiz.")
    if str(raw_request["digest"] or "") != admin_plan_digest(plan):
        raise AdminError("Onaylanan yönetim planı değişti; yeniden onay gerekli.")
    return apply_admin_operation(plan, root_prefix=root_prefix, backup_base=backup_base)


def main() -> int:
    os.umask(0o077)
    if sys.argv[1:] == ["--check"]:
        print("Yaver admin helper protocol 1")
        return 0
    if sys.argv[1:]:
        return 1
    if os.geteuid() != 0 or not os.environ.get("PKEXEC_UID", "").isdigit():
        return 1
    uid = int(os.environ["PKEXEC_UID"])
    if uid == 0:
        return 1
    gid = pwd.getpwuid(uid).pw_gid
    executable = Path(sys.argv[0]).resolve()
    try:
        _verify_trusted_root_chain(executable)
    except (OSError, AdminError):
        return 1

    os.environ.clear()
    os.environ.update(PATH="/usr/bin:/bin", LC_ALL="C.UTF-8", HOME="/root")

    raw = sys.stdin.buffer.readline(1_000_001)
    if not raw or len(raw) > 1_000_000:
        return 1
    try:
        request = json.loads(raw)
    except ValueError:
        return 1
    nonce = str((request or {}).get("nonce") or "")
    if not re.fullmatch(r"[a-f0-9]{32}", nonce):
        return 1

    ledger = Path("/run/yaver-linux")
    ledger.mkdir(exist_ok=True, mode=0o711)
    _verify_trusted_root_chain(ledger)
    ledger.chmod(0o711)
    user_dir = ledger / str(uid)
    user_dir.mkdir(exist_ok=True, mode=0o710)
    st = user_dir.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
        return 1
    os.chown(user_dir, -1, gid)
    user_dir.chmod(0o710)

    receipt_path = user_dir / f"admin-{nonce}.json"
    if os.path.lexists(receipt_path):
        return 1
    tmp_path = user_dir / f"admin-{nonce}.pending"
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)

    code = 0
    try:
        result = handle_request(request)
    except Exception as exc:
        code = 1
        result = {
            "ok": False,
            "verified": False,
            "error": str(exc) if isinstance(exc, AdminError) else "Sistem yönetim işlemi tamamlanamadı.",
        }

    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(dict(result, protocol=1, exit_code=code), fh, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
        os.fchown(fh.fileno(), -1, gid)
        os.fchmod(fh.fileno(), 0o640)
    os.link(tmp_path, receipt_path)
    tmp_path.unlink(missing_ok=True)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
