"""Deterministic unit & regression tests for Dec 21 fixes:
- HATA 2: Independent task lifecycle, TurnRelation classifier, TaskContextStore rotation/isolation,
  checkpoint goal isolation, AuthorizationEngine scope isolation, and runtime telemetry/monitor reset parity.
- HATA 3: Approval-waiting state machine (`awaiting_approval` / `awaiting_authorization`),
  preview-only tool exclusion from `completed_changes`, safe non-echo Turkish approval guidance,
  and transparency summary checkpoint-goal filtering (`can_resume=False`, `show_resume_actions=False`).
- HATA 1 (multi-approval ambiguity): fail-closed `approval_id=""` when >1 approvals are pending in both
  `CodexNativeRuntime` and `YaverCoreMcpServer`.
- HATA 5 (local fast path + TTS): zero-LLM R0 Turkish local time/date routing with strict negative guards,
  and 75-char early first-segment emission in `StreamingSpeechSegmenter`.
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from yaver_linux.agent.acp_runtime import AntigravityAcpRuntime
from yaver_linux.agent.app_install import AppInstallService
from yaver_linux.agent.authorization import AuthorizationEngine
from yaver_linux.agent.codex_runtime import CodexAppServerRuntime
from yaver_linux.agent.continuation import (
    CompletionLedger,
    TurnRelation,
    assess_turn_completion,
    classify_turn_relation,
)
from yaver_linux.agent.contracts import RiskLevel, TrustBoundary
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.runtime import PendingToolApproval, RuntimeToolRecord
from yaver_linux.agent.task_context import TaskContextStore
from yaver_linux.agent.turn_outcome import (
    assess_turn_outcome,
    build_task_transparency_summary,
)
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer, _PendingMcpWaiter
from yaver_linux.local_router import classify_local_capability
from yaver_linux.local_system import (
    classify_local_query,
    execute_local_query,
    format_local_datetime,
    valid_aspect,
)
from yaver_linux.rich_content import StreamingSpeechSegmenter
from yaver_linux.security import Mode


def _rec(
    capability: str,
    *,
    ok: bool = True,
    verified: bool | None = True,
    denied: bool = False,
    data: dict | None = None,
    summary: str = "",
) -> RuntimeToolRecord:
    return RuntimeToolRecord(
        call_id=f"c-{capability}",
        capability=capability,
        tool_name=capability.replace(".", "_"),
        namespace="mcp_core",
        ok=ok,
        verified=verified,
        denied=denied,
        data=dict(data or {}),
        summary_tr=summary,
    )


def _extract_context_payload(wrapped: str) -> dict:
    lines = [ln for ln in wrapped.splitlines() if ln.strip().startswith("{")]
    return json.loads(lines[0])


class TurnRelationAndTaskLifecycleTests(unittest.TestCase):
    def test_turn_relation_classifier_general_turkish_classes(self) -> None:
        # 1. Cancel when active/pending/checkpoint exists
        rel_cancel = classify_turn_relation("iptal et", active_turn_running=True)
        self.assertEqual(rel_cancel.kind, "cancel")
        self.assertEqual(classify_turn_relation("vazgeçtim", pending_approval=True).kind, "cancel")
        self.assertEqual(classify_turn_relation("boşver", has_resumable_checkpoint=True).kind, "cancel")
        # Independent command mentioning 'durdur' with an object is NOT a task cancellation
        rel_obj = classify_turn_relation("bluetooth servisini durdur", last_task_status="completed", active_goal="Not oluştur")
        self.assertEqual(rel_obj.kind, "new_independent_task")

        # 2. Approval / collaboration reply vs independent action during pending decision
        self.assertEqual(classify_turn_relation("evet", pending_approval=True).kind, "approval_reply")
        self.assertEqual(classify_turn_relation("onaylıyorum", pending_approval=True).kind, "approval_reply")
        self.assertEqual(classify_turn_relation("2", pending_collaboration=True).kind, "approval_reply")
        self.assertEqual(classify_turn_relation("birinci seçenek", pending_collaboration=True).kind, "approval_reply")
        # Independent action verb+object while approval is open -> new_independent_task
        self.assertEqual(
            classify_turn_relation("disk alanını kontrol et", pending_approval=True).kind,
            "new_independent_task",
        )
        self.assertEqual(
            classify_turn_relation("saat kaç", pending_approval=True).kind,
            "new_independent_task",
        )

        # 3. Active task follow-ups (explicit continue, redirect prefix, anaphoric, concise refinement)
        r_cont = classify_turn_relation("devam et", last_task_status="partial", active_goal="Belge hazırla")
        self.assertEqual(r_cont.kind, "active_task_followup")
        self.assertTrue(r_cont.explicit_continuation)

        r_redir = classify_turn_relation("Yönlendir: koyu tema yerine açık tema kullan", active_turn_running=True)
        self.assertEqual(r_redir.kind, "active_task_followup")
        self.assertTrue(r_redir.explicit_continuation)

        r_anaph = classify_turn_relation("bunu Türkçe yap", last_task_status="completed", active_goal="Özet yaz")
        self.assertEqual(r_anaph.kind, "active_task_followup")
        self.assertTrue(r_anaph.anaphoric)

        r_short = classify_turn_relation("kısalt", last_task_status="completed", active_goal="Özet yaz")
        self.assertEqual(r_short.kind, "active_task_followup")
        self.assertTrue(r_short.anaphoric)

        r_rep = classify_turn_relation(
            "yerine sade başlık kullan",
            last_task_status="completed",
            active_goal="Metni düzenle",
        )
        self.assertEqual(r_rep.kind, "active_task_followup")

        # 4. Fail-closed to new_independent_task when previous task completed/cancelled and no strong tie
        r_new1 = classify_turn_relation("hava nasıl", last_task_status="completed", active_goal="Metni düzenle")
        self.assertEqual(r_new1, TurnRelation(kind="new_independent_task", reason="previous_task_completed"))
        r_new2 = classify_turn_relation("yeni bir dosya oluştur", last_task_status="cancelled", active_goal="Eski iş")
        self.assertEqual(r_new2.kind, "new_independent_task")

    def test_three_consecutive_independent_tasks_isolate_active_state_and_archive(self) -> None:
        with tempfile.TemporaryDirectory(prefix="yaver-lifecycle-") as td:
            store = TaskContextStore(Path(td) / "ctx.db")
            cid = "conv-3tasks"
            task_ids: list[str] = []

            for i in range(1, 5):
                store.begin_run(
                    cid,
                    run_id=f"run-{i}",
                    request=f"Bağımsız görev numara {i}",
                    mode="Root",
                    new_task=(i > 1),
                )
                doc_active = store.get_context(cid)
                assert doc_active is not None
                task_ids.append(doc_active["active_task_id"])
                # Previous task's active execution fields must NOT bleed into the newly started task
                self.assertEqual(doc_active["verified_actions"], [])
                self.assertEqual(doc_active["active_target"], {})
                self.assertEqual(doc_active["user_corrections"], [])
                self.assertEqual(doc_active["completed_subtasks"], [])
                self.assertEqual(doc_active["pending_subgoals"], [])
                self.assertEqual(doc_active["failed_attempts"], [])
                self.assertFalse(doc_active["active_task_closed"])

                store.finish_run(
                    cid,
                    run_id=f"run-{i}",
                    request=f"Bağımsız görev numara {i}",
                    outcome_class="first_attempt_success",
                    final_answer_tr=f"Görev {i} tamamlandı.",
                    mode="Root",
                    verified_actions=[{"capability": "files.write_text", "target": f"f{i}.txt", "summary_tr": f"f{i} yazıldı"}],
                    active_target={"app": f"app-{i}", "window_title": f"Pencere {i}"},
                    user_corrections=[f"Düzeltme {i}"],
                    completed_subtasks=[f"Alt adım {i}"],
                    pending_subgoals=[f"Eski bekleyen {i}"],
                )
                doc_done = store.get_context(cid)
                assert doc_done is not None
                self.assertTrue(doc_done["active_task_closed"])
                self.assertEqual(doc_done["pending_subgoals"], [])

            # Each independent task received a unique active_task_id; archive is bounded to last 3 closed tasks
            self.assertEqual(len(set(task_ids)), 4)
            final_doc = store.get_context(cid)
            assert final_doc is not None
            self.assertEqual(len(final_doc["archived_tasks"]), 3)
            self.assertEqual(final_doc["archived_tasks"][-1]["goal"], "Bağımsız görev numara 3")

            # build_prompt_context on closed task with a new independent request does NOT leak closed active fields
            for compact in (True, False):
                wrapped, _meta = store.build_prompt_context(
                    cid,
                    current_request="Sıcaklıkları kontrol et",
                    compact=compact,
                    task_relation="new_independent_task",
                )
                payload = _extract_context_payload(wrapped)
                self.assertEqual(payload["intent_hint"], "new_independent_task")
                self.assertNotIn("verified_actions", payload)
                self.assertNotIn("active_target", payload)
                self.assertNotIn("completed_subtasks", payload)
                self.assertNotIn("user_corrections", payload)
                self.assertNotIn("pending_subgoals", payload)

    def test_checkpoint_isolation_on_distinct_goals(self) -> None:
        with tempfile.TemporaryDirectory(prefix="yaver-cp-iso-") as td:
            root = Path(td)
            f1 = root / "eski_rapor.md"
            f1.write_text("eski", encoding="utf-8")
            store = TaskContextStore(root / "ctx.db")

            cp1 = store.save_checkpoint(
                "conv-cp",
                goal="Donanım raporunu Markdown dosyasına kaydet",
                status="partial",
                completed_steps=["Veriler toplandı"],
                verified_artifacts=[str(f1)],
                written_files=[str(f1)],
                completed_side_effects=[{"action": "files.write_text", "target": str(f1), "summary_tr": "eski yazıldı"}],
                failed_methods=[{"method": "browser.click", "error_tr": "yok"}],
            )

            # Even if caller accidentally passes old checkpoint_id for a totally different goal, NEVER merge old state!
            cp2 = store.save_checkpoint(
                "conv-cp",
                goal="Ağ bağlantısı ve DNS durumunu incele",
                checkpoint_id=cp1["checkpoint_id"],
                status="partial",
                completed_steps=["Ağ arayüzü okundu"],
            )
            self.assertNotEqual(cp2["checkpoint_id"], cp1["checkpoint_id"])
            self.assertEqual(cp2["completed_steps"], ["Ağ arayüzü okundu"])
            self.assertEqual(cp2["verified_artifacts"], [])
            self.assertEqual(cp2["written_files"], [])
            self.assertEqual(cp2["completed_side_effects"], [])
            self.assertEqual(cp2["failed_methods"], [])

            # Updating the SAME checkpoint with matching/empty goal still merges cleanly
            cp1_updated = store.save_checkpoint(
                "conv-cp",
                checkpoint_id=cp1["checkpoint_id"],
                status="partial",
                completed_steps=["Doğrulama yapıldı"],
            )
            self.assertEqual(cp1_updated["checkpoint_id"], cp1["checkpoint_id"])
            self.assertIn("Veriler toplandı", cp1_updated["completed_steps"])
            self.assertIn("Doğrulama yapıldı", cp1_updated["completed_steps"])

    def test_authorization_scope_isolation_for_new_independent_task(self) -> None:
        with tempfile.TemporaryDirectory(prefix="yaver-auth-iso-") as td:
            eng = AuthorizationEngine(db_path=Path(td) / "auth.sqlite3")
            s1 = eng.begin_task_scope(
                conversation_id="conv-auth",
                user_query="Modem 192.168.1.1 arayüzünü incele ve rapor.md dosyasını düzenle",
                mode=Mode.ROOT,
                origin=TrustBoundary.USER,
            )
            assert s1 is not None
            self.assertIn("local_device", s1.allowed_domains)
            self.assertIn("rapor.md", s1.target_hints)

            # Follow-up keeps previous domains & hints
            s_follow = eng.begin_task_scope(
                conversation_id="conv-auth",
                user_query="Başlığı da düzelt",
                mode=Mode.ROOT,
                origin=TrustBoundary.USER,
                is_followup=True,
            )
            assert s_follow is not None
            self.assertIn("local_device", s_follow.allowed_domains)
            self.assertIn("rapor.md", s_follow.target_hints)

            # New independent task (`is_followup=False`) gets a completely clean scope!
            s_new = eng.begin_task_scope(
                conversation_id="conv-auth",
                user_query="Sadece notlar.txt dosyasını oku",
                mode=Mode.ROOT,
                origin=TrustBoundary.USER,
                is_followup=False,
            )
            assert s_new is not None
            self.assertNotIn("local_device", s_new.allowed_domains)
            self.assertNotIn("rapor.md", s_new.target_hints)
            self.assertEqual(s_new.instruction_text, "Sadece notlar.txt dosyasını oku")
            self.assertIn("notlar.txt", s_new.target_hints)

    def test_runtime_clear_turn_telemetry_resets_strategy_monitor_across_providers(self) -> None:
        fake_agent = SimpleNamespace(registry=CapabilityRegistry())
        codex_rt = CodexAppServerRuntime(provider=None, agent_service=fake_agent)
        self.addCleanup(codex_rt.close)
        codex_rt._strategy_monitor.observe("files.read_text", {"ok": False, "error": "err"}, arguments_digest="d1", read_only=True)
        self.assertGreater(len(codex_rt._strategy_monitor.export_failed_methods()), 0)
        codex_rt.clear_turn_telemetry()
        self.assertEqual(codex_rt._strategy_monitor.export_failed_methods(), [])

        acp_rt = AntigravityAcpRuntime(provider=None, agent_service=fake_agent)
        acp_rt.mcp._strategy_monitor.observe("web.search", {"ok": False, "error": "timeout"}, arguments_digest="d2", read_only=True)
        self.assertGreater(len(acp_rt.mcp._strategy_monitor.export_failed_methods()), 0)
        acp_rt.clear_turn_telemetry()
        self.assertEqual(acp_rt.mcp._strategy_monitor.export_failed_methods(), [])


class ApprovalStateMachineAndMultiApprovalTests(unittest.TestCase):
    def test_prepare_system_update_sets_awaiting_approval_and_safe_guidance(self) -> None:
        class _FakeAlpm:
            def __init__(self, preview_database=None):
                pass

            def prepare(self, op, pkg):
                return [{"name": "linux", "old": "6.12.1", "new": "6.12.2", "download": 1024 * 1024 * 50}]

            def close(self):
                pass

        triggered: list[tuple] = []

        class _FakePkgSvc:
            def prepare(self, op, pkg, provider, direct_polkit=False):
                triggered.append((op, pkg, provider, direct_polkit))

        svc = AppInstallService(package_service=_FakePkgSvc(), gui_invoke=lambda fn: fn())
        with patch("yaver_linux.actions.native_alpm.Alpm", _FakeAlpm), \
             patch("yaver_linux.actions.package_worker.refresh_preview", return_value=True), \
             patch("yaver_linux.actions.package_worker.backup_inventory", return_value="Snapper etkin"):
            res = svc.prepare_system_update(mode_value="Root", preview_only=False, user_request="Sistemi güncelle")

        self.assertTrue(res["ok"])
        self.assertFalse(res["executed"])
        self.assertTrue(res["authorization_required"])
        self.assertTrue(res["awaiting_approval"])
        self.assertTrue(res["ui_approval_card_opened"])
        # Must NOT contain raw self-echo trigger phrases in summary
        self.assertNotIn("'onaylıyorum'", res["summary"])
        self.assertNotIn("'güncellemeyi başlat'", res["summary"])
        self.assertEqual(len(triggered), 1)

        # Feed tool record into turn_outcome & continuation: MUST be awaiting_approval, 0 changes, can_resume=False!
        rec = _rec("packages.prepare_system_update", ok=True, verified=True, data=res, summary=res["summary"])
        outcome = assess_turn_outcome([rec], is_read_only=lambda _c: False)
        self.assertEqual(outcome.status, "awaiting_approval")
        self.assertEqual(outcome.completed_changes, 0)

        summary = outcome.build_transparency_summary(
            records=[rec],
            is_read_only=lambda _c: False,
            answer="Güncelleme önizlemesi hazırlandı; onay kartından inceleyebilirsin.",
            current_goal="Sistemi güncelle",
        )
        self.assertEqual(summary["status"], "awaiting_approval")
        self.assertEqual(summary["status_label_tr"], "Onay bekliyor")
        self.assertFalse(summary["can_resume"])
        self.assertFalse(summary["show_resume_actions"])
        self.assertFalse(summary["has_side_effects"])

        # Continuation must stop with reason="awaiting_approval" (never force partial continuation!)
        dec_fn = assess_turn_completion("Önizleme açıldı.", [rec], user_prompt="Sistemi güncelle")
        self.assertFalse(dec_fn.should_continue)
        self.assertTrue(dec_fn.blocker_detected)
        self.assertEqual(dec_fn.reason, "awaiting_approval")

        ledger = CompletionLedger(user_prompt="Sistemi güncelle")
        dec_led = ledger.evaluate("Önizleme açıldı.", [rec], is_read_only=lambda _c: False)
        self.assertFalse(dec_led.should_continue)
        self.assertTrue(dec_led.blocker_detected)
        self.assertEqual(dec_led.reason, "awaiting_approval")

    def test_transparency_summary_labels_and_unrelated_checkpoint_filtering(self) -> None:
        old_cp = {
            "checkpoint_id": "cp-old-1",
            "goal": "PDF raporunu oluştur ve kaydet",
            "status": "partial",
            "completed_steps": ["Eski PDF verileri toplandı"],
            "pending_steps": ["Eski PDF doğrulanacak"],
        }
        # 1. awaiting_authorization & running statuses never become 'partial'
        auth_sum = build_task_transparency_summary(
            status="awaiting_authorization",
            checkpoint=old_cp,
            current_goal="Sistem güncellemelerini kontrol et",
        )
        self.assertEqual(auth_sum["status"], "awaiting_authorization")
        self.assertEqual(auth_sum["status_label_tr"], "Yetkilendirme bekleniyor")
        self.assertFalse(auth_sum["can_resume"])
        self.assertFalse(auth_sum["show_resume_actions"])
        self.assertEqual(auth_sum["completed_steps"], [])

        run_sum = build_task_transparency_summary(
            status="running",
            checkpoint=old_cp,
            current_goal="Sistem güncellemelerini kontrol et",
        )
        self.assertEqual(run_sum["status"], "running")
        self.assertEqual(run_sum["status_label_tr"], "Çalışıyor")
        self.assertFalse(run_sum["can_resume"])
        self.assertFalse(run_sum["show_resume_actions"])
        self.assertEqual(run_sum["completed_steps"], [])

    def test_prepare_install_and_uninstall_awaiting_approval_flags(self) -> None:
        svc = AppInstallService()
        pacman_si_out = (
            "Repository      : extra\n"
            "Name            : cowsay\n"
            "Version         : 3.04-2\n"
            "Download Size   : 20.0 KiB\n"
            "Installed Size  : 60.0 KiB\n"
            "Depends On      : perl\n"
        )
        with patch("yaver_linux.actions.package_worker.installed_preview", return_value=None), \
             patch("yaver_linux.agent.app_install.run_safe_argv", return_value={"exit_code": 0, "output": pacman_si_out}):
            res_install = svc.prepare_secure_install("cowsay", mode_value="Root", preview_only=False)
            self.assertTrue(res_install["ok"])
            self.assertFalse(res_install["executed"])
            self.assertTrue(res_install["awaiting_approval"])
            self.assertNotIn("'onaylıyorum'", res_install["summary"])

            res_prev = svc.prepare_secure_install("cowsay", mode_value="Root", preview_only=True)
            self.assertTrue(res_prev["ok"])
            self.assertFalse(res_prev["executed"])
            self.assertFalse(res_prev["awaiting_approval"])

    def test_multi_approval_empty_id_fails_closed_in_codex_and_mcp(self) -> None:
        fake_agent = SimpleNamespace(registry=CapabilityRegistry())

        def _make_ap(aid: str, cap: str) -> PendingToolApproval:
            return PendingToolApproval(
                approval_id=aid,
                req_id=aid,
                call_id=f"c-{aid}",
                thread_id="th-1",
                turn_id="tu-1",
                conversation_id="conv-1",
                capability=cap,
                title_tr=f"İşlem {aid}",
                summary_tr=f"Özet {aid}",
                risk=RiskLevel.MEDIUM,
                params={},
                plan=SimpleNamespace(),
                digest=f"dig-{aid}",
            )

        # 1. CodexAppServerRuntime
        codex = CodexAppServerRuntime(provider=None, agent_service=fake_agent)
        self.addCleanup(codex.close)
        ap1 = _make_ap("ap-1", "files.write_text")
        ap2 = _make_ap("ap-2", "files.trash")
        codex._pending_approvals["ap-1"] = ap1
        # Single pending approval: empty approval_id selects it
        self.assertIs(codex._select_pending_locked(""), ap1)
        # Multiple pending approvals: empty approval_id MUST fail closed (None / False)!
        codex._pending_approvals["ap-2"] = ap2
        self.assertIsNone(codex._select_pending_locked(""))
        self.assertFalse(codex.approve_pending(""))
        self.assertFalse(codex.reject_pending(""))
        # Explicit approval_id still selects the exact target
        self.assertIs(codex._select_pending_locked("ap-2"), ap2)

        # 2. YaverCoreMcpServer (Antigravity ACP path)
        mcp = YaverCoreMcpServer(agent_service=fake_agent)
        w1 = _PendingMcpWaiter(approval=ap1, event=threading.Event())
        w2 = _PendingMcpWaiter(approval=ap2, event=threading.Event())
        mcp._waiters["ap-1"] = w1
        self.assertIs(mcp._select_waiter_locked(""), w1)
        mcp._waiters["ap-2"] = w2
        self.assertIsNone(mcp._select_waiter_locked(""))
        self.assertFalse(mcp.approve_pending(""))
        self.assertFalse(mcp.reject_pending(""))
        self.assertIs(mcp._select_waiter_locked("ap-2"), w2)


class LocalTimeDateAndEarlySpeechTests(unittest.TestCase):
    def test_local_time_and_date_positive_routing_and_turkish_format(self) -> None:
        self.assertTrue(valid_aspect("time"))
        self.assertTrue(valid_aspect("date"))
        self.assertTrue(valid_aspect("datetime"))

        for q in ("saat kaç", "Saat kaç?", "şu an saat kaç", "Yaver, saat kaç?", "şimdi saat kaç oldu"):
            r_cap = classify_local_capability(q, provider_connected=True)
            self.assertIsNotNone(r_cap, f"Expected local route for {q!r}")
            assert r_cap is not None
            self.assertEqual(r_cap.capability, "system.local")
            self.assertEqual(r_cap.params, {"aspect": "time"})
            self.assertEqual(classify_local_query(q), ("system.local", {"aspect": "time"}))

        for q in ("bugün tarih ne", "ayın kaçı", "hangi gündeyiz", "bugün günlerden ne", "Bugünün tarihi nedir?"):
            r_cap = classify_local_capability(q, provider_connected=True)
            self.assertIsNotNone(r_cap, f"Expected local route for {q!r}")
            assert r_cap is not None
            self.assertEqual(r_cap.capability, "system.local")
            self.assertEqual(r_cap.params, {"aspect": "date"})

        fixed_dt = datetime(2026, 12, 21, 13, 15, 0)
        self.assertEqual(format_local_datetime("time", fixed_dt), "Saat 13:15.")
        self.assertEqual(format_local_datetime("date", fixed_dt), "Bugün 21 Aralık 2026 Pazartesi.")
        with patch("yaver_linux.local_system.datetime") as mock_dt:
            mock_dt.now.return_value = fixed_dt
            self.assertEqual(execute_local_query("time"), "Saat 13:15.")
            self.assertEqual(execute_local_query("date"), "Bugün 21 Aralık 2026 Pazartesi.")

    def test_local_time_date_defers_foreign_cities_events_history_and_compounds_to_model(self) -> None:
        must_defer = [
            "Tokyo'da saat kaç",
            "Londra'da saat kaç?",
            "New York saati kaç",
            "UTC saat kaç",
            "bugün toplantım var mı",
            "takvimimde bugün ne var",
            "bugün tarihte ne oldu",
            "İstanbul'un fethi tarihi ne",
            "saat kaç ve hava nasıl",
            "bugün tarih ne ve döviz kuru kaç",
            "yarın ayın kaçı",
        ]
        for q in must_defer:
            self.assertIsNone(
                classify_local_capability(q, provider_connected=True),
                f"MUST defer to model, not capture locally: {q!r}",
            )
            self.assertIsNone(
                classify_local_query(q),
                f"classify_local_query MUST defer to model: {q!r}",
            )

    def test_streaming_speech_segmenter_early_cut_at_75_chars(self) -> None:
        seg = StreamingSpeechSegmenter()
        # 84 chars (> 75, < 110) with a comma after char 36 -> must emit first chunk immediately!
        opening = (
            "Sistem güncelleme önizlemesi hazırlandı, "
            "şimdi detayları aşağıda tek tek inceleyebilir"
        )
        self.assertGreaterEqual(len(opening), 75)
        self.assertLess(len(opening), 110)
        emitted = seg.feed(opening)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0], "Sistem güncelleme önizlemesi hazırlandı,")
        rest = seg.finish()
        self.assertEqual(len(rest), 1)
        self.assertIn("inceleyebilir", rest[0])


if __name__ == "__main__":
    unittest.main()
