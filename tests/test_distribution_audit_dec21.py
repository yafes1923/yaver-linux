"""tools/audit_distribution.py — dağıtım güvenlik denetimi testleri (2026-12-21).

Gizli değer ve kişisel yol örnekleri çalışma anında rastgele üretilir; bu dosyanın
kendisi depo denetiminde bulgu üretmez.
"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import string
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import unittest
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import audit_distribution as ad  # noqa: E402

_ALNUM = string.ascii_letters + string.digits


def _rand(n: int) -> str:
    while True:
        tok = "".join(secrets.choice(_ALNUM) for _ in range(n))
        if not ad._is_placeholder(tok):
            return tok


def _version() -> str:
    import re
    txt = (REPO_ROOT / "src/yaver_linux/__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__\s*=\s*["\']([^"\']+)', txt).group(1)


def _requires() -> list[str]:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return list(data.get("project", {}).get("dependencies") or [])


def _logo(name: str) -> bytes:
    return (REPO_ROOT / "assets" / name).read_bytes()


def _private_pem() -> str:
    body = "\n".join(base64.b64encode(secrets.token_bytes(48)).decode() for _ in range(3))
    return "-----BEGIN " + "PRIVATE KEY-----\n" + body + "\n-----END " + "PRIVATE KEY-----\n"


def _pkg_info(version: str) -> bytes:
    lines = ["Metadata-Version: 2.4", "Name: yaver-linux", f"Version: {version}"]
    lines += [f"Requires-Dist: {r}" for r in _requires()]
    return ("\n".join(lines) + "\n\nAçıklama\n").encode("utf-8")


def _write_tar(path: Path, files: dict[str, tuple[bytes, int]], *, prefix: str, extra=None) -> Path:
    with tarfile.open(path, "w:gz") as tf:
        for rel, (data, mode) in files.items():
            info = tarfile.TarInfo(f"{prefix}/{rel}")
            info.size = len(data)
            info.mode = mode
            tf.addfile(info, io.BytesIO(data))
        for info in extra or []:
            tf.addfile(info, io.BytesIO(b"x" * info.size) if info.isfile() else None)
    return path


def _write_wheel(path: Path, files: dict[str, tuple[bytes, int]]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for rel, (data, mode) in files.items():
            zi = zipfile.ZipInfo(rel)
            zi.external_attr = (0o100000 | mode) << 16
            zf.writestr(zi, data)
    return path


def _clean_sdist_files(version: str) -> dict[str, tuple[bytes, int]]:
    files = {
        "PKG-INFO": (_pkg_info(version), 0o644),
        "pyproject.toml": ((REPO_ROOT / "pyproject.toml").read_bytes(), 0o644),
        "LICENSE": (b"GPL-3.0-or-later\n", 0o644),
        "THIRD_PARTY_NOTICES.md": (b"# Notices\n", 0o644),
        "kur.sh": (b"#!/bin/sh\necho kur\n", 0o755),
        "src/yaver_linux/__init__.py": (f'__version__ = "{version}"\n'.encode(), 0o644),
        "docs/screenshots/ana-ekran.png": (b"\x89PNG fake", 0o644),
        "tests/test_x.py": (b'ORNEK = "sk-test-1234567890abcdefghij"\nP = "/home/testuser/a"\n', 0o644),
    }
    for d in ad.LOGO_DIRS_SOURCE:
        for n in ad.APPROVED_LOGO_SHA256:
            files[f"{d}/{n}"] = (_logo(n), 0o644)
    return files


def _clean_wheel_files(version: str) -> dict[str, tuple[bytes, int]]:
    di = f"yaver_linux-{version}.dist-info"
    files = {
        "yaver_linux/__init__.py": (f'__version__ = "{version}"\n'.encode(), 0o644),
        f"{di}/METADATA": (_pkg_info(version), 0o644),
        f"{di}/licenses/LICENSE": (b"GPL\n", 0o644),
        f"{di}/licenses/THIRD_PARTY_NOTICES.md": (b"# Notices\n", 0o644),
    }
    for n in ad.APPROVED_LOGO_SHA256:
        files[f"yaver_linux/assets/{n}"] = (_logo(n), 0o644)
    return files


class DistributionAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="yaver-audit-")
        self.tmp = Path(self._td.name)
        self.version = _version()

    def tearDown(self) -> None:
        self._td.cleanup()

    def _cats(self, report: ad.Report, source: str | None = None) -> set[str]:
        return {f.category for f in report.failing if source is None or f.source == source}

    def test_clean_sdist_and_wheel_pass(self) -> None:
        sd = _write_tar(self.tmp / "y.tar.gz", _clean_sdist_files(self.version), prefix=f"yaver_linux-{self.version}")
        wh = _write_wheel(self.tmp / "y.whl", _clean_wheel_files(self.version))
        report = ad.audit(repo=REPO_ROOT, sdists=[sd], wheels=[wh])
        self.assertEqual([(f.source, f.category, f.path, f.message_tr) for f in report.failing], [])
        d = report.to_dict()
        self.assertTrue(d["ok"])
        self.assertEqual(report.checks["version:wheel"], self.version)
        self.assertEqual(report.checks["license:wheel"], "var")
        self.assertEqual(report.checks["third_party_notices:sdist"], "var")
        self.assertEqual(report.checks[f"logo:wheel:yaver_linux/assets/yaver-linux.png"], "onaylı")
        self.assertGreaterEqual(int(report.checks["sir_kalibi:sentetik_atlandi"]), 1)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = ad.main(["--repo", str(REPO_ROOT), "--sdist", str(sd), "--wheel", str(wh)])
        self.assertEqual(rc, 0)

    def test_dirty_sdist_detects_every_category(self) -> None:
        files = _clean_sdist_files(self.version)
        real_home = "/home/" + "mehmet" + "kaya"
        files.update({
            "PKG-INFO": (_pkg_info("9.9.9"), 0o644),
            "src/yaver_linux/config.py": (f'KEY = "sk-ant-{_rand(40)}"\nGH = "ghp_{_rand(36)}"\n'.encode(), 0o644),
            "src/yaver_linux/slack.py": (f'T = "xoxb-{_rand(24)}"\nG = "AIza{_rand(35)}"\n'.encode(), 0o644),
            "src/yaver_linux/yol.py": (f'P = "{real_home}/Belgeler"\n'.encode(), 0o644),
            "src/yaver_linux/izinli.py": (f'P = "{real_home}"  # audit-distribution: allow\n'.encode(), 0o644),
            "packaging/release.pem": (_private_pem().encode(), 0o644),
            "packaging/signing.key": (b"k", 0o600),
            ".runtime/preferences.json": (b"{}", 0o644),
            ".dev/kanit.png": (b"\x89PNG", 0o644),
            "data/memory.sqlite3": (b"SQLite format 3\x00", 0o644),
            "profile/Cookies": (b"\x00", 0o644),
            "logs/debug.log": (b"log", 0o644),
            "docs/ekran-goruntusu.png": (b"\x89PNG", 0o644),
            "tools/herkes.py": (b"x = 1\n", 0o666),
            "tools/beklenmeyen.py": (b"#!/usr/bin/env python3\n", 0o755),
            "assets/yaver-linux.png": (b"\x89PNG kurcalanmis", 0o644),
        })
        files.pop("THIRD_PARTY_NOTICES.md")
        link = tarfile.TarInfo(f"yaver_linux-{self.version}/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        evil = tarfile.TarInfo("../kacak.txt")
        evil.size = 1
        sd = _write_tar(self.tmp / "kirli.tar.gz", files, prefix=f"yaver_linux-{self.version}", extra=[link, evil])
        report = ad.audit(repo=REPO_ROOT, sdists=[sd])
        cats = self._cats(report, "sdist") | self._cats(report)
        for cat in ("sir_kalibi", "kisisel_yol", "imza_anahtari", "yasak_dizin", "veritabani_cerez", "log_gecici",
                    "ekran_goruntusu", "izin", "logo", "lisans", "sembolik_baglanti", "arsiv_guvenligi", "surum"):
            self.assertIn(cat, cats, cat)
        paths = {f.path for f in report.failing}
        self.assertIn("src/yaver_linux/config.py", paths)
        self.assertNotIn("src/yaver_linux/izinli.py", paths)  # satır içi izin işareti
        self.assertNotIn("tests/test_x.py", paths)  # sentetik test değerleri
        self.assertNotIn("docs/screenshots/ana-ekran.png", paths)
        secret_details = [f.detail for f in report.findings if f.category == "sir_kalibi"]
        self.assertTrue(all("karakter" in d for d in secret_details))  # değer maskeli
        payload = json.dumps(report.to_dict(), ensure_ascii=False)
        self.assertNotIn("sk-ant-", payload.replace("sk-ant-…", ""))
        self.assertNotIn(real_home, payload)
        perm_msgs = [f.message_tr for f in report.failing if f.category == "izin"]
        self.assertTrue(any("Herkesçe yazılabilir" in m for m in perm_msgs))
        self.assertTrue(any("Beklenen listede olmayan" in m for m in perm_msgs))
        summary = ad.summary_tr(report)
        self.assertIn("engelleyici bulgu", summary)
        out = self.tmp / "rapor.json"
        with contextlib.redirect_stdout(io.StringIO()):
            rc = ad.main(["--repo", str(REPO_ROOT), "--sdist", str(sd), "--json", str(out)])
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(out.read_text(encoding="utf-8"))["ok"])

    def test_wheel_missing_notices_and_executable_detected(self) -> None:
        files = _clean_wheel_files(self.version)
        files.pop(f"yaver_linux-{self.version}.dist-info/licenses/THIRD_PARTY_NOTICES.md")
        files["yaver_linux/calistir.py"] = (b"x", 0o755)
        files["yaver_linux/assets/yaver-linux.svg"] = (b"<svg/>", 0o644)
        report = ad.audit(repo=REPO_ROOT, wheels=[_write_wheel(self.tmp / "w.whl", files)])
        msgs = {(f.category, f.path) for f in report.failing}
        self.assertIn(("lisans", "THIRD_PARTY_NOTICES.md"), msgs)
        self.assertIn(("izin", "yaver_linux/calistir.py"), msgs)
        self.assertIn(("logo", "yaver_linux/assets/yaver-linux.svg"), msgs)

    def test_git_ls_files_source(self) -> None:
        if shutil.which("git") is None:
            self.skipTest("git yok")
        repo = self.tmp / "repo"
        repo.mkdir()
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env)
        (repo / "LICENSE").write_text("GPL\n", encoding="utf-8")
        (repo / "THIRD_PARTY_NOTICES.md").write_text("#\n", encoding="utf-8")
        (repo / "pyproject.toml").write_text('[project]\nname="x"\nversion="0.1.0"\ndependencies=[]\n', encoding="utf-8")
        (repo / "sir.txt").write_text(f"ghp_{_rand(36)}\n", encoding="utf-8")
        (repo / "izlenmeyen.txt").write_text(f"ghp_{_rand(36)}\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "LICENSE", "THIRD_PARTY_NOTICES.md", "pyproject.toml", "sir.txt"],
                       check=True, env=env)
        report = ad.audit(repo=repo, use_git=True)
        self.assertEqual(report.files_scanned["git"], 4)
        paths = {f.path for f in report.failing if f.category == "sir_kalibi"}
        self.assertEqual(paths, {"sir.txt"})  # izlenmeyen dosya taranmaz
        self.assertIn("sbom", {f.category for f in report.failing})  # SBOM üretici yok


if __name__ == "__main__":
    unittest.main()
