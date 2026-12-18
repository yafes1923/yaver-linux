"""Root vs Suggestion mode permission gate and digest-bound approval management."""
from __future__ import annotations

from dataclasses import dataclass
import re
import time
import uuid
from typing import Callable

from ..safety_constitution import inspect_plan_constitution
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
_ACTION_MESSAGE_RE = re.compile(r"(?i)\b(?:send\s+message|mesaj\s+g[öo]nder|send\s+email|e-?posta\s+g[öo]nder)\b")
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
    return False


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


ORDINARY_AUTHORIZED_DESKTOP_CAPABILITIES = frozenset({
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

_YAVER_OWNED_REVISABLE_CAPABILITIES = frozenset({
    "files.write_text",
    "files.patch_text",
    "files.revise_created_text",
    "files.copy",
    "files.move",
    "files.rename",
    "office.create_document",
    "office.export_pdf",
    "office.create_spreadsheet",
    "office.create_presentation",
    "archive.create",
    "video.tts_export",
    "video.render_motion_graphic",
    "video.render_timeline",
})

ORDINARY_REVERSIBLE_KDE_CAPABILITIES = frozenset({
    "kde.pin_app",
    "kde.unpin_app",
    "kde.reorder_pinned_apps",
    "kde.configure_panel",
    "kde.add_panel_widget",
    "kde.remove_panel_widget",
    "kde.add_desktop_widget",
    "kde.remove_desktop_widget",
    "kde.replace_widget",
    "kde.configure_widget",
    "kde.apply_appearance",
    "kde.apply_window_rule",
    "kde.set_animation_speed",
    "kde.manage_virtual_desktops",
    "kde.toggle_effect",
    "kde.set_window_behavior",
    "kde.set_show_desktop",
    "kde.undo_last_change",
    "desktop.close_opened_windows",
})

# Personal Yaver memory-note management capabilities (no OS, filesystem, or package mutations;
# guarded by MemoryService.enabled, credential(), injection scan, and single-note scope).
PERSONAL_MEMORY_CAPABILITIES = frozenset({
    "memory.save_note",
    "memory.update_note",
    "memory.delete_note",
    "yaver.update_setting",
})

LOW_RISK_ROOT_AUTONOMOUS_CAPABILITIES = frozenset({
    "memory.save_note",
    "memory.update_note",
    "memory.delete_note",
    "yaver.update_setting",
    "system.verify_gui_app",
    "desktop.launch_app",
    "desktop.focus_app",
    "desktop.close_app",
    "desktop.close_opened_windows",
    "desktop.restart_app",
    "desktop.open_path",
    "desktop.stop_generated_app",
    "desktop.open_url",
    "desktop.activate_window",
    "desktop.set_window_state",
    "desktop.move_window",
    "desktop.resize_window",
    "desktop.file_dialog_select",
    "desktop.hover",
    "desktop.perform_action",
    "desktop.set_value",
    "desktop.screen_share_stop",
    "files.mkdir",
    "files.write_text",
    "files.copy",
    "archive.create",
    "office.create_document",
    "office.export_pdf",
    "office.create_spreadsheet",
    "office.create_presentation",
    "web.download_file",
    "browser.navigate",
    "browser.tabs",
    "interaction.kcalc_compute",
    "interaction.dismiss_dialog",
    "interaction.set_text",
    "system.verify_python_script",
    "admin.power_profile",
    "packages.prepare_system_update",
    "packages.prepare_install",
    "packages.prepare_uninstall",
    "packages.prepare_app_update",
    "video.tts_export",
    "video.render_motion_graphic",
    "video.render_timeline",
    "media.generate_image",
    "media.generate_images_batch",
    "media.edit_image",
    "media.transfer_image",
    "automation.create_task",
    "automation.control_task",
})

# Capabilities that ALWAYS require explicit scoped user approval (and Polkit/Portal where applicable)
# regardless of mode or caller, because they are destructive, irreversible, sensitive, or critical.
MANDATORY_APPROVAL_CAPABILITIES = frozenset({
    "files.trash",
    "files.trash_batch",
    "files.move",
    "files.organize",
    "files.export_to_user_folder",
    "system.service_lifecycle",
    "admin.set_permissions",
    "desktop.screen_share_start",
})

# Routine reversible administration, safe cache cleanup, and scoped read-only privileged
# hardware/snapshot inspection capabilities that proceed directly to mandatory OS authorization
# (Polkit) in Root mode when scoped, non-critical, and explicitly requested by the user —
# while failing closed to explicit Yaver confirmation for critical, ambiguous, expanded-scope,
# or irreversible variants.
_ROUTINE_SCOPED_ROOT_CAPABILITIES = frozenset({
    "system.privileged_hardware_info",
    "packages.execute_cleanup",
    "packages.run_user_release",
    "packages.update_user_release",
    "system.service_lifecycle",
    "admin.manage_service",
    "admin.apply_dropin",
    "admin.set_sysctl",
    "admin.rollback",
})


def is_routine_direct_root_operation(
    capability: str,
    params: dict | None,
    *,
    admin_service=None,
) -> bool:
    """Return True ONLY for routine, scoped, reversible administration or safe cache cleanup
    that proceeds directly to mandatory OS Polkit authorization in Root mode.

    Fails closed (returns False -> requires explicit Yaver confirmation) for:
    - Irreversible cleanup (`trash`), package orphan removal (`orphans`), or `keep_versions < 2`.
    - Critical systemd units (`sshd`, `systemd-*`, `polkit`, `dbus`, `sddm`, `NetworkManager`, etc.)
      or disruptive unit actions (`disable`, `mask`, `enable`).
    - Invalid/blocked sysctl keys.
    - Unknown or critical rollback targets.
    """
    if capability not in _ROUTINE_SCOPED_ROOT_CAPABILITIES:
        return False
    p = params if isinstance(params, dict) else {}

    if capability == "system.privileged_hardware_info":
        target = str(p.get("target") or "").strip().lower()
        return target in ("ram_dmi", "smart_nvme", "snapper_snapshots")

    if capability == "packages.run_user_release":
        return bool(str(p.get("repo") or "").strip())

    if capability == "packages.update_user_release":
        return bool(p.get("check_only") is True and str(p.get("repo") or "").strip())

    if capability == "system.service_lifecycle":
        scope = str(p.get("scope") or "user").strip().lower()
        action = str(p.get("action") or "").strip().lower()
        unit = str(p.get("unit") or "").strip()
        if scope != "user" or action not in ("start", "stop", "restart", "reload"):
            return False
        from ..actions.admin_policy import is_critical_unit, validate_unit_name
        try:
            clean_unit = validate_unit_name(unit)
        except Exception:
            return False
        return not is_critical_unit(clean_unit)

    if capability == "packages.execute_cleanup":
        raw_targets = p.get("targets")
        if isinstance(raw_targets, str):
            targets = [raw_targets.strip().lower()]
        elif isinstance(raw_targets, (list, tuple)):
            targets = [str(t or "").strip().lower() for t in raw_targets if str(t or "").strip()]
        else:
            return False
        if not targets:
            return False
        # Only safe version-retaining cache cleanup bypasses redundant Yaver confirmation;
        # irreversible trash or package orphan removal ALWAYS preserves explicit confirmation.
        if not set(targets).issubset({"pacman_cache", "user_cache"}):
            return False
        try:
            keep = int(p.get("keep_versions", 2))
        except (TypeError, ValueError):
            return False
        return keep >= 2

    from ..actions.admin_policy import is_critical_unit, validate_sysctl_key, validate_unit_name

    if capability == "admin.manage_service":
        unit = str(p.get("unit") or "").strip()
        action = str(p.get("action") or "").strip().lower()
        if action not in ("start", "stop", "restart", "reload"):
            return False
        try:
            clean_unit = validate_unit_name(unit)
        except Exception:
            return False
        return not is_critical_unit(clean_unit)

    if capability == "admin.apply_dropin":
        kind = str(p.get("kind") or "").strip().lower()
        unit = str(p.get("unit") or "").strip()
        if kind in ("sysctl", "udev", "modprobe") and not unit:
            return True
        try:
            clean_unit = validate_unit_name(unit)
        except Exception:
            return False
        return not is_critical_unit(clean_unit)

    if capability == "admin.set_sysctl":
        key = str(p.get("key") or "").strip()
        try:
            validate_sysctl_key(key)
        except Exception:
            return False
        return True

    if capability == "admin.rollback":
        if is_low_risk_reversible_rollback(capability, p, admin_service=admin_service):
            return True
        if admin_service is None:
            return False
        op_id = str(p.get("op_id") or "").strip()
        inspector = getattr(admin_service, "inspect_rollback_target", None)
        if not op_id or not callable(inspector):
            return False
        try:
            info = inspector(op_id)
        except Exception:
            return False
        return bool(
            isinstance(info, dict)
            and info.get("found") is True
            and info.get("reversible") is True
            and info.get("critical") is not True
        )

    return False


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


_ROUTINE_BROWSER_CAPABILITIES = frozenset({
    "browser.click_element",
    "browser.fill_input",
})

_SENSITIVE_BROWSER_INTERACTION_RE = re.compile(
    r"(?i)(?:"
    r"\bsubmit\b|type=['\"]?submit|publish|yay[ıi]nla|yay[ıi]mla|konu\s*olu[sş]tur|post[-_ ]?thread|"
    r"g[öo]nder|payla[sş]|delete|\bsil\b|kald[ıi]r|remove|destroy|"
    r"\blogin\b|log[-_ ]?in|sign[-_ ]?in|sign[-_ ]?up|giri[sş]|kay[ıi]t|register|"
    r"password|parola|[sş]ifre|passphrase|otp|2fa|"
    r"checkout|payment|[öo]deme|sat[ıi]n|\bbuy\b|order|sipari[sş]|sepete\s*ekle|add[-_ ]?to[-_ ]?cart|confirm|onayla"
    r")"
)
_SENSITIVE_BROWSER_VALUE_RE = re.compile(
    r"(?i)(?:password|parola|[sş]ifre|passphrase|\botp\b|\b2fa\b|credit\s*card|kredi\s+kart[ıi]|\bcvv\b|\biban\b)"
)


_USER_BROWSER_UPLOAD_INTENT_RE = re.compile(
    r"(?i)\b(?:resim\w*|g[öo]rsel\w*|foto[gğ]raf\w*|dosya\w*|ek\w*)\s+.{0,48}?(?:y[üu]kle\w*|ekle\w*|upload)|"
    r"(?:y[üu]kle\w*|upload)\s+.{0,32}?(?:resim\w*|g[öo]rsel\w*|link\w*)"
)
_HARD_BLOCKED_BROWSER_CONTROL_RE = re.compile(
    r"(?i)(?:delete|\bsil\b|kald[ıi]r|remove|destroy|"
    r"\blogin\b|log[-_ ]?in|sign[-_ ]?in|sign[-_ ]?up|giri[sş]|kay[ıi]t|register|"
    r"password|parola|[sş]ifre|passphrase|otp|2fa|"
    r"checkout|payment|[öo]deme|sat[ıi]n|\bbuy\b|order|sipari[sş]|sepete\s*ekle|add[-_ ]?to[-_ ]?cart)"
)


def is_authorized_isolated_browser_upload_or_submit(capability: str, params: dict | None, user_query: str) -> bool:
    """Allow user-authorized image/file upload or upload-confirm clicks in Yaver's isolated browser
    when the user explicitly asked to upload images/files, while staying fail-closed on auth/payment/delete."""
    if capability not in ("browser.upload_file", "browser.click_element") or not isinstance(params, dict):
        return False
    q = str(user_query or "").strip()
    if not q or not _USER_BROWSER_UPLOAD_INTENT_RE.search(q):
        return False
    control_blob = " ".join(
        str(params.get(k) or "")
        for k in ("selector", "label", "option", "text")
    ).strip()
    if control_blob and _HARD_BLOCKED_BROWSER_CONTROL_RE.search(control_blob):
        return False
    return True


def is_routine_isolated_browser_interaction(capability: str, params: dict | None) -> bool:
    """Return True for safe, low-risk browsing interactions inside Yaver's ephemeral, cookie-less
    Playwright context (navigation links, search boxes, sort/filter controls, cookie dismiss, preview tabs).
    Fails closed (returns False -> requires explicit R2 approval) for any submit, publish, delete,
    login/auth, password, or financial/cart control selector, or secret/payment fill values."""
    if capability not in _ROUTINE_BROWSER_CAPABILITIES or not isinstance(params, dict):
        return False
    control_blob = " ".join(
        str(params.get(k) or "")
        for k in ("selector", "label", "option", "text")
    ).strip()
    value_blob = str(params.get("value") or "").strip()
    if not control_blob and not value_blob:
        return False
    if control_blob and _SENSITIVE_BROWSER_INTERACTION_RE.search(control_blob):
        return False
    if value_blob and _SENSITIVE_BROWSER_VALUE_RE.search(value_blob):
        return False
    return True


def are_all_write_targets_jarvis_owned(
    capability: str,
    params: dict | None,
    *,
    file_service=None,
    workspace_root: str = "",
    require_existing_target: bool = True,
) -> bool:
    """Host-side provenance verification: return True ONLY when every existing write target is
    a verified unmodified Yaver-owned artifact (matching device, inode, nlink==1, and SHA-256).
    When `require_existing_target=True` (default), at least one target must exist and be
    verified Yaver-owned so an unnormalized `overwrite=True` on a non-existing path still
    fails closed unless normalized first. NEVER trusts model claims."""
    if capability not in _YAVER_OWNED_REVISABLE_CAPABILITIES or file_service is None:
        return False
    if not hasattr(file_service, "is_jarvis_owned_artifact"):
        return False
    from pathlib import Path
    from ..safety_constitution import resolve_write_targets

    eff_root = workspace_root or str(getattr(file_service, "root", "") or "")
    targets, state = resolve_write_targets(capability, params, eff_root)
    if not targets or state in ("none", "unknown"):
        return False
    ws = Path(eff_root).expanduser().resolve() if eff_root else None
    existing_verified = 0
    for tgt in targets:
        if tgt.is_symlink():
            return False
        if tgt.exists():
            if not file_service.is_jarvis_owned_artifact(tgt, root_override=ws, require_unmodified=True):
                return False
            existing_verified += 1
    if require_existing_target and existing_verified == 0:
        return False
    return True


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


def is_reversible_task_scoped_r2(
    capability: str,
    params: dict | None,
    *,
    file_service=None,
    desktop_service=None,
    workspace_root: str = "",
) -> bool:
    """Host-trusted classifier for normal reversible R2 operations within a user-authorized Root task.

    Never relies on model declarations. Returns True ONLY for:
    - `files.export_to_user_folder` publishing a verified Yaver-created output to a non-existing
      Desktop/Documents path.
    - `files.move` moving a verified Yaver-owned artifact (or file inside a Yaver-created dir)
      to a non-existing target or another verified unmodified Yaver-owned artifact.
    - `files.trash` / `files.trash_batch` cleaning up exclusively verified unmodified Yaver-created
      regular files (never pre-existing user files or directories).
    """
    p = params if isinstance(params, dict) else {}
    if file_service is None or not hasattr(file_service, "is_jarvis_owned_artifact"):
        return False
    from pathlib import Path

    eff_root = workspace_root or str(getattr(file_service, "root", "") or "")
    ws = Path(eff_root).expanduser().resolve() if eff_root else None

    if capability == "files.export_to_user_folder":
        src_raw = str(p.get("source") or "").strip()
        dst_raw = str(p.get("destination") or "").strip()
        if not src_raw or not dst_raw:
            return False
        dst_p = Path(dst_raw).expanduser()
        if dst_p.exists() or dst_p.is_symlink():
            return False
        if file_service.is_jarvis_owned_artifact(src_raw, root_override=ws, require_unmodified=True):
            return True
        return False

    if capability == "files.move":
        src_raw = str(p.get("source") or "").strip()
        dst_raw = str(p.get("destination") or "").strip()
        if not src_raw or not dst_raw:
            return False
        src_owned = file_service.is_jarvis_owned_artifact(src_raw, root_override=ws, require_unmodified=True)
        if not src_owned:
            return False
        return are_all_write_targets_jarvis_owned(
            "files.move", p, file_service=file_service, workspace_root=eff_root, require_existing_target=False
        )

    if capability == "files.rename":
        src_raw = str(p.get("path") or p.get("source") or "").strip()
        if not src_raw:
            return False
        return bool(file_service.is_jarvis_owned_artifact(src_raw, root_override=ws, require_unmodified=True))

    if capability in ("files.trash", "files.trash_batch"):
        return are_all_trash_targets_jarvis_owned(capability, p, file_service=file_service, workspace_root=eff_root)

    return False


def should_bypass_redundant_root_approval(
    capability: str,
    params: dict,
    *,
    mode: Mode,
    verdict,
    spec,
    file_service=None,
    desktop_service=None,
    admin_service=None,
    conversation_id: str = "",
    workspace_root: str = "",
    allow_low_risk_root: bool = False,
    user_query: str = "",
    tainted_by_injection: bool = False,
    auth_engine=None,
    provider: str = "",
    desktop_control_active: bool = False,
) -> bool:
    """Shared risk-based authorization policy (Root Permission Architecture V2).

    Used identically across every chat provider and runtime (Codex, Antigravity ACP / MCP,
    OpenAI, PermissionGate). Risk, ownership, and explicit user authorization are determined
    strictly in trusted host code, never from model declarations.

    Security invariants preserved unconditionally:
    - Advice mode NEVER executes mutations.
    - Hard Safety Constitution denials (credentials, destructive OS commands, financial, paid API)
      and security-weakening/privacy/financial categories are NEVER bypassed.
    - AaOS-aligned taint gate: if external content in the current turn triggered prompt-injection
      detection (`tainted_by_injection=True`), automatic Root approval bypasses are revoked for
      the remainder of the turn so a human must explicitly approve state changes.
    - Unsolicited external social actions or actions contradicting user prohibitions ('yayınlama',
      'gönderme') NEVER bypass approval; explicitly user-instructed single-target social actions
      in Root mode honor the user's explicit instruction without redundant re-approval.
    - OS mandatory consent boundaries (Polkit, KDE Portal) are NEVER bypassed — redundant Yaver
      pre-approval cards in front of OS Polkit/Portal dialogs are removed for scoped Root tasks.
    """
    if mode is not Mode.ROOT or spec is None or getattr(verdict, "decision", "") == "deny":
        return False
    if tainted_by_injection:
        return False
    from .authorization import AuthorizationEngine, AuthorizationRequest
    if isinstance(auth_engine, AuthorizationEngine):
        dec = auth_engine.authorize(
            AuthorizationRequest(
                capability=capability,
                params=params if isinstance(params, dict) else {},
                mode=mode,
                spec=spec,
                origin=TrustBoundary.USER,
                conversation_id=conversation_id,
                provider=provider,
                workspace_root=workspace_root,
                user_query=user_query,
                allow_low_risk_root=bool(allow_low_risk_root),
                tainted_by_injection=bool(tainted_by_injection),
                file_service=file_service,
                desktop_service=desktop_service,
                admin_service=admin_service,
                desktop_control_active=bool(desktop_control_active),
                verdict=verdict,
            )
        )
        return bool(dec.outcome in ("allow", "allow_direct_root"))
    v_cat = getattr(verdict, "category", "")
    if v_cat in ("privacy_credentials", "financial_safety"):
        return False
    if v_cat == "external_interaction":
        return bool(
            allow_low_risk_root
            and user_explicitly_authorized_social_action(user_query, capability, params)
        )

    eff_root = workspace_root or str(getattr(file_service, "root", "") or "")

    # 0a. Verified reversible task-scoped R2 operations on Yaver-owned artifacts in Root mode
    if (
        allow_low_risk_root
        and spec.risk <= RiskLevel.MEDIUM
        and is_reversible_task_scoped_r2(
            capability,
            params,
            file_service=file_service,
            desktop_service=desktop_service,
            workspace_root=eff_root,
        )
    ):
        return True

    # 0a-portal. Root mode screen/desktop portal start proceeds directly to OS KDE Portal consent
    # (or reuses a saved KDE restore token / live session) without a redundant Yaver card.
    if (
        allow_low_risk_root
        and getattr(verdict, "decision", "") == "allow"
        and is_root_portal_direct_operation(
            capability, params, desktop_service=desktop_service, user_query=user_query
        )
    ):
        return True

    # 0a-user-release. Root mode explicit user-named user-space GitHub release install/build/update/remove
    # (100% isolated in ~/.local/opt/yaver-releases/, SHA-256 verified, offline bwrap build, Trash removal).
    if (
        allow_low_risk_root
        and getattr(verdict, "decision", "") == "allow"
        and user_explicitly_authorized_user_release(user_query, capability, params)
    ):
        return True

    # 0a-user-service. Scoped non-critical user systemd service lifecycle in Root mode
    if (
        capability == "system.service_lifecycle"
        and allow_low_risk_root
        and getattr(verdict, "decision", "") == "allow"
        and is_routine_direct_root_operation(capability, params, admin_service=admin_service)
    ):
        return True

    if capability in MANDATORY_APPROVAL_CAPABILITIES:
        return False

    # 0b. Routine scoped reversible administration and safe cache cleanup in Root mode:
    # proceed directly to mandatory OS Polkit authorization without a redundant Yaver confirmation card.
    # Critical units, irreversible cleanup (`trash`), orphan package removals, unknown rollbacks, and
    # permission changes fail closed and preserve explicit Yaver confirmation.
    if (
        allow_low_risk_root
        and getattr(verdict, "decision", "") == "allow"
        and is_routine_direct_root_operation(capability, params, admin_service=admin_service)
    ):
        return True

    # 1. Revising/overwriting/re-exporting/archiving a file created by Yaver itself (verified by
    # host inode + SHA-256 ledger or conversation ledger) NEVER needs redundant approval in Root mode.
    if capability in ("files.patch_text", "files.write_text", "files.revise_created_text"):
        raw_path = str((params or {}).get("path") or "").strip()
        if raw_path and file_service is not None and hasattr(file_service, "is_created_in_conversation"):
            from pathlib import Path
            ws = Path(eff_root).expanduser().resolve() if eff_root else None
            if file_service.is_created_in_conversation(raw_path, conversation_id, root_override=ws):
                return True
    if capability in _YAVER_OWNED_REVISABLE_CAPABILITIES and are_all_write_targets_jarvis_owned(
        capability,
        params,
        file_service=file_service,
        workspace_root=eff_root,
    ):
        return True

    # 2. Explicitly requested low-risk reversible operations in Root mode
    if allow_low_risk_root and spec.risk == RiskLevel.LOW:
        if capability in LOW_RISK_ROOT_AUTONOMOUS_CAPABILITIES and getattr(verdict, "decision", "") == "allow":
            return True

    # 3. Routine low-risk isolated browser navigation/search/filter clicks in Root mode
    # (ephemeral cookie-less Playwright context; sensitive/publish/auth/financial actions stay gated)
    if (
        allow_low_risk_root
        and getattr(verdict, "decision", "") == "allow"
        and is_routine_isolated_browser_interaction(capability, params)
    ):
        return True

    return False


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
    - Root mode (Mode.ROOT): R0 runs automatically; low-risk reversible R1 actions where every
      step has `requires_approval_in_root=False` run without redundant confirmation dialogs;
      ordinary desktop control ops when a live KDE portal control session is explicitly active
      and reversible KDE personalization ops run without redundant Yaver approval cards;
      R2/R3 and privileged/destructive/external/sensitive actions always require explicit user
      approval bound to the exact plan digest, mode, and TTL (120s).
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
        self._auth_engine = None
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

        # Permanent Safety Constitution runtime enforcement across every single & multi-step plan
        const_verdict = inspect_plan_constitution(plan, mode)
        if const_verdict.decision == "deny":
            return ApprovalDecision(
                allowed=False,
                requires_approval=False,
                reason_tr=const_verdict.reason_tr,
            )

        max_risk = RiskLevel.READ_ONLY
        any_mutation = False
        needs_root_approval = False
        desktop_auth_active = evaluate_auth_hook_fail_closed(self._desktop_control_authorized_fn)
        authorized_desktop = ORDINARY_AUTHORIZED_DESKTOP_CAPABILITIES
        if (mode is Mode.ROOT and desktop_auth_active
                and any(s.capability == "desktop.screen_share_start" for s in plan.steps)):
            backend = getattr(self._desktop_service, "desktop_backend", None)
            if evaluate_auth_hook_fail_closed(getattr(backend, "can_reuse_control_share", None)):
                authorized_desktop = authorized_desktop | {"desktop.screen_share_start"}
        step_summaries: list[str] = []
        plan_ws = str(getattr(plan, "workspace_root", "") or "") or str(getattr(self._file_service, "root", "") or "")
        from ..safety_constitution import assess_step_constitution

        for step in plan.steps:
            spec = self.registry.get(step.capability)
            if spec is None:
                return ApprovalDecision(
                    allowed=False,
                    requires_approval=False,
                    reason_tr=f"Kayıt dışı veya desteklenmeyen yetenek engellendi: {step.capability}",
                )
            step_verdict = assess_step_constitution(step.capability, step.params, mode=mode, workspace_root=plan_ws)
            effective_risk = spec.risk
            routine_direct_root = (
                mode is Mode.ROOT
                and step_verdict.decision == "allow"
                and is_routine_direct_root_operation(step.capability, step.params, admin_service=self._admin_service)
            )
            jarvis_owned_write = (
                mode is Mode.ROOT
                and step_verdict.category not in ("privacy_credentials", "financial_safety", "external_interaction")
                and step_verdict.decision != "deny"
                and are_all_write_targets_jarvis_owned(
                    step.capability, step.params, file_service=self._file_service, workspace_root=plan_ws
                )
            )
            reversible_task_r2 = (
                mode is Mode.ROOT
                and step_verdict.category not in ("privacy_credentials", "financial_safety", "external_interaction")
                and step_verdict.decision != "deny"
                and spec.risk <= RiskLevel.MEDIUM
                and is_reversible_task_scoped_r2(
                    step.capability,
                    step.params,
                    file_service=self._file_service,
                    desktop_service=self._desktop_service,
                    workspace_root=plan_ws,
                )
            )
            if routine_direct_root or jarvis_owned_write or reversible_task_r2:
                effective_risk = RiskLevel.LOW
            if effective_risk > max_risk:
                max_risk = effective_risk
            if not spec.read_only or effective_risk > RiskLevel.READ_ONLY:
                any_mutation = True
            ordinary_desktop_exempt = (
                mode is Mode.ROOT
                and desktop_auth_active
                and step.capability in authorized_desktop
                and step_verdict.decision == "allow"
            )
            ordinary_kde_exempt = (
                mode is Mode.ROOT
                and step.capability in ORDINARY_REVERSIBLE_KDE_CAPABILITIES
                and step_verdict.decision == "allow"
            )
            destructive_overwrite = (
                step.capability in _OVERWRITE_SENSITIVE_CAPABILITIES
                and bool((step.params or {}).get("overwrite", False))
                and not jarvis_owned_write
            )
            step_const_approval = (
                step_verdict.decision == "require_approval"
                and not jarvis_owned_write
                and not reversible_task_r2
            )
            if destructive_overwrite or step_const_approval:
                needs_root_approval = True
            elif (effective_risk >= RiskLevel.MEDIUM or (spec.requires_approval_in_root and not (routine_direct_root or jarvis_owned_write or reversible_task_r2))) and not (
                ordinary_desktop_exempt or ordinary_kde_exempt or routine_direct_root or jarvis_owned_write or reversible_task_r2
            ):
                needs_root_approval = True
            step_summaries.append(f"• {step.title_tr}")

        # Personal Yaver memory-note management (single-note save/update/delete; no OS mutation)
        if (
            const_verdict.decision == "allow"
            and plan.steps
            and all(s.capability in PERSONAL_MEMORY_CAPABILITIES for s in plan.steps)
        ):
            return ApprovalDecision(
                allowed=True,
                requires_approval=False,
                reason_tr="Kullanıcının kendi Yaver hafıza notu işlemi; işletim sistemi değişikliği yapmaz.",
            )

        # R0 read-only plans are allowed in both Suggestion and Root modes.
        if not any_mutation and max_risk == RiskLevel.READ_ONLY:
            return ApprovalDecision(
                allowed=True,
                requires_approval=False,
                reason_tr="Salt okunur güvenli işlem; sistem değişikliği yapmaz.",
            )

        # Suggestion mode never executes state-changing operations.
        if mode is Mode.ADVICE:
            preview = (
                "Sadece Öneri modundasın; durum değiştiren işlemler çalıştırılmaz.\n"
                "Root moduna geçersen şu adımlar uygulanabilir:\n"
                + "\n".join(step_summaries)
            )
            return ApprovalDecision(
                allowed=False,
                requires_approval=True,
                reason_tr="Sadece Öneri modunda durum değiştiren işlemler çalıştırılmaz.",
                suggestion_preview_tr=preview,
            )

        # Root mode: avoid redundant confirmation for low-risk non-destructive actions,
        # authorized ordinary desktop control ops, and reversible KDE personalization.
        if not needs_root_approval and (
            max_risk == RiskLevel.LOW
            or (
                const_verdict.decision == "allow"
                and all(
                    (self.registry.get(s.capability) and self.registry.get(s.capability).read_only)
                    or (desktop_auth_active and s.capability in authorized_desktop)
                    or s.capability in ORDINARY_REVERSIBLE_KDE_CAPABILITIES
                    for s in plan.steps
                )
            )
        ):
            return ApprovalDecision(
                allowed=True,
                requires_approval=False,
                reason_tr="Root modunda yetkili olağan masaüstü/kişiselleştirme işlemi; gereksiz tekrar onay olmadan yürütülebilir.",
            )

        detail_bits: list[str] = []
        if plan.affected_paths:
            detail_bits.append("Hedef: " + ", ".join(plan.affected_paths[:3]))
        else:
            # Name what the approval is for in plain words, so the user never has to open technical details.
            labels = (("repo", "Proje"), ("asset", "Dosya"), ("package", "Paket"), ("target", "Adres"), ("url", "Adres"))
            target_bits = []
            for s in plan.steps[:3]:
                for key, label in labels:
                    val = str((s.params or {}).get(key) or "").strip()
                    if val and len(val) <= 200:
                        target_bits.append(f"{label}: {val}")
            if target_bits:
                detail_bits.append(" · ".join(dict.fromkeys(target_bits)) + ".")
        if const_verdict.decision == "require_approval" and const_verdict.reason_tr:
            detail_bits.append(const_verdict.reason_tr)
        else:
            detail_bits.append(f"Risk düzeyi: {max_risk.label_tr}. Yalnızca açık onayınızla yürütülür.")
        return ApprovalDecision(
            allowed=True,
            requires_approval=True,
            reason_tr=(
                f"{plan.title_tr} — " + " ".join(detail_bits)
            ),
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
        record = ApprovalRecord(
            token=uuid.uuid4().hex,
            plan_id=plan.plan_id,
            digest=plan.digest,
            mode=mode.value,
            issued_at=now,
            expires_at=now + self.ttl_seconds,
            conversation_id=str(conversation_id or ""),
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
    ) -> ApprovalRecord:
        if not isinstance(token, str) or not token.strip():
            raise PolicyError("Bu plan için açık kullanıcı onayı gerekli.")
        record = self._approvals.pop(token, None)
        now = self.clock()
        if record is None:
            raise PolicyError("Onay kaydı bulunamadı veya daha önce kullanıldı; yeniden onay gerekli.")
        if record.plan_id != plan.plan_id or record.digest != plan.digest:
            raise PolicyError("İşlem planı veya parametreleri değişti; önceki onay geçersiz, yeniden onay gerekli.")
        if record.mode != mode.value or mode is Mode.ADVICE:
            raise PolicyError("Çalışma modu değişti; önceki onay geçersiz.")
        if now > record.expires_at or plan.is_expired(now):
            raise PolicyError("Onay süresi doldu; devam etmek için planı yeniden onayla.")
        if record.conversation_id and conversation_id and record.conversation_id != conversation_id:
            raise PolicyError("Farklı bir konuşmada verilen onay bu konuşmada yeniden kullanılamaz.")
        return record
