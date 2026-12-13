"""Atomic root-owned installer for `/usr/lib/yaver-linux/admin-helper` and its Polkit policy.

Run ONLY with explicit owner authorization; never invoked automatically by Yaver.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HELPER = Path("/usr/lib/yaver-linux/admin-helper")
POLICY = Path("/usr/share/polkit-1/actions/org.yaverlinux.yonetim.policy")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic_install(src: Path, dst: Path, mode: int, expected_sha: str = "") -> None:
    data = src.read_bytes()
    actual = hashlib.sha256(data).hexdigest()
    if expected_sha and actual != expected_sha.lower():
        raise SystemExit(f"SHA-256 uyuşmazlığı: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}-", dir=dst.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chown(tmp, 0, 0)
        os.chmod(tmp, mode)
        os.replace(tmp, dst)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Install Yaver admin-helper and Polkit policy.")
    parser.add_argument("artifact", type=Path, help="Built admin-helper zipapp path")
    parser.add_argument("--sha256", default="", help="Expected SHA-256 of admin-helper")
    parser.add_argument("--policy-sha256", default="", help="Expected SHA-256 of policy XML")
    parser.add_argument("--helper-dest", type=Path, default=HELPER)
    parser.add_argument("--policy-dest", type=Path, default=POLICY)
    args = parser.parse_args()

    if os.geteuid() != 0:
        raise SystemExit("Bu kurulum aracı yalnızca açık sahip onayıyla root (sudo/pkexec) olarak çalıştırılmalıdır.")

    root = Path(__file__).resolve().parents[1]
    policy_src = root / "packaging" / "org.yaverlinux.yonetim.policy"
    atomic_install(args.artifact, args.helper_dest, 0o755, args.sha256)
    atomic_install(policy_src, args.policy_dest, 0o644, args.policy_sha256)

    chk = subprocess.run([str(args.helper_dest), "--check"], capture_output=True, text=True, timeout=5, check=False)
    if chk.returncode != 0 or "Yaver admin helper protocol 1" not in chk.stdout:
        raise SystemExit(f"Kurulum doğrulaması başarısız: {chk.stdout} {chk.stderr}")
    print(f"Installed {args.helper_dest} ({sha256_file(args.helper_dest)[:16]}) and {args.policy_dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
