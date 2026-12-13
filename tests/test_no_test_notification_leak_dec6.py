"""Dec 6 owner report: the real desktop showed "Parola kasasına doğrulanmayan erişim — Bilinmeyen süreç
(PID 999999)". It was a synthetic finding from a unit test (temporary profile) whose GuardianService had no
alert callback, so it fell back to a real `notify-send` (and could reach headless speech). Test runs must
never deliver physical notifications/speech; detection and persistence must stay intact."""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from yaver_linux import desktop_notifications as dn
from yaver_linux.agent.guardian import GuardianService


class NoDesktopLeakFromTestsTests(unittest.TestCase):
    def test_runner_is_detected_as_no_side_effect_context(self):
        with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "", "YAVER_DESKTOP_SIDE_EFFECTS": ""}):
            self.assertFalse(dn.desktop_side_effects_allowed())

    def test_explicit_opt_in_still_possible(self):
        with mock.patch.dict(os.environ, {"YAVER_DESKTOP_SIDE_EFFECTS": "1"}):
            self.assertTrue(dn.desktop_side_effects_allowed())

    def test_synthetic_critical_finding_reaches_no_real_desktop_but_is_still_recorded(self):
        with TemporaryDirectory(prefix="jarvis-leak-") as td, \
                mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "", "YAVER_DESKTOP_SIDE_EFFECTS": ""}), \
                mock.patch.object(dn.subprocess, "run") as run, mock.patch.object(dn.subprocess, "Popen") as popen, \
                mock.patch("yaver_linux.audio.configured_tts.ConfiguredTTSSynthesizer") as synth:
            g = GuardianService(Path(td))
            g.ingest_realtime_finding({
                "rule_id": "realtime_password_access",
                "severity": "critical",
                "title_tr": "Parola kasasına doğrulanmayan erişim",
                "measurements_tr": "Bilinmeyen süreç (PID 999999) parola deposuna erişti",
                "evidence": {"target_name": "kdewallet.kwl", "tag": "kwallet", "accessors": [{"pid": 999999}]},
            })
            run.assert_not_called()
            popen.assert_not_called()
            synth.assert_not_called()
            self.assertEqual(len(g.list_issues("active")), 1, "detection/persistence must be unaffected")


class UnattributedWalletSaveTests(unittest.TestCase):
    """A wallet save (e.g. an API key stored from Yaver Settings) closes the file before /proc is scanned,
    so inotify sees a write with no identifiable writer. With the verified wallet daemon running that is the
    normal save path and must not raise a critical alarm; a visible non-legitimate holder still does."""

    def _monitor(self, found):
        from yaver_linux.agent.realtime_guardian import RealtimeGuardianMonitor, IN_CLOSE_WRITE
        m = RealtimeGuardianMonitor(on_finding=found.append)
        m._emit_finding = lambda f, dedup_key="": found.append(f)
        m._wd_map = {1: {"category": "password_store", "tag": "kwallet", "path": Path("/tmp/wallet-dir"),
                         "filenames": None, "label_tr": "KWallet"}}
        return m, IN_CLOSE_WRITE

    def test_unattributed_save_with_daemon_running_is_not_alarmed(self):
        found = []
        m, mask = self._monitor(found)
        with mock.patch("yaver_linux.agent.realtime_guardian.find_accessors_for_path", return_value=[]), \
                mock.patch("yaver_linux.agent.realtime_guardian._legit_store_daemon_running", return_value=True):
            m._handle_inotify_event(1, mask, "kdewallet.kwl")
        self.assertEqual(found, [])

    def test_visible_unknown_holder_still_alarms(self):
        found = []
        m, mask = self._monitor(found)
        holder = [{"pid": 4242, "name": "stealer", "exe": "/tmp/stealer"}]
        with mock.patch("yaver_linux.agent.realtime_guardian.find_accessors_for_path", return_value=holder), \
                mock.patch("yaver_linux.agent.realtime_guardian._legit_store_daemon_running", return_value=True):
            m._handle_inotify_event(1, mask, "kdewallet.kwl")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["severity"], "critical")
        self.assertIn("açık tutan", found[0]["measurements_tr"])


if __name__ == "__main__":
    unittest.main()
