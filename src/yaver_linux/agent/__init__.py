"""Yaver Linux Phase 4 — Unified Agent Execution Foundation and Computer-Control Capabilities."""
from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .contracts import (
        ActionPlanStep,
        ActionRequest,
        CapabilitySpec,
        ExecutionOutcome,
        ExecutionPlan,
        ExecutionState,
        RiskLevel,
        SchemaValidationError,
        StepResult,
        StepState,
        TrustBoundary,
        UntrustedContent,
        sanitize_external_output,
        validate_schema,
    )
    from .registry import CapabilityRegistry
    from .policy import ApprovalDecision, ApprovalRecord, PermissionGate
    from .executor import AgentExecutor, ExecutionHandle

# Alt modüller ilk kullanımda yüklenir: ocr_worker gibi küçük işçi süreçleri bütün ajan altyapısını beklemesin.
_SOURCES = {
    "ActionPlanStep": "contracts",
    "ActionRequest": "contracts",
    "CapabilitySpec": "contracts",
    "ExecutionOutcome": "contracts",
    "ExecutionPlan": "contracts",
    "ExecutionState": "contracts",
    "RiskLevel": "contracts",
    "SchemaValidationError": "contracts",
    "StepResult": "contracts",
    "StepState": "contracts",
    "TrustBoundary": "contracts",
    "UntrustedContent": "contracts",
    "sanitize_external_output": "contracts",
    "validate_schema": "contracts",
    "CapabilityRegistry": "registry",
    "ApprovalDecision": "policy",
    "ApprovalRecord": "policy",
    "PermissionGate": "policy",
    "AgentExecutor": "executor",
    "ExecutionHandle": "executor",
}

__all__ = [
    "ActionPlanStep",
    "ActionRequest",
    "AgentExecutor",
    "ApprovalDecision",
    "ApprovalRecord",
    "CapabilityRegistry",
    "CapabilitySpec",
    "ExecutionHandle",
    "ExecutionOutcome",
    "ExecutionPlan",
    "ExecutionState",
    "PermissionGate",
    "RiskLevel",
    "SchemaValidationError",
    "StepResult",
    "StepState",
    "TrustBoundary",
    "UntrustedContent",
    "sanitize_external_output",
    "validate_schema",
]


def __getattr__(name: str) -> Any:
    source = _SOURCES.get(name)
    if source is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{source}", __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
