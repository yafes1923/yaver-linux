"""kur.sh installs only archives whose sha256 is recorded in packaging/kilit (no network in these tests)."""
from __future__ import annotations

from pathlib import Path
import re
import sys
import tempfile
import tomllib
import unittest

from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import locked_requirements as lock  # noqa: E402


class LockFileTests(unittest.TestCase):
    def _pins(self, name):
        return {k.partition("|")[0]: v for k, (v, _b) in
                lock.parse_lock((lock.LOCK_DIR / f"{name}.txt").read_text(encoding="utf-8")).items()}

    def test_every_declared_dependency_is_locked_in_range(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        groups = {"cekirdek": project["dependencies"],
                  **{k: v for k, v in project["optional-dependencies"].items() if k != "all"}}
        self.assertEqual(set(groups), {"cekirdek", *lock.EXTRAS})
        for name, deps in groups.items():
            pins = self._pins(name)
            for dep in map(Requirement, deps):
                self.assertIn(lock.norm(dep.name), pins, name)
                self.assertTrue(dep.specifier.contains(pins[lock.norm(dep.name)]), f"{name}: {dep}")

    def test_locks_agree_with_each_other(self):
        seen = {}
        for name in ("cekirdek", *lock.EXTRAS):
            for pkg, version in self._pins(name).items():
                self.assertEqual(seen.setdefault(pkg, version), version, f"{pkg} ({name})")

    def test_unpinned_or_hashless_line_is_refused(self):
        for text in ("numpy>=2.0", "numpy==2.0", "numpy==2.0 \\\n    --hash=sha256:abc"):
            with self.assertRaises(SystemExit):
                lock.parse_lock(text)

    def test_only_missing_or_older_packages_are_selected(self):
        digest = "--hash=sha256:" + "a" * 64
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "cekirdek.txt").write_text(
                f"bir==2.0 \\\n    {digest}\niki==2.0 \\\n    {digest}\nuc==2.0 ; sys_platform == 'linux' \\\n    {digest}\n")
            have = {"bir": "2.0", "iki": "2.1", "uc": "1.9"}
            lines = lock.select([], lock_dir=Path(tmp), installed=have.get)
        self.assertEqual(lines, [f"uc==2.0 ; sys_platform == 'linux' \\\n    {digest}"])
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "cekirdek.txt").write_text(f"playwright==2.0 \\\n    {digest}\n")
            self.assertEqual(lock.select([], lock_dir=Path(tmp), installed=lambda _n: "1.0"), [])
            self.assertEqual(len(lock.select([], lock_dir=Path(tmp), installed=lambda _n: "")), 1)
            for have, wanted in (("2.0rc1", 1), ("2.0.dev3", 1), ("2.0.post1", 0), ("2.0", 0), ("2.0+yerel", 0), ("2.0.1", 0)):  # before it is older, after it is newer
                (Path(tmp) / "cekirdek.txt").write_text(f"bir==2.0 \\\n    {digest}\n")
                self.assertEqual(len(lock.select([], lock_dir=Path(tmp), installed=lambda _n, h=have: h)), wanted, have)
        with self.assertRaises(SystemExit):
            lock.select(["bilinmeyen"])


class RollbackTests(unittest.TestCase):
    A, B = ("--hash=sha256:" + c * 64 for c in "ab")

    def test_only_versions_with_a_recorded_digest_come_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, new = Path(tmp) / "eski", Path(tmp) / "yeni"
            for folder, version, digest in ((old, "1.0", self.A), (new, "2.0", self.B)):
                folder.mkdir()
                (folder / "cekirdek.txt").write_text(f"bir=={version} \\\n    {digest}\nIki=={version} \\\n    {digest}\n")
                (folder / "pocket.txt").write_text(f"torch=={version} \\\n    {digest}\n")
            freeze = "bir==1.0\niki==2.0\nuc==1.0\ntorch==1.0\n-e git+https://example.org/x#egg=yaver\nayni==3\n"
            lines, unknown = lock.rollback(freeze, [old, new], installed={"ayni": "3", "bir": "2.0"}.get)
        self.assertEqual(lines, [f"bir==1.0 \\\n    {self.A}", f"Iki==2.0 \\\n    {self.B}"])
        self.assertEqual(unknown, ["uc==1.0", "torch==1.0"])

    def test_a_missing_old_lock_is_not_an_error(self):
        self.assertEqual(lock.rollback("bir==1.0\n", [Path("/yok")], installed=lambda _n: ""), ([], ["bir==1.0"]))


class InstallerScriptTests(unittest.TestCase):
    def test_no_package_is_ever_installed_from_the_plain_freeze(self):
        text = (ROOT / "kur.sh").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"pip install[^\n]*requirements\.txt")
        self.assertRegex(text[text.index("ROLLBACK_MODE -eq 1"):text.index("begin_step 2")], r"--require-hashes --no-deps --only-binary")

    def test_index_installs_require_hashes(self):
        text = (ROOT / "kur.sh").read_text(encoding="utf-8")
        body = text[text.index('begin_step 3'):]
        installs = [ln for ln in body.splitlines() if re.search(r'pip install --quiet .*(-r|pocket|\$SPEC)|\$\{PIP\[@\]\}', ln)]
        self.assertGreaterEqual(len(installs), 3)
        for ln in installs:
            self.assertTrue("--require-hashes" in ln or ln.strip().endswith('--no-deps --no-build-isolation -e "$ROOT"'), ln)
        self.assertNotIn("--upgrade pip", text)


if __name__ == "__main__":
    unittest.main()
