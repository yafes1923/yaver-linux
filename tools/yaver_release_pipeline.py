#!/usr/bin/env python3
"""Yaver Linux — Geliştirici ortak sürüm yükseltme, GPG imzalama ve imzalı depo hazırlama aracı.

İlkeler:
- GPG parolası YALNIZCA geliştiricinin imzalama adımında (`pinentry`) istenir; normal kullanıcı
  güncellemelerinde yalnızca güvenilir açık anahtarla doğrulama yapılır.
- İmzalama öncesi GPG anahtarının geçerliliği, iptal durumu ve son kullanma tarihi zorunlu denetlenir.
- Gerçek `git tag`, `git push` veya GitHub Release YAYIMLAMAZ; özel anahtarları depo veya günlüğe yazmaz.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
TOOLS_DIR = REPO_ROOT / "tools"
for p in (str(SRC_DIR), str(TOOLS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from yaver_linux.app_updates import is_stable_semver  # noqa: E402
from yaver_linux.central_update_providers import check_gpg_key_health  # noqa: E402

HELPER_SOURCE_PATHS = (
    "packaging/PKGBUILD",
    "src/yaver_linux/actions/management_helper.py",
    "src/yaver_linux/actions/admin_helper.py",
    "src/yaver_linux/actions/privileged_setup.py",
    "tools/build_setup_helper.py",
)
MONITOR_SOURCE_PATHS = (
    "src/yaver_linux/actions/guardian_access_monitor.py",
    "tools/install_guardian_access_monitor.py",
    "tools/build_guardian_access_monitor.py",
)


def detect_changed_components(repo_root: Path = REPO_ROOT, *, base_ref: str = "HEAD~1") -> dict[str, Any]:
    """Inspect changed source files to identify which Yaver components need a version bump/rebuild."""
    files: set[str] = set()
    for cmd in (
        ["git", "diff", "--name-only", base_ref],
        ["git", "status", "--porcelain"],
    ):
        r = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True, timeout=10, check=False)
        if r.returncode != 0:
            continue
        for line in r.stdout.splitlines():
            clean = line[3:].strip() if cmd[1] == "status" and len(line) > 3 else line.strip()
            if clean:
                files.add(clean)

    changed: list[str] = []
    if any(f in HELPER_SOURCE_PATHS or f.startswith("packaging/") for f in files):
        changed.append("yaver-helpers")
    if any(f in MONITOR_SOURCE_PATHS for f in files):
        changed.append("yaver-muhafiz-erisim")
    if any(f.startswith(("src/yaver_linux/", "rust/", "assets/", "pyproject.toml")) for f in files):
        changed.append("yaver-app")
    if any(f.startswith("rust/") for f in files):
        changed.append("yaver-rust-core")
    return {"changed_components": changed, "changed_files_count": len(files), "files": sorted(files)[:40]}


def bump_app_version(repo_root: Path, new_version: str) -> dict[str, str]:
    """Update `pyproject.toml` and `src/yaver_linux/__init__.py` to a validated stable semver."""
    ver = str(new_version or "").strip()
    if not is_stable_semver(ver):
        raise ValueError(f"Geçersiz kararlı sürüm biçimi (X.Y.Z beklenir): {ver}")
    pyproject = repo_root / "pyproject.toml"
    init_py = repo_root / "src" / "yaver_linux" / "__init__.py"
    old_ver = ""
    if pyproject.is_file():
        text = pyproject.read_text(encoding="utf-8")
        m = re.search(r'^version\s*=\s*"([^"]+)"', text, flags=re.MULTILINE)
        old_ver = m.group(1) if m else ""
        updated = re.sub(r'^version\s*=\s*"[^"]+"', f'version = "{ver}"', text, count=1, flags=re.MULTILINE)
        pyproject.write_text(updated, encoding="utf-8")
    if init_py.is_file():
        text = init_py.read_text(encoding="utf-8")
        updated = re.sub(r'^__version__\s*=\s*"[^"]+"', f'__version__ = "{ver}"', text, count=1, flags=re.MULTILINE)
        init_py.write_text(updated, encoding="utf-8")
    return {"component": "yaver-app", "old_version": old_ver, "new_version": ver}


def bump_helper_pkgbuild(repo_root: Path, *, pkgver: str = "", pkgrel: str = "") -> dict[str, str]:
    """Update `pkgver` and/or `pkgrel` in `packaging/PKGBUILD`."""
    pkgbuild = repo_root / "packaging" / "PKGBUILD"
    if not pkgbuild.is_file():
        raise FileNotFoundError(f"PKGBUILD bulunamadı: {pkgbuild}")
    text = pkgbuild.read_text(encoding="utf-8")
    m_v = re.search(r"^pkgver=(\S+)", text, flags=re.MULTILINE)
    m_r = re.search(r"^pkgrel=(\S+)", text, flags=re.MULTILINE)
    cur_v = m_v.group(1) if m_v else ""
    cur_r = m_r.group(1) if m_r else "1"

    new_v = cur_v
    new_r = cur_r
    if pkgver:
        if not is_stable_semver(pkgver):
            raise ValueError(f"Geçersiz yardımcı sürümü (X.Y.Z beklenir): {pkgver}")
        new_v = pkgver.strip()
        text = re.sub(r"^pkgver=.*$", f"pkgver={new_v}", text, count=1, flags=re.MULTILINE)
        if not pkgrel:
            new_r = "1"
            text = re.sub(r"^pkgrel=.*$", f"pkgrel={new_r}", text, count=1, flags=re.MULTILINE)
    if pkgrel:
        if not re.fullmatch(r"[1-9]\d*", pkgrel.strip()):
            raise ValueError(f"Geçersiz pkgrel değeri: {pkgrel}")
        new_r = pkgrel.strip()
        text = re.sub(r"^pkgrel=.*$", f"pkgrel={new_r}", text, count=1, flags=re.MULTILINE)
    pkgbuild.write_text(text, encoding="utf-8")
    return {"component": "yaver-helpers", "old": f"{cur_v}-{cur_r}", "new": f"{new_v}-{new_r}"}


def build_and_verify_signed_helper_repo(
    *,
    repo_root: Path,
    output_repo_dir: Path,
    gpg_key: str = "",
    gnupg_home: Path | None = None,
    repo_name: str = "yaver-local",
) -> dict[str, Any]:
    """Preflight GPG key health, build & GPG-sign `yaver-linux-helpers`, and verify the local repo."""
    from build_signed_helper_repo import build_signed_package_and_repo, verify_signed_repo
    from setup_signed_helpers import _mark_authorized_gpg, detect_default_gpg_fingerprint, validate_gpg_fingerprint

    fpr = gpg_key.strip() or detect_default_gpg_fingerprint(gnupg_home=gnupg_home)
    if not fpr:
        raise ValueError("İmzalı yardımcı paketi için geçerli bir GPG gizli anahtarı bulunamadı.")
    fpr = validate_gpg_fingerprint(fpr)

    health = check_gpg_key_health(fpr, gnupg_home=gnupg_home)
    if not health.get("ok") or health.get("status") in ("expired", "revoked", "missing"):
        raise ValueError(health.get("warning_tr") or health.get("label_tr") or "GPG anahtarı geçersiz.")

    if gnupg_home is None:
        _mark_authorized_gpg("yaver_release_pipeline_sign_helpers")

    build_res = build_signed_package_and_repo(
        repo_root=repo_root,
        output_repo_dir=output_repo_dir,
        gpg_key=fpr,
        repo_name=repo_name,
        gnupg_home=gnupg_home,
    )
    # Create deterministic relative pacman DB symlinks inside output_repo_dir
    for target, link_name in (
        (f"{repo_name}.db.tar.gz", f"{repo_name}.db"),
        (f"{repo_name}.db.tar.gz.sig", f"{repo_name}.db.sig"),
        (f"{repo_name}.files.tar.gz", f"{repo_name}.files"),
        (f"{repo_name}.files.tar.gz.sig", f"{repo_name}.files.sig"),
    ):
        lp = output_repo_dir / link_name
        if lp.is_symlink() or lp.exists():
            lp.unlink()
        lp.symlink_to(target)

    ver_res = verify_signed_repo(output_repo_dir, repo_name=repo_name, gnupg_home=gnupg_home)
    if not ver_res.get("ok"):
        raise RuntimeError(f"İmzalı depo doğrulaması başarısız: {ver_res}")

    return {
        "ok": True,
        "gpg_health": health,
        "build": build_res,
        "verify": ver_res,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Yaver Linux geliştirici sürüm ve imzalı yardımcı hazırlama hattı")
    parser.add_argument("--detect-changes", action="store_true", help="Değişen bileşenleri git üzerinden belirle")
    parser.add_argument("--check-gpg", action="store_true", help="GPG anahtarının geçerlilik ve son kullanma tarihini denetle")
    parser.add_argument("--gpg-key", default="", help="GPG parmak izi (boş bırakılırsa varsayılan anahtar seçilir)")
    parser.add_argument("--bump-app-version", default="", help="Ana uygulama sürümünü yükselt (X.Y.Z)")
    parser.add_argument("--bump-helper-version", default="", help="yaver-linux-helpers pkgver değerini yükselt (X.Y.Z)")
    parser.add_argument("--bump-helper-pkgrel", default="", help="yaver-linux-helpers pkgrel değerini yükselt")
    parser.add_argument("--build-signed-helpers", action="store_true", help="İmzalı yaver-linux-helpers paketi ve deposu üret")
    parser.add_argument("--output-repo", type=Path, default=REPO_ROOT / "dist" / "yaver-local", help="İmzalı depo çıktı dizini")
    args = parser.parse_args(argv)

    report: dict[str, Any] = {"ok": True}
    if args.detect_changes:
        report["changes"] = detect_changed_components(REPO_ROOT)
    if args.check_gpg:
        report["gpg_health"] = check_gpg_key_health(args.gpg_key or None)
    if args.bump_app_version:
        report["app_bump"] = bump_app_version(REPO_ROOT, args.bump_app_version)
    if args.bump_helper_version or args.bump_helper_pkgrel:
        report["helper_bump"] = bump_helper_pkgbuild(
            REPO_ROOT, pkgver=args.bump_helper_version, pkgrel=args.bump_helper_pkgrel
        )
    if args.build_signed_helpers:
        report["signed_helpers"] = build_and_verify_signed_helper_repo(
            repo_root=REPO_ROOT,
            output_repo_dir=args.output_repo.resolve(),
            gpg_key=args.gpg_key,
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
