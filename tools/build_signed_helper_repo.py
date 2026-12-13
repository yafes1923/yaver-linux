"""Build and GPG-sign the native Arch/CachyOS `yaver-linux-helpers` package and local repo DB.

Security invariants:
- NEVER weakens pacman `SigLevel = PackageRequired`.
- NEVER creates, stores, logs, or exports private signing keys inside the repo or `.runtime/`.
- Uses an isolated temporary build directory for `makepkg` and verifies GPG signatures via `gpg --verify`.
- Does NOT touch `/etc/pacman.conf` or `/usr/lib/yaver-linux` (owner authorizes bootstrap once).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_signed_package_and_repo(
    *,
    repo_root: Path,
    output_repo_dir: Path,
    gpg_key: str,
    repo_name: str = "yaver-local",
    pkgver: str = "",
    pkgrel: str = "",
    gnupg_home: Path | None = None,
) -> dict:
    if not gpg_key or not gpg_key.strip():
        raise ValueError("İmzalı paketleme için GPG anahtar kimliği (--gpg-key) zorunludur; imzasız paket üretilmez.")
    if shutil.which("makepkg") is None or shutil.which("repo-add") is None or shutil.which("gpg") is None:
        raise RuntimeError("makepkg, repo-add ve gpg araçları sistemde kurulu olmalıdır.")

    pkgbuild_src = repo_root / "packaging" / "PKGBUILD"
    if not pkgbuild_src.is_file():
        raise FileNotFoundError(f"PKGBUILD bulunamadı: {pkgbuild_src}")

    output_repo_dir.mkdir(parents=True, exist_ok=True, mode=0o755)
    env = dict(os.environ)
    env["YAVER_SRC_ROOT"] = str(repo_root.resolve())
    if gnupg_home is not None:
        env["GNUPGHOME"] = str(gnupg_home.resolve())

    with tempfile.TemporaryDirectory(prefix="jarvis-pkgbuild-") as build_dir:
        bd = Path(build_dir)
        pkgbuild_dst = bd / "PKGBUILD"
        text = pkgbuild_src.read_text(encoding="utf-8")
        if pkgver:
            text = text.replace("pkgver=0.4.0", f"pkgver={pkgver}", 1)
        if pkgrel:
            text = text.replace("pkgrel=1", f"pkgrel={pkgrel}", 1)
        pkgbuild_dst.write_text(text, encoding="utf-8")

        mk_cmd = ["makepkg", "-f", "--sign", "--key", gpg_key.strip(), "--cleanbuild", "--clean"]
        mk = subprocess.run(mk_cmd, cwd=bd, env=env, capture_output=True, text=True, timeout=120, check=False)
        if mk.returncode != 0:
            raise RuntimeError(f"makepkg başarısız ({mk.returncode}): {mk.stderr.strip() or mk.stdout.strip()}")

        pkgs = sorted(bd.glob("yaver-linux-helpers-*.pkg.tar.*"))
        pkg_files = [p for p in pkgs if not p.name.endswith(".sig")]
        if len(pkg_files) != 1:
            raise RuntimeError(f"Beklenen tek paket üretilemedi: {[p.name for p in pkg_files]}")
        pkg_file = pkg_files[0]
        sig_file = Path(str(pkg_file) + ".sig")
        if not sig_file.is_file():
            raise RuntimeError("Paket GPG imzası (.sig) üretilemedi.")

        # Verify detached GPG signature before copying to repo
        ver = subprocess.run(["gpg", "--verify", str(sig_file), str(pkg_file)], env=env, capture_output=True, text=True, timeout=20, check=False)
        if ver.returncode != 0:
            raise RuntimeError(f"Paket GPG imza doğrulaması başarısız: {ver.stderr.strip()}")

        dst_pkg = output_repo_dir / pkg_file.name
        dst_sig = output_repo_dir / sig_file.name
        shutil.copy2(pkg_file, dst_pkg)
        shutil.copy2(sig_file, dst_sig)

        db_path = output_repo_dir / f"{repo_name}.db.tar.gz"
        ra = subprocess.run(
            ["repo-add", "--sign", "--key", gpg_key.strip(), "--verify", str(db_path), str(dst_pkg)],
            env=env, capture_output=True, text=True, timeout=30, check=False,
        )
        if ra.returncode != 0:
            raise RuntimeError(f"repo-add başarısız ({ra.returncode}): {ra.stderr.strip() or ra.stdout.strip()}")

        db_sig = Path(str(db_path) + ".sig")
        if not db_sig.is_file():
            raise RuntimeError("Depo veritabanı GPG imzası (.db.tar.gz.sig) üretilemedi.")
        ver_db = subprocess.run(["gpg", "--verify", str(db_sig), str(db_path)], env=env, capture_output=True, text=True, timeout=20, check=False)
        if ver_db.returncode != 0:
            raise RuntimeError(f"Depo DB GPG imza doğrulaması başarısız: {ver_db.stderr.strip()}")

        return {
            "ok": True,
            "package_path": str(dst_pkg),
            "package_sig": str(dst_sig),
            "package_sha256": sha256_file(dst_pkg),
            "repo_db": str(db_path),
            "repo_db_sig": str(db_sig),
            "signature_verified": True,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build & GPG-sign yaver-linux-helpers Arch/CachyOS package and repo DB.")
    parser.add_argument("--output-repo", type=Path, required=True, help="Output directory for signed package & repo DB")
    parser.add_argument("--gpg-key", required=True, help="GPG key fingerprint/ID for package & repo signing")
    parser.add_argument("--repo-name", default="yaver-local")
    parser.add_argument("--pkgver", default="")
    parser.add_argument("--pkgrel", default="")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    res = build_signed_package_and_repo(
        repo_root=root,
        output_repo_dir=args.output_repo,
        gpg_key=args.gpg_key,
        repo_name=args.repo_name,
        pkgver=args.pkgver,
        pkgrel=args.pkgrel,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
