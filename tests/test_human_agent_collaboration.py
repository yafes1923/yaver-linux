"""Focused unit tests for natural, interactive human-agent collaboration across providers."""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from yaver_linux.agent.acp_runtime import AntigravityAcpRuntime, OpenAIApiRuntime
from yaver_linux.agent.codex_runtime import (
    CodexAppServerRuntime,
    build_base_instructions,
    build_developer_instructions,
)
from yaver_linux.agent.contracts import (
    ActionPlanStep,
    ExecutionPlan,
    RiskLevel,
    TrustBoundary,
)
from yaver_linux.agent.runtime import PendingToolApproval, RuntimeToolRecord, RuntimeTurnRequest
from yaver_linux.agent.task_context import TaskContextStore, extract_pending_collaboration
from yaver_linux.controller import Controller
from yaver_linux.rich_content import (
    friendly_tool_progress,
    is_polkit_guidance_status,
    polkit_guidance_progress,
    spoken_collaboration_notice,
)
from yaver_linux.security import Mode

_APP = QApplication.instance() or QApplication([])


class HumanAgentCollaborationTests(unittest.TestCase):
    def test_polkit_progress_explains_reason_and_never_requests_password_in_chat(self):
        ram_msg = friendly_tool_progress("system.privileged_hardware_info", params={"target": "ram_dmi"})
        self.assertIn("RAM", ram_msg)
        self.assertIn("Polkit", ram_msg)
        self.assertIn("KDE sistem penceresine", ram_msg)
        self.assertIn("sohbete veya sesle paylaşma", ram_msg)
        self.assertTrue(is_polkit_guidance_status(ram_msg))

        smart_msg = friendly_tool_progress("system.privileged_hardware_info", params={"target": "smart_nvme"})
        self.assertIn("SMART", smart_msg)
        self.assertIn("KDE sistem penceresine", smart_msg)

        svc_msg = friendly_tool_progress("admin.manage_service", params={"unit": "bluetooth.service", "action": "restart"})
        self.assertIn("bluetooth.service", svc_msg)
        self.assertIn("restart", svc_msg)
        self.assertTrue(is_polkit_guidance_status(svc_msg))

        cleanup_msg = friendly_tool_progress("packages.execute_cleanup", params={"targets": ["pacman_cache"]})
        self.assertIn("önbelleğini", cleanup_msg)
        self.assertTrue(is_polkit_guidance_status(cleanup_msg))

        # Active browser & file tools have natural Turkish progress messages
        self.assertIn("Web sayfasını", friendly_tool_progress("browser.navigate"))
        self.assertIn("dosyayı yükleme", friendly_tool_progress("browser.upload_file"))
        self.assertIn("hedefli değişikliği", friendly_tool_progress("files.patch_text"))

    def test_spoken_collaboration_notice_uses_name_naturally_and_forbids_spoken_password(self):
        detail = polkit_guidance_progress("system.privileged_hardware_info", {"target": "ram_dmi"})
        spoken = spoken_collaboration_notice(detail, kind="polkit", address_name="Enes")
        self.assertTrue(spoken.startswith("Enes, RAM "))
        self.assertNotIn("rAM", spoken)
        self.assertNotIn("(Polkit)", spoken)
        self.assertIn("KDE sistem penceresine", spoken)
        self.assertIn("paylaşma", spoken)

        disk_detail = polkit_guidance_progress("system.privileged_hardware_info", {"target": "smart_nvme"})
        spoken_disk = spoken_collaboration_notice(disk_detail, kind="polkit", address_name="Enes")
        self.assertTrue(spoken_disk.startswith("Enes, diskin "))

        ap = spoken_collaboration_notice("Dosyayı dışa aktar", kind="approval", address_name="Enes")
        self.assertIn("Enes,", ap)
        self.assertIn("onayını bekliyorum", ap)

    def test_disk_shortcut_does_not_hijack_report_creation_and_ordered_lists_preserve_numbers(self):
        from yaver_linux.actions.catalog import recognize
        from yaver_linux.presentation import message_html

        # Pure disk query still works
        self.assertEqual(recognize("Diskimin doluluk oranı nedir?"), ("disk.usage", {}))
        # Multi-step report/file creation request MUST NOT be hijacked by disk.usage shortcut
        self.assertIsNone(
            recognize(
                "Bu bilgisayarın işlemci ve depolama durumunu özetleyen bir rapor dosyası hazırlayalım ama formatına henüz karar vermedim."
            )
        )

        # Numbered choices separated by nested bullets and blank lines MUST keep start="2"
        md = (
            "1. **İlk seçenek:**\n"
            "   * Artısı: Hızlı\n\n"
            "2. **İkinci seçenek:**\n"
            "   * Artısı: Güvenli\n"
        )
        html = message_html(md)
        self.assertIn('<ol start="2"', html)

    def test_nonexisting_overwrite_normalized_while_existing_file_still_requires_approval(self):
        from yaver_linux.agent.policy import normalize_nonexisting_overwrite

        with tempfile.TemporaryDirectory(prefix="jarvis-norm-ow-") as td:
            ws = Path(td)
            existing = ws / "mevcut.md"
            existing.write_text("eski", encoding="utf-8")

            # Brand-new file inside workspace: defensive overwrite=True normalized to False
            norm_new = normalize_nonexisting_overwrite(
                "files.write_text",
                {"path": "sistem_ozeti.md", "content": "# Yeni", "overwrite": True},
                str(ws),
            )
            self.assertFalse(norm_new["overwrite"])

            # Pre-existing file inside workspace: overwrite=True MUST remain True!
            norm_existing = normalize_nonexisting_overwrite(
                "files.write_text",
                {"path": "mevcut.md", "content": "# Yeni", "overwrite": True},
                str(ws),
            )
            self.assertTrue(norm_existing["overwrite"])

            # Path traversal outside workspace: MUST remain True (fail closed)
            norm_escape = normalize_nonexisting_overwrite(
                "files.write_text",
                {"path": "../disari.md", "content": "# Yeni", "overwrite": True},
                str(ws),
            )
            self.assertTrue(norm_escape["overwrite"])

        # Markdown heading ending with '?' is NOT a pending user collaboration question
        heading_only = (
            "### Parolamı Sohbete Yazabilir miyim?\n"
            "- Hayır, parolanızı yalnızca KDE Polkit penceresine girin.\n"
            "İstediğiniz zaman işlemi başlatabilirsiniz."
        )
        self.assertEqual(extract_pending_collaboration("Polkit açıkla", heading_only, []), {})

    def test_task_context_preserves_pending_collaboration_in_both_warm_and_cold_contexts(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-collab-ctx-") as td:
            store = TaskContextStore(Path(td) / "task_context.db")
            answer_with_choices = (
                "Raporu hazırlamadan önce iki tercihini netleştirelim:\n"
                "1. Markdown (.md) olarak çalışma alanına kaydetmek\n"
                "2. PDF (.pdf) olarak dışa aktarmak\n\n"
                "Hangi formatta ve hangi dosya adıyla hazırlamamı istersin?"
            )
            pending = extract_pending_collaboration(
                "Sistem donanım özetini rapor dosyası olarak hazırla",
                answer_with_choices,
                [],
            )
            self.assertEqual(pending["kind"], "choice_or_clarification")
            self.assertEqual(len(pending["options"]), 2)
            self.assertIn("Hangi formatta", pending["prompt_summary"])

            store.finish_run(
                "conv-1",
                run_id="r1",
                request="Sistem donanım özetini rapor dosyası olarak hazırla",
                outcome_class="first_attempt_success",
                final_answer_tr=answer_with_choices,
                mode="root",
                pending_collaboration=pending,
            )

            # Warm session (compact=True) MUST preserve pending_collaboration & unresolved_questions!
            warm_ctx, _ = store.build_prompt_context("conv-1", current_request="1. seçeneği uygula, donanim.md olsun", compact=True)
            self.assertIn("pending_collaboration", warm_ctx)
            self.assertIn("choice_or_clarification", warm_ctx)
            self.assertIn("Hangi formatta", warm_ctx)

            # Cold/reconnected session (compact=False) MUST also preserve it!
            cold_ctx, _ = store.build_prompt_context("conv-1", current_request="1. seçeneği uygula, donanim.md olsun", compact=False)
            self.assertIn("pending_collaboration", cold_ctx)
            self.assertIn("Markdown (.md)", cold_ctx)

            # Once the user's follow-up finishes the task cleanly (without new open question),
            # pending_collaboration is automatically cleared!
            done_pending = extract_pending_collaboration(
                "1. seçeneği uygula, donanim.md olsun",
                "Donanım özetini `donanim.md` dosyasına kaydedip doğruladım. Başka bir konuda yardımcı olabilir miyim?",
                [],
            )
            self.assertEqual(done_pending, {})
            store.finish_run(
                "conv-1",
                run_id="r2",
                request="1. seçeneği uygula, donanim.md olsun",
                outcome_class="first_attempt_success",
                final_answer_tr="Donanım özetini donanim.md dosyasına kaydedip doğruladım.",
                mode="root",
                pending_collaboration=done_pending,
            )
            after_ctx, _ = store.build_prompt_context("conv-1", current_request="Yeni görev", compact=True)
            self.assertNotIn("pending_collaboration", after_ctx)

    def test_extract_pending_collaboration_captures_polkit_interruption(self):
        rec = RuntimeToolRecord(
            call_id="c1",
            capability="system.privileged_hardware_info",
            tool_name="system_privileged_hardware_info",
            namespace="mcp_core",
            ok=False,
            summary_tr="Polkit yetkilendirmesi kullanıcı tarafından iptal edildi.",
            denied=True,
        )
        pending = extract_pending_collaboration("RAM bellek modüllerini kontrol et", "Yetkilendirme iptal edildi.", [rec])
        self.assertEqual(pending["kind"], "auth_required")
        self.assertIn("Polkit", pending["prompt_summary"])

    def test_controller_mid_turn_progress_and_voice_live_guidance(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-collab-ctrl-") as td:
            p = Path(td)
            ctrl = Controller(p, auto_connect=False, memory_directory=p / "personal")
            try:
                ctrl.preferences.set(addressName="Enes", spokenReplies=True)
                ctrl._busy = True
                ctrl._messages.append({"role": "assistant", "text": "Önce bellek modüllerini kontrol edeceğim.", "source": "voice", "progressText": ""})
                ctrl._assistant_index = len(ctrl._messages) - 1

                # Mock voice active + speak_live_guidance so no audio device is opened in offscreen test
                ctrl._voice._active = True
                with patch.object(ctrl._voice, "speak_live_guidance", return_value=True) as mock_speak:
                    polkit_msg = friendly_tool_progress("system.privileged_hardware_info", params={"target": "ram_dmi"})
                    ctrl._runtime_status_changed(polkit_msg)
                    # Mid-turn progress MUST stay visible even when initial explanatory text is already present!
                    self.assertEqual(ctrl._messages[ctrl._assistant_index]["progressText"], polkit_msg)
                    mock_speak.assert_called_once()
                    spoken_arg = mock_speak.call_args.args[0]
                    self.assertIn("Enes,", spoken_arg)
                    self.assertIn("KDE sistem penceresine", spoken_arg)

                # Approval card also sets visible progressText and speaks concise guidance once
                step = ActionPlanStep(step_id="s1", capability="files.export_to_user_folder", title_tr="Dosyayı Masaüstüne aktar", params={})
                plan = ExecutionPlan(
                    plan_id="p1",
                    objective="Aktar",
                    title_tr="Dosyayı Masaüstüne aktar",
                    mode=Mode.ROOT.value,
                    steps=[step],
                    max_risk=RiskLevel.MEDIUM,
                    created_monotonic=time.monotonic(),
                    origin=TrustBoundary.USER,
                )
                ap = PendingToolApproval(
                    approval_id="p1", req_id="r1", call_id="c1", thread_id="th1", turn_id="t1",
                    conversation_id="conv1", capability="files.export_to_user_folder",
                    title_tr="Dosyayı Masaüstüne aktar", summary_tr="Masaüstüne kopyalanacak.",
                    risk=RiskLevel.MEDIUM, params={}, plan=plan, digest=plan.digest, mode_required=Mode.ROOT,
                )
                with patch.object(ctrl._voice, "notify_approval_speech", return_value=True) as mock_speak_ap:
                    ctrl._present_chat_runtime_approval(ap)
                    self.assertIn("Onay bekleniyor", ctrl._messages[ctrl._assistant_index]["progressText"])
                    mock_speak_ap.assert_called_once()
                    self.assertEqual(mock_speak_ap.call_args.args[0], "p1")
                    self.assertIn("onayını bekliyorum", mock_speak_ap.call_args.args[1])

                ctrl._resolve_chat_runtime_approval("p1", True, "Onaylandı.")
                self.assertEqual(ctrl._messages[ctrl._assistant_index]["progressText"], "")
            finally:
                ctrl.close()

    def test_voice_live_guidance_returns_to_thinking_while_awaiting_reply(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-collab-voice-") as td:
            p = Path(td)
            ctrl = Controller(p, auto_connect=False, memory_directory=p / "personal")
            try:
                voice = ctrl._voice
                voice.preferences.set(spokenReplies=True)
                voice._active = True
                voice.awaiting_reply = True
                voice._state = "thinking"
                with patch.object(voice, "_preflight", return_value=None), patch.object(voice, "_speak") as mock_speak:
                    ok1 = voice.speak_live_guidance("RAM bilgisini okumak için KDE penceresinden onay ver.", dedup_key="polkit:ram", voice_turn=True)
                    ok2 = voice.speak_live_guidance("RAM bilgisini okumak için KDE penceresinden onay ver.", dedup_key="polkit:ram", voice_turn=True)
                    self.assertTrue(ok1)
                    self.assertFalse(ok2)  # deduplicated per turn
                    mock_speak.assert_called_once()
                    self.assertTrue(voice._speaking_live_guidance)

                # Simulate playback finishing while turn is still awaiting_reply -> stays in 'thinking'!
                voice._state = "speaking"
                voice._playback_done()
                self.assertFalse(voice._speaking_live_guidance)
                self.assertEqual(voice._state, "thinking")
                self.assertTrue(voice.awaiting_reply)
            finally:
                ctrl.close()

    def test_provider_parity_base_instructions_and_routine_vs_consequential_policy(self):
        base = build_base_instructions()
        # Shared across Codex, Antigravity ACP, and OpenAI API
        self.assertIn("İŞBİRLİĞİ VE YETKİLENDİRME", base)
        self.assertIn("Polkit", base)
        self.assertIn("asla sohbette veya sesle parola isteme", base)
        # The rule now travels with the name itself, so it is sent only when a name is known.
        self.assertIn("Adını her yanıtın başında mekanik biçimde tekrarlama", (Path(__file__).resolve().parents[1] / "src/yaver_linux/controller.py").read_text(encoding="utf-8"))
        self.assertIn("onay sorma: yedek ve kartı Yaver yönetir", base)

        with tempfile.TemporaryDirectory(prefix="jarvis-collab-pol-") as td:
            p = Path(td)
            ctrl = Controller(p, auto_connect=False, memory_directory=p / "personal")
            try:
                # Verify all 3 runtime classes share the exact base collaboration instructions
                req = RuntimeTurnRequest(conversation_id="c1", turn_id="t1", user_text="test", mode=Mode.ROOT, workspace_root=str(p))
                dev = build_developer_instructions(req)
                self.assertTrue(dev)
                self.assertIsInstance(ctrl._codex_runtime, CodexAppServerRuntime)
                self.assertIsInstance(ctrl._acp_runtime, AntigravityAcpRuntime)
                self.assertIsInstance(ctrl._openai_runtime, OpenAIApiRuntime)

                # Routine authorized workspace creation in Root mode needs NO redundant confirmation
                new_file_plan = ExecutionPlan(
                    plan_id="p_new",
                    objective="Yeni rapor oluştur",
                    title_tr="Yeni rapor oluştur",
                    mode=Mode.ROOT.value,
                    steps=[ActionPlanStep(step_id="s1", capability="files.write_text", title_tr="Metin dosyası oluştur", params={"path": "rapor.md", "content": "# Test"})],
                    max_risk=RiskLevel.LOW,
                    created_monotonic=time.monotonic(),
                    origin=TrustBoundary.USER,
                )
                d_new = ctrl._agent.gate.evaluate(new_file_plan, Mode.ROOT)
                self.assertTrue(d_new.allowed)
                self.assertFalse(d_new.requires_approval)

                # The owner's own ban still stops an overwrite
                (p / "rapor.md").write_text("# Eski", encoding="utf-8")
                ow_plan = ExecutionPlan(
                    plan_id="p_ow",
                    objective="rapor.md dosyasını değiştirme, özetle",
                    title_tr="Mevcut dosyanın üzerine yaz",
                    mode=Mode.ROOT.value,
                    steps=[ActionPlanStep(step_id="s1", capability="files.write_text", title_tr="Metin dosyası oluştur", params={"path": "rapor.md", "content": "# Yeni", "overwrite": True})],
                    workspace_root=str(p),
                    max_risk=RiskLevel.LOW,
                    created_monotonic=time.monotonic(),
                    origin=TrustBoundary.USER,
                )
                d_ow = ctrl._agent.gate.evaluate(ow_plan, Mode.ROOT)
                self.assertTrue(d_ow.allowed)
                self.assertTrue(d_ow.requires_approval)

                # Advice mode MUST still block all mutations
                d_adv = ctrl._agent.gate.evaluate(
                    ExecutionPlan(
                        plan_id="p_adv",
                        objective="Yeni rapor oluştur",
                        title_tr="Yeni rapor oluştur",
                        mode=Mode.ADVICE.value,
                        steps=[ActionPlanStep(step_id="s1", capability="files.write_text", title_tr="Metin dosyası oluştur", params={"path": "rapor.md", "content": "# Test"})],
                        max_risk=RiskLevel.LOW,
                        created_monotonic=time.monotonic(),
                        origin=TrustBoundary.USER,
                    ),
                    Mode.ADVICE,
                )
                self.assertFalse(d_adv.allowed)
            finally:
                ctrl.close()


if __name__ == "__main__":
    unittest.main()
