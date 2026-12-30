"""Dependency-aware, cancellable, bounded multi-step AgentExecutor with verification & resource cleanup."""
from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
import threading
import time
import uuid
from typing import Any, Callable

from ..safety_constitution import inspect_plan_constitution
from ..security import Mode, PolicyError
from .contracts import (
    ActionPlanStep,
    ExecutionOutcome,
    ExecutionPlan,
    ExecutionState,
    RiskLevel,
    SchemaValidationError,
    StepResult,
    StepState,
    TrustBoundary,
    UntrustedContent,
    validate_transition,
)
from .policy import PermissionGate
from .registry import CapabilityRegistry
from .verification import ActionVerificationEngine, VerificationOutcomeStatus

MAX_PLAN_STEPS = 12
MAX_RETRIES_HARD_CAP = 2
MAX_HISTORY_ENTRIES = 50


class ExecutionHandle:
    """Tracks live state, cancellation signal, and registered cleanup hooks for one plan execution."""

    def __init__(self, plan: ExecutionPlan) -> None:
        self.plan = plan
        self.state = ExecutionState.PLANNING
        self.cancel_event = threading.Event()
        self.step_states: dict[str, StepState] = {s.step_id: StepState.PENDING for s in plan.steps}
        self._cleanups: list[Callable[[], None]] = []
        self._lock = threading.Lock()
        self.current_step_id: str = ""

    def transition(self, target: ExecutionState) -> None:
        with self._lock:
            validate_transition(self.state, target)
            self.state = target

    def cancel(self) -> None:
        self.cancel_event.set()
        self.run_cleanups()

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def register_cleanup(self, fn: Callable[[], None]) -> None:
        with self._lock:
            self._cleanups.append(fn)

    def run_cleanups(self) -> None:
        with self._lock:
            fns = list(reversed(self._cleanups))
            self._cleanups.clear()
        for fn in fns:
            try:
                fn()
            except Exception:
                pass


def topological_order(steps: tuple[ActionPlanStep, ...]) -> list[ActionPlanStep]:
    """Validate step IDs, dependencies, and return deterministic topological execution order."""
    if not 1 <= len(steps) <= MAX_PLAN_STEPS:
        raise PolicyError(f"Görev planı 1 ile {MAX_PLAN_STEPS} arasında adım içermelidir.")
    by_id: dict[str, ActionPlanStep] = {}
    for step in steps:
        if not step.step_id or step.step_id in by_id:
            raise PolicyError(f"Geçersiz veya tekrarlı adım kimliği: {step.step_id!r}")
        by_id[step.step_id] = step

    indegree: dict[str, int] = {s.step_id: 0 for s in steps}
    dependents: dict[str, list[str]] = {s.step_id: [] for s in steps}
    for step in steps:
        for dep in step.depends_on:
            if dep not in by_id:
                raise PolicyError(f"Adım '{step.step_id}' bilinmeyen bağımlılığa işaret ediyor: {dep}")
            indegree[step.step_id] += 1
            dependents[dep].append(step.step_id)

    queue = deque([s.step_id for s in steps if indegree[s.step_id] == 0])
    ordered: list[ActionPlanStep] = []
    while queue:
        sid = queue.popleft()
        ordered.append(by_id[sid])
        for child in dependents[sid]:
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)

    if len(ordered) != len(steps):
        raise PolicyError("Görev planında döngüsel adım bağımlılığı tespit edildi; yürütme reddedildi.")
    return ordered


class AgentExecutor:
    """Deterministic multi-step execution engine shared by all Phase 4 computer-control capabilities."""

    def __init__(
        self,
        registry: CapabilityRegistry,
        gate: PermissionGate,
        *,
        task_store=None,
        clock: Callable[[], float] = time.monotonic,
        max_task_timeout_s: float = 120.0,
        verification_engine: ActionVerificationEngine | None = None,
    ) -> None:
        self.registry = registry
        self.gate = gate
        self.task_store = task_store
        self.clock = clock
        self.max_task_timeout_s = max_task_timeout_s
        self.verification_engine = verification_engine or ActionVerificationEngine(clock=clock)
        self._history: deque[ExecutionOutcome] = deque(maxlen=MAX_HISTORY_ENTRIES)
        self._active_lock = threading.Lock()
        self._active_handle: ExecutionHandle | None = None
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="jarvis-agent")

    @property
    def history(self) -> list[ExecutionOutcome]:
        return list(self._history)

    @property
    def active_handle(self) -> ExecutionHandle | None:
        with self._active_lock:
            return self._active_handle

    def cancel_active(self) -> bool:
        handle = self.active_handle
        if handle is None:
            return False
        handle.cancel()
        return True

    def build_plan(
        self,
        title_tr: str,
        objective: str,
        steps: list[ActionPlanStep] | tuple[ActionPlanStep, ...],
        mode: Mode,
        *,
        origin: TrustBoundary = TrustBoundary.USER,
        warnings: tuple[str, ...] = (),
        affected_paths: tuple[str, ...] = (),
        affected_services: tuple[str, ...] = (),
        workspace_root: str = "",
        ttl_seconds: float = 120.0,
    ) -> ExecutionPlan:
        """Validate schemas, dependencies, and compute risk + digest for a new ExecutionPlan."""
        step_tuple = tuple(steps)
        ordered = topological_order(step_tuple)
        validated_steps: list[ActionPlanStep] = []
        max_risk = RiskLevel.READ_ONLY
        for step in ordered:
            spec = self.registry.get(step.capability)
            if spec is None:
                raise PolicyError(f"Desteklenmeyen yetenek: {step.capability}")
            validated_params = self.registry.validate_params(step.capability, step.params)
            if spec.risk > max_risk:
                max_risk = spec.risk
            validated_steps.append(
                ActionPlanStep(
                    step_id=step.step_id,
                    capability=step.capability,
                    title_tr=step.title_tr,
                    params=validated_params,
                    depends_on=step.depends_on,
                    continue_on_error=step.continue_on_error,
                    timeout_s=step.timeout_s,
                    max_retries=step.max_retries,
                    preview_command=step.preview_command,
                    fallback_capability=step.fallback_capability,
                    fallback_params=step.fallback_params,
                )
            )
        return ExecutionPlan(
            plan_id=uuid.uuid4().hex,
            title_tr=title_tr,
            objective=objective,
            mode=mode.value,
            steps=tuple(validated_steps),
            max_risk=max_risk,
            created_monotonic=self.clock(),
            ttl_seconds=ttl_seconds,
            origin=origin,
            warnings=tuple(warnings),
            affected_paths=tuple(affected_paths),
            affected_services=tuple(affected_services),
            workspace_root=workspace_root,
        )

    def execute_plan(
        self,
        plan: ExecutionPlan,
        mode: Mode,
        *,
        approval_token: str = "",
        on_step_update: Callable[[StepResult | None, ExecutionHandle], None] | None = None,
        handle: ExecutionHandle | None = None,
    ) -> ExecutionOutcome:
        """Execute a validated ExecutionPlan synchronously (safe to call from worker thread)."""
        started = self.clock()
        handle = handle or ExecutionHandle(plan)

        # Defense-in-depth: Permanent Safety Constitution cannot be bypassed even on direct executor calls
        const_v = inspect_plan_constitution(plan, mode)
        if const_v.decision == "deny":
            handle.transition(ExecutionState.DENIED)
            outcome = ExecutionOutcome(
                plan_id=plan.plan_id,
                digest=plan.digest,
                title_tr=plan.title_tr,
                state=ExecutionState.DENIED,
                summary_tr=const_v.reason_tr,
                remaining_steps=[s.step_id for s in plan.steps],
                duration_ms=max(0, int(round((self.clock() - started) * 1000))),
                error=const_v.reason_tr,
                warnings=list(plan.warnings),
            )
            self._record_outcome(plan, outcome)
            return outcome

        decision = self.gate.evaluate(plan, mode)
        if not decision.allowed:
            handle.transition(ExecutionState.DENIED)
            outcome = ExecutionOutcome(
                plan_id=plan.plan_id,
                digest=plan.digest,
                title_tr=plan.title_tr,
                state=ExecutionState.DENIED,
                summary_tr=decision.suggestion_preview_tr or decision.reason_tr,
                remaining_steps=[s.step_id for s in plan.steps],
                duration_ms=max(0, int(round((self.clock() - started) * 1000))),
                error=decision.reason_tr,
                warnings=list(plan.warnings),
            )
            self._record_outcome(plan, outcome)
            return outcome

        if decision.requires_approval:
            handle.transition(ExecutionState.AWAITING_APPROVAL)
            try:
                self.gate.consume_approval(approval_token, plan, mode)
            except PolicyError as exc:
                handle.transition(ExecutionState.DENIED)
                outcome = ExecutionOutcome(
                    plan_id=plan.plan_id,
                    digest=plan.digest,
                    title_tr=plan.title_tr,
                    state=ExecutionState.DENIED,
                    summary_tr=str(exc),
                    remaining_steps=[s.step_id for s in plan.steps],
                    duration_ms=max(0, int(round((self.clock() - started) * 1000))),
                    error=str(exc),
                    warnings=list(plan.warnings),
                )
                self._record_outcome(plan, outcome)
                return outcome

        handle.transition(ExecutionState.READY)
        if handle.cancelled:
            handle.transition(ExecutionState.CANCELLED)
            outcome = ExecutionOutcome(
                plan_id=plan.plan_id,
                digest=plan.digest,
                title_tr=plan.title_tr,
                state=ExecutionState.CANCELLED,
                summary_tr="Görev başlamadan kullanıcı tarafından iptal edildi.",
                remaining_steps=[s.step_id for s in plan.steps],
                duration_ms=max(0, int(round((self.clock() - started) * 1000))),
            )
            self._record_outcome(plan, outcome)
            return outcome

        with self._active_lock:
            self._active_handle = handle

        step_results: list[StepResult] = []
        completed_ids: list[str] = []
        failed_ids: list[str] = []
        skipped_ids: list[str] = []
        remaining_ids: list[str] = [s.step_id for s in plan.steps]
        context: dict[str, Any] = {
            "step_outputs": {},
            "artifacts": {},
            "workspace_root": plan.workspace_root,
            "mode": mode,
            "plan_objective": plan.objective,
            "plan_approved": bool(decision.requires_approval),
        }
        try:
            from .authorization import engine_for

            cid = str(self.gate.conversation_id_getter() or "") if callable(getattr(self.gate, "conversation_id_getter", None)) else ""
            eng = engine_for(self.gate)
            scope = eng.active_scope(cid, mode=mode) if cid else None
            context["initial_tainted"] = bool(
                (scope is not None and scope.tainted)
                or (cid and cid in getattr(eng, "_tainted_conversations", {}))
            )
            context["initial_step_bans"] = {
                s.step_id: eng.owner_ban(
                    s.capability,
                    s.params,
                    conversation_id=cid,
                    instruction=plan.objective,
                    spec=self.registry.get(s.capability),
                )
                for s in plan.steps
            }
        except Exception:
            context["initial_tainted"] = False
            context["initial_step_bans"] = {}
        if not decision.requires_approval and any(s.capability == "desktop.screen_share_start" for s in plan.steps):
            context["reuse_share_only"] = True
        deadline = started + self.max_task_timeout_s
        timed_out_global = False

        try:
            handle.transition(ExecutionState.RUNNING)
            ordered = topological_order(plan.steps)
            failed_set: set[str] = set()

            for step in ordered:
                if handle.cancelled:
                    break
                if self.clock() > deadline:
                    timed_out_global = True
                    break

                # Check dependencies
                blocked_deps = [d for d in step.depends_on if d in failed_set or d in skipped_ids]
                if blocked_deps:
                    remaining_ids.remove(step.step_id)
                    skipped_ids.append(step.step_id)
                    handle.step_states[step.step_id] = StepState.SKIPPED
                    sr = StepResult(
                        step_id=step.step_id,
                        capability=step.capability,
                        title_tr=step.title_tr,
                        state=StepState.SKIPPED,
                        summary_tr=f"Önceki adım başarısız olduğu için atlandı ({', '.join(blocked_deps)}).",
                    )
                    step_results.append(sr)
                    if on_step_update:
                        on_step_update(sr, handle)
                    continue

                handle.current_step_id = step.step_id
                handle.step_states[step.step_id] = StepState.RUNNING
                if on_step_update:
                    on_step_update(None, handle)

                sr = self._run_single_step(step, context, handle, deadline)
                remaining_ids.remove(step.step_id)
                step_results.append(sr)
                handle.step_states[step.step_id] = sr.state

                if sr.state is StepState.COMPLETED:
                    completed_ids.append(step.step_id)
                    context["step_outputs"][step.step_id] = sr.data
                    if isinstance(sr.data, dict):
                        for key in ("created_path", "target_path", "last_file", "last_dir", "app_id", "calc_result"):
                            if key in sr.data:
                                context["artifacts"][key] = sr.data[key]
                elif sr.state is StepState.CANCELLED:
                    handle.cancel_event.set()
                    if on_step_update:
                        on_step_update(sr, handle)
                    break
                else:
                    failed_ids.append(step.step_id)
                    failed_set.add(step.step_id)
                    if isinstance(sr.data, dict) and sr.data.get("policy_halted"):
                        if on_step_update:
                            on_step_update(sr, handle)
                        break
                    if sr.state is StepState.TIMED_OUT and not step.continue_on_error:
                        if on_step_update:
                            on_step_update(sr, handle)
                        break
                    if not step.continue_on_error:
                        if on_step_update:
                            on_step_update(sr, handle)
                        # Mark downstream dependent steps as skipped rather than silently pretending
                        continue
                if on_step_update:
                    on_step_update(sr, handle)

            # Determine honest final execution state
            if handle.cancelled:
                final_state = ExecutionState.CANCELLED
            elif timed_out_global or (failed_ids and any(r.state is StepState.TIMED_OUT for r in step_results) and not completed_ids):
                final_state = ExecutionState.TIMED_OUT
            elif not failed_ids and not skipped_ids and not remaining_ids and len(completed_ids) == len(plan.steps):
                final_state = ExecutionState.COMPLETED
            elif completed_ids and (failed_ids or skipped_ids or remaining_ids):
                final_state = ExecutionState.PARTIAL
            else:
                final_state = ExecutionState.FAILED

            handle.transition(final_state)
            summary = self._build_summary(plan, final_state, step_results, completed_ids, failed_ids, skipped_ids, remaining_ids)
            err_msg = next((r.error for r in step_results if r.error), "")
            v_statuses = [r.verification_status for r in step_results if r.verification_status]
            v_summary = {
                "statuses": v_statuses,
                "all_verified": bool(step_results) and all(r.verified for r in step_results if r.state is StepState.COMPLETED),
                "has_unverified": any(
                    st in (VerificationOutcomeStatus.UNVERIFIED_OUTCOME.value, VerificationOutcomeStatus.INVOCATION_SUCCESS.value)
                    for st in v_statuses
                ),
                "partial": final_state is ExecutionState.PARTIAL,
            }
            outcome = ExecutionOutcome(
                plan_id=plan.plan_id,
                digest=plan.digest,
                title_tr=plan.title_tr,
                state=final_state,
                summary_tr=summary,
                step_results=step_results,
                completed_steps=completed_ids,
                failed_steps=failed_ids,
                skipped_steps=skipped_ids,
                remaining_steps=remaining_ids,
                duration_ms=max(0, int(round((self.clock() - started) * 1000))),
                error=err_msg,
                warnings=list(plan.warnings),
                artifacts=dict(context["artifacts"]),
                verification_summary=v_summary,
            )
            self._record_outcome(plan, outcome)
            return outcome
        finally:
            handle.run_cleanups()
            with self._active_lock:
                if self._active_handle is handle:
                    self._active_handle = None

    def _run_single_step(
        self,
        step: ActionPlanStep,
        context: dict[str, Any],
        handle: ExecutionHandle,
        global_deadline: float,
    ) -> StepResult:
        spec = self.registry.get(step.capability)
        if spec is None:
            return StepResult(
                step_id=step.step_id,
                capability=step.capability,
                title_tr=step.title_tr,
                state=StepState.FAILED,
                error=f"Yetenek kayıtlı değil: {step.capability}",
                summary_tr=f"Yetenek bulunamadı: {step.capability}",
            )

        avail, avail_reason = spec.check_available()
        if not avail:
            return StepResult(
                step_id=step.step_id,
                capability=step.capability,
                title_tr=step.title_tr,
                state=StepState.FAILED,
                error=avail_reason,
                summary_tr=f"Yetenek bu ortamda kullanılamıyor: {avail_reason}",
            )

        try:
            validated_params = self.registry.validate_params(step.capability, step.params)
        except SchemaValidationError as exc:
            return StepResult(
                step_id=step.step_id,
                capability=step.capability,
                title_tr=step.title_tr,
                state=StepState.FAILED,
                error=str(exc),
                summary_tr=f"Parametre doğrulaması başarısız: {exc}",
            )

        # Bounded retry policy: ONLY idempotent steps may retry, capped strictly at MAX_RETRIES_HARD_CAP
        requested_retries = spec.max_retries if step.max_retries is None else step.max_retries
        allowed_retries = min(MAX_RETRIES_HARD_CAP, max(0, int(requested_retries))) if spec.idempotent else 0
        step_timeout = min(
            step.timeout_s if step.timeout_s is not None else spec.timeout_s,
            max(0.2, global_deadline - self.clock()),
        )

        # Re-check owner bans, mid-task taint/revocation, and authorization before running step
        halt_reason = self._check_step_policy(step, validated_params, spec, context, handle)
        if halt_reason:
            ev_fail = self.verification_engine.record_step_failure(spec, halt_reason)
            return StepResult(
                step_id=step.step_id,
                capability=step.capability,
                title_tr=step.title_tr,
                state=StepState.FAILED,
                summary_tr=halt_reason,
                data={"policy_halted": True},
                error=halt_reason,
                verification_status=ev_fail.status.value,
                verification_evidence=ev_fail.to_dict(),
                attempts=0,
                duration_ms=0,
            )

        # Capture fresh pre-action baseline for mutating capabilities before execution
        baseline = None
        if not spec.read_only:
            try:
                baseline = self.verification_engine.capture_pre_baseline(spec, validated_params, context)
            except Exception:
                baseline = None

        step_started = self.clock()
        attempts = 0
        last_error = ""

        for attempt in range(allowed_retries + 1):
            if handle.cancelled:
                return StepResult(
                    step_id=step.step_id,
                    capability=step.capability,
                    title_tr=step.title_tr,
                    state=StepState.CANCELLED,
                    summary_tr="Adım kullanıcı tarafından iptal edildi.",
                    attempts=attempts,
                    duration_ms=max(0, int(round((self.clock() - step_started) * 1000))),
                )
            if attempt > 0:
                retry_halt = self._check_step_policy(step, validated_params, spec, context, handle)
                if retry_halt:
                    ev_fail = self.verification_engine.record_step_failure(spec, retry_halt)
                    return StepResult(
                        step_id=step.step_id,
                        capability=step.capability,
                        title_tr=step.title_tr,
                        state=StepState.FAILED,
                        summary_tr=retry_halt,
                        data={"policy_halted": True},
                        error=retry_halt,
                        verification_status=ev_fail.status.value,
                        verification_evidence=ev_fail.to_dict(),
                        attempts=attempts,
                        duration_ms=max(0, int(round((self.clock() - step_started) * 1000))),
                    )
            attempts += 1
            remaining_for_attempt = min(step_timeout, max(0.05, global_deadline - self.clock()))
            future = self._pool.submit(spec.handler, validated_params, context, handle)
            try:
                raw = future.result(timeout=remaining_for_attempt)
            except FutureTimeoutError:
                future.cancel()
                last_error = f"Adım zaman aşımına uğradı ({step_timeout:.1f} sn)."
                if attempt < allowed_retries and not handle.cancelled:
                    continue
                ev_fail = self.verification_engine.record_step_failure(spec, last_error)
                return StepResult(
                    step_id=step.step_id,
                    capability=step.capability,
                    title_tr=step.title_tr,
                    state=StepState.TIMED_OUT,
                    summary_tr=last_error,
                    error=last_error,
                    verification_status=ev_fail.status.value,
                    verification_evidence=ev_fail.to_dict(),
                    attempts=attempts,
                    duration_ms=max(0, int(round((self.clock() - step_started) * 1000))),
                )
            except PolicyError as exc:
                # Policy errors are never retried.
                ev_fail = self.verification_engine.record_step_failure(spec, str(exc))
                return StepResult(
                    step_id=step.step_id,
                    capability=step.capability,
                    title_tr=step.title_tr,
                    state=StepState.FAILED,
                    summary_tr=str(exc),
                    error=str(exc),
                    verification_status=ev_fail.status.value,
                    verification_evidence=ev_fail.to_dict(),
                    attempts=attempts,
                    duration_ms=max(0, int(round((self.clock() - step_started) * 1000))),
                )
            except Exception as exc:
                last_error = str(exc) or f"Adım hatası ({type(exc).__name__})"
                if attempt < allowed_retries and not handle.cancelled:
                    continue
                ev_fail = self.verification_engine.record_step_failure(spec, last_error)
                return StepResult(
                    step_id=step.step_id,
                    capability=step.capability,
                    title_tr=step.title_tr,
                    state=StepState.FAILED,
                    summary_tr=last_error,
                    error=last_error,
                    verification_status=ev_fail.status.value,
                    verification_evidence=ev_fail.to_dict(),
                    attempts=attempts,
                    duration_ms=max(0, int(round((self.clock() - step_started) * 1000))),
                )

            if handle.cancelled:
                return StepResult(
                    step_id=step.step_id,
                    capability=step.capability,
                    title_tr=step.title_tr,
                    state=StepState.CANCELLED,
                    summary_tr="Adım iptal edildi.",
                    attempts=attempts,
                    duration_ms=max(0, int(round((self.clock() - step_started) * 1000))),
                )

            if not isinstance(raw, dict):
                raw = {"ok": True, "summary": str(raw)}

            if raw.get("ok") is False:
                last_error = str(raw.get("error") or raw.get("summary") or "Adım başarısız oldu.")
                retryable = bool(raw.get("retryable", False)) and spec.idempotent
                if retryable and attempt < allowed_retries and not handle.cancelled:
                    continue
                return StepResult(
                    step_id=step.step_id,
                    capability=step.capability,
                    title_tr=step.title_tr,
                    state=StepState.FAILED,
                    summary_tr=str(raw.get("summary") or last_error),
                    data=dict(raw),
                    verified=False,
                    error=last_error,
                    attempts=attempts,
                    duration_ms=max(0, int(round((self.clock() - step_started) * 1000))),
                )

            # Verification phase (shared ActionVerificationEngine + optional capability-specific verifier)
            handle.step_states[step.step_id] = StepState.VERIFYING
            ev = self.verification_engine.verify_post_action(
                spec,
                validated_params,
                raw,
                baseline,
                context,
                cancel_event=handle.cancel_event,
            )
            verified = bool(ev.verified) if not spec.read_only else bool(raw.get("verified", True))
            verification_note = str(raw.get("verification_note") or ev.honest_user_note_tr())
            verification_status = ev.status.value
            verification_evidence = ev.to_dict()
            if spec.verifier is not None:
                try:
                    v_ok, v_note = spec.verifier(validated_params, raw, context)
                    verified = bool(v_ok)
                    verification_note = v_note or verification_note
                    if not verified:
                        verification_status = VerificationOutcomeStatus.FAILED_OPERATION.value
                except Exception as exc:
                    verified = False
                    verification_note = f"Doğrulama hatası: {exc}"
                    verification_status = VerificationOutcomeStatus.FAILED_OPERATION.value
            if raw.get("require_verified") and not verified:
                return StepResult(
                    step_id=step.step_id,
                    capability=step.capability,
                    title_tr=step.title_tr,
                    state=StepState.FAILED,
                    summary_tr=verification_note or "İşlem sonucu doğrulanamadı; başarı bildirilmedi.",
                    data=dict(raw),
                    verified=False,
                    verification_note=verification_note,
                    verification_status=verification_status,
                    verification_evidence=verification_evidence,
                    error=verification_note or "Doğrulama başarısız.",
                    attempts=attempts,
                    duration_ms=max(0, int(round((self.clock() - step_started) * 1000))),
                )

            untrusted = raw.get("untrusted") if isinstance(raw.get("untrusted"), UntrustedContent) else None
            return StepResult(
                step_id=step.step_id,
                capability=step.capability,
                title_tr=step.title_tr,
                state=StepState.COMPLETED,
                summary_tr=str(raw.get("summary") or "Adım tamamlandı."),
                data={k: v for k, v in raw.items() if k != "untrusted"},
                verified=verified,
                verification_note=verification_note,
                verification_status=verification_status,
                verification_evidence=verification_evidence,
                attempts=attempts,
                duration_ms=max(0, int(round((self.clock() - step_started) * 1000))),
                untrusted_output=untrusted,
            )

        return StepResult(
            step_id=step.step_id,
            capability=step.capability,
            title_tr=step.title_tr,
            state=StepState.FAILED,
            summary_tr=last_error or "Adım tamamlanamadı.",
            error=last_error or "Adım tamamlanamadı.",
            attempts=attempts,
            duration_ms=max(0, int(round((self.clock() - step_started) * 1000))),
        )

    @staticmethod
    def _build_summary(
        plan: ExecutionPlan,
        state: ExecutionState,
        results: list[StepResult],
        completed: list[str],
        failed: list[str],
        skipped: list[str],
        remaining: list[str],
    ) -> str:
        if len(plan.steps) == 1 and results:
            r = results[0]
            if r.state is StepState.COMPLETED:
                return r.summary_tr
            if r.state is StepState.CANCELLED:
                return f"İşlem iptal edildi: {r.summary_tr}"
            return r.summary_tr or r.error or "İşlem tamamlanamadı."

        header = {
            ExecutionState.COMPLETED: f"{plan.title_tr} tamamlandı ({len(completed)}/{len(plan.steps)} adım).",
            ExecutionState.PARTIAL: (
                f"{plan.title_tr} kısmen tamamlandı "
                f"(tamamlanan: {len(completed)}, başarısız: {len(failed)}, atlanan: {len(skipped)}, kalan: {len(remaining)})."
            ),
            ExecutionState.FAILED: f"{plan.title_tr} başarısız oldu.",
            ExecutionState.CANCELLED: (
                f"{plan.title_tr} iptal edildi "
                f"(tamamlanan: {len(completed)}, kalan: {len(remaining)})."
            ),
            ExecutionState.TIMED_OUT: f"{plan.title_tr} zaman aşımına uğradı.",
            ExecutionState.DENIED: f"{plan.title_tr} reddedildi.",
        }.get(state, plan.title_tr)

        lines = [header]
        for idx, r in enumerate(results, start=1):
            badge = {
                StepState.COMPLETED: "✓",
                StepState.FAILED: "✗",
                StepState.SKIPPED: "↷",
                StepState.CANCELLED: "■",
                StepState.TIMED_OUT: "⏱",
            }.get(r.state, "•")
            detail = r.summary_tr or r.error
            lines.append(f"{idx}. {badge} **{r.title_tr}** ({r.state.display_tr}): {detail}")
        if remaining:
            lines.append(f"Çalıştırılmayan kalan adımlar: {', '.join(remaining)}")
        return "\n".join(lines)

    def _check_step_policy(
        self,
        step: ActionPlanStep,
        validated_params: dict[str, Any],
        spec: Any,
        context: dict[str, Any],
        handle: ExecutionHandle,
    ) -> str:
        gate = getattr(self, "gate", None)
        if gate is None:
            return ""
        plan = getattr(handle, "plan", None)
        objective = str(context.get("plan_objective") or getattr(plan, "objective", "") or "")
        workspace = str(
            context.get("workspace_root")
            or getattr(plan, "workspace_root", "")
            or getattr(getattr(gate, "_file_service", None), "root", "")
            or ""
        )
        mode = context.get("mode")
        if not isinstance(mode, Mode):
            raw_mode = getattr(plan, "mode", Mode.ROOT.value)
            try:
                mode = Mode(raw_mode)
            except Exception:
                mode = Mode.ROOT
        mode_getter = getattr(gate, "mode_getter", None)
        if callable(mode_getter):
            try:
                live_mode = mode_getter()
                if isinstance(live_mode, Mode):
                    mode = live_mode
            except Exception:
                return "Çalışma modu doğrulanamadığı için adım durduruldu."

        cid = ""
        cid_getter = getattr(gate, "conversation_id_getter", None)
        if callable(cid_getter):
            try:
                cid = str(cid_getter() or "")
            except Exception:
                cid = ""

        from ..safety_constitution import assess_step_constitution
        from .authorization import AuthorizationRequest, engine_for

        eng = engine_for(gate)
        stands, why = eng.owner_ban(
            step.capability,
            validated_params,
            conversation_id=cid,
            instruction=objective,
            spec=spec,
        )
        if stands == "hard":
            return why or "Sahibin yasağı görev sürerken etkinleşti; kalan adım durduruldu."

        initial_bans = context.get("initial_step_bans") or {}
        plan_approved = bool(context.get("plan_approved", False))
        if stands:
            if not plan_approved or initial_bans.get(step.step_id) != (stands, why):
                return why or "Görev sürerken yeni kısıt tespit edildi; onay olmadan devam edilemez."

        scope = eng.active_scope(cid, mode=mode) if cid else None
        if scope is not None and scope.revoked:
            return scope.revoked_reason or "Görev kapsamı iptal edildiği için kalan adım durduruldu."
        tainted_now = bool(
            (scope is not None and scope.tainted)
            or (cid and cid in getattr(eng, "_tainted_conversations", {}))
        )
        newly_tainted = tainted_now and not bool(context.get("initial_tainted", False))
        if newly_tainted and not (spec is not None and bool(getattr(spec, "read_only", False))):
            return "Görev sürerken dış içerikte yetkisiz yönlendirme saptandı; kalan adım durduruldu."

        dec = eng.authorize(
            AuthorizationRequest(
                capability=step.capability,
                params=validated_params,
                mode=mode,
                spec=spec,
                conversation_id=cid,
                workspace_root=workspace,
                user_query=objective,
                file_service=getattr(gate, "_file_service", None),
                desktop_service=getattr(gate, "_desktop_service", None),
                admin_service=getattr(gate, "_admin_service", None),
                provider="plan",
                target_reader=getattr(gate, "target_reader", None),
                verdict=assess_step_constitution(step.capability, validated_params, mode=mode, workspace_root=workspace),
            )
        )
        if not dec.allowed:
            return dec.user_reason_tr or "Yetki politikası bu adımın yürütülmesine izin vermiyor."
        if dec.requires_approval and not plan_approved:
            return dec.user_reason_tr or "Görev sürerken ek onay gerekti; adım durduruldu."
        return ""

    def _record_outcome(self, plan: ExecutionPlan, outcome: ExecutionOutcome) -> None:
        self._history.appendleft(outcome)
        if self.task_store is not None:
            try:
                self.task_store.save(
                    plan,
                    outcome.state.display_tr,
                    outcome.summary_tr,
                    duration_ms=outcome.duration_ms,
                    error=outcome.error,
                )
            except Exception:
                pass

    def close(self) -> None:
        self.cancel_active()
        self._pool.shutdown(wait=False, cancel_futures=True)
