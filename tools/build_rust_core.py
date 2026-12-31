#!/usr/bin/env python3
"""Compile the Rust core (`rust/yaver_core`) into `src/yaver_linux/_native/<arch>/libyaver_core.so`."""
from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CRATE_DIR = ROOT / "rust" / "yaver_core"
OUT_DIR = ROOT / "src" / "yaver_linux" / "_native" / platform.machine()
LIB_NAME = "libyaver_core.so"


def rust_core_source_digest(crate_dir: Path = CRATE_DIR) -> str:
    h = hashlib.sha256()
    files = [p for p in (crate_dir / "Cargo.toml", crate_dir / "Cargo.lock") if p.is_file()]
    files += [p for p in (crate_dir / "src").rglob("*.rs") if p.is_file()]
    for p in sorted(files, key=lambda x: x.relative_to(crate_dir).as_posix()):
        h.update(p.relative_to(crate_dir).as_posix().encode("utf-8") + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def _rust_env(target_dir: str) -> dict[str, str]:
    env = dict(os.environ)
    lab_rust = Path.home() / "yaver-lab" / "rust"
    if not shutil.which("cargo") and (lab_rust / "cargo" / "bin" / "cargo").is_file():
        env["RUSTUP_HOME"] = str(lab_rust / "rustup")
        env["CARGO_HOME"] = str(lab_rust / "cargo")
        env["PATH"] = f"{lab_rust / 'cargo' / 'bin'}:{env.get('PATH', '')}"
    env["CARGO_TARGET_DIR"] = target_dir
    env.setdefault("CARGO_BUILD_JOBS", "1")
    env.setdefault("CARGO_INCREMENTAL", "0")
    cargo_home = Path(env.get("CARGO_HOME") or Path.home() / ".cargo")
    env["RUSTFLAGS"] = " ".join(
        f"--remap-path-prefix={src}={dst}"
        for src, dst in ((Path.home(), "/ev"), (cargo_home, "/cargo"), (ROOT, "/yaver"))
    )
    return env


def main() -> int:
    raw_target = os.environ.get("CARGO_TARGET_DIR", "").strip() or "/tmp/yaver_rust_target"
    target_path = Path(raw_target).resolve()
    if target_path == Path("/tmp"):
        target_path = Path("/tmp/yaver_rust_target")
    target_path.mkdir(parents=True, exist_ok=True)
    should_cleanup = str(target_path).startswith("/tmp/")
    env = _rust_env(str(target_path))
    try:
        # First run Rust unit tests
        subprocess.run(["cargo", "test", "--offline", "--lib"], cwd=CRATE_DIR, env=env, check=True)
        # Build release cdylib
        subprocess.run(["cargo", "build", "--offline", "--release"], cwd=CRATE_DIR, env=env, check=True)
        built = target_path / "release" / LIB_NAME
        if not built.is_file():
            print(f"Derlenen kitaplık bulunamadı: {built}", file=sys.stderr)
            return 1
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        dest = OUT_DIR / LIB_NAME
        shutil.copyfile(built, dest)
        dest.chmod(0o644)
        (OUT_DIR / "KAYNAK").write_text(rust_core_source_digest() + "\n", encoding="ascii")
        size_kb = dest.stat().st_size / 1024.0
        print(f"Rust çekirdek hazır: {dest} ({size_kb:.1f} KiB)")
        return 0
    finally:
        if should_cleanup and target_path.exists():
            shutil.rmtree(target_path, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
