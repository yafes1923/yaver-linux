"""AI pointer marker and user takeover (2026-12-19)."""
from __future__ import annotations

import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent import control_presence as cp, kwin_native
from yaver_linux.agent.continuation import _stopping_blocker
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.input_activity import DeviceJudge, DeviceReports, ForeignInputJudge
from yaver_linux.agent.portal_input import WaylandPortalInputController
from yaver_linux.security import PolicyError


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


class FakeLink:
    def __init__(self, on_samples):
        FakeLink.last = self
        self.on_samples = on_samples
        self.closed = False
        FakeLink.ready.set()

    def close(self):
        self.closed = True


def no_activity():
    raise OSError("testte girdi izlenmez")


def setUpModule():
    global _app
    _app = QCoreApplication.instance() or QCoreApplication([])  # the worker's timers need it


class OwnerTalksToYaverTests(unittest.TestCase):
    """2026-12-22: writing to Yaver counted as a takeover and the running task was given up."""

    def wait(self, presence, limit_s=3.0):
        done = threading.Event()
        done.may_send = None

        def run():
            done.may_send = presence.let_owner_finish(limit_s=limit_s)
            done.set()

        threading.Thread(target=run, daemon=True).start()
        return done

    def test_input_chosen_before_a_new_instruction_is_not_sent(self):
        """Review finding: "oraya yazma" was sent while the next key press waited, and then the key press went out."""
        presence = cp.ControlPresence()
        presence.owner_is_talking = lambda: True
        done = self.wait(presence)
        time.sleep(.2)
        presence.end(new_instruction=True)
        self.assertTrue(done.wait(1.0))
        self.assertIs(done.may_send, False)
        presence.owner_is_talking = lambda: False
        after = self.wait(presence)
        self.assertTrue(after.wait(1.0))
        self.assertIs(after.may_send, True)

    def test_input_is_dropped_when_the_user_is_still_writing_at_the_limit(self):
        presence = cp.ControlPresence()
        presence.owner_is_talking = lambda: True
        done = self.wait(presence, limit_s=.2)
        self.assertTrue(done.wait(1.5))
        self.assertIs(done.may_send, False)

    def test_input_waits_until_the_message_is_sent(self):
        presence, talking = cp.ControlPresence(), [True]
        presence._taken_at = time.monotonic()
        presence.owner_is_talking = lambda: talking[0]
        done = self.wait(presence)
        self.assertFalse(done.wait(.8))
        talking[0] = False
        presence.end()
        self.assertTrue(done.wait(.5))
        self.assertFalse(presence.taken_over)

    def test_a_real_takeover_is_not_waited_out(self):
        presence = cp.ControlPresence()
        presence._taken_at = time.monotonic()
        self.assertTrue(self.wait(presence).wait(1.2))
        self.assertTrue(presence.taken_over)
        with self.assertRaises(cp.UserTakeover):
            presence.guard()

    def test_the_window_itself_never_waits(self):
        presence = cp.ControlPresence()
        presence.owner_is_talking = lambda: True
        started = time.monotonic()
        presence.let_owner_finish()
        self.assertLess(time.monotonic() - started, .2)


class MotionJudgeTests(unittest.TestCase):
    def judge(self):
        j = cp.MotionJudge(0.0)
        j.pre_motion = False
        return j

    def test_own_motion_is_never_the_user(self):
        j = self.judge()
        for i in range(60):
            j.expect(i * 20, i * 7, i * .03)
            self.assertFalse(j.sample(i * 20 + 1, i * 7 - 1, i * .03 + .01))

    def test_sustained_foreign_motion_is_the_user(self):
        j = self.judge()
        j.expect(500, 500, 0)
        j.sample(500, 500, .01)
        self.assertTrue(any(j.sample(500 + i * 9, 500 + i * 4, .05 + i * .02) for i in range(1, 8)))

    def test_user_motion_is_seen_while_yaver_moves_too(self):
        j = self.judge()
        seen = False
        for i in range(12):
            j.expect(900, 100 + i, i * .03)
            j.sample(900, 100 + i, i * .03)
            seen |= j.sample(700 - i * 12, 300, i * .03 + .01)
        self.assertTrue(seen)

    def test_table_bump_and_single_jump_are_ignored(self):
        j = self.judge()
        j.sample(400, 400, 0)
        self.assertFalse(any(j.sample(400 + (i % 2), 400, i * .02) for i in range(1, 12)))
        j = self.judge()
        j.sample(400, 400, 0)
        self.assertFalse(j.sample(900, 900, .02))

    def test_slow_drift_below_window_is_ignored(self):
        j = self.judge()
        self.assertFalse(any(j.sample(400 + i * 4, 400, i * .5) for i in range(20)))

    def test_hand_still_moving_after_send_gets_one_pause(self):
        j = cp.MotionJudge(0.0)
        self.assertFalse(any(j.sample(i * 10, 0, i * .03) for i in range(1, 20)))
        self.assertTrue(any(j.sample(500 + i * 10, 0, 1.2 + i * .03) for i in range(1, 20)))

    def test_pre_motion_grace_is_bounded(self):
        j = cp.MotionJudge(0.0)
        self.assertTrue(any(j.sample(i * 10, 0, i * .03) for i in range(1, 80)))


class PresenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])  # timers of the worker need it

    def setUp(self):
        FakeLink.ready = threading.Event()
        self.clock = Clock()
        self.p = cp.ControlPresence(available=lambda: True, link_factory=FakeLink, clock=self.clock, activity_factory=no_activity)
        self.addCleanup(self.p.close)

    def take_over(self):
        self.p.guard()
        self.assertTrue(FakeLink.ready.wait(3))
        self.clock.now += 2
        return [self.p._samples([[i * 10, 0]]) for i in range(1, 8)]

    def test_takeover_blocks_until_next_request(self):
        heard = []
        self.p.on_takeover = heard.append
        self.assertEqual(self.take_over()[-1], "released")
        self.assertEqual(len(heard), 1)
        with self.assertRaises(cp.UserTakeover):
            self.p.guard()
        self.p.end()
        self.p.guard()
        self.assertFalse(self.p.taken_over)

    def test_old_takeover_expires(self):
        self.take_over()
        self.clock.now += cp.TAKEOVER_TTL_S + 1
        self.p.guard()

    def test_control_lapses_without_input(self):
        self.p.guard()
        self.assertTrue(FakeLink.ready.wait(3))
        self.clock.now += cp.LINGER_S + 1
        self.p._thread.join(3)
        self.assertFalse(self.p.active)
        self.assertTrue(FakeLink.last.closed)
        self.assertEqual(self.p._samples([[1, 1]]), "bye")

    def test_broken_marker_never_blocks_input(self):
        def broken(_cb):
            raise RuntimeError("no KWin")
        p = cp.ControlPresence(available=lambda: True, link_factory=broken)
        for _ in range(4):
            p.guard()
            p._thread.join(3)
        self.assertFalse(p.taken_over)

    def test_unavailable_desktop_starts_nothing(self):
        p = cp.ControlPresence(available=lambda: False, link_factory=broken_link)
        p.guard()
        self.assertIsNone(p._thread)


class FakeActivity:
    def __init__(self):
        FakeActivity.last, self.state, self.closed = self, (False, False), False

    def poll(self):
        state, self.state = self.state, (self.state[0], False)
        return state

    def close(self):
        self.closed = True


class ForeignInputTests(unittest.TestCase):
    """Yaver's own input ends at 10.0; the seat falls idle 60 ms after anybody's last input."""

    def judge(self, requested=float("-inf")):
        j = ForeignInputJudge(requested)
        j.observe(False, False, 9.0)
        j.end_own(10.0)
        return j

    def test_own_input_is_never_the_user(self):
        j = self.judge()
        self.assertEqual([j.observe(a, r, t) for a, r, t in (
            (True, True, 10.01), (True, False, 10.05), (False, False, 10.08), (False, False, 10.5))], [False] * 4)

    def test_a_single_key_between_two_own_inputs_is_the_user(self):
        j = self.judge()
        j.observe(True, True, 10.01)
        j.observe(False, False, 10.08)
        self.assertTrue(j.observe(True, True, 10.12))

    def test_typing_that_outlasts_yavers_input_is_the_user(self):
        j = self.judge()
        self.assertFalse(j.observe(True, False, 10.15))
        self.assertTrue(j.observe(True, False, 10.22))

    def test_slow_delivery_and_late_polls_do_not_accuse_the_user(self):
        j = self.judge()
        j.observe(False, False, 10.2)
        j.begin_own(11.0)
        self.assertFalse(j.observe(False, False, 11.3))     # still being delivered
        self.assertFalse(j.observe(True, True, 11.4))
        j.end_own(11.4)
        self.assertFalse(j.observe(False, True, 12.9))      # poll came 1.5 s late

    def test_the_hand_that_sent_the_request_gets_one_pause(self):
        j = self.judge(requested=9.9)
        j.observe(False, False, 10.08)
        self.assertFalse(j.observe(True, True, 10.2))
        for t in (10.3, 10.65):
            j.observe(False, False, t)
        self.assertTrue(j.observe(True, True, 10.8))


class KeyboardAndClickTests(unittest.TestCase):
    def setUp(self):
        FakeLink.ready = threading.Event()
        self.clock, self.heard = Clock(), []
        self.p = cp.ControlPresence(available=lambda: True, link_factory=FakeLink, clock=self.clock, activity_factory=FakeActivity)
        self.p.on_takeover = self.heard.append
        self.addCleanup(self.p.close)
        self.p.guard()
        self.p.note_input()
        until = time.monotonic() + 3
        while self.p._keys is None and time.monotonic() < until:
            time.sleep(0.005)
        self.p._keys.settled = True
        self.seen = FakeActivity()

    def poll(self, after, active, resumed=False):
        self.clock.now += after
        self.seen.state = (active, resumed)
        self.p._key_or_click(self.seen)

    def user_key(self):
        self.poll(0.1, False)
        self.poll(0.05, True, True)

    def test_key_shortly_after_yavers_input_releases_control(self):
        self.user_key()
        self.poll(cp.MOTION_REPORT_S + 0.01, False)
        self.assertEqual(len(self.heard), 1)
        with self.assertRaises(cp.UserTakeover):
            self.p.guard()

    def test_a_table_bump_stays_with_the_motion_judge(self):
        self.user_key()
        self.p._samples([[5, 5]])
        self.poll(cp.MOTION_REPORT_S + 0.01, False)
        self.assertEqual(self.heard, [])

    def test_yavers_own_motion_does_not_hide_the_key(self):
        self.p.guard("", (50, 50))
        self.p.note_input()
        self.p._samples([[50, 50]])
        self.user_key()
        self.poll(cp.MOTION_REPORT_S + 0.01, False)
        self.assertEqual(len(self.heard), 1)

    def test_long_own_input_stops_to_listen(self):
        self.clock.now += cp.LISTEN_EVERY_S + 0.1
        began = time.monotonic()
        self.p.guard("typing")
        self.assertGreaterEqual(time.monotonic() - began, cp.LISTEN_S / 2)
        began = time.monotonic()
        self.p.guard("typing")
        self.assertLess(time.monotonic() - began, 0.05)


class GraceStartsAtTheRequestTests(unittest.TestCase):
    """The pause for the hand that pressed "Gönder" once started at Yaver's first click instead."""

    def seen(self, delay):
        now = [100.0]
        FakeLink.ready = threading.Event()
        p = cp.ControlPresence(available=lambda: True, link_factory=FakeLink, clock=lambda: now[0])
        self.addCleanup(p.close)
        p.end()
        now[0] += delay
        p.guard()
        return [i for i in range(1, 30) if p._judge.sample(i * 10, 0, now[0] + i * .02)]

    def test_user_already_moving_when_yaver_starts_is_seen_at_once(self):
        hits = self.seen(3.0)
        self.assertTrue(hits)
        self.assertLessEqual(hits[0], 4)

    def test_hand_that_just_pressed_send_still_gets_its_pause(self):
        self.assertEqual(self.seen(.5), [])


class ThreadLifetimeTests(unittest.TestCase):
    """A worker left inside its Qt loop crashed the process (SIGSEGV) while Qt was shutting down."""

    def test_close_waits_for_every_worker(self):
        p = cp.ControlPresence(available=lambda: True, link_factory=FakeLink)
        workers = []
        for _ in range(3):
            FakeLink.ready = threading.Event()
            p.guard()
            self.assertTrue(FakeLink.ready.wait(3))
            workers.append(p._thread)
            p.end()
        self.assertEqual(len(set(workers)), 3)
        p.close()
        self.assertFalse([w for w in workers if w.is_alive()])

    def test_no_worker_without_a_qt_application(self):
        p = cp.ControlPresence(available=lambda: True, link_factory=FakeLink)
        with patch("PySide6.QtCore.QCoreApplication.instance", return_value=None):
            p.guard()
        self.assertFalse(p.active)
        self.assertIsNone(p._thread)


class NativePathSurvivesTests(unittest.TestCase):
    """The marker once took the KWin script number of the next window read and switched V3 off."""

    def adapter(self, presence):
        a = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        a.portal_input = SimpleNamespace(presence_marker=presence)
        return a

    def test_failed_reads_cost_the_marker_not_v3(self):
        FakeLink.ready = threading.Event()
        p = cp.ControlPresence(available=lambda: True, link_factory=FakeLink)
        self.addCleanup(p.close)
        p.guard()
        self.assertTrue(FakeLink.ready.wait(3))
        a = self.adapter(p)
        with patch.object(kwin_native, "snapshot", side_effect=[TimeoutError(), {"windows": []}]):
            self.assertEqual(a._native_snapshot(), {"windows": []})
        self.assertEqual(getattr(a, "_native_failures", 0), 0)
        self.assertFalse(p.active)
        p.guard()
        self.assertFalse(p.active, "the marker must stay off in this process")

    def test_without_marker_three_failures_still_fall_back(self):
        a = self.adapter(cp.ControlPresence(available=lambda: False))
        with patch.object(kwin_native, "snapshot", side_effect=TimeoutError()):
            for _ in range(3):
                self.assertIsNone(a._native_snapshot())
        self.assertTrue(a._native_failed)


def broken_link(_cb):
    raise AssertionError("must not start")


class PortalHookTests(unittest.TestCase):
    def portal(self):
        c = WaylandPortalInputController()
        self.addCleanup(c.close)
        c._bus = MagicMock()
        c._bus.call.return_value.type.return_value = None
        c._devices, c._session_handle, c._stream_node = 3, "/s", 1
        c._stream_position = (1920, 0)
        c._guard_target = lambda *_a, **_k: {"window_id": 1}
        c._guard_absolute_point = lambda *_a, **_k: None
        c.presence_marker = MagicMock()
        return c

    def test_global_point_is_registered_before_sending(self):
        c = self.portal()
        c.presence_marker.guard.side_effect = lambda *_a, **_k: self.assertFalse(c._bus.call.called)
        c.move_pointer_absolute(10, 20, target_app="kate", settle=False)
        self.assertEqual(c.presence_marker.guard.call_args.args[1], (1930, 20))

    def test_release_is_sent_after_takeover(self):
        c = self.portal()
        c.set_pointer_button("left", True, target_app="kate")
        c.presence_marker.guard.side_effect = cp.UserTakeover("x")
        sent = c._bus.call.call_count
        c.set_pointer_button("left", False, target_app="kate")
        self.assertEqual(c._bus.call.call_count, sent + 1)
        for call in (lambda: c.set_pointer_button("left", True, target_app="kate"),
                     lambda: c.send_keysym(97), lambda: c.send_shortcut("ctrl+s"),
                     lambda: c.scroll_pointer(2), lambda: c.move_pointer_relative(3, 3)):
            with self.assertRaises(PolicyError):
                call()
        self.assertEqual(c._bus.call.call_count, sent + 1)

    def test_takeover_stops_autonomous_rounds(self):
        rec = SimpleNamespace(ok=False, denied=False, capability="desktop.click", summary_tr=cp.TAKEOVER_TR,
                              data={"user_takeover": True})
        self.assertTrue(_stopping_blocker([rec]))


class DeviceJudgeTests(unittest.TestCase):
    def run_polls(self, events, *, busy=lambda _i: True, own_motion=False, motion=()):
        """Poll every 25 ms; `events` maps poll number to (keys, mouse) reports. Returns the poll that decided."""
        j, seen = DeviceJudge(), float("-inf")
        for i in range(-14, 80):
            now = 100 + i * 0.025
            seen = now if i in motion else seen
            if j.observe(*events.get(i, (0, 0)), busy(i), now, foreign_motion_at=seen,
                         own_motion_at=now if own_motion else float("-inf")):
                return i
        return None

    def test_one_short_key_is_heard_at_once_while_yaver_types(self):
        self.assertEqual(self.run_polls({10: (1, 0)}), 10)

    def test_click_and_wheel_are_heard_but_a_bump_is_not(self):
        self.assertIsNotNone(self.run_polls({10: (0, 1), 12: (0, 1)}))
        self.assertIsNotNone(self.run_polls({10: (0, 2)}, own_motion=True))
        self.assertIsNone(self.run_polls({10: (0, 4), 11: (0, 3)}, motion=(10, 11)))
        self.assertIsNone(self.run_polls({10: (0, 9), 11: (0, 8)}, own_motion=True))

    def test_a_hand_on_the_mouse_is_heard_while_yaver_moves_the_pointer(self):
        self.assertIsNotNone(self.run_polls({i: (0, 20) for i in range(10, 25)}, own_motion=True))

    def test_devices_that_chatter_without_input_are_ignored(self):
        self.assertIsNone(self.run_polls({i: (1, 0) for i in range(10, 80, 5)}, busy=lambda _i: False))
        self.assertIsNone(self.run_polls({i: (1, 0) for i in range(-14, 80)}))


class DeviceReportsTests(unittest.TestCase):
    def device(self, root, n, usb, key, rel="0", audio=False):
        base = root / "dev" / usb / "1-1:1.0" / "input" / f"input{n}"
        (base / "capabilities").mkdir(parents=True)
        (base / "capabilities/key").write_text(key); (base / "capabilities/rel").write_text(rel)
        if usb.startswith("usb"):
            (root / "dev" / usb / "urbnum").write_text("5\n")
        (root / "dev" / usb / "1-1:1.0" / "bInterfaceClass").write_text("01" if audio else "03")
        (root / "class").mkdir(exist_ok=True); (root / "class" / f"input{n}").symlink_to(base)

    def test_keyboards_and_mice_are_counted_and_other_devices_are_not(self):
        import tempfile
        from pathlib import Path
        letters, button = f"{(1 << 30) | (1 << 44):x}", "10000 0 0 0 0"
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            self.device(root, 1, "usb1", letters); self.device(root, 2, "usb2", button, "3")
            self.device(root, 3, "virtual/usb3", letters); self.device(root, 4, "usb4", "0")
            reports = DeviceReports(str(root / "class"))
            self.assertTrue(reports.complete)
            (root / "dev/usb1/urbnum").write_text("7\n"); (root / "dev/usb2/urbnum").write_text("6\n")
            self.assertEqual(reports.poll(), (2, 1)); self.assertEqual(reports.poll(), (0, 0))
            reports.close()
            self.device(root, 5, "ps2", letters)
            other = DeviceReports(str(root / "class")); self.assertFalse(other.complete); other.close()


if __name__ == "__main__":
    unittest.main()
