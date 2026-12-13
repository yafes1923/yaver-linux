"""2026-12-12 live: one chat request produced four Steam automation tasks (create → cancel → create ...)."""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.automation import AutomationService


def _args(title, query, hhmm="20:00"):
    return {"title": title, "description": title, "task_type": "recurring",
            "schedule": {"kind": "daily", "time_hhmm": hhmm},
            "steps": [{"id": "r", "capability": "agent.research_summary", "arguments": {"query": query, "goal": query}}]}


class DuplicateGuardTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.svc = AutomationService(Path(self.td.name), agent_service=None, mode_getter=lambda: "Root")

    def _active(self):
        return [t for t in self.svc.store.list_tasks(limit=50) if t["status"] in ("active", "paused")]

    def test_same_purpose_same_schedule_returns_existing(self):
        a = self.svc._cap_create_task(_args("Steam'de kalıcı ücretsiz oyunları kontrol et", "Steam kalıcı ücretsiz oyun"), {}, None)
        b = self.svc._cap_create_task(_args("Steam'de ücretsiz alınıp kalıcı tutulan oyunları kontrol et",
                                            "Steam ücretsiz kalıcı oyun 100% indirim"), {}, None)
        self.assertTrue(b["ok"])
        self.assertEqual(b.get("duplicate_of"), a["task"]["id"])
        self.assertEqual(len(self._active()), 1)

    def test_replace_updates_in_place(self):
        a = self.svc._cap_create_task(_args("Steam ücretsiz oyun takibi", "Steam ücretsiz oyun"), {}, None)
        tid = a["task"]["id"]
        b = self.svc._cap_create_task({**_args("Steam ücretsiz oyun takibi", "Steam 100% indirim kalıcı"),
                                       "replace_task_id": tid}, {}, None)
        self.assertEqual(b["task"]["id"], tid)
        self.assertEqual(b["task"]["steps"][0]["arguments"]["query"], "Steam 100% indirim kalıcı")
        self.assertEqual(len(self._active()), 1)

    def test_different_purpose_or_time_is_a_new_task(self):
        self.svc._cap_create_task(_args("Steam ücretsiz oyun takibi", "Steam ücretsiz oyun"), {}, None)
        self.svc._cap_create_task(_args("RTX 5070 fiyat takibi", "RTX 5070 fiyat"), {}, None)
        self.svc._cap_create_task(_args("Steam ücretsiz oyun takibi", "Steam ücretsiz oyun", hhmm="09:00"), {}, None)
        self.assertEqual(len(self._active()), 3)


if __name__ == "__main__":
    unittest.main()
