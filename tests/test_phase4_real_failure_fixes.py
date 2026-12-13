"""Targeted regression tests for the 7 real-user Phase 4 failures (A–G)."""
from __future__ import annotations

import io
import socket
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image

from yaver_linux.actions.screen_language import vision_intent
from yaver_linux.actions.portal import PipeWireFrameReadError
from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES, build_dynamic_tools, resolve_live_screen_share_request
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.desktop_control import DesktopControlService
from yaver_linux.agent.documents import ArchiveAndDocumentService, _markdown_to_simple_html
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.portal_input import WaylandPortalInputController
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.service import AgentService
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.security import Mode, PolicyError
from yaver_linux import system_info


def _png_bytes(rgb: tuple[int, int, int], size: tuple[int, int] = (80, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="PNG")
    return buf.getvalue()


class FailureAVisualUnderstandingTests(unittest.TestCase):
    def test_vision_intent_detects_display_and_scroll_change_followups(self):
        self.assertIsNotNone(vision_intent("Ekranımda ne gösteriyor şu anda?", sharing=True))
        self.assertIsNotNone(vision_intent("Kaydırınca ekran değişti mi?", sharing=True))
        self.assertIsNotNone(vision_intent("Alttaki videolar geldi mi, şimdi ekranda ne var?", sharing=True))
        self.assertIsNone(vision_intent("Ekran ayarlarını aç kaç Hz kullandığıma bak.", sharing=True))

    def test_capture_authorized_screen_retries_once_and_tracks_pixel_delta(self):
        frame1 = _png_bytes((10, 20, 30))
        frame2 = _png_bytes((220, 230, 240))
        calls = {"n": 0}

        def _capture(target=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("transient pipewire timeout")
            return frame1 if calls["n"] == 2 else frame2

        portal_session = SimpleNamespace(active=True, capture=_capture)
        portal_input = SimpleNamespace(_stream_size=(1920, 1080), _stream_position=(0, 0))
        adapter = DesktopBackendAdapter(portal_session=portal_session, portal_input=portal_input)
        with patch.object(adapter, "focused_window", return_value={"ok": True, "window": {"app_id": "brave-browser", "title": "YouTube", "bounds": {"x": 0, "y": 0, "width": 1920, "height": 1080}}}), \
             patch("yaver_linux.agent.desktop_backend.time.sleep", return_value=None):
            res1 = adapter.capture_authorized_screen()
            self.assertTrue(res1["ok"])
            self.assertEqual(calls["n"], 2)
            self.assertEqual(res1["screen_logical_size"], [1920, 1080])
            self.assertIsNone(res1["mean_pixel_delta"])

            res2 = adapter.capture_authorized_screen()
            self.assertTrue(res2["ok"])
            self.assertTrue(res2["frame_changed_vs_previous"])
            self.assertGreater(res2["mean_pixel_delta"], 50.0)
            self.assertNotEqual(res1["frame_signature"], res2["frame_signature"])

    def test_pipewire_read_error_uses_existing_share_recovery(self):
        frame = _png_bytes((10, 20, 30))
        portal = SimpleNamespace(
            active=True,
            locked=False,
            generation=7,
            capture=Mock(side_effect=PipeWireFrameReadError("PipeWire ekran karesi alınamadı.")),
            recover_stream=Mock(return_value=True),
            latest_frame=Mock(side_effect=[None, None, (8, 0, frame)]),
        )
        adapter = DesktopBackendAdapter(portal_session=portal)
        with patch.object(adapter, "focused_window", return_value={}), \
             patch.object(adapter, "_sleep_cancelable", return_value=True):
            result = adapter._acquire_authorized_raw_frame()
        portal.recover_stream.assert_called_once_with()
        portal.capture.assert_called_once_with(target=None)
        self.assertEqual(result["raw_bytes"], frame)
        self.assertEqual(result["generation"], 7)

    def test_permission_failure_is_never_retried_as_a_pipewire_read_error(self):
        portal = SimpleNamespace(active=True, capture=Mock(side_effect=PolicyError("Share revoked")),
                                 recover_stream=Mock())
        adapter = DesktopBackendAdapter(portal_session=portal)
        with patch.object(adapter, "focused_window", return_value={}), self.assertRaisesRegex(PolicyError, "revoked"):
            adapter._acquire_authorized_raw_frame()
        portal.recover_stream.assert_not_called()

    def test_active_screen_start_becomes_a_status_read_even_if_share_then_ends(self):
        portal = SimpleNamespace(active=True, pending=False, status="Portal durumu")
        start = Mock()
        adapter = DesktopBackendAdapter(portal_session=portal, screen_start=start)
        registry = CapabilityRegistry()
        adapter.register_capabilities(registry)
        agent = SimpleNamespace(desktop_backend=adapter, registry=registry)
        original = registry.get("desktop.screen_share_start")
        name, spec = resolve_live_screen_share_request(original.name, original, agent)
        self.assertEqual(name, "desktop.screen_share_status")
        self.assertTrue(spec.read_only)
        portal.active = False
        self.assertFalse(spec.handler({}, {}, None)["active"])
        start.assert_not_called()
        self.assertIs(resolve_live_screen_share_request(original.name, original, agent)[1], original)

    def test_window_only_mcp_reply_preserves_requested_screenshot(self):
        adapter = DesktopBackendAdapter()
        payload = {"window_context": {"app_id": "test", "bounds": {"width": 640}},
                   "accessibility_tree": [], "accessibility_tree_raw_count": 0,
                   "_image_data_url": "data:image/png;base64,fixture"}
        with patch.object(adapter, "_call_mcp_json", return_value=(True, payload)):
            state = adapter.get_app_state(pid=42, include_screenshot=True)
        self.assertTrue(state["accessibility_unavailable"])
        self.assertEqual(state["window_bounds"], {"width": 640})
        self.assertEqual(state["image_data_url"], payload["_image_data_url"])

    def test_window_only_mcp_reply_falls_back_to_native_accessibility(self):
        bridge = Mock()
        bridge.find_application.return_value = {"name": "Editor", "bus_name": "bus", "path": "/editor"}
        bridge.discover_for_app.return_value = [
            SimpleNamespace(role="entry", name="Title", text="Draft", bus_name="bus", path="/title")
        ]
        bridge.get_extents.return_value = {"x": 12, "y": 15, "width": 120, "height": 30}
        adapter = DesktopBackendAdapter(atspi_bridge=bridge)
        window = {"app_id": "Editor", "window_id": 42, "bounds": {"x": 30, "y": 50}}
        payload = {"window_context": window, "accessibility_tree_raw_count": 0}
        with patch.object(adapter, "_call_mcp_json", return_value=(True, payload)), \
             patch.object(adapter, "list_windows", return_value={"windows": [window]}):
            state = adapter.get_app_state(window_id=42)
        self.assertEqual(state["backend"], "native_atspi_kwin")
        self.assertEqual(state["controls"][0]["screen_center"], {"x": 102, "y": 80})

    def test_app_label_without_a_tree_is_resolved_to_the_unique_window(self):
        adapter = DesktopBackendAdapter()
        window = {"app_id": "Example-editor", "window_id": 42, "bounds": {"width": 640}}
        with patch.object(adapter, "_call_mcp_json", side_effect=[
            (True, {"accessibility_tree_raw_count": 0}),
            (True, {"window_context": window, "accessibility_tree_raw_count": 0}),
        ]) as call, patch.object(adapter, "list_windows", return_value={"windows": [window]}):
            state = adapter.get_app_state(app_name="Example")
        self.assertEqual(call.call_args.args[1]["window_id"], 42)
        self.assertTrue(state["accessibility_unavailable"])

    def test_native_fallback_scopes_accessibility_to_the_requested_window(self):
        bridge = Mock()
        app = {"name": "Editor", "bus_name": "bus", "path": "/app"}
        target_root = dict(app, path="/target")
        bridge.find_application.return_value = app
        bridge.find_toplevel.return_value = target_root
        bridge.discover_for_app.return_value = []
        adapter = DesktopBackendAdapter(atspi_bridge=bridge)
        target = {"app_id": "Editor", "window_id": 42, "title": "Target tab"}
        other = {"app_id": "Editor", "window_id": 43, "title": "Other tab"}
        payload = {"window_context": target, "accessibility_tree_raw_count": 0}
        with patch.object(adapter, "_call_mcp_json", return_value=(True, payload)), \
             patch.object(adapter, "list_windows", return_value={"windows": [target, other]}):
            adapter.get_app_state(window_id=42)
        bridge.find_toplevel.assert_called_once_with(app, "Target tab", cancel_event=None)
        bridge.discover_for_app.assert_called_once_with(
            target_root, max_nodes=160, use_cache=False, cancel_event=None,
        )

    def test_accessibility_results_exclude_password_node_payloads(self):
        adapter = DesktopBackendAdapter()
        password = {"index": 1, "role": "password text", "text": "opaque-value"}
        title = {"index": 2, "role": "entry", "text": "Draft title"}
        with patch.object(adapter, "_call_mcp_json", side_effect=[
            (True, {"accessibility_tree": [password, title]}),
            (True, {"nodes": [password, title]}),
        ]):
            state = adapter.get_app_state()
            page = adapter.get_tree_page(snapshot_id="snapshot")
        self.assertEqual(state["state"]["accessibility_tree"], [title])
        self.assertEqual(page["page"]["nodes"], [title])


class FailureBPhysicalMouseControlTests(unittest.TestCase):
    def test_core_capabilities_expose_physical_input_and_diagnostics(self):
        for cap in (
            "desktop.focused_window",
            "desktop.activate_window",
            "desktop.get_app_state",
            "desktop.click",
            "desktop.scroll",
            "desktop.type_text",
            "desktop.press_key",
            "system.coredump_inspect",
            "system.privileged_hardware_info",
            "office.create_document",
            "office.export_pdf",
        ):
            self.assertIn(cap, CORE_TOP_LEVEL_CAPABILITIES)

    def test_portal_control_defaults_origin_when_kde_omits_source_type(self):
        from PySide6.QtCore import QObject
        svc = AgentService.__new__(AgentService)
        QObject.__init__(svc)
        portal_input = WaylandPortalInputController()
        svc._mode = Mode.ROOT
        svc.portal_input = portal_input
        svc.desktop_backend = SimpleNamespace(
            portal_session=SimpleNamespace(active=True, streams=[(42, {"size": (1920, 1080)})])
        )
        svc._on_portal_control_changed(True, "/org/freedesktop/portal/desktop/session/1", 3, object())
        self.assertTrue(portal_input.active)
        self.assertEqual(portal_input._stream_position, (0, 0))
        self.assertEqual(portal_input._stream_size, (1920, 1080))

    def test_native_atspi_kwin_fallback_returns_screen_center_coordinates(self):
        fake_elem = SimpleNamespace(bus_name=":1.50", path="/org/a11y/1", role="push button", name="2", text="")
        bridge = Mock()
        bridge.find_application.return_value = {"name": "kcalc", "bus_name": ":1.50", "path": "/root"}
        bridge.discover_for_app.return_value = [fake_elem]
        bridge.get_extents.return_value = {"x": 40, "y": 100, "width": 50, "height": 40}

        adapter = DesktopBackendAdapter(atspi_bridge=bridge)
        with patch.object(adapter, "_call_mcp_json", return_value=(True, {"accessibility_error": "GNOME accessibility is disabled"})), \
             patch.object(adapter, "list_windows", return_value={"ok": True, "windows": [{"app_id": "org.kde.kcalc", "wm_class": "kcalc", "bounds": {"x": 500, "y": 300, "width": 400, "height": 450}}]}):
            state = adapter.get_app_state(app_name="kcalc")
        self.assertTrue(state["ok"])
        self.assertEqual(state["backend"], "native_atspi_kwin")
        self.assertEqual(state["controls"][0]["screen_center"], {"x": 565, "y": 420})

    def test_portal_click_scales_image_coordinates_to_logical(self):
        portal_input = SimpleNamespace(_stream_size=(1920, 1080), _stream_position=(0, 0), active=True, _shared_session=True)
        adapter = DesktopBackendAdapter(portal_input=portal_input)
        adapter._last_capture_size = (960, 540)
        self.assertEqual(adapter._to_logical_xy(480, 270, "image"), (960, 540))
        self.assertEqual(adapter._to_logical_xy(480, 270, "logical"), (480, 270))
        portal_input._stream_position = (-1920, 120)
        self.assertEqual(adapter._to_logical_xy(-1450, 380, "global"), (470, 260))


class FailureCBrowserScrollingTests(unittest.TestCase):
    def test_portal_scroll_uses_realistic_ticks_and_visual_change_check(self):
        portal = Mock()
        portal.active = True
        portal._shared_session = True
        portal._stream_size = (1920, 1080)
        portal._stream_position = (0, 0)
        portal_session = SimpleNamespace(active=True)

        sig1 = [10] * 64
        sig2 = [220] * 64
        sigs = [
            (sig1, {"data_url": "data:image/png;base64,AAA", "width": 80, "height": 60}),
            (sig2, {"data_url": "data:image/png;base64,BBB", "width": 80, "height": 60}),
        ]
        adapter = DesktopBackendAdapter(portal_session=portal_session, portal_input=portal, input_allowed=lambda: True)
        win = {"app_id": "brave-browser", "wm_class": "brave-browser", "title": "YouTube - Brave", "bounds": {"x": 100, "y": 50, "width": 1400, "height": 900}}
        with patch.object(adapter, "_ensure_target_focused", return_value=win), \
             patch.object(adapter, "_guard_input_target", return_value=None), \
             patch.object(adapter, "focused_target", return_value=win), \
             patch.object(adapter, "validate_coordinates_fresh", return_value=(True, "")), \
             patch.object(adapter, "_quick_screen_sig", side_effect=sigs), \
             patch("yaver_linux.agent.desktop_backend.time.sleep", return_value=None):
            res = adapter.portal_scroll(direction="down", pages=2, app_id="brave", capture_after=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertTrue(res["screen_changed"])
        self.assertGreaterEqual(res["ticks_sent"], 20)
        self.assertEqual(res["image_data_url"], "data:image/png;base64,BBB")
        # Pointer positioned at content center (100 + 700, 50 + 495)
        portal.move_pointer_absolute.assert_called_once_with(800, 545, target_app="brave")
        portal.scroll_pointer.assert_called_once()
        scroll_args, scroll_kwargs = portal.scroll_pointer.call_args
        self.assertGreaterEqual(scroll_args[0], 20)
        self.assertEqual(scroll_kwargs.get("axis"), 0)
        self.assertEqual(scroll_kwargs.get("target_app"), "brave")


class FailureDHardwareAndPdfTests(unittest.TestCase):
    def test_vulkaninfo_gpu_model_reconciliation_without_hardcoding(self):
        fake_vk = """
Devices:
========
GPU0:
        vendorID           = 0x1002
        deviceID           = 0x7590
        deviceType         = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
        deviceName         = AMD Radeon RX 9060 XT (RADV GFX1200)
        driverName         = radv
        driverInfo         = Mesa 26.3.1-cachyos1.3
"""
        with patch.object(system_info, "_run_readonly_cmd", return_value=(True, fake_vk)):
            ids = system_info._collect_gpu_renderer_identities()
        self.assertEqual(len(ids), 1)
        self.assertEqual(ids[0]["exact_model"], "AMD Radeon RX 9060 XT")
        self.assertEqual(ids[0]["vendor_id"], "0x1002")
        self.assertEqual(ids[0]["device_id"], "0x7590")

    def test_markdown_to_html_deduplicates_title_and_renders_tables(self):
        md = (
            "# Bilgisayar Özellikleri\n\n"
            "## Donanım Özeti\n\n"
            "| Bileşen | Değer |\n"
            "| --- | --- |\n"
            "| **GPU** | `AMD Radeon RX 9060 XT` |\n"
            "| Kaynak | [Mesa](https://mesa3d.org/) |\n"
        )
        rendered = _markdown_to_simple_html("Bilgisayar Özellikleri", md)
        self.assertEqual(rendered.count("<h1>"), 1)
        self.assertIn("<table ", rendered)
        self.assertIn("<strong>GPU</strong>", rendered)
        self.assertIn("<code>AMD Radeon RX 9060 XT</code>", rendered)
        self.assertIn('<a href="https://mesa3d.org/">Mesa</a>', rendered)


class FailureEDiagnosticsTests(unittest.TestCase):
    def test_query_journal_omits_no_full_and_uses_short_iso(self):
        svc = SystemOpsService()
        captured_argvs: list[list[str]] = []

        def _fake_run(argv, **kwargs):
            captured_argvs.append(list(argv))
            return {
                "exit_code": 0,
                "output": "2026-11-27T17:16:44+0300 host kernel: amdgpu 0000:03:00.0: [drm] *ERROR* Unsupported screen format RA24 little-endian (0x34324152)\n",
                "untrusted": SimpleNamespace(text="ok"),
            }

        with patch("yaver_linux.agent.system_ops.run_safe_argv", side_effect=_fake_run):
            res = svc.query_journal(scope="system", priority="err", since="2026-11-27 17:15:00")
        self.assertTrue(res["ok"])
        self.assertNotIn("--no-full", captured_argvs[0])
        self.assertIn("-o", captured_argvs[0])
        self.assertIn("short-iso", captured_argvs[0])
        self.assertIn("Unsupported screen format RA24", res["lines"][0])

    def test_inspect_coredumps_attributes_exe_unit_and_redacts_secrets(self):
        svc = SystemOpsService()
        list_out = "Fri 2026-11-27 00:09:49 +03 6002 1000 1000 SIGABRT present /usr/bin/python3.14 25M\n"
        info_out = (
            "           PID: 6002 (python)\n"
            "           UID: 1000\n"
            "        Signal: 6 (ABRT)\n"
            "     Timestamp: Fri 2026-11-27 00:09:49 +03\n"
            "  Command Line: .venv/bin/python -c ok\n"
            "    Executable: /usr/bin/python3.14\n"
            "     User Unit: app-org.kde.konsole-3094.scope\n"
            "       Storage: /var/lib/systemd/coredump/core.zst\n"
            "                Stack trace of thread 6002:\n"
            "                #0  0x00007f abort (libc.so.6)\n"
            "                #1  0x00007f PySide::destroyQCoreApplication (libpyside6.so)\n"
        )

        def _fake_run(argv, **kwargs):
            if "list" in argv:
                return {"exit_code": 0, "output": list_out}
            return {"exit_code": 0, "output": info_out}

        with patch("yaver_linux.agent.system_ops.run_safe_argv", side_effect=_fake_run):
            res = svc.inspect_coredumps(since="7 days ago", limit=3)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["inspected"]), 1)
        self.assertEqual(res["inspected"][0]["user_unit"], "app-org.kde.konsole-3094.scope")
        self.assertIn("PySide::destroyQCoreApplication", res["inspected"][0]["top_frames"][1])


class FailureFBrowserAndOfficeTests(unittest.TestCase):
    def test_open_url_allows_youtube_search_without_robots_block_and_blocks_private_ip(self):
        desktop = DesktopControlService()
        # Private IP DNS resolution MUST still be blocked (SSRF protection)
        with patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.10", 443))]):
            with self.assertRaises(PolicyError):
                desktop.open_url("https://internal.example.test/results?q=test")

        # Public YouTube search URL MUST NOT be blocked by crawler robots.txt!
        fake_proc = Mock()
        fake_proc.wait.return_value = 0
        with patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("142.250.187.174", 443))]), \
             patch.object(desktop, "_file_handler_command", return_value=({"id": "brave-browser.desktop", "program": "/usr/bin/brave", "name": "Brave"}, ["/usr/bin/brave", "https://www.youtube.com/results?search_query=cachyos"])), \
             patch.object(desktop, "_has_window_backend", return_value=True), \
             patch.object(desktop, "_snapshot_all_window_keys", return_value=set()), \
             patch.object(desktop, "_matching_windows", return_value=[{"app_id": "brave-browser", "pid": 1234, "title": "cachyos - YouTube - Brave"}]), \
             patch("subprocess.Popen", return_value=fake_proc):
            res = desktop.open_url("https://www.youtube.com/results?search_query=cachyos", browser="brave")
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertIn("YouTube", res["window_title"])

    def test_kwin_matching_windows_matches_onlyoffice_startup_wm_class(self):
        backend = Mock()
        backend.list_windows.return_value = {
            "ok": True,
            "windows": [{"app_id": "DesktopEditors", "wm_class": "ONLYOFFICE", "pid": 9999, "title": "ONLYOFFICE Desktop Editors", "focused": True}],
        }
        desktop = DesktopControlService(desktop_backend=backend)
        with patch.object(desktop, "_running_processes_for", return_value=[]):
            matches = desktop._kwin_matching_windows(
                "onlyoffice-desktopeditors.desktop",
                "/usr/bin/onlyoffice-desktopeditors",
                startup_wm_class="ONLYOFFICE",
                app_name="ONLYOFFICE Desktop Editors",
            )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["pid"], 9999)

    def test_ods_spreadsheet_supports_clickable_links_and_passes_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            svc = ArchiveAndDocumentService(FileOperationService(root))
            res = svc.create_spreadsheet(
                "videolar.ods",
                ["Başlık", "Kanal", "İzlenme", "Bağlantı"],
                [["CachyOS Kurulumu", "Linux TR", 12500, "https://www.youtube.com/watch?v=abc123"]],
            )
            self.assertTrue(res["verified"])
            with zipfile.ZipFile(root / "videolar.ods") as zf:
                xml_txt = zf.read("content.xml").decode("utf-8")
            self.assertIn("xlink:href=\"https://www.youtube.com/watch?v=abc123\"", xml_txt)
            self.assertIn("style:column-width=", xml_txt)


class FailureGPrivilegedHardwareInfoTests(unittest.TestCase):
    def test_privileged_hardware_info_is_hidden_in_advice_and_strips_serials(self):
        registry = CapabilityRegistry()
        ops = SystemOpsService()
        ops.register_capabilities(registry)

        _, advice_lookup = build_dynamic_tools(registry, mode=Mode.ADVICE)
        _, root_lookup = build_dynamic_tools(registry, mode=Mode.ROOT)
        self.assertNotIn("system_privileged_hardware_info", advice_lookup)
        self.assertIn("system_privileged_hardware_info", root_lookup)

        fake_dmi = """
Physical Memory Array
\tMaximum Capacity: 128 GB
\tNumber Of Devices: 2

Memory Device
\tTotal Width: 64 bits
\tSize: 16 GB
\tForm Factor: DIMM
\tLocator: DIMM_A1
\tType: DDR5
\tSpeed: 4800 MT/s
\tManufacturer: ADATA Technology
\tSerial Number: SECRET-SERIAL-999999
\tAsset Tag: ASSET-PRIVATE-123
\tPart Number: AX5U6000C3016G-SLABBK
\tConfigured Memory Speed: 6000 MT/s
\tConfigured Voltage: 1.35 V

Memory Device
\tSize: No Module Installed
\tLocator: DIMM_B1
"""
        class _FakePopen:
            def __init__(self, rc, out, err):
                self.returncode = rc
                self._out = out
                self._err = err
            def poll(self):
                return self.returncode
            def communicate(self, timeout=None):
                return self._out, self._err
            def terminate(self):
                pass
            def kill(self):
                pass
            def wait(self, timeout=None):
                return self.returncode

        with patch("subprocess.Popen", return_value=_FakePopen(0, fake_dmi, "")):
            res = ops.inspect_privileged_hardware_info("ram_dmi")
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertEqual(len(res["installed_modules"]), 1)
        self.assertEqual(res["installed_modules"][0]["Part Number"], "AX5U6000C3016G-SLABBK")
        self.assertNotIn("SECRET-SERIAL-999999", str(res))
        self.assertNotIn("ASSET-PRIVATE-123", str(res))

        # Cancelled Polkit dialog reports honest denial
        with patch("subprocess.Popen", return_value=_FakePopen(126, "", "dismissed")):
            denied = ops.inspect_privileged_hardware_info("ram_dmi")
        self.assertFalse(denied["ok"])
        self.assertTrue(denied["authorization_denied"])


if __name__ == "__main__":
    unittest.main()
