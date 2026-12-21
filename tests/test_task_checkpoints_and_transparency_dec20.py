"""Deterministic tests for Section 4 & 15 core layer:
- Secret-free persistent task checkpoints, artifact SHA-256 verification, and side-effect idempotency
- Strategy monitor repeated-failure blocking, safe alternative suggestions, and checkpoint seeding
- Continuation ledger checkpoint integration (without breaking read-only unfounded_access_claim guard)
- Factual turn-outcome transparency summary (strictly no fabricated percentage or ETA)
"""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from yaver_linux.agent.continuation import (
    CompletionLedger,
    build_continuation_context_from_checkpoint,
    unfounded_access_claim,
)
from yaver_linux.agent.runtime import RuntimeToolRecord as R
from yaver_linux.agent.strategy_monitor import (
    CONSECUTIVE_FAILURE_LIMIT,
    CONSECUTIVE_METHOD_HARD_STOP,
    TurnStrategyMonitor,
    suggest_alternative_method,
)
from yaver_linux.agent.task_context import (
    TaskContextStore,
    build_resume_brief,
    classify_side_effect_kind,
    is_side_effect_recorded,
    verify_resume_preconditions,
)
from yaver_linux.agent.turn_outcome import (
    assess_turn_outcome,
    build_task_transparency_summary,
)

_READ_ONLY_CAPS = frozenset({
    "web.search",
    "web.read_page",
    "web.read_pages",
    "files.list_dir",
    "files.read_text",
    "desktop.capture_screen",
    "desktop.get_app_state",
    "desktop.inspect_region",
    "packages.search",
    "system.diagnose_performance",
})


def _is_ro(cap: str) -> bool:
    return cap in _READ_ONLY_CAPS


def _rec(
    idx: int,
    cap: str,
    *,
    ok: bool = True,
    verified: bool | None = True,
    denied: bool = False,
    summary: str = "",
    data: dict | None = None,
    digest: str = "",
    targets: tuple[str, ...] = (),
    produced: tuple[str, ...] = (),
) -> R:
    return R(
        f"call-{idx}",
        cap,
        cap.replace(".", "_"),
        "mcp",
        ok=ok,
        summary_tr=summary or cap,
        verified=verified,
        denied=denied,
        data=data or {},
        arguments_digest=digest,
        targets=tuple(targets),
        produced_targets=tuple(produced),
    )


class TaskCheckpointAndIdempotencyTests(unittest.TestCase):
    def test_checkpoint_persistence_isolation_redaction_and_sha256_verification(self):
        with tempfile.TemporaryDirectory(prefix="yaver-cp-test-") as td:
            root = Path(td)
            db_path = root / "task-context.db"
            report_file = root / "rapor.md"
            report_file.write_text("# İlk Doğrulanmış Rapor\n", encoding="utf-8")

            store_u1 = TaskContextStore(db_path, user_scope="uid-1001")
            store_u2 = TaskContextStore(db_path, user_scope="uid-2002")

            # Database file must enforce 0600 permissions
            self.assertEqual(stat.S_IMODE(db_path.stat().st_mode), 0o600)

            cp = store_u1.save_checkpoint(
                "conv-alpha",
                goal="Araştırmayı tamamla ve raporu hazırla; iletişim user@example.com",
                status="interrupted",
                provider="codex",
                mode="full_access",
                interruption_reason="connection_lost",
                completed_steps=["Kaynak araştırması tamamlandı", "Taslak dosya oluşturuldu"],
                pending_steps=["Önizlemeyi doğrula"],
                verified_artifacts=[{"path": str(report_file), "label": "Hazır Markdown raporu"}],
                written_files=[str(report_file), "/home/test/.ssh/id_rsa"],
                executed_side_effects=[
                    {
                        "action": "files.write_text",
                        "target": str(report_file),
                        "summary_tr": "rapor.md dosyası yazıldı",
                    },
                    {
                        "action": "packages.install",
                        "target": "pandoc",
                        "summary_tr": "pandoc paketi kuruldu",
                    },
                ],
                failed_methods=[
                    {
                        "method": "web.read_page",
                        "error_kind": "timeout",
                        "error_tr": "Sayfa zaman aşımına uğradı",
                        "count": 2,
                        "suggested_alternative_tr": "browser.navigate ile aç",
                    }
                ],
                verified_findings=["Arch Linux 6.12 çekirdek notları doğrulandı."],
                preconditions={
                    "workspace_root": str(root),
                    "mode": "full_access",
                    "api_key": "sk-super-secret-value-123456",
                    "session_cookie": "sessionid=abcdef123456",
                    "raw_ocr": "ekran ham metni gizli",
                    "raw_screenshot": "data:image/png;base64,AAAA",
                },
                metadata={"password": "gizli", "note": "sessionid=xyz987654321"},
            )

            # Sensitive keys/values and credential paths must NEVER be stored
            serialized = str(cp)
            self.assertNotIn("sk-super-secret-value-123456", serialized)
            self.assertNotIn("abcdef123456", serialized)
            self.assertNotIn("user@example.com", serialized)
            self.assertNotIn("raw_ocr", cp["preconditions"])
            self.assertNotIn("raw_screenshot", cp["preconditions"])
            self.assertNotIn("password", cp["metadata"])
            self.assertFalse(any(".ssh" in p for p in cp["written_files"]))
            self.assertGreaterEqual(cp["redacted_sensitive_fields"], 5)

            # Conversation & user scope isolation
            self.assertIsNone(store_u1.load_latest_checkpoint("conv-beta"))
            self.assertIsNone(store_u2.load_latest_checkpoint("conv-alpha"))
            loaded = store_u1.load_latest_checkpoint("conv-alpha")
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["checkpoint_id"], cp["checkpoint_id"])

            # Precondition & SHA-256 verification: unchanged artifact is reusable
            rep_ok = store_u1.verify_resume_preconditions(
                cp["checkpoint_id"],
                current_mode="full_access",
                current_workspace_root=str(root),
            )
            self.assertTrue(rep_ok["can_resume"])
            self.assertEqual(len(rep_ok["reusable_artifacts"]), 1)
            self.assertTrue(rep_ok["reusable_artifacts"][0]["sha256_match"])
            self.assertEqual(len(rep_ok["protected_side_effects"]), 2)

            # Modifying the file on disk must invalidate SHA-256 match
            report_file.write_text("# Değiştirilmiş İçerik\n", encoding="utf-8")
            rep_mod = store_u1.verify_resume_preconditions(cp["checkpoint_id"], current_mode="full_access")
            self.assertEqual(len(rep_mod["modified_artifacts"]), 1)
            self.assertEqual(len(rep_mod["reusable_artifacts"]), 0)

            # Deleting the file must mark it missing
            report_file.unlink()
            rep_miss = store_u1.verify_resume_preconditions(cp["checkpoint_id"], current_mode="full_access")
            self.assertEqual(len(rep_miss["missing_artifacts"]), 1)

            # Restrictive mode blocks resume
            rep_mode = store_u1.verify_resume_preconditions(cp["checkpoint_id"], current_mode="read_only")
            self.assertFalse(rep_mode["can_resume"])
            self.assertTrue(rep_mode["blocking_reasons"])

    def test_side_effect_idempotency_recording_and_query(self):
        with tempfile.TemporaryDirectory(prefix="yaver-se-test-") as td:
            root = Path(td)
            out_file = root / "ozet.txt"
            out_file.write_text("içerik", encoding="utf-8")
            store = TaskContextStore(root / "ctx.db")

            self.assertEqual(classify_side_effect_kind("files.write_text"), "write")
            self.assertEqual(classify_side_effect_kind("email.send_message"), "send")
            self.assertEqual(classify_side_effect_kind("packages.install"), "install")
            self.assertEqual(classify_side_effect_kind("forum.publish_post"), "publish")

            cp = store.save_checkpoint(
                "conv-se",
                goal="Raporu yaz, kurulumu yap ve e-posta gönder",
                status="partial",
                provider="codex",
                completed_steps=["Rapor yazıldı"],
                pending_steps=["Özet paylaş"],
                verified_artifacts=[{"path": str(out_file), "label": "Özet dosyası"}],
            )
            cp_id = cp["checkpoint_id"]

            # Artifact write is already recognized as a recorded write side effect
            self.assertTrue(store.is_side_effect_recorded(cp_id, action="files.write_text", target=str(out_file)))
            self.assertFalse(store.is_side_effect_recorded(cp_id, action="email.send", target="ekip-kanali"))

            # Record send & install side effects incrementally (idempotent on duplicate recording)
            store.record_checkpoint_side_effect(
                cp_id,
                action="email.send",
                target="ekip-kanali",
                summary_tr="Ekip kanalına özet iletildi",
            )
            store.record_checkpoint_side_effect(
                cp_id,
                action="email.send",
                target="ekip-kanali",
                summary_tr="Ekip kanalına özet iletildi",
            )
            updated = store.record_checkpoint_side_effect(
                cp_id,
                action="packages.install",
                target="ripgrep",
                summary_tr="ripgrep paketi kuruldu",
            )
            self.assertIsNotNone(updated)
            self.assertEqual(len(updated["completed_side_effects"]), 2)
            self.assertTrue(is_side_effect_recorded(updated, action="email.send", target="ekip-kanali"))
            self.assertTrue(is_side_effect_recorded(updated, kind="install", target="ripgrep"))
            self.assertFalse(is_side_effect_recorded(updated, kind="install", target="fd"))

            # Resume brief includes written files, side effects with kind tag, and findings
            brief = build_resume_brief(updated, target_provider="antigravity_acp")
            self.assertIn("codex → antigravity_acp", brief)
            self.assertIn("ASLA TEKRARLAMA", brief)
            self.assertIn("send:email.send", brief)
            self.assertIn("install:packages.install", brief)

    def test_failed_methods_count_idempotent_on_explicit_count_and_startup_recovery(self):
        with tempfile.TemporaryDirectory(prefix="yaver-restart-test-") as td:
            root = Path(td)
            db_path = root / "ctx.db"
            store = TaskContextStore(db_path)

            cp = store.save_checkpoint(
                "conv-run",
                goal="Uzun görev",
                status="in_progress",
                failed_methods=[{"method": "browser.click", "count": 2, "error_tr": "öğe yok"}],
            )
            # Re-saving same explicit count must NOT inflate count
            cp2 = store.save_checkpoint(
                "conv-run",
                checkpoint_id=cp["checkpoint_id"],
                status="in_progress",
                failed_methods=[{"method": "browser.click", "count": 2, "error_tr": "öğe yok"}],
            )
            self.assertEqual(cp2["failed_methods"][0]["count"], 2)

            # Recording a fresh failure without explicit count increments by 1
            cp3 = store.record_checkpoint_failed_method(
                cp["checkpoint_id"],
                method="browser.click",
                error_kind="not_found",
                error_tr="seçici bulunamadı",
            )
            self.assertEqual(cp3["failed_methods"][0]["count"], 3)

            # Simulate crash by assigning a dead PID to the in_progress checkpoint
            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute(
                    "UPDATE task_checkpoints SET owner_pid = ? WHERE checkpoint_id = ?",
                    (999_999, cp["checkpoint_id"]),
                )
                conn.commit()
            finally:
                conn.close()

            # New TaskContextStore instance on startup must transition it to safe `interrupted`
            restarted = TaskContextStore(db_path)
            recovered = restarted.get_checkpoint(cp["checkpoint_id"])
            self.assertIsNotNone(recovered)
            self.assertEqual(recovered["status"], "interrupted")
            self.assertFalse(recovered["auto_replay_allowed"])

    def test_save_checkpoint_from_turn_extracts_real_artifacts_side_effects_and_failures(self):
        with tempfile.TemporaryDirectory(prefix="yaver-turn-cp-") as td:
            root = Path(td)
            doc_path = root / "taslak.md"
            doc_path.write_text("# Taslak\n", encoding="utf-8")

            mon = TurnStrategyMonitor()
            mon.update_plan(steps=[
                {"step": "Kaynakları topla", "status": "completed"},
                {"step": "Taslağı yaz", "status": "completed"},
                {"step": "Önizlemeyi doğrula", "status": "pending"},
            ])
            mon.observe("web.read_page", {"ok": False, "error": "timeout"}, arguments_digest="d1", read_only=True)
            mon.observe("web.read_page", {"ok": False, "error": "timeout"}, arguments_digest="d1", read_only=True)

            records = [
                _rec(1, "web.read_page", ok=False, verified=False, summary="zaman aşımı"),
                _rec(2, "browser.navigate", ok=True, verified=True, summary="sayfa açıldı"),
                _rec(3, "files.write_text", ok=True, verified=True, summary="taslak.md yazıldı", produced=(str(doc_path),)),
            ]
            store = TaskContextStore(root / "ctx.db")
            cp = store.save_checkpoint_from_turn(
                "conv-snap",
                goal="Taslak hazırlama",
                status="partial",
                provider="codex",
                mode="full_access",
                interruption_reason="quota_exhausted",
                rt_records=records,
                plan_steps=mon.plan_steps,
                strategy_monitor=mon,
                is_read_only=_is_ro,
                workspace_root=str(root),
            )
            self.assertIn("Kaynakları topla", cp["completed_steps"])
            self.assertIn("Önizlemeyi doğrula", cp["pending_steps"])
            self.assertIn(str(doc_path), cp["written_files"])
            self.assertTrue(store.is_side_effect_recorded(cp["checkpoint_id"], action="files.write_text", target=str(doc_path)))
            self.assertEqual(cp["failed_methods"][0]["method"], "web.read_page")


class StrategyMonitorRepetitionAndAlternativeTests(unittest.TestCase):
    def test_repeated_failure_blocks_execution_and_suggests_safe_alternative(self):
        mon = TurnStrategyMonitor()
        # Fail twice with same arguments digest
        note1 = mon.observe("web.read_page", {"ok": False, "error": "timeout"}, arguments_digest="same-url", read_only=True)
        self.assertEqual(note1, "")
        note2 = mon.observe("web.read_page", {"ok": False, "error": "timeout"}, arguments_digest="same-url", read_only=True)
        self.assertIn("Tekrarlanan hata engeli", note2)
        self.assertIn("browser.navigate", note2)

        # Third attempt with same digest is refused BEFORE execution
        blocked = mon.preflight("web.read_page", {"url": "https://a"}, arguments_digest="same-url", read_only=True)
        self.assertIsNotNone(blocked)
        self.assertTrue(blocked["not_executed"])
        self.assertTrue(blocked["repetition_blocked"])
        self.assertTrue(blocked["safe_alternatives"])

        # Switching to an alternative succeeds, records alternatives_tried, and clears resolved lock if retried later
        mon.observe("browser.navigate", {"ok": True, "verified": True}, arguments_digest="alt-1", read_only=False)
        alts = mon.export_alternatives_tried()
        self.assertEqual(len(alts), 1)
        self.assertEqual(alts[0]["failed_method"], "web.read_page")
        self.assertEqual(alts[0]["alternative"], "browser.navigate")
        self.assertTrue(alts[0]["succeeded"])

    def test_hard_stop_across_different_arguments_and_permission_boundary_protection(self):
        mon = TurnStrategyMonitor()
        for i in range(CONSECUTIVE_METHOD_HARD_STOP):
            mon.observe("desktop.click", {"ok": False, "error": "öğe bulunamadı"}, arguments_digest=f"pos-{i}", read_only=False)
        blocked = mon.preflight("desktop.click", {"x": 10}, arguments_digest="pos-new", read_only=False)
        self.assertIsNotNone(blocked)
        self.assertTrue(blocked["repetition_blocked"])
        self.assertIn("desktop.get_app_state", blocked["safe_alternatives"])

        # Permission error must NOT suggest bypassing alternatives and must block exact retry immediately
        mon_perm = TurnStrategyMonitor()
        note = mon_perm.observe(
            "packages.install",
            {"ok": False, "error": "Polkit yetkilendirmesi reddedildi", "error_category": "permission"},
            arguments_digest="pkg-1",
            read_only=False,
        )
        self.assertIn("Tekrarlanan hata engeli", note)
        perm_block = mon_perm.preflight("packages.install", {"name": "x"}, arguments_digest="pkg-1", read_only=False)
        self.assertIsNotNone(perm_block)
        self.assertEqual(perm_block["error_kind"], "permission")
        self.assertEqual(perm_block["safe_alternatives"], [])

        sugg = suggest_alternative_method("web.search", error_kind="quota_exhausted")
        self.assertEqual(sugg["alternatives"], [])
        self.assertTrue(sugg["should_stop_retrying"])

    def test_seed_failed_methods_from_checkpoint_blocks_immediate_repeat(self):
        mon = TurnStrategyMonitor()
        mon.seed_failed_methods([
            {
                "method": "browser.upload_file",
                "error_kind": "tool_failure",
                "error_tr": "dosya girişi bulunamadı",
                "count": CONSECUTIVE_METHOD_HARD_STOP,
            }
        ])
        blocked = mon.preflight("browser.upload_file", {"path": "/tmp/x.png"}, arguments_digest="up-1", read_only=False)
        self.assertIsNotNone(blocked)
        self.assertTrue(blocked["repetition_blocked"])
        self.assertIn("desktop.file_dialog_select", blocked["safe_alternatives"])


class ContinuationCheckpointAndReadOnlyGuardTests(unittest.TestCase):
    def test_continuation_from_checkpoint_preserves_artifacts_side_effects_and_failed_methods(self):
        with tempfile.TemporaryDirectory(prefix="yaver-cont-cp-") as td:
            root = Path(td)
            img_path = root / "kapak.png"
            img_path.write_bytes(b"\x89PNG\r\n\x1a\nfake-png-bytes")
            store = TaskContextStore(root / "ctx.db")

            cp = store.save_checkpoint(
                "conv-cont",
                goal="Rehberi hazırla, kapak görselini oluştur ve taslağı kaydet",
                status="interrupted",
                provider="codex",
                mode="full_access",
                interruption_reason="quota_exhausted",
                completed_steps=["Kapak görseli üretildi", "Bölüm 1 yazıldı"],
                pending_steps=["Bölüm 2'yi ekle ve önizlemeyi doğrula"],
                verified_artifacts=[{"path": str(img_path), "label": "Kapak görseli"}],
                completed_side_effects=[
                    {
                        "action": "packages.install",
                        "target": "wkhtmltopdf",
                        "summary_tr": "wkhtmltopdf paketi kuruldu",
                    },
                    {
                        "action": "email.send",
                        "target": "taslak-alici",
                        "summary_tr": "Ön taslak bildirimi gönderildi",
                    },
                ],
                failed_methods=[
                    {
                        "method": "desktop.paste_image",
                        "error_kind": "tool_failure",
                        "error_tr": "pano aktarımı başarısız",
                        "count": 2,
                        "suggested_alternative_tr": "browser.upload_file kullan",
                    }
                ],
                verified_findings=["KDE Plasma 6.3 Wayland notları derlendi."],
                preconditions={"workspace_root": str(root), "mode": "full_access"},
            )

            bundle = build_continuation_context_from_checkpoint(
                cp,
                target_provider="antigravity_acp",
                user_instruction="devam et, sade tablo ekle",
            )
            self.assertTrue(bundle["can_resume"])
            ledger = bundle["ledger"]
            self.assertIsInstance(ledger, CompletionLedger)
            brief = bundle["resume_brief"]

            # Brief instructs model not to redo completed work, files, side effects, or failed methods
            self.assertIn("Kapak görseli üretildi", brief)
            self.assertIn(str(img_path), brief)
            self.assertIn("YENİDEN ÜRETME", brief)
            self.assertIn("ASLA TEKRARLAMA", brief)
            self.assertIn("install:packages.install", brief)
            self.assertIn("send:email.send", brief)
            self.assertIn("desktop.paste_image", brief)
            self.assertIn("codex → antigravity_acp", brief)
            self.assertIn("Bölüm 2'yi ekle", brief)

            # Ledger idempotency query matches recorded side effects & artifacts
            self.assertTrue(ledger.has_recorded_side_effect(action="packages.install", target="wkhtmltopdf"))
            self.assertTrue(ledger.has_recorded_side_effect(action="files.write_text", target=str(img_path)))
            self.assertFalse(ledger.has_recorded_side_effect(action="packages.install", target="imagemagick"))

            # Subsequent ledger.resume() preserves checkpoint protections
            resumed2 = ledger.resume("devam et")
            self.assertEqual(resumed2.checkpoint_id, cp["checkpoint_id"])
            self.assertTrue(resumed2.has_recorded_side_effect(action="email.send", target="taslak-alici"))

    def test_unfounded_access_claim_preserves_read_only_user_request_guard(self):
        # Explicit read-only request: confirming no changes were made must NOT be flagged
        self.assertFalse(
            unfounded_access_claim(
                "Salt okunur inceleme yapıldı; yazma izni kullanılmadı ve hiçbir değişiklik yapılmadı.",
                [_rec(1, "files.list_dir", ok=True, verified=True)],
                user_prompt="Sadece kontrol et, hiçbir değişiklik yapma.",
            )
        )
        # Actual write request with zero denied/failed tools claiming no write permission MUST be flagged
        self.assertTrue(
            unfounded_access_claim(
                "Dosya sistemi salt okunur olduğu için dosyayı yazamadım.",
                [_rec(1, "files.list_dir", ok=True, verified=True)],
                user_prompt="Çalışma alanına rapor.md dosyasını oluştur ve yaz.",
            )
        )


class TurnOutcomeTransparencyTests(unittest.TestCase):
    _FORBIDDEN_FAKE_KEYS = frozenset({
        "progress_pct",
        "percent",
        "percentage",
        "eta",
        "eta_seconds",
        "estimated_remaining",
        "estimated_seconds",
    })

    def test_partial_interrupted_transparency_summary_is_factual_and_no_fake_eta(self):
        with tempfile.TemporaryDirectory(prefix="yaver-trans-test-") as td:
            root = Path(td)
            art_file = root / "rapor.pdf"
            art_file.write_bytes(b"%PDF-1.4\n%test\n")

            mon = TurnStrategyMonitor()
            mon.update_plan(steps=[
                {"step": "Verileri topla", "status": "completed"},
                {"step": "PDF raporunu oluştur", "status": "completed"},
                {"step": "Önizlemeyi kontrol et", "status": "in_progress"},
                {"step": "Kullanıcıya sun", "status": "pending"},
            ])
            mon.observe("web.read_page", {"ok": False, "error": "timeout"}, arguments_digest="u1", read_only=True)
            mon.observe("browser.navigate", {"ok": True, "verified": True}, arguments_digest="u2", read_only=False)

            records = [
                _rec(1, "web.read_page", ok=False, verified=False, summary="zaman aşımı"),
                _rec(2, "browser.navigate", ok=True, verified=True, summary="tarayıcıda okundu"),
                _rec(3, "office.export_pdf", ok=True, verified=True, summary="rapor.pdf üretildi", produced=(str(art_file),)),
                _rec(4, "browser.verify_preview_images", ok=False, verified=False, summary="bağlantı koptu"),
            ]
            outcome = assess_turn_outcome(records, is_read_only=_is_ro)
            store = TaskContextStore(root / "ctx.db")
            cp = store.save_checkpoint_from_turn(
                "conv-tr",
                goal="PDF raporu oluştur ve doğrula",
                status="interrupted",
                provider="codex",
                mode="full_access",
                interruption_reason="connection_lost",
                rt_records=records,
                plan_steps=mon.plan_steps,
                strategy_monitor=mon,
                is_read_only=_is_ro,
                workspace_root=str(root),
            )

            summary = outcome.build_transparency_summary(
                records=records,
                is_read_only=_is_ro,
                answer="PDF oluşturuldu ancak önizleme doğrulaması bağlantı kesintisi nedeniyle tamamlanamadı.",
                plan_steps=mon.plan_steps,
                checkpoint=cp,
                strategy_monitor=mon,
                interruption_reason="connection_lost",
            )

            # Required schema keys present
            for req_key in (
                "completed_steps",
                "current_step",
                "remaining_steps",
                "artifacts_created",
                "alternatives_tried",
                "can_resume",
                "resume_hint",
                "has_side_effects",
            ):
                self.assertIn(req_key, summary)

            # Strictly NO fake percentage or ETA keys
            self.assertTrue(self._FORBIDDEN_FAKE_KEYS.isdisjoint(summary.keys()))

            self.assertEqual(summary["status"], "interrupted")
            self.assertIn("Verileri topla", summary["completed_steps"])
            self.assertIn("PDF raporunu oluştur", summary["completed_steps"])
            self.assertEqual(summary["current_step"], "Önizlemeyi kontrol et")
            self.assertIn("Önizlemeyi kontrol et", summary["remaining_steps"])
            self.assertEqual(len(summary["artifacts_created"]), 1)
            self.assertEqual(summary["artifacts_created"][0]["path"], str(art_file))
            self.assertTrue(summary["artifacts_created"][0]["exists"])
            self.assertTrue(any(a["alternative"] == "browser.navigate" for a in summary["alternatives_tried"]))
            self.assertTrue(summary["can_resume"])
            self.assertIn("Devam Et", summary["resume_hint"])
            self.assertTrue(summary["has_side_effects"])
            self.assertEqual([o["id"] for o in summary["recovery_options"]], ["resume", "retry", "cancel"])

    def test_completed_and_exhausted_resume_states(self):
        with tempfile.TemporaryDirectory(prefix="yaver-trans-done-") as td:
            root = Path(td)
            f = root / "cikti.txt"
            f.write_text("tamam", encoding="utf-8")

            records = [_rec(1, "files.write_text", ok=True, verified=True, produced=(str(f),))]
            outcome = assess_turn_outcome(records, is_read_only=_is_ro)
            done = build_task_transparency_summary(
                outcome=outcome,
                records=records,
                is_read_only=_is_ro,
                answer="Dosya oluşturuldu ve doğrulandı.",
                plan_steps=[{"step": "Dosyayı yaz", "status": "completed"}],
            )
            self.assertEqual(done["status"], "completed")
            self.assertEqual(done["remaining_steps"], [])
            self.assertEqual(done["current_step"], "")
            self.assertFalse(done["can_resume"])
            self.assertEqual(done["resume_hint"], "")
            self.assertTrue(done["has_side_effects"])
            self.assertTrue(self._FORBIDDEN_FAKE_KEYS.isdisjoint(done.keys()))

            # Exhausted resume attempts -> can_resume must be False with honest reason
            store = TaskContextStore(root / "ctx.db")
            cp_exhausted = store.save_checkpoint(
                "conv-ex",
                goal="Sınır testi",
                status="failed",
                pending_steps=["Kalan adım"],
                resume_attempts=3,
                max_resume_attempts=3,
            )
            ex_summary = build_task_transparency_summary(
                status="failed",
                checkpoint=cp_exhausted,
            )
            self.assertFalse(ex_summary["can_resume"])
            self.assertIn("sınırı doldu", ex_summary["resume_hint"])


if __name__ == "__main__":
    unittest.main()
