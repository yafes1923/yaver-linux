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
        with self.assertRaises(SystemExit):
            lock.select(["bilinmeyen"])


class InstallerScriptTests(unittest.TestCase):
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
