"""Tests for common subtitle/TTS sanitization and autonomous voice task controls (GPL-3.0-or-later)."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, PropertyMock, patch

from yaver_linux.audio.providers import (
    clean_subtitle_text,
    speech_summary,
    spoken_text,
    strip_technical_output,
)


class VoiceSanitizationAndAutonomousTests(unittest.TestCase):
    def test_strip_jarvis_weather_fenced_and_unclosed_streaming_blocks(self) -> None:
        raw_closed = (
            "```jarvis-weather\n"
            '{"location": "Palandöken, Erzurum", "temperature_c": -2, "condition": "kapalı"}\n'
            "```\n"
            "Erzurum Palandöken'de hava şu an kapalı ve eksi iki derece."
        )
        sub = clean_subtitle_text(raw_closed)
        spk = speech_summary(raw_closed)
        self.assertNotIn("jarvis-weather", sub.lower())
        self.assertNotIn("temperature_c", sub)
        self.assertNotIn("{", sub)
        self.assertIn("Erzurum", sub)
        self.assertNotIn("jarvis-weather", spk.lower())
        self.assertNotIn("temperature_c", spk)
        self.assertIn("Erzurum", spk)

        # Unclosed streaming block mid-generation must also NEVER leak into subtitle/TTS
        raw_streaming = (
            "Hava durumunu kontrol ettim.\n"
            '```jarvis-weather\n{"location": "Erzurum", "temp": -2'
        )
        sub_s = clean_subtitle_text(raw_streaming)
        self.assertEqual(sub_s, "Hava durumunu kontrol ettim.")

    def test_strip_raw_json_markdown_tables_and_tool_tags_across_all_tools(self) -> None:
        raw = (
            "## Sistem Sağlığı Özeti\n"
            '<tool_call>{"name": "system.health"}</tool_call>\n'
            '{"ok": true, "cpu_pct": 4.2, "mem_mib": 540}\n'
            "| Bileşen | Durum |\n"
            "|---|---|\n"
            "Disk kullanımı **normal** ve sıcaklıklar [rapor](https://example.com) güvenli aralıkta.\n"
            "Veri zamanı: 2026-12-14T15:30:00Z\n"
        )
        sub = clean_subtitle_text(raw)
        spk = speech_summary(raw)
        for out in (sub, spk):
            self.assertNotIn("tool_call", out)
            self.assertNotIn("cpu_pct", out)
            self.assertNotIn("##", out)
            self.assertNotIn("**", out)
            self.assertNotIn("https://", out)
            self.assertNotIn("Veri zamanı", out)
            self.assertIn("Sistem Sağlığı Özeti", out)
            self.assertIn("normal", out)

    def test_spoken_text_preserves_regular_code_placeholder_while_dropping_json_widgets(self) -> None:
        sample = "İşte örnek:\n```python\nprint('ok')\n```"
        out = spoken_text(sample)
        self.assertIn("Kod bloğu ekranda gösteriliyor", out)

        widget_only = '```jarvis-weather\n{"temp": 5}\n```\nHava beş derece.'
        out2 = spoken_text(widget_only)
        self.assertNotIn("Kod bloğu", out2)
        self.assertNotIn("jarvis-weather", out2.lower())
        self.assertIn("Hava beş derece", out2)

    def test_voice_message_steers_live_task_without_cancelling_when_can_redirect(self) -> None:
        from yaver_linux.controller import Controller

        c = Controller.__new__(Controller)
        c._voice = MagicMock()
        c._voice._last_stt_confidence = {}
        c._voice.active = True
        c._voice.awaiting_reply = False
        c._packages = SimpleNamespace(busy=False, hasReview=False)
        c._busy = True
        c._agent = SimpleNamespace(busy=True)
        c._native_visual_pending = False
        c._network = SimpleNamespace(busy=False)
        c._actions = SimpleNamespace(busy=False)
        c._vision_capture = None
        c._vision_sending = False
        c._pending_vision = None
        c._deferred_voice_command = None
        c._from_voice = False
        c._record = MagicMock()
        c._cancel_active_turn = MagicMock()
        c.sendMessage = MagicMock(return_value=True)
        # Simulate live redirectable multi-step task (scoped safely via patch.object)
        with patch.object(Controller, "canRedirectTurn", new_callable=PropertyMock, return_value=True):
            c._voice_message("Bunun yerine PDF olarak kaydet")
        c._cancel_active_turn.assert_not_called()
        c.sendMessage.assert_called_once_with("Bunun yerine PDF olarak kaydet")


if __name__ == "__main__":
    unittest.main()
