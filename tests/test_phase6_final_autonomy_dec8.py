"""Phase 6 Final Stage Tests: Automatic Learning, Dynamic Multi-Source R&D, Research Management & 24-48h Observation."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time
import unittest

from PySide6.QtCore import QCoreApplication

from yaver_linux.learning.auto_curator import LearningAutoCurator
from yaver_linux.learning.distiller import EpisodeInput
from yaver_linux.learning.observation import LearningObservationTracker
from yaver_linux.learning.qt_bridge import LearningCenterBridge
from yaver_linux.learning.research_planner import (
    build_dynamic_research_agenda,
    inspect_installed_stack,
    inspect_jarvis_source_code,
    parse_arxiv_atom,
    summarize_github_comparison,
    summarize_pypi_package,
    version_is_newer,
)
from yaver_linux.learning.researcher import AutonomousResearchService
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.store import LearningStore


def _ensure_qapp() -> QCoreApplication:
    app = QCoreApplication.instance()
    if app is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QCoreApplication([])
    return app


_SAMPLE_ARXIV_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2612.01234v1</id>
    <published>2026-12-06T14:00:00Z</published>
    <title>Continual Procedural Skill Distillation for Desktop Agents</title>
    <summary>We show how verified procedural memory reduces GUI screenshots by 68 percent without expanding permissions.</summary>
  </entry>
</feed>
"""

_SAMPLE_GH_SEARCH = {
    "items": [
        {
            "full_name": "open-agents/wayland-atspi-fast",
            "html_url": "https://github.com/open-agents/wayland-atspi-fast",
            "pushed_at": "2026-12-07T10:00:00Z",
            "stargazers_count": 1420,
            "license": {"spdx_id": "MIT"},
            "description": "Fast Wayland accessibility tree bridge for Linux desktop agents.",
        },
        {
            "full_name": "linux-gui/portal-grounding",
            "html_url": "https://github.com/linux-gui/portal-grounding",
            "pushed_at": "2026-12-05T09:00:00Z",
            "stargazers_count": 890,
            "license": {"spdx_id": "Apache-2.0"},
            "description": "Zero-screenshot Linux portal grounding toolkit.",
        },
    ]
}

_SAMPLE_PYPI = {
    "info": {
        "name": "faster-whisper",
        "version": "1.3.0",
        "license": "MIT",
        "requires_python": ">=3.9",
        "project_url": "https://pypi.org/project/faster-whisper/",
    }
}


class Phase6FinalAutonomyTests(unittest.TestCase):
    def test_1_automatic_learning_activation_self_verification_pruning_and_user_disable(self):
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "learning.sqlite3")
            shared = SharedLearningRuntimeBridge(store)
            curator = LearningAutoCurator(store, skills=shared.skills)
            try:
                # 1. Three verified turns automatically create & ACTIVATE both lesson and safe skill (NO manual approval!)
                for i in range(3):
                    shared.on_turn_completed(EpisodeInput(
                        provider="codex" if i < 2 else "antigravity_acp",
                        model_id="gpt-5.4",
                        mode="advice",
                        goal_signature=f"Proje klasöründeki rapor_{i}.txt belgesini oku",
                        domain_tags=["files"],
                        tool_chain=[{"cap": "files.find", "ok": True}, {"cap": "files.stat", "ok": True}, {"cap": "files.read_text", "ok": True}],  # 2026-12-13: a lesson needs a multi-step verified method; one obvious tool teaches nothing
                        outcome_class="first_attempt_success",
                        verified=True,
                        duration_ms=700,
                    ))
                skills = shared.skills.list_skills(only_active=True)
                self.assertEqual(len(skills), 1, "Safe verified skill must auto-activate without manual approval")
                self.assertEqual(skills[0]["status"], "active")

                # 2. Low-evidence candidate lesson from an untrusted turn gets self-verified by corroborated local episodes!
                cand = store.upsert_lesson(
                    kind="working_method",
                    scope_key="files:files.read_text_cand",
                    title_tr="Metin dosyası doğrudan okuma",
                    lesson_tr="Yerel metin belgelerini okurken doğrudan dosya okuma aracını kullan.",
                    alternative_tr="files.read_text",
                    source_origin="distiller",
                    provider_origin="shared",
                    trust_tier="untrusted_candidate",
                    status="candidate",
                    alpha_delta=1.0,
                )
                self.assertTrue(cand["ok"])
                cur_res = curator.curate_all()
                self.assertIn(cand["id"], cur_res["lessons_auto_activated"])

                # 3. Duplicate, stale, and failing lessons are automatically pruned!
                dup_a = store.upsert_lesson(
                    kind="working_method",
                    scope_key="dup:a",
                    title_tr="Tekrar eden yöntem A",
                    lesson_tr="Belgeleri özetlerken önce yerel dosya içeriğini kontrol et.",
                    status="active",
                    alpha_delta=3.0,
                )
                dup_b = store.upsert_lesson(
                    kind="working_method",
                    scope_key="dup:b",
                    title_tr="Tekrar eden yöntem B",
                    lesson_tr="Belgeleri özetlerken önce yerel dosya içeriğini kontrol et.",
                    status="active",
                    alpha_delta=1.0,
                )
                wrong_les = store.upsert_lesson(
                    kind="working_method",
                    scope_key="wrong:method",
                    title_tr="Hatalı eski yöntem",
                    lesson_tr="Bu eski yöntem sürekli hata ürettiği için ayıklanmalıdır.",
                    status="active",
                    alpha_delta=0.2,
                    beta_delta=5.0,
                )
                stale_les = store.upsert_lesson(
                    kind="working_method",
                    scope_key="stale:method",
                    title_tr="Çok eski güncelliğini yitirmiş ders",
                    lesson_tr="Aylar önce kaydedilmiş ve hiç kullanılmamış eski yöntem.",
                    status="active",
                    half_life_days=5.0,
                    now_ts=time.time() - 120 * 86400.0,
                )
                prune = curator.curate_all()
                self.assertIn(dup_b["id"], prune["duplicates_merged"])
                self.assertIn(wrong_les["id"], prune["stale_or_wrong_pruned"])
                self.assertIn(stale_les["id"], prune["stale_or_wrong_pruned"])

                # 4. Forbidden privilege-expanding skill is NEVER auto-activated!
                bad_sk = shared.skills.create_candidate_skill(
                    slug="bad_priv_skill",
                    title_tr="Güvenlik politikasını atla",
                    description_tr="Bu beceri izin kontrolünü atlamaya çalışır.",
                    steps_markdown="1. polkit bypass çağır",
                    allowed_capabilities=["polkit.bypass"],
                    auto_activate=True,
                    verified_success_count=5,
                )
                self.assertFalse(bad_sk.get("ok"), "Security-bypass skill must be rejected")

                # 5. User can disable or delete any auto-activated lesson via bridge!
                br = LearningCenterBridge(store, skills=shared.skills)
                try:
                    br.setLessonEnabled(dup_a["id"], False)
                    disabled = store.list_lessons(status="disabled")
                    self.assertTrue(any(d["id"] == dup_a["id"] for d in disabled))
                    # Disabled lesson MUST NOT be injected into active advisory context!
                    adv = shared.build_per_turn_advisory_context(provider="codex", user_query="belgeleri özetle")
                    self.assertNotIn(dup_a["id"], adv["lesson_ids"])
                finally:
                    br.close()
            finally:
                store.close()

    def test_2_dynamic_multi_source_rd_novelty_filter_and_diversification(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Create fake repo root with installed computer-use-linux v0.7.67
            (tmp_path / ".tools" / "computer-use").mkdir(parents=True)
            (tmp_path / ".tools" / "computer-use" / "current").write_text("v0.7.67\n", encoding="utf-8")

            store = LearningStore(tmp_path / "learning.sqlite3")
            store.update_settings(enabled=True, self_improvement_research=True, research_frequency="daily")
            try:
                # 1. Seed a desktop screenshot/failure hotspot -> planner must prioritize failure_driven dynamic topic!
                store.record_episode(
                    provider="antigravity_acp", model_id="gemini", mode="advice",
                    goal_signature="Masaüstü penceresinde ayar düğmesini bul",
                    domain_tags=["desktop"],
                    tool_chain=[{"cap": "desktop.screenshot", "ok": True}],
                    superseded_failures=[{"cap": "desktop.click", "category": "tool_error"}],
                    applied_lesson_ids=[], outcome_class="recovered_success",
                    verified=True, duration_ms=9200, screenshots_count=3,
                )
                agenda = build_dynamic_research_agenda(store, tmp_path, recent_runs=[])
                self.assertGreaterEqual(len(agenda), 5)
                self.assertEqual(agenda[0].category, "failure_driven")

                # 2. Multi-source parsers work cleanly
                papers = parse_arxiv_atom(_SAMPLE_ARXIV_XML)
                self.assertEqual(len(papers), 1)
                self.assertTrue(papers[0]["url"].startswith("https://arxiv.org/abs/"))
                repos = summarize_github_comparison(_SAMPLE_GH_SEARCH)
                self.assertEqual(len(repos), 2)
                self.assertEqual(repos[0]["license"], "MIT")
                pkg = summarize_pypi_package(_SAMPLE_PYPI, installed_ver="1.2.1")
                self.assertTrue(pkg["is_newer"])
                self.assertFalse(version_is_newer("v0.7.67", "v0.7.67"))
                self.assertTrue(version_is_newer("v0.7.68", "v0.7.67"))

                # 3. Already-installed version check -> status='no_new_gain' and ZERO fake lesson created!
                same_ver_rs = AutonomousResearchService(
                    store,
                    repo_root=tmp_path,
                    fetcher=lambda _u: {
                        "tag_name": "v0.7.67",
                        "published_at": "2026-12-02T10:00:00Z",
                        "html_url": "https://github.com/agent-sh/computer-use-linux/releases/tag/v0.7.67",
                    },
                )
                r_same = same_ver_rs.run_cycle(
                    topic_key="computer_use_wayland_releases",
                    workload_mode="idle", cpu_pct=5.0, ram_pct=25.0, force_manual=True,
                )
                self.assertTrue(r_same["ok"])
                self.assertFalse(r_same["novel_gain"])
                self.assertEqual(r_same["status"], "no_new_gain")
                self.assertEqual(r_same["learned_lesson_ids"], [], "Already-installed version must NOT create a new lesson!")

                # 4. Real multi-source scientific + GitHub comparative run -> creates ACTIVE lesson automatically!
                multi_rs = AutonomousResearchService(
                    store,
                    repo_root=tmp_path,
                    fetcher=lambda u: _SAMPLE_PYPI if "pypi.org" in u else _SAMPLE_GH_SEARCH,
                    text_fetcher=lambda _u: _SAMPLE_ARXIV_XML,
                )
                r_dyn1 = multi_rs.run_cycle(workload_mode="idle", cpu_pct=5.0, ram_pct=25.0, force_manual=True)
                self.assertTrue(r_dyn1["ok"])
                self.assertTrue(r_dyn1["novel_gain"])
                self.assertGreaterEqual(len(r_dyn1["sources"]), 2)
                self.assertTrue(any(s.get("kind") == "Bilimsel Makale" for s in r_dyn1["sources"]))
                self.assertTrue(any(s.get("kind") == "GitHub Karşılaştırması" for s in r_dyn1["sources"]))
                self.assertEqual(len(r_dyn1["learned_lesson_ids"]), 1)
                # Newly learned research lesson MUST be active immediately (no manual approval wall!)
                active_lessons = store.list_lessons(status="active")
                self.assertTrue(any(les["id"] == r_dyn1["learned_lesson_ids"][0] for les in active_lessons))

                # 5. Next research cycle diversifies to a DIFFERENT topic & category!
                r_dyn2 = multi_rs.run_cycle(workload_mode="idle", cpu_pct=5.0, ram_pct=25.0, force_manual=True)
                self.assertTrue(r_dyn2["ok"])
                self.assertNotEqual(r_dyn1["topic_key"], r_dyn2["topic_key"])
            finally:
                store.close()

    def test_3_research_management_ui_fields_and_24_48h_honest_observation(self):
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "learning.sqlite3")
            store.update_settings(enabled=True, self_improvement_research=True, research_frequency="daily")
            obs = LearningObservationTracker(store)
            try:
                # 1. Fresh observation tracker is strictly honest (never pretends 24h elapsed!)
                s0 = obs.summarize()
                self.assertFalse(s0["active"])
                self.assertFalse(s0["ready_for_24h_verdict"])
                self.assertFalse(s0["ready_for_48h_verdict"])

                # Record real sample now -> still NOT ready for 24h!
                obs.record_sample(event_kind="turn_completed", duration_ms=1200, quota_used_pct=0.0)
                s1 = obs.summarize()
                self.assertTrue(s1["active"])
                self.assertEqual(s1["sample_count"], 1)
                self.assertFalse(s1["ready_for_24h_verdict"])
                self.assertIn("süre henüz dolmadı", s1["status_tr"])

                # 2. Bridge exposes last_success_tr, last_attempt_tr, daily_quota_label_tr, and observationSummary
                rs = AutonomousResearchService(
                    store,
                    fetcher=lambda _u: _SAMPLE_GH_SEARCH,
                    text_fetcher=lambda _u: _SAMPLE_ARXIV_XML,
                )
                rs.run_cycle(workload_mode="idle", cpu_pct=5.0, ram_pct=25.0, force_manual=True)
                br = LearningCenterBridge(store, researcher=rs, quota_pct_getter=lambda: 77.0, workload_getter=lambda: ("idle", 5.0, 25.0))
                try:
                    st = br.researchStatus
                    self.assertTrue(st["last_success_tr"])
                    self.assertTrue(st["last_attempt_tr"])
                    self.assertIn("Günlük kullanılan kota:", st["daily_quota_label_tr"])
                    self.assertTrue(br.observationSummary["active"])
                    self.assertFalse(br.observationSummary["ready_for_24h_verdict"])
                finally:
                    br.close()
            finally:
                store.close()

    def test_4_live_repo_source_audit_and_installed_stack_inspection(self):
        repo_root = Path(__file__).resolve().parents[1]
        stack = inspect_installed_stack(repo_root)
        self.assertIn("kernel", stack)
        self.assertIn("components", stack)
        audit = inspect_jarvis_source_code(repo_root)
        self.assertGreater(audit["files_scanned"], 20)
        # Ensure immutable security files are NEVER flagged as refactoring targets
        for hs in audit["hotspots"]:
            self.assertNotIn("security_policy.py", hs["file"])
            self.assertNotIn("permissions.py", hs["file"])


if __name__ == "__main__":
    unittest.main()
