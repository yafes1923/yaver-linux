"""Focused regression tests for Phase 4 browser uploads/forms, batch settings, idle hibernation & resource caps."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from yaver_linux.agent.browser import BrowserAutomationService
from yaver_linux.agent.codex_runtime import (
    CORE_TOP_LEVEL_CAPABILITIES,
    build_base_instructions,
    build_developer_instructions,
)
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.agent.runtime import RuntimeTurnRequest
from yaver_linux.agent.service import AgentService
from yaver_linux.controller import Controller
from yaver_linux.security import Mode


class Phase4BrowserUploadAndFormsTests(unittest.TestCase):
    def test_browser_select_checkbox_screenshot_save_and_upload_verification(self):
        uploaded: dict[str, bytes] = {}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                if self.path == "/challenge":
                    self.send_response(403)
                    self.send_header("cf-mitigated", "challenge")
                    self.end_headers()
                    self.wfile.write(b"<html><title>Checking connection</title></html>")
                    return
                if self.path == "/done":
                    done_html = b"<!doctype html><html><head><title>Done</title></head><body><h1>PUBLISHED_OK</h1></body></html>"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(done_html)))
                    self.end_headers()
                    self.wfile.write(done_html)
                    return
                html = (
                    "<!doctype html><html><head><title>Test Form</title></head><body>"
                    "<form id='f' method='post' action='/submit' enctype='multipart/form-data'>"
                    "<label for='cat'>Kategori</label>"
                    "<select id='cat' name='cat'><option value=''>Seç</option>"
                    "<option value='kde'>KDE Wayland</option><option value='hw'>Donanım</option></select>"
                    "<input id='title' name='title' type='text'>"
                    "<input id='rules' name='rules' type='checkbox'>"
                    "<input id='att' name='att' type='file' accept='image/png'>"
                    "<button id='btn' type='submit'>Onayla</button>"
                    "<div id='out'></div></form></body></html>"
                ).encode("utf-8")
                html = html.replace(
                    b"</body>",
                    b"<div id='preview'><img src='/valid.svg' width='20' height='20'>"
                    b"<img src='/broken.svg' width='20' height='20'></div>"
                    b"<div id='editor' contenteditable='true'><img src='/valid.svg'></div></body>",
                )
                if self.path == "/valid.svg":
                    self.send_response(200)
                    self.send_header("Content-Type", "image/svg+xml")
                    self.end_headers()
                    self.wfile.write(b"<svg xmlns='http://www.w3.org/2000/svg' width='20' height='20'/>")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or "0")
                uploaded["body"] = self.rfile.read(n)
                self.send_response(303)
                self.send_header("Location", "/done")
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory(prefix="jarvis-br-up-") as td:
                ws = Path(td)
                br = BrowserAutomationService(allow_local_test=True, idle_timeout_s=15.0, workspace_root=ws)
                try:
                    nav = br.navigate(f"http://127.0.0.1:{port}/", allow_local_test=True)
                    self.assertTrue(nav["ok"], nav)
                    self.assertTrue(br.wait_for(selector="#preview")["ok"])
                    preview = br.verify_preview_images("#preview", 2)
                    self.assertEqual(preview["loaded_indexes"], [1])
                    self.assertEqual(preview["unverified_indexes"], [2])
                    self.assertFalse(preview["verified"])
                    self.assertFalse(br.verify_preview_images("#editor", 1)["preview_visible"])

                    # discover_elements returns valid selectors and <select> options
                    disc = br.discover_elements()
                    self.assertTrue(disc["ok"])
                    cat_el = next((e for e in disc["elements"] if e.get("id") == "cat"), None)
                    self.assertIsNotNone(cat_el)
                    self.assertTrue(any(o.get("value") == "kde" for o in cat_el.get("options", [])))

                    # fill_input handles <select> by label AND checkbox cleanly
                    sel = br.fill_input("#cat", "KDE Wayland")
                    self.assertTrue(sel["ok"] and sel["verified"], sel)
                    self.assertEqual(sel["value"], "kde")

                    chk = br.fill_input("#rules", "true")
                    self.assertTrue(chk["ok"] and chk["verified"], chk)
                    self.assertEqual(chk["value"], "true")

                    # screenshot saves PNG to workspace
                    shot = br.screenshot(save_path="shot.png")
                    self.assertTrue(shot["ok"] and shot["verified"], shot)
                    self.assertTrue((ws / "shot.png").is_file())

                    # upload_file attaches workspace PNG and verifies DOM el.files
                    up = br.upload_file("#att", "shot.png")
                    self.assertTrue(up["ok"] and up["verified"], up)
                    self.assertEqual(up["file_name"], "shot.png")

                    # upload_file blocks outside-workspace / credential paths
                    denied = br.upload_file("#att", "/etc/passwd")
                    self.assertFalse(denied["ok"])
                    self.assertIn("Hassas", denied["error"])

                    # click_element submits real multipart POST through PinnedForwardProxy and verifies 303 redirect!
                    clk = br.click_element("#btn")
                    self.assertTrue(clk["ok"] and clk["verified"], clk)
                    self.assertIn("PUBLISHED_OK", clk.get("text_preview", ""))
                    self.assertIn(b"\x89PNG\r\n\x1a\n", uploaded.get("body", b""))
                    challenge = br.navigate(f"http://127.0.0.1:{port}/challenge", allow_local_test=True)
                    self.assertFalse(challenge["ok"])
                    self.assertTrue(challenge["blocked_by_captcha"])
                finally:
                    br.close()
        finally:
            srv.shutdown()


class Phase4TokenAndResourceOptimizationTests(unittest.TestCase):
    def test_batch_settings_update_and_compact_prompt_budget(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-tok-opt-") as td:
            p = Path(td)
            ctrl = Controller(p, auto_connect=False, memory_directory=p / "personal")
            try:
                svc = ctrl._agent
                # Batch update two settings in ONE call
                res = svc._yaver_update_setting_tool({
                    "updates": [
                        {"setting": "theme", "value": "classic_blue"},
                        {"setting": "text_response_length", "value": "short"},
                    ]
                })
                self.assertTrue(res["ok"] and res["verified"], res)
                self.assertEqual(ctrl.preferences.values["theme"], "classic_blue")
                self.assertEqual(ctrl.preferences.values["textResponseLength"], "short")

                # Compact prompt & MCP tool budget stays substantially below historical 60,797 chars
                mcp = YaverCoreMcpServer(svc)
                mcp._mode = Mode.ROOT
                import json
                tools, _ = mcp._build_mcp_tools()
                req = RuntimeTurnRequest(
                    conversation_id="c1", turn_id="t1", user_text="test",
                    mode=Mode.ROOT, workspace_root=str(p),
                )
                total_chars = len(json.dumps(tools, ensure_ascii=False)) + len(build_base_instructions()) + len(build_developer_instructions(req))
                self.assertLess(total_chars, 36000)
                self.assertIn("browser.upload_file", CORE_TOP_LEVEL_CAPABILITIES)
            finally:
                ctrl.close()

    def test_idle_provider_hibernation_preserves_models_and_badge(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-hib-") as td:
            p = Path(td)
            ctrl = Controller(p, auto_connect=True, memory_directory=p / "personal")
            try:
                ctrl._chat_provider = "antigravity_acp"
                ctrl._authenticated = True
                ctrl._models = [{"id": "gemini-4-hydrogen-medium", "name": "Gemini 4 Hydrogen (Medium)", "default": True}]
                ctrl._model = "gemini-4-hydrogen-medium"
                ctrl._provider_deferred = False

                with patch.object(ctrl.acp_provider, "close") as mock_close:
                    ctrl._hibernate_idle_provider()
                    mock_close.assert_called_once()

                self.assertTrue(ctrl._provider_deferred)
                self.assertEqual(ctrl._hibernated_provider, "antigravity_acp")
                self.assertEqual(ctrl._model, "gemini-4-hydrogen-medium")
                self.assertEqual(len(ctrl._models), 1)
                self.assertIn("uykuda", ctrl.providerBadgeText.casefold())
            finally:
                ctrl.close()

    def test_ephemeral_codex_login_is_not_put_to_sleep(self):
        """2026-12-13 live: sleeping an isolated-profile Codex app-server dropped the fresh in-memory login."""
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])  # a timer cannot run without an event loop
        self.addCleanup(lambda: app)
        with tempfile.TemporaryDirectory(prefix="jarvis-hib-") as td:
            p = Path(td)
            ctrl = Controller(p, auto_connect=True, memory_directory=p / "personal")
            try:
                ctrl._chat_provider = "codex"
                ctrl._authenticated = True
                ctrl._provider_deferred = False
                ctrl.session.provider.secret_socket = None
                ctrl._arm_provider_idle_hibernate()
                self.assertFalse(ctrl._provider_idle_timer.isActive())
                ctrl.session.provider.secret_socket = p / "secret.sock"
                ctrl._arm_provider_idle_hibernate()
                self.assertTrue(ctrl._provider_idle_timer.isActive())
            finally:
                ctrl.close()

    def test_idle_hibernation_keeps_a_pending_screen_offer(self):
        # Real Gemini GUI run (2026-12-05): Yaver offered the KDE screen dialog ("evet yazabilirsin"),
        # the idle provider hibernated a minute later, its disconnect ran stopScreenShare() and the
        # offer vanished, so "evet" went to the model instead of opening the dialog.
        with tempfile.TemporaryDirectory(prefix="jarvis-hib-offer-") as td:
            p = Path(td)
            ctrl = Controller(p, auto_connect=True, memory_directory=p / "personal")
            try:
                ctrl._chat_provider = "antigravity_acp"
                ctrl._authenticated = True
                ctrl._provider_deferred = False
                ctrl._pending_vision_offer = {"query": "Kate'i aç", "conversation_id": ctrl._conversation_id,
                                              "voice": False, "created": 0.0}
                with patch.object(ctrl.acp_provider, "close") as mock_close:
                    ctrl._hibernate_idle_provider()
                    mock_close.assert_not_called()   # waits for the owner's answer instead
                self.assertTrue(ctrl.visionOfferPending)
                # Even if the provider does go to sleep (deferred), its disconnect is not a lost connection.
                ctrl._provider_deferred = True
                ctrl._authenticated_changed(False)
                self.assertTrue(ctrl.visionOfferPending)
            finally:
                ctrl.close()

    def test_audio_device_worker_uses_qcoreapplication_and_wake_stt_caps_threads(self):
        src = Path("src/yaver_linux/audio/device_worker.py").read_text(encoding="utf-8")
        self.assertIn("QCoreApplication", src)
        self.assertNotIn("QGuiApplication", src)

        from yaver_linux.audio.providers import FasterWhisperSTT
        stt = FasterWhisperSTT()
        captured_threads = []

        class _FakeModel:
            supported_languages = ["tr", "en"]
            def transcribe(self, *a, **kw):
                captured_threads.append(kw.get("beam_size"))
                return [], MagicMock(language="tr")

        with patch("yaver_linux.audio.providers.stt_files", return_value=Path("/tmp/fake")), \
             patch("faster_whisper.WhisperModel", side_effect=lambda *a, **kw: (captured_threads.append(kw.get("cpu_threads")), _FakeModel())[1]):
            stt.transcribe(b"\x00\x10" * 1600, "/tmp/fake", hints=False, wake=True)
        # cpu_threads <= 2 and bounded beam_size (3 on biased wake pass 1 for Turkish accuracy)
        self.assertLessEqual(captured_threads[0], 2)
        self.assertLessEqual(captured_threads[1], 3)

    def test_recovered_tool_retry_does_not_trigger_false_failure_banner(self):
        from yaver_linux.agent.runtime import RuntimeToolRecord
        with tempfile.TemporaryDirectory(prefix="jarvis-rec-") as td:
            p = Path(td)
            ctrl = Controller(p, auto_connect=False, memory_directory=p / "personal")
            try:
                fake_rt = MagicMock()
                fake_rt.turn_records = [
                    RuntimeToolRecord(
                        call_id="c1", tool_name="system_verify_python_script", namespace="system",
                        capability="system.verify_python_script",
                        arguments_digest="dig1", ok=False, verified=None, denied=False,
                        summary_tr="İlk doğrulama parametresi eksik", elapsed_ms=1,
                    ),
                    RuntimeToolRecord(
                        call_id="c2", tool_name="system_verify_python_script", namespace="system",
                        capability="system.verify_python_script",
                        arguments_digest="dig1", ok=True, verified=True, denied=False,
                        summary_tr="Çıkış kodu 0 doğrulandı", elapsed_ms=12,
                    ),
                ]
                fake_rt.turn_sources = []
                fake_rt.turn_images = []
                fake_rt.turn_files = []
                fake_rt.turn_verified_actions = []
                fake_rt.turn_active_target = {}
                fake_rt.pending_approvals = []
                fake_rt.completion_audit.return_value = {"complete_cleanly": True}
                ctrl._runtime = fake_rt
                ctrl._messages = [
                    {"role": "user", "text": "test", "status": ""},
                    {"role": "assistant", "text": "Düzeltildi ve doğrulandı.", "status": ""},
                ]
                ctrl._assistant_index = 1
                ctrl._busy = True
                ctrl._turn_id = "t1"
                ctrl._native_turn_id = "t1"
                ctrl._completed("completed")
                self.assertEqual(ctrl._messages[1]["status"], "")
                self.assertNotIn("En az bir işlemin sonucu doğrulanamadı", ctrl._messages[1]["text"])
            finally:
                ctrl.close()


if __name__ == "__main__":
    unittest.main()
