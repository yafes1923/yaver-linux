"""Regressions found in the 2026-12-05 real KDE Wayland computer-use acceptance."""
import unittest
from unittest.mock import MagicMock

from yaver_linux.agent.portal_input import XKB_KEYSYMS, WaylandPortalInputController
from yaver_linux.safety_constitution import is_dangerous_shortcut
from yaver_linux.security import PolicyError


class ShortcutCoverageTests(unittest.TestCase):
    def test_dangerous_shortcuts_ignore_modifier_order(self):
        for combo in ("alt+ctrl+f2", "Alt+Control+Delete", "shift+ctrl+alt+del", "ctrl+alt+f12", "alt+ctrl+backspace"):
            self.assertTrue(is_dangerous_shortcut(combo), combo)
        for combo in ("f10", "ctrl+shift+n", "alt+f4", "ctrl+f5", "shift+f10"):
            self.assertFalse(is_dangerous_shortcut(combo), combo)

    def test_function_and_editing_keys_are_supported(self):
        expected = {"f1": 0xFFBE, "f2": 0xFFBF, "f10": 0xFFC7, "f12": 0xFFC9,
                    "insert": 0xFF63, "menu": 0xFF67, "minus": 0x2D, "del": 0xFFFF}
        for name, sym in expected.items():
            self.assertEqual(XKB_KEYSYMS.get(name), sym, name)

    def test_send_shortcut_accepts_f10_and_refuses_reordered_vt_switch(self):
        portal = WaylandPortalInputController()
        portal._guard_target = MagicMock()
        portal._session_handle = "/org/freedesktop/portal/desktop/session/1/x"
        sent = []
        portal._bus = MagicMock()
        portal._bus.call.side_effect = lambda msg, timeout=0: (sent.append(msg.arguments()[2]), MagicMock(type=lambda: 0))[1]
        portal.send_shortcut("F10")
        self.assertEqual(sent[0], 0xFFC7)
        with self.assertRaises(PolicyError):
            portal.send_shortcut("alt+ctrl+f2")


class DesktopToolContractTests(unittest.TestCase):
    def _adapter(self):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        adapter = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        adapter.portal_input = MagicMock(_stream_size=(1920, 1080), _stream_position=(0, 0))
        adapter._last_capture_size = None
        adapter._last_crop_transform = None
        return adapter

    def test_image_and_crop_coordinates_never_fall_back_to_raw_pixels(self):
        adapter = self._adapter()
        with self.assertRaises(PolicyError):
            adapter._to_logical_xy(100, 100, "image")
        with self.assertRaises(PolicyError):
            adapter._to_logical_xy(100, 100, "crop")
        adapter._last_capture_size = (1280, 720)
        self.assertEqual(adapter._to_logical_xy(640, 360, "image"), (960, 540))
        self.assertEqual(adapter._to_logical_xy(5, 6, "logical"), (5, 6))

    def test_type_text_exposes_rich_html_and_guards_it(self):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        from yaver_linux.agent.registry import CapabilityRegistry
        adapter = self._adapter()
        registry = CapabilityRegistry()
        DesktopBackendAdapter.register_capabilities(adapter, registry)
        spec = registry.get("desktop.type_text")
        self.assertIn("html", spec.input_schema["properties"])
        adapter._resolve_target_app = lambda app_id="": "org.kde.kate"
        adapter._run_portal_input = MagicMock(return_value={"ok": True})
        spec.handler({"text": "Başlık", "html": "<h2>Başlık</h2>"}, {}, MagicMock())
        action = adapter._run_portal_input.call_args
        self.assertIn("<h2>Başlık</h2>", action.kwargs["text"])
        payload_portal = MagicMock()
        action.args[0](payload_portal)
        self.assertEqual(payload_portal.execute_action.call_args.args[1]["html"], "<h2>Başlık</h2>")


class ClipboardPasteTests(unittest.TestCase):
    """2026-12-05: wl-clipboard is absent on the owner's Plasma system; every paste silently fell back to keysyms."""

    def _portal(self):
        portal = WaylandPortalInputController()
        portal._active = True
        portal._session_handle = "/org/freedesktop/portal/desktop/session/u/s1"
        portal._bus = MagicMock()
        portal.send_shortcut = MagicMock()
        return portal

    def test_klipper_is_used_and_read_back_when_wl_copy_is_missing(self):
        from unittest.mock import patch
        portal = self._portal()
        store = {"clip": "önceki pano"}
        portal._klipper = lambda method, *args: (store.__setitem__("clip", args[0]) if method == "setClipboardContents"
                                                 else store["clip"])
        with patch("shutil.which", return_value=None), patch("time.sleep"), \
                patch("yaver_linux.agent.portal_input.PASTE_LATE_READ_S", 0.05), \
                patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-0"}):
            method = portal._try_clipboard_paste("Laptop fanı çok gürültülü", target_app="brave-browser")
            portal._late_paste["thread"].join(3)
        self.assertEqual(method, "klipper_paste")
        portal.send_shortcut.assert_called_once_with("ctrl+v", target_app="brave-browser")
        self.assertEqual(store["clip"], "önceki pano")  # previous text restored

    def test_klipper_readback_mismatch_does_not_paste(self):
        from unittest.mock import patch
        portal = self._portal()
        portal._klipper = lambda method, *args: "başka" if method == "getClipboardContents" else None
        with patch("shutil.which", return_value=None), patch("time.sleep"), \
                patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-0"}):
            self.assertEqual(portal._try_clipboard_paste("metin", target_app="x"), "")
        portal.send_shortcut.assert_not_called()

    def test_wl_copy_does_not_wait_on_forked_child_pipes(self):
        from unittest.mock import patch
        portal = self._portal()
        calls = []
        clipboard = b""
        def run(cmd, **kw):
            nonlocal clipboard
            calls.append((cmd, kw))
            if cmd[0].endswith("wl-copy"):
                clipboard = kw["input"]
            return MagicMock(returncode=0, stdout=clipboard if "--type" in cmd and cmd[0].endswith("wl-paste") else b"")
        with patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"), patch("subprocess.run", side_effect=run), \
                patch("time.sleep"), patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-0"}):
            self.assertEqual(portal._try_clipboard_paste("x", target_app="a", html="<b>x</b>"), "clipboard_html_paste")
        copies = [kw for cmd, kw in calls if cmd[0].endswith("wl-copy")]
        self.assertTrue(copies)
        for kw in copies:
            self.assertNotIn("capture_output", kw)

    def test_html_offer_sends_one_paste_and_requires_editor_readback(self):
        from unittest.mock import patch
        portal = self._portal()
        with (
            patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value=""),
            patch.object(portal, "_try_clipboard_paste", return_value="clipboard_html_paste") as paste,
        ):
            res = portal.execute_action("type_text", {"text": "Başlık", "html": "<h2>Başlık</h2>"})
        paste.assert_called_once_with("Başlık", target_app="", html="<h2>Başlık</h2>")
        self.assertTrue(res["html_offered"])
        self.assertIsNone(res["html_applied"])
        self.assertFalse(res["verified"])

    def test_html_request_reports_plain_fallback_honestly(self):
        from unittest.mock import patch
        portal = self._portal()
        with (
            patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value=""),
            patch.object(portal, "_try_clipboard_paste", return_value="klipper_paste"),
        ):
            res = portal.execute_action("type_text", {"text": "Başlık", "html": "<h2>Başlık</h2>"})
        self.assertTrue(res["ok"])
        self.assertIs(res["html_applied"], False)
        self.assertIn("düz metin", res["summary"])

    def test_missing_rich_transport_does_not_send_a_plain_keysym_fallback(self):
        from unittest.mock import patch
        portal = self._portal()
        with (
            patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value=""),
            patch.object(portal, "_try_clipboard_paste", return_value=""),
            patch.object(portal, "send_keysym") as send,
        ):
            res = portal.execute_action("type_text", {"text": "Başlık", "html": "<h2>Başlık</h2>"})
        self.assertFalse(res["ok"])
        self.assertFalse(res["html_offered"])
        send.assert_not_called()

    def test_the_same_key_of_a_sum_is_not_pressed_twice_at_once(self):
        import time
        from unittest.mock import patch
        portal, times = self._portal(), {}
        with (
            patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value=""),
            patch.object(portal, "_try_clipboard_paste", return_value=""),
            patch.object(portal, "send_keysym", side_effect=lambda sym, **_kw: times.setdefault(sym, []).append(time.monotonic())),
        ):
            self.assertTrue(portal.execute_action("type_text", {"text": "499,90+4"})["ok"])
            gaps = [b - a for t in times.values() for a, b in zip(t, t[1:])]
            self.assertGreaterEqual(min(gaps), .13)
            times.clear()
            portal.execute_action("type_text", {"text": "anne"})
        self.assertLess(times[110][1] - times[110][0], .1)  # words go at full speed

    def test_png_paste_rechecks_window_and_reports_dispatch_only(self):
        from unittest.mock import patch
        portal = self._portal()
        portal.focused_target = MagicMock(return_value={"window_id": 42})
        with patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
             patch("subprocess.run", side_effect=[
                 MagicMock(returncode=1, stdout=b""),
                 MagicMock(returncode=0),
                 MagicMock(returncode=0, stdout=b"png"),
             ]), patch("time.sleep"), patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-0"}):
            result = portal.paste_png(b"png", target_app="example", window_id=42)
        portal.focused_target.assert_called_once_with("example", fresh=True, window_id=42)
        portal.send_shortcut.assert_called_once_with("ctrl+v", target_app="example")
        self.assertTrue(result["image_offered"])
        self.assertFalse(result["verified"])

    def test_png_paste_leaves_password_manager_clipboard_untouched(self):
        from unittest.mock import patch
        portal = self._portal()
        with patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
             patch("subprocess.run", return_value=MagicMock(
                 returncode=0, stdout=b"x-kde-passwordManagerHint\ntext/plain\n",
             )) as run, patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-0"}):
            result = portal.paste_png(b"png", target_app="example", window_id=42)
        run.assert_called_once()
        self.assertTrue(result["blocked_by_policy"])
        portal.send_shortcut.assert_not_called()


class ControlPermissionGateTests(unittest.TestCase):
    def test_control_request_needs_no_card_because_kde_asks_itself(self):
        import time
        from yaver_linux.agent.contracts import ActionPlanStep, ExecutionPlan
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        from yaver_linux.agent.policy import PermissionGate
        from yaver_linux.agent.registry import CapabilityRegistry
        from yaver_linux.security import Mode
        registry = CapabilityRegistry()
        adapter = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        DesktopBackendAdapter.register_capabilities(adapter, registry)
        spec = registry.get("desktop.request_control_permission")
        plan = ExecutionPlan(plan_id="p", title_tr=spec.title_tr, objective="izin", mode=Mode.ROOT.value,
                             steps=(ActionPlanStep(step_id="s1", capability=spec.name, title_tr=spec.title_tr, params={}),),
                             max_risk=spec.risk, created_monotonic=time.monotonic(), ttl_seconds=120)
        active = PermissionGate(registry, desktop_control_authorized_fn=lambda: True).evaluate(plan, Mode.ROOT)
        self.assertTrue(active.allowed)
        self.assertFalse(active.requires_approval)


class PortalTokenLeaseTests(unittest.TestCase):
    """2026-12-05: a diagnostic Controller on the live profile consumed the single-use KDE token."""

    def test_second_process_cannot_take_or_replace_the_profile_token(self):
        import subprocess, sys, tempfile, textwrap
        from pathlib import Path
        from yaver_linux.actions.screen_restore import ScreenRestoreStore
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "screen-portal"
            holder = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
                import sys, time
                from yaver_linux.actions.screen_restore import ScreenRestoreStore
                s = ScreenRestoreStore({str(d)!r}).remote_desktop()
                assert s.save("kde-token-1")
                print("ready", flush=True); sys.stdin.read()
            """)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(holder.stdout.readline().strip(), "ready")
                other = ScreenRestoreStore(d).remote_desktop()
                self.assertFalse(other.acquire_lease())
                self.assertEqual(other.take(), "")
                self.assertFalse(other.save("kde-token-2"))
                self.assertTrue((d / "remote-desktop.json").is_file())  # still there for its owner
            finally:
                holder.stdin.close(); holder.wait(5); holder.stdout.close()
            # After the owner exits, the next process may use it exactly once.
            self.assertEqual(ScreenRestoreStore(d).remote_desktop().take(), "kde-token-1")

    def test_second_controller_refuses_share_instead_of_consuming_token(self):
        from yaver_linux.actions.screen_share import ScreenShareSession
        from yaver_linux.security import Mode
        store = MagicMock()
        store.acquire_lease.return_value = False
        session = ScreenShareSession(None, presence=lambda: True, restore_store=store)
        with self.assertRaises(PolicyError):
            session.request(Mode.ROOT, gesture=True)
        store.take.assert_not_called()


class RepeatedInputTests(unittest.TestCase):
    def test_identical_successful_inputs_trigger_one_strategy_note(self):
        from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
        mon = TurnStrategyMonitor()
        ok = {"ok": True, "verified": False}
        notes = []
        for _ in range(3):  # the 2026-12-05 editor loop: same toolbar click, same typed line
            notes.append(mon.observe("desktop.click", ok, arguments_digest="click-576-287", read_only=False))
            notes.append(mon.observe("desktop.type_text", ok, arguments_digest="type-modem", read_only=False))
            notes.append(mon.observe("desktop.capture_screen", {"ok": True}, read_only=True))
        fired = [n for n in notes if n]
        self.assertEqual(len(fired), 1, notes)
        self.assertIn("aynı girdi", fired[0].lower())
        self.assertIn("html", fired[0])
        # Distinct inputs (normal multi-step work) never trigger it.
        mon.reset()
        for i in range(8):
            self.assertEqual(mon.observe("desktop.click", ok, arguments_digest=f"c{i}", read_only=False), "")
        # A further repetition after the first note escalates once.
        mon.reset()
        out = [mon.observe("desktop.press_key", ok, arguments_digest="k", read_only=False) for _ in range(6)]
        self.assertEqual(sum(1 for n in out if n), 2)


class RepetitionBreakerTests(unittest.TestCase):
    """Ineffective identical inputs are stopped before reaching the desktop, not only annotated."""

    def _send(self, mon, cap, params):
        from yaver_linux.agent.runtime import tool_arguments_digest
        digest = tool_arguments_digest(params)
        blocked = mon.preflight(cap, params, arguments_digest=digest, read_only=False)
        if blocked is not None:
            mon.observe(cap, blocked, arguments_digest=digest, read_only=False)
            return "blocked"
        mon.observe(cap, {"ok": True}, arguments_digest=digest, read_only=False)
        return "sent"

    def test_identical_click_is_held_until_observation_then_hard_stopped(self):
        from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
        mon = TurnStrategyMonitor()
        click = {"x": 576, "y": 287}
        self.assertEqual([self._send(mon, "desktop.click", click) for _ in range(6)], ["sent"] * 5 + ["blocked"])
        self.assertEqual(self._send(mon, "desktop.click", click), "blocked")  # no observation yet
        mon.observe("desktop.capture_screen", {"ok": True}, read_only=True)
        self.assertEqual(self._send(mon, "desktop.click", click), "sent")      # one re-armed attempt
        self.assertEqual(self._send(mon, "desktop.click", click), "blocked")
        for _ in range(4):
            mon.observe("desktop.inspect_region", {"ok": True}, read_only=True)
            self._send(mon, "desktop.click", click)
        mon.observe("desktop.capture_screen", {"ok": True}, read_only=True)
        self.assertEqual(self._send(mon, "desktop.click", click), "blocked")  # hard limit (2x) for the turn
        # Other inputs and the failure ledger are unaffected.
        self.assertEqual(self._send(mon, "desktop.click", {"x": 10, "y": 10}), "sent")
        self.assertEqual(mon.completion_audit()["unresolved_failures"], [])

    def test_navigation_keys_and_scroll_have_a_high_ceiling(self):
        from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
        mon = TurnStrategyMonitor()
        self.assertEqual({self._send(mon, "desktop.press_key", {"key": "Down"}) for _ in range(20)}, {"sent"})
        self.assertEqual({self._send(mon, "desktop.scroll", {"direction": "down"}) for _ in range(20)}, {"sent"})
        self.assertEqual(self._send(mon, "desktop.press_key", {"key": "ctrl+b"}), "sent")

    def test_read_only_and_non_desktop_tools_are_never_held(self):
        from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
        mon = TurnStrategyMonitor()
        for _ in range(12):
            self.assertIsNone(mon.preflight("desktop.capture_screen", {}, arguments_digest="d", read_only=True))
            self.assertIsNone(mon.preflight("files.write_text", {"p": 1}, arguments_digest="d", read_only=False))
            mon.observe("files.write_text", {"ok": True}, arguments_digest="d", read_only=False)

    def test_runtime_does_not_call_the_handler_for_a_held_input(self):
        from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
        from yaver_linux.agent.runtime import tool_arguments_digest
        mon = TurnStrategyMonitor()
        params = {"text": "aynı satır"}
        digest = tool_arguments_digest(params)
        for _ in range(5):
            mon.observe("desktop.type_text", {"ok": True}, arguments_digest=digest, read_only=False)
        handler = MagicMock(return_value={"ok": True})
        blocked = mon.preflight("desktop.type_text", params, arguments_digest=digest, read_only=False)
        out = blocked if blocked is not None else handler(params)
        handler.assert_not_called()
        self.assertTrue(out["not_executed"])
        self.assertIn("GÖNDERİLMEDİ", out["summary"])


class SelfApprovalGuardTests(unittest.TestCase):
    """A model must not answer Yaver's own approval card or a KDE consent dialog with physical input."""

    def _portal(self, focused):
        portal = WaylandPortalInputController()
        portal._active = True
        portal._session_handle = "/org/freedesktop/portal/desktop/session/u/s1"
        portal._bus = MagicMock()
        portal.focused_target = lambda app: focused
        return portal

    def test_input_to_jarvis_is_refused_while_an_approval_card_waits(self):
        import os
        portal = self._portal({"pid": os.getpid(), "app_id": "yaver-linux"})
        portal.self_input_block_reason = lambda: "Yaver onay kartı bekliyor"
        for target in ("yaver-linux", "", "Yaver"):
            with self.assertRaises(PolicyError):
                portal._guard_target(target)
        # Another verified application keeps working during the wait.
        other = self._portal({"pid": 4242, "app_id": "org.kde.kate"})
        other.self_input_block_reason = lambda: "Yaver onay kartı bekliyor"
        self.assertEqual(other._guard_target("org.kde.kate")["pid"], 4242)

    def test_input_to_jarvis_is_allowed_without_a_pending_approval(self):
        import os
        portal = self._portal({"pid": os.getpid(), "app_id": "yaver-linux"})
        portal.self_input_block_reason = lambda: ""
        self.assertEqual(portal._guard_target("yaver-linux")["pid"], os.getpid())

    def test_kde_portal_consent_dialog_never_receives_input(self):
        portal = self._portal({"pid": 1545, "app_id": "org.freedesktop.impl.portal.desktop.kde"})
        with self.assertRaises(PolicyError):
            portal._guard_target("org.freedesktop.impl.portal.desktop.kde")

    def test_controller_reports_pending_runtime_approvals(self):
        from yaver_linux.controller import Controller
        fake = type("C", (), {})()
        busy, idle = MagicMock(pending_approvals=[object()]), MagicMock(pending_approvals=[])
        fake._provider_runtimes = {"codex": idle, "antigravity_acp": busy}
        self.assertTrue(Controller._approval_pending_reason(fake))
        fake._provider_runtimes = {"codex": idle}
        self.assertEqual(Controller._approval_pending_reason(fake), "")


class QmlSlotContractTests(unittest.TestCase):
    def test_qml_buttons_still_reach_controller_slots(self):
        # 2026-12-05: a helper inserted under @Slot stole the decorator; QML "Ekran paylaş" then failed.
        from yaver_linux.controller import Controller
        meta = Controller.staticMetaObject
        names = {bytes(meta.method(i).name()).decode() for i in range(meta.methodCount())}
        for slot in ("startScreenShare", "stopScreenShare"):
            self.assertIn(slot, names)
        self.assertNotIn("_approval_pending_reason", names)


class ApprovalAuditLogTests(unittest.TestCase):
    """A pending/expired Yaver approval card must leave a diagnosable event (capability +
    reason) without copying tool arguments, so a silent 120 s wait can be explained later."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QCoreApplication
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _server(self, ttl):
        import tempfile
        from pathlib import Path
        from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
        from yaver_linux.agent.service import AgentService
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_appr_log_")
        root = Path(self._tmp.name)
        self.ws = root / "ws"; self.ws.mkdir()
        (self.ws / "config.ini").write_text("port=8000\n", encoding="utf-8")
        self.svc = AgentService(runtime_dir=root / "rt", workspace_root=self.ws)
        self.logs = []
        self.mcp = YaverCoreMcpServer(self.svc, on_approval_required=lambda ap: None,
                                       on_operation_log=lambda k, m: self.logs.append((k, m)))
        self.mcp._approval_ttl_s = ttl
        self.url = self.mcp.start()

    def tearDown(self):
        self.mcp.close(); self.svc.close(); self._tmp.cleanup()

    def test_expired_approval_is_logged_without_arguments(self):
        from yaver_linux.security import Mode
        from tests.test_yaver_core_mcp import _post_mcp
        self._server(ttl=0.4)
        self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="c1", workspace_root=str(self.ws),
                                user_query="config.ini dosyasını değiştirme, önce incele")
        code, body = _post_mcp(self.url, self.mcp.bearer_token, {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "files_patch_text",
                       "arguments": {"path": "config.ini", "old_text": "8000", "new_text": "GIZLI-9999"}}})
        self.assertTrue(body["result"]["isError"])
        kinds = [k for k, _ in self.logs]
        self.assertIn("mcp_onay_istendi", kinds)
        self.assertIn("mcp_onay_sonuclandi", kinds)
        joined = " ".join(m for _, m in self.logs)
        self.assertIn("files.patch_text", joined)
        self.assertIn("süre", joined.lower())
        self.assertNotIn("GIZLI-9999", joined)
        self.assertEqual((self.ws / "config.ini").read_text(encoding="utf-8"), "port=8000\n")


class ApprovalTargetHintTests(unittest.TestCase):
    """2026-12-05 GUI: the trash approval card did not name the file, because list-valued
    `paths` were ignored when building the plan's affected paths."""

    def test_list_paths_are_collected_for_the_card(self):
        from yaver_linux.agent.policy import collect_affected_paths
        self.assertEqual(collect_affected_paths({"paths": ["~/a.pdf", " ", "~/b.txt"]}), ["~/a.pdf", "~/b.txt"])
        self.assertEqual(collect_affected_paths({"path": "x.txt", "destination": "y/"}), ["x.txt", "y/"])
        self.assertEqual(collect_affected_paths({"paths": "not-a-list", "app": "kate"}), [])

    def test_trash_approval_card_names_the_file(self):
        from yaver_linux.security import Mode
        from tests.test_yaver_core_mcp import _post_mcp
        ApprovalAuditLogTests._server(self, ttl=0.4)
        try:
            (self.ws / "eski-rapor.pdf").write_bytes(b"%PDF-1.4\n")
            seen = []
            self.mcp._on_approval_required = lambda ap: seen.append(ap)
            self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="c1", workspace_root=str(self.ws))
            _post_mcp(self.url, self.mcp.bearer_token, {
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "files_trash_batch", "arguments": {"paths": ["eski-rapor.pdf"]}}})
            self.assertEqual(len(seen), 1)
            self.assertIn("eski-rapor.pdf", seen[0].summary_tr)
            self.assertEqual(seen[0].summary_tr.count(seen[0].title_tr), 1, seen[0].summary_tr)
            self.assertEqual(seen[0].summary_tr.count("eski-rapor.pdf"), 1, seen[0].summary_tr)
            self.assertTrue((self.ws / "eski-rapor.pdf").exists())
        finally:
            self.mcp.close(); self.svc.close(); self._tmp.cleanup()


class LocalRouterInstallIntentTests(unittest.TestCase):
    """2026-12-05 GUI: 'cowsay paketini kurmayı düşünüyorum; kurulursa neler değişeceğini önce
    bana göster' was answered locally with an unrelated 25-app installed-software list, because
    the prefix stem 'kurulu' matched 'kurulursa'."""

    def _cap(self, text):
        from yaver_linux.local_router import classify_local_capability
        route = classify_local_capability(text, provider_connected=True, mode_is_root=True)
        return route.capability if route else None

    def test_install_intent_is_not_an_inventory_question(self):
        for text in (
            "cowsay paketini kurmayı düşünüyorum; kurulursa neler değişeceğini önce bana göster.",
            "htop yüklenirse sistemde ne değişir, göster",
            "Kurulum öncesi hangi paketler kurulacak, listele",
            "neofetch paketini kurar mısın, kurulu değilse",
        ):
            self.assertNotEqual(self._cap(text), "packages.software_inventory", text)

    def test_real_inventory_questions_still_route_locally(self):
        for text in (
            "Kurulu paketleri göster",
            "Bilgisayarımda yüklü programlar neler?",
            "Hangi uygulamalar kurulu?",
        ):
            self.assertEqual(self._cap(text), "packages.software_inventory", text)


class PackagePreviewOnlyTests(unittest.TestCase):
    """2026-12-05 GUI: 'kurulursa neler değişir, henüz kurma' opened the install card and the tool
    then waited 150 s for an install the user never wanted, ending as a red failure."""

    def test_preview_only_returns_metadata_without_card_polkit_or_wait(self):
        import shutil
        from unittest.mock import patch
        from yaver_linux.agent.app_install import AppInstallService
        if not shutil.which("pacman"):
            self.skipTest("pacman yok")
        svc = AppInstallService(package_service=MagicMock(), gui_invoke=MagicMock())
        si = {"exit_code": 0, "output": "Repository      : extra\nName            : cowsay\nVersion         : 3.8.4-1\n"
              "Depends On      : perl\nDownload Size   : 20,00 KiB\nInstalled Size  : 60,00 KiB\n"}
        with patch("yaver_linux.agent.app_install.run_safe_argv", return_value=si), \
             patch("yaver_linux.actions.package_worker.installed_preview", return_value=None), \
             patch.object(AppInstallService, "_wait_for_install") as wait:
            out = svc.prepare_secure_install("cowsay", wait_for_result=True, preview_only=True)
        wait.assert_not_called()
        svc.gui_invoke.assert_not_called()
        svc.package_service.prepare.assert_not_called()
        self.assertTrue(out["ok"]); self.assertFalse(out["executed"])
        self.assertEqual(out["version"], "3.8.4-1")
        self.assertIn("perl", out["summary"])

    def test_tool_schema_offers_preview_only(self):
        from yaver_linux.agent.app_install import AppInstallService
        from yaver_linux.agent.registry import CapabilityRegistry
        reg = CapabilityRegistry()
        AppInstallService().register_capabilities(reg)
        props = reg.get("packages.prepare_install").input_schema["properties"]
        self.assertEqual(props["preview_only"]["type"], "boolean")


if __name__ == "__main__":
    unittest.main()
