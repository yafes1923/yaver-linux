"""Akıllı Öğrenme V2: recovered_success damıtma, mkdir_before_write ve ACP token telemetrisi testleri (2026-12-14)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from yaver_linux.learning.distiller import EpisodeInput, LearningDistiller
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.store import LearningStore


class LearningV2DistillAndTokensTests(unittest.TestCase):
    def test_recovered_success_distills_actionable_preview_and_mkdir_lessons(self):
        with tempfile.TemporaryDirectory() as td:
            st = LearningStore(Path(td) / "learning.sqlite3")
            try:
                d = LearningDistiller(st)
                res = d.ingest_turn(EpisodeInput(
                    provider="antigravity_acp",
                    model_id="gemini-4-hydrogen-medium",
                    mode="root",
                    goal_signature="systemd-rehber taslağı oluştur ve önizle",
                    domain_tags=["files", "browser"],
                    tool_chain=[
                        {"cap": "web.search", "ok": True, "verified": True, "read_only": True},
                        {"cap": "files.write_text", "ok": False, "verified": False, "read_only": False},
                        {"cap": "files.mkdir", "ok": True, "verified": True, "read_only": False},
                        {"cap": "files.write_text", "ok": True, "verified": True, "read_only": False},
                        {"cap": "browser.open_local_preview", "ok": True, "verified": True, "read_only": True},
                        {"cap": "browser.verify_preview_images", "ok": True, "verified": True, "read_only": True,
                         "quality_checks": {"equal_size": True, "no_emoji": True, "colored_headings": True}},
                    ],
                    superseded_failures=[{
                        "cap": "files.write_text",
                        "category": "tool_error",
                        "reason": "üst klasör yok",
                        "alternative": "files.mkdir",
                    }],
                    outcome_class="recovered_success",
                    verified=True,
                    had_untrusted_input=True,
                ))
                self.assertTrue(res["ok"])
                q = "Çalışma alanındaki pipewire klasöründe HTML taslağı oluştur, izole tarayıcıda önizlemesini aç ve görsellerin yüklendiğini doğrula."
                found = st.search_lessons(q, limit=5, include_candidates=False, require_relevance=True)
                scopes = {l["scope_key"] for l in found}
                self.assertIn("browser:rendered_draft_quality", scopes)
                self.assertIn("files:mkdir_before_write", scopes)
            finally:
                st.close()

    def test_shared_runtime_accepts_acp_camelcase_token_usage(self):
        with tempfile.TemporaryDirectory() as td:
            st = LearningStore(Path(td) / "learning.sqlite3")
            try:
                bridge = SharedLearningRuntimeBridge(st)
                reg = SimpleNamespace(get=lambda cap: SimpleNamespace(read_only=True))
                rec = SimpleNamespace(
                    capability="files.list",
                    ok=True,
                    verified=True,
                    denied=False,
                    elapsed_ms=25,
                    data={},
                    summary_tr="ok",
                    arguments_digest="",
                    targets=(),
                )
                bridge.record_runtime_turn(
                    conversation_id="c1",
                    status="completed",
                    provider="antigravity_acp",
                    model_id="gemini-4-hydrogen-medium",
                    mode="root",
                    scope="chat",
                    query="klasörü listele",
                    records=[rec],
                    registry=reg,
                    lesson_ids=[],
                    skill_slugs=[],
                    duration_ms=500,
                    usage_metrics={"inputTokens": 12345, "cachedReadTokens": 9000, "outputTokens": 678},
                )
                eps = st.list_episodes(limit=5)
                self.assertEqual(len(eps), 1)
                self.assertEqual(eps[0]["input_tokens"], 12345)
                self.assertEqual(eps[0]["cached_input_tokens"], 9000)
                self.assertEqual(eps[0]["output_tokens"], 678)
            finally:
                st.close()


if __name__ == "__main__":
    unittest.main()
