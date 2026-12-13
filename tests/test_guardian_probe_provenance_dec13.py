"""Guardian runs as its own daemon; the Playwright probe is started by the Yaver GUI (2026-12-13).

Real false alarm: /tmp/jarvis-playwright-probe-*/candidate/playwright/driver/node (PID 114480) was reported as
a suspicious process, because the exemption only looked for the Guardian's own PID among the ancestors.
The exemption now rests on provenance and integrity, never on the directory name or /tmp:
  - lineage: an ancestor is a Yaver process (same user, the Yaver interpreter, `-m yaver_linux...`);
  - identity: the running binary is the very file of a Yaver-managed Playwright site (same device/inode,
    owned by the user, not group/world writable) and that site's recorded digest still matches.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent import realtime_guardian as rg

EXE = "/tmp/jarvis-playwright-probe-abc123/candidate/playwright/driver/node"


class LineageTests(unittest.TestCase):
    def test_probe_started_by_the_jarvis_gui_is_exempt_when_the_binary_is_the_managed_file(self):
        with mock.patch.object(rg, "_ancestors", return_value=[5001, 5000, 1]), \
             mock.patch.object(rg, "_is_jarvis_process", side_effect=lambda pid: pid == 5000), \
             mock.patch.object(rg, "_probe_binary_identity_ok", return_value=True):
            self.assertTrue(rg.is_own_playwright_probe(EXE, 999, own_pid=100))

    def test_jarvis_lineage_with_a_foreign_binary_is_reported(self):
        with mock.patch.object(rg, "_ancestors", return_value=[5001, 5000, 1]), \
             mock.patch.object(rg, "_is_jarvis_process", return_value=True), \
             mock.patch.object(rg, "_probe_binary_identity_ok", return_value=False):
            self.assertFalse(rg.is_own_playwright_probe(EXE, 999, own_pid=100))

    def test_managed_binary_launched_by_a_non_jarvis_process_is_reported(self):
        with mock.patch.object(rg, "_ancestors", return_value=[7001, 1]), \
             mock.patch.object(rg, "_is_jarvis_process", return_value=False), \
             mock.patch.object(rg, "_probe_binary_identity_ok", return_value=True):
            self.assertFalse(rg.is_own_playwright_probe(EXE, 999, own_pid=100))

    def test_path_outside_the_probe_layout_is_reported(self):
        with mock.patch.object(rg, "_ancestors", return_value=[100, 1]), \
             mock.patch.object(rg, "_probe_binary_identity_ok", return_value=True):
            for exe in ("/tmp/jarvis-playwright-probe-abc/../evil/node", "/tmp/jarvis-playwright-probe-abc/node",
                        "/var/tmp/x/jarvis-playwright-probe-abc/candidate/node"):
                self.assertFalse(rg.is_own_playwright_probe(exe, 999, own_pid=100), exe)


class YaverProcessTests(unittest.TestCase):
    def test_this_interpreter_running_jarvis_module_is_jarvis(self):
        cmd = [sys.executable, "-m", "yaver_linux.playwright_updates", "--probe"]
        with mock.patch.object(rg, "_proc_cmdline", return_value=cmd), \
             mock.patch.object(rg, "_proc_exe_real", return_value=os.path.realpath(sys.executable)), \
             mock.patch.object(rg, "_proc_uid", return_value=os.getuid()):
            self.assertTrue(rg._is_jarvis_process(1234))

    def test_other_interpreter_or_module_or_user_is_not_jarvis(self):
        good = dict(cmd=[sys.executable, "-m", "yaver_linux"], exe=os.path.realpath(sys.executable), uid=os.getuid())
        for change in ({"cmd": ["/usr/bin/python3", "-m", "http.server"]}, {"exe": "/usr/bin/python3.99"},
                       {"uid": os.getuid() + 1}, {"cmd": ["/usr/bin/python3", "evil.py", "-m", "yaver_linux"]}):
            v = {**good, **change}
            with mock.patch.object(rg, "_proc_cmdline", return_value=v["cmd"]), \
                 mock.patch.object(rg, "_proc_exe_real", return_value=v["exe"]), \
                 mock.patch.object(rg, "_proc_uid", return_value=v["uid"]):
                self.assertFalse(rg._is_jarvis_process(1234), change)


class IdentityTests(unittest.TestCase):
    def _site(self, root: Path) -> Path:
        site = root / "release-x"
        (site / "playwright/driver").mkdir(parents=True)
        node = site / "playwright/driver/node"
        node.write_bytes(b"\x7fELF genuine")
        node.chmod(0o755)
        return site

    def test_same_inode_as_the_managed_file_with_matching_digest(self):
        with tempfile.TemporaryDirectory() as d:
            site = self._site(Path(d))
            st = (site / "playwright/driver/node").stat()
            digest = rg._tree_digest_cached(site)
            with mock.patch.object(rg, "_exe_identity", return_value=(st.st_dev, st.st_ino)), \
                 mock.patch.object(rg, "_managed_playwright_sites", return_value=[(site, digest)]):
                self.assertTrue(rg._probe_binary_identity_ok(999, EXE))

    def test_tampered_site_or_other_inode_fails(self):
        with tempfile.TemporaryDirectory() as d:
            site = self._site(Path(d))
            node = site / "playwright/driver/node"
            st = node.stat()
            with mock.patch.object(rg, "_exe_identity", return_value=(st.st_dev, st.st_ino)), \
                 mock.patch.object(rg, "_managed_playwright_sites", return_value=[(site, "0" * 64)]):
                self.assertFalse(rg._probe_binary_identity_ok(999, EXE))
            with mock.patch.object(rg, "_exe_identity", return_value=(st.st_dev, st.st_ino + 1)), \
                 mock.patch.object(rg, "_managed_playwright_sites", return_value=[(site, None)]):
                self.assertFalse(rg._probe_binary_identity_ok(999, EXE))
            node.chmod(0o777)  # world-writable managed file is not trusted
            with mock.patch.object(rg, "_exe_identity", return_value=(st.st_dev, st.st_ino)), \
                 mock.patch.object(rg, "_managed_playwright_sites", return_value=[(site, None)]):
                self.assertFalse(rg._probe_binary_identity_ok(999, EXE))


if __name__ == "__main__":
    unittest.main()

class DynamicManifestTests(unittest.TestCase):
    def test_only_valid_version_bound_manifests_are_considered(self):
        import json
        from yaver_linux import playwright_updates as pu
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(pu, "ROOT", Path(tmp)):
            root = Path(tmp)
            row = {"version": "2.3.4", "sha256": "a" * 64}
            (root / "current.json").write_text("[]")
            (root / "manifest-2.3.4.json").write_text(json.dumps(row))
            (root / "manifest-2.3.5.json").write_text(json.dumps(dict(row, sha256="b"*64)))
            (root / "manifest-3.4.5.json").symlink_to(root / "manifest-2.3.4.json")
            (root / "backup-manifest.json").write_text(json.dumps(dict(row, location="../backup-2.3.4")))
            self.assertEqual([(p, d) for p, d in rg._managed_playwright_sites() if d],
                             [(root / "release-2.3.4", row["sha256"])])
            (root / "manifest-2.3.4.json").chmod(0o666)
            self.assertFalse(any(d for p, d in rg._managed_playwright_sites()))
