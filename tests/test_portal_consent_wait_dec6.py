"""Dec 6: an owner's slow KDE consent must not be thrown away by a short agent-side timeout.

Real GUI finding: Yaver asked for the unified ScreenCast/RemoteDesktop session, waited 30 s,
then closed the still-open KDE dialog. The owner's later "Allow + remember" landed on a closed
session, so neither control nor a restore token was obtained, and the input path then tried to
open a second, separate RemoteDesktop prompt.
"""
from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter


class _Portal:
    def __init__(self):
        self.active = False
        self.pending = False
        self.control_revoked = False
        self.status = "Ekran paylaşımı izni bekleniyor"


def _backend(portal, *, wait_s=0.3):
    stops = []
    b = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
    b.portal_session = portal
    b._on_gui = lambda fn: fn()
    b._screen_start = lambda automatic: setattr(portal, "pending", True)
    b._screen_stop = lambda: (stops.append(1), setattr(portal, "pending", False))
    b._screen_allowed = lambda: True
    b._input_allowed = lambda: True
    b._portal_consent_wait_s = wait_s
    b.clear_raw_frame_cache = lambda: None
    return b, stops


class PortalConsentWaitTests(unittest.TestCase):
    def test_unanswered_dialog_is_left_open_for_the_owner(self):
        portal = _Portal()
        b, stops = _backend(portal)
        out = b.screen_share("start", cancel_event=threading.Event(), automatic=False)
        self.assertFalse(out["ok"])
        self.assertTrue(out.get("pending"))
        self.assertTrue(portal.pending, "KDE dialog must stay open so a late approval is not lost")
        self.assertEqual(stops, [])

    def test_late_approval_within_wait_window_succeeds(self):
        portal = _Portal()
        b, _ = _backend(portal, wait_s=2.0)

        def approve():
            portal.pending = False
            portal.active = True
            portal.status = "Ekran paylaşımı açık"
        threading.Timer(0.4, approve).start()
        out = b.screen_share("start", cancel_event=threading.Event(), automatic=False)
        self.assertTrue(out["ok"])

    def test_user_cancel_still_closes_the_dialog(self):
        portal = _Portal()
        b, stops = _backend(portal, wait_s=5.0)
        ev = threading.Event()
        threading.Timer(0.2, ev.set).start()
        out = b.screen_share("start", cancel_event=ev, automatic=False)
        self.assertFalse(out["ok"])
        self.assertEqual(stops, [1])

    def test_default_wait_is_long_enough_for_a_human(self):
        b = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        self.assertGreaterEqual(getattr(b, "_portal_consent_wait_s", DesktopBackendAdapter._portal_consent_wait_s), 90)

    def test_input_path_does_not_open_a_second_prompt_while_unified_dialog_pending(self):
        portal = _Portal()
        b, _ = _backend(portal)
        input_starts = []
        b.portal_input = SimpleNamespace(active=False, pending=False, _shared_session=False, status="")
        b._input_start = lambda: input_starts.append(1)
        b._input_prompt_lock = threading.Lock()
        b._guard_input_target = lambda **kw: None
        out = b._dispatch_portal_input(lambda p: {"ok": True}, app_id="brave-browser",
                                       cancel_event=threading.Event())
        self.assertFalse(out["ok"])
        self.assertEqual(input_starts, [], "no separate RemoteDesktop prompt while the unified one is open")
        self.assertIn("KDE", out["error"])


class ScreenShareRequestGateTests(unittest.TestCase):
    """Dec 6 real GUI: with sharing off, the model could not even ask for it and ended the
    desktop task early telling the user to press a button."""

    def test_request_tools_are_never_gated_but_observation_tools_are(self):
        from yaver_linux.agent.codex_runtime import screen_tool_allowed
        for cap in ("desktop.screen_share_start", "desktop.screen_share_status", "desktop.request_control_permission"):
            self.assertTrue(screen_tool_allowed(cap, turn_allowed=False, live_share=False), cap)
        self.assertFalse(screen_tool_allowed("desktop.capture_screen", turn_allowed=False, live_share=False))
        self.assertTrue(screen_tool_allowed("desktop.capture_screen", turn_allowed=False, live_share=True))
        self.assertTrue(screen_tool_allowed("files.read_text", turn_allowed=False, live_share=False))

    def test_live_share_requires_an_actually_active_portal(self):
        from yaver_linux.agent.codex_runtime import screen_share_live
        self.assertFalse(screen_share_live(SimpleNamespace(desktop_backend=None)))
        self.assertFalse(screen_share_live(SimpleNamespace(desktop_backend=SimpleNamespace(
            portal_session=SimpleNamespace(active=False, pending=True)))))
        self.assertTrue(screen_share_live(SimpleNamespace(desktop_backend=SimpleNamespace(
            portal_session=SimpleNamespace(active=True)))))

    def test_gate_message_points_to_the_request_tool(self):
        from yaver_linux.agent.codex_runtime import screen_tools_gate_message
        msg = screen_tools_gate_message("desktop.capture_screen")
        self.assertIn("desktop_screen_share_start", msg)
        self.assertIn("görmeden", msg)

    def test_turn_context_tells_root_model_to_request_sharing_itself(self):
        from yaver_linux.agent.codex_runtime import build_turn_policy_context
        from yaver_linux.agent.runtime import RuntimeTurnRequest
        from yaver_linux.security import Mode
        req = RuntimeTurnRequest(conversation_id="c", turn_id="t", user_text="x", mode=Mode.ROOT,
                                 allow_screen_tools=False)
        self.assertIn("desktop_screen_share_start", build_turn_policy_context(req))


class ConsentResumeTests(unittest.TestCase):
    """Dec 6 real GUI: the owner approved KDE just after the turn gave up waiting; the task must
    resume by itself in the same conversation instead of being silently abandoned."""

    def _ctl(self, *, pending=True, records=("desktop.screen_share_start",), ok=False, status="failed"):
        from yaver_linux.controller import Controller
        c = Controller.__new__(Controller)
        c._desktop_tasks = SimpleNamespace(portal=SimpleNamespace(pending=pending, active=False))
        c._runtime = SimpleNamespace(turn_records=[SimpleNamespace(capability=cap, ok=ok) for cap in records])
        c._turn_prior_records = []
        c._stream_cancelled = False
        c._conversation_id = "conv-1"
        c._pending_vision_resume = None
        return c

    def test_arms_when_turn_ends_waiting_for_consent(self):
        c = self._ctl()
        c._arm_consent_resume("failed", voice_turn=False)
        self.assertEqual(c._pending_vision_resume["conversation_id"], "conv-1")
        self.assertIn("devam", c._pending_vision_resume["query"])
        self.assertIn("expires_at", c._pending_vision_resume)

    def test_not_armed_without_pending_dialog_or_desktop_failure(self):
        for kw in ({"pending": False}, {"records": ("files.read_text",)}, {"ok": True},
                   {"status": "completed"}):
            c = self._ctl(**kw)
            c._arm_consent_resume(kw.get("status", "failed"), voice_turn=False)
            self.assertIsNone(c._pending_vision_resume, kw)

    def test_not_armed_when_user_cancelled(self):
        c = self._ctl()
        c._stream_cancelled = True
        c._arm_consent_resume("failed", voice_turn=False)
        self.assertIsNone(c._pending_vision_resume)


class NoSelfApprovalByPhysicalInputTests(unittest.TestCase):
    """Approvals, mode switches and settings in Yaver's own window are the owner's physical acts.
    AT-SPI actions on Yaver were already refused; physical portal input must be refused too,
    not only while an approval card is pending (e.g. the Root-mode confirmation dialog)."""

    def _b(self, focused):
        import os
        b = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        b.portal_session = _Portal()
        b.portal_input = SimpleNamespace(active=True, pending=False, _shared_session=True, status="")
        b._input_allowed = lambda: True
        b._guard_input_target = lambda **kw: None
        b.focused_window = lambda **kw: {"ok": True, "window": focused}
        b._ensure_target_focused = lambda app_id, cancel_event=None: {"app_id": app_id}
        self.sent = []
        return b

    def test_explicit_jarvis_target_is_refused(self):
        b = self._b({"app_id": "brave-browser", "pid": 1})
        out = b._dispatch_portal_input(lambda p: self.sent.append(1) or {"ok": True}, app_id="yaver-linux",
                                       cancel_event=threading.Event())
        self.assertFalse(out["ok"]); self.assertEqual(self.sent, [])

    def test_input_landing_on_focused_jarvis_window_is_refused(self):
        import os
        b = self._b({"app_id": "yaver-linux", "pid": os.getpid()})
        out = b._dispatch_portal_input(lambda p: self.sent.append(1) or {"ok": True}, app_id="brave-browser",
                                       cancel_event=threading.Event())
        self.assertFalse(out["ok"]); self.assertEqual(self.sent, [])
        self.assertIn("Yaver", out["error"])


class GradualDragTests(unittest.TestCase):
    """Dec 6 real GUI: a card drag in Brave (HTML5 drag-and-drop) never started because the drag
    was press -> one jump -> release. Toolkits need motion past a threshold and a dwell on the target."""

    def test_drag_moves_in_steps_dwells_and_always_releases(self):
        events = []
        portal = SimpleNamespace(
            active=True,
            move_pointer_absolute=lambda x, y, target_app="": events.append(("move", x, y)),
            set_pointer_button=lambda b, down, target_app="": events.append(("btn", down)),
        )
        b = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        b._resolve_target_app = lambda a: "brave-browser"
        b._sleep_cancelable = lambda s, c=None: True
        b._run_portal_input = lambda action, **kw: action(portal) or {"ok": True}
        b.portal_drag(start_x=100, start_y=100, end_x=500, end_y=300, app_id="brave-browser")
        moves = [e for e in events if e[0] == "move"]
        self.assertEqual(moves[0], ("move", 100, 100))
        self.assertEqual(moves[-1], ("move", 500, 300))
        self.assertGreaterEqual(len(moves), 8, "intermediate motion events are required")
        self.assertEqual([e for e in events if e[0] == "btn"], [("btn", True), ("btn", False)])
        self.assertEqual(events[-1], ("btn", False))


if __name__ == "__main__":
    unittest.main()
