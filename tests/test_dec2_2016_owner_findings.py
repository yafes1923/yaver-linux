"""Focused regression tests for Dec 2 (20:16 TRT) owner GUI findings (Items 1-4)."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtGui import QGuiApplication

from yaver_linux.agent.codex_runtime import build_base_instructions
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.controller import Controller
from yaver_linux.network.ready_agenda import _format_english_technical_item


class Item1AudioInterruptVsTaskCancelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_interrupt_speech_mutes_current_turn_without_cancelling_active_response(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
            try:
                # Simulate an actively streaming response with TTS speaking
                ctrl._busy = True
                ctrl._voice._state = "speaking"
                ctrl._voice._stream_speech_active = True
                ctrl._voice._mute_reply = False

                tts_calls = []
                orig_submit = ctrl._voice.tts.submit
                ctrl._voice.tts.submit = lambda payload: (tts_calls.append(payload), True)[1]

                # User clicks "Sesi durdur" -> interruptSpeech()
                ctrl._voice.interruptSpeech()

                # Active response/task MUST still be running (NOT cancelled!)
                self.assertTrue(ctrl._busy)
                self.assertTrue(ctrl._voice._mute_reply)
                self.assertFalse(ctrl._voice._stream_speech_active)

                # Further streamed text deltas and turn completion MUST remain silent!
                self.assertEqual(ctrl._voice.feed_stream_text("Yeni cümle geldi."), 0)
                handled = ctrl._voice.finish_stream_speech(True, fallback_text="Tamamlandı.")
                self.assertTrue(handled)
                self.assertEqual(tts_calls, [])
                # Mute flag cleared for the next turn
                self.assertFalse(ctrl._voice._mute_reply)
                ctrl._voice.tts.submit = orig_submit
            finally:
                ctrl.close()

    def test_header_sesi_durdur_calls_interrupt_speech_and_not_end_voice_conversation(self):
        qml_dir = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui"
        hdr = (qml_dir / "ConversationHeader.qml").read_text(encoding="utf-8")
        self.assertIn("backend.voice.canStop ? backend.voice.interruptSpeech()", hdr)
        chat = (qml_dir / "ChatPanel.qml").read_text(encoding="utf-8")
        self.assertIn('"Yanıtı durdur"', chat)


class Item2And3NewsDefaultHiddenAndQualityTests(unittest.TestCase):
    def test_ready_agenda_never_emits_generic_filler_or_untranslated_english_description(self):
        row = {
            "title": "Linux 7.4 Networking Subsystem Adds New Multipath Improvements",
            "text": "Today David Miller merged the networking pull request with many low-level changes.",
            "publisher_name": "Phoronix",
            "published": "2026-12-02T15:00:00+03:00",
        }
        headline, body = _format_english_technical_item(row, "linux")
        self.assertNotIn("bu gelişmeyi paylaştı", body.casefold())
        self.assertNotIn("David Miller merged", body)

        # Structured release still formats cleanly in Turkish
        rel_row = {
            "title": "KDE Plasma 6.8.4 Bugfix Release Now Available",
            "text": "KDE released Plasma 6.8.4 today.",
            "publisher_name": "KDE.org",
            "published": "2026-12-01T03:00:00+03:00",
        }
        h2, b2 = _format_english_technical_item(rel_row, "linux")
        self.assertIn("yayımlandı", h2)
        self.assertNotIn("bu gelişmeyi paylaştı", b2.casefold())

    def test_base_instructions_hide_news_sources_by_default_and_forbid_filler(self):
        txt = build_base_instructions()
        self.assertIn("varsayılan olarak gizli", txt)
        from yaver_linux.agent.domain_guides import guides_for
        txt = guides_for("web.search", set())
        self.assertIn("bu gelişmeyi paylaştı", txt)
        self.assertIn("İngilizce RSS başlıklarını veya açıklamalarını çevirmeden bırakma", txt)


class Item4GlobalHardwareInterpretationTests(unittest.TestCase):
    def test_ram_dmi_distinguishes_mts_from_mhz_and_smart_nvme_flags_unsafe_shutdowns(self):
        ops = SystemOpsService()
        fake_dmi = (
            "Memory Device\n"
            "\tSize: 16 GB\n"
            "\tLocator: DIMM_A2\n"
            "\tType: DDR5\n"
            "\tSpeed: 6000 MT/s\n"
            "\tConfigured Memory Speed: 6000 MT/s\n"
            "\tManufacturer: Kingston\n"
            "\tPart Number: KF560C30-16\n"
            "\tConfigured Voltage: 1.35 V\n"
            "\tForm Factor: DIMM\n"
        )
        fake_smart = json.dumps({
            "model_name": "KINGSTON SNV3S1000G",
            "smart_status": {"passed": True},
            "nvme_smart_health_information_log": {
                "temperature": 37,
                "percentage_used": 2,
                "available_spare": 100,
                "critical_warning": 0,
                "media_errors": 0,
                "num_err_log_entries": 0,
                "power_on_hours": 1212,
                "power_cycles": 140,
                "unsafe_shutdowns": 19,
            },
        })

        class _FakePopen:
            def __init__(self, out_str):
                self._out = out_str
                self.returncode = 0
            def communicate(self, timeout=None):
                return self._out, ""
            def poll(self):
                return 0

        with patch("yaver_linux.agent.system_ops.subprocess.Popen", return_value=_FakePopen(fake_dmi)):
            ram_res = ops.inspect_privileged_hardware_info(target="ram_dmi")
        self.assertTrue(ram_res["ok"])
        self.assertIn("6000 MT/s", ram_res["summary"])
        self.assertIn("3000 MHz", ram_res["summary"])
        self.assertIn("MT/s", ram_res["unit_note"])

        with patch("yaver_linux.agent.system_ops.subprocess.Popen", return_value=_FakePopen(fake_smart)):
            ssd_res = ops.inspect_privileged_hardware_info(target="smart_nvme")
        self.assertTrue(ssd_res["ok"])
        self.assertIn("unsafe_shutdowns", ssd_res["summary"])
        self.assertIn("19", ssd_res["summary"])
        self.assertIn("normal", ssd_res["summary"].casefold())
        self.assertTrue(any("garanti" in c.casefold() for c in ssd_res["interpretation_cautions"]))
        self.assertTrue(any("unsafe_shutdowns=19" in c for c in ssd_res["interpretation_cautions"]))

        from yaver_linux.agent.domain_guides import guides_for
        instr = guides_for("system.hardware_inventory", set())
        self.assertIn("MT/s", instr)
        self.assertIn("unsafe_shutdowns", instr)

        # Compound hardware interpretation question must NOT be hijacked by local_router when provider is connected
        from yaver_linux.local_router import classify_local_capability
        self.assertIsNone(classify_local_capability(
            "DDR5-6000 belleğim 6000 MHz'de mi çalışıyor? Ayrıca NVMe SMART testinde PASSED çıkıp unsafe_shutdowns 18 görünüyorsa disk kesinlikle sorunsuz ve bu sayı normal mi?",
            provider_connected=True,
            mode_is_root=True,
        ))


if __name__ == "__main__":
    unittest.main()
