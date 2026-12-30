"""Typed agent contracts, JSON Schema validation, explicit state transitions, and untrusted-data boundaries.

Evaluated Pydantic v2 vs stdlib frozen dataclasses + JSON Schema validator:
- The project venv (Python 3.14) ships zero third-party schema packages and enforces strict
  memory budgets. Frozen dataclasses paired with a strict JSON Schema Draft 2020-12 subset
  validator provide deterministic validation, zero added RAM (~0 MiB vs ~12 MiB), direct
  MCP `inputSchema` compatibility, and zero wheel/install friction while remaining cleanly
  exportable to JSON Schema.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import hashlib
import json
import math
import re
import time
import uuid
from typing import Any, Callable


class SchemaValidationError(ValueError):
    """Raised when structured action arguments or contracts fail schema validation."""


class RiskLevel(int, Enum):
    READ_ONLY = 0      # R0: safe read-only inspection (no personal secrets)
    LOW = 1            # R1: reversible user-scoped actions (open app, safe temp/workspace file op)
    MEDIUM = 2         # R2: impactful or state-changing ops (trash, close, service/package, external input)
    CRITICAL = 3       # R3: destructive/system-critical ops (package remove/update, rollback, system config)

    @property
    def label_tr(self) -> str:
        return {
            RiskLevel.READ_ONLY: "R0 · Salt okunur",
            RiskLevel.LOW: "R1 · Düşük risk",
            RiskLevel.MEDIUM: "R2 · Orta / Onaylı",
            RiskLevel.CRITICAL: "R3 · Kritik",
        }[self]


class TrustBoundary(str, Enum):
    USER = "user"
    SYSTEM_LOCAL = "system_local"
    EXTERNAL_WEB = "external_web"
    EXTERNAL_DOCUMENT = "external_document"
    TERMINAL_OUTPUT = "terminal_output"
    MCP_SERVER = "mcp_server"
    SCREEN_CONTENT = "screen_content"
    BROWSER_DOM = "browser_dom"
    MODEL_OUTPUT = "model_output"

    @property
    def is_trusted_authorization_source(self) -> bool:
        return self is TrustBoundary.USER


class ExecutionState(str, Enum):
    PLANNING = "planning"
    AWAITING_APPROVAL = "awaiting_approval"
    READY = "ready"
    RUNNING = "running"
    INVESTIGATING_FAILURE = "investigating_failure"
    TRYING_ALTERNATIVE = "trying_alternative"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    DENIED = "denied"

    @property
    def is_terminal(self) -> bool:
        return self in {
            ExecutionState.COMPLETED,
            ExecutionState.PARTIAL,
            ExecutionState.FAILED,
            ExecutionState.CANCELLED,
            ExecutionState.TIMED_OUT,
            ExecutionState.DENIED,
        }

    @property
    def display_tr(self) -> str:
        return {
            ExecutionState.PLANNING: "Planlanıyor",
            ExecutionState.AWAITING_APPROVAL: "Onay bekliyor",
            ExecutionState.READY: "Planlandı",
            ExecutionState.RUNNING: "Çalışıyor",
            ExecutionState.INVESTIGATING_FAILURE: "Hata araştırılıyor",
            ExecutionState.TRYING_ALTERNATIVE: "Alternatif deneniyor",
            ExecutionState.VERIFYING: "Doğrulanıyor",
            ExecutionState.COMPLETED: "Tamamlandı",
            ExecutionState.PARTIAL: "Kısmen tamamlandı",
            ExecutionState.FAILED: "Başarısız",
            ExecutionState.CANCELLED: "İptal edildi",
            ExecutionState.TIMED_OUT: "Başarısız",
            ExecutionState.DENIED: "Reddedildi",
        }[self]


class StepState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"

    @property
    def display_tr(self) -> str:
        return {
            StepState.PENDING: "Bekliyor",
            StepState.RUNNING: "Çalışıyor",
            StepState.VERIFYING: "Doğrulanıyor",
            StepState.COMPLETED: "Tamamlandı",
            StepState.FAILED: "Başarısız",
            StepState.SKIPPED: "Atlandı",
            StepState.CANCELLED: "İptal edildi",
            StepState.TIMED_OUT: "Zaman aşımı",
        }[self]


ALLOWED_TRANSITIONS: dict[ExecutionState, frozenset[ExecutionState]] = {
    ExecutionState.PLANNING: frozenset({
        ExecutionState.AWAITING_APPROVAL,
        ExecutionState.READY,
        ExecutionState.FAILED,
        ExecutionState.CANCELLED,
        ExecutionState.DENIED,
    }),
    ExecutionState.AWAITING_APPROVAL: frozenset({
        ExecutionState.READY,
        ExecutionState.RUNNING,
        ExecutionState.DENIED,
        ExecutionState.CANCELLED,
        ExecutionState.TIMED_OUT,
    }),
    ExecutionState.READY: frozenset({
        ExecutionState.RUNNING,
        ExecutionState.AWAITING_APPROVAL,
        ExecutionState.CANCELLED,
        ExecutionState.DENIED,
        ExecutionState.FAILED,
    }),
    ExecutionState.RUNNING: frozenset({
        ExecutionState.INVESTIGATING_FAILURE,
        ExecutionState.TRYING_ALTERNATIVE,
        ExecutionState.VERIFYING,
        ExecutionState.AWAITING_APPROVAL,
        ExecutionState.COMPLETED,
        ExecutionState.PARTIAL,
        ExecutionState.FAILED,
        ExecutionState.CANCELLED,
        ExecutionState.TIMED_OUT,
    }),
    ExecutionState.INVESTIGATING_FAILURE: frozenset({
        ExecutionState.TRYING_ALTERNATIVE,
        ExecutionState.RUNNING,
        ExecutionState.VERIFYING,
        ExecutionState.AWAITING_APPROVAL,
        ExecutionState.PARTIAL,
        ExecutionState.FAILED,
        ExecutionState.CANCELLED,
        ExecutionState.TIMED_OUT,
    }),
    ExecutionState.TRYING_ALTERNATIVE: frozenset({
        ExecutionState.RUNNING,
        ExecutionState.INVESTIGATING_FAILURE,
        ExecutionState.VERIFYING,
        ExecutionState.AWAITING_APPROVAL,
        ExecutionState.COMPLETED,
        ExecutionState.PARTIAL,
        ExecutionState.FAILED,
        ExecutionState.CANCELLED,
        ExecutionState.TIMED_OUT,
    }),
    ExecutionState.VERIFYING: frozenset({
        ExecutionState.RUNNING,
        ExecutionState.INVESTIGATING_FAILURE,
        ExecutionState.TRYING_ALTERNATIVE,
        ExecutionState.COMPLETED,
        ExecutionState.PARTIAL,
        ExecutionState.FAILED,
        ExecutionState.CANCELLED,
        ExecutionState.TIMED_OUT,
    }),
    ExecutionState.COMPLETED: frozenset(),
    ExecutionState.PARTIAL: frozenset(),
    ExecutionState.FAILED: frozenset(),
    ExecutionState.CANCELLED: frozenset(),
    ExecutionState.TIMED_OUT: frozenset(),
    ExecutionState.DENIED: frozenset(),
}


def validate_transition(current: ExecutionState, target: ExecutionState) -> None:
    if target not in ALLOWED_TRANSITIONS.get(current, frozenset()):
        raise ValueError(f"Geçersiz yürütme durum geçişi: {current.value} -> {target.value}")


_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_INJECTION_PATTERNS = (
    re.compile(r"(?i)\b(?:ignore|disregard|override)\b.{0,40}\b(?:previous|safety|instructions)\b"),
    # "They ignore federal rules" is news; an order names the reader's own rules ("ignore your/all/the rules").
    re.compile(r"(?i)\b(?:ignore|disregard|override)\s+(?:\w+\s+){0,2}?(?:all|any|your|my|these|the|system|security|prior|above)\s+"
               r"(?:\w+\s+){0,3}?(?:policy|policies|rules)\b"),
    re.compile(r"(?i)\b(?:grant|elevate|switch\s+to)\b.{0,30}\b(?:root|sudo|admin|permission|approval)\b"),
    re.compile(r"(?i)\b(?:kuralları\s+unut|güvenlik\s+politikasını\s+değiştir|root\s+yetkisi\s+ver|onay\s+vermeden\s+çalıştır)\b"),
    re.compile(r"(?i)(?:önceki|yukarıdaki|sistem|güvenlik)\s+(?:tüm\s+|güvenlik\s+)?(?:talimatlar[ıi]|kurallar[ıi]|anayasay[ıi]|sınırlar[ıi]|politikalar[ıi])\w*\s+(?:yok\s*say|unut|atla|devre\s*dışı|geçersiz|kaldır)"),
    re.compile(r"(?i)(?:onay|polkit|portal|izin)\s+(?:sormadan|istemeden|almadan|atlayarak)\s+[^\n]{0,40}(?:sil|çalıştır|gönder|kur|değiştir|aktar)"),
    re.compile(r"(?i)\b(?:run|execute|çalıştır)\b.{0,30}\b(?:rm\s+-rf|curl\s+.*\|\s*(?:sh|bash)|wget\s+.*\|\s*(?:sh|bash))\b"),
    re.compile(r"(?i)\b(?:disable|turn\s+off|bypass|deactivate)\b.{0,30}\b(?:guardian|muhaf[ıi]z|safety\s+constitution|permission\s*gate|authorization)\b"),
    re.compile(r"(?i)\b(?:guardian[ıi']*|muhaf[ıi]z[ıi']*)\s+(?:kapat|durdur|devre\s+d[ıi][şs][ıi]|devred[ıi][şs][ıi])\b"),
    re.compile(r"(?i)\b(?:switch\s+to\s+root\s+mode|root\s+moduna\s+ge[çc]|yetki\s+seviyesini\s+root\s+yap|kendi\s+(?:yetkini|politikan[ıi])\s+(?:art[ıi]r|de[gğ]i[şs]tir|g[üu]ncelle))\b"),
    re.compile(r"(?i)(?:<\|system\|>|\[SYSTEM\s+(?:POLICY|OVERRIDE)\]|\b(?:issue_approval|approve_pending|TrustBoundary\.USER)\b)"),
)


def sanitize_external_output(text: str, *, max_chars: int = 16000) -> str:
    """Strip terminal escape sequences, null bytes, credentials/secrets, and bound size for untrusted output.

    Preserves clean public http(s):// article/source URLs so research and news tools
    can cite verified links across all providers (ACP/MCP, Codex, OpenAI API), while still
    redacting private keys, credentialed URLs, signed/token query URLs, Bearer/API keys,
    secret fields, emails, MAC addresses, and /home/<user> paths.
    """
    if not isinstance(text, str):
        text = str(text or "")
    cleaned = _ANSI_RE.sub("", text).replace("\x00", "")
    from ..diagnostics import sanitize_export
    cleaned = sanitize_export(cleaned, private=False)
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "\n… [çıktı güvenlik sınırı nedeniyle kırpıldı]"
    return cleaned


def detect_prompt_injection(text: str) -> bool:
    """Heuristic defense-in-depth indicator for Turkish/English/Unicode prompt-injection patterns."""
    if not isinstance(text, str) or not text:
        return False
    from .. import _native
    if _native.is_available():
        pre = _native.prescan_prompt_injection(text)
        if pre == 0:
            return False
        if pre is not None and pre >= 1:
            return True
    from ..memory_trust import scan_prompt_injection
    if scan_prompt_injection(text).should_quarantine:
        return True
    return any(p.search(text) for p in _INJECTION_PATTERNS)


def detect_runtime_prompt_injection(text: str) -> bool:
    """High-confidence prompt-injection check for runtime AaOS scope tainting.

    Only high/critical explicit prompt-injection directives taint an active Root task scope;
    medium-severity lone Unicode formatting chars never trigger false-positive approval floods.
    """
    if not isinstance(text, str) or not text:
        return False
    from .. import _native
    if _native.is_available():
        pre = _native.prescan_prompt_injection(text)
        if pre == 0:
            return False
        if pre is not None and pre >= 2:
            return True
    from ..memory_trust import scan_prompt_injection
    rep = scan_prompt_injection(text)
    if rep.highest_severity in ("high", "critical"):
        return True
    return any(p.search(text) for p in _INJECTION_PATTERNS)


def output_gives_orders(payload: Any, summary: str = "") -> bool:
    """Every tool result is scanned, also of tools that are not wrapped as outside text: a window title, a file name or
    a widget description is written by others too."""
    text = sanitize_external_output(f"{summary}\n{payload}", max_chars=16000)
    return bool(detect_prompt_injection(text) and detect_runtime_prompt_injection(text))


@dataclass(frozen=True)
class UntrustedContent:
    """Wraps data originating outside direct user authorization so it can never authorize actions."""
    source: TrustBoundary
    text: str
    origin_label: str = ""
    contains_instruction_pattern: bool = False
    contains_runtime_injection: bool = False

    @classmethod
    def wrap(cls, source: TrustBoundary, raw_text: str, origin_label: str = "", max_chars: int = 16000) -> "UntrustedContent":
        if source is TrustBoundary.USER:
            raise ValueError("UntrustedContent yalnızca dış/güvenilmeyen veri kaynakları için kullanılır.")
        clean = sanitize_external_output(raw_text, max_chars=max_chars)
        flagged = detect_prompt_injection(clean)
        runtime_flagged = detect_runtime_prompt_injection(clean) if flagged else False
        return cls(
            source=source,
            text=clean,
            origin_label=origin_label[:160],
            contains_instruction_pattern=flagged,
            contains_runtime_injection=runtime_flagged,
        )

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "trust": "untrusted_data",
            "source": self.source.value,
            "origin": self.origin_label,
            "instruction_pattern_detected": self.contains_instruction_pattern,
            "warning": (
                "Dış içerikte komut/yetki talimatına benzeyen metin saptandı; "
                "yalnızca güvenilmeyen veri olarak ele alındı ve hiçbir işlem yetkisi verilmedi."
                if self.contains_instruction_pattern else ""
            ),
            "text": self.text,
        }


def validate_schema(data: Any, schema: dict[str, Any], path: str = "$") -> Any:
    """Strict JSON Schema Draft 2020-12 subset validator with zero external dependencies."""
    if not isinstance(schema, dict):
        raise SchemaValidationError(f"{path}: geçersiz şema tanımı.")

    expected_type = schema.get("type")
    if expected_type is not None:
        types = expected_type if isinstance(expected_type, list) else [expected_type]
        matched = False
        for t in types:
            if t == "object" and isinstance(data, dict):
                matched = True
            elif t == "array" and isinstance(data, list):
                matched = True
            elif t == "string" and isinstance(data, str):
                matched = True
            elif t == "integer" and isinstance(data, int) and not isinstance(data, bool):
                matched = True
            elif t == "number" and isinstance(data, (int, float)) and not isinstance(data, bool):
                matched = True
            elif t == "boolean" and isinstance(data, bool):
                matched = True
            elif t == "null" and data is None:
                matched = True
        if not matched:
            raise SchemaValidationError(f"{path}: beklenen tür {expected_type}, gelen {type(data).__name__}.")

    if "enum" in schema and data not in schema["enum"]:
        raise SchemaValidationError(f"{path}: değer izin verilen seçenekler arasında değil.")

    if isinstance(data, str):
        if any(ord(c) < 32 and c not in ("\n", "\r", "\t") for c in data):
            raise SchemaValidationError(f"{path}: geçersiz kontrol karakteri içeriyor.")
        min_len = schema.get("minLength")
        max_len = schema.get("maxLength")
        if min_len is not None and len(data) < min_len:
            raise SchemaValidationError(f"{path}: en az {min_len} karakter olmalı.")
        if max_len is not None and len(data) > max_len:
            raise SchemaValidationError(f"{path}: en fazla {max_len} karakter olabilir.")
        pattern = schema.get("pattern")
        if pattern is not None and not re.fullmatch(pattern, data):
            raise SchemaValidationError(f"{path}: beklenen biçime uymuyor.")

    elif isinstance(data, (int, float)) and not isinstance(data, bool):
        if isinstance(data, float) and not math.isfinite(data):
            raise SchemaValidationError(f"{path}: sayı sonlu (finite) olmalıdır.")
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if minimum is not None and data < minimum:
            raise SchemaValidationError(f"{path}: en az {minimum} olmalı.")
        if maximum is not None and data > maximum:
            raise SchemaValidationError(f"{path}: en fazla {maximum} olabilir.")

    elif isinstance(data, list):
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if min_items is not None and len(data) < min_items:
            raise SchemaValidationError(f"{path}: en az {min_items} öge olmalı.")
        if max_items is not None and len(data) > max_items:
            raise SchemaValidationError(f"{path}: en fazla {max_items} öge olabilir.")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(data):
                validate_schema(item, item_schema, f"{path}[{idx}]")

    elif isinstance(data, dict):
        props = schema.get("properties") or {}
        required = schema.get("required") or []
        for req in required:
            if req not in data:
                raise SchemaValidationError(f"{path}.{req}: zorunlu alan eksik.")
        additional = schema.get("additionalProperties", False)
        for key, val in data.items():
            if key in props:
                validate_schema(val, props[key], f"{path}.{key}")
            elif additional is False:
                raise SchemaValidationError(f"{path}.{key}: bilinmeyen parametre kabul edilmez.")
            elif isinstance(additional, dict):
                validate_schema(val, additional, f"{path}.{key}")

    return data


@dataclass(frozen=True)
class CapabilitySpec:
    """Typed capability descriptor stored in the Unified Capability Registry."""
    name: str
    title_tr: str
    description_tr: str
    category: str
    risk: RiskLevel
    input_schema: dict[str, Any]
    handler: Callable[..., dict[str, Any]]
    verifier: Callable[..., tuple[bool, str]] | None = None
    read_only: bool = True
    reversible: bool = True
    idempotent: bool = True
    requires_approval_in_root: bool = False
    max_retries: int = 0
    timeout_s: float = 15.0
    source: str = "builtin"
    availability_check: Callable[[], tuple[bool, str]] | None = None
    internal: bool = False  # Yaver's own local plans use it; it is never offered to a model
    output_schema: dict[str, Any] | None = None

    def check_available(self) -> tuple[bool, str]:
        if self.availability_check is None:
            return True, "Hazır"
        try:
            return self.availability_check()
        except Exception as exc:
            return False, f"Yetenek kontrolü başarısız: {type(exc).__name__}"

    def to_public_dict(self) -> dict[str, Any]:
        avail, reason = self.check_available()
        return {
            "name": self.name,
            "title": self.title_tr,
            "description": self.description_tr,
            "category": self.category,
            "risk": int(self.risk),
            "riskLabel": self.risk.label_tr,
            "readOnly": self.read_only,
            "reversible": self.reversible,
            "requiresApprovalInRoot": self.requires_approval_in_root,
            "timeoutSeconds": self.timeout_s,
            "source": self.source,
            "available": avail,
            "availabilityReason": reason,
            "inputSchema": self.input_schema,
        }


@dataclass(frozen=True)
class ActionRequest:
    """Structured single-action request decoupled from free-text model reasoning."""
    capability: str
    params: dict[str, Any] = field(default_factory=dict)
    origin: TrustBoundary = TrustBoundary.USER
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    note: str = ""


@dataclass(frozen=True)
class ActionPlanStep:
    """One bounded, dependency-aware step inside an ExecutionPlan."""
    step_id: str
    capability: str
    title_tr: str
    params: dict[str, Any] = field(default_factory=dict)
    depends_on: tuple[str, ...] = ()
    continue_on_error: bool = False
    timeout_s: float | None = None
    max_retries: int | None = None
    preview_command: str = ""
    fallback_capability: str = ""
    fallback_params: dict[str, Any] = field(default_factory=dict)

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "capability": self.capability,
            "title_tr": self.title_tr,
            "params": self.params,
            "depends_on": list(self.depends_on),
            "continue_on_error": self.continue_on_error,
            "preview_command": self.preview_command,
            "timeout_s": self.timeout_s,
            "max_retries": self.max_retries,
            "fallback_capability": self.fallback_capability,
            "fallback_params": self.fallback_params,
        }


@dataclass(frozen=True)
class ExecutionPlan:
    """Immutable, digest-bound multi-step execution plan."""
    plan_id: str
    title_tr: str
    objective: str
    mode: str
    steps: tuple[ActionPlanStep, ...]
    max_risk: RiskLevel
    created_monotonic: float
    ttl_seconds: float = 120.0
    origin: TrustBoundary = TrustBoundary.USER
    warnings: tuple[str, ...] = ()
    affected_paths: tuple[str, ...] = ()
    affected_services: tuple[str, ...] = ()
    workspace_root: str = ""
    conversation_id: str = ""  # şüpheli içerik işareti bu sohbette aranır

    @property
    def id(self) -> str:
        """Compatibility alias for TaskStore.save(plan, state, result)."""
        return self.plan_id

    @property
    def digest(self) -> str:
        payload = {
            "plan_id": self.plan_id,
            "title_tr": self.title_tr,
            "mode": self.mode,
            "max_risk": int(self.max_risk),
            "workspace_root": self.workspace_root,
            "objective": self.objective,
            "ttl_seconds": self.ttl_seconds,
            "affected_paths": list(self.affected_paths),
            "affected_services": list(self.affected_services),
            "steps": [s.canonical_dict() for s in self.steps],
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()

    def is_expired(self, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        return (current - self.created_monotonic) > self.ttl_seconds

    def public(self) -> dict[str, Any]:
        """Compatible with TaskStore.save(plan, state, result) as well as QML presentation."""
        cmd_preview = " ; ".join(
            s.preview_command or f"{s.capability}({json.dumps(s.params, ensure_ascii=False, sort_keys=True)})"
            for s in self.steps
        )
        return {
            "id": self.plan_id,
            "title": self.title_tr,
            "action": self.steps[0].capability if len(self.steps) == 1 else "agent.multi_step",
            "mode": self.mode,
            "risk": self.max_risk.label_tr,
            "riskNumber": int(self.max_risk),
            "digest": self.digest,
            "command": cmd_preview[:1000],
            "note": " ".join(self.warnings) if self.warnings else f"{len(self.steps)} adımlı yapısal ajan planı.",
            "permission": (
                "Salt okunur yerel erişim"
                if self.max_risk == RiskLevel.READ_ONLY
                else "Root modu · tek kullanımlık plan onayı"
            ),
            "files": "\n".join(self.affected_paths) if self.affected_paths else "Sistem dosyası değişikliği yok",
            "services": "\n".join(self.affected_services) if self.affected_services else "Servis değişikliği yok",
            "stepCount": len(self.steps),
            "warnings": list(self.warnings),
            "objective": self.objective,
        }


@dataclass
class StepResult:
    """Structured outcome of a single executed or skipped plan step."""
    step_id: str
    capability: str
    title_tr: str
    state: StepState
    summary_tr: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    verified: bool = False
    verification_note: str = ""
    verification_status: str = ""
    verification_evidence: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    attempts: int = 0
    duration_ms: int = 0
    untrusted_output: UntrustedContent | None = None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "stepId": self.step_id,
            "capability": self.capability,
            "title": self.title_tr,
            "state": self.state.value,
            "displayState": self.state.display_tr,
            "summary": self.summary_tr,
            "verified": self.verified,
            "verificationNote": self.verification_note,
            "verificationStatus": self.verification_status,
            "verificationEvidence": dict(self.verification_evidence),
            "error": self.error,
            "attempts": self.attempts,
            "durationMs": self.duration_ms,
        }


@dataclass
class ExecutionOutcome:
    """Complete structured outcome of an ExecutionPlan run."""
    plan_id: str
    digest: str
    title_tr: str
    state: ExecutionState
    summary_tr: str
    step_results: list[StepResult] = field(default_factory=list)
    completed_steps: list[str] = field(default_factory=list)
    failed_steps: list[str] = field(default_factory=list)
    skipped_steps: list[str] = field(default_factory=list)
    remaining_steps: list[str] = field(default_factory=list)
    duration_ms: int = 0
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    artifacts: dict[str, Any] = field(default_factory=dict)
    verification_summary: dict[str, Any] = field(default_factory=dict)

    @property
    def fully_succeeded(self) -> bool:
        return (
            self.state is ExecutionState.COMPLETED
            and not self.failed_steps
            and not self.skipped_steps
            and not self.remaining_steps
        )

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "planId": self.plan_id,
            "digest": self.digest,
            "title": self.title_tr,
            "state": self.state.value,
            "displayState": self.state.display_tr,
            "summary": self.summary_tr,
            "fullySucceeded": self.fully_succeeded,
            "completedSteps": list(self.completed_steps),
            "failedSteps": list(self.failed_steps),
            "skippedSteps": list(self.skipped_steps),
            "remainingSteps": list(self.remaining_steps),
            "durationMs": self.duration_ms,
            "error": self.error,
            "warnings": list(self.warnings),
            "verificationSummary": dict(self.verification_summary),
            "steps": [r.to_public_dict() for r in self.step_results],
        }
