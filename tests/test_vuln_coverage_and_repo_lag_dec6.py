"""Dec 6 audit: (1) the vulnerability card claimed ~917 packages were outside the Arch tracker because every
CachyOS rebuild (pkgrel like "1.1") was treated as untracked, although those keep Arch names/versions and are
matched by vercmp; only packages missing from core/extra/multilib are outside coverage. (2) The component
page showed "Yeni sürüm var" for system packages whose newer upstream release is not in the distro repos yet."""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent import guardian as g
from yaver_linux.component_updates import ComponentUpdates


def _run_factory(sync_names):
    def run(cmd, *a, **k):
        if cmd[:2] == ["pacman", "-Q"]:
            return subprocess.CompletedProcess(cmd, 0, "glibc 2.42-1.1\nopenssl 3.5.0-1\nlinux-cachyos 7.3-1\nbrave-bin 1.0-1\n", "")
        if cmd[:2] == ["pacman", "-Slq"]:
            return subprocess.CompletedProcess(cmd, 0, "\n".join(sync_names) + "\n", "")
        raise AssertionError(cmd)
    return run


class VulnCoverageTests(unittest.TestCase):
    def test_cachyos_rebuilds_of_arch_packages_count_as_tracked(self):
        names = ["glibc", "openssl"] + [f"pkg{i}" for i in range(1200)]
        adv = [{"status": "Vulnerable", "packages": ["openssl"], "fixed": "3.5.1-1", "severity": "High",
                "name": "AVG-1", "issues": ["CVE-1"], "type": "x"}]
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(g.shutil, "which", return_value="/usr/bin/pacman"), \
                mock.patch.object(g.subprocess, "run", side_effect=_run_factory(names)):
            out = g.check_arch_package_vulnerabilities(Path(td) / "c.json", advisories_override=adv)
        self.assertEqual(out["cachyos_specific_count"], 2)
        self.assertEqual(sorted(out["untracked_packages"]), ["brave-bin", "linux-cachyos"])
        self.assertEqual([m["package"] for m in out["matched"]], ["openssl"])
        reasons = g.classify_vulnerability_status(out)["unknown_reasons"]
        self.assertTrue(any("linux-cachyos" in r for r in reasons), reasons)

    def test_unreadable_sync_db_falls_back_to_name_heuristic(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(g.shutil, "which", return_value="/usr/bin/pacman"), \
                mock.patch.object(g.subprocess, "run", side_effect=_run_factory([])):
            out = g.check_arch_package_vulnerabilities(Path(td) / "c.json", advisories_override=[])
        self.assertEqual(out["untracked_packages"], ["linux-cachyos"])


class RepoLagTests(unittest.TestCase):
    def _cu(self):
        return ComponentUpdates.__new__(ComponentUpdates)

    def test_upstream_ahead_but_not_in_repo_is_not_offered_as_update(self):
        cu = self._cu()
        cu.venv_updater = mock.Mock(list_backups=lambda _id: [])
        row = {"id": "python", "installed": "3.14.10-3", "ownership_kind": "system_pacman", "status": ""}
        with mock.patch.object(ComponentUpdates, "_python_for_component", return_value=None, create=True):
            with mock.patch.object(ComponentUpdates, "_repo_has_newer", return_value=False):
                held = cu._evaluate_row_status(dict(row), "3.15.2")
            with mock.patch.object(ComponentUpdates, "_repo_has_newer", return_value=True):
                offered = cu._evaluate_row_status(dict(row), "3.15.2")
        self.assertIn("dağıtım deposuna henüz gelmedi", held["status"])
        self.assertEqual(offered["status"], "Yeni sürüm var")

    def test_repo_comparison_uses_vercmp(self):
        cu = self._cu()
        si = "Repository : core\nName : python\nVersion : 3.14.10-3\n"
        with mock.patch("yaver_linux.component_updates.command", return_value=si), \
                mock.patch("yaver_linux.component_updates.shutil.which", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch("yaver_linux.component_updates.subprocess.run",
                           side_effect=lambda c, **k: subprocess.CompletedProcess(c, 0, "1\n" if c[2] == "3.14.9-1" else "0\n", "")):
            self.assertFalse(cu._repo_has_newer({"id": "python", "installed": "3.14.10-3"}))
            self.assertTrue(cu._repo_has_newer({"id": "python", "installed": "3.14.9-1"}))


class QuickScanAfterRestartTests(unittest.TestCase):
    def test_quick_scan_without_memory_uses_offline_cache_not_unreachable(self):
        with tempfile.TemporaryDirectory() as td:
            svc = g.GuardianService(Path(td))
            seen = {}
            def fake(cache, allow_network=True, **k):
                seen["net"] = allow_network
                return {"available": True, "advisory_fresh": True, "matched": [], "installed_count": 3}
            with mock.patch.object(g, "check_arch_package_vulnerabilities", side_effect=fake):
                snap = svc.collect_snapshot(include_vulnerabilities=False, allow_network=False)
        self.assertIs(seen.get("net"), False)
        self.assertTrue(snap["vulnerabilities"]["available"])


if __name__ == "__main__":
    unittest.main()
