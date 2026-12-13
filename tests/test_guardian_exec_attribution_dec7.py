"""Dec 7 real GUI/system test: `unix_chkpwd chkexpiry` (PAM account check, run on every sudo/Polkit password) opens
/etc/shadow and exits within milliseconds, so the monitor's /proc lookup found nothing and the event became an
unattributed 'high' alert. The monitor now records PID -> program at exec time for PAM helpers that never exec
anything else. Launchers that exec user commands (sudo, pkexec, su) are deliberately NOT attested."""
from __future__ import annotations

import struct
import unittest
from unittest import mock

from yaver_linux.actions import guardian_access_monitor as gm
from tests.test_guardian_access_monitor_dec6 import _event

ETC = struct.pack("=Ii", 8, 1) + b"ETCETCET"
BIN = struct.pack("=Ii", 8, 1) + b"USRBINXX"
GONE = {"pid": 0, "exe": "", "comm": "", "uid": None, "gone": True}


def _monitor():
    m = gm.AccessMonitor({"owner_uid": 1000, "targets": []}, lib=object())
    m.by_handle = {ETC: {"dir": "/etc", "rules": [{"category": "system_secrets", "label": "system", "names": ["shadow"]}]}}
    m.exec_marks = {(BIN, "unix_chkpwd"): "/usr/bin/unix_chkpwd"}
    m._publish = lambda line: None
    return m


class ExecAttributionTests(unittest.TestCase):
    def test_short_lived_pam_helper_is_attributed_from_its_exec(self):
        m = _monitor()
        buf = _event(gm.FAN_OPEN_EXEC, 77, b"USRBINXX", "unix_chkpwd") + _event(gm.FAN_OPEN, 77, b"ETCETCET", "shadow")
        with mock.patch.object(gm, "describe_process", return_value=dict(GONE, pid=77)):
            out = m.handle_events(buf, now=100.0)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["process"]["exe"], "/usr/bin/unix_chkpwd")
        self.assertEqual(out[0]["process"]["exe_source"], "exec")

    def test_unattested_short_lived_reader_stays_unknown(self):
        m = _monitor()
        buf = _event(gm.FAN_OPEN, 88, b"ETCETCET", "shadow")
        with mock.patch.object(gm, "describe_process", return_value=dict(GONE, pid=88)):
            out = m.handle_events(buf, now=100.0)
        self.assertEqual(out[0]["process"]["exe"], "")

    def test_exec_record_expires(self):
        m = _monitor()
        with mock.patch.object(gm, "describe_process", return_value=dict(GONE, pid=77)):
            m.handle_events(_event(gm.FAN_OPEN_EXEC, 77, b"USRBINXX", "unix_chkpwd"), now=100.0)
            out = m.handle_events(_event(gm.FAN_OPEN, 77, b"ETCETCET", "shadow"), now=100.0 + gm.EXEC_TTL_S + 1)
        self.assertEqual(out[0]["process"]["exe"], "")

    def test_live_process_identity_is_never_overridden(self):
        m = _monitor()
        live = {"pid": 77, "exe": "/tmp/evil", "comm": "evil", "uid": 0, "gone": False}
        buf = _event(gm.FAN_OPEN_EXEC, 77, b"USRBINXX", "unix_chkpwd") + _event(gm.FAN_OPEN, 77, b"ETCETCET", "shadow")
        with mock.patch.object(gm, "describe_process", return_value=live):
            out = m.handle_events(buf, now=100.0)
        self.assertEqual(out[0]["process"]["exe"], "/tmp/evil")

    def test_launchers_that_exec_other_commands_are_not_attested(self):
        for b in ("/usr/bin/sudo", "/usr/bin/pkexec", "/usr/bin/su", "/usr/bin/doas", "/usr/bin/run0"):
            self.assertNotIn(b, gm.EXEC_ATTESTED)
        self.assertIn("/usr/bin/unix_chkpwd", gm.EXEC_ATTESTED)


if __name__ == "__main__":
    unittest.main()


class CrossGroupOrderTests(unittest.TestCase):
    def test_exec_reported_after_the_open_in_one_batch_still_attributes(self):
        m = _monitor()
        buf = _event(gm.FAN_OPEN, 77, b"ETCETCET", "shadow") + _event(gm.FAN_OPEN_EXEC, 77, b"USRBINXX", "unix_chkpwd")
        with mock.patch.object(gm, "describe_process", return_value=dict(GONE, pid=77)):
            out = m.handle_events(buf, now=100.0)
        self.assertEqual(out[0]["process"]["exe"], "/usr/bin/unix_chkpwd")
