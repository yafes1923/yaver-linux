"""2026-12-24: without `vercmp` versions were compared as text, so 8.9 counted as newer than 8.10 and its flaw went unseen."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux import central_update_providers as central
from yaver_linux.agent import guardian
from yaver_linux.pacman_order import pacman_order

ORDERED = (  # (older, newer); the first four rows are from pacman's own test/util/vercmptest.sh
    ("1.5.0", "1.5.1"), ("1.5-2", "1.5.1-1"), ("1.5b-1", "1.5"), ("1.0a", "1.0alpha"), ("1.0alpha", "1.0b"), ("1.0beta", "1.0rc"),
    ("1.0rc", "1.0"), ("1.5", "1.5.a"), ("1.5.b", "1.5.1"), ("1.5-1", "1.5.b"), ("2.0a", "2.0.a"), ("2_a", "2___a"), ("0:1.0", "0:1.1"),
    ("0:1.1-1", "1:1.0-1"), ("1.1", "1:1.0"),
    ("8.9.0-1", "8.10.1-1"), ("8.9", "8.10"), ("1.0-9", "1.0-10"), ("6.12.9.arch1-1", "6.12.10.arch1-1"), ("9:1-1", "10:1-1"),
    ("1." + "9" * 5000, "1.1" + "0" * 5000),
)
SAME = (("1.5.0-1", "1.5.0-1"), ("1.5", "1.5-1"), ("2.0", "2_0"), ("2.0_a", "2_0.a"), ("0:1.0", "1.0"), ("1.05", "1.5"), (":1.0", "1.0"), ("", ""))


class VersionOrderTest(unittest.TestCase):
    def test_the_python_rules_order_versions_like_pacman(self):
        for old, new in ORDERED:
            with self.subTest(old=old[:20], new=new[:20]):
                self.assertEqual((pacman_order(old, new), pacman_order(new, old)), (-1, 1))
        for a, b in SAME:
            self.assertEqual((pacman_order(a, b), pacman_order(b, a)), (0, 0), (a, b))

    @unittest.skipUnless(shutil.which("vercmp"), "pacman yok")
    def test_the_python_rules_agree_with_the_real_tool(self):
        for a, b in (*ORDERED, *SAME):
            real = int(subprocess.run(["vercmp", a, b], capture_output=True, text=True, check=True).stdout)
            self.assertEqual(pacman_order(a, b), real, (a[:20], b[:20]))

    def test_a_tool_that_hangs_or_fails_changes_nothing(self):
        for result in ({"side_effect": subprocess.TimeoutExpired("vercmp", 2)}, {"side_effect": OSError()},
                       {"return_value": subprocess.CompletedProcess([], 1, "", "")}, {"return_value": subprocess.CompletedProcess([], 0, "", "")}):
            with patch.object(guardian.shutil, "which", return_value="/usr/bin/vercmp"), patch.object(guardian.subprocess, "run", **result):
                self.assertEqual((guardian._vercmp("8.9.0-1", "8.10.1-1"), guardian._vercmp("8.10.1-1", "8.9.0-1")), (-1, 1))

    def test_the_update_centre_does_not_offer_an_older_version(self):
        with patch.object(central.shutil, "which", return_value=None):
            self.assertFalse(central._vercmp_newer("8.9.0-1", "8.10.1-1"))
            self.assertTrue(central._vercmp_newer("8.10.1-1", "8.9.0-1"))

    def test_an_affected_package_is_found_and_a_fixed_one_is_not(self):
        advisory = {"name": "AVG-1", "status": "fixed", "severity": "Critical", "packages": ["curl"], "fixed": "8.10.1-1",
                    "issues": ["CVE-2026-88001"]}
        for installed, expected in (("8.9.0-1", ["curl"]), ("8.10.1-1", []), ("8.11.0-1", [])):
            with tempfile.TemporaryDirectory() as folder, patch.object(guardian.shutil, "which", return_value=None):
                found = guardian.check_arch_package_vulnerabilities(
                    Path(folder) / "adv.json", allow_network=False, installed_override={"curl": installed}, advisories_override=[advisory])
            self.assertEqual([m["package"] for m in found["matched"]], expected, installed)


if __name__ == "__main__":
    unittest.main()
