"""A pending approval card raises one KDE notification when Yaver is not in focus."""
from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from yaver_linux.controller import Controller


class ApprovalNoticeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QCoreApplication.instance() or QCoreApplication([])

    def _run(self, *, focused: bool, enabled: bool = True, repeat: int = 1):
        sent = []
        done = threading.Event()

        def fake_send(title, body, **kw):
            sent.append((title, body, kw))
            done.set()
            return True

        with tempfile.TemporaryDirectory(prefix="jarvis-approval-notice-") as td:
            p = Path(td)
            ctrl = Controller(p, auto_connect=False, memory_directory=p / "personal")
            try:
                ctrl.preferences.set(desktopNotifications=enabled)
                approval = SimpleNamespace(approval_id="ap-1", title_tr="Belge oluştur ve isteğe bağlı PDF dışa aktar",
                                           params={"path": "/home/x/gizli/rapor.pdf"})
                with patch("yaver_linux.agent.automation.send_kde_notification", side_effect=fake_send), \
                        patch.object(ctrl._agent, "present_runtime_approval"), \
                        patch.object(Controller, "_jarvis_window_focused", return_value=focused):
                    for _ in range(repeat):
                        ctrl._present_chat_runtime_approval(approval)
                    done.wait(2.0)
            finally:
                ctrl.close()
        return sent

    def test_background_window_gets_one_notice_without_paths(self):
        sent = self._run(focused=False, repeat=2)
        self.assertEqual(len(sent), 1)
        title, body, kw = sent[0]
        self.assertIn("onay", title.casefold())
        self.assertIn("Belge oluştur", body)
        self.assertNotIn("/home", body)
        self.assertEqual(kw.get("category"), "jarvis.approval")

    def test_focused_window_or_disabled_notifications_send_nothing(self):
        self.assertEqual(self._run(focused=True), [])
        self.assertEqual(self._run(focused=False, enabled=False), [])


if __name__ == "__main__":
    unittest.main()
