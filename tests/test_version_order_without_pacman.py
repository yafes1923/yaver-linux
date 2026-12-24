"""2026-12-24: without `vercmp` versions were compared as text, so 8.9 counted as newer than 8.10 and its flaw went unseen."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.agent import guardian

ORDERED = (  # (older, newer), from pacman's vercmp documentation and test list
    ("8.9.0-1", "8.10.1-1"), ("1.2", "1.10"), ("1.0a", "1.0b"), ("1.0b", "1.0beta"), ("1.0beta", "1.0p"), ("1.0pre", "1.0rc"),
    ("1.0rc", "1.0"), ("1.0", "1.0.a"), ("1.0.a", "1.0.1"), ("1.5.b", "1.5.1"), ("1.5b", "1.5.1"), ("1.0-1", "1.0-2"),
    ("1.0-9", "1.0-10"), ("9.9-1", "1:0.1-1"), ("1:1.0-1", "2:0.9-1"), ("2.0", "2_0_1"), ("6.12.9.arch1-1", "6.12.10.arch1-1"),
)
SAME = (("1.0", "1.0"), ("1.0-1", "1.0"), ("0:1.0-1", "1.0-1"), ("1.05", "1.5"), ("1.0", "1_0"))


class VersionOrderTest(unittest.TestCase):
    def test_the_python_rules_order_versions_like_pacman(self):
        for old, new in ORDERED:
            with self.subTest(old=old, new=new):
                self.assertEqual((guardian._vercmp_plain(old, new), guardian._vercmp_plain(new, old)), (-1, 1))
        for a, b in SAME:
            self.assertEqual(guardian._vercmp_plain(a, b), 0, (a, b))

    @unittest.skipUnless(shutil.which("vercmp"), "pacman yok")
    def test_the_python_rules_agree_with_the_real_tool(self):
        for a, b in (*ORDERED, *SAME):
            real = int(subprocess.run(["vercmp", a, b], capture_output=True, text=True, check=True).stdout)
            self.assertEqual(guardian._vercmp_plain(a, b), real, (a, b))

    def test_an_affected_package_is_found_without_the_tool(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(guardian.shutil, "which", return_value=None):
            found = guardian.check_arch_package_vulnerabilities(
                Path(folder) / "adv.json", allow_network=False, installed_override={"curl": "8.9.0-1"},
                advisories_override=[{"name": "AVG-1", "status": "fixed", "severity": "Critical", "packages": ["curl"],
                                      "fixed": "8.10.1-1", "issues": ["CVE-2026-88001"]}])
        self.assertEqual([m["package"] for m in found["matched"]], ["curl"])


if __name__ == "__main__":
    unittest.main()
