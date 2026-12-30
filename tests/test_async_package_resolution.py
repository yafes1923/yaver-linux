"""Tests for non-blocking background package name resolution in Controller."""
from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QCoreApplication, QTimer
    HAS_QT = True
except ImportError:
    HAS_QT = False

from yaver_linux.controller import Controller


def _ensure_app():
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


def _spin_until(predicate, timeout_s: float = 8.0) -> bool:
    app = _ensure_app()
    done = False
    timed_out = False

    def _finish():
        nonlocal done
        done = True
        app.quit()

    def _timeout():
        nonlocal timed_out
        timed_out = True
        app.quit()

    poll = QTimer()
    poll.setInterval(10)

    def _check():
        if predicate():
            poll.stop()
            _finish()

    poll.timeout.connect(_check)
    watchdog = QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(_timeout)
    poll.start()
    watchdog.start(int(timeout_s * 1000))
    app.exec()
    poll.stop()
    watchdog.stop()
    return done and not timed_out


@unittest.skipUnless(HAS_QT, "PySide6 gerekli")
class AsyncPackageResolutionTests(unittest.TestCase):
    def _make_controller(self, td: str) -> Controller:
        _ensure_app()
        with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
            ctrl = Controller(Path(td), auto_connect=False, memory_directory=Path(td) / "mem")
        ctrl.preferences.values["spokenReplies"] = False
        ctrl.setMode("Root")
        return ctrl

    def test_five_second_fake_search_keeps_main_thread_responsive(self):
        with tempfile.TemporaryDirectory() as td:
            ctrl = self._make_controller(td)
            try:
                worker_thread_ids: list[int] = []
                main_thread_id = threading.get_ident()
                started = threading.Event()
                finished = threading.Event()

                def slow_resolve(query, *, cancel_event=None):
                    worker_thread_ids.append(threading.get_ident())
                    started.set()
                    time.sleep(5.0)
                    finished.set()
                    return {
                        "ok": True,
                        "query": query,
                        "distro": {"pretty_name": "Debian 13"},
                        "recommended": {
                            "repo": "apt",
                            "package": "discord",
                            "version": "1.0",
                            "description": "Discord chat",
                            "installed": False,
                        },
                        "ambiguous": False,
                        "candidates": [],
                        "flatpak_matches": [],
                    }

                tick_gaps_ms: list[float] = []
                last_tick = [time.monotonic()]
                tick_timer = QTimer()
                tick_timer.setInterval(50)

                def _on_tick():
                    now = time.monotonic()
                    tick_gaps_ms.append((now - last_tick[0]) * 1000.0)
                    last_tick[0] = now

                tick_timer.timeout.connect(_on_tick)
                tick_timer.start()

                with patch("yaver_linux.agent.app_install._package_family", return_value=("debian", "Debian 13")), \
                     patch("yaver_linux.agent.app_install._apt_cache_policy", return_value=("", "")), \
                     patch("yaver_linux.agent.app_install.AppInstallService.resolve_package_candidates", side_effect=slow_resolve), \
                     patch.object(ctrl.packages.worker, "submit", return_value=True) as submit_mock, \
                     patch.object(ctrl.packages, "set_next_request_context", wraps=ctrl.packages.set_next_request_context) as ctx_mock:
                    last_tick[0] = time.monotonic()
                    self.assertTrue(ctrl.sendMessage("Discord indir"))
                    self.assertTrue(started.wait(timeout=1.0))
                    # Must return immediately before the 5 s search finishes.
                    self.assertFalse(finished.is_set())
                    self.assertTrue(_spin_until(lambda: submit_mock.called, timeout_s=8.0))
                    tick_timer.stop()

                self.assertEqual(len(worker_thread_ids), 1)
                self.assertNotEqual(worker_thread_ids[0], main_thread_id)
                self.assertGreater(len(tick_gaps_ms), 50)
                max_delay_ms = max(gap - 50.0 for gap in tick_gaps_ms)
                self.assertLessEqual(
                    max_delay_ms,
                    200.0,
                    f"50 ms zamanlayıcı en çok {max_delay_ms:.1f} ms gecikti (sınır: 200 ms)",
                )
                ctx_mock.assert_called_once()
                self.assertEqual(submit_mock.call_args.args[0]["package"], "discord")
            finally:
                ctrl.close()

    def test_cancel_during_resolution_sets_cancel_event_and_drops_result(self):
        with tempfile.TemporaryDirectory() as td:
            ctrl = self._make_controller(td)
            try:
                started = threading.Event()
                release = threading.Event()
                seen_cancel: list[threading.Event] = []

                def blocking_resolve(query, *, cancel_event=None):
                    if cancel_event is not None:
                        seen_cancel.append(cancel_event)
                    started.set()
                    release.wait(timeout=3.0)
                    return {
                        "ok": True,
                        "query": query,
                        "distro": {"pretty_name": "Debian 13"},
                        "recommended": {
                            "repo": "apt",
                            "package": "discord",
                            "version": "1.0",
                            "description": "Discord",
                            "installed": False,
                        },
                        "ambiguous": False,
                        "candidates": [],
                        "flatpak_matches": [],
                    }

                with patch("yaver_linux.agent.app_install._package_family", return_value=("debian", "Debian 13")), \
                     patch("yaver_linux.agent.app_install._apt_cache_policy", return_value=("", "")), \
                     patch("yaver_linux.agent.app_install.AppInstallService.resolve_package_candidates", side_effect=blocking_resolve), \
                     patch.object(ctrl.packages.worker, "submit", return_value=True) as submit_mock:
                    self.assertTrue(ctrl.sendMessage("Discord indir"))
                    self.assertTrue(started.wait(timeout=1.0))
                    self.assertEqual(len(seen_cancel), 1)
                    self.assertFalse(seen_cancel[0].is_set())

                    res = ctrl._cancel_active_turn(keep_voice_session=True, reason="text_cancel")
                    self.assertEqual(res, "confirmed")
                    self.assertTrue(seen_cancel[0].is_set())

                    release.set()
                    _spin_until(lambda: False, timeout_s=0.15)
                    submit_mock.assert_not_called()
                    self.assertIn("iptal edildi", ctrl.messages[-1]["text"].lower())
            finally:
                ctrl.close()

    def test_conversation_switch_drops_stale_resolution(self):
        with tempfile.TemporaryDirectory() as td:
            ctrl = self._make_controller(td)
            try:
                started = threading.Event()
                release = threading.Event()
                seen_cancel: list[threading.Event] = []

                def blocking_resolve(query, *, cancel_event=None):
                    if cancel_event is not None:
                        seen_cancel.append(cancel_event)
                    started.set()
                    release.wait(timeout=3.0)
                    return {
                        "ok": True,
                        "query": query,
                        "distro": {"pretty_name": "Debian 13"},
                        "recommended": {
                            "repo": "apt",
                            "package": "discord",
                            "version": "1.0",
                            "description": "Discord",
                            "installed": False,
                        },
                        "ambiguous": False,
                        "candidates": [],
                        "flatpak_matches": [],
                    }

                with patch("yaver_linux.agent.app_install._package_family", return_value=("debian", "Debian 13")), \
                     patch("yaver_linux.agent.app_install._apt_cache_policy", return_value=("", "")), \
                     patch("yaver_linux.agent.app_install.AppInstallService.resolve_package_candidates", side_effect=blocking_resolve), \
                     patch.object(ctrl.packages.worker, "submit", return_value=True) as submit_mock:
                    self.assertTrue(ctrl.sendMessage("Discord indir"))
                    self.assertTrue(started.wait(timeout=1.0))

                    # Switch active conversation while resolution is still running
                    ctrl._conversation_id = "new-conversation-id"
                    release.set()
                    _spin_until(lambda: False, timeout_s=0.15)
                    submit_mock.assert_not_called()
                    self.assertTrue(seen_cancel[0].is_set())
            finally:
                ctrl.close()

    def test_close_during_resolution_sets_cancel_event_and_drops_result(self):
        with tempfile.TemporaryDirectory() as td:
            ctrl = self._make_controller(td)
            started = threading.Event()
            release = threading.Event()
            seen_cancel: list[threading.Event] = []

            def blocking_resolve(query, *, cancel_event=None):
                if cancel_event is not None:
                    seen_cancel.append(cancel_event)
                started.set()
                release.wait(timeout=3.0)
                return {
                    "ok": True,
                    "query": query,
                    "distro": {"pretty_name": "Debian 13"},
                    "recommended": {
                        "repo": "apt",
                        "package": "discord",
                        "version": "1.0",
                        "description": "Discord",
                        "installed": False,
                    },
                    "ambiguous": False,
                    "candidates": [],
                    "flatpak_matches": [],
                }

            with patch("yaver_linux.agent.app_install._package_family", return_value=("debian", "Debian 13")), \
                 patch("yaver_linux.agent.app_install._apt_cache_policy", return_value=("", "")), \
                 patch("yaver_linux.agent.app_install.AppInstallService.resolve_package_candidates", side_effect=blocking_resolve), \
                 patch.object(ctrl.packages.worker, "submit", return_value=True) as submit_mock:
                self.assertTrue(ctrl.sendMessage("Discord indir"))
                self.assertTrue(started.wait(timeout=1.0))
                ctrl.close()
                self.assertTrue(seen_cancel[0].is_set())
                release.set()
                _spin_until(lambda: False, timeout_s=0.15)
                submit_mock.assert_not_called()

    def test_second_request_invalidates_first_result(self):
        with tempfile.TemporaryDirectory() as td:
            ctrl = self._make_controller(td)
            try:
                first_started = threading.Event()
                first_release = threading.Event()
                calls = 0

                def fake_resolve(query, *, cancel_event=None):
                    nonlocal calls
                    calls += 1
                    idx = calls
                    if idx == 1:
                        first_started.set()
                        first_release.wait(timeout=3.0)
                        pkg = "first-pkg"
                    else:
                        pkg = "second-pkg"
                    return {
                        "ok": True,
                        "query": query,
                        "distro": {"pretty_name": "Debian 13"},
                        "recommended": {
                            "repo": "apt",
                            "package": pkg,
                            "version": "1.0",
                            "description": pkg,
                            "installed": False,
                        },
                        "ambiguous": False,
                        "candidates": [],
                        "flatpak_matches": [],
                    }

                with patch("yaver_linux.agent.app_install._package_family", return_value=("debian", "Debian 13")), \
                     patch("yaver_linux.agent.app_install._apt_cache_policy", return_value=("", "")), \
                     patch("yaver_linux.agent.app_install.AppInstallService.resolve_package_candidates", side_effect=fake_resolve), \
                     patch.object(ctrl.packages.worker, "submit", return_value=True) as submit_mock:
                    ctrl._assistant_index = len(ctrl._messages)
                    ctrl._messages.append({"role": "assistant", "text": "", "status": ""})
                    ctrl._turn_id = "t1"
                    ctrl._start_package_resolution(("package.install", {"package": "first-pkg"}), "first-pkg kur")
                    self.assertTrue(first_started.wait(timeout=1.0))

                    ctrl._turn_id = "t2"
                    ctrl._start_package_resolution(("package.install", {"package": "second-pkg"}), "second-pkg kur")
                    self.assertTrue(_spin_until(lambda: submit_mock.called, timeout_s=3.0))
                    self.assertEqual(submit_mock.call_args.args[0]["package"], "second-pkg")

                    first_release.set()
                    _spin_until(lambda: False, timeout_s=0.15)
                    self.assertEqual(submit_mock.call_count, 1)
                    self.assertEqual(submit_mock.call_args.args[0]["package"], "second-pkg")
            finally:
                ctrl.close()

    def test_pacman_path_uses_same_async_gate(self):
        with tempfile.TemporaryDirectory() as td:
            ctrl = self._make_controller(td)
            try:
                worker_thread_ids: list[int] = []
                main_thread_id = threading.get_ident()

                def fake_pacman(argv, **kwargs):
                    worker_thread_ids.append(threading.get_ident())
                    if argv[:2] == ["/usr/bin/pacman", "-Si"]:
                        return {"exit_code": 0, "output": "Name : discord"}
                    return {"exit_code": 1, "output": ""}

                with patch("yaver_linux.agent.app_install._package_family", return_value=("arch", "CachyOS")), \
                     patch("yaver_linux.agent.system_ops.run_safe_argv", side_effect=fake_pacman), \
                     patch.object(ctrl.packages.worker, "submit", return_value=True) as submit_mock:
                    self.assertTrue(ctrl.sendMessage("Discord indir"))
                    self.assertTrue(_spin_until(lambda: submit_mock.called, timeout_s=3.0))

                self.assertTrue(worker_thread_ids)
                self.assertTrue(all(tid != main_thread_id for tid in worker_thread_ids))
                self.assertEqual(submit_mock.call_args.args[0]["package"], "discord")
            finally:
                ctrl.close()

    def test_no_nested_event_loop_in_package_resolution(self):
        source = Path(__file__).resolve().parents[1].joinpath("src/yaver_linux/controller.py").read_text("utf-8")
        start = source.index("def _cancel_package_resolution(")
        end = source.index("def _dispatch_action(", start)
        block = source[start:end]
        self.assertNotIn("QEventLoop", block)
        self.assertNotIn("processEvents", block)


if __name__ == "__main__":
    unittest.main()
