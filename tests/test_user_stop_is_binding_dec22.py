"""2026-12-22 review: after "Paylaşımı durdur" the running task opened the screen again by itself."""
import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication  # noqa: E402

from yaver_linux.actions.screen_share import ScreenShareSession  # noqa: E402
from yaver_linux.agent.policy import is_root_portal_direct_operation  # noqa: E402
from yaver_linux.controller import Controller  # noqa: E402
from yaver_linux.security import Mode  # noqa: E402


class UserStop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def allowed(self, session):
        return is_root_portal_direct_operation("desktop.screen_share_start", {}, user_query="forumda konu aç",
                                               desktop_service=SimpleNamespace(portal_session=session))

    def controller(self, session):
        this = mock.Mock(_screen_turn_wait=None, _busy=False)
        this._desktop_tasks.portal = session
        this._end_screen_share = lambda: Controller._end_screen_share(this)
        return this

    def test_the_button_binds_the_task_and_yavers_own_clean_up_does_not(self):
        session = ScreenShareSession()
        this = self.controller(session)
        Controller._end_screen_share(this)
        self.assertTrue(self.allowed(session))
        Controller.stopScreenShare(this)
        self.assertFalse(self.allowed(session))
        self.assertTrue(session.lift_user_revocation())  # the next request
        self.assertTrue(self.allowed(session))

    def test_a_no_in_kdes_window_is_the_users_no_and_a_fault_is_not(self):
        for answer, revoked in (({"error": True, "cancelled": True}, True), ({"error": True, "cancelled": False}, False), (None, False)):
            session = ScreenShareSession()
            session.pending = True
            session._opened(session.generation, answer)
            self.assertEqual(session.control_revoked, revoked, answer)
            self.assertFalse(session.active or session.pending)

    def test_work_on_the_screen_reaches_the_new_engine_before_anything_is_shared(self):
        def begins(text, engine="v2", mode=Mode.ROOT):
            return Controller._motor_begins(SimpleNamespace(_mode=mode, _agent=SimpleNamespace(control_engine=lambda: engine)), text)
        self.assertTrue(begins("Öndeki forumda Python bölümünü aç"))
        self.assertFalse(begins("Python nedir, kısaca anlat"))
        self.assertFalse(begins("Öndeki forumda Python bölümünü aç", engine="v1"))
        self.assertFalse(begins("Öndeki forumda Python bölümünü aç", mode=Mode.ADVICE))


if __name__ == "__main__":
    unittest.main()
