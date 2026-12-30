"""Local Private Authenticated `yaver-cekirdek-mcp` Server (MCP 2025-03-26 Streamable HTTP).

Architectural & Security Guarantees:
- Reuses 100% of Yaver's existing `CapabilityRegistry` (120 capabilities, zero duplication).
- Private loopback transport ONLY (`127.0.0.1:<ephemeral_port>`), NEVER binds `0.0.0.0` or LAN.
- Enforces peer loopback identity (`127.0.0.1` / `::1`) + per-session constant-time Bearer token auth
  (`Authorization: Bearer <token>`) + conversation/turn ownership tracking.
- Enforces 100% of Yaver's host-side security architecture on EVERY `tools/call`:
    1. Strict capability allowlist (no unrestricted shell or filesystem bridge; agent-sh policies preserved).
    2. Mode defense-in-depth (`Mode.ADVICE` hides and blocks all mutating capabilities).
    3. JSON Schema validation via `CapabilityRegistry.validate_params`.
    4. Immutable `SafetyConstitution` assessment (`assess_step_constitution`).
    5. `PermissionGate.evaluate` with digest-, conversation-, mode-, and turn-bound `ExecutionPlan`.
    6. Asynchronous one-use human approval integration (waits on per-call `threading.Event` without
       blocking Qt's main thread; immediately cancelled on mode downgrade, conversation switch, or cancel).
    7. Bounded execution via `ExecutionHandle` with cancellation support.
    8. `IndependentOutcomeVerifier` post-execution verification.
    9. `UntrustedContent` wrapping + validated MCP `image` content blocks + `TaskContextStore` evidence.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
import time
import uuid
from typing import Any, Callable

from ..safety_constitution import assess_step_constitution
from ..security import Mode, PolicyError
from .codex_runtime import (
    CORE_TOP_LEVEL_CAPABILITIES,
    SCREEN_SHARE_REQUEST_CAPABILITIES,
    SCREEN_TOOL_CAPABILITIES,
    resolve_live_screen_share_request,
    screen_share_live,
    screen_tools_gate_message,
    _DEFAULT_APPROVAL_TTL_S,
    _MAX_TOOL_OUTPUT_CHARS,
    model_tool_payload,
    _UNTRUSTED_BOUNDARY_BY_PREFIX,
    _clean_json_schema,
    _sanitize_tool_ident,
    classify_tool_error,
)
from .contracts import (
    sanitize_external_output,
    output_gives_orders,
    validate_schema,
    ActionPlanStep,
    CapabilitySpec,
    ExecutionPlan,
    RiskLevel,
    SchemaValidationError,
    StepResult,
    StepState,
    TrustBoundary,
    UntrustedContent,
)
from .executor import ExecutionHandle
from .step_journal import run_step
from .turn_outcome import record_produced_targets, record_targets
from .runtime import tool_arguments_digest, tool_intent_digest
from .runtime import PendingToolApproval, RuntimeToolRecord, is_browser_tool, is_network_tool

SUPPORTED_MCP_VERSIONS = ("2025-03-26", "2024-11-05")

_FORBIDDEN_SUBAGENT_CAPABILITIES = frozenset({
    "agent.delegate_subtasks",
    "guardian.configure",
    "yaver.update_setting",
    "files.trash",
    "files.trash_batch",
    "desktop.click",
    "desktop.type_text",
    "desktop.press_key",
    "desktop.drag",
    "desktop.run_batch",
})
_FORBIDDEN_SUBAGENT_PREFIXES = (
    "admin.",
    "system.service",
    "packages.prepare",
    "packages.install",
    "packages.remove",
    "packages.execute",
    "interaction.",
)
_YAVER_DISCOVER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "maxLength": 64},
        "domain": {"type": "string", "maxLength": 64},
        "query": {"type": "string", "maxLength": 200},
    },
    "additionalProperties": False,
}
_YAVER_CALL_DEFERRED_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["capability"],
    "properties": {
        "capability": {"type": "string", "minLength": 1, "maxLength": 120},
        "arguments": {"type": "object", "additionalProperties": True},
        "arguments_json": {"type": "string", "maxLength": 64000},
    },
    "additionalProperties": False,
}


def _is_subagent_capability_forbidden(cap_name: str) -> bool:
    c = str(cap_name or "").strip()
    return c in _FORBIDDEN_SUBAGENT_CAPABILITIES or c.startswith(_FORBIDDEN_SUBAGENT_PREFIXES)

_UNSUPPORTED_PORTABLE_SCHEMA_KEYS = frozenset({
    "additionalProperties",
    "$schema",
    "description",
    "minLength",
    "maxLength",
    "minimum",
    "maximum",
    "minItems",
    "maxItems",
    "pattern",
    "default",
})


def _portable_mcp_schema(schema: dict[str, Any] | None) -> dict[str, Any]:
    """Produce a cross-provider (Codex + Gemini/ACP) JSON Schema subset.

    Full strict validation (bounds, additionalProperties, regexes) is still enforced
    deterministically host-side by `CapabilityRegistry.validate_params()`.
    """
    base = _clean_json_schema(schema)

    def _walk(node: Any) -> Any:
        if not isinstance(node, dict):
            return node
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k in _UNSUPPORTED_PORTABLE_SCHEMA_KEYS:
                continue
            if k == "enum" and isinstance(v, list):
                cleaned_enum = [x for x in v if x != ""]
                if cleaned_enum:
                    out["enum"] = cleaned_enum
                continue
            if k == "type" and isinstance(v, list):
                out["anyOf"] = [{"type": option} for option in v]
                continue
            if k == "properties" and isinstance(v, dict):
                out["properties"] = {pk: _walk(pv) for pk, pv in v.items()}
                continue
            if k == "items" and isinstance(v, dict):
                out["items"] = _walk(v)
                continue
            out[k] = v
        if out.get("type") == "object" and "properties" not in out:
            out["properties"] = {}
        return out

    return _walk(base)


_DISCOVERY_FOLD = str.maketrans({"ı": "i", "î": "i", "ş": "s", "ğ": "g", "ü": "u", "û": "u", "ö": "o",
                                  "ç": "c", "â": "a", "_": " ", ".": " ", "-": " ", "/": " "})
# Bilingual stems so an English or Turkish query reaches the same Turkish-described capability.
_DISCOVERY_SYNONYMS = {
    "insta": "kur", "setup": "kur", "kurul": "kur", "relea": "surum", "versi": "surum", "packa": "paket",
    "unins": "kaldi", "remov": "kaldi", "updat": "gunce", "upgra": "gunce", "searc": "ara", "find": "bul",
    "file": "dosya", "folde": "klaso", "windo": "pence", "scree": "ekran", "sourc": "kaynak", "brows": "taray",
    "downl": "indir", "verif": "dogru", "theme": "tema", "wallp": "duvar", "clean": "temiz",
    "repor": "rapor", "secur": "guven", "vulne": "acik", "guard": "muhaf",
}
_DISCOVERY_STOPWORDS = frozenset({
    "bir", "ile", "icin", "ve", "veya", "bu", "su", "the", "and", "for", "with", "from", "to", "of", "a", "an",
    "araci", "arac", "tool", "tools", "yap", "et", "olan", "gibi",
})
_DISCOVERY_CATEGORY_ALIASES = {
    "paket": "packages", "package": "packages", "yazilim": "packages", "software": "packages",
    "masaustu": "desktop", "pencere": "desktop", "dosya": "files", "file": "files", "tarayici": "browser",
    "sistem": "system", "web": "web", "internet": "web", "hafiza": "memory", "otomasyon": "automation",
    "gorev": "automation", "tema": "kde", "video": "video",
    "guvenlik": "guardian", "security": "guardian", "muhafiz": "guardian", "guardian": "guardian",
}


def _discovery_fold(text: str) -> str:
    return " ".join(text.casefold().translate(_DISCOVERY_FOLD).split())


def _discovery_stems(text: str) -> list[str]:
    stems: list[str] = []
    for word in _discovery_fold(text).split():
        if len(word) < 3 or word in _DISCOVERY_STOPWORDS:
            continue
        stem = word[:5]
        stem = _DISCOVERY_SYNONYMS.get(stem, stem)
        if stem not in stems:
            stems.append(stem)
    return stems


def _discovery_category_matches(cat: str, prefix: str, category: str) -> bool:
    category = category.casefold()
    return cat in (prefix, category) or (len(cat) >= 4 and (prefix.startswith(cat) or cat.startswith(prefix)))


def _discovery_score(stems: list[str], spec: Any) -> int:
    """How many query stems the capability covers; name/title hits weigh double."""
    head_words = _discovery_fold(f"{spec.name} {spec.title_tr}").split()
    body_words = _discovery_fold(f"{spec.category} {spec.description_tr}").split()

    def hit(stem: str, words: list[str]) -> bool:
        return any(w.startswith(stem) or (len(w) >= 3 and len(stem) > len(w) and stem.startswith(w)) for w in words)

    score = 0
    for stem in stems:
        if hit(stem, head_words):
            score += 2
        elif hit(stem, body_words):
            score += 1
    return score


@dataclass
class _PendingMcpWaiter:
    approval: PendingToolApproval
    event: threading.Event = field(default_factory=threading.Event)
    approved: bool = False
    denial_reason: str = ""


class DelegationResumeBlocked(Exception):
    """Fixed, display-safe explanation. Never include parameters or tool results."""


class YaverCoreMcpServer:
    """In-process private loopback Streamable HTTP MCP server wrapping Yaver's AgentService."""

    def __init__(
        self,
        agent_service,
        *,
        on_approval_required: Callable[[PendingToolApproval], None] | None = None,
        on_approval_resolved: Callable[[str, bool, str], None] | None = None,
        on_tool_executed: Callable[[RuntimeToolRecord], None] | None = None,
        on_status_changed: Callable[[str], None] | None = None,
        on_operation_log: Callable[[str, str], None] | None = None,
        approval_ttl_s: float = _DEFAULT_APPROVAL_TTL_S,
    ) -> None:
        self._agent = agent_service
        self._on_approval_required = on_approval_required
        self._on_approval_resolved = on_approval_resolved
        self._on_tool_executed = on_tool_executed
        self._on_status_changed = on_status_changed
        self._on_operation_log = on_operation_log
        self._approval_ttl_s = max(1.0, float(approval_ttl_s))

        self._lock = threading.RLock()
        self._bearer_token = secrets.token_urlsafe(32)
        self._mcp_session_id = f"jmcp-{uuid.uuid4().hex}"
        self._mode: Mode = Mode.ADVICE
        self._conversation_id: str = ""
        self._turn_id: str = ""
        self._turn_token: int = 0
        self._acp_resumed = False
        self._delegation_resumed = False
        self._reply_stats: dict[str, int] = {}
        self._turn_active = False
        self._turn_lookup: dict[str, str] = {}
        self._scope = "chat"
        self._workspace_root: str = str(getattr(agent_service, "workspace_root", "") or "")
        self._allow_web_tools: bool = True
        self._allow_browser_tools = True
        self._allow_dynamic_tools = True
        self._allow_screen_tools = True
        self._allow_approved_low_medium: bool = False
        self._turn_injection_tainted: bool = False
        self._provider_name: str = "mcp_core"

        self._waiters: dict[str, _PendingMcpWaiter] = {}
        self._running_handles: dict[str, ExecutionHandle] = {}
        self._subagent_tokens: dict[str, dict[str, Any]] = {}
        self._turn_records: list[tuple[str, str, RuntimeToolRecord]] = []
        self._turn_verified_actions: list[dict[str, Any]] = []
        self._turn_active_target: dict[str, Any] = {}
        from .strategy_monitor import TurnStrategyMonitor
        self._strategy_monitor = TurnStrategyMonitor()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    @property
    def bearer_token(self) -> str:
        return self._bearer_token

    @property
    def endpoint_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp" if self.port else ""

    @property
    def running(self) -> bool:
        return self._server is not None and self.port > 0

    @property
    def turn_records(self) -> list[RuntimeToolRecord]:
        with self._lock:
            cid = self._conversation_id
            tid = self._turn_id
            return [
                entry[2] for entry in self._turn_records
                if isinstance(entry, tuple) and len(entry) == 3 and entry[0] == cid and entry[1] == tid
            ]

    def _note_parent_reply(self, turn: int, delegation: bool, payload: dict, size: int) -> None:
        with self._lock:
            if turn != self._turn_token:
                return
            stats = self._reply_stats
            stats["replies"] = stats.get("replies", 0) + 1
            stats["last_bytes"] = size
            stats["max_bytes"] = max(size, stats.get("max_bytes", 0))
            stats["total_bytes"] = stats.get("total_bytes", 0) + size
            result = payload.get("result") or {}
            stats["last_error"] = int(bool(payload.get("error") or result.get("isError")))
            stats["last_parts"] = len(result.get("content") or [])
            stats["last_at"] = time.monotonic_ns()
            if delegation:
                stats["wave_bytes"] = size
                stats["wave_error"] = stats["last_error"]
                stats["wave_at"] = stats["last_at"]
                stats["after_wave"] = 0
            elif "wave_at" in stats:
                stats["after_wave"] += 1

    def record_acp_diagnostic(self, fields: dict) -> None:
        """Only counters and fixed protocol labels. Never log payloads or session IDs."""
        with self._lock:
            records = self.turn_records
            waves = [r for r in records if r.capability == "agent.delegate_subtasks" and not r.denied]
            if not waves and fields.get("event") == "baseline":
                return
            stats = dict(self._reply_stats, records=len(records), waves=len(waves),
                         last_wave_ms=waves[-1].elapsed_ms if waves else 0,
                         pending=len(self._running_handles), approvals=len(self._waiters))
            for key in ("last", "wave"):
                stamp = stats.pop(key + "_at", None)
                if stamp is not None:
                    stats[key + "_age_ms"] = (time.monotonic_ns() - stamp) // 1_000_000
        self._log("acp_protokol", json.dumps({**fields, **stats}, separators=(",", ":")))

    def _resume_blocker(self, token: int) -> str:
        if not self._turn_active or self._turn_token != token:
            return "Görev veya yetki kapsamı değişti."
        if self._running_handles or self._waiters:
            return "Devam eden işlem veya bekleyen onay var."
        if self._turn_injection_tainted:
            return "Şüpheli dış içerik nedeniyle otomatik devam engellendi."
        if self._turn_verified_actions:
            return "Doğrulanmış işlemi tekrar çalıştırma riski var."
        return ""

    def can_send_continuation(self, token: int, record_count: int) -> bool:
        with self._lock:
            return (self._acp_resumed and not self._resume_blocker(token)
                    and len(self.turn_records) == record_count)

    def take_delegation_checkpoint(self, token: int) -> tuple[str, int]:
        """Return sanitized evidence and its record count, or explain why resuming is unsafe.

        A 400 arrives inside an accepted response stream, so the interrupted step's calls never ran
        (agy stores, 2026-12-16/18). Without state changes, one fresh session may therefore finish the
        turn; empty evidence means that no Yaver tool ran and the original request can simply be resent.
        """
        from .policy import DenialSource

        with self._lock:
            reason = self._resume_blocker(token)
            if reason or self._acp_resumed:
                raise DelegationResumeBlocked(reason or "Bu görevde kurtarma zaten denendi.")
            results = []
            readings = []
            delegated = last_verified = False
            records = self.turn_records
            for rec in records:
                if rec.denied and rec.data.get("denial_source") == DenialSource.TOOL_LIMITATION:
                    continue  # Invalid arguments rejected before dispatch.
                if rec.denied or not self.is_read_only_tool(rec.capability):
                    raise DelegationResumeBlocked("Reddedilmiş veya durumu değiştirebilen işlem var.")
                if rec.capability != "agent.delegate_subtasks":
                    if rec.ok:
                        readings.append({"capability": rec.capability, "summary": rec.summary_tr, "data": rec.data})
                else:
                    delegated = True
                    rows = rec.data.get("results")
                    if not isinstance(rows, list) or not rows or rec.data.get("cancelled"):
                        raise DelegationResumeBlocked("Alt görev sonucu eksik veya iptal edildi.")
                    last_verified = rec.ok and rec.verified is True
                    if not last_verified and not rec.data.get("partial"):
                        raise DelegationResumeBlocked("Alt görev sonucu doğrulanmadı.")
                    # A later wave may have retried a timed-out branch. Preserve
                    # failures as gaps, never include unfinished text as evidence.
                    for row in rows:
                        if not isinstance(row, dict):
                            raise DelegationResumeBlocked("Alt görev verisi geçersiz.")
                        if row.get("ok") is not True:
                            results.append({"id": row.get("id"), "ok": False})
                            continue
                        if not isinstance(row.get("sources", []), list) or not isinstance(row.get("artifacts", []), list):
                            raise DelegationResumeBlocked("Alt görev kaynak veya dosya listesi geçersiz.")
                        result = {k: row[k] for k in ("id", "role", "summary", "ok", "artifacts") if k in row}
                        result["urls"] = [s["url"] for s in row.get("sources", [])
                                          if isinstance(s, dict) and s.get("url")]
                        results.append(result)
            if delegated and (not last_verified or not any(r.get("ok") for r in results)):
                raise DelegationResumeBlocked("Aktarılabilecek doğrulanmış alt görev sonucu yok.")
            if not results and not readings:
                self._acp_resumed = True
                return "", len(records)

            def encode(value: Any) -> str:
                return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)

            if len(encode(results)) > 16000:
                raise DelegationResumeBlocked("Alt görev kanıtları güvenli aktarım sınırını aşıyor.")
            # Read-only results may be read again, so an overflow only drops the oldest ones.
            payload: Any = results
            kept: list[dict[str, Any]] = []
            for reading in reversed(readings):
                if len(encode(reading)) > 3000:
                    reading = dict(reading, data=encode(reading["data"])[:2400], truncated=True)
                trial = {"delegated": results, "readings": [reading, *kept]}
                if len(encode(trial)) > 15000:
                    break
                kept.insert(0, reading)
                payload = trial
            wrapped = UntrustedContent.wrap(TrustBoundary.MODEL_OUTPUT, encode(payload), "acp.resume")
            if len(wrapped.text) > 16000:
                raise DelegationResumeBlocked("Alt görev kanıtları güvenli aktarım sınırını aşıyor.")
            if wrapped.contains_runtime_injection:
                raise DelegationResumeBlocked("Alt görev verisinde şüpheli talimat algılandı.")
            self._acp_resumed = True
            self._delegation_resumed = delegated
            return json.dumps(wrapped.to_safe_dict(), ensure_ascii=False), len(records)

    def clear_turn_records(self) -> None:
        with self._lock:
            self._turn_records.clear()
            self._turn_verified_actions.clear()
            self._turn_active_target.clear()
            self._strategy_monitor.reset()

    @property
    def turn_verified_actions(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._turn_verified_actions)

    @property
    def turn_active_target(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._turn_active_target)

    @property
    def pending_approvals(self) -> list[PendingToolApproval]:
        with self._lock:
            return [w.approval for w in self._waiters.values() if not w.approval.resolved]

    @property
    def tool_catalog_key(self) -> tuple[str]:
        """Key of the *advertised* `tools/list` catalog.

        Only the mode changes the advertised catalog. Per-turn web/screen/dynamic flags are
        enforced fail-closed at `tools/call` time, so flipping them must not force ACP to
        discard its session (conversation history + provider prompt cache).
        """
        with self._lock:
            return (self._mode.value,)

    def configure_turn(
        self,
        *,
        mode: Mode,
        conversation_id: str,
        turn_id: str = "",
        workspace_root: str = "",
        allow_web_tools: bool = True,
        allow_dynamic_tools: bool = True,
        allow_screen_tools: bool = True,
        allow_approved_low_medium: bool = False,
        scope: str = "chat",
        allow_browser_tools: bool = True,
        user_query: str = "",
        provider_name: str = "mcp_core",
    ) -> int:
        with self._lock:
            self._revoke_all_waiters_locked("Yeni tur başlatıldığı için önceki bekleyen onaylar iptal edildi.")
            self._cancel_running_handles_locked()
            self._turn_token += 1
            self._mode = mode
            self._conversation_id = str(conversation_id or "").strip()
            self._turn_id = str(turn_id or "").strip()
            self._turn_active = True
            self._delegation_resumed = False
            self._acp_resumed = False
            self._reply_stats.clear()
            self._scope = scope
            self._workspace_root = str(workspace_root or getattr(self._agent, "workspace_root", "") or "")
            self._allow_web_tools = bool(allow_web_tools)
            self._allow_browser_tools = bool(allow_browser_tools)
            self._allow_dynamic_tools = bool(allow_dynamic_tools)
            self._allow_screen_tools = bool(allow_screen_tools)
            self._allow_approved_low_medium = bool(allow_approved_low_medium)
            self._turn_injection_tainted = False
            self._desktop_task_requested_turn_id = ""
            self._provider_name = str(provider_name or "mcp_core")[:64]
            self._user_query = str(user_query or "")[:4000]
            self._turn_records.clear()
            self._turn_verified_actions.clear()
            self._turn_active_target.clear()
            self._strategy_monitor.reset()
            _, self._turn_lookup = self._build_mcp_tools(include_schemas=False)
            return self._turn_token

    def on_mode_changed(self, mode: Mode) -> None:
        with self._lock:
            prev = self._mode
            self._mode = mode
            if prev != mode:
                _, self._turn_lookup = self._build_mcp_tools(include_schemas=False)
                msg = (
                    "Sadece Öneri moduna geçildiği için bekleyen MCP işlemi iptal edildi."
                    if mode is Mode.ADVICE
                    else "Çalışma modu değiştiği için önceki onay geçersiz kılındı."
                )
                self._turn_token += 1
                self._turn_active = False
                self._cancel_running_handles_locked()
                self._revoke_all_waiters_locked(msg)

    def on_conversation_changed(self, conversation_id: str) -> None:
        cid = str(conversation_id or "").strip()
        with self._lock:
            self._turn_records.clear()
            if cid != self._conversation_id:
                self._conversation_id = cid
                self._turn_id = ""
                self._turn_token += 1
                self._turn_active = False
                self._cancel_running_handles_locked()
                self._revoke_all_waiters_locked("Yeni sohbete geçildiği için önceki onay isteği iptal edildi.")

    def cancel_active(self, reason: str = "İşlem kullanıcı tarafından iptal edildi.") -> None:
        with self._lock:
            self._turn_active = False
            self._turn_token += 1
            self._subagent_tokens.clear()
            self._cancel_running_handles_locked()
            self._revoke_all_waiters_locked(reason)

    def approve_pending(self, approval_id: str = "", *, expected_digest: str = "") -> bool:
        with self._lock:
            waiter = self._select_waiter_locked(approval_id)
            if waiter is None or waiter.approval.resolved:
                return False
            ap = waiter.approval
            if self._mode is not Mode.ROOT:
                self._deny_waiter_locked(waiter, "Root modu etkin olmadığı için onay reddedildi.")
                return False
            if ap.conversation_id != self._conversation_id:
                self._deny_waiter_locked(waiter, "Aktif sohbet değiştiği için önceki onay reddedildi.")
                return False
            if (ap.turn_id or self._turn_id) and ap.turn_id != self._turn_id:
                self._deny_waiter_locked(waiter, "Aktif sohbet turu değiştiği için önceki onay reddedildi.")
                return False
            if ap.is_expired():
                self._deny_waiter_locked(waiter, "Onay süresi dolduğu için işlem çalıştırılmadı.")
                return False
            if expected_digest and ap.digest != expected_digest:
                return False
            if ap.plan.digest != ap.digest:
                self._deny_waiter_locked(waiter, "İşlem özeti uyuşmadığı için güvenlik gereği reddedildi.")
                return False
            ap.resolved = True
            self._waiters.pop(ap.approval_id, None)
            waiter.approved = True
            mode_snapshot = self._mode
            if ap.rule_id == "boundary:data_transfer":
                from .authorization import engine_for

                engine_for(self._agent).record_data_transfer_approval(
                    conversation_id=ap.conversation_id,
                    mode=mode_snapshot,
                    capability=ap.capability,
                    params=ap.params,
                    workspace_root=str(getattr(ap.plan, "workspace_root", "") or ""),
                )
            presence = getattr(self._agent, "control_presence", None)
            if presence is not None and callable(getattr(presence, "end", None)):
                presence.end()
            waiter.event.set()
        if callable(self._on_approval_resolved):
            try:
                self._on_approval_resolved(ap.approval_id, True, f"{ap.title_tr} onaylandı.")
            except Exception:
                pass
        return True

    def reject_pending(self, approval_id: str = "", reason: str = "", *, withdrawn: bool = False) -> bool:
        with self._lock:
            waiter = self._select_waiter_locked(approval_id)
            if waiter is None or waiter.approval.resolved:
                return False
            msg = reason.strip() or "Kullanıcı bu işlemi reddetti; hiçbir değişiklik yapılmadı."
            self._deny_waiter_locked(waiter, msg)
        if not withdrawn:
            from .authorization import engine_for

            engine_for(self._agent).note_refused(waiter.approval.conversation_id, waiter.approval.capability, waiter.approval.params)
        return True

    def start(self) -> str:
        if self._server is not None:
            return self.endpoint_url
        outer = self

        class McpHttpHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, code: int, payload: dict[str, Any] | None, *, extra_headers: dict[str, str] | None = None) -> None:
                body = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
                if getattr(self, "parent_tool", False) and payload:
                    self.parent_tool = False
                    outer._note_parent_reply(self.turn, self.delegation, payload, len(body))
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                if extra_headers:
                    for hk, hv in extra_headers.items():
                        self.send_header(hk, hv)
                try:
                    self.end_headers()
                    if body:
                        self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            def _check_auth_and_peer(self) -> str | None:
                peer_ip = str(self.client_address[0] if self.client_address else "")
                if peer_ip not in ("127.0.0.1", "::1"):
                    self._send_json(403, {"error": "Forbidden: loopback only"})
                    return None
                auth_hdr = str(self.headers.get("Authorization") or "")
                expected = f"Bearer {outer._bearer_token}"
                if secrets.compare_digest(auth_hdr, expected):
                    return ""
                if auth_hdr.startswith("Bearer "):
                    cand = auth_hdr[7:].strip()
                    if cand and outer._is_valid_subagent_token(cand):
                        return cand
                self._send_json(401, {"error": "Unauthorized"})
                return None

            def do_GET(self) -> None:
                if self._check_auth_and_peer() is None:
                    return
                self._send_json(405, {"error": "SSE stream not enabled; use POST JSON-RPC"})

            def do_DELETE(self) -> None:
                if self._check_auth_and_peer() is None:
                    return
                self._send_json(200, {"ok": True})

            def do_POST(self) -> None:
                self.parent_tool = False
                if self.path.split("?", 1)[0] != "/mcp":
                    self._send_json(404, {"error": "Not found"})
                    return
                sub_tok = self._check_auth_and_peer()
                if sub_tok is None:
                    return
                try:
                    clen = int(self.headers.get("Content-Length") or "0")
                except ValueError:
                    self._send_json(400, {"error": "Invalid Content-Length"})
                    return
                if clen <= 0 or clen > 2_000_000:
                    self._send_json(400, {"error": "Invalid body size"})
                    return
                raw = self.rfile.read(clen)
                try:
                    msg = json.loads(raw.decode("utf-8"))
                except Exception:
                    self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                    return
                if not isinstance(msg, dict):
                    self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
                    return

                # Measure the actual serialized parent MCP envelope, not the
                # compact runtime record. A socket write does not prove receipt.
                self.parent_tool = msg.get("method") == "tools/call" and not sub_tok
                params = msg.get("params")
                self.delegation = isinstance(params, dict) and params.get("name") == "agent_delegate_subtasks"
                self.turn = outer._turn_token
                resp = outer.handle_jsonrpc(msg, subagent_token=sub_tok or None)
                if resp is None:
                    self._send_json(202, None, extra_headers={"Mcp-Session-Id": outer._mcp_session_id})
                    return
                self._send_json(200, resp, extra_headers={"Mcp-Session-Id": outer._mcp_session_id})

        server = ThreadingHTTPServer(("127.0.0.1", 0), McpHttpHandler)
        server.daemon_threads = True
        self._server = server
        self.port = int(server.server_address[1])
        self._thread = threading.Thread(target=server.serve_forever, name="yaver-cekirdek-mcp", daemon=True)
        self._thread.start()
        return self.endpoint_url

    def close(self) -> None:
        self.cancel_active("MCP sunucusu kapatıldı.")
        srv = self._server
        self._server = None
        self.port = 0
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
        thr = self._thread
        self._thread = None
        if thr is not None:
            thr.join(timeout=2.0)

    # ---- Per-Subagent Scoped Tokens (Multi-Agent Least Privilege) ----

    def register_subagent_token(
        self,
        agent_label: str,
        *,
        allowed_capabilities: frozenset[str] | None = None,
        allow_mutations: bool = False,
        tools_until: float | None = None,
        tools_closed_tr: str = "",
    ) -> str:
        tok = f"sub-{secrets.token_urlsafe(24)}"
        filtered_caps = (
            frozenset(c for c in allowed_capabilities if not _is_subagent_capability_forbidden(c))
            if allowed_capabilities is not None
            else None
        )
        with self._lock:
            self._subagent_tokens[tok] = {
                "agent_label": str(agent_label or "Alt ajan")[:64],
                "allowed_capabilities": filtered_caps,
                "allow_mutations": bool(allow_mutations),
                "tools_until": tools_until,
                "tools_closed_tr": tools_closed_tr,
                "turn_token": self._turn_token,
            }
        return tok

    def revoke_subagent_token(self, token: str) -> None:
        if not token:
            return
        with self._lock:
            self._subagent_tokens.pop(token, None)

    def revoke_all_subagent_tokens(self) -> None:
        with self._lock:
            self._subagent_tokens.clear()

    def _is_valid_subagent_token(self, candidate: str) -> bool:
        with self._lock:
            for existing in self._subagent_tokens:
                if secrets.compare_digest(candidate, existing):
                    return True
        return False

    def _get_subagent_scope(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        with self._lock:
            for existing, meta in self._subagent_tokens.items():
                if secrets.compare_digest(token, existing):
                    # A call that arrives after the next request began has no say in it.
                    return dict(meta) if meta.get("turn_token") == self._turn_token else None
        return None

    def build_dynamic_tools_for_subagent(self, subagent_token: str) -> list[dict[str, Any]]:
        tools, _ = self._build_mcp_tools(strict=True, subagent_token=subagent_token)
        return [
            {"name": t["name"], "description": t["description"], "inputSchema": t["inputSchema"]}
            for t in tools
            if t["name"] not in ("yaver_discover_tools", "yaver_call_deferred_tool")
        ]

    # ---- MCP JSON-RPC 2.0 Dispatch ----

    def handle_jsonrpc(self, msg: dict[str, Any], *, subagent_token: str | None = None) -> dict[str, Any] | None:
        req_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        # Notifications have no id
        if req_id is None:
            if method == "notifications/cancelled" and not subagent_token:
                self.cancel_active("İstemci MCP iptal bildirimi gönderdi.")
            return None

        if method == "initialize":
            cver = str(params.get("protocolVersion") or SUPPORTED_MCP_VERSIONS[0])
            neg = cver if cver in SUPPORTED_MCP_VERSIONS else SUPPORTED_MCP_VERSIONS[0]
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": neg,
                    "capabilities": {"tools": {"listChanged": True}},
                    "serverInfo": {"name": "yaver-cekirdek-mcp", "version": "0.1.0"},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            tools, _ = self._build_mcp_tools(strict=bool(subagent_token), subagent_token=subagent_token)
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}}

        if method == "tools/call":
            tname = str(params.get("name") or "").strip()
            targs = params.get("arguments")
            if targs is None:
                targs = {}
            if not isinstance(targs, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"isError": True, "content": [{"type": "text", "text": "Araç argümanları JSON nesnesi olmalıdır."}]},
                }
            res = self._handle_tool_call(tname, targs, subagent_token=subagent_token)
            return {"jsonrpc": "2.0", "id": req_id, "result": res}

        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}

    def _build_mcp_tools(
        self,
        *,
        strict: bool = True,
        include_schemas: bool = True,
        subagent_token: str | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """Build tool list + call lookup.

        strict=True  -> per-turn authorization view (mode + web/screen/dynamic flags).
        strict=False -> session-stable advertised catalog (mode only) for `tools/list`.
        """
        with self._lock:
            mode = self._mode
            allow_web = self._allow_web_tools or not strict
            allow_browser = self._allow_browser_tools or not strict
            if strict and not self._allow_dynamic_tools:
                return [], {}
            allow_screen = self._allow_screen_tools or not strict
        specs: list[CapabilitySpec] = self._agent.registry.list_capabilities()
        tools: list[dict[str, Any]] = []
        lookup: dict[str, str] = {}
        deferred_count = 0

        sub_scope = self._get_subagent_scope(subagent_token)
        sub_allowed = sub_scope.get("allowed_capabilities") if sub_scope else None
        sub_allow_mut = bool(sub_scope.get("allow_mutations", False)) if sub_scope else True
        from .policy import PERSONAL_MEMORY_CAPABILITIES
        safe_advice_extra = PERSONAL_MEMORY_CAPABILITIES | frozenset({"automation.create_task", "automation.control_task"})
        from .desktop_engine import LEGACY_INPUT_CAPABILITIES, desktop_engine_ready
        engine_ready = mode is Mode.ROOT and sub_scope is None and include_schemas and desktop_engine_ready(self._agent)
        for spec in specs:
            if spec.internal:
                continue
            if engine_ready and spec.name in LEGACY_INPUT_CAPABILITIES:
                continue
            if sub_scope is not None:
                if _is_subagent_capability_forbidden(spec.name):
                    continue
                if sub_allowed is not None and spec.name not in sub_allowed:
                    continue
                if not sub_allow_mut and (not spec.read_only or spec.risk != RiskLevel.READ_ONLY):
                    continue
            if mode is Mode.ADVICE and (not spec.read_only or spec.risk != RiskLevel.READ_ONLY) and spec.name not in safe_advice_extra:
                continue
            if (not allow_web and is_network_tool(spec.name)) or (not allow_browser and is_browser_tool(spec.name)):
                continue
            if not allow_screen and spec.name in SCREEN_TOOL_CAPABILITIES and spec.name not in SCREEN_SHARE_REQUEST_CAPABILITIES:
                continue
            flat = _sanitize_tool_ident(spec.name.replace(".", "_"))
            lookup[flat] = spec.name
            lookup[spec.name] = spec.name
            if not include_schemas:
                continue
            if spec.name in CORE_TOP_LEVEL_CAPABILITIES or sub_scope is not None:
                from .codex_runtime import compact_tool_description, compact_tool_schema
                tools.append({
                    "name": flat,
                    "description": compact_tool_description(spec),
                    "inputSchema": _portable_mcp_schema(compact_tool_schema(spec.input_schema)),
                    # MCP defaults readOnlyHint to false and destructiveHint to
                    # true. The latter is inapplicable to read-only tools.
                    "annotations": ({"readOnlyHint": True} if spec.read_only else
                                    {"destructiveHint": int(spec.risk.value) >= 2}),
                })
            else:
                deferred_count += 1

        if not include_schemas or sub_scope is not None:
            return tools, lookup
        if mode is Mode.ROOT:
            from .desktop_engine import DESKTOP_RUN_TASK_CAPABILITY, DESKTOP_RUN_TASK_DESCRIPTION_TR
            flat_dt = _sanitize_tool_ident(DESKTOP_RUN_TASK_CAPABILITY.replace(".", "_"))
            lookup[flat_dt] = DESKTOP_RUN_TASK_CAPABILITY
            lookup[DESKTOP_RUN_TASK_CAPABILITY] = DESKTOP_RUN_TASK_CAPABILITY
            tools.append({
                "name": flat_dt,
                "description": DESKTOP_RUN_TASK_DESCRIPTION_TR,
                "inputSchema": {"type": "object", "properties": {}},
                "annotations": {"destructiveHint": True},
            })
        # Deferred discovery keeps the advertised catalog small.
        tools.append({
            "name": "yaver_discover_tools",
            "description": f"[R0] Ertelenmiş {deferred_count} yeteneği kategori/kelimeyle ara ve şemalarını al.",
            "inputSchema": _portable_mcp_schema(_YAVER_DISCOVER_SCHEMA),
            "annotations": {"readOnlyHint": True},
        })
        tools.append({
            "name": "yaver_call_deferred_tool",
            "description": "Keşfedilen ertelenmiş yeteneği güvenlik/onay hattıyla çağır.",
            "inputSchema": _portable_mcp_schema(_YAVER_CALL_DEFERRED_SCHEMA),
        })
        return tools, lookup

    def _discover_deferred(self, args: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            mode = self._mode
            allow_web = self._allow_web_tools
            allow_browser = self._allow_browser_tools
            allow_screen = self._allow_screen_tools
            if not self._allow_dynamic_tools:
                return {"isError": True, "content": [{"type": "text", "text": "Bu turda araçlar kapalı."}]}
        cat = _discovery_fold(str(args.get("category") or args.get("domain") or ""))
        cat = _DISCOVERY_CATEGORY_ALIASES.get(cat, cat)
        q_tokens = _discovery_stems(str(args.get("query") or ""))
        from .policy import PERSONAL_MEMORY_CAPABILITIES
        safe_advice_extra = PERSONAL_MEMORY_CAPABILITIES | frozenset({"automation.create_task", "automation.control_task"})
        scored: list[tuple[int, int, CapabilitySpec]] = []
        visible_prefixes: dict[str, int] = {}
        for order, spec in enumerate(self._agent.registry.list_capabilities()):
            if spec.name in CORE_TOP_LEVEL_CAPABILITIES:
                continue
            if mode is Mode.ADVICE and (not spec.read_only or spec.risk != RiskLevel.READ_ONLY) and spec.name not in safe_advice_extra:
                continue
            if (not allow_web and is_network_tool(spec.name)) or (not allow_browser and is_browser_tool(spec.name)):
                continue
            if not allow_screen and spec.name in SCREEN_TOOL_CAPABILITIES and spec.name not in SCREEN_SHARE_REQUEST_CAPABILITIES:
                continue
            prefix = spec.name.split(".", 1)[0].casefold()
            visible_prefixes[prefix] = visible_prefixes.get(prefix, 0) + 1
            if cat and not _discovery_category_matches(cat, prefix, spec.category):
                continue
            score = _discovery_score(q_tokens, spec) if q_tokens else 1
            if score <= 0:
                continue
            scored.append((score, order, spec))
        # Natural multi-word queries ("paket kurulum", "resmî sürüm kur") are ranked by how many
        # query stems the name/title/description cover, instead of one exact substring that a
        # multi-word query almost never matches (2026-12-12 live: install tool "not discoverable").
        scored.sort(key=lambda item: (-item[0], item[1]))
        found = [{
            "capability": spec.name,
            "risk": spec.risk.label_tr,
            "read_only": spec.read_only,
            "description": spec.description_tr,
            "inputSchema": _clean_json_schema(spec.input_schema),
        } for _score, _order, spec in scored[:20]]
        payload = {"ok": True, "count": len(found), "tools": found}
        if not found:
            payload["categories"] = dict(sorted(visible_prefixes.items()))
            payload["hint"] = ("Eşleşme yok. Daha kısa anahtar kelimeyle veya yukarıdaki kategorilerden biriyle "
                               "(`category`) yeniden ara; bir araç bulunamadı diye görevi bırakma.")
        return {
            "isError": False,
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "structuredContent": payload,
        }

    @property
    def strategy_monitor(self):
        return self._strategy_monitor

    def function_tools(self) -> list[dict[str, Any]]:
        tools, _ = self._build_mcp_tools()
        return [
            {"type": "function", "function": {"name": tool["name"],
             "description": tool["description"], "parameters": tool["inputSchema"]}}
            for tool in tools
        ]

    def is_read_only_tool(self, tool_name: str, args: dict[str, Any] | None = None) -> bool:
        """Return True ONLY when `tool_name` maps to a registered read-only capability."""
        if tool_name in ("desktop_run_task", "desktop.run_task"):
            return False
        if tool_name == "yaver_discover_tools":
            return True
        if tool_name == "yaver_call_deferred_tool":
            if isinstance(args, dict):
                sub_cap = str(args.get("capability") or "").strip()
                if sub_cap:
                    cap_resolved = self._turn_lookup.get(sub_cap, sub_cap)
                    spec = self._agent.registry.get(cap_resolved) if self._agent is not None else None
                    return bool(spec is not None and spec.read_only)
            return False
        cap = self._turn_lookup.get(str(tool_name or "").strip(), str(tool_name or "").strip())
        spec = self._agent.registry.get(cap) if self._agent is not None else None
        return bool(spec is not None and spec.read_only)

    def call_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        turn_token: int | None,
        subagent_token: str | None = None,
    ) -> dict[str, Any]:
        return self._handle_tool_call(tool_name, args, turn_token=turn_token, subagent_token=subagent_token)

    def _handle_tool_call(
        self,
        tool_name: str,
        raw_args: dict[str, Any],
        *,
        turn_token: int | None = None,
        subagent_token: str | None = None,
    ) -> dict[str, Any]:
        sub_scope = self._get_subagent_scope(subagent_token) if subagent_token else None
        if subagent_token and sub_scope is None:
            return {"isError": True, "content": [{"type": "text", "text": "Alt ajan yetki belirteci artık geçerli değil."}]}
        agent_label = str(sub_scope.get("agent_label") or "") if sub_scope else ""
        if sub_scope and sub_scope.get("tools_until") is not None and time.monotonic() >= sub_scope["tools_until"]:
            return {"isError": True, "content": [{"type": "text", "text": str(sub_scope.get("tools_closed_tr") or "")}]}
        if tool_name in ("desktop_run_task", "desktop.run_task"):
            from .desktop_engine import DESKTOP_RUN_TASK_CAPABILITY
            if sub_scope is not None:
                return {"isError": True, "content": [{"type": "text", "text": "Alt ajan masaüstü görevi başlatamaz."}]}
            with self._lock:
                if not self._turn_active or (turn_token is not None and turn_token != self._turn_token):
                    return {"isError": True, "content": [{"type": "text", "text": "Yetkili aktif sohbet turu bulunmuyor."}]}
                mode = self._mode
                scope = str(self._scope or "")
                cid = self._conversation_id
                tid = self._turn_id
                user_query = str(getattr(self, "_user_query", "") or "").strip()
                already = bool(tid and getattr(self, "_desktop_task_requested_turn_id", "") == tid)
                if not already and mode is Mode.ROOT and scope not in ("automation", "scheduled", "cron", "background", "timer") and user_query and not raw_args:
                    self._desktop_task_requested_turn_id = tid or "__active__"
            if mode is not Mode.ROOT:
                return {"isError": True, "content": [{"type": "text", "text": "Öneri modunda masaüstü görevi başlatılamaz."}]}
            if raw_args:
                return {"isError": True, "content": [{"type": "text", "text": "desktop.run_task metin argümanı almaz; yalnız kullanıcının bu turdaki ham metni kullanılır."}]}
            if scope in ("automation", "scheduled", "cron", "background", "timer") or not user_query:
                return {"isError": True, "content": [{"type": "text", "text": "Bu araç yalnız kullanıcının doğrudan yazdığı veya söylediği bir turda kullanılabilir."}]}
            if already:
                return {"isError": False, "content": [{"type": "text", "text": "Masaüstü görevi bu tur için zaten işaretlendi; yanıt bitince başlayacak."}]}
            req_cb = getattr(self._agent, "on_desktop_task_requested", None)
            if callable(req_cb):
                try:
                    req_cb(conversation_id=cid, turn_id=tid, user_query=user_query)
                except Exception:
                    pass
            return {
                "isError": False,
                "content": [{"type": "text", "text": "Masaüstü görevi bu yanıt bitince başlayacak."}],
            }
        if tool_name == "yaver_discover_tools":
            if sub_scope is not None:
                return {"isError": True, "content": [{"type": "text", "text": "Alt ajan kapsam dışı araç keşfi yapamaz."}]}
            try:
                validated_disc = validate_schema(raw_args, _YAVER_DISCOVER_SCHEMA, path="yaver_discover_tools")
            except SchemaValidationError as exc:
                return {"isError": True, "content": [{"type": "text", "text": f"Parametre doğrulama hatası (yaver_discover_tools): {exc}"}]}
            with self._lock:
                if self._turn_active and (turn_token is None or turn_token == self._turn_token):
                    return self._discover_deferred(validated_disc)
            return {"isError": True, "content": [{"type": "text", "text": "Yetkili aktif sohbet turu bulunmuyor."}]}
        if tool_name == "yaver_call_deferred_tool":
            if sub_scope is not None:
                return {"isError": True, "content": [{"type": "text", "text": "Alt ajan kapsam dışı ertelenmiş araç çağrısı yapamaz."}]}
            try:
                validated_def = validate_schema(raw_args, _YAVER_CALL_DEFERRED_SCHEMA, path="yaver_call_deferred_tool")
            except SchemaValidationError as exc:
                return {"isError": True, "content": [{"type": "text", "text": f"Parametre doğrulama hatası (yaver_call_deferred_tool): {exc}"}]}
            cap = str(validated_def.get("capability") or "").strip()
            sub_args = validated_def.get("arguments")
            if sub_args is None and "arguments_json" in validated_def:
                raw_j = str(validated_def.get("arguments_json") or "{}").strip() or "{}"
                try:
                    sub_args = json.loads(raw_j)
                except Exception:
                    return {"isError": True, "content": [{"type": "text", "text": "arguments_json geçerli bir JSON nesnesi değil."}]}
            if sub_args is None:
                sub_args = {}
            if not cap or not isinstance(sub_args, dict):
                return {"isError": True, "content": [{"type": "text", "text": "Geçersiz ertelenmiş araç çağrısı."}]}
            tool_name = cap
            raw_args = sub_args

        with self._lock:
            if not self._turn_active or (turn_token is not None and turn_token != self._turn_token):
                return {"isError": True, "content": [{"type": "text", "text": "Yetkili aktif sohbet turu bulunmuyor."}]}
            token = self._turn_token
            mode = self._mode
            cid = self._conversation_id
            tid = self._turn_id
            scope = self._scope
            ws_root = self._workspace_root
            allow_web = self._allow_web_tools
            allow_browser = self._allow_browser_tools
            allow_low_med = self._allow_approved_low_medium
            user_query = str(getattr(self, "_user_query", "") or "")

            capability = self._turn_lookup.get(tool_name)
        from .policy import DenialSource, format_denial_tr

        def _deny_and_record(cap_name: str, source: str, msg: str, *, policy_limited: bool = True) -> dict[str, Any]:
            formatted = format_denial_tr(source, msg)
            rec_d = RuntimeToolRecord(
                call_id=f"mcall-{uuid.uuid4().hex[:8]}",
                capability=cap_name,
                tool_name=tool_name,
                namespace="mcp_core",
                ok=False,
                summary_tr=formatted[:280],
                elapsed_ms=0,
                denied=True,
                verified=False,
                data={"ok": False, "denial_source": source, "policy_limited": bool(policy_limited)},
                agent_name=agent_label,
            )
            # Same (conversation, turn, record) shape as _record_tool: a bare record here crashed
            # turn_records and dropped the whole turn completion (2026-12-14).
            self._record_tool(rec_d, conversation_id=cid, turn_id=tid)
            return {"isError": True, "content": [{"type": "text", "text": formatted}]}

        if capability == "agent.delegate_subtasks" and self._delegation_resumed:
            return _deny_and_record(capability, DenialSource.TOOL_LIMITATION,
                                    "Alt görevler zaten tamamlandı veya denendi. Aktarılan sonuçlardan devam et.")
        if not capability and screen_share_live(self._agent):
            # The owner granted a KDE share during this turn: observation tools become usable now.
            capability = next((c for c in SCREEN_TOOL_CAPABILITIES
                               if tool_name in (c, _sanitize_tool_ident(c.replace(".", "_")))), "") or None
        if not capability:
            self._log("mcp_engel", f"Yetkisiz veya tanınmayan MCP aracı reddedildi: {tool_name}")
            screen_cap = next((c for c in SCREEN_TOOL_CAPABILITIES
                               if tool_name in (c, _sanitize_tool_ident(c.replace(".", "_")))), "")
            if screen_cap:
                return _deny_and_record(screen_cap, DenialSource.OS_SECURITY, screen_tools_gate_message(screen_cap), policy_limited=False)
            return _deny_and_record(str(tool_name), DenialSource.TOOL_LIMITATION, f"Yetkisiz veya tanınmayan araç reddedildi: {tool_name}", policy_limited=False)

        spec = self._agent.registry.get(capability)
        if spec is None:
            return _deny_and_record(capability, DenialSource.TOOL_LIMITATION, f"Kayıtlı olmayan yetenek: {capability}", policy_limited=False)

        if sub_scope is not None:
            if _is_subagent_capability_forbidden(capability):
                return _deny_and_record(capability, DenialSource.YAVER_POLICY, f"Alt ajan yetki profili '{capability}' aracını çalıştıramaz (yetki yükseltme/özyineleme engeli).")
            sub_allowed = sub_scope.get("allowed_capabilities")
            if sub_allowed is not None and capability not in sub_allowed:
                return _deny_and_record(capability, DenialSource.YAVER_POLICY, f"{agent_label} profili '{capability}' aracına yetkili değil.")
            if not sub_scope.get("allow_mutations", False) and (not spec.read_only or spec.risk != RiskLevel.READ_ONLY):
                return _deny_and_record(capability, DenialSource.YAVER_POLICY, f"{agent_label} salt okunur kapsamda; '{capability}' engellendi.")

        # Defense-in-depth mode & web boundary check
        from .policy import PERSONAL_MEMORY_CAPABILITIES
        safe_advice_extra = PERSONAL_MEMORY_CAPABILITIES | frozenset({"automation.create_task", "automation.control_task"})
        if mode is Mode.ADVICE and (not spec.read_only or spec.risk != RiskLevel.READ_ONLY) and capability not in safe_advice_extra:
            return _deny_and_record(capability, DenialSource.YAVER_POLICY, f"Sadece Öneri (Advice) modunda '{capability}' çalıştırılmaz. Root moduna geçilmesi gerekir.")
        if not allow_web and is_network_tool(capability):
            return _deny_and_record(capability, DenialSource.YAVER_POLICY, f"Bu turda dış web araçları gizlilik kısıtı nedeniyle kapalıdır ({capability}).")
        if not allow_browser and is_browser_tool(capability):
            return _deny_and_record(capability, DenialSource.YAVER_POLICY, "Bu turda ayrı tarayıcı oturumu kapalı. Seçilen açık pencereyi masaüstü araçlarıyla kullan.")

        # Step 3: JSON Schema parameter validation
        try:
            validated = self._agent.registry.validate_params(capability, raw_args)
        except (SchemaValidationError, PolicyError, ValueError) as exc:
            return _deny_and_record(capability, DenialSource.TOOL_LIMITATION, f"Parametre doğrulama hatası ({capability}): {exc}", policy_limited=False)

        capability, spec = resolve_live_screen_share_request(capability, spec, self._agent)
        from .policy import normalize_nonexisting_overwrite, policy_file_root
        file_root = policy_file_root(ws_root, self._agent)
        validated = normalize_nonexisting_overwrite(capability, validated, file_root)

        # Step 4: Permanent Safety Constitution check
        verdict = assess_step_constitution(capability, validated, mode=mode, workspace_root=file_root)
        if verdict.decision == "deny":
            self._log("mcp_anayasa_engel", f"{capability}: {verdict.reason_tr}")
            return _deny_and_record(capability, DenialSource.YAVER_POLICY, f"Güvenlik anayasası engelledi: {verdict.reason_tr}")

        # Step 5: Digest-bound ExecutionPlan + PermissionGate
        plan_id = f"mcp-{uuid.uuid4().hex[:10]}"
        call_id = f"mcall-{uuid.uuid4().hex[:8]}"
        step = ActionPlanStep(step_id="s1", capability=capability, title_tr=spec.title_tr, params=validated)
        from .policy import collect_affected_paths
        affected_paths = collect_affected_paths(validated)
        plan = ExecutionPlan(
            plan_id=plan_id,
            title_tr=spec.title_tr,
            objective=f"{spec.title_tr} ({capability})",
            mode=mode.value,
            steps=(step,),
            max_risk=spec.risk,
            created_monotonic=time.monotonic(),
            ttl_seconds=self._approval_ttl_s,
            affected_paths=tuple(affected_paths),
            workspace_root=file_root,
        )
        from .authorization import AuthorizationRequest, describe_call, engine_for
        if capability == "desktop.open_path" and not validated.get("purpose"):
            # The tool call did not say whether the content or its place is wanted: use the owner's own sentence.
            from ..path_intent import path_purpose
            purpose = path_purpose(str(self._user_query or ""))
            if purpose:
                validated = {**validated, "purpose": purpose}
        # Guard against silent hand-coded SVG fallback when the user asked for an AI visual/infographic/poster.
        if capability == "files.write_text":
            from .media_generation import should_block_silent_svg_fallback
            svg_redirect = should_block_silent_svg_fallback(
                capability, validated, str(self._user_query or "")
            )
            if svg_redirect:
                return {"ok": False, "error": svg_redirect, "use_capability": "media.generate_image"}
        auth_decision = engine_for(self._agent).authorize(
            AuthorizationRequest(
                capability=capability,
                params=validated,
                mode=mode,
                spec=spec,
                origin=TrustBoundary.USER,
                source="tainted" if self._turn_injection_tainted else "user",
                conversation_id=cid,
                provider=self._provider_name or "mcp_core",
                workspace_root=file_root,
                user_query=user_query,
                tainted_by_injection=bool(self._turn_injection_tainted),
                file_service=getattr(self._agent, "files", None),
                desktop_service=getattr(self._agent, "desktop", None),
                admin_service=getattr(self._agent, "system_admin", None),
                target_reader=getattr(self._agent, "read_click_target", None),
                verdict=verdict,
            )
        )
        if not auth_decision.allowed:
            msg = auth_decision.suggestion_preview_tr or auth_decision.user_reason_tr or "Merkezi yetki motoru bu işlemi reddetti."
            self._log("mcp_yetki_engel", f"{capability} [{auth_decision.rule_id}]: {auth_decision.technical_reason}"[:300])
            return _deny_and_record(capability, DenialSource.YAVER_POLICY, msg)
        bypassed_root_approval = auth_decision.direct_root
        if bypassed_root_approval:
            self._log(
                "root_dogrudan_onay",
                f"{capability} [{auth_decision.rule_id}] scope={auth_decision.scope_id or '-'}: {auth_decision.technical_reason}"[:300],
            )
            reg_direct = getattr(self._agent, "register_direct_root_plan", None)
            if callable(reg_direct):
                reg_direct(call_id, plan, persist=scope != "attachment")

        # Step 6: Asynchronous one-use human approval (supports 5s, 30s, 90s+ waits without blocking UI)
        if auth_decision.requires_approval:
            target_hint = (f"{len(affected_paths)} dosya: " if len(affected_paths) > 1 else "") + ", ".join(affected_paths) or str(validated.get("app") or validated.get("target") or validated.get("unit") or "").strip()
            target_hint = target_hint or describe_call(spec, validated).partition(": ")[2]
            gate_reason = auth_decision.user_reason_tr
            approval_rule_id = auth_decision.rule_id
            # The gate reason already opens with the step title; do not repeat it on the card.
            if gate_reason.startswith(spec.title_tr):
                gate_reason = gate_reason[len(spec.title_tr):].lstrip(" —-:")
            clear_summary = (
                f"{spec.title_tr}"
                + (f" ({target_hint})" if target_hint and target_hint not in gate_reason else "")
                + (f" — {gate_reason}" if gate_reason else "")
            )
            approval = PendingToolApproval(
                approval_id=plan.plan_id,
                req_id=call_id,
                call_id=call_id,
                thread_id=self._mcp_session_id,
                turn_id=tid,
                conversation_id=cid,
                capability=capability,
                title_tr=spec.title_tr,
                summary_tr=clear_summary,
                risk=spec.risk,
                params=validated,
                plan=plan,
                digest=plan.digest,
                mode_required=Mode.ROOT,
                ttl_seconds=self._approval_ttl_s,
                persist_details=scope != "attachment",
                rule_id=approval_rule_id,
            )
            waiter = _PendingMcpWaiter(approval=approval)
            with self._lock:
                if self._turn_token != token or self._mode is not Mode.ROOT:
                    return {"isError": True, "content": [{"type": "text", "text": "Tur veya mod değiştiği için onay isteği iptal edildi."}]}
                self._waiters[approval.approval_id] = waiter
            # Diagnosable audit trail: capability + authoritative reason only (never tool arguments).
            self._log("mcp_onay_istendi", f"{capability} [{approval_rule_id or 'policy'}]: {gate_reason or verdict.reason_tr}"[:300])
            presence = getattr(self._agent, "control_presence", None)
            if presence is not None and callable(getattr(presence, "end", None)):
                presence.end()
            if callable(self._on_approval_required):
                try:
                    self._on_approval_required(approval)
                except Exception:
                    pass
            # Wait up to TTL for user decision (or immediate cancellation/downgrade)
            signaled = waiter.event.wait(timeout=self._approval_ttl_s)
            timed_out = False
            with self._lock:
                self._waiters.pop(approval.approval_id, None)
                if not approval.resolved:
                    approval.resolved = True
                    if not signaled:
                        timed_out = True
                        waiter.denial_reason = waiter.denial_reason or "Onay süresi dolduğu için işlem çalıştırılmadı."
            if not signaled or not waiter.approved:
                denial = waiter.denial_reason or "Onay süresi dolduğu veya reddedildiği için işlem çalıştırılmadı."
                self._log("mcp_onay_sonuclandi", f"{capability}: {'süre doldu' if timed_out else 'reddedildi/iptal'} — {denial}"[:300])
                if timed_out and callable(self._on_approval_resolved):
                    try:
                        self._on_approval_resolved(approval.approval_id, False, denial)
                    except Exception:
                        pass
                rec = RuntimeToolRecord(
                    call_id=call_id, capability=capability, tool_name=tool_name,
                    namespace="mcp_core", ok=False, summary_tr=denial, denied=True,
                    arguments_digest=tool_arguments_digest(validated),
                    targets=record_targets(validated),
                )
                self._record_tool(rec, conversation_id=cid, turn_id=tid)
                from .codex_runtime import screen_share_denial_message
                return {"isError": True, "content": [{"type": "text",
                                                      "text": screen_share_denial_message(capability, denial)}]}

        # Step 7: Bounded execution with cancellation handle
        handle = ExecutionHandle(plan)
        with self._lock:
            if self._turn_token != token:
                return {"isError": True, "content": [{"type": "text", "text": "İşlem iptal edildi; araç çalıştırılmadı."}]}
            self._running_handles[call_id] = handle

        if callable(self._on_status_changed):
            try:
                from ..rich_content import friendly_tool_progress
                self._on_status_changed(friendly_tool_progress(capability, spec.title_tr, validated))
            except Exception:
                pass

        t0 = time.monotonic()
        ok = False
        summary = ""
        verified_flag: bool | None = None
        raw_data: dict[str, Any] = {}
        try:
            ctx = {
                "workspace_root": ws_root,
                "mode": mode,
                "conversation_id": cid,
                "turn_id": tid,
                "agent_name": agent_label,
                "allow_approved_low_medium": allow_low_med,
                "allow_web_tools": allow_web,
                "user_query": user_query,
                "tainted": bool(self._turn_injection_tainted),
            }
            with self._lock:
                blocked = self._strategy_monitor.preflight(
                    capability, validated, arguments_digest=tool_arguments_digest(validated), read_only=bool(spec.read_only))
            stands, why = engine_for(self._agent).owner_ban(capability, validated, conversation_id=cid, instruction=user_query, spec=spec, only_hard=True)
            if stands:  # written or refused after the decision above
                blocked = {"ok": False, "verified": False, "error": why, "denied": True}
            out = blocked if blocked is not None else run_step(
                self._agent, spec, validated, ctx, handle, plan=self._strategy_monitor.plan_steps)
            if handle.cancelled or self._turn_token != token:
                return {"isError": True, "content": [{"type": "text", "text": "İşlem çalışma sırasında iptal edildi."}]}
            if isinstance(out, dict):
                raw_data = out
                ok = bool(out.get("ok", True))
                if isinstance(out.get("verified"), bool):
                    verified_flag = out["verified"]
                summary = str(out.get("summary") or out.get("error") or "")
            else:
                ok = True
                summary = str(out or "")
                raw_data = {"result": summary}

            # Step 8: IndependentOutcomeVerifier
            if ok and (not spec.read_only or capability in ("files.patch_text", "files.write_text", "desktop.launch_app", "desktop.close_app")):
                try:
                    chk = self._agent.verifier.verify_step(
                        StepResult(
                                step_id="s1", capability=capability, title_tr=spec.title_tr,
                                state=StepState.COMPLETED, summary_tr=summary, data=raw_data,
                            )
                    )
                    if chk is not None:
                        verified_flag = bool(chk.passed)
                        if not chk.passed:
                            ok = False
                            summary = chk.mismatch_reason or "Bağımsız doğrulama başarısız oldu."
                            raw_data = dict(raw_data, ok=False, verified=False, error=summary)
                except Exception:
                    pass

            with self._lock:
                if self._turn_token != token or handle.cancelled:
                    return {"isError": True, "content": [{"type": "text", "text": "İşlem çalışma sırasında iptal edildi."}]}
                if isinstance(verified_flag, bool):
                    raw_data = dict(raw_data, verified=verified_flag and ok)
                reassess_note = self._strategy_monitor.observe(
                    capability,
                    raw_data,
                    arguments_digest=tool_arguments_digest(validated),
                    read_only=bool(spec.read_only),
                )
                reassess_note = self._strategy_monitor.with_guide(capability, reassess_note)
                dedup_img = self._strategy_monitor.should_deduplicate_frame(capability, raw_data)
            if reassess_note:
                raw_data = dict(raw_data, strategy_note=reassess_note)
            if dedup_img:
                summary = (
                    f"{summary} (Önceki gönderilen görüntüyle birebir aynı; yinelenen görüntü yüklemesi atlandı.)"
                    if summary
                    else "Önceki gönderilen görüntüyle birebir aynı; yinelenen görüntü yüklemesi atlandı."
                )
        except Exception as exc:
            dedup_img = False
            ok = False
            raw_err = f"{type(exc).__name__}: {exc}"
            err_info = classify_tool_error(capability, raw_err)
            from .policy import classify_error_denial_source, format_denial_tr
            denial_src = classify_error_denial_source(raw_err, err_info.get("error_category", ""))
            alt_note = (
                f" Güvenli alternatif araçlar: {', '.join(err_info['safe_alternatives'])}."
                if err_info["safe_alternatives"]
                else ""
            )
            summary = format_denial_tr(
                denial_src,
                f"Araç hatası ({capability} · kategori: {err_info['error_category']}): {raw_err}.{alt_note}",
            )
            raw_data = {
                "ok": False,
                **err_info,
                "denial_source": denial_src,
                "policy_limited": denial_src == "yaver_policy",
            }
        finally:
            with self._lock:
                self._running_handles.pop(call_id, None)
            handle.run_cleanups()

        from .strategy_monitor import compact_record_data
        elapsed_ms = round((time.monotonic() - t0) * 1000.0)
        rec = RuntimeToolRecord(
            call_id=call_id,
            capability=capability,
            tool_name=tool_name,
            namespace="mcp_core",
            ok=ok,
            summary_tr=summary[:280],
            elapsed_ms=elapsed_ms,
            verified=verified_flag,
            data=compact_record_data(raw_data),
            arguments_digest=tool_arguments_digest(validated),
            agent_name=agent_label,
            intent_digest=tool_intent_digest(validated),
            arguments_bytes=len(json.dumps(validated, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            targets=record_targets(validated, capability=capability, workspace_root=file_root),
            produced_targets=record_produced_targets(raw_data) if ok and verified_flag is True and not spec.read_only else (),
        )
        if bypassed_root_approval:
            self._log(
                "root_dogrudan_sonuc",
                f"{capability}: {'başarılı' if ok else 'başarısız'} ({elapsed_ms} ms) — {summary[:180]}"[:300],
            )
        with self._lock:
            if self._turn_token != token or handle.cancelled:
                return {"isError": True, "content": [{"type": "text", "text": "İşlem çalışma sırasında iptal edildi."}]}
            self._record_task_context(capability, raw_data, ok=ok, summary=summary, cid=cid, scope=scope, spec=spec)
            self._keep_record(rec, cid, tid)
        self._tell_of(rec, tid)  # without the lock: whoever listens may hold its own and be asking this object something

        # Step 9: UntrustedContent wrapping + optional validated MCP image content + output schema validation
        result = self._format_mcp_result(capability, ok, raw_data, summary, skip_image=dedup_img)
        if spec.output_schema is not None and ok:
            try:
                validate_schema(raw_data, spec.output_schema, path=f"{capability}.output")
            except SchemaValidationError as exc:
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": f"Araç çıktı şeması doğrulanamadı ({capability}): {exc}"}],
                    "structuredContent": {"ok": False, "capability": capability, "error": str(exc)},
                }
        if not dedup_img and any(c.get("type") == "image" for c in (result.get("content") or [])):
            with self._lock:
                self._strategy_monitor.record_sent_image(capability, raw_data)
        return result

    def _note_injection(self, capability: str) -> None:
        """Outside text tried to give orders: in this task nothing runs without the owner's card any more."""
        with self._lock:
            cid = str(self._conversation_id or "")
            if not self._turn_injection_tainted:
                self._turn_injection_tainted = True
                self._log("enjeksiyon_lekeleme", f"{capability}: dış içerikte enjeksiyon kalıbı saptandı; bu turda doğrudan Root onay atlama kapatıldı.")
        mark = getattr(self._agent, "mark_injection_tainted", None)
        if callable(mark) and cid:
            mark(cid, f"{capability}: dış içerikte enjeksiyon kalıbı saptandı.", provider=self._provider_name or "mcp_core")

    def _format_mcp_result(
        self, capability: str, ok: bool, raw_data: dict[str, Any], summary: str, *, skip_image: bool = False
    ) -> dict[str, Any]:
        cleaned = model_tool_payload(capability, raw_data) if isinstance(raw_data, dict) else {}
        image_block: dict[str, Any] | None = None
        for img_key in ("image_data_url", "data_url", "png_data_url", "screenshot_data_url"):
            val = cleaned.pop(img_key, None)
            if not skip_image and isinstance(val, str) and val.startswith("data:image/") and image_block is None:
                try:
                    from ..actions.portal import validate_vision_url
                    validate_vision_url(val)
                    header, b64data = val.split(",", 1)
                    mime = header.split(";")[0].removeprefix("data:")
                    base64.b64decode(b64data, validate=True)
                    image_block = {"type": "image", "data": b64data, "mimeType": mime}
                except Exception:
                    image_block = None

        boundary = None
        for prefix, bnd in _UNTRUSTED_BOUNDARY_BY_PREFIX:
            if capability.startswith(prefix):
                boundary = bnd
                break

        if boundary is not None and cleaned:
            guidance = cleaned.pop("strategy_note", "")
            raw_payload = json.dumps(cleaned, ensure_ascii=False, default=self._json_tool_value, separators=(",", ":"))
            wrapped = UntrustedContent.wrap(boundary, raw_payload, origin_label=capability, max_chars=_MAX_TOOL_OUTPUT_CHARS)
            if capability != "desktop.capture_screen" and (
                    wrapped.contains_runtime_injection or output_gives_orders("", summary)):
                self._note_injection(capability)
            structured = {
                "ok": ok,
                "capability": capability,
                "summary": sanitize_external_output(summary, max_chars=2000)[:200],
                **({"strategy_note": guidance} if guidance else {}),
                "untrusted_content": wrapped.to_safe_dict(),
            }
            text_out = json.dumps(structured, ensure_ascii=False)
        else:
            if output_gives_orders(json.dumps(cleaned, ensure_ascii=False, default=str), summary):
                self._note_injection(capability)
            from .strategy_monitor import truncate_tool_payload
            structured = dict(cleaned, ok=ok, capability=capability)
            text_out = truncate_tool_payload(
                structured,
                capability=capability,
                ok=ok,
                summary=summary,
                max_chars=_MAX_TOOL_OUTPUT_CHARS,
            )
            structured = json.loads(text_out)

        content: list[dict[str, Any]] = [{"type": "text", "text": text_out}]
        if image_block is not None:
            content.append(image_block)
        return {
            "isError": (not ok),
            "content": content,
            "structuredContent": structured,
        }

    @staticmethod
    def _json_tool_value(value):
        if isinstance(value, UntrustedContent):
            return value.to_safe_dict()
        return None

    # ---- Internal Waiter/Handle Helpers ----

    def _select_waiter_locked(self, approval_id: str) -> _PendingMcpWaiter | None:
        if approval_id and approval_id in self._waiters:
            return self._waiters[approval_id]
        if not approval_id:
            active = [w for w in self._waiters.values() if not w.approval.resolved]
            if len(active) == 1:
                return active[0]
            return None  # Fail-closed when multiple pending approvals exist without explicit approval_id
        return None

    def _deny_waiter_locked(self, waiter: _PendingMcpWaiter, reason: str) -> None:
        ap = waiter.approval
        ap.resolved = True
        self._waiters.pop(ap.approval_id, None)
        waiter.approved = False
        waiter.denial_reason = reason
        waiter.event.set()
        if callable(self._on_approval_resolved):
            try:
                self._on_approval_resolved(ap.approval_id, False, reason)
            except Exception:
                pass

    def _revoke_all_waiters_locked(self, reason: str) -> None:
        items = list(self._waiters.values())
        self._waiters.clear()
        for w in items:
            if not w.approval.resolved:
                w.approval.resolved = True
                w.approved = False
                w.denial_reason = reason
                w.event.set()
                if callable(self._on_approval_resolved):
                    try:
                        self._on_approval_resolved(w.approval.approval_id, False, reason)
                    except Exception:
                        pass

    def _cancel_running_handles_locked(self) -> None:
        for h in list(self._running_handles.values()):
            try:
                h.cancel()
            except Exception:
                pass
        self._running_handles.clear()

    def _record_task_context(
        self,
        capability: str,
        raw_data: dict[str, Any],
        *,
        ok: bool,
        summary: str,
        cid: str,
        scope: str,
        spec: CapabilitySpec,
    ) -> None:
        if not cid or scope == "attachment" or not isinstance(raw_data, dict):
            return
        fw = raw_data.get("focused_window") or raw_data.get("opened_window") or raw_data.get("observed_focused_window")
        target_info: dict[str, Any] = {}
        if isinstance(fw, dict):
            app_id = str(fw.get("app_id") or fw.get("wm_class") or "").strip()
            title = str(fw.get("title") or "").strip()
            if app_id:
                target_info["app_id"] = app_id
            if title:
                target_info["window_title"] = title
        for ak in ("target_app_id", "app_id", "app"):
            av = str(raw_data.get(ak) or "").strip()
            if av and "app_id" not in target_info:
                target_info["app_id"] = av
        if target_info:
            with self._lock:
                self._turn_active_target.update(target_info)
            try:
                self._agent.task_context.record_active_target(cid, target_info)
            except Exception:
                pass
        if capability in SCREEN_TOOL_CAPABILITIES or capability.startswith("clipboard."):
            return
        created_path = ""
        if ok and capability in (
            "office.export_pdf", "office.create_document", "office.create_spreadsheet", "office.create_presentation",
            "files.write_text", "files.patch_text", "files.export_to_user_folder", "web.download_file",
            "video.render_timeline", "video.render_motion_graphic", "video.tts_export", "video.record_screen",
            "convert.files", "documents.combine_pdf",
        ):
            for pk in ("pdf_path", "created_path", "absolute_path", "last_file", "path", "output_path", "destination", "file_path", "exported_path"):
                pv = str(raw_data.get(pk) or "").strip()
                if pv:
                    created_path = pv
                    break
        if created_path:
            try:
                self._agent.task_context.record_artifact(
                    cid,
                    path=created_path,
                    capability=capability,
                    summary=summary[:220],
                    project_dir=str(raw_data.get("project_dir") or ""),
                    manifest_path=str(raw_data.get("project_manifest") or raw_data.get("manifest_path") or ""),
                    timeline_path=str(raw_data.get("timeline_path") or ""),
                    editable_source=str(raw_data.get("editable_source") or ""),
                    previous_version=str(raw_data.get("preserved_previous_version") or raw_data.get("previous_version") or ""),
                    workspace_root=str(raw_data.get("workspace_root") or ""),
                )
            except Exception:
                pass
        if capability == "files.analyze_cleanup" and ok:
            try:
                cands = list(raw_data.get("candidate_paths") or [])
                if not cands:
                    cands = [
                        str(item.get("full_path") or item.get("path") or "")
                        for item in (raw_data.get("safe_to_trash_candidates") or [])
                        if isinstance(item, dict)
                    ]
                if cands:
                    self._agent.task_context.record_relevant_files(cid, cands)
            except Exception:
                pass
        if summary:
            try:
                self._agent.task_context.record_finding(
                    cid, capability=capability, summary_tr=summary[:280], verified=raw_data.get("verified") is True,
                )
            except Exception:
                pass
        is_action = (not spec.read_only) or capability in (
            "desktop.launch_app", "desktop.close_app", "desktop.focus_app", "desktop.open_path",
            "desktop.open_url", "desktop.click", "desktop.type_text", "desktop.press_key",
            "desktop.run_batch", "desktop.perform_action", "desktop.set_value",
            "media.generate_image", "media.generate_images_batch", "media.transfer_image",
            "files.write_text", "files.patch_text", "files.mkdir", "files.copy", "files.move",
            "files.trash", "files.trash_batch", "files.export_to_user_folder", "browser.click_element", "browser.fill_input", "browser.upload_file",
            "office.create_document", "office.export_pdf", "office.create_spreadsheet", "office.create_presentation",
        )
        if is_action and ok and raw_data.get("verified") is True:
            tgt = (
                created_path or str(raw_data.get("absolute_path") or raw_data.get("path") or "")
                or str(raw_data.get("target_app_id") or raw_data.get("app_id") or raw_data.get("url") or target_info.get("app_id") or "")
            )
            act_entry = {
                "capability": capability,
                "target": tgt[:120],
                "summary_tr": (summary or f"{capability} başarıyla yürütüldü.")[:240],
                "verified": True,
                "outcome": "completed",
            }
            with self._lock:
                if len(self._turn_verified_actions) < 20:
                    self._turn_verified_actions.append(act_entry)
            try:
                self._agent.task_context.record_verified_action(
                    cid,
                    capability=act_entry["capability"],
                    target=act_entry["target"],
                    summary_tr=act_entry["summary_tr"],
                    verified=act_entry["verified"],
                )
            except Exception:
                pass

    def _record_tool(self, rec: RuntimeToolRecord, *, conversation_id: str = "", turn_id: str = "") -> None:
        self._keep_record(rec, conversation_id, turn_id)
        self._tell_of(rec, turn_id)

    def _keep_record(self, rec: RuntimeToolRecord, conversation_id: str, turn_id: str) -> None:
        with self._lock:
            self._turn_records.append((conversation_id or self._conversation_id, turn_id or self._turn_id, rec))

    def _tell_of(self, rec: RuntimeToolRecord, turn_id: str = "") -> None:
        with self._lock:
            late = bool(turn_id) and turn_id != self._turn_id  # a tool that ends after its turn is no part of the next one
        if callable(self._on_tool_executed) and not late:
            try:
                self._on_tool_executed(rec)
            except Exception:
                pass

    def _log(self, category: str, message: str) -> None:
        if callable(self._on_operation_log):
            try:
                self._on_operation_log(category, message)
            except Exception:
                pass
