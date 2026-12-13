"""Dec 6: task/package completion notifications bypassed the clickable router (plain notify-send, no action), so a
click opened nothing. With the GUI router registered they must go through it with the right page."""
from __future__ import annotations

import unittest
from unittest import mock

from yaver_linux import desktop_notifications as dn
from yaver_linux.agent.service import AgentService  # noqa: E402


class FakeRouter:
    def __init__(self):
        self.sent = []

    def send(self, title, body, **kw):
        self.sent.append((title, body, kw))
        return True


class CompletionClickTests(unittest.TestCase):
    def setUp(self):
        AgentService._NOTIFY_RECENT.clear()
        self.router = FakeRouter()
        dn.register_notification_router(self.router)
        self.addCleanup(dn.unregister_notification_router, self.router)

    def test_task_completion_uses_router_and_opens_overview(self):
        with mock.patch("subprocess.Popen") as popen:
            self.assertTrue(AgentService.maybe_notify_completion("completed", duration_ms=5000, dedup_key="t1"))
        popen.assert_not_called()
        title, body, kw = self.router.sent[0]
        self.assertEqual(title, "Görev tamamlandı")
        self.assertEqual(kw["route"]["page"], "overview")

    def test_package_completion_can_open_software_page(self):
        AgentService.maybe_notify_completion("failed", duration_ms=5000, dedup_key="pkg:x", route_page="software")
        self.assertEqual(self.router.sent[0][2]["route"]["page"], "software")

    def test_without_router_falls_back_to_plain_notification(self):
        dn.unregister_notification_router(self.router)
        with mock.patch.object(AgentService, "_plain_notify", return_value=True) as plain:
            self.assertTrue(AgentService.maybe_notify_completion("completed", duration_ms=5000, dedup_key="t2"))
        plain.assert_called_once()


if __name__ == "__main__":
    unittest.main()
