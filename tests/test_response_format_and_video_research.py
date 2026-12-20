# SPDX-License-Identifier: GPL-3.0-or-later
"""Yanıt biçimi tercihleri, video araştırması, altyazı/zaman damgası dürüstlüğü ve kısmi-durum düzeltmesi testleri."""
from __future__ import annotations

import json
import unittest

from yaver_linux.agent.codex_runtime import (
    CORE_TOP_LEVEL_CAPABILITIES,
    build_turn_policy_context,
)
from yaver_linux.agent.multi_agent import SUBAGENT_TOOL_PROFILES
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.response_format import (
    build_response_format_directive,
    detect_response_format,
)
from yaver_linux.agent.runtime import RuntimeToolRecord, RuntimeTurnRequest
from yaver_linux.agent.turn_outcome import assess_turn_outcome
from yaver_linux.agent.video_research import (
    build_timestamp_url,
    inspect_video_transcript,
    parse_video_url,
    search_videos,
)
from yaver_linux.agent.web_research import WebResearchToolService
from yaver_linux.audio.speech_policy import turn_speech
from yaver_linux.learning.procedures import build_safe_procedure_template, shorter_way
from yaver_linux.security import Mode


class ResponseFormatAndVideoResearchTests(unittest.TestCase):
    def test_detects_all_six_natural_language_formats(self) -> None:
        self.assertTrue(detect_response_format("Bana sadece internetten bulduğun videolarla cevap ver.").has("videos_only"))
        self.assertTrue(detect_response_format("Bunu görsellerle anlat.").has("visual_images"))
        self.assertTrue(detect_response_format("Yazma, sesli anlat.").has("voice_only"))
        self.assertTrue(detect_response_format("Ekranda uygulamalı göster.").has("interactive_guide"))
        self.assertTrue(detect_response_format("Bu videonun ilgili bölümünü aç: https://youtu.be/dQw4w9WgXcQ").has("video_open_section"))
        req = detect_response_format("Bu videodaki anlatımı incele ve bana uygulat https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertTrue(req.has("video_analyze_and_guide"))
        self.assertEqual(req.video_urls, ("https://www.youtube.com/watch?v=dQw4w9WgXcQ",))

    def test_ordinary_prompt_adds_zero_format_directive_chars(self) -> None:
        self.assertEqual(build_response_format_directive("Arch Linux güncelleme nasıl yapılır?"), "")
        req = RuntimeTurnRequest(
            turn_id="t1",
            user_text="Arch Linux güncelleme nasıl yapılır?",
            raw_user_query="Arch Linux güncelleme nasıl yapılır?",
            mode=Mode.ROOT,
            model="test",
            conversation_id="c1",
        )
        ctx = build_turn_policy_context(req)
        self.assertNotIn("açık yanıt biçimi tercihi", ctx)

    def test_format_directive_injects_in_turn_policy_context(self) -> None:
        req = RuntimeTurnRequest(
            turn_id="t2",
            user_text="Bana sadece internetten bulduğun videolarla cevap ver: KDE Plasma kısayolları",
            raw_user_query="Bana sadece internetten bulduğun videolarla cevap ver: KDE Plasma kısayolları",
            mode=Mode.ADVICE,
            model="test",
            conversation_id="c2",
        )
        ctx = build_turn_policy_context(req)
        self.assertIn("web.search_videos", ctx)
        self.assertIn("Türkçe içerikleri önceliklendir", ctx)

    def test_interactive_guide_directive_uses_real_show_step_tool(self) -> None:
        guide_dir = build_response_format_directive("Ekranda uygulamalı göster.")
        self.assertIn("desktop.show_step", guide_dir)
        self.assertNotIn("desktop.guide_step", guide_dir)
        vid_dir = build_response_format_directive("Bu videodaki anlatımı incele ve bana uygulat https://youtu.be/abcDEF12345")
        self.assertIn("desktop.show_step", vid_dir)
        self.assertIn("yaver_discover_tools", vid_dir)
        self.assertNotIn("desktop.guide_step", vid_dir)
        vis_dir = build_response_format_directive("Linux dosya sistemini görsellerle anlat.")
        self.assertIn("ASCII", vis_dir)
        self.assertIn("media.generate_image", vis_dir)

    def test_controller_voice_only_triggers_force_speak_when_spoken_replies_off(self) -> None:
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from yaver_linux.controller import Controller

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            c = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
            try:
                c.preferences.set(spokenReplies=False, spokenTaskCompletions=False)
                c._messages = [
                    {"role": "user", "text": "Yazma, sesli anlat: Linux çekirdeği nedir?", "time": "t", "status": "", "source": "typed"},
                    {"role": "assistant", "text": "Linux çekirdeği donanımı yöneten ana yazılımdır.", "time": "t", "status": "", "source": "typed", "images": [], "sources": [], "files": []},
                ]
                c._assistant_index = 1
                c._turn_query = "Yazma, sesli anlat: Linux çekirdeği nedir?"
                c._busy = True
                with patch.object(c._voice, "reply") as mock_reply:
                    c._completed("completed")
                mock_reply.assert_called_once()
                self.assertTrue(mock_reply.call_args.kwargs.get("force_speak"))
            finally:
                c.close()

    def test_controller_visual_images_preserves_generated_image_cards(self) -> None:
        import tempfile
        from pathlib import Path
        from yaver_linux.controller import Controller

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            img = root / "taslak-semasi.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\n")
            c = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
            try:
                c._turn_query = "Bunu görsellerle anlat."
                c._turn_output_files = [str(img)]
                msg = {
                    "role": "assistant",
                    "text": "Aşağıdaki şema yapıyı gösterir.",
                    "images": [{"image_url": img.as_uri(), "title": "Şema", "generated": True}],
                }
                c._present_turn_outputs(msg, msg["text"])
                self.assertEqual(len(msg["images"]), 1)
            finally:
                c.close()

    def test_voice_only_overrides_spoken_replies_policy(self) -> None:
        kind_normal, _ = turn_speech("completed", voice_turn=False, task_turn=False, cancelled=False, prefs={"spokenReplies": False})
        kind_forced, _ = turn_speech("completed", voice_turn=False, task_turn=False, cancelled=False, prefs={"spokenReplies": False}, force_voice_reply=True)
        self.assertEqual(kind_normal, "none")
        self.assertEqual(kind_forced, "answer")

    def test_video_url_parsing_and_timestamp_deep_link(self) -> None:
        p = parse_video_url("https://youtu.be/abcDEF12345?t=1m25s")
        self.assertIsNotNone(p)
        assert p is not None
        self.assertEqual(p["platform"], "youtube")
        self.assertEqual(p["video_id"], "abcDEF12345")
        self.assertEqual(p["start_seconds"], 85)
        self.assertEqual(build_timestamp_url("https://youtu.be/abcDEF12345", 132), "https://www.youtube.com/watch?v=abcDEF12345&t=132s")
        # Private/unsupported hosts rejected
        self.assertIsNone(parse_video_url("http://127.0.0.1/watch?v=abcDEF12345"))
        self.assertIsNone(parse_video_url("https://user:pass@youtube.com/watch?v=abcDEF12345"))

    def test_search_videos_separates_discovery_from_analysis_and_prefers_turkish(self) -> None:
        def fake_search(q: str, limit: int):
            return [
                {"title": "KDE Plasma Setup Guide", "url": "https://www.youtube.com/watch?v=eng12345678", "snippet": "English guide"},
                {"title": "KDE Plasma Türkçe Kurulum Rehberi", "url": "https://www.youtube.com/watch?v=tur12345678", "snippet": "Türkçe anlatım"},
                {"title": "Not a video", "url": "https://example.com/article", "snippet": "text"},
            ]

        res = search_videos("KDE Plasma kurulum", search_fn=fake_search, prefer_turkish=True, max_results=5)
        self.assertTrue(res["ok"])
        self.assertFalse(res["analyzed"])  # Discovery != content analysis!
        self.assertEqual(len(res["videos"]), 2)
        self.assertEqual(res["videos"][0]["video_id"], "tur12345678")

    def test_search_videos_falls_back_to_public_youtube_json_when_web_search_empty(self) -> None:
        fake_yt_html = (
            '<script>var ytInitialData = {"contents":{"twoColumnSearchResultsRenderer":{"primaryContents":'
            '{"sectionListRenderer":{"contents":[{"itemSectionRenderer":{"contents":[{"videoRenderer":'
            '{"videoId":"pubYT123456","title":{"runs":[{"text":"CachyOS Systemd Timer Türkçe Rehber"}]},'
            '"ownerText":{"runs":[{"text":"LinuxTR"}]},"lengthText":{"simpleText":"08:15"}}}]}}]}}}}};</script>'
        )
        res = search_videos(
            "systemd timer",
            search_fn=lambda _q, _lim: [],
            prefer_turkish=True,
            max_results=4,
            fetch_fn=lambda _u: fake_yt_html,
        )
        self.assertTrue(res["ok"])
        self.assertFalse(res["analyzed"])
        self.assertEqual(len(res["videos"]), 1)
        self.assertEqual(res["videos"][0]["video_id"], "pubYT123456")
        self.assertTrue(res["videos"][0]["likely_turkish"])

    def test_inspect_video_transcript_reads_json3_and_finds_verifiable_timestamp(self) -> None:
        cap_url = "https://www.youtube.com/api/timedtext?v=abcDEF12345&lang=tr"
        html_doc = (
            "<title>KDE Ayarları - YouTube</title>"
            '<script>var x = {"captionTracks":['
            + json.dumps({"baseUrl": cap_url, "languageCode": "tr", "name": {"simpleText": "Türkçe"}})
            + "]};</script>"
        )
        json3_doc = json.dumps({
            "events": [
                {"tStartMs": 5000, "dDurationMs": 4000, "segs": [{"utf8": "Merhaba bu videoda giriş yapıyoruz"}]},
                {"tStartMs": 125000, "dDurationMs": 6000, "segs": [{"utf8": "Şimdi ekran ölçeklendirme ve Wayland ayarını açalım"}]},
            ]
        })

        def fake_fetch(u: str) -> str:
            if "timedtext" in u:
                return json3_doc
            return html_doc

        res = inspect_video_transcript(
            "https://www.youtube.com/watch?v=abcDEF12345",
            topic="Wayland ölçeklendirme",
            fetch_fn=fake_fetch,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["analyzed"])
        self.assertTrue(res["transcript_available"])
        self.assertEqual(res["language"], "tr")
        self.assertEqual(res["matched_sections"][0]["start_s"], 125)
        self.assertIn("t=125s", res["matched_sections"][0]["url"])
        self.assertIn("untrusted", res)

    def test_inspect_video_transcript_never_fabricates_when_captions_unavailable(self) -> None:
        res = inspect_video_transcript(
            "https://www.youtube.com/watch?v=noCap123456",
            topic="kurulum",
            fetch_fn=lambda _u: "<title>No Captions - YouTube</title><html></html>",
        )
        self.assertFalse(res["ok"])
        self.assertFalse(res["analyzed"])
        self.assertFalse(res["transcript_available"])
        self.assertIn("izlenmiş gibi", res["error"])

    def test_video_tools_registered_deferred_and_in_research_profile(self) -> None:
        reg = CapabilityRegistry()
        WebResearchToolService().register_capabilities(reg)
        self.assertIsNotNone(reg.get("web.search_videos"))
        self.assertIsNotNone(reg.get("web.inspect_video_transcript"))
        self.assertNotIn("web.search_videos", CORE_TOP_LEVEL_CAPABILITIES)
        self.assertNotIn("web.inspect_video_transcript", CORE_TOP_LEVEL_CAPABILITIES)
        self.assertIn("web.search_videos", SUBAGENT_TOOL_PROFILES["research"])
        self.assertIn("web.inspect_video_transcript", SUBAGENT_TOOL_PROFILES["research"])


class TurnOutcomeAndProcedureHardeningTests(unittest.TestCase):
    def test_refused_zero_side_effect_extra_step_does_not_downgrade_verified_change(self) -> None:
        records = [
            RuntimeToolRecord(
                call_id="c1",
                capability="desktop.click",
                tool_name="desktop_click",
                namespace="core",
                ok=True,
                verified=True,
                summary_tr="Düğmeye tıklandı",
                data={"ok": True, "verified": True, "input_sent": True},
            ),
            RuntimeToolRecord(
                call_id="c2",
                capability="desktop.press_key",
                tool_name="desktop_press_key",
                namespace="core",
                ok=False,
                verified=False,
                summary_tr="Politika reddetti",
                data={"ok": False, "input_sent": False, "blocked_by_policy": True},
            ),
        ]
        outcome = assess_turn_outcome(records, is_read_only=lambda cap: cap.startswith("web."))
        self.assertEqual(outcome.status, "completed")

    def test_failed_only_mutation_without_verified_change_stays_failed(self) -> None:
        records = [
            RuntimeToolRecord(
                call_id="c1",
                capability="desktop.click",
                tool_name="desktop_click",
                namespace="core",
                ok=False,
                verified=False,
                summary_tr="Politika reddetti",
                data={"ok": False, "input_sent": False, "blocked_by_policy": True},
            ),
        ]
        outcome = assess_turn_outcome(records, is_read_only=lambda cap: cap.startswith("web."))
        self.assertIn(outcome.status, ("failed", "partial"))

    def test_shorter_way_detects_redundant_reads_and_serial_web_reads(self) -> None:
        recs = [
            {"capability": "web.read_page", "ok": True, "read_only": True, "params": {"url": "https://a.example"}},
            {"capability": "web.read_page", "ok": True, "read_only": True, "params": {"url": "https://b.example"}},
            {"capability": "web.read_page", "ok": True, "read_only": True, "params": {"url": "https://b.example"}},
        ]
        advice = shorter_way(recs)
        self.assertIn("web.read_pages", advice)
        self.assertIn("tekrar okuma", advice)

    def test_safe_procedure_template_requires_live_recheck_and_strips_raw_coords(self) -> None:
        recs = [
            {"capability": "desktop.get_app_state", "ok": True, "read_only": True, "params": {"app_name": "systemsettings"}},
            {"capability": "desktop.click", "ok": True, "read_only": False, "params": {"x": 512, "y": 320, "target": "Görünüm"}},
            {"capability": "desktop.get_app_state", "ok": True, "read_only": True, "params": {"app_name": "systemsettings"}},
        ]
        tpl = build_safe_procedure_template(recs, goal_signature="Ayarları aç")
        self.assertIsNotNone(tpl)
        assert tpl is not None
        self.assertTrue(tpl["preconditions"]["recheck_screen"])
        self.assertTrue(tpl["preconditions"]["recheck_permissions"])
        self.assertTrue(tpl["preconditions"]["require_post_verification"])
        self.assertFalse(tpl["preconditions"]["allow_blind_coordinate_replay"])
        self.assertNotIn("512", json.dumps(tpl))


if __name__ == "__main__":
    unittest.main()
