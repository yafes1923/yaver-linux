"""Focused tests for approval/takeover handoff, scoped transfer grants, and task card state (2026-12-21)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from yaver_linux.agent.authorization import AuthorizationEngine, AuthorizationRequest
from yaver_linux.agent.continuation import collect_open_criteria
from yaver_linux.agent.contracts import RiskLevel, TrustBoundary
from yaver_linux.agent.control_presence import TAKEOVER_TR, ControlPresence, UserTakeover
from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
from yaver_linux.controller import Controller
from yaver_linux.security import Mode


def _spec(cap: str, *, risk: RiskLevel = RiskLevel.MEDIUM, reversible: bool = False, read_only: bool = False):
    return SimpleNamespace(
        capability=cap,
        title_tr=cap,
        risk=risk,
        reversible=reversible,
        read_only=read_only,
        requires_approval_in_root=False,
    )


def _verdict(decision: str = "allow", category: str = ""):
    return SimpleNamespace(decision=decision, category=category, reason_tr="")


class ApprovalTakeoverScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _engine(self) -> AuthorizationEngine:
        return AuthorizationEngine(db_path=self.tmp_path / "auth.sqlite3")

    def test_unknown_target_data_transfer_approval_fails_closed(self) -> None:
        img = self.tmp_path / "yaver-orb.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\n")

        engine = self._engine()
        scope = engine.begin_task_scope(
            conversation_id="c1",
            user_query="Bu konuyu forumda paylaş ve görseli ekle",
            mode=Mode.ROOT,
            origin=TrustBoundary.USER,
        )
        self.assertIsNotNone(scope)

        # No explicit URL/host -> target is unknown -> must NOT be recorded or carried across sites.
        self.assertFalse(
            engine.record_data_transfer_approval(
                conversation_id="c1",
                mode=Mode.ROOT,
                capability="desktop.paste_image",
                params={"path": str(img)},
                workspace_root=str(self.tmp_path),
            )
        )
        req_next = AuthorizationRequest(
            capability="desktop.file_dialog_select",
            params={"path": str(img), "mode": "open"},
            mode=Mode.ROOT,
            spec=_spec("desktop.file_dialog_select"),
            conversation_id="c1",
            workspace_root=str(self.tmp_path),
            user_query="devam et",
            verdict=_verdict(),
        )
        d_next = engine.authorize(req_next)
        self.assertTrue(d_next.requires_approval)
        self.assertEqual(d_next.rule_id, "boundary:data_transfer")

    def test_data_transfer_approval_respects_target_host_taint_and_new_scope(self) -> None:
        img = self.tmp_path / "shot.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\n")
        other = self.tmp_path / "other.png"
        other.write_bytes(b"\x89PNG\r\n\x1a\n")

        engine = self._engine()
        engine.begin_task_scope(
            conversation_id="c2",
            user_query="Görseli siteye yükle",
            mode=Mode.ROOT,
            origin=TrustBoundary.USER,
        )
        self.assertTrue(
            engine.record_data_transfer_approval(
                conversation_id="c2",
                mode=Mode.ROOT,
                capability="browser.upload_file",
                params={"file_path": str(img), "url": "https://a.example/upload"},
                workspace_root=str(self.tmp_path),
            )
        )

        same_host = engine.authorize(
            AuthorizationRequest(
                capability="browser.upload_file",
                params={"file_path": str(img), "url": "https://a.example/retry"},
                mode=Mode.ROOT,
                spec=_spec("browser.upload_file"),
                conversation_id="c2",
                workspace_root=str(self.tmp_path),
                verdict=_verdict(),
            )
        )
        self.assertTrue(same_host.direct_root)
        self.assertEqual(same_host.rule_id, "approved_data_transfer")

        other_file = engine.authorize(
            AuthorizationRequest(
                capability="browser.upload_file",
                params={"file_path": str(other), "url": "https://a.example/upload"},
                mode=Mode.ROOT,
                spec=_spec("browser.upload_file"),
                conversation_id="c2",
                workspace_root=str(self.tmp_path),
                verdict=_verdict(),
            )
        )
        self.assertTrue(other_file.requires_approval)
        self.assertEqual(other_file.rule_id, "boundary:data_transfer")

        other_host = engine.authorize(
            AuthorizationRequest(
                capability="browser.upload_file",
                params={"file_path": str(img), "url": "https://b.example/upload"},
                mode=Mode.ROOT,
                spec=_spec("browser.upload_file"),
                conversation_id="c2",
                workspace_root=str(self.tmp_path),
                verdict=_verdict(),
            )
        )
        self.assertTrue(other_host.requires_approval)
        self.assertEqual(other_host.rule_id, "boundary:data_transfer")

        # Taint invalidates grant immediately.
        engine.mark_tainted("c2", "prompt injection detected")
        tainted_res = engine.authorize(
            AuthorizationRequest(
                capability="browser.upload_file",
                params={"file_path": str(img), "url": "https://a.example/retry"},
                mode=Mode.ROOT,
                spec=_spec("browser.upload_file"),
                conversation_id="c2",
                workspace_root=str(self.tmp_path),
                verdict=_verdict(),
            )
        )
        self.assertTrue(tainted_res.requires_approval)
        self.assertEqual(tainted_res.rule_id, "injection_taint_gate")

    def test_non_data_transfer_boundary_never_cached(self) -> None:
        engine = self._engine()
        engine.begin_task_scope(
            conversation_id="c3",
            user_query="Test görevi",
            mode=Mode.ROOT,
            origin=TrustBoundary.USER,
        )
        pub_req = AuthorizationRequest(
            capability="desktop.click",
            params={"x": 10, "y": 10},
            mode=Mode.ROOT,
            spec=_spec("desktop.click"),
            conversation_id="c3",
            workspace_root=str(self.tmp_path),
            verdict=_verdict(category="external_interaction"),
        )
        d1 = engine.authorize(pub_req)
        self.assertTrue(d1.requires_approval)
        self.assertEqual(d1.rule_id, "boundary:publish")
        self.assertFalse(
            engine.record_data_transfer_approval(
                conversation_id="c3",
                mode=Mode.ROOT,
                capability="desktop.click",
                params={"x": 10, "y": 10},
                workspace_root=str(self.tmp_path),
            )
        )
        d2 = engine.authorize(pub_req)
        self.assertTrue(d2.requires_approval)
        self.assertEqual(d2.rule_id, "boundary:publish")

    def test_control_presence_cleared_on_end_and_consistent_hint(self) -> None:
        self.assertIn("Devam Et", TAKEOVER_TR)
        now = [10.0]
        presence = ControlPresence(available=lambda: False, clock=lambda: now[0])
        presence._taken_at = now[0]
        self.assertTrue(presence.taken_over)
        with self.assertRaises(UserTakeover):
            presence.guard("clicking", (100.0, 100.0))

        now[0] = 15.0
        presence.end()
        self.assertFalse(presence.taken_over)
        self.assertEqual(presence._requested, 15.0)
        presence.guard("clicking", (100.0, 100.0))

    def test_strategy_monitor_user_takeover_avoids_upload_advice(self) -> None:
        mon = TurnStrategyMonitor()
        res = mon.record_method_failure(
            "desktop.run_batch",
            error_text=TAKEOVER_TR,
        )
        entry = mon.method_failure_log[-1]
        self.assertEqual(entry["error_kind"], "user_takeover")
        self.assertIn("Devam Et", entry["suggested_alternative_tr"])
        self.assertNotIn("browser.upload_file", entry["suggested_alternative_tr"])
        self.assertEqual(entry["alternatives"], [])

    def test_superseded_failed_tool_not_reported_open(self) -> None:
        rt_records = [
            SimpleNamespace(capability="desktop.paste_image", ok=False, denied=False, summary_tr="err", data={}),
            SimpleNamespace(capability="desktop.paste_image", ok=True, denied=False, summary_tr="ok", data={}),
        ]
        criteria, *_ = collect_open_criteria(
            "",
            rt_records,
            unresolved_items=[{"capability": "desktop.paste_image"}],
            user_prompt="Görseli ekle",
        )
        self.assertFalse(any(c.id == "tool:desktop.paste_image" for c in criteria))

    def test_deactivate_old_task_cards_keeps_only_current(self) -> None:
        emitted = []
        fake = SimpleNamespace(
            _messages=[
                {"taskSummary": {"checkpoint_id": "cp-old", "can_resume": True, "show_resume_actions": True}},
                {"taskSummary": {"checkpoint_id": "cp-new", "can_resume": True, "show_resume_actions": True}},
            ],
            messagesChanged=SimpleNamespace(emit=lambda: emitted.append(True)),
        )
        Controller._deactivate_old_task_cards(fake, keep_checkpoint_id="cp-new")
        self.assertFalse(fake._messages[0]["taskSummary"]["can_resume"])
        self.assertFalse(fake._messages[0]["taskSummary"]["show_resume_actions"])
        self.assertTrue(fake._messages[0]["taskSummary"]["superseded"])
        self.assertTrue(fake._messages[1]["taskSummary"]["can_resume"])
        self.assertEqual(len(emitted), 1)


if __name__ == "__main__":
    unittest.main()
