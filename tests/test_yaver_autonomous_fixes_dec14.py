"""Focused regression tests for Yaver Linux transition & autonomous root-cause fixes."""
from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.codex_runtime import RuntimeTurnRequest, build_base_instructions, build_developer_instructions
from yaver_linux.security import Mode
from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
from yaver_linux.audio.pronunciation import normalize_for_speech
from yaver_linux.audio.wake_word import match_wake_phrase, wakeword_model_status
from yaver_linux.learning.distiller import EpisodeInput, LearningDistiller
from yaver_linux.learning.store import LearningStore


class TestYaverAutonomousFixes(unittest.TestCase):
    def test_distiller_preserves_sandbox_output_dir_lesson(self):
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                distiller = LearningDistiller(store)
                ep = EpisodeInput(
                    provider="codex",
                    model_id="gpt-6.1",
                    mode="root",
                    goal_signature="nudoku ile PDF oluştur",
                    domain_tags=["packages", "files"],
                    tool_chain=[
                        {
                            "cap": "packages.run_user_release",
                            "ok": True,
                            "verified": True,
                            "summary": "nudoku çalıştırıldı (output_dir=/home/user/Belgeler)",
                            "args": {"repo": "jubalh/nudoku", "output_dir": "/home/user/Belgeler"},
                        },
                        {
                            "cap": "files.list_dir",
                            "ok": True,
                            "verified": True,
                            "summary": "PDF dosyası doğrulandı",
                        },
                    ],
                    superseded_failures=[],
                    outcome_class="first_attempt_success",
                    verified=True,
                )
                res = distiller.ingest_turn(ep)
                self.assertTrue(res["ok"])
                lessons = store.list_lessons()
                scopes = {l["scope_key"]: l for l in lessons}
                self.assertIn("packages:sandbox_output_dir", scopes)
                self.assertIn("output_dir", scopes["packages:sandbox_output_dir"]["lesson_tr"])
            finally:
                store.close()

    def test_strategy_monitor_warns_on_browser_hijack_misclick(self):
        mon = TurnStrategyMonitor()
        note = mon.observe(
            "desktop.click",
            {
                "ok": True,
                "target_app": "pixelorama",
                "focused_window": {"app_id": "brave-browser", "title": "Brave"},
            },
            read_only=False,
        )
        self.assertIn("Yanlış tıklama koruması", note)
        self.assertIn("brave-browser", note)

    def test_instructions_enforce_action_honesty_brave_protection_and_turkish_modes(self):
        sys_prompt = build_base_instructions()
        self.assertIn("EYLEM DÜRÜSTLÜĞÜ", sys_prompt)
        self.assertIn("BRAVE VE OTURUM KORUMASI", sys_prompt)

        req_root = RuntimeTurnRequest(conversation_id="c1", turn_id="t1", user_text="test", mode=Mode.ROOT)
        dev_root = build_developer_instructions(req_root)
        self.assertIn("TAM YETKİ", dev_root)

        req_adv = RuntimeTurnRequest(conversation_id="c1", turn_id="t2", user_text="test", mode=Mode.ADVICE)
        dev_adv = build_developer_instructions(req_adv)
        self.assertIn("YALNIZ ÖNERİ", dev_adv)

    def test_yaver_uyan_wake_word_and_no_cc_by_nc_sa(self):
        ok, rem = match_wake_phrase("Yaver uyan, hava durumu nasıl?")
        self.assertTrue(ok)
        self.assertEqual(rem, "hava durumu nasıl")

        for legacy in ("Hey Jarvis", "hey carvis", "Hey Jarvis, saat kaç?"):
            ok_legacy, _ = match_wake_phrase(legacy)
            self.assertFalse(ok_legacy, f"Legacy wake phrase must not trigger: {legacy}")

        with tempfile.TemporaryDirectory() as td:
            st = wakeword_model_status(Path(td))
            self.assertTrue(st["installed"])
            self.assertEqual(st["phrase"], "Yaver uyan")
            self.assertNotIn("CC-BY-NC-SA", st["license"])

    def test_turkish_pronunciation_says_yaver_not_carvis(self):
        spoken = normalize_for_speech("Yaver Muhafız hazır.", language="tr")
        self.assertIn("Yaver", spoken)
        self.assertIn("Muhafız", spoken)
        self.assertNotIn("Carvis", spoken)
        self.assertNotIn("Gardiyın", spoken)

    def test_qml_visible_labels_have_no_jarvis_or_guardian_leaks(self):
        ui_dir = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui"
        for qml in sorted(ui_dir.glob("*.qml")):
            txt = qml.read_text(encoding="utf-8")
            # Check text/title/label string literals
            for m in re.finditer(r'(?:text|title|placeholderText)\s*:\s*"([^"]+)"', txt):
                val = m.group(1)
                self.assertIsNone(re.search(r"jarvis|guardian|\(advice\)", val, re.I), f"Leaked English/old name in {qml.name}: {val}")


if __name__ == "__main__":
    unittest.main()
