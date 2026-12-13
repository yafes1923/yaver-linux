"""Focused regression tests for December 1 owner findings (Items 1-5, 7-10)."""
from __future__ import annotations

import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from yaver_linux.agent.app_install import AppInstallService
from yaver_linux.agent.codex_runtime import model_tool_payload
from yaver_linux.agent.contracts import TrustBoundary, UntrustedContent, sanitize_external_output
from yaver_linux.agent.runtime import collect_runtime_sources
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.audio.providers import FasterWhisperSTT, _is_repetitive_hallucination
from yaver_linux.intents import network_intent
from yaver_linux.local_system import execute_local_query
from yaver_linux.memory_store import MemoryStore, remember_intent
from yaver_linux.network.news_outcome import resolve_news_sources
from yaver_linux.preferences import Preferences
from yaver_linux.presentation import _is_genuine_inline_code, message_html
from yaver_linux.rich_content import parse_rich_blocks


class Dec1OwnerFindingsTests(unittest.TestCase):
    # Item 1: ACP auto-connect migration for existing profiles & manualDisconnect respect
    def test_acp_autoconnect_migrates_legacy_profile_and_respects_manual_disconnect(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-pref-dec1-") as td:
            p = Path(td) / "preferences.json"
            # Legacy pre-Dec-1 profile had acpAutoConnect=False with no manual disconnect
            p.write_text(json.dumps({
                "chatProvider": "antigravity_acp",
                "acpAutoConnect": False,
                "manualDisconnect": {},
            }))
            prefs = Preferences(td)
            self.assertTrue(prefs.values["acpAutoConnect"])

            # Explicit manual disconnect MUST be respected
            p.write_text(json.dumps({
                "chatProvider": "antigravity_acp",
                "acpAutoConnect": False,
                "manualDisconnect": {"antigravity_acp": True},
            }))
            prefs2 = Preferences(td)
            self.assertFalse(prefs2.values["acpAutoConnect"])

    # Item 2: wakeWordShowWindow persisted preference
    def test_wake_word_show_window_default_and_persistence(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-wake-dec1-") as td:
            prefs = Preferences(td)
            self.assertTrue(prefs.values["wakeWordShowWindow"])
            prefs.set(wakeWordShowWindow=False)
            self.assertFalse(Preferences(td).values["wakeWordShowWindow"])

    # Item 3: System health cards, usage bars, temperature charts & restrained inline-code styling
    def test_system_health_returns_cards_charts_and_thermal_assessments(self):
        summary = execute_local_query("summary")
        blocks = parse_rich_blocks(summary)
        types = [b["type"] for b in blocks]
        self.assertIn("card", types)
        self.assertIn("chart", types)
        charts = [b for b in blocks if b["type"] == "chart"]
        self.assertTrue(any(c["chartType"] == "progress" for c in charts))
        self.assertTrue(any(c["chartType"] == "horizontal_bar" for c in charts))
        for tok in ("İşlemci (CPU)", "Ekran kartı (GPU)", "Bellek (RAM)", "Depolama", "Sıcaklık sensörleri", "Fanlar"):
            self.assertIn(tok, summary)

        temps = execute_local_query("temps")
        t_blocks = parse_rich_blocks(temps)
        self.assertTrue(any(b["type"] == "card" for b in t_blocks))
        self.assertTrue(any(b["type"] == "chart" and b["chartType"] == "horizontal_bar" for b in t_blocks))

    def test_inline_code_avoids_cyan_boxes_on_ordinary_numbers_and_terms(self):
        self.assertFalse(_is_genuine_inline_code("45 °C"))
        self.assertFalse(_is_genuine_inline_code("%18.5"))
        self.assertFalse(_is_genuine_inline_code("16 GiB"))
        self.assertFalse(_is_genuine_inline_code("CPU"))
        self.assertFalse(_is_genuine_inline_code("Wayland"))
        self.assertTrue(_is_genuine_inline_code("pacman -Syu"))
        self.assertTrue(_is_genuine_inline_code("/sys/bus/usb/devices"))
        self.assertTrue(_is_genuine_inline_code("power/control=on"))
        self.assertTrue(_is_genuine_inline_code("1a2c:9206"))

        html = message_html("Sıcaklık `45 °C`, `CPU` sağlıklı; komut: `pacman -Syu`.")
        self.assertNotIn("#67E8F9", html)
        self.assertIn("font-weight:600\">45 °C</span>", html)
        self.assertIn("font-weight:600\">CPU</span>", html)
        self.assertIn("font-family:monospace", html)
        self.assertIn("pacman -Syu", html)

    # Item 4: News research preserves public URLs, dates, source mappings & redacts secrets
    def test_news_external_output_preserves_public_urls_and_redacts_secrets(self):
        raw = (
            "1. Haber Başlığı\n"
            "URL: https://www.bbc.com/turkce/articles/c1234567890o\n"
            "Signed: https://example.com/dl?token=SECRET123\n"
            "Authorization: Bearer supersecrettoken123\n"
            "Path: /home/alice/secret.txt"
        )
        cleaned = sanitize_external_output(raw)
        self.assertIn("https://www.bbc.com/turkce/articles/c1234567890o", cleaned)
        self.assertNotIn("[bağlantı gizlendi]", cleaned)
        self.assertNotIn("SECRET123", cleaned)
        self.assertNotIn("supersecrettoken123", cleaned)
        self.assertNotIn("/home/alice/", cleaned)

        wrapped = UntrustedContent.wrap(TrustBoundary.EXTERNAL_WEB, raw, origin_label="web.search")
        self.assertIn("https://www.bbc.com/turkce/articles/c1234567890o", wrapped.text)

    def test_news_source_mapping_preserves_url_date_and_source_refs(self):
        sources = [
            {
                "title": "Yeni Çekirdek Sürümü",
                "url": "https://www.phoronix.com/news/Linux-7-4-Released-2026",
                "published": "2026-12-01T10:00:00+03:00",
                "published_source": "provider_metadata",
                "provenance": "search_lead",
            }
        ]
        # Both direct URL and [Kaynak 1] citation resolve cleanly
        _, m1 = resolve_news_sources("Detaylar: https://www.phoronix.com/news/Linux-7-4-Released-2026", sources)
        self.assertEqual(len(m1), 1)
        _, m2 = resolve_news_sources("Yeni çekirdek yayımlandı [Kaynak 1].", sources)
        self.assertEqual(len(m2), 1)

        # model_tool_payload preserves provider_metadata & source
        payload = model_tool_payload("web.search", {"results": sources})
        self.assertEqual(payload["results"][0]["published_source"], "provider_metadata")
        collected, seen = [], set()
        collect_runtime_sources(collected, seen, {"items": sources}, "research.news_digest")
        self.assertEqual(len(collected), 1)
        self.assertEqual(collected[0]["url"], sources[0]["url"])

    # Item 5: General application lifecycle (uninstall preview, app update safety, cleanup inspection)
    def test_general_app_lifecycle_preview_and_cleanup_are_safe_and_non_destructive(self):
        svc = AppInstallService()
        cleanup = svc.inspect_safe_cleanup()
        self.assertTrue(cleanup["ok"])
        self.assertFalse(cleanup["executed"])
        self.assertIn("orphan_count", cleanup)
        self.assertIn("pacman_cache_bytes", cleanup)

        # Advice mode uninstall preview must never execute
        res_adv = svc.prepare_secure_uninstall("bash", mode_value="Sadece Öneri")
        self.assertTrue(res_adv["ok"])
        self.assertFalse(res_adv["executed"])
        self.assertFalse(res_adv["authorization_required"])
        self.assertEqual(res_adv["package"], "bash")

        # Rolling-release single pacman app update must explain partial-upgrade rule in Advice mode
        upd_adv = svc.prepare_app_update("firefox", mode_value="Sadece Öneri")
        self.assertTrue(upd_adv["ok"])
        self.assertFalse(upd_adv["executed"])
        self.assertIn("kısmi pacman yükseltmesi", upd_adv["summary"].lower())

    # Item 7: USB live state inspection (read-only, inspect-before-recommend)
    def test_usb_live_state_inspection_reads_sysfs_without_modifying(self):
        ops = SystemOpsService()
        res = ops.inspect_usb_state(include_journal=False)
        self.assertTrue(res["ok"])
        self.assertIsInstance(res["devices"], list)
        self.assertIn("USB Canlı Durum İncelemesi", res["summary"])

    # Item 8: Natural Turkish weather queries route directly to zero-AI weather intent
    def test_natural_turkish_weather_queries_avoid_browser_fallback(self):
        for q, expected_place, expected_days in (
            ("bu hafta hava nasıl olacak?", "", 7),
            ("yarın kar yağacak mı?", "", 2),
            ("5 günlük hava durumu", "", 5),
            ("dışarıda hava kaç derece?", "", 1),
            ("Erzurum'da bu hafta hava nasıl?", "Erzurum", 7),
        ):
            intent = network_intent(q)
            self.assertIsNotNone(intent, f"Missed weather intent for: {q}")
            self.assertEqual(intent[0], "weather", f"Wrong intent for: {q} -> {intent}")
            self.assertEqual(intent[1], expected_place, f"Wrong place for: {q} -> {intent}")
            self.assertEqual(intent[2], expected_days, f"Wrong days for: {q} -> {intent}")

    # Item 9: General Whisper hallucination / confidence / repetition filtering
    def test_whisper_general_hallucination_and_repetition_filtering(self):
        self.assertTrue(_is_repetitive_hallucination("evet evet evet evet evet evet"))
        self.assertTrue(_is_repetitive_hallucination("bir iki bir iki bir iki bir iki"))
        self.assertFalse(_is_repetitive_hallucination("Sistem sağlığı nasıl görünüyor bugün"))

        low_noise = b"".join(struct.pack("<h", 80 if i % 2 == 0 else -80) for i in range(4000))
        engine = FasterWhisperSTT()
        engine.model = Mock()
        # High compression ratio segment dropped generally (regardless of text)
        engine.model.transcribe.return_value = (
            [Mock(text="rastgele metin", no_speech_prob=0.1, avg_logprob=-0.3, compression_ratio=2.8)],
            Mock(language="tr"),
        )
        with patch.object(engine, "load"):
            self.assertEqual(engine.transcribe(low_noise, "fixture"), "")

        # Low-energy + uncertain decoder confidence dropped generally (regardless of text)
        engine.model.transcribe.return_value = (
            [Mock(text="herhangi bir hayalet ifade", no_speech_prob=0.45, avg_logprob=-0.85, compression_ratio=1.1)],
            Mock(language="tr"),
        )
        with patch.object(engine, "load"):
            self.assertEqual(engine.transcribe(low_noise, "fixture"), "")

    # Item 10: Persistent memory natural Turkish phrasing & cross-session durability
    def test_persistent_memory_future_diagnostic_instruction_across_sessions(self):
        phrase = "Bir dahaki sefere klavye sorununda önce USB güç ayarını kontrol et, bunu aklında tut."
        extracted = remember_intent(phrase)
        self.assertIsNotNone(extracted)
        self.assertIn("USB güç ayarını kontrol et", extracted)

        with tempfile.TemporaryDirectory(prefix="jarvis-mem-dec1-") as td:
            # Session 1: persist note durably
            s1 = MemoryStore(td)
            res = s1.remember(extracted, automatic=False, voice=False)
            self.assertTrue(res["ids"])
            s1.close()

            # Session 2 (separate MemoryStore instance): verify durable retrieval
            s2 = MemoryStore(td)
            notes = s2.memories()
            self.assertTrue(any("USB güç ayarını kontrol et" in n["text"] for n in notes))
            ctx = s2.context("klavye USB sorunu", "conv-2")
            self.assertTrue(any("USB güç ayarını kontrol et" in c["text"] for c in ctx))
            s2.close()


if __name__ == "__main__":
    unittest.main()
