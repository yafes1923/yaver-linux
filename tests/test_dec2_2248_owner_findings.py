"""Focused regression tests for Dec 2 (22:48-23:09 TRT) owner findings (Phase 4)."""
from __future__ import annotations

import math
import os
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from yaver_linux.agent.codex_runtime import build_base_instructions, classify_tool_error
from yaver_linux.agent.portal_input import WaylandPortalInputController
from yaver_linux.agent.runtime import RuntimeToolRecord
from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
from yaver_linux.audio.providers import FasterWhisperSTT, _collapse_repeated_segments
from yaver_linux.audio.vad import VoiceDetector
from yaver_linux.controller import Controller
from yaver_linux.intents import requested_sources
from yaver_linux.presentation import message_html
from yaver_linux.safety_constitution import is_actual_secret_payload
from yaver_linux.security import PolicyError

_APP = QApplication.instance() or QApplication([])


def _sine_pcm(amp: float, duration_ms: int = 320, freq: float = 240.0, rate: int = 16000) -> bytes:
    n = int(rate * duration_ms / 1000)
    samples = [int(max(-32767, min(32767, amp * 32767.0 * math.sin(2.0 * math.pi * freq * i / rate)))) for i in range(n)]
    return struct.pack(f"<{n}h", *samples)


class Dec2OwnerFindingsTests(unittest.TestCase):
    def test_1_links_rendering_and_preservation_across_turns(self):
        # Explicitly requested links (including "linkini at") are recognized
        self.assertTrue(requested_sources("profili listele linkini at ben tek tıkla gireyim"))
        self.assertTrue(requested_sources("ürün fiyatlarını ve linklerini paylaş"))
        self.assertFalse(requested_sources("Bugün Türkiye'de neler oldu anlat"))

        # Clickable Markdown links and raw URLs render when show_sources=True, even with extra URLs
        md = "İncele: [Proton Mail](https://proton.me/mail) ve https://mail.google.com"
        html_shown = message_html(md, show_sources=True, source_items=[{"url": "https://other.example.org"}])
        self.assertIn('href="https://proton.me/mail"', html_shown)
        self.assertIn('href="https://mail.google.com/"', html_shown)
        # Unsafe schemes remain blocked
        self.assertNotIn("href=", message_html("[x](javascript:alert(1))", show_sources=True))

        # Controller keeps explicit links visible on non-news turns and preserves them on next turn,
        # while keeping news sources hidden by default unless explicitly requested
        with tempfile.TemporaryDirectory(prefix="jarvis-links-") as td:
            p = Path(td)
            ctrl = Controller(p, auto_connect=False, memory_directory=p / "personal")
            try:
                fake_rt = MagicMock()
                fake_rt.pending_approvals = []
                fake_rt.turn_sources = [{"url": "https://proton.me/mail", "title": "Proton", "published": ""}]
                fake_rt.turn_images = []
                fake_rt.turn_files = []
                fake_rt.turn_records = []
                fake_rt.turn_verified_actions = []
                fake_rt.completion_audit.return_value = {"complete_cleanly": True}
                ctrl._runtime = fake_rt
                ctrl._busy = True
                ctrl._turn_id = "t1"
                ctrl._native_turn_id = "t1"
                ctrl._turn_query = "Proton Mail resmi linkini at"
                ctrl._messages.append({
                    "role": "assistant",
                    "text": "Resmi sayfa: [Proton Mail](https://proton.me/mail)",
                    "sources": [],
                    "showSources": False,
                })
                ctrl._assistant_index = len(ctrl._messages) - 1
                ctrl._completed("completed")
                self.assertTrue(ctrl._messages[-1]["showSources"])
                self.assertTrue(ctrl._messages[-1].get("explicitLinks"))
            finally:
                ctrl.close()

    def test_2_autonomous_browser_desktop_fallback_on_web_or_playwright_failure(self):
        err_browser = classify_tool_error("browser.navigate", "403 Cloudflare erişim engellendi")
        self.assertIn("desktop.open_url", err_browser["safe_alternatives"])
        self.assertIn("desktop.capture_screen", err_browser["safe_alternatives"])

        err_web = classify_tool_error("web.search", "sonuç bulunamadı")
        self.assertIn("desktop.open_url", err_web["safe_alternatives"])

        base = build_base_instructions()
        self.assertIn("otonom değerlendir", base)
        from yaver_linux.agent.domain_guides import guides_for
        self.assertIn("tamamlayıp tüm taslağı görsel olarak doğrula", guides_for("desktop.open_url", set()))

        # TurnStrategyMonitor clears earlier web.search failure once desktop browser fallback succeeds
        mon = TurnStrategyMonitor()
        mon.observe("web.search", {"ok": False, "error": "empty"}, read_only=True)
        self.assertFalse(mon.completion_audit()["complete_cleanly"])
        mon.observe("desktop.open_url", {"ok": True, "verified": True}, read_only=False)
        mon.observe("desktop.capture_screen", {"ok": True}, read_only=True)
        self.assertTrue(mon.completion_audit()["complete_cleanly"])

    def test_3_false_failure_reconciliation_preserves_honest_unverified_failure(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-recon-") as td:
            p = Path(td)
            ctrl = Controller(p, auto_connect=False, memory_directory=p / "personal")
            try:
                fake_rt = MagicMock()
                fake_rt.pending_approvals = []
                fake_rt.turn_sources = []
                fake_rt.turn_images = []
                fake_rt.turn_files = []
                fake_rt.turn_verified_actions = []
                fake_rt.completion_audit.return_value = {"complete_cleanly": True}
                ctrl._runtime = fake_rt

                # Case A: Intermediate click (ok=True, verified=False) followed by verified type_text + capture_screen
                # MUST reconcile to completed (NOT false failed!)
                fake_rt.turn_records = [
                    RuntimeToolRecord("c1", "desktop.click", "desktop_click", "mcp", ok=True, summary_tr="tıklandı", verified=False),
                    RuntimeToolRecord("c2", "desktop.press_key", "desktop_press_key", "mcp", ok=True, summary_tr="tuş", verified=False),
                    RuntimeToolRecord("c3", "desktop.type_text", "desktop_type_text", "mcp", ok=True, summary_tr="yazıldı", verified=True),
                    RuntimeToolRecord("c4", "desktop.capture_screen", "desktop_capture_screen", "mcp", ok=True, summary_tr="ekran", verified=True),
                ]
                ctrl._busy = True
                ctrl._turn_id = "t_ok"
                ctrl._native_turn_id = "t_ok"
                ctrl._turn_query = "Taslağı düzenle"
                ctrl._messages.append({"role": "assistant", "text": "Taslak düzenlendi.", "sources": [], "showSources": False})
                ctrl._assistant_index = len(ctrl._messages) - 1
                ctrl._completed("completed")
                self.assertNotIn("doğrulanamadı", ctrl._messages[-1]["text"])
                self.assertEqual(ctrl._messages[-1].get("status", ""), "")

                # Case B: Final unverified mutation with NO subsequent verification MUST remain failed!
                fake_rt.turn_records = [
                    RuntimeToolRecord("c5", "files.write_text", "files_write_text", "mcp", ok=True, summary_tr="yazma", verified=False),
                ]
                ctrl._busy = True
                ctrl._turn_id = "t_fail"
                ctrl._native_turn_id = "t_fail"
                ctrl._turn_query = "Dosya yaz"
                ctrl._messages.append({"role": "assistant", "text": "Dosya yazıldı.", "sources": [], "showSources": False})
                ctrl._assistant_index = len(ctrl._messages) - 1
                ctrl._completed("completed")
                self.assertIn("doğrulanamadı", ctrl._messages[-1]["text"])

                def run(records, key):
                    fake_rt.turn_records = records
                    ctrl._busy = True
                    ctrl._turn_id = ctrl._native_turn_id = key
                    ctrl._turn_query = "Dosyayı fareyle klasöre taşı"
                    ctrl._messages.append({"role": "assistant", "text": "Taşındı.", "sources": [], "showSources": False})
                    ctrl._assistant_index = len(ctrl._messages) - 1
                    ctrl._completed("completed")
                    return ctrl._messages[-1]["text"]

                R = RuntimeToolRecord
                # Case C (real 2026-12-05 Dolphin trace): a refused open_path and an unsupported key were
                # replaced by another route; drag was followed by fresh visual evidence.
                text = run([
                    R("d1", "desktop.open_path", "desktop_open_path", "mcp", ok=False, summary_tr="izin dışı yol"),
                    R("d2", "desktop.launch_app", "desktop_launch_app", "mcp", ok=True, summary_tr="açıldı", verified=True),
                    R("d3", "desktop.press_key", "desktop_press_key", "mcp", ok=False, summary_tr="desteklenmeyen"),
                    R("d4", "desktop.type_text", "desktop_type_text", "mcp", ok=True, summary_tr="yazıldı", verified=False),
                    R("d5", "desktop.drag", "desktop_drag", "mcp", ok=True, summary_tr="sürüklendi", verified=False),
                    R("d6", "desktop.inspect_region", "desktop_inspect_region", "mcp", ok=True, summary_tr="bölge", verified=True),
                    R("d7", "desktop.click", "desktop_click", "mcp", ok=True, summary_tr="tık", verified=False),
                    R("d8", "desktop.inspect_region", "desktop_inspect_region", "mcp", ok=True, summary_tr="bölge", verified=True),
                ], "t_dolphin")
                self.assertNotIn("doğrulanamadı", text)

                # Case D: a drag with no later observation stays honestly unverified.
                self.assertIn("doğrulanamadı", run([
                    R("e1", "desktop.inspect_region", "desktop_inspect_region", "mcp", ok=True, summary_tr="bölge", verified=True),
                    R("e2", "desktop.drag", "desktop_drag", "mcp", ok=True, summary_tr="sürüklendi", verified=False),
                ], "t_drag"))

                # Case F (real 2026-12-05 scroll turn): scrolls whose own results carried the fresh frame
                # the model read the answer from are observed, not unverified.
                self.assertNotIn("doğrulanamadı", run([
                    R("s1", "desktop.activate_window", "desktop_activate_window", "mcp", ok=True, summary_tr="odak", verified=True),
                    *[R(f"s{i}", "desktop.scroll", "desktop_scroll", "mcp", ok=True, summary_tr="kaydırıldı",
                        verified=False, data={"fresh_image": True}) for i in range(2, 7)],
                ], "t_scroll"))

                # Case G (real 2026-12-05 Kate turn): a policy-refused open_path at the start, then the file
                # was opened another way, edited, saved and Kate closed; a fresh window list confirmed it.
                self.assertNotIn("doğrulanamadı", run([
                    R("k1", "desktop.open_path", "desktop_open_path", "mcp", ok=False, summary_tr="izin dışı yol"),
                    R("k2", "desktop.launch_app", "desktop_launch_app", "mcp", ok=True, summary_tr="açıldı", verified=True),
                    R("k3", "desktop.capture_screen", "desktop_capture_screen", "mcp", ok=True, summary_tr="ekran", verified=True),
                    R("k4", "desktop.type_text", "desktop_type_text", "mcp", ok=True, summary_tr="yazıldı", verified=True),
                    R("k5", "desktop.press_key", "desktop_press_key", "mcp", ok=True, summary_tr="ctrl+q", verified=False),
                    R("k6", "desktop.list_windows", "desktop_list_windows", "mcp", ok=True, summary_tr="pencereler", verified=True),
                ], "t_kate"))

                # Case H (real 2026-12-05 trash turn): the owner pressed "Reddet" on the approval card.
                # Nothing ran, so there is nothing to verify: no red failure, no "doğrulanamadı".
                denied = R("h1", "files.trash_batch", "files_trash_batch", "mcp_core", ok=False,
                           summary_tr="Kullanıcı bu işlemi reddetti; hiçbir değişiklik yapılmadı.", denied=True)
                fake_rt.turn_records = [denied]
                ctrl._busy = True
                ctrl._turn_id = ctrl._native_turn_id = "t_denied"
                ctrl._turn_query = "Dosyayı çöpe taşı"
                ctrl._messages.append({"role": "assistant", "text": "Reddettiğiniz için dosya taşınmadı.",
                                       "sources": [], "showSources": False})
                ctrl._assistant_index = len(ctrl._messages) - 1
                ctrl._completed("completed")
                self.assertNotIn("doğrulanamadı", ctrl._messages[-1]["text"])
                self.assertEqual(ctrl._messages[-1].get("status", ""), "")
                # A model that wrongly claims success after a denial still gets an honest neutral note.
                text = run([denied], "t_denied_claim")
                self.assertNotIn("doğrulanamadı", text)
                self.assertIn("çalıştırılmadı", text)
                # A denial does not hide a separate unverified side effect in the same turn.
                self.assertIn("doğrulanamadı", run([
                    denied,
                    R("h2", "files.write_text", "files_write_text", "mcp", ok=True, summary_tr="yazma", verified=False),
                ], "t_denied_mixed"))

                # Case E: a failed open with no later successful step and observation stays failed,
                # reported as not done (it failed) rather than as unverified.
                self.assertIn("yapılamadı", run([
                    R("f1", "desktop.capture_screen", "desktop_capture_screen", "mcp", ok=True, summary_tr="ekran", verified=True),
                    R("f2", "desktop.open_path", "desktop_open_path", "mcp", ok=False, summary_tr="izin dışı yol"),
                    R("f3", "desktop.capture_screen", "desktop_capture_screen", "mcp", ok=True, summary_tr="ekran", verified=True),
                ], "t_open"))
            finally:
                ctrl.close()

    @patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value="")
    def test_4_long_text_unicode_and_sensitive_data_classifier(self, _active_game):
        # Harmless educational text about passwords and encryption MUST be allowed
        edu = (
            "Proton Mail vs Gmail Güvenlik Rehberi\n\n"
            "Proton Mail varsayılan olarak uçtan uca şifreleme (end-to-end encryption) ve sıfır erişim şifrelemesi sunar. "
            "Her iki hizmette de güçlü parola seçimi ve iki adımlı kimlik doğrulama (2FA) önerilir.\n"
            "Türkçe karakter testi: ğüşöçı İĞÜŞÖÇ — uzun metin 200 karakter sınırını aşmadan eksiksiz yazılmalıdır! "
            + ("Ek paragraf bilgisi: gizlilik, şifreleme ve veri güvenliği karşılaştırması. " * 4)
        )
        self.assertGreater(len(edu), 400)
        self.assertFalse(is_actual_secret_payload(edu))

        # Genuine secrets MUST still be blocked
        self.assertTrue(is_actual_secret_payload("API anahtarım sk-liveSecretKey123456"))
        self.assertTrue(is_actual_secret_payload("password=MyRealPassword123!"))
        self.assertTrue(is_actual_secret_payload("parola: GizliSifre99"))
        self.assertTrue(is_actual_secret_payload("-----BEGIN OPENSSH PRIVATE KEY-----"))
        self.assertTrue(is_actual_secret_payload("Kart: 4532-1234-5678-9012"))

        # Portal execute_action delivers >400-char Unicode text without 200-char truncation!
        portal = WaylandPortalInputController()
        portal._active = True
        portal._session_handle = "/org/freedesktop/portal/desktop/session/u/s1"
        portal._bus = MagicMock()
        # Test clipboard-paste path
        with patch.object(portal, "_try_clipboard_paste", return_value=True):
            res = portal.execute_action("type_text", {"text": edu})
            self.assertTrue(res["ok"])
            self.assertEqual(res["chars"], len(edu))
            self.assertEqual(res["method"], "clipboard_paste")
        # Test keysym fallback path (still full length, NOT truncated at 200!)
        sent_syms: list[int] = []
        with patch.object(portal, "_try_clipboard_paste", return_value=False), \
             patch.object(portal, "send_keysym", side_effect=lambda sym, **kw: sent_syms.append(sym)), \
             patch("time.sleep"):
            res_ks = portal.execute_action("type_text", {"text": edu})
            self.assertTrue(res_ks["ok"])
            self.assertEqual(res_ks["chars"], len(edu))
            self.assertEqual(len(sent_syms), len(edu))
        # Genuine secret is still hard-blocked by PolicyError
        with self.assertRaises(PolicyError):
            portal.execute_action("type_text", {"text": "password=SuperSecret123!"})

    def test_6_voice_quiet_speech_dedup_subtitle_hallucinations_and_bargein(self):
        # 1. Quiet speech captured via Silero cooperation even below 0.018 energy threshold
        fake_silero = MagicMock()
        fake_silero.available = True
        fake_silero.feed_pcm.return_value = [(0.82, 0.006)]
        det = VoiceDetector(threshold=0.018, silence_ms=600, automatic=True, use_silero=False)
        det._silero = fake_silero
        quiet_pcm = _sine_pcm(0.008, duration_ms=300)
        det.feed(quiet_pcm)
        self.assertGreaterEqual(det.voiced, 10)
        # Switch silero off and feed silence -> finishes cleanly with captured audio
        fake_silero.feed_pcm.return_value = [(0.02, 0.0002)]
        utt = det.feed(b"\x00\x00" * (16000))  # 1s silence
        self.assertIsNotNone(utt)
        self.assertGreater(len(utt), 0)

        # 2. Desk/keyboard knock rejected when Silero confidently reports non-speech (prob < 0.15)
        fake_silero_knock = MagicMock()
        fake_silero_knock.available = True
        fake_silero_knock.feed_pcm.return_value = [(0.01, 0.032)]
        det_b = VoiceDetector(threshold=0.018, use_silero=False)
        det_b._silero = fake_silero_knock
        det_b.set_barge_in_monitoring(True)
        knock = _sine_pcm(0.04, duration_ms=200)
        triggered = det_b.feed_barge_in(knock, playback_rms=0.08, output_volume=1.0, aec_active=True)
        self.assertFalse(triggered)

        # 3. Repeated segment collapse & recurring subtitle hallucination filter
        self.assertEqual(_collapse_repeated_segments(["Aşağı in.", "Aşağı in."]), "Aşağı in.")
        self.assertEqual(_collapse_repeated_segments(["Merhaba Yaver. Merhaba Yaver."]), "Merhaba Yaver.")

        stt = FasterWhisperSTT()
        mock_model = MagicMock()
        stt.model = mock_model
        stt.loaded_path = "fake"
        # Quiet speech (RMS ~0.005) gets normalized and transcribed cleanly
        mock_model.transcribe.return_value = (
            [SimpleNamespace(text="Yaver ekrana bak.", no_speech_prob=0.10, avg_logprob=-0.35, compression_ratio=1.1)],
            SimpleNamespace(language="tr"),
        )
        with patch.object(stt, "load", return_value=mock_model):
            out = stt.transcribe(_sine_pcm(0.007, duration_ms=400), "fake", language="tr")
            self.assertEqual(out, "Yaver ekrana bak.")
            # Verify Whisper received lifted amplitude (quiet speech normalization)
            passed_audio = mock_model.transcribe.call_args.args[0]
            self.assertGreater(float(abs(passed_audio).max()), 0.02)

        # Recurring subtitle hallucination is filtered out cleanly
        mock_model.transcribe.return_value = (
            [SimpleNamespace(text="İzlediğiniz için teşekkür ederiz!", no_speech_prob=0.35, avg_logprob=-0.60, compression_ratio=1.2)],
            SimpleNamespace(language="tr"),
        )
        with patch.object(stt, "load", return_value=mock_model):
            hall = stt.transcribe(_sine_pcm(0.008, duration_ms=400), "fake", language="tr")
            self.assertEqual(hall, "")


if __name__ == "__main__":
    unittest.main()
