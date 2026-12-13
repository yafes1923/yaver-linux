"""Dec 6 owner finding: preferences said Brave/Exa/Tavily were configured while the Secret Service held only
the Serper key, so the scheduled Steam research failed with 'anahtarı eklenmedi' for every provider. The flags
are reconciled against the store (presence only) once at start-up; the stored values are never touched."""
from __future__ import annotations

import os
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication

from yaver_linux.integrations import IntegrationSettings


class _Prefs:
    def __init__(self, v): self.values = dict(v)
    def set(self, **kw): self.values.update(kw)


class ReconcileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _make(self, allowed, prefs):
        worker = mock.Mock()
        with mock.patch("yaver_linux.desktop_notifications.desktop_side_effects_allowed", return_value=allowed), \
                mock.patch("yaver_linux.integrations.QTimer.singleShot") as shot:
            s = IntegrationSettings(_Prefs(prefs), worker=worker)
        return s, worker, shot

    def test_startup_schedules_presence_check_when_flags_set(self):
        s, worker, shot = self._make(True, {"braveConfigured": True, "openaiApiConfigured": True})
        shot.assert_called_once()
        shot.call_args[0][1]()
        worker.submit.assert_called_once_with({"op": "check_all_search"}, timeout=15000)

    def test_no_check_in_test_runs_or_without_flags(self):
        self._make(False, {"braveConfigured": True})[2].assert_not_called()
        self._make(True, {"openaiApiConfigured": True})[2].assert_not_called()

    def test_missing_secret_clears_only_the_flag(self):
        s, _w, _ = self._make(False, {"braveConfigured": True, "serperConfigured": True})
        s._result({"op": "check_all_search", "states": {"brave-search": False, "serper-search": True}})
        self.assertEqual((s.preferences.values["braveConfigured"], s.preferences.values["serperConfigured"]), (False, True))
        self.assertIn("Depoda bulunmayanlar: Brave", s.status)

    def test_existing_openai_key_is_discovered_once_without_reading_value(self):
        s, worker, shot = self._make(True, {})
        shot.assert_called_once()
        shot.call_args[0][1]()
        worker.submit.assert_called_once_with({"op": "check", "service": "openai-api"}, timeout=12000)
        s._result({"service": "openai-api", "configured": True})
        self.assertTrue(s.preferences.values["openaiApiConfigured"])
        self._make(False, {})[2].assert_not_called()


if __name__ == "__main__":
    unittest.main()
