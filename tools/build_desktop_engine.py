#!/usr/bin/env python3
"""MK v1 çekirdeğini derleyip sürüm paketine hazır ikili olarak koyar: tools/mk1/ikili/<mimari>/yk-cekirdek + KAYNAK özeti."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from yaver_linux.agent.desktop_engine import ENGINE_BINARIES, packaged_rust_binary, rust_source_digest  # noqa: E402


def _path_flags() -> str:
    """Derleyen kişinin klasör adları ikiliye yazılmasın."""
    cargo = Path(os.environ.get("CARGO_HOME") or Path.home() / ".cargo")
    pairs = ((Path.home(), "/ev"), (cargo, "/cargo"), (ROOT, "/yaver"))
    return " ".join(f"--remap-path-prefix={src}={dst}" for src, dst in pairs)


def main() -> int:
    motor = ROOT / "tools" / "mk1"
    out = motor / "ikili" / platform.machine()
    with tempfile.TemporaryDirectory(prefix="yaver-mk1-") as target:
        subprocess.run(["cargo", "build", "--release", "--locked", "--bins"], cwd=motor / "rust",
                       env={**os.environ, "CARGO_TARGET_DIR": target, "RUSTFLAGS": _path_flags()}, check=True)
        out.mkdir(parents=True, exist_ok=True)
        for name in ENGINE_BINARIES:
            shutil.copyfile(Path(target) / "release" / name, out / name)
            (out / name).chmod(0o755)
    (out / "KAYNAK").write_text(rust_source_digest(motor) + "\n", encoding="ascii")
    if packaged_rust_binary(motor) is None:
        print("Hazır çekirdek doğrulanamadı.", file=sys.stderr)
        return 1
    print(f"MK v1 çekirdeği hazır: {out / 'yk-cekirdek'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
