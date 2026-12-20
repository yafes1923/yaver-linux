"""2026-12-20 live: Brave was upgraded while it ran, its own cookie access became a critical "suspicious" alert."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from yaver_linux.agent import realtime_guardian as rt

EXE = "/opt/brave-bin/brave (deleted)"


class BrowserUpgradedWhileRunning(unittest.TestCase):
    def judge(self, *, exe=EXE, live=None, uid=0, mode=0o100755, ino=7, explained=True, category="browser_cookies", tag="brave", name="brave"):
        real_stat, real_link = os.stat, os.readlink
        image = SimpleNamespace(st_dev=39, st_ino=ino, st_uid=uid, st_mode=mode, st_mtime=1.0)
        stat = lambda p, *a, **k: image if str(p) == "/proc/4242/exe" else real_stat(p, *a, **k)
        link = lambda p, *a, **k: (live or exe) if str(p) == "/proc/4242/exe" else real_link(p, *a, **k)
        with patch.object(rt.os, "stat", stat), patch.object(rt.os, "readlink", link), \
                patch.object(rt, "deleted_exe_explained_by_package_upgrade", return_value=explained):
            return rt.is_legitimate_accessor(category, tag, {"pid": 4242, "name": name, "exe": exe, "exe_dev": 39, "exe_ino": 7})

    def test_the_browser_itself_is_recognised_until_it_restarts(self):
        self.assertTrue(self.judge())

    def test_every_missing_proof_keeps_the_alert(self):
        for why, change in {
            "no package change explains it": {"explained": False},
            "user-owned image": {"uid": 1000},
            "image others can write": {"mode": 0o100777},
            "another file than the one observed": {"ino": 8},
            "the pid now runs something else": {"live": "/usr/bin/python3"},
            "another browser's store": {"tag": "firefox"},
            "another program that calls itself brave": {"exe": "/usr/bin/python3.14 (deleted)"},
            "temporary folder": {"exe": "/tmp/brave (deleted)"},
            "home folder": {"exe": "/home/x/brave (deleted)"},
            "gnupg stays strict": {"category": "password_store", "tag": "gnupg", "exe": "/usr/bin/gpg-agent (deleted)", "name": "gpg-agent"},
        }.items():
            with self.subTest(why):
                self.assertFalse(self.judge(**change))


if __name__ == "__main__":
    unittest.main()
