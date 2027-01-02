"""Root vs Suggestion mode permission gate and digest-bound approval management."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
import time
import uuid
from typing import Callable

from ..security import Mode, PolicyError
from .contracts import ExecutionPlan, RiskLevel, TrustBoundary
from .registry import CapabilityRegistry


def evaluate_auth_hook_fail_closed(hook: Callable[[], object] | None) -> bool:
    """Fail-closed authorization hook evaluator (adapted from OpenYaver orchestrator.py:151-184, Apache-2.0).

    ONLY a literal boolean `True` (`type(res) is bool and res is True`) authorizes.
    `None`, empty strings, non-bool truthy values (`1`, `"yes"`, `{"allowed": True}`),
    malformed responses, or raised exceptions ALWAYS fail closed (`False`).
    """
    if hook is None or not callable(hook):
        return False
    try:
        result = hook()
    except Exception:
        return False
    return type(result) is bool and result is True


@dataclass(frozen=True)
class ApprovalRecord:
    token: str
    plan_id: str
    digest: str
    mode: str
    issued_at: float
    expires_at: float
    conversation_id: str = ""
    turn_id: str = ""
    scope: str = ""
    action: str = ""
    target: str = ""
    params_digest: str = ""


def _plan_binding_fields(plan: ExecutionPlan) -> tuple[str, str, str, str]:
    """Compute canonical (action, params_digest, target, scope) binding for an ExecutionPlan."""
    steps = tuple(getattr(plan, "steps", ()) or ())
    action = ",".join(str(getattr(s, "capability", "") or "") for s in steps)
    params_payload = [
        {"capability": str(getattr(s, "capability", "") or ""), "params": dict(getattr(s, "params", {}) or {})}
        for s in steps
    ]
    params_digest = hashlib.sha256(
        json.dumps(params_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    target = json.dumps(
        {
            "paths": list(getattr(plan, "affected_paths", ()) or ()),
            "services": list(getattr(plan, "affected_services", ()) or ()),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    scope = str(getattr(plan, "workspace_root", "") or "")
    return action, params_digest, target, scope


@dataclass(frozen=True)
class ApprovalDecision:
    allowed: bool
    requires_approval: bool
    reason_tr: str
    suggestion_preview_tr: str = ""


class DenialSource:
    """Canonical rejection/denial origin taxonomy (Root Permission Architecture V2)."""
    YAVER_POLICY = "yaver_policy"
    OS_SECURITY = "os_security"
    PROVIDER = "provider"
    TOOL_LIMITATION = "tool_limitation"
    PLATFORM_RESTRICTION = "platform_restriction"
    USER_REJECTED = "user_rejected"

    LABELS_TR: dict[str, str] = {
        "yaver_policy": "Yaver politikası",
        "os_security": "İşletim sistemi izni",
        "provider": "Sağlayıcı",
        "tool_limitation": "Araç yetersizliği",
        "platform_restriction": "Platform kısıtlaması",
        "user_rejected": "Kullanıcı reddi",
    }


def format_denial_tr(source: str, detail: str) -> str:
    """Attach the real rejection origin in plain Turkish so the model never invents fake bans."""
    label = DenialSource.LABELS_TR.get(str(source or "").strip(), "Yaver politikası")
    body = str(detail or "").strip()
    prefix = f"[Yetki kaynağı: {label}]"
    if body.startswith(prefix):
        return body
    return f"{prefix} {body}" if body else prefix


def classify_error_denial_source(raw_error: str, error_category: str = "") -> str:
    """Classify a tool/runtime error into the real rejection origin."""
    low = str(raw_error or "").casefold()
    cat = str(error_category or "").strip().casefold()
    if any(k in low for k in ("polkit", "pkexec", "portal", "permissionerror", "eacces", "eperm", "yetkilendirme iptal")):
        return DenialSource.OS_SECURITY
    if any(k in low for k in ("captcha", "turnstile", "rate limit", "hız sınırı", "too many requests", "429", "giriş duvarı", "login required")):
        return DenialSource.PLATFORM_RESTRICTION
    if any(k in low for k in ("quota", "kota", "provider", "sağlayıcı", "model_quota", "oturum")):
        return DenialSource.PROVIDER
    if any(k in low for k in ("policyerror", "güvenlik anayasası", "yetki kapısı", "sadece öneri", "gizlilik kısıtı")):
        return DenialSource.YAVER_POLICY
    if cat in ("permission_denied",):
        return DenialSource.YAVER_POLICY
    if any(k in low for k in ("not found", "desteklenmiyor", "kayıtlı olmayan", "bulunamadı", "unavailable", "at-spi")):
        return DenialSource.TOOL_LIMITATION
    return DenialSource.TOOL_LIMITATION


_SOCIAL_DEDUP_GUARD_RE = re.compile(
    r"(?i)\b(?:m[üu]kerrer|tekrar|yeniden|[çc]ift|ikinci\s+kez|fazladan|"
    r"ayn[ıi]\s+ki[şs]iye(?:\s+tekrar)?|zaten\s+arkada[şs]\s+olan\w*|bekleyen\s+iste[gğ]i\s+olan\w*)"
    r"\s+(?:arkada[şs]l[ıi]k\s+)?(?:iste[gğ]i\w*\s+|istek\s+)?(?:g[öo]nderme|atma|yollama)\b"
)
_SOCIAL_PROHIBITION_RE = re.compile(
    r"(?i)\b(?:yay[ıi]nlama\w*|yay[ıi]mlama\w*|g[öo]nderme(?![n])|payla[sş]ma(?![n])|istek\s+(?:atma|g[öo]nderme)|"
    r"arkada[sş]l[ıi]k\s+iste[gğ]i\s+(?:atma|g[öo]nderme)|mesaj\s+(?:atma|g[öo]nderme)|"
    r"don'?t\s+(?:publish|post|send)|do\s+not\s+(?:publish|post|send))\b"
)
_SOCIAL_FRIEND_REQUEST_RE = re.compile(
    r"(?i)\b(?:arkada[sş]l[ıi]k\s+iste[gğ]i\w*\s+(?:g[öo]nder\w*|at\w*|yolla\w*)|arkada[sş]\s+(?:olarak\s+)?ekle\w*|"
    r"add\s+(?:as\s+)?friend|send\s+friend\s+(?:request|invite))\b"
)
_SOCIAL_MESSAGE_REQUEST_RE = re.compile(
    r"(?i)\b(?:mesaj\w*\s+(?:g[öo]nder\w*|yolla\w*|at\w*|yaz\s+ve\s+g[öo]nder\w*)|send\s+(?:a\s+)?message|dm\s+(?:at\w*|g[öo]nder\w*))\b"
)
_SOCIAL_FORUM_PUBLISH_RE = re.compile(
    r"(?i)\b(?:"
    r"foruma\s+(?:payla[sş]\w*|yay[ıi]nla\w*|yay[ıi]mla\w*|g[öo]nder\w*)|"
    r"forumda\w*\s+.{0,48}?(?:konu\w*\s+(?:a[çc]\w*|d[üu]zenle\w*|payla[sş]\w*|yay[ıi]nla\w*|g[üu]ncelle\w*)|payla[sş]\w*|yay[ıi]nla\w*)|"
    r"(?:bir\s+)?konu(?:su|yu)?(?:\s+daha)?\s+(?:a[çc]\w*|payla[sş]\w*|yay[ıi]nla\w*|d[üu]zenle\w*|g[üu]ncelle\w*)|"
    r"konuyu\s+(?:yay[ıi]nla\w*|yay[ıi]mla\w*|payla[sş]\w*|d[üu]zenle\w*|g[üu]ncelle\w*|a[çc]\w*)|"
    r"(?:bu\s+[sş]ekilde|[öo]yle|hemen|[sş]imdi)\s+(?:payla[sş]\w*|yay[ıi]nla\w*|g[öo]nder\w*)|"
    r"g[öo]nderiyi\s+(?:yay[ıi]nla\w*|yay[ıi]mla\w*|payla[sş]\w*)|"
    r"yorum\w*\s+(?:yay[ıi]nla\w*|g[öo]nder\w*|payla[sş]\w*)|"
    r"publish\s+(?:post|thread|topic)|post\s+(?:thread|topic)"
    r")\b"
)
_SOCIAL_NEVER_BYPASS_RE = re.compile(
    r"(?i)\b(?:delete\s+account|hesab[ıi]\s+sil|change\s+password|[sş]ifre\s+de[gğ]i[sş]tir)\b"
)
_ACTION_FRIEND_RE = re.compile(r"(?i)\b(?:add\s+(?:as\s+)?friend|send\s+friend|arkada[sş]\s+(?:olarak\s+)?ekle|arkada[sş]l[ıi]k\s+iste[gğ]i)\b")
_ACTION_MESSAGE_RE = re.compile(r"(?i)\b(?:send\s+message|mesaj\s+(?:g[öo]nder|at)|send\s+email|e-?posta\s+g[öo]nder)\b")
_ACTION_PUBLISH_RE = re.compile(
    r"(?i)\b(?:publish|yay[ıi]mla|yay[ıi]nla|payla[sş]\w*|post\s+(?:comment|thread|topic)|"
    r"konu\s*a[çc]|konuyu\s*a[çc]|konu\s*olu[sş]tur|yorum\s+g[öo]nder|kaydet|save|tweet)\b"
)


def _flatten_param_text(value) -> list[str]:
    parts: list[str] = []
    if isinstance(value, (str, int, float)):
        parts.append(str(value))
    elif isinstance(value, dict):
        for v in value.values():
            parts.extend(_flatten_param_text(v))
    elif isinstance(value, (list, tuple)):
        for item in value:
            parts.extend(_flatten_param_text(item))
    return parts


def user_explicitly_authorized_social_action(user_query: str, capability: str, params: dict | None) -> bool:
    """Trusted host-side check: in Root mode, accept the user's OWN explicit single-target social
    instruction (friend request, message, forum post) without redundant re-approval — while NEVER
    bypassing prohibitions ('yayınlama'/'gönderme'), account deletion/password changes, or unsolicited actions.
    Deduplication guards like 'mükerrer gönderme' do not contradict an explicit send authorization."""
    q = str(user_query or "").strip()
    if not q:
        return False
    # Strip deduplication-only negative clauses ('mükerrer gönderme', 'tekrar gönderme') before blanket check
    q_for_prohib = _SOCIAL_DEDUP_GUARD_RE.sub(" ", q)
    if _SOCIAL_PROHIBITION_RE.search(q_for_prohib):
        return False
    p = params if isinstance(params, dict) else {}
    blob = " ".join(_flatten_param_text(p))
    if not blob or _SOCIAL_NEVER_BYPASS_RE.search(blob):
        return False
    if _ACTION_FRIEND_RE.search(blob):
        return bool(_SOCIAL_FRIEND_REQUEST_RE.search(q))
    if _ACTION_MESSAGE_RE.search(blob):
        return bool(_SOCIAL_MESSAGE_REQUEST_RE.search(q))
    if _ACTION_PUBLISH_RE.search(blob):
        return bool(_SOCIAL_FORUM_PUBLISH_RE.search(q))
    from ..safety_constitution import names_dispatch
    if names_dispatch(p):
        # A bare "Gönder" names no kind of post: the user's own explicit send or publish request decides.
        return bool(_SOCIAL_MESSAGE_REQUEST_RE.search(q) or _SOCIAL_FORUM_PUBLISH_RE.search(q))
    return False


def is_publication(params: dict | None, user_query: str) -> bool:
    """The step publishes for others to read (a post, topic or comment), as opposed to a private message or friend request."""
    blob = " ".join(_flatten_param_text(params if isinstance(params, dict) else {}))
    if _ACTION_FRIEND_RE.search(blob) or _ACTION_MESSAGE_RE.search(blob):
        return False
    return bool(_ACTION_PUBLISH_RE.search(blob) or not _SOCIAL_MESSAGE_REQUEST_RE.search(str(user_query or "")))


_USER_RELEASE_CAPABILITIES = frozenset({
    "packages.install_user_release",
    "packages.build_user_release_from_source",
    "packages.update_user_release",
    "packages.remove_user_release",
})
_USER_RELEASE_INSTALL_RE = re.compile(r"(?i)\b(?:kur\w*|y[üu]kle\w*|derle\w*|install\w*|build\w*)\b")
def _tr_negative_imperative(stems: str, english: str) -> re.Pattern[str]:
    # Turkish negative imperative only: "kurma", "kurmayın(ız)", "kurmasın". A bare "-ma/-me" form counts only at the
    # end of a clause, because "güncelleme", "derleme", "yükleme" are also nouns ("güncelleme var mı") and
    # "kurmanı istiyorum" / "kurmadan önce" are positive requests.
    return re.compile(rf"(?i)\b(?:{stems})m[ae](?:(?:y[ıi]n(?:[ıi]z)?|s[ıi]n)\b|(?=\s*(?:[.!,;:]|$)))|\b(?:{english})\b")


_USER_RELEASE_INSTALL_NEG_RE = _tr_negative_imperative("kur|y[üu]kle|derle", r"do\s+not\s+(?:install|build)|don't\s+(?:install|build)")
_USER_RELEASE_UPDATE_RE = re.compile(r"(?i)\b(?:g[üu]ncelle\w*|update\w*)\b")
_USER_RELEASE_UPDATE_NEG_RE = _tr_negative_imperative("g[üu]ncelle", r"do\s+not\s+update|don't\s+update")
_USER_RELEASE_REMOVE_RE = re.compile(r"(?i)\b(?:kald[ıi]r\w*|sil\w*|temizle\w*|remove\w*|uninstall\w*)\b")
_USER_RELEASE_REMOVE_NEG_RE = _tr_negative_imperative("kald[ıi]r|sil", r"do\s+not\s+(?:remove|uninstall)|don't\s+(?:remove|uninstall)")


def user_explicitly_authorized_user_release(
    user_query: str,
    capability: str,
    params: dict | None,
) -> bool:
    """Host-trusted check for explicit user-space GitHub release install/build/update/remove in Root mode.

    Applies ONLY to isolated, reversible user-space release tools (`~/.local/opt/yaver-releases/`,
    SHA-256 verified, offline Bubblewrap source build, Trash-based removal). Never applies to
    system pacman/Polkit/AUR package mutations. Fails closed unless the user's own query names
    the exact target repo and explicitly requests the action without negation.
    """
    if capability not in _USER_RELEASE_CAPABILITIES or not isinstance(params, dict):
        return False
    q = str(user_query or "").strip()
    repo = str(params.get("repo") or "").strip()
    if not q or "/" not in repo:
        return False
    owner, name = repo.split("/", 1)
    name_clean = name.strip()
    if len(owner.strip()) < 1 or len(name_clean) < 2:
        return False
    def _norm_release_token(text: str) -> str:
        t = str(text or "").replace("İ", "i").replace("I", "i").casefold()
        t = re.sub(r"[-_./]+", " ", t)
        return re.sub(r"\s+", " ", t).strip()

    q_low = q.replace("İ", "i").replace("I", "i").casefold()
    q_norm = _norm_release_token(q)
    repo_low = repo.casefold()
    name_low = name_clean.casefold()
    name_norm = _norm_release_token(name_clean)
    repo_norm = _norm_release_token(repo)
    if (
        repo_low not in q_low
        and name_low not in q_low
        and (not name_norm or name_norm not in q_norm)
        and (not repo_norm or repo_norm not in q_norm)
    ):
        return False
    if capability in ("packages.install_user_release", "packages.build_user_release_from_source"):
        return bool(_USER_RELEASE_INSTALL_RE.search(q) and not _USER_RELEASE_INSTALL_NEG_RE.search(q))
    if capability == "packages.update_user_release":
        return bool(params.get("check_only") is True or (_USER_RELEASE_UPDATE_RE.search(q) and not _USER_RELEASE_UPDATE_NEG_RE.search(q)))
    if capability == "packages.remove_user_release":
        return bool(_USER_RELEASE_REMOVE_RE.search(q) and not _USER_RELEASE_REMOVE_NEG_RE.search(q))
    return False


def is_root_portal_direct_operation(
    capability: str,
    params: dict | None,
    *,
    desktop_service=None,
    user_query: str = "",
) -> bool:
    """In Root mode, screen/desktop portal start proceeds directly to KDE's mandatory OS Portal
    consent (or reuses an existing saved restore token / active session) without a redundant Yaver
    approval card when requested within a live Root user turn."""
    if capability not in ("desktop.screen_share_start", "desktop.request_control_permission"):
        return False
    if desktop_service is not None:
        # Respect explicit user control revocation until user re-enables sharing.
        # portal_session lives on desktop_backend when caller passes DesktopControlService.
        portal = getattr(desktop_service, "portal_session", None)
        if portal is None:
            backend = getattr(desktop_service, "desktop_backend", None)
            portal = getattr(backend, "portal_session", None) if backend is not None else None
        if portal is not None and getattr(portal, "control_revoked", False):
            return False
        if portal is not None and getattr(portal, "active", False):
            return True
        if portal is not None and getattr(portal, "has_saved_restore_token", None):
            try:
                if portal.has_saved_restore_token(Mode.ROOT):
                    return True
            except Exception:
                pass
    # Explicit Root turn instruction -> let KDE's OS Portal dialog be the single consent boundary.
    return bool(str(user_query or "").strip())


# Physical or window input that "Kontrolü durdur" switches off for the rest of the task.
STOPPABLE_DESKTOP_CAPABILITIES = frozenset({
    "desktop.click",
    "desktop.scroll",
    "desktop.type_text",
    "desktop.paste_image",
    "desktop.press_key",
    "desktop.file_dialog_select",
    "desktop.drag",
    "desktop.run_batch",
    "desktop.activate_window",
    "desktop.focus_app",
    "desktop.move_window",
    "desktop.resize_window",
    "desktop.set_window_state",
    "desktop.restart_app",
    "desktop.launch_app",
    "desktop.close_app",
    "desktop.close_window",
    "desktop.open_url",
    "desktop.open_path",
    "desktop.stop_generated_app",
    "desktop.perform_action",
    "desktop.set_value",
    # Already-authorized control makes this a status read; otherwise OS Portal gates consent.
    "desktop.request_control_permission",
    "video.record_screen",
    "interaction.click_control",
    "interaction.click_ref",
    "interaction.dismiss_dialog",
    "interaction.portal_input",
})

_OVERWRITE_SENSITIVE_CAPABILITIES = frozenset({
    "files.write_text",
    "files.copy",
    "files.move",
    "office.create_document",
    "office.export_pdf",
    "office.create_spreadsheet",
    "office.create_presentation",
    "archive.create",
})

# Personal Yaver memory-note management capabilities (no OS, filesystem, or package mutations;
# guarded by MemoryService.enabled, credential(), injection scan, and single-note scope).
PERSONAL_MEMORY_CAPABILITIES = frozenset({
    "memory.save_note",
    "memory.update_note",
    "memory.delete_note",
    "yaver.update_setting",
})

def is_low_risk_reversible_rollback(capability: str, params: dict | None, admin_service=None) -> bool:
    """Return True ONLY when `admin.rollback` targets a verified low-risk reversible user op (e.g. power_profile)."""
    if capability != "admin.rollback" or admin_service is None:
        return False
    op_id = str((params or {}).get("op_id") or "").strip()
    if not op_id:
        return False
    inspector = getattr(admin_service, "inspect_rollback_target", None)
    if not callable(inspector):
        return False
    try:
        info = inspector(op_id)
    except Exception:
        return False
    return bool(
        isinstance(info, dict)
        and info.get("found") is True
        and info.get("low_risk_reversible") is True
        and info.get("privileged") is False
        and info.get("risk") == RiskLevel.LOW
    )


def are_all_trash_targets_jarvis_owned(
    capability: str,
    params: dict | None,
    *,
    file_service=None,
    workspace_root: str = "",
) -> bool:
    """Return True ONLY when a trash call targets exclusively verified unmodified Yaver-created
    regular files (never pre-existing user files or directories that could hold user files)."""
    if capability not in ("files.trash", "files.trash_batch") or file_service is None:
        return False
    if not hasattr(file_service, "is_jarvis_owned_artifact"):
        return False
    p = params if isinstance(params, dict) else {}
    raw_paths: list[str] = []
    if capability == "files.trash":
        val = str(p.get("path") or "").strip()
        if val:
            raw_paths.append(val)
    else:
        vals = p.get("paths")
        if isinstance(vals, (list, tuple)):
            raw_paths = [str(v or "").strip() for v in vals if str(v or "").strip()]
    if not raw_paths:
        return False
    from pathlib import Path

    eff_root = workspace_root or str(getattr(file_service, "root", "") or "")
    ws = Path(eff_root).expanduser().resolve() if eff_root else None
    for raw in raw_paths:
        try:
            resolved = file_service.resolve_safe_path(raw, must_exist=True, allow_dir=False, root_override=ws)
        except Exception:
            return False
        if not file_service.is_jarvis_owned_artifact(resolved, root_override=ws, require_unmodified=True):
            return False
    return True


_AFFECTED_PATH_KEYS = ("path", "source", "destination", "target", "directory")
_AFFECTED_PATH_LIST_KEYS = ("paths", "sources")


def collect_affected_paths(params: dict) -> list[str]:
    """Paths a tool call touches, for approval previews ("Hedef: ..."). Display-only: the
    gate and constitution read the validated params themselves."""
    out: list[str] = []
    if not isinstance(params, dict):
        return out
    for key in _AFFECTED_PATH_KEYS:
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            out.append(val.strip())
    for key in _AFFECTED_PATH_LIST_KEYS:
        val = params.get(key)
        if isinstance(val, (list, tuple)):
            out.extend(str(v).strip() for v in val if isinstance(v, str) and v.strip())
    return out


def policy_file_root(workspace_root: str, agent=None) -> str:
    """The directory relative tool paths resolve against: the active workspace, otherwise the
    file service root (the home directory in a normal chat)."""
    if workspace_root:
        return str(workspace_root)
    root = getattr(getattr(agent, "files", None), "root", None)
    return str(root) if root else ""


def normalize_nonexisting_overwrite(capability: str, params: dict, workspace_root: str) -> dict:
    """Clear a defensive `overwrite=True` flag when every output the call would write is a new,
    non-existing file (resolved like the file service: `~`, workspace or home root). Existing
    targets keep the flag, so replacing data still needs approval; a file appearing between this
    check and execution makes the tool fail closed (it refuses to replace without the flag)."""
    if (
        capability not in _OVERWRITE_SENSITIVE_CAPABILITIES
        or not isinstance(params, dict)
        or not bool(params.get("overwrite"))
    ):
        return params
    from ..safety_constitution import resolve_write_targets
    _targets, state = resolve_write_targets(capability, params, workspace_root)
    from pathlib import Path as _P
    _root = (_P(workspace_root).expanduser() if workspace_root else _P.home()).resolve()
    # Fail closed: a target that escapes the root (../) keeps its overwrite flag and protection.
    if state == "new" and all(t.resolve().is_relative_to(_root) for t in _targets):
        updated = dict(params)
        updated["overwrite"] = False
        return updated
    return params


class PermissionGate:
    """Enforces Root vs Suggestion mode, digest-bound single-use approvals, and trust boundaries.

    Security invariants:
    - Suggestion mode (Mode.ADVICE) is default: R0 read-only allowed; any state-changing
      operation (R1+) is blocked from execution and returns a clear Turkish explanation of what
      would happen in Root mode.
    - Root mode (Mode.ROOT): the step runs unless `boundaries.find_boundary` names a reason to ask; an approval
      is bound to the exact plan digest, mode, and TTL (120s).
    - External/untrusted origins (web, document, terminal output, MCP responses, screen/DOM,
      model output) can NEVER grant permissions or approve plans.
    - Any change in plan steps, parameters, target, or mode produces a new digest and
      immediately invalidates prior approvals.
    """

    def __init__(
        self,
        registry: CapabilityRegistry,
        *,
        clock: Callable[[], float] = time.monotonic,
        ttl_seconds: float = 120.0,
        desktop_control_authorized_fn: Callable[[], bool] | None = None,
        admin_service=None,
        file_service=None,
        desktop_service=None,
    ) -> None:
        self.registry = registry
        self.clock = clock
        self.ttl_seconds = ttl_seconds
        self._desktop_control_authorized_fn = desktop_control_authorized_fn
        self._admin_service = admin_service
        self._file_service = file_service
        self._desktop_service = desktop_service
        self.conversation_id_getter: Callable[[], str] = lambda: ""
        self.turn_id_getter: Callable[[], str] = lambda: ""
        self.auth_engine = None
        self.target_reader = None
        self._approvals: dict[str, ApprovalRecord] = {}

    def clear(self) -> None:
        self._approvals.clear()

    def evaluate(self, plan: ExecutionPlan, mode: Mode) -> ApprovalDecision:
        if not isinstance(mode, Mode):
            raise PolicyError("Geçersiz çalışma modu.")
        if not plan.origin.is_trusted_authorization_source:
            return ApprovalDecision(
                allowed=False,
                requires_approval=False,
                reason_tr=(
                    "Dış veya güvenilmeyen içerik (web sayfası, belge, terminal çıktısı, MCP yanıtı "
                    "veya ekran metni) işlem yetkisi veremez; istek reddedildi."
                ),
            )
        if plan.mode != mode.value:
            return ApprovalDecision(
                allowed=False,
                requires_approval=True,
                reason_tr="Çalışma modu plan oluşturulduktan sonra değişti; yeni plan gerekli.",
            )
        if plan.is_expired(self.clock()):
            return ApprovalDecision(
                allowed=False,
                requires_approval=True,
                reason_tr="Planın geçerlilik süresi (120 sn) doldu; isteği yeniden oluştur.",
            )

        from ..safety_constitution import assess_step_constitution
        from .authorization import AuthorizationRequest, engine_for

        workspace = str(plan.workspace_root or "") or str(getattr(self._file_service, "root", "") or "")
        cards: list[str] = []
        for step in plan.steps:
            # The plan's own words are the instruction; what the owner forbade in the open conversation stands above them.
            stands, why = engine_for(self).owner_ban(step.capability, step.params, conversation_id=str(self.conversation_id_getter() or ""),
                                                     instruction=plan.objective, spec=self.registry.get(step.capability))
            if stands == "hard" and mode is not Mode.ADVICE:
                return ApprovalDecision(allowed=False, requires_approval=False, reason_tr=why)
            decision = engine_for(self).authorize(AuthorizationRequest(
                capability=step.capability, params=step.params, mode=mode, spec=self.registry.get(step.capability),
                source="user" if str(plan.objective or "").strip() else "unknown",
                workspace_root=workspace, user_query=plan.objective, file_service=self._file_service,
                desktop_service=self._desktop_service, admin_service=self._admin_service, provider="plan",
                target_reader=self.target_reader, conversation_id=plan.conversation_id,
                verdict=assess_step_constitution(step.capability, step.params, mode=mode, workspace_root=workspace),
            ))
            if decision.rule_id == "advice_mode_readonly":
                return ApprovalDecision(
                    allowed=False, requires_approval=True, reason_tr=decision.user_reason_tr,
                    suggestion_preview_tr=(
                        "Sadece Öneri modundasın; durum değiştiren işlemler çalıştırılmaz.\n"
                        "Root moduna geçersen şu adımlar uygulanabilir:\n" + "\n".join(f"• {s.title_tr}" for s in plan.steps)))
            if not decision.allowed:
                return ApprovalDecision(allowed=False, requires_approval=False, reason_tr=decision.user_reason_tr)
            if decision.requires_approval or stands:
                cards.append(decision.user_reason_tr if decision.requires_approval else why)
        if not cards:
            return ApprovalDecision(allowed=True, requires_approval=False, reason_tr="Talimatın kapsamındaki işlem.")
        details = ["Hedef: " + ", ".join(plan.affected_paths[:3])] if plan.affected_paths else []
        if not details:
            # Name what the approval is for in plain words, so the user never has to open technical details.
            labels = (("repo", "Proje"), ("asset", "Dosya"), ("package", "Paket"), ("target", "Adres"), ("url", "Adres"))
            bits = [f"{label}: {val}" for s in plan.steps[:3] for key, label in labels
                    if (val := str((s.params or {}).get(key) or "").strip()) and len(val) <= 200]
            details = [" · ".join(dict.fromkeys(bits)) + "."] if bits else []
        return ApprovalDecision(
            allowed=True, requires_approval=True,
            reason_tr=f"{plan.title_tr} — " + " ".join([*details, *dict.fromkeys(cards)]),
        )

    def revoke_plan(self, plan_id: str) -> None:
        self._approvals = {k: v for k, v in self._approvals.items() if v.plan_id != plan_id}

    def issue_approval(
        self,
        plan: ExecutionPlan,
        mode: Mode,
        *,
        origin: TrustBoundary = TrustBoundary.USER,
        conversation_id: str = "",
        turn_id: str = "",
        scope: str = "",
    ) -> ApprovalRecord:
        if not origin.is_trusted_authorization_source:
            raise PolicyError("Dış içerik veya model çıktısı kullanıcı onayı üretemez.")
        if mode is Mode.ADVICE:
            raise PolicyError("Sadece Öneri modunda yürütme onayı verilemez; önce Root moduna geç.")
        if plan.mode != mode.value:
            raise PolicyError("Plan oluşturulduğu mod ile mevcut mod uyuşmuyor; yeniden planla.")
        if plan.is_expired(self.clock()):
            raise PolicyError("Planın süresi doldu; güvenlik için isteği yeniden oluştur.")
        now = self.clock()
        eff_conv = str(conversation_id or self.conversation_id_getter() or "")
        eff_turn = str(turn_id or self.turn_id_getter() or "")
        action, params_digest, target, plan_scope = _plan_binding_fields(plan)
        eff_scope = str(scope or plan_scope)
        record = ApprovalRecord(
            token=uuid.uuid4().hex,
            plan_id=plan.plan_id,
            digest=plan.digest,
            mode=mode.value,
            issued_at=now,
            expires_at=now + self.ttl_seconds,
            conversation_id=eff_conv,
            turn_id=eff_turn,
            scope=eff_scope,
            action=action,
            target=target,
            params_digest=params_digest,
        )
        # Keep only one active approval per plan_id (and bounded total approvals)
        self._approvals = {
            k: v for k, v in list(self._approvals.items())[-16:]
            if v.expires_at >= now and v.plan_id != plan.plan_id
        }
        self._approvals[record.token] = record
        return record

    def consume_approval(
        self,
        token: str,
        plan: ExecutionPlan,
        mode: Mode,
        *,
        conversation_id: str = "",
        turn_id: str = "",
        scope: str = "",
    ) -> ApprovalRecord:
        if not isinstance(token, str) or not token.strip():
            raise PolicyError("Bu plan için açık kullanıcı onayı gerekli.")
        record = self._approvals.pop(token, None)
        now = self.clock()
        if record is None:
            raise PolicyError("Onay kaydı bulunamadı veya daha önce kullanıldı; yeniden onay gerekli.")
        if record.plan_id != plan.plan_id or record.digest != plan.digest:
            raise PolicyError("İşlem planı veya parametreleri değişti; önceki onay geçersiz, yeniden onay gerekli.")
        action, params_digest, target, plan_scope = _plan_binding_fields(plan)
        if (
            (record.action and record.action != action)
            or (record.params_digest and record.params_digest != params_digest)
            or (record.target and record.target != target)
        ):
            raise PolicyError("İşlem eylemi, parametreleri veya hedefi değişti; önceki onay geçersiz, yeniden onay gerekli.")
        eff_scope = str(scope or plan_scope)
        if (record.scope or eff_scope) and record.scope != eff_scope:
            raise PolicyError("İşlem kapsamı değişti veya genişletildi; önceki onay geçersiz, yeniden onay gerekli.")
        if record.mode != mode.value or mode is Mode.ADVICE:
            raise PolicyError("Çalışma modu değişti; önceki onay geçersiz.")
        if now > record.expires_at or plan.is_expired(now):
            raise PolicyError("Onay süresi doldu; devam etmek için planı yeniden onayla.")
        eff_conv = str(conversation_id or self.conversation_id_getter() or "")
        if record.conversation_id and record.conversation_id != eff_conv:
            raise PolicyError("Farklı bir konuşmada verilen onay bu konuşmada yeniden kullanılamaz.")
        eff_turn = str(turn_id or self.turn_id_getter() or "")
        if record.turn_id and record.turn_id != eff_turn:
            raise PolicyError("Farklı bir turda verilen onay sonraki turlarda yeniden kullanılamaz.")
        return record
