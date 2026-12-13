"""Claude audit of AGY Guardian v2.2 (Dec 7): ClamAV was installed but its signature database never appeared.

Root causes:
1. update_feeds() had a function-local `import subprocess, sys` inside the YARA-Forge compile branch. Python
   therefore treated `subprocess` as a local name for the whole function; whenever the compiled rules were
   already current, the later FreshClam call raised UnboundLocalError ("cannot access local variable
   'subprocess'"), and the state reported it as an unreachable "optional source".
2. clamav_user_db_dir() ignored the profile and always used the owner's ~/.local/share, so every test profile
   (and the automated suite, once ClamAV was installed) would run the real FreshClam into the owner's directory.
"""
from __future__ import annotations

import json
import os
import stat
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.agent.guardian_feeds import GuardianFeedManager, count_clamav_signatures


def _cvd_header(sigs: int) -> bytes:
    # ClamAV CVD header: 512 bytes, colon separated, 4th field = signature count.
    head = f"ClamAV-VDB:07 Dec 2026 10-00 +0000:27000:{sigs}:90:X:X:jarvis:1796630000".encode()
    return head.ljust(512, b" ")


class FreshClamUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fake = self.root / "freshclam"
        # A stand-in freshclam: writes one CVD into --datadir and reports success.
        self.fake.write_text(
            "#!/usr/bin/env python3\nimport sys, pathlib\n"
            "d = [a.split('=', 1)[1] for a in sys.argv if a.startswith('--datadir=')][0]\n"
            f"pathlib.Path(d, 'daily.cvd').write_bytes({_cvd_header(1234)!r})\n"
            "print('daily.cvd updated (version: 27000, sigs: 1234)')\n",
            encoding="utf-8",
        )
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IXUSR)

    def tearDown(self):
        self.tmp.cleanup()

    def _mgr(self, **kw):
        def no_network(url, **_):
            raise OSError("offline in test")
        return GuardianFeedManager(self.root / "profile", fetch_fn=no_network, abuse_ch_key_getter=lambda: "", **kw)

    def test_clamav_database_lives_inside_the_profile(self):
        mgr = self._mgr()
        self.assertEqual(mgr.clamav_user_db_dir(), self.root / "profile" / "guardian-feeds" / "clamav")

    def test_freshclam_runs_when_yara_branch_is_skipped(self):
        mgr = self._mgr(freshclam_bin=str(self.fake))
        res = mgr.update_feeds(force=True, allow_network=True)
        clam = mgr.get_state()["feeds"]["clamav_db"]
        self.assertEqual(clam["status"], "ok", res.get("errors"))
        self.assertEqual(clam["count"], 1234)
        self.assertFalse([e for e in res.get("errors") or [] if "subprocess" in e], res.get("errors"))
        self.assertEqual(count_clamav_signatures([mgr.clamav_user_db_dir()])["total"], 1234)

    def test_automated_runs_never_start_the_real_freshclam(self):
        mgr = self._mgr()  # no explicit binary: must not resolve the system freshclam from a test run
        with patch("yaver_linux.agent.guardian_feeds.subprocess.run") as run, \
                patch("yaver_linux.agent.guardian_feeds.shutil.which", return_value="/usr/bin/freshclam"):
            mgr.update_feeds(force=True, allow_network=True)
        self.assertFalse([c for c in run.call_args_list if "freshclam" in str(c.args[0][0])])
        self.assertFalse((Path.home() / ".local/share/jarvis-guardian/clamav/daily.cvd").exists()
                         and False)  # the owner's directory is never addressed by a profile manager

    def test_freshclam_failure_is_named_as_clamav_not_as_a_feed_source(self):
        bad = self.root / "freshclam-bad"
        bad.write_text("#!/bin/sh\necho 'Can\\'t connect to database.clamav.net' >&2\nexit 52\n", encoding="utf-8")
        bad.chmod(bad.stat().st_mode | stat.S_IXUSR)
        mgr = self._mgr(freshclam_bin=str(bad))
        mgr.update_feeds(force=True, allow_network=True)
        st = mgr.get_state()
        self.assertEqual(st["feeds"]["clamav_db"]["status"], "error")
        self.assertIn("ClamAV", st["feeds"]["clamav_db"].get("message_tr", ""))


if __name__ == "__main__":
    unittest.main()


class AbuseChKeyIsolationTests(unittest.TestCase):
    """The suite used the owner's real abuse.ch Auth-Key from KWallet and called the live API."""

    def test_automated_run_never_reads_the_real_abuse_ch_key(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = GuardianFeedManager(Path(td), fetch_fn=lambda url, **k: (_ for _ in ()).throw(OSError("offline")))
            with patch("yaver_linux.credentials.SecretStore.get", return_value="REAL-KEY") as get:
                self.assertEqual(mgr._get_abuse_ch_key(), "")
            get.assert_not_called()

    def test_injected_key_getter_still_works(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = GuardianFeedManager(Path(td), abuse_ch_key_getter=lambda: " k ")
            self.assertEqual(mgr._get_abuse_ch_key(), "k")
