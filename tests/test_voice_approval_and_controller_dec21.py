"""Hata 1, 2, 3, 4, 5 Controller entegrasyon testleri (sesli onay, görev yaşam döngüsü, tekil onay durumu)."""
from __future__ import annotations

import time
import types
import unittest
from unittest.mock import MagicMock

from yaver_linux.controller import Controller
from yaver_linux.security import Mode


def _make_stub_controller(*, mode=Mode.ROOT, pkg_state="Onay bekliyor", pkg_age=5.0, presence_ok=True, tts_echo=False):
    ctrl = Controller.__new__(Controller)
    ctrl._closed = False
    ctrl._mode = mode
    ctrl._busy = False
    ctrl._from_voice = False
    ctrl._conversation_id = "conv-test-1"
    ctrl._turn_id = "turn-1"
    ctrl._turn_query = ""
    ctrl._turn_goal = ""
    ctrl._last_turn_status = ""
    ctrl._turn_relation = "new_independent_task"
    ctrl._active_checkpoint_id = ""
    ctrl._pending_seed_failed_methods = []
    ctrl._turn_ledger = None
    ctrl._turn_redirections = []
    ctrl._explicit_redirect_text = ""
    ctrl._pending_followup = None
    ctrl._vision_capture = False
    ctrl._vision_sending = False
    ctrl._pending_vision = None
    ctrl._native_visual_pending = None
    ctrl._deferred_voice_command = None
    ctrl._record = MagicMock()
    ctrl._op_notifier = MagicMock()
    ctrl.presentMainWindow = MagicMock()
    ctrl.sendMessage = MagicMock(return_value=True)
    ctrl._cancel_active_turn = MagicMock(return_value="cancelled")

    voice = MagicMock()
    voice.state = "thinking"
    voice.active = True
    voice.continuous = True
    voice.awaiting_reply = False
    voice._last_stt_confidence = {"avgLogprob": -0.78, "noSpeechProb": 0.10, "uncertain": False, "veryLowConfidence": False}
    voice.is_likely_tts_echo = MagicMock(return_value=tts_echo)
    ctrl._voice = voice

    pkg = MagicMock()
    pkg.review = {"operation": "update", "package": "", "count": 45, "download": "835,8 MiB", "requires_snapshot": True} if pkg_state else {}
    pkg.hasReview = bool(pkg.review)
    pkg.state = pkg_state
    pkg.active = bool(pkg.review)
    pkg.busy = False
    pkg.canApprove = pkg_state == "Onay bekliyor"
    pkg.reviewDigest = "digest-update-45"
    pkg.confirmationTarget = "system-update"
    pkg._issued = time.time() - pkg_age
    pkg._operation_id = "op-upd-1"
    pkg.output = ""
    pkg.presence = MagicMock(return_value=presence_ok)

    def _approve(*_a, **_kw):
        pkg.busy = True
        pkg.state = "Yetkilendirme bekleniyor"

    pkg.approve = MagicMock(side_effect=_approve)
    pkg.cancel = MagicMock(return_value=True)
    ctrl._packages = pkg

    agent = MagicMock()
    agent._awaiting_approval = False
    agent._runtime_approval_id = ""
    agent._plan = None
    agent.busy = False
    agent.active = False
    agent.canApprove = False
    agent.task_context = MagicMock()
    agent.task_context._load = MagicMock(return_value={})
    ctrl._agent = agent

    runtime = MagicMock()
    runtime.pending_approvals = {}
    ctrl._runtime = runtime

    actions = MagicMock()
    actions.plan = None
    actions.busy = False
    ctrl._actions = actions

    dt = MagicMock()
    dt.plan = None
    ctrl._desktop_tasks = dt

    net = MagicMock()
    net.busy = False
    ctrl._network = net
    return ctrl


class VoiceApprovalAndControllerTests(unittest.TestCase):
    def test_voice_approves_pending_system_update_with_natural_turkish_phrases(self):
        for phrase in (
            "Onaylıyorum",
            "Evet, onaylıyorum.",
            "Güncellemeyi onaylıyorum.",
            "Tamam, devam et.",
            "Evet, yapabilirsin.",
        ):
            ctrl = _make_stub_controller()
            ctrl._voice_message(phrase)
            ctrl._packages.approve.assert_called_once_with(False, "system-update", "digest-update-45")
            ctrl.sendMessage.assert_not_called()
            reply_text = ctrl._voice.reply.call_args[0][0]
            self.assertIn("Polkit" if "Polkit" in reply_text else "yetkilendirme", reply_text.casefold())
            self.assertIn("yedek" if "yedek" in reply_text.casefold() else "yedeği", reply_text.casefold())

    def test_voice_rejects_pending_system_update_and_never_approves_negation(self):
        for phrase in ("Hayır, iptal et.", "Vazgeçtim.", "Onaylamıyorum.", "İptal et"):
            ctrl = _make_stub_controller()
            ctrl._voice_message(phrase)
            ctrl._packages.approve.assert_not_called()
            ctrl._packages.cancel.assert_called_once()

    def test_tts_speaker_echo_never_approves_pending_update(self):
        ctrl = _make_stub_controller(tts_echo=True)
        ctrl._voice_message("Onaylıyorum")
        ctrl._packages.approve.assert_not_called()
        ctrl._packages.cancel.assert_not_called()

    def test_ambiguous_voice_approval_with_multiple_pending_asks_user_instead_of_running(self):
        ctrl = _make_stub_controller()
        # Add a second pending runtime approval alongside system update
        ctrl._runtime.pending_approvals = {"apr-2": {"title_tr": "Dosya silme", "capability": "files.trash"}}
        ctrl._agent._awaiting_approval = True
        ctrl._agent._runtime_approval_id = "apr-2"
        ctrl._agent._plan = types.SimpleNamespace(digest="dig-2", summary_tr="Dosya silme")
        ctrl._agent.canApprove = True

        ctrl._voice_message("Onaylıyorum")
        ctrl._packages.approve.assert_not_called()
        ctrl._agent.approvePlan.assert_not_called()
        spoken = ctrl._voice.reply.call_args[0][0]
        self.assertIn("birden fazla", spoken.casefold())

        # Naming the specific operation ("Güncellemeyi onaylıyorum") resolves ambiguity safely
        ctrl._voice_message("Güncellemeyi onaylıyorum")
        ctrl._packages.approve.assert_called_once()
        ctrl._agent.approvePlan.assert_not_called()

    def test_expired_backup_or_advice_mode_or_unfocused_window_blocks_voice_approval(self):
        # Expired (>120s)
        c_exp = _make_stub_controller(pkg_age=135.0)
        # _collect_pending_approvals treats expired as non-approvable; sendMessage path also guards >120s
        self.assertEqual(c_exp._collect_pending_approvals(), [])

        # Backup confirmation required cannot be bypassed by generic voice approval
        c_bak = _make_stub_controller(pkg_state="Yedek onayı bekliyor")
        c_bak._packages.canApprove = True
        c_bak._voice_message("Onaylıyorum")
        c_bak._packages.approve.assert_not_called()

        # Advice mode blocks execution
        c_adv = _make_stub_controller(mode=Mode.ADVICE)
        c_adv._voice_message("Onaylıyorum")
        c_adv._packages.approve.assert_not_called()

        # Unfocused window brings window to front instead of silently opening Polkit in background
        c_bg = _make_stub_controller(presence_ok=False)
        c_bg._voice_message("Onaylıyorum")
        c_bg._packages.approve.assert_not_called()
        c_bg.presentMainWindow.assert_called_once()

    def test_runtime_tool_approval_voice_accept_and_reject(self):
        ctrl = _make_stub_controller(pkg_state="")
        ctrl._agent._awaiting_approval = True
        ctrl._agent._runtime_approval_id = "apr-99"
        ctrl._agent._plan = types.SimpleNamespace(digest="plan-dig-99", summary_tr="Komut çalıştır")
        ctrl._agent.canApprove = True

        ctrl._voice_message("Evet, yapabilirsin.")
        ctrl._agent.approvePlan.assert_called_once_with("plan-dig-99")

        ctrl2 = _make_stub_controller(pkg_state="")
        ctrl2._agent._awaiting_approval = True
        ctrl2._agent._runtime_approval_id = "apr-100"
        ctrl2._agent._plan = types.SimpleNamespace(digest="plan-dig-100", summary_tr="Komut çalıştır")
        ctrl2._agent.canApprove = True

        ctrl2._voice_message("Hayır, vazgeçtim.")
        ctrl2._agent.approvePlan.assert_not_called()
        ctrl2._agent.rejectPlan.assert_called_once()

    def test_turn_relation_separates_completed_task_from_new_independent_request(self):
        ctrl = _make_stub_controller(pkg_state="")
        ctrl._last_turn_status = "completed"
        ctrl._turn_goal = "Tamam, kapat burayı"
        rel_new = ctrl._classify_incoming_turn_relation("Sistemi güncelle")
        self.assertEqual(rel_new.kind, "new_independent_task")

        ctrl._last_turn_status = "partial"
        ctrl._active_checkpoint_id = "cp-1"
        rel_follow = ctrl._classify_incoming_turn_relation("Devam et")
        self.assertEqual(rel_follow.kind, "active_task_followup")

        rel_anaph = ctrl._classify_incoming_turn_relation("Bunu daha kısa özetle")
        self.assertEqual(rel_anaph.kind, "active_task_followup")


if __name__ == "__main__":
    unittest.main()
