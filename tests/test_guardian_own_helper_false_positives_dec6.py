"""Dec 6 real GUI: Guardian raised 'Kesin tehdit' for two things Yaver itself did:
1) its own Playwright candidate probe (/tmp/jarvis-playwright-probe-*/.../node) during a component comparison;
2) the owner-approved yaver-muhafiz-erisim.service unit (realtime persistence + periodic startup-item rule).
Exemptions must rest on provenance (own descendant / byte-identical root-owned unit), never on a name alone."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent import guardian_access_client as gc
from yaver_linux.agent import realtime_guardian as rg


class OwnProbeTests(unittest.TestCase):
    def test_own_descendant_probe_is_exempt(self):
        exe = "/tmp/jarvis-playwright-probe-abc123/candidate/playwright/driver/node"
        # 2026-12-13: lineage alone is not enough; the running binary must also be the managed file.
        with mock.patch.object(rg, "_ancestors", return_value=[4242, 100, 1]), \
             mock.patch.object(rg, "_probe_binary_identity_ok", return_value=True):
            self.assertTrue(rg.is_own_playwright_probe(exe, 999, own_pid=100))

    def test_foreign_process_using_the_same_directory_name_is_not_exempt(self):
        exe = "/tmp/jarvis-playwright-probe-abc123/candidate/playwright/driver/node"
        with mock.patch.object(rg, "_ancestors", return_value=[4242, 77, 1]), \
             mock.patch.object(rg, "_is_jarvis_process", return_value=False):
            self.assertFalse(rg.is_own_playwright_probe(exe, 999, own_pid=100))

    def test_own_descendant_elsewhere_in_tmp_is_not_exempt(self):
        with mock.patch.object(rg, "_ancestors", return_value=[100, 1]):
            self.assertFalse(rg.is_own_playwright_probe("/tmp/payload/node", 999, own_pid=100))

    def test_ancestor_walk_reaches_init_on_this_process(self):
        self.assertIn(os.getppid(), rg._ancestors(os.getpid()))


class AccessUnitProvenanceTests(unittest.TestCase):
    def _unit(self, d: Path, text: str, mode=0o644) -> Path:
        p = d / gc.UNIT_NAME
        p.write_text(text, encoding="utf-8")
        p.chmod(mode)
        return p

    def test_expected_text_comes_from_the_installer(self):
        self.assertIn("ExecStart=/usr/lib/yaver-linux/guardian-access-monitor", gc.expected_unit_text())

    def test_identical_root_owned_unit_is_ours(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._unit(Path(d), gc.expected_unit_text())
            with mock.patch.object(gc, "UNIT_PATH", p), mock.patch.object(gc, "_ROOT_UID", os.getuid()):
                self.assertTrue(gc.is_installed_access_unit(p))

    def test_modified_or_writable_or_misplaced_unit_is_not_ours(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            text = gc.expected_unit_text()
            with mock.patch.object(gc, "_ROOT_UID", os.getuid()):
                p = self._unit(d, text.replace("NoNewPrivileges=yes", "ExecStartPost=/tmp/x"))
                with mock.patch.object(gc, "UNIT_PATH", p):
                    self.assertFalse(gc.is_installed_access_unit(p))
                p = self._unit(d, text, mode=0o666)
                with mock.patch.object(gc, "UNIT_PATH", p):
                    self.assertFalse(gc.is_installed_access_unit(p))
                with mock.patch.object(gc, "UNIT_PATH", d / "elsewhere.service"):
                    self.assertFalse(gc.is_installed_access_unit(p))
            # Not root-owned (the real check).
            p = self._unit(d, text, mode=0o644)
            with mock.patch.object(gc, "UNIT_PATH", p):
                self.assertEqual(gc.is_installed_access_unit(p), os.getuid() == 0)

    def test_enablement_symlink_counts_only_when_it_points_at_the_verified_unit(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            unit = self._unit(d, gc.expected_unit_text())
            wants = d / "multi-user.target.wants"; wants.mkdir()
            link = wants / gc.UNIT_NAME; link.symlink_to(unit)
            other = wants / "evil.service"; other.symlink_to(unit)
            with mock.patch.object(gc, "UNIT_PATH", unit), mock.patch.object(gc, "_ROOT_UID", os.getuid()):
                self.assertTrue(gc.is_installed_access_unit(link))
                self.assertFalse(gc.is_installed_access_unit(other))


if __name__ == "__main__":
    unittest.main()
