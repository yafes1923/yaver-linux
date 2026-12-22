#!/usr/bin/env python3
"""Yaver Linux — Geliştirici için tek komutla güvenli sürüm hazırlama aracı.

Özellikler:
- Semantik sürüm (X.Y.Z) doğrulaması
- Normal, Önemli (important) veya Zorunlu (mandatory) güncelleme türü seçimi
- Türkçe sürüm notları
- Belirlenimci kaynak paketi (.tar.gz — .git/.runtime/.dev/.venv/sırlar HARİÇ)
- CycloneDX 1.5 JSON SBOM üretimi (yaver-linux-<sürüm>-sbom.cdx.json)
- SHA-256 doğrulama özetleri (SHA256SUMS.txt)
- Ed25519 kriptografik imzalı sürüm manifestosu (yaver-release-manifest.json + .sig)
- Özel anahtarın depo içine yazılmasını kesinlikle engeller
- Gerçek git tag veya GitHub Release OLUŞTURMAZ; yüklemeye hazır imzalı paketi üretir.

Örnek kullanım:
  # 1. Tek seferlik imza anahtar çifti oluştur (depo dışında!)
  python3 tools/prepare_release.py --generate-keypair --key-dir ~/.config/yaver-release-keys

  # 2. Yeni kararlı sürüm paketini hazırla ve imzala
  python3 tools/prepare_release.py \\
      --version 1.0.0 \\
      --level normal \\
      --notes-file docs/release-notes-1.0.0.md \\
      --private-key ~/.config/yaver-release-keys/yaver-release-private.pem \\
      --public-key ~/.config/yaver-release-keys/yaver-release-public.pem
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timedelta, timezone
import importlib.metadata as metadata
import json
import os
from pathlib import Path
import re
import sys
import tarfile
import uuid

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from yaver_linux.app_updates import (  # noqa: E402
    GITHUB_REPO,
    MANAGED_APP_ENTRIES,
    MANIFEST_ASSET_NAME,
    MANIFEST_SIG_ASSET_NAME,
    UPDATE_LEVEL_LABELS_TR,
    is_stable_semver,
)
from yaver_linux.release_trust_root import (  # noqa: E402
    canonical_manifest_bytes,
    generate_ed25519_keypair,
    sha256_file,
    sign_ed25519_bytes,
    verify_manifest_signature,
)

EXCLUDED_NAMES = frozenset({
    ".git",
    ".runtime",
    ".dev",
    ".venv",
    ".models",
    ".playwright-browsers",
    ".tools",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "dist",
    "build",
    "target",
})
EXCLUDED_SUFFIXES = (
    ".pyc", ".pyo", ".pem", ".key", ".p12", ".pfx", ".jks",
    ".sqlite3", ".sqlite3-wal", ".sqlite3-shm",
    ".db", ".db-wal", ".db-shm", ".hmac_key", ".cookies",
)
EXCLUDED_FILENAMES = frozenset({".env", "preferences.json", "cookies.txt"})


def _parse_pyproject_dependencies(pyproject_path: Path) -> list[str]:
    text = pyproject_path.read_text(encoding="utf-8")
    deps: list[str] = []
    for m in re.finditer(r'"([A-Za-z0-9_.-]+(?:[><=!~][^"]*)?)"', text):
        raw = m.group(1)
        if any(raw.startswith(p) for p in ("yaver-linux", "setuptools")):
            continue
        if any(op in raw for op in (">=", "<", "==")):
            deps.append(raw)
    return list(dict.fromkeys(deps))


def build_cyclonedx_sbom(version: str, repo_root: Path) -> dict:
    """CycloneDX 1.5 uyumlu JSON SBOM üretir (kişisel veri veya ev dizini yolu içermez)."""
    pyproject = repo_root / "pyproject.toml"
    declared = _parse_pyproject_dependencies(pyproject) if pyproject.is_file() else []
    components = []
    seen: set[str] = set()
    for spec in declared:
        pkg_name = re.split(r"[><=!~\[]", spec, maxsplit=1)[0].strip()
        if not pkg_name or pkg_name.lower() in seen:
            continue
        seen.add(pkg_name.lower())
        installed_ver = ""
        license_expr = ""
        try:
            dist = metadata.distribution(pkg_name)
            installed_ver = str(dist.version or "")
            lic = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
            if lic and len(lic) <= 64 and "\n" not in lic:
                license_expr = lic.strip()
        except metadata.PackageNotFoundError:
            pass
        comp: dict = {
            "type": "library",
            "name": pkg_name,
            "version": installed_ver or "declared",
            "purl": f"pkg:pypi/{pkg_name.lower()}@{installed_ver}" if installed_ver else f"pkg:pypi/{pkg_name.lower()}",
            "properties": [{"name": "yaver:declared_spec", "value": spec}],
        }
        if license_expr:
            comp["licenses"] = [{"license": {"name": license_expr}}]
        components.append(comp)

    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tools": [{"vendor": "Yaver Linux", "name": "prepare_release.py", "version": version}],
            "component": {
                "type": "application",
                "name": "yaver-linux",
                "version": version,
                "licenses": [{"license": {"id": "GPL-3.0-or-later"}}],
                "purl": f"pkg:github/{GITHUB_REPO}@v{version}",
                "supplier": {"name": "Enes Yücel"},
            },
        },
        "components": components,
    }


def _rewrite_version_bytes(rel_path: str, data: bytes, version: str) -> bytes:
    if rel_path == "src/yaver_linux/__init__.py":
        txt = data.decode("utf-8")
        txt = re.sub(r'(__version__\s*=\s*["\'])([^"\']+)(["\'])', rf"\g<1>{version}\g<3>", txt, count=1)
        return txt.encode("utf-8")
    if rel_path == "pyproject.toml":
        txt = data.decode("utf-8")
        txt = re.sub(r'^(version\s*=\s*["\'])([^"\']+)(["\'])', rf"\g<1>{version}\g<3>", txt, count=1, flags=re.M)
        return txt.encode("utf-8")
    return data


def build_release_archive(
    repo_root: Path,
    version: str,
    dest_tar_gz: Path,
    *,
    stamp_version_in_archive: bool = True,
) -> Path:
    """Yalnızca yönetilen açık kaynak uygulama dosyalarından temiz tar.gz sürüm arşivi oluşturur."""
    prefix = f"yaver-linux-{version}"
    dest_tar_gz.parent.mkdir(parents=True, exist_ok=True)
    fixed_mtime = 1797200000

    with tarfile.open(dest_tar_gz, "w:gz") as tf:
        for entry in MANAGED_APP_ENTRIES:
            src = repo_root / entry
            if not src.exists():
                continue
            if src.is_file():
                files = [src]
            else:
                files = sorted(p for p in src.rglob("*") if p.is_file() and not p.is_symlink())
            for file_path in files:
                rel = file_path.relative_to(repo_root)
                if any(part in EXCLUDED_NAMES for part in rel.parts):
                    continue
                if file_path.name in EXCLUDED_FILENAMES or file_path.name.startswith(".env.") or file_path.name.endswith(EXCLUDED_SUFFIXES):
                    continue
                raw = file_path.read_bytes()
                rel_posix = rel.as_posix()
                if stamp_version_in_archive:
                    raw = _rewrite_version_bytes(rel_posix, raw, version)
                info = tarfile.TarInfo(name=f"{prefix}/{rel_posix}")
                info.size = len(raw)
                info.mtime = fixed_mtime
                info.mode = 0o755 if os.access(file_path, os.X_OK) else 0o644
                info.uid = 0
                info.gid = 0
                info.uname = "root"
                info.gname = "root"
                import io
                tf.addfile(info, io.BytesIO(raw))
    return dest_tar_gz


def prepare_release_bundle(
    *,
    repo_root: Path,
    version: str,
    level: str,
    notes_tr: str,
    private_key_path: Path,
    public_key_path: Path | None,
    output_dir: Path,
    key_id: str = "yaver-release-2026-primary",
    base_download_url: str = "",
    allow_empty_trust_root: bool = False,
    valid_days: int = 0,
) -> dict:
    version = str(version or "").strip().lstrip("vV")
    if not is_stable_semver(version):
        raise ValueError(f"Kararlı semantik sürüm (X.Y.Z) bekleniyor, alınan: {version!r}")
    if level not in UPDATE_LEVEL_LABELS_TR:
        raise ValueError(f"Geçersiz güncelleme türü: {level} (normal | important | mandatory)")

    priv = Path(private_key_path).expanduser().resolve()
    try:
        priv.relative_to(repo_root.resolve())
        raise ValueError("Özel imza anahtarı Git deposu içinde bulunamaz!")
    except ValueError as exc:
        if "Git deposu içinde" in str(exc):
            raise

    if not allow_empty_trust_root:
        from yaver_linux.release_trust_root import TRUSTED_RELEASE_PUBLIC_KEYS
        if not str(TRUSTED_RELEASE_PUBLIC_KEYS.get(key_id) or "").strip():
            raise ValueError(
                f"Güvenlik engeli: release_trust_root.py içindeki TRUSTED_RELEASE_PUBLIC_KEYS[{key_id!r}] boş! "
                "Gerçek sürüm öncesi açık Ed25519 anahtarını gömün (yalnız test için allow_empty_trust_root=True)."
            )

    output_dir.mkdir(parents=True, exist_ok=True)
    archive_name = f"yaver-linux-{version}.tar.gz"
    sbom_name = f"yaver-linux-{version}-sbom.cdx.json"
    archive_path = output_dir / archive_name
    sbom_path = output_dir / sbom_name
    manifest_path = output_dir / MANIFEST_ASSET_NAME
    sig_path = output_dir / MANIFEST_SIG_ASSET_NAME
    sums_path = output_dir / "SHA256SUMS.txt"

    build_release_archive(repo_root, version, archive_path, stamp_version_in_archive=True)
    archive_sha = sha256_file(archive_path)
    archive_size = archive_path.stat().st_size

    sbom = build_cyclonedx_sbom(version, repo_root)
    sbom_path.write_text(json.dumps(sbom, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sbom_sha = sha256_file(sbom_path)

    dl_prefix = (
        base_download_url.rstrip("/")
        if base_download_url
        else f"https://github.com/{GITHUB_REPO}/releases/download/v{version}"
    )
    manifest = {
        "schema_version": 1,
        "app": "yaver-linux",
        "version": version,
        "tag": f"v{version}",
        "channel": "stable",
        "update_level": level,
        "update_level_label_tr": UPDATE_LEVEL_LABELS_TR[level],
        "published_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **({"expires_at": (datetime.now(timezone.utc) + timedelta(days=valid_days)).isoformat(timespec="seconds")}
           if valid_days else {}),
        "min_python": "3.12",
        "key_id": key_id,
        "notes_tr": str(notes_tr or f"Yaver Linux v{version} kararlı sürümü.").strip(),
        "archive": {
            "filename": archive_name,
            "sha256": archive_sha,
            "size": archive_size,
            "url": f"{dl_prefix}/{archive_name}",
        },
        "sbom": {
            "format": "CycloneDX-1.5",
            "filename": sbom_name,
            "sha256": sbom_sha,
            "url": f"{dl_prefix}/{sbom_name}",
        },
    }

    canon_bytes = canonical_manifest_bytes(manifest)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sig_raw = sign_ed25519_bytes(canon_bytes, priv)
    sig_b64 = base64.b64encode(sig_raw).decode("ascii")
    sig_path.write_text(sig_b64 + "\n", encoding="ascii")

    if public_key_path is not None:
        pub_pem = Path(public_key_path).expanduser().read_text(encoding="utf-8")
        ok, detail = verify_manifest_signature(
            manifest_path.read_bytes(),
            sig_path.read_bytes(),
            key_id=key_id,
            trusted_keys={key_id: pub_pem},
        )
        if not ok:
            raise RuntimeError(f"Üretilen sürüm manifestosu öz-doğrulamadan geçemedi: {detail}")

    sums_lines = [
        f"{archive_sha}  {archive_name}",
        f"{sbom_sha}  {sbom_name}",
        f"{sha256_file(manifest_path)}  {MANIFEST_ASSET_NAME}",
        f"{sha256_file(sig_path)}  {MANIFEST_SIG_ASSET_NAME}",
    ]
    sums_path.write_text("\n".join(sums_lines) + "\n", encoding="utf-8")

    return {
        "version": version,
        "level": level,
        "output_dir": str(output_dir),
        "archive": str(archive_path),
        "archive_sha256": archive_sha,
        "sbom": str(sbom_path),
        "manifest": str(manifest_path),
        "signature": str(sig_path),
        "sha256sums": str(sums_path),
        "key_id": key_id,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Yaver Linux — Tek komutla imzalı sürüm ve SBOM hazırlama aracı (tag/release otomatik oluşturmaz)."
    )
    parser.add_argument("--generate-keypair", action="store_true", help="Depo dışında yeni Ed25519 anahtar çifti oluştur")
    parser.add_argument(
        "--key-dir",
        type=Path,
        default=Path.home() / ".config" / "yaver-release-keys",
        help="Anahtar çiftinin kaydedileceği depo dışı güvenli dizin",
    )
    parser.add_argument("--version", help="Kararlı semantik sürüm numarası (ör. 1.0.0)")
    parser.add_argument(
        "--level",
        choices=("normal", "important", "mandatory"),
        default="normal",
        help="Güncelleme türü: normal | important | mandatory",
    )
    parser.add_argument("--notes", default="", help="Türkçe sürüm notları metni")
    parser.add_argument("--notes-file", type=Path, help="Türkçe sürüm notları dosyası (.md veya .txt)")
    parser.add_argument("--private-key", type=Path, help="Depo dışındaki Ed25519 özel imza anahtarı (.pem)")
    parser.add_argument("--public-key", type=Path, help="Doğrulama için Ed25519 açık anahtarı (.pem)")
    parser.add_argument("--key-id", default="yaver-release-2026-primary", help="Güven kökü anahtar kimliği")
    parser.add_argument("--output-dir", type=Path, help="Çıktı dizini (varsayılan: .dev/release-staging/v<sürüm>)")
    parser.add_argument("--allow-empty-trust-root", action="store_true", help="Yalnız test için boş güven köküyle paketlemeye izin ver")
    parser.add_argument("--valid-days", type=int, default=0,
                        help="Manifestin imzalı geçerlilik süresi (gün); 0: süre yazılmaz. Süre dolunca bu sürüm kurulamaz")
    args = parser.parse_args(argv)
    if args.valid_days < 0:
        parser.error("--valid-days negatif olamaz.")

    if args.generate_keypair:
        key_dir = args.key_dir.expanduser().resolve()
        priv, pub = generate_ed25519_keypair(
            key_dir / "yaver-release-private.pem",
            key_dir / "yaver-release-public.pem",
            repo_root=REPO_ROOT,
        )
        print("Ed25519 sürüm imza anahtar çifti oluşturuldu:")
        print(f"  Özel anahtar (0600, ASLA depoya koymayın): {priv}")
        print(f"  Açık anahtar (release_trust_root.py içine ekleyin): {pub}")
        print("\nAçık anahtar içeriği:")
        print(pub.read_text(encoding="utf-8"))
        return 0

    if not args.version or not args.private_key:
        parser.error("Sürüm hazırlamak için --version ve --private-key zorunludur (veya --generate-keypair kullanın).")

    notes_tr = args.notes
    if args.notes_file:
        notes_tr = args.notes_file.expanduser().read_text(encoding="utf-8").strip()

    out_dir = (
        args.output_dir.expanduser().resolve()
        if args.output_dir
        else (REPO_ROOT / ".dev" / "release-staging" / f"v{args.version.lstrip('vV')}")
    )
    res = prepare_release_bundle(
        repo_root=REPO_ROOT,
        version=args.version,
        level=args.level,
        notes_tr=notes_tr,
        private_key_path=args.private_key,
        public_key_path=args.public_key,
        output_dir=out_dir,
        key_id=args.key_id,
        allow_empty_trust_root=bool(args.allow_empty_trust_root),
        valid_days=args.valid_days,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    print("\nNot: Gerçek git tag veya GitHub Release otomatik oluşturulmadı.")
    print(f"Onayladığınızda yayınlamak için:\n  gh release create v{res['version']} \"{out_dir}\"/* --title \"Yaver Linux v{res['version']}\" --notes-file ...")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
