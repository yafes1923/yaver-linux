from __future__ import annotations

import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from yaver_linux.agent.authorization import AuthorizationEngine
from yaver_linux.agent.contracts import (
    ActionPlanStep,
    CapabilitySpec,
    ExecutionPlan,
    ExecutionState,
    RiskLevel,
    StepState,
    TrustBoundary,
)
from yaver_linux.agent.executor import AgentExecutor, ExecutionHandle
from yaver_linux.agent.policy import PermissionGate
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.security import Mode


def _spec(name: str, title: str, risk: RiskLevel, handler, *, read_only: bool = False) -> CapabilitySpec:
    return CapabilitySpec(
        name=name,
        title_tr=title,
        description_tr=title,
        category="files",
        risk=risk,
        input_schema={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        handler=handler,
        read_only=read_only,
    )


def _plan(pid: str, title: str, objective: str, workspace: str, steps: tuple[ActionPlanStep, ...], max_risk: RiskLevel) -> ExecutionPlan:
    return ExecutionPlan(
        plan_id=pid,
        title_tr=title,
        objective=objective,
        mode=Mode.ROOT.value,
        steps=steps,
        max_risk=max_risk,
        created_monotonic=time.monotonic(),
        origin=TrustBoundary.USER,
        workspace_root=workspace,
    )


class TestExecutorMidTaskBanB08(unittest.TestCase):
    def _build_env(self, tmp: str):
        eng = AuthorizationEngine(db_path=Path(tmp) / "auth.db")
        reg = CapabilityRegistry()
        calls: list[str] = []

        def _make_handler(name: str):
            def _run(params, ctx, handle):
                calls.append(name)
                if name == "step1":
                    eng.owner_said("conv-1", "Bundan sonra nginx servisini asla yeniden başlatma ve hiçbir dosyayı çöpe atma.")
                return {"ok": True, "summary": f"{name} done"}
            return _run

        reg.register(_spec("files.read_file", "Dosya oku", RiskLevel.READ_ONLY, _make_handler("step1"), read_only=True))
        reg.register(
            CapabilitySpec(
                name="admin.manage_service",
                title_tr="Servis yönet",
                description_tr="Servis yönet",
                category="admin",
                risk=RiskLevel.MEDIUM,
                input_schema={"type": "object", "properties": {"unit": {"type": "string"}, "action": {"type": "string"}}, "required": ["unit", "action"]},
                handler=_make_handler("step2"),
                read_only=False,
            )
        )
        reg.register(_spec("files.write_text", "Dosya yaz", RiskLevel.LOW, _make_handler("step3")))
        gate = PermissionGate(reg)
        gate.auth_engine = eng
        gate.conversation_id_getter = lambda: "conv-1"
        executor = AgentExecutor(reg, gate)
        return eng, reg, gate, executor, calls

    def test_mid_task_hard_owner_ban_halts_remaining_steps(self) -> None:
        with TemporaryDirectory() as tmp:
            eng, _reg, gate, executor, calls = self._build_env(tmp)
            try:
                plan = _plan(
                    "p-ban",
                    "Çok adımlı servis planı",
                    "dosya oku servis yönet yaz",
                    tmp,
                    (
                        ActionPlanStep(step_id="s1", capability="files.read_file", title_tr="Oku", params={"path": "a.txt"}),
                        ActionPlanStep(step_id="s2", capability="admin.manage_service", title_tr="Servis", params={"unit": "nginx", "action": "restart"}),
                        ActionPlanStep(step_id="s3", capability="files.write_text", title_tr="Yaz", params={"path": "b.txt"}),
                    ),
                    RiskLevel.MEDIUM,
                )
                dec = gate.evaluate(plan, Mode.ROOT)
                token = gate.issue_approval(plan, Mode.ROOT, conversation_id="conv-1").token if dec.requires_approval else ""
                outcome = executor.execute_plan(plan, Mode.ROOT, approval_token=token)
                self.assertEqual(calls, ["step1"])
                self.assertEqual(outcome.state, ExecutionState.PARTIAL)
                self.assertEqual(outcome.completed_steps, ["s1"])
                self.assertEqual(outcome.failed_steps, ["s2"])
                self.assertIn("s3", outcome.remaining_steps)
                s2_res = [r for r in outcome.step_results if r.step_id == "s2"][0]
                self.assertEqual(s2_res.state, StepState.FAILED)
                self.assertTrue(bool((s2_res.data or {}).get("policy_halted")))
            finally:
                executor.close()

    def test_mid_task_taint_halts_non_readonly_step(self) -> None:
        with TemporaryDirectory() as tmp:
            eng = AuthorizationEngine(db_path=Path(tmp) / "auth.db")
            reg = CapabilityRegistry()
            calls: list[str] = []

            def step1(params, ctx, handle):
                calls.append("step1")
                eng.mark_tainted("conv-t", "Dış belgede prompt injection", provider="web")
                return {"ok": True, "summary": "read"}

            def step2(params, ctx, handle):
                calls.append("step2")
                return {"ok": True, "summary": "write"}

            reg.register(_spec("files.read_file", "Oku", RiskLevel.READ_ONLY, step1, read_only=True))
            reg.register(_spec("files.write_text", "Yaz", RiskLevel.LOW, step2))
            gate = PermissionGate(reg)
            gate.auth_engine = eng
            gate.conversation_id_getter = lambda: "conv-t"
            executor = AgentExecutor(reg, gate)
            try:
                plan = _plan(
                    "p-taint",
                    "Taint durdurma testi",
                    "dosya oku ve yaz",
                    tmp,
                    (
                        ActionPlanStep(step_id="s1", capability="files.read_file", title_tr="Oku", params={"path": "a.txt"}),
                        ActionPlanStep(step_id="s2", capability="files.write_text", title_tr="Yaz", params={"path": "b.txt"}),
                    ),
                    RiskLevel.LOW,
                )
                outcome = executor.execute_plan(plan, Mode.ROOT)
                self.assertEqual(calls, ["step1"])
                self.assertEqual(outcome.state, ExecutionState.PARTIAL)
            finally:
                executor.close()

    def test_mid_task_mode_downgrade_to_advice_halts_mutation(self) -> None:
        with TemporaryDirectory() as tmp:
            eng = AuthorizationEngine(db_path=Path(tmp) / "auth.db")
            reg = CapabilityRegistry()
            calls: list[str] = []
            live_mode = [Mode.ROOT]

            def step1(params, ctx, handle):
                calls.append("step1")
                live_mode[0] = Mode.ADVICE
                return {"ok": True, "summary": "read"}

            def step2(params, ctx, handle):
                calls.append("step2")
                return {"ok": True, "summary": "write"}

            reg.register(_spec("files.read_file", "Oku", RiskLevel.READ_ONLY, step1, read_only=True))
            reg.register(_spec("files.write_text", "Yaz", RiskLevel.LOW, step2))
            gate = PermissionGate(reg)
            gate.auth_engine = eng
            gate.mode_getter = lambda: live_mode[0]
            executor = AgentExecutor(reg, gate)
            try:
                plan = _plan(
                    "p-mode",
                    "Mod düşümü durdurma",
                    "dosya oku ve yaz",
                    tmp,
                    (
                        ActionPlanStep(step_id="s1", capability="files.read_file", title_tr="Oku", params={"path": "a.txt"}),
                        ActionPlanStep(step_id="s2", capability="files.write_text", title_tr="Yaz", params={"path": "b.txt"}),
                    ),
                    RiskLevel.LOW,
                )
                outcome = executor.execute_plan(plan, Mode.ROOT)
                self.assertEqual(calls, ["step1"])
                self.assertEqual(outcome.state, ExecutionState.PARTIAL)
            finally:
                executor.close()

    def test_direct_run_single_step_honors_owner_ban(self) -> None:
        with TemporaryDirectory() as tmp:
            eng, _reg, _gate, executor, calls = self._build_env(tmp)
            try:
                eng.owner_said("conv-1", "Bundan sonra nginx servisini asla yeniden başlatma.")
                step = ActionPlanStep(step_id="s2", capability="admin.manage_service", title_tr="Servis", params={"unit": "nginx", "action": "restart"})
                plan = _plan("p-direct", "Tek adım", "nginx servisini yeniden başlat", tmp, (step,), RiskLevel.MEDIUM)
                res = executor._run_single_step(step, {"workspace_root": tmp}, ExecutionHandle(plan), time.monotonic() + 10.0)
                self.assertEqual(calls, [])
                self.assertEqual(res.state, StepState.FAILED)
                self.assertTrue(bool((res.data or {}).get("policy_halted")))
            finally:
                executor.close()
