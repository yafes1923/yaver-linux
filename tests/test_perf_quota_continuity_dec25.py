"""KM-4 regression tests: Performance/Quota Optimization (Phase 5) & Task Continuity Hardening (Phase 7)."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import socket
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QBuffer, QCoreApplication, QIODevice, QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter

from yaver_linux import workload_state
from yaver_linux.actions.store import TaskStore
from yaver_linux.actions.workflow import Step, WorkflowEngine, make_workflow
from yaver_linux.agent import guardian_scan_worker, guardian_scanner, ocr
from yaver_linux.agent.continuation import (
    STEP_STATUS_BELIRSIZ,
    STEP_STATUS_BITTI,
    STEP_STATUS_KALAN,
    CompletionLedger,
    assess_turn_completion,
    build_continuation_context_from_checkpoint,
    build_step_ledger,
)
from yaver_linux.agent.local_fast_path import classify_desktop_fast_path, execute_desktop_fast_path
from yaver_linux.agent.runtime import RuntimeToolRecord
from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor, suggest_alternative_method
from yaver_linux.agent.task_context import (
    TaskContextStore,
    build_user_recovery_options,
    verify_resume_preconditions,
)
from yaver_linux.agent.turn_outcome import build_task_transparency_summary, summarize_step_ledger
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.jobs import JsonWorker
from yaver_linux.local_router import classify_local_capability
from yaver_linux.network.services import PinnedHTTPS
from yaver_linux.preferences import Preferences
from yaver_linux.providers import free_api
from yaver_linux.providers.fallback import (
    MAX_FALLBACK_HOPS,
    FallbackContext,
    choose_fallback,
    choose_reliable_recovery,
)
from yaver_linux.providers.openai_api import MAX_NETWORK_RETRIES, OpenAIProvider
from yaver_linux.providers.quota_state import bounded_retry_plan
from yaver_linux.security import Mode


def _rec(cap: str, *, ok: bool = True, verified: bool | None = None, denied: bool = False,
         summary: str = "", data: dict | None = None, targets: tuple[str, ...] = (),
         produced: tuple[str, ...] = ()) -> RuntimeToolRecord:
    return RuntimeToolRecord(
        call_id=f"c-{cap}",
        tool_name=cap.replace(".", "_"),
        namespace=cap.split(".", 1)[0],
        capability=cap,
        ok=ok,
        verified=verified,
        denied=denied,
        summary_tr=summary or cap,
        data=dict(data or {}),
        targets=targets,
        produced_targets=produced,
    )


def _dummy_png(w: int = 320, h: int = 120) -> bytes:
    _ = QGuiApplication.instance() or QGuiApplication([])
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor("#ffffff"))
    p = QPainter(img)
    p.setPen(QColor("#111111"))
    p.drawText(QRect(20, 20, w - 40, 40), Qt.AlignmentFlag.AlignLeft, "Kaydet")
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    data = bytes(buf.data())
    buf.close()
    return data


class FastPathAndQuotaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def test_local_fast_path_resolves_system_and_desktop_queries_with_zero_llm(self) -> None:
        for q in ("yaver durumu", "yaver sağlık kontrolü", "RAM kullanımı ne kadar?", "saat kaç"):
            route = classify_local_capability(q, provider_connected=True, mode_is_root=True)
            self.assertIsNotNone(route, q)
        # Compound / reasoning / action prompts must NOT be hijacked by local fast-path
        for q in ("yaver ve firefox arasındaki fark nedir?", "yaver ayarlarını güncelle"):
            self.assertIsNone(classify_local_capability(q, provider_connected=True, mode_is_root=True), q)

        backend = SimpleNamespace(
            list_windows=lambda: {"ok": True, "windows": [{"window_id": 1, "title": "Dolphin", "app_id": "dolphin", "focused": True}]},
            focused_window=lambda fresh=True: {"ok": True, "window": {"window_id": 1, "title": "Dolphin", "app_id": "dolphin", "pid": 42}},
        )
        agent = SimpleNamespace(desktop=SimpleNamespace(desktop_backend=backend), kde_personalize=None, mode="root")
        for prompt, expected_kind in (
            ("açık pencereler neler", "list_windows"),
            ("odaktaki pencere hangisi", "focused_window"),
            ("ekran paylaşımı açık mı", "desktop_status"),
        ):
            fp = classify_desktop_fast_path(prompt, mode_is_root=True, desktop_control_active=False)
            self.assertIsNotNone(fp)
            self.assertEqual(fp.kind, expected_kind)
            out = execute_desktop_fast_path(fp, agent)
            self.assertIsNotNone(out)
            self.assertEqual(out[2].get("llm_calls"), 0)

    def test_retry_bounds_and_no_paid_fallback(self) -> None:
        # quota_state bounded_retry_plan
        self.assertEqual(bounded_retry_plan(0, category="network"), (True, 0.25))
        self.assertEqual(bounded_retry_plan(1, category="timeout"), (True, 0.5))
        self.assertEqual(bounded_retry_plan(2, category="network"), (False, 0.0))
        for bad_cat in ("model_quota", "model_auth", "model_access", "invalid_request", "model_rate_limit"):
            self.assertEqual(bounded_retry_plan(0, category=bad_cat), (False, 0.0))

        # free_api bounded retry: 5xx/network <= 2; never 401/402/403/404/429
        self.assertTrue(free_api.can_retry_free_request(0, status=503)[0])
        self.assertTrue(free_api.can_retry_free_request(1, error_category="network")[0])
        self.assertFalse(free_api.can_retry_free_request(2, status=503)[0])
        for st in (401, 402, 403, 404, 429):
            self.assertFalse(free_api.can_retry_free_request(0, status=st)[0])

        # fallback max hops & never paid fallback without explicit consent
        ctx = FallbackContext(
            enabled=True,
            order=["codex", "antigravity_acp", "openai_api"],
            allow_paid_api=False,
            current_provider="antigravity_acp",
            tried_providers={"codex"},
            mutating_actions=[],
            manual_disconnect={},
            codex_available=True,
            codex_provider=SimpleNamespace(failure_category="", _rate_limits={}),
            acp_available=True,
            acp_provider=SimpleNamespace(quota_left=lambda: {}, _model_quota_limits={}),
            acp_models=[{"id": "gemini-4-hydrogen-medium"}],
            openai_api_configured=True,
            openai_api_provider=SimpleNamespace(usage_summary=lambda: {"budget_exceeded": False, "budget_usd": 4.84}),
        )
        d = choose_fallback(ctx)
        self.assertFalse(d.should_fallback)
        self.assertIn("openai_api", d.skipped)

        # Exceeding MAX_FALLBACK_HOPS stops fallback cleanly
        ctx_hops = FallbackContext(**{**ctx.__dict__, "tried_providers": {"codex", "other_1"}, "allow_paid_api": True})
        d_hops = choose_fallback(ctx_hops)
        self.assertFalse(d_hops.should_fallback)
        self.assertIn(str(MAX_FALLBACK_HOPS), d_hops.reason)

        # Recovery from free service never picks paid openai_api
        rec_ctx = FallbackContext(
            enabled=True,
            order=["openai_api", "codex", "antigravity_acp"],
            allow_paid_api=True,
            current_provider="openai_api",
            tried_providers=set(),
            mutating_actions=[],
            manual_disconnect={},
            codex_available=False,
            codex_provider=None,
            acp_available=False,
            acp_provider=None,
            acp_models=[],
            openai_api_configured=True,
            openai_api_provider=SimpleNamespace(is_free_service=True, usage_summary=lambda: {"budget_exceeded": False}),
        )
        self.assertFalse(choose_reliable_recovery(rec_ctx).should_fallback)

    def test_openai_connect_bounded_retries_and_pinned_https_ipv4_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefs = Preferences(Path(tmp))
            store = Mock()
            store.get.return_value = "synthetic-test-value"
            attempts = {"n": 0}

            class _Resp:
                status = 200
                def read(self, _n=-1):
                    return b'{"data":[{"id":"gpt-4.1-mini"}]}'

            class _FlakyConn:
                def request(self, *_a, **_kw):
                    attempts["n"] += 1
                    if attempts["n"] <= 2:
                        raise OSError("transient network blip")
                def getresponse(self):
                    return _Resp()
                def close(self):
                    pass

            prov = OpenAIProvider(Path(tmp), preferences=prefs, store=store, connection_factory=lambda *a, **kw: _FlakyConn())
            done = {"ok": False}
            prov.authenticatedChanged.connect(lambda v: done.__setitem__("ok", bool(v)))
            prov.connect_service()
            deadline = 50
            while not done["ok"] and deadline > 0:
                QCoreApplication.processEvents()
                import time
                time.sleep(0.05)
                deadline -= 1
            self.assertTrue(done["ok"])
            self.assertEqual(prov.network_retry_count, MAX_NETWORK_RETRIES)
            prov.close()

        # PinnedHTTPS falls back from unreachable IPv6 to validated IPv4
        tried_ips = []

        class _FakeCtx:
            def wrap_socket(self, sock, server_hostname=None):
                return sock

        class _FakeSock:
            def close(self):
                pass

        def _fake_create_conn(addr, timeout=None):
            tried_ips.append(addr[0])
            if ":" in addr[0]:
                raise OSError("Network is unreachable")
            return _FakeSock()

        fake_addrs = [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:4860:4860::8888", 443, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443)),
        ]
        conn = PinnedHTTPS("api.open-meteo.com", timeout=5, context=_FakeCtx())
        with patch("yaver_linux.network.services.socket.getaddrinfo", return_value=fake_addrs), \
                patch("yaver_linux.network.services.socket.create_connection", side_effect=_fake_create_conn):
            conn.connect()
        self.assertEqual(tried_ips, ["2001:4860:4860::8888", "1.1.1.1"])

    def test_ocr_region_cache_and_diff_gate(self) -> None:
        ocr.clear_ocr_caches()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("YAVER_OCR_DIFF_VERIFIED", None)
            self.assertFalse(ocr.is_ocr_diff_enabled())
        with patch.dict(os.environ, {"YAVER_OCR_DIFF_VERIFIED": "1"}):
            self.assertTrue(ocr.is_ocr_diff_enabled())

        png = _dummy_png()
        worker_calls = {"n": 0}

        def _fake_run_ocr(data, *, timeout_s=12.0, region=None):
            worker_calls["n"] += 1
            return {
                "ok": True,
                "text": "Kaydet",
                "items": [{"text": "Kaydet", "score": 0.99, "box": [[5.0, 6.0], [45.0, 6.0], [45.0, 26.0], [5.0, 26.0]]}],
            }

        with patch.object(ocr, "evaluate_ocr_backends", return_value={"rapidocr_installed": True, "tesseract_path": "", "tesseract_langs": []}), \
                patch.object(ocr._OCR_WORKER, "run_ocr", side_effect=_fake_run_ocr):
            r1 = ocr.extract_text_from_region(png, (100, 50, 120, 60), return_details=True)
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["mode"], "region")
            self.assertEqual(r1["items"][0]["box"][0], [105.0, 56.0])
            self.assertEqual(worker_calls["n"], 1)

            r2 = ocr.extract_text_from_region(png, (100, 50, 120, 60), return_details=True)
            self.assertTrue(r2["ok"])
            self.assertTrue(r2.get("cache_hit"))
            self.assertEqual(r2.get("mode"), "cache")
            self.assertEqual(r2["duration_ms"], 0)
            self.assertEqual(worker_calls["n"], 1)

    def test_clam_left_out_preservation_and_idle_voice_unload(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "main.cvd").write_text("x", encoding="utf-8")
            fpath = Path(folder, "sample.txt")
            fpath.write_text("merhaba", encoding="utf-8")
            emitted = []
            calm = {"defer_heavy": False, "throttle_delay_s": 0.0}
            with patch.object(guardian_scan_worker.shutil, "which", return_value="/usr/bin/clamscan"), \
                    patch.object(workload_state, "fits_in_memory", return_value=False), \
                    patch("yaver_linux.agent.guardian_scan_cache.assess_system_load_and_thermals", return_value=calm), \
                    patch("yaver_linux.agent.guardian_scan_cache.apply_low_io_and_cpu_priority"), \
                    patch.object(guardian_scan_worker, "_run_clamscan_batch", return_value=({}, False)) as clam, \
                    patch.object(guardian_scan_worker, "_emit", emitted.append):
                guardian_scan_worker._scan_files_worker(
                    [str(fpath)], feed_dir=Path(folder), clam_db=Path(folder), context="full", background=True,
                )
            self.assertFalse(clam.called)
            done_evt = emitted[-1]
            self.assertTrue(done_evt["clam_left_out"])
            self.assertEqual(done_evt["clean_paths"], [])

        idle_w = JsonWorker("x")
        idle_w.busy = False
        idle_w.cancel = Mock()
        busy_w = JsonWorker("x")
        busy_w.busy = True
        busy_w.cancel = Mock()
        voice = SimpleNamespace(stt=idle_w, tts=SimpleNamespace(pocket=busy_w, piper=None), state="idle",
                                microphoneActive=False, _set_workers_keep_warm=Mock())
        with patch.object(JsonWorker, "warm", True):
            VoiceConversation.release_warm_workers_for_resource_pressure(voice)
        idle_w.cancel.assert_called_once()
        busy_w.cancel.assert_not_called()


class TaskContinuityHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def test_step_ledger_and_never_marking_unverified_or_failed_as_bitti(self) -> None:
        recs = [
            _rec("files.read_text", ok=True, verified=True, summary="Dosya okundu"),
            _rec("files.write_text", ok=True, verified=False, summary="Yazıldı ama doğrulanmadı"),
            _rec("packages.prepare_install", ok=False, summary="paket bulunamadı"),
        ]
        summary = summarize_step_ledger(recs, is_read_only=lambda c: c == "files.read_text")
        self.assertEqual(len(summary[STEP_STATUS_BITTI]), 1)
        self.assertEqual(len(summary[STEP_STATUS_BELIRSIZ]), 1)
        self.assertEqual(len(summary[STEP_STATUS_KALAN]), 1)
        self.assertTrue(summary[STEP_STATUS_BELIRSIZ][0]["requires_user_confirmation"])

        # Transparency summary must NOT report 'completed' if checkpoint step_ledger has 'belirsiz'
        trans = build_task_transparency_summary(
            records=[recs[0]],
            is_read_only=lambda c: c == "files.read_text",
            checkpoint={"checkpoint_id": "cp-1", "goal": "Dosya yaz", "status": "completed", "step_ledger": summary["entries"]},
        )
        self.assertNotEqual(trans["status"], "completed")

    def test_root_cause_and_missing_tool_requires_security_check_and_approval(self) -> None:
        alt = suggest_alternative_method("convert.files", error_kind="not_found", error_text="ffmpeg bu sistemde kurulu değil")
        self.assertEqual(alt["error_kind"], "not_found")
        self.assertIn("not_found", alt["root_cause_tr"])
        self.assertIn("packages.discover_sources", alt["suggestion_tr"])
        self.assertIn("packages.prepare_install", alt["suggestion_tr"])

        mon = TurnStrategyMonitor()
        dec = mon.record_method_failure("convert.files", error_kind="not_found", error_text="ffmpeg kurulu değil")
        self.assertEqual(dec["error_kind"], "not_found")
        exported = mon.export_failed_methods()
        self.assertTrue(exported and exported[0].get("root_cause_tr"))

    def test_post_restart_belirsiz_side_effect_never_auto_replays_without_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "task-context.db"
            store = TaskContextStore(db_path, user_scope="test-user")
            recs = [
                _rec("files.read_text", ok=True, verified=True, summary="Belge okundu"),
                _rec("files.write_text", ok=True, verified=None, summary="Taslak yazıldı (doğrulanmadı)"),
            ]
            cp = store.save_checkpoint_from_turn(
                "conv-1",
                goal="Rapor taslağını yaz ve kontrol et",
                status="in_progress",
                mode="root",
                rt_records=recs,
                is_read_only=lambda c: c == "files.read_text",
            )
            self.assertIsNotNone(cp)
            # Simulate process crash/restart by setting owner_pid to a dead PID
            with store._connect() as conn:
                conn.execute("UPDATE task_checkpoints SET owner_pid = 99999999 WHERE checkpoint_id = ?", (cp["checkpoint_id"],))
                conn.commit()

            changed = store.mark_interrupted_on_startup()
            self.assertGreaterEqual(changed, 0)
            reloaded = store.get_checkpoint(cp["checkpoint_id"])
            self.assertEqual(reloaded["status"], "interrupted")
            self.assertFalse(reloaded["auto_replay_allowed"])
            self.assertTrue(any(s["status"] == STEP_STATUS_BELIRSIZ for s in reloaded["step_ledger"]))

            pre = verify_resume_preconditions(reloaded)
            self.assertFalse(pre["can_auto_execute_uncertain"])
            self.assertTrue(pre["has_uncertain_side_effects"])
            self.assertTrue(pre["requires_user_confirmation_for_uncertain"])

            opts = build_user_recovery_options(reloaded, precondition_report=pre)
            self.assertFalse(opts["auto_replay_allowed"])
            self.assertFalse(opts["can_auto_execute_uncertain"])
            self.assertTrue(opts["requires_user_confirmation_for_uncertain"])

            bundle = build_continuation_context_from_checkpoint(reloaded, precondition_report=pre)
            self.assertFalse(bundle["can_auto_execute_uncertain"])
            self.assertIn("BELİRSİZ", bundle["resume_brief"])

    def test_mid_task_owner_ban_halts_continuation_and_workflow(self) -> None:
        recs = [_rec("files.write_text", ok=True, verified=False, summary="Yazıldı")]
        # 1. CompletionLedger halts on owner_ban_checker
        ledger = CompletionLedger(user_prompt="Dosya işlemlerini tamamla")
        dec = ledger.evaluate("Devam edilebilir.", recs, owner_ban_checker=lambda: "Kullanıcı yasağı: dosyalara dokunma")
        self.assertFalse(dec.should_continue)
        self.assertTrue(dec.blocker_detected)
        self.assertEqual(dec.reason, "owner_ban_or_policy_violation")

        # 2. assess_turn_completion halts on ban record
        ban_rec = _rec("files.trash", ok=False, denied=True, summary="Kullanıcı yasağı engelledi", data={"owner_ban": True})
        dec2 = assess_turn_completion("İptal edildi.", [ban_rec], user_prompt="Dosyayı sil")
        self.assertFalse(dec2.should_continue)
        self.assertEqual(dec2.reason, "owner_ban_or_policy_violation")

        # 3. verify_resume_preconditions blocks on new owner ban
        pre = verify_resume_preconditions(
            {"checkpoint_id": "cp-x", "status": "paused", "goal": "Dosya sil"},
            owner_ban_checker=lambda _cp: "Yeni kullanıcı yasağı aktif.",
        )
        self.assertFalse(pre["can_resume"])
        self.assertTrue(pre["blocking_reasons"])

        # 4. WorkflowEngine halts cleanly on mid-task ban & marks timeout step as 'belirsiz'
        class _Adapter:
            simulated = True
            def __init__(self):
                self.calls = []
                self.pending = []
                self.ctx = {"application": "kwrite", "window": "w1", "revision": "1"}
            def supported(self, plan): return True
            def context(self): return dict(self.ctx)
            def perform(self, step, plan, cb):
                self.calls.append(step.kind)
                self.pending.append(cb)
            def cancel(self): pass

        with tempfile.TemporaryDirectory() as td:
            store = TaskStore(Path(td) / "tasks.sqlite3")
            try:
                ban_active = {"hit": False}
                adapter = _Adapter()
                eng = WorkflowEngine(adapter, store, lambda: True, ban_checker=lambda _p, _i: "Yeni yasak" if ban_active["hit"] else None)
                plan = make_workflow("Test", "kwrite", [Step("launch", "Ac"), Step("observe", "Bak"), Step("send", "Gonder"), Step("verify", "Dogrula")], Mode.ROOT)
                eng.prepare(plan)
                self.assertEqual(eng.step_statuses, ["kalan", "kalan", "kalan", "kalan"])
                eng.start(Mode.ROOT, True)
                adapter.pending.pop(0)(dict(ok=True))
                self.assertEqual(eng.step_statuses[0], "bitti")
                ban_active["hit"] = True
                adapter.pending.pop(0)(dict(context=adapter.ctx))
                self.assertEqual(eng.state, "Başarısız")
                self.assertNotIn("send", adapter.calls)

                # Timeout marks current step as 'belirsiz', never 'bitti'
                eng2 = WorkflowEngine(_Adapter(), store, lambda: True)
                eng2.prepare(plan)
                eng2.start(Mode.ROOT, True)
                eng2.timer.timeout.emit()
                self.assertEqual(eng2.state, "Başarısız")
                self.assertEqual(eng2.step_statuses[0], "belirsiz")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
