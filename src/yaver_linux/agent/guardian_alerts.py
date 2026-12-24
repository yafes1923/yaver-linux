"""Plain-Turkish 4-question Guardian alert formatter & scoped permission policy helpers.

Ensures:
- Default alert views never expose raw JSON, PID, UID, or long technical file paths.
- Every alert clearly answers: Ne oldu? Risk nedir? Guardian ne öneriyor? Hangi işleme izin veriyorsun?
- Generic interpreters (python, bash, sh, node, perl, ruby, ...) can NEVER receive blanket permanent trust.
- Buttons strictly match genuinely supported capabilities (no fake "Engelle" when blocking is unsupported).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time
from typing import Any, Callable

# Generic interpreters/shells that execute arbitrary user/attacker code: NEVER eligible for permanent blanket allow.
_GENERIC_INTERPRETER_RE = re.compile(
    r"^(?:python(?:\d+(?:\.\d+)*)?|pypy\d*|bash|sh|dash|zsh|fish|ksh|csh|tcsh|"
    r"node(?:js)?|deno|bun|perl\d*|ruby(?:\d+(?:\.\d+)*)?|php(?:\d+(?:\.\d+)*)?|"
    r"lua(?:\d+(?:\.\d+)*)?|awk|gawk|mawk|sed|env|xargs|busybox|java|javaw|pwsh|powershell)$",
    re.I,
)

_SCOPE_LABELS_TR: dict[str, str] = {
    "password_store": "Parola ve anahtar deposu",
    "browser_cookies": "Tarayıcı çerez ve giriş veritabanı",
    "browser_credentials": "Tarayıcı çerez ve giriş veritabanı",
    "system_secrets": "Kısıtlı sistem parola/yetki dosyaları",
    "persistence": "Başlangıç ve otomatik çalıştırma öğeleri",
    "downloads": "İndirilen dosyalar",
    "network": "Ağ bağlantıları ve açık portlar",
    "file_threat": "Dosya sistemi güvenliği",
}

_STORE_FRIENDLY_TR: dict[str, str] = {
    "kwallet": "KDE KWallet parola kasası",
    "keyrings": "Sistem anahtarlık deposu (keyrings)",
    "gnupg": "GnuPG şifreleme anahtarları",
    "ssh": "SSH kimlik anahtarları",
    "brave": "Brave tarayıcı çerez ve giriş veritabanı",
    "chrome": "Google Chrome çerez ve giriş veritabanı",
    "chromium": "Chromium çerez ve giriş veritabanı",
    "firefox": "Firefox çerez ve giriş veritabanı",
    "system": "Sistem kimlik ve yetki dosyaları",
}


def is_generic_interpreter(exe_path: str = "", app_name: str = "") -> bool:
    """Return True if the executable or process name is a general-purpose interpreter/shell."""
    for candidate in (Path(str(exe_path or "")).name, str(app_name or "").strip()):
        clean = candidate.replace(" (deleted)", "").strip()
        if clean and _GENERIC_INTERPRETER_RE.match(clean):
            return True
    return False


def friendly_scope_label(scope: str) -> str:
    return _SCOPE_LABELS_TR.get(str(scope or "").strip().casefold(), "İlgili güvenlik kapsamı")


def _friendly_app_name(exe: str, name: str, pkg: str) -> str:
    clean_name = str(name or "").strip()
    clean_exe = str(exe or "").replace(" (deleted)", "").strip()
    base = Path(clean_exe).name if clean_exe else clean_name
    if not base:
        return "kimliği belirlenemeyen bir program"
    if pkg and pkg not in ("?", "None"):
        return f"{base} ({pkg} paketi)"
    return base


def extract_issue_actor_and_scope(issue: dict[str, Any]) -> dict[str, Any]:
    """Extract normalized actor executable, app name, package, scope, target path, and live PID."""
    rid = str(issue.get("rule_id") or "")
    ev = issue.get("evidence") if isinstance(issue.get("evidence"), dict) else {}
    accessors = ev.get("accessors") if isinstance(ev.get("accessors"), list) else []
    actor = accessors[0] if (accessors and isinstance(accessors[0], dict)) else {}

    exe = str(actor.get("exe") or ev.get("exe") or "").strip()
    app_name = str(actor.get("name") or ev.get("process") or ev.get("name") or (Path(exe).name if exe else "")).strip()
    pkg = str(actor.get("package") or ev.get("package") or "").strip()
    pid_raw = actor.get("pid") if actor.get("pid") is not None else ev.get("pid")
    try:
        pid = int(pid_raw) if pid_raw is not None else 0
    except (TypeError, ValueError):
        pid = 0
    uid_raw = actor.get("uid") if actor.get("uid") is not None else ev.get("uid")
    try:
        uid = int(uid_raw) if uid_raw is not None else None
    except (TypeError, ValueError):
        uid = None

    cat = str(ev.get("category") or "").strip().casefold()
    store = str(ev.get("tag") or "").strip().casefold()
    if rid == "realtime_cookie_access" or cat in ("browser_cookies", "browser_credentials"):
        scope = "browser_cookies"
    elif rid == "realtime_password_access":
        scope = "system_secrets" if cat == "system_secrets" else "password_store"
    elif rid in ("persistence_changed", "realtime_persistence_event"):
        scope = "persistence"
    elif rid in ("new_listening_port", "realtime_suspicious_network"):
        scope = "network"
    elif rid.startswith("malware_") or rid in ("suspicious_desktop_launcher", "ransomware_note_detected"):
        scope = "downloads" if ev.get("context") == "downloads" else "file_threat"
    else:
        scope = cat or "file_threat"

    target_path = str(ev.get("path") or ev.get("target") or "").strip()
    if not target_path and ev.get("target_dir") and ev.get("target_name"):
        target_path = str(Path(str(ev["target_dir"])) / str(ev["target_name"]))
    if not target_path and rid == "persistence_changed":
        auto = ev.get("new_autostart") or []
        if auto:
            target_path = str(Path.home() / ".config" / "autostart" / str(auto[0]))

    return {
        "exe": exe,
        "exe_clean": exe[:-len(" (deleted)")] if exe.endswith(" (deleted)") else exe,
        "exe_deleted": exe.endswith(" (deleted)"),
        "app_name": app_name,
        "package": pkg if pkg not in ("?", "None") else "",
        "pid": pid,
        "uid": uid,
        "scope": scope,
        "store": store,
        "target_path": target_path,
        "target_name": str(ev.get("target_name") or (Path(target_path).name if target_path else "")),
        "generic_interpreter": is_generic_interpreter(exe, app_name),
    }


def _strip_technical_tokens(text: str) -> str:
    """Remove raw PID/UID/full-path clutter from plain-language summary text."""
    s = str(text or "").strip()
    s = re.sub(r"\s*\(PID\s+\d+[^)]*\)", "", s, flags=re.I)
    s = re.sub(r"\bPID\s*[:=]?\s*\d+\b", "", s, flags=re.I)
    s = re.sub(r"\bUID\s*[:=]?\s*\d+\b", "", s, flags=re.I)
    s = re.sub(r"\s{2,}", " ", s).strip(" ·—-")
    return s


def file_is_gone(path: str) -> bool:
    """The file is missing while its folder is still there (an unmounted drive proves nothing)."""
    p = Path(str(path or ""))
    try:
        return p.is_absolute() and p.parent.is_dir() and not os.path.lexists(p)
    except OSError:
        return False


_PROTECTED_DOTFILES = frozenset({
    ".bashrc", ".bash_profile", ".profile", ".zshrc", ".zprofile",
    ".bash_logout", ".xinitrc", ".xprofile",
    ".env", ".netrc", ".gitconfig", ".config/fish/config.fish", ".runtime",
})
_PROTECTED_ANYWHERE_NAMES = frozenset({
    ".env", ".netrc", ".gitconfig",
})
_PROTECTED_DOTDIRS = frozenset({
    ".ssh", ".gnupg", ".password-store", ".pki",
    ".local/share/kwalletd", ".local/share/keyrings", ".runtime",
})
_PROTECTED_YAVER_DB_NAMES = frozenset({
    "guardian.db", "guardian.db-wal", "guardian.db-shm",
    "yaver.db", "yaver.db-wal", "yaver.db-shm",
    "memory.db", "memory.db-wal", "memory.db-shm",
    "automation.db", "automation.db-wal", "automation.db-shm",
})
_QUARANTINE_MALWARE_RULES = frozenset({
    "suspicious_desktop_launcher",
    "ransomware_note_detected",
    "realtime_ransomware_behavior",
})
_QUARANTINE_PERSISTENCE_RULES = frozenset({
    "persistence_changed",
    "realtime_persistence_event",
})


def validate_quarantine_target(
    issue: dict[str, Any],
    target_path: str,
    *,
    uid: int | None = None,
    runtime_dir: Path | None = None,
    home_dir: Path | None = None,
) -> tuple[bool, str]:
    """Strict server-side quarantine policy gate shared by UI flags and `quarantine_issue_file()`."""
    rid = str(issue.get("rule_id") or "")
    if rid in ("realtime_password_access", "realtime_cookie_access", "arch_pkg_vulnerabilities"):
        return False, "Bu kural türündeki sistem veya kullanıcı verileri karantinaya alınamaz."

    is_persistence_rule = rid in _QUARANTINE_PERSISTENCE_RULES
    is_malware_candidate = bool(rid == "malware_eicar_test" or rid.startswith("malware_") or rid in _QUARANTINE_MALWARE_RULES)
    if is_malware_candidate:
        if rid != "malware_eicar_test" and not is_confirmed_threat(issue):
            return False, "Yalnızca doğrulanmış tehdit/zararlı dosyalar karantinaya alınabilir."
    elif not is_persistence_rule:
        return False, "Yalnızca doğrulanmış zararlı dosyalar veya başlangıç (autostart) kalıcılık öğeleri karantinaya alınabilir."

    tp = str(target_path or "").strip()
    if not tp:
        return False, "Karantinaya alınacak geçerli bir dosya yolu bulunamadı."
    p = Path(tp)
    try:
        st_l = os.lstat(p)
    except OSError:
        return False, "Dosya artık konumunda değil veya erişilemiyor."
    if stat.S_ISLNK(st_l.st_mode) or not stat.S_ISREG(st_l.st_mode):
        return False, "Sembolik bağlantılar veya klasörler karantinaya alınamaz; yalnız normal dosyalar kabul edilir."

    expected_uid = os.getuid() if uid is None else int(uid)
    if st_l.st_uid != expected_uid:
        return False, "Başka kullanıcıya veya sisteme ait dosyalar karantinaya alınamaz."

    try:
        home_real = (home_dir or Path.home()).resolve()
        tmp_real = Path("/tmp").resolve()
        p_real = p.resolve()
        p_real_str = str(p_real)
        home_str = str(home_real)
        tmp_str = str(tmp_real)
    except OSError:
        return False, "Hedef dosyanın gerçek konumu doğrulanamadı."

    in_home = p_real_str.startswith(home_str + os.sep)
    in_tmp = p_real_str.startswith(tmp_str + os.sep) or p_real_str.startswith("/tmp/")
    if not (in_home or in_tmp):
        return False, "Yalnızca kullanıcı ev dizini ($HOME) veya /tmp içindeki kendi dosyalarınız karantinaya alınabilir."

    if is_persistence_rule:
        try:
            autostart_real = (home_real / ".config" / "autostart").resolve()
            if not p_real_str.startswith(str(autostart_real) + os.sep):
                return False, "Kalıcılık karantinası yalnızca ~/.config/autostart içindeki dosyalarla sınırlıdır."
        except OSError:
            return False, "Başlangıç klasörü doğrulanamadı."

    # Hard-block protected dotfiles, secrets, fish config, .runtime and Yaver SQLite DBs anywhere
    if p_real.name in _PROTECTED_ANYWHERE_NAMES or p_real.name.casefold() in _PROTECTED_YAVER_DB_NAMES:
        return False, "Korumalı yapılandırma, kimlik veya Yaver veritabanı dosyaları karantinaya alınamaz."
    if ".runtime" in p_real.parts:
        return False, "Yaver çalışma dizini (.runtime) ve SQLite dosyaları karantinaya alınamaz."
    if runtime_dir is not None:
        try:
            rt_real = Path(runtime_dir).resolve()
            if p_real_str == str(rt_real) or p_real_str.startswith(str(rt_real) + os.sep):
                return False, "Yaver çalışma dizini (.runtime) içindeki dosyalar karantinaya alınamaz."
        except OSError:
            pass
    if in_home:
        rel = p_real.relative_to(home_real)
        rel_posix = rel.as_posix()
        if rel_posix in _PROTECTED_DOTFILES or (rel.name in _PROTECTED_DOTFILES and len(rel.parts) == 1):
            return False, "Korumalı kullanıcı kabuk veya kimlik yapılandırma dosyaları karantinaya alınamaz."
        if any(rel_posix == d or rel_posix.startswith(d + "/") for d in _PROTECTED_DOTDIRS):
            return False, "Korumalı gizlilik veya anahtar dizinlerindeki dosyalar karantinaya alınamaz."
        if rel_posix.endswith(".sqlite") or rel_posix.endswith(".sqlite3"):
            if ".runtime" in rel.parts or "yaver" in rel_posix.casefold():
                return False, "Yaver SQLite veritabanı dosyaları karantinaya alınamaz."
    return True, ""


def _can_quarantine_file(issue: dict[str, Any], info: dict[str, Any]) -> bool:
    ok, _reason = validate_quarantine_target(issue, str(info.get("target_path") or ""))
    return ok


def _can_block_issue(issue: dict[str, Any], info: dict[str, Any]) -> bool:
    """True ONLY when Guardian can genuinely perform a safe blocking action (no fake buttons!)."""
    rid = str(issue.get("rule_id") or "")
    # Read-only post-hoc fanotify access notifications CANNOT block retroactively -> NEVER show Engelle!
    if rid in ("realtime_password_access", "realtime_cookie_access"):
        return False
    # Live user-owned suspicious process -> can genuinely terminate/block
    if rid in ("realtime_suspicious_process", "realtime_suspicious_network", "realtime_ransomware_behavior"):
        pid = int(info.get("pid") or 0)
        if pid > 1 and pid != os.getpid() and os.path.exists(f"/proc/{pid}"):
            try:
                st = os.stat(f"/proc/{pid}")
                if st.st_uid == os.getuid():
                    return True
            except OSError:
                pass
        return False
    # User-owned autostart entry -> can genuinely disable/quarantine
    if rid in ("persistence_changed", "realtime_persistence_event"):
        tp = info.get("target_path") or ""
        if tp and tp.startswith(str(Path.home() / ".config" / "autostart")) and Path(tp).is_file():
            return True
    return False


_HOME_PATH_RE = re.compile(r"/home/[^/\s\"'<>]+")
_SECRET_KV_RE = re.compile(
    r"(?i)\b(token|password|parola|sifre|şifre|secret|api[_-]?key|auth[_-]?key|authorization|cookie|bearer)\b(\s*[:=]\s*)(\S+)"
)


def mask_user_paths(value: Any) -> Any:
    """Recursively replace `/home/<user>` with `~` and redact secret key=value tokens."""
    if isinstance(value, str):
        s = value
        home = os.path.expanduser("~")  # called hundreds of times per summary; Path.home() took a third of it
        if home and home in s:
            s = s.replace(home, "~")
        s = _HOME_PATH_RE.sub("~", s)
        s = _SECRET_KV_RE.sub(r"\1\2[MASKED]", s)
        return s
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            ks = str(k)
            if re.search(r"(?i)(token|password|parola|secret|api_?key|auth_?key|cookie_value|private_key)", ks):
                out[ks] = "[MASKED]"
            else:
                out[ks] = mask_user_paths(v)
        return out
    if isinstance(value, list):
        return [mask_user_paths(x) for x in value]
    if isinstance(value, tuple):
        return [mask_user_paths(x) for x in value]
    return value


def format_technical_details(issue: dict[str, Any], info: dict[str, Any]) -> str:
    """Build concise, structured technical breakdown for the expandable drawer (home paths masked)."""
    ev = mask_user_paths(issue.get("evidence") if isinstance(issue.get("evidence"), dict) else {})
    lines: list[str] = [
        f"Kural kimliği: {issue.get('rule_id') or '—'}",
        f"Olay anahtarı: {issue.get('key') or '—'}",
        f"Sınıflandırma: {('Ölçülen sağlık sorunu' if str(issue.get('domain') or '') == 'health' else confirmed_label_tr(str(issue.get('rule_id') or ''), 'security')) if is_confirmed_threat(issue) else 'Şüpheli / inceleme gerekir'} (güven: {issue.get('confidence') or 'orta'})",
    ]
    if info["app_name"]:
        lines.append(f"Uygulama / süreç: {info['app_name']}" + (f" (PID {info['pid']})" if info["pid"] else ""))
    if info["uid"] is not None:
        lines.append(f"Kullanıcı kimliği (UID): {info['uid']}")
    if info["exe"]:
        lines.append(f"Yürütülebilir dosya: {_display_path(info['exe'])}")
    if info["package"]:
        lines.append(f"Sistem paketi: {info['package']}")
    if info["target_path"]:
        lines.append(f"Hedef konum: {_display_path(info['target_path'])}")
    if ev.get("sha256"):
        lines.append(f"SHA-256: {ev['sha256']}")
    if ev.get("source"):
        lines.append(f"Algılama kaynağı: {ev['source']}")
    lines.append("")
    lines.append("Ham kanıt:")
    lines.append(json.dumps(ev, ensure_ascii=False, indent=2))
    return mask_user_paths("\n".join(lines))


# Rules whose finding_class "confirmed" only means the accessing/changing process was identified. That
# is proof of an event, not proof of malice, so these are never labelled "Doğrulanmış tehdit".
_ATTRIBUTION_ONLY_RULES = frozenset((
    "realtime_password_access", "realtime_cookie_access", "realtime_persistence_event",
    "realtime_suspicious_process", "persistence_changed",
    # A password typed wrong or a known program touching a sensitive file is a certain event too, and mostly the owner's own.
    "realtime_privilege_escalation", "realtime_sensitive_file_event",
))
_IN_ISDIR = 0x40000000
_INOTIFY_WRITE_BITS = 0x00000002 | 0x00000008 | 0x00000040 | 0x00000080 | 0x00000100 | 0x00000200 | 0x00000400


def confirmed_label_tr(rule_id: str, domain: str) -> str:
    """What a proven finding is called: a flaw in an installed package, a harmless test file, a threat, or a measured fault."""
    if rule_id == "malware_eicar_test":
        return "Zararsız test dosyası"
    if rule_id == "arch_pkg_vulnerabilities":
        return "Doğrulanmış açık"
    return "Doğrulanmış tehdit" if domain == "security" else "Doğrulanmış sorun"


def is_confirmed_threat(issue: dict[str, Any]) -> bool:
    """True only when the finding itself proves a threat (signature match, verified tamper, measured fault)."""
    if str(issue.get("finding_class") or "") != "confirmed":
        return False
    return str(issue.get("rule_id") or "") not in _ATTRIBUTION_ONLY_RULES


def _directory_listing_only(ev: dict[str, Any]) -> bool:
    try:
        mask = int(ev.get("event_mask") or 0)
    except (TypeError, ValueError):
        return False
    return bool(mask & _IN_ISDIR) and not (mask & _INOTIFY_WRITE_BITS)


def _display_path(path: str) -> str:
    """Path shown on alert cards: the home directory is written as ~ (no user name on screen captures)."""
    if not path:
        return ""
    return str(mask_user_paths(str(path)))


def _severity_tier_and_label(severity: str, *, confirmed: bool, unverified: bool = False, is_standby: bool = False) -> tuple[str, str]:
    sev = str(severity or "").strip().casefold()
    if unverified:
        return "unverified", "Doğrulanamadı — ek inceleme gerekiyor"
    if is_standby:
        return "attention", "Orta (yedek çekirdek; şu an aktif sistemde çalışmıyor)"
    if sev == "critical" and confirmed:
        return "critical", "Kritik — kısa sürede ilgilenmeniz önerilir"
    if sev in ("critical", "high"):
        return ("critical" if confirmed else "attention"), (
            "Yüksek önem — doğrulama ve çözüm önerilir" if confirmed else "Dikkat gerekli — şüpheli olay, inceleme önerilir"
        )
    if sev == "medium":
        return "attention", "Orta önem — fırsat bulduğunuzda gözden geçirin"
    if sev == "low":
        return "attention", "Düşük önem — bilgilendirme ve isteğe bağlı kontrol"
    if sev == "unknown":
        # Source gives no severity: never invent "high"/"critical"; it is still a real finding.
        return "attention", "Önem derecesi kaynakta belirtilmemiş — açık gerçek, takip edilmeli"
    return "clean", "Normal — şu an ek işlem gerekmiyor"


# ---- Bölüm 5: Definite Plain-Turkish Simple Card Data Model (8 Actions + Read-Only Removal Impact) ----

SIMPLE_CARD_ACTIONS: tuple[str, ...] = (
    "update_system",
    "wait_security_update",
    "consider_remove_package",
    "quarantine_malware",
    "restart_app",
    "reboot_system",
    "extra_investigation",
    "no_action_needed",
)

PRIMARY_ACTION_LABELS_TR: dict[str, str] = {
    "update_system": "Güncellemeyi önizle",
    "wait_security_update": "Güncellemeyi takip et",
    "consider_remove_package": "Paketi kaldırmayı değerlendir",
    "quarantine_malware": "Karantinaya al",
    "restart_app": "Uygulamayı yeniden başlat",
    "reboot_system": "Bilgisayarı yeniden başlat",
    "extra_investigation": "Ek inceleme yap",
    "no_action_needed": "İşlem gerekmiyor",
}

PRIMARY_ACTION_SEVEN_STATES: dict[str, str] = {
    "update": "Güncelle",
    "follow_fix": "Düzeltmeyi takip et",
    "wait_security_update": "Güncelleme bekle",
    "consider_remove_package": "Paketi kaldırmayı değerlendir",
    "restart": "Yeniden başlat",
    "quarantine": "Karantinaya al",
    "no_action": "İşlem gerekmiyor",
}

VERIFICATION_STATUS_LABELS_TR: dict[str, str] = {
    "verified_affected": "Doğrulanmış açık",
    "potential_match": "Olası eşleşme",
    "unaffected": "Etkilenmiyor",
    "fixed": "Düzeltildi",
    "unverified": "Doğrulanamadı",
}

SEVERITY_LABELS_TR: tuple[str, ...] = (
    "Kritik",
    "Yüksek",
    "İncelenmeli",
    "Düşük",
    "Doğrulanamadı",
    "Bilinen açık yok",
)


def resolve_verification_status(item: dict[str, Any]) -> tuple[str, str]:
    """Resolve one of the 5 explicit security verification statuses and its Turkish label."""
    if not isinstance(item, dict):
        return "unverified", VERIFICATION_STATUS_LABELS_TR["unverified"]
    explicit = str(item.get("verification_status") or "").strip().casefold()
    if explicit in VERIFICATION_STATUS_LABELS_TR:
        return explicit, VERIFICATION_STATUS_LABELS_TR[explicit]

    status = str(item.get("status") or item.get("applicability") or "").strip().casefold()
    source = str(item.get("source") or item.get("ecosystem") or "").strip().casefold()
    avg = str(item.get("avg") or "").strip().casefold()
    pkg = str(item.get("package") or item.get("name") or "").strip().casefold()

    if status in ("fixed", "resolved") or item.get("is_fixed") is True:
        return "fixed", VERIFICATION_STATUS_LABELS_TR["fixed"]
    if status in ("unaffected", "not_applicable", "audited", "clean", "data_only", "covered_by"):
        return "unaffected", VERIFICATION_STATUS_LABELS_TR["unaffected"]
    if status in ("unverified", "unknown", "advisories_only"):
        return "unverified", VERIFICATION_STATUS_LABELS_TR["unverified"]
    if (
        status in ("needs_review", "potential_match")
        or "debian" in source
        or "vekil" in source
        or "inceleme" in avg
        or (pkg == "brave-bin" and "osv" in source)
    ):
        return "potential_match", VERIFICATION_STATUS_LABELS_TR["potential_match"]
    if status in ("affected", "vulnerable", "verified_affected") or item.get("issues") or item.get("avg"):
        return "verified_affected", VERIFICATION_STATUS_LABELS_TR["verified_affected"]
    return "unverified", VERIFICATION_STATUS_LABELS_TR["unverified"]


def resolve_single_primary_action(
    recommended_action: str,
    *,
    is_standby: bool = False,
    upstream_fix_commit: str = "",
    follow_fix: bool = False,
) -> tuple[str, str]:
    """Map an internal recommended_action to the 7-state single primary action key & concise Turkish label."""
    act = str(recommended_action or "").strip().casefold()
    if act in ("update_system", "update"):
        return "update", PRIMARY_ACTION_SEVEN_STATES["update"]
    if act == "follow_fix":
        return "follow_fix", PRIMARY_ACTION_SEVEN_STATES["follow_fix"]
    if act == "wait_security_update":
        if not is_standby and (bool(upstream_fix_commit) or follow_fix):
            return "follow_fix", PRIMARY_ACTION_SEVEN_STATES["follow_fix"]
        return "wait_security_update", PRIMARY_ACTION_SEVEN_STATES["wait_security_update"]
    if act == "consider_remove_package":
        return "consider_remove_package", PRIMARY_ACTION_SEVEN_STATES["consider_remove_package"]
    if act in ("restart_app", "reboot_system", "restart"):
        return act if act in ("restart_app", "reboot_system") else "restart_app", PRIMARY_ACTION_SEVEN_STATES["restart"]
    if act in ("quarantine_malware", "quarantine"):
        return "quarantine", PRIMARY_ACTION_SEVEN_STATES["quarantine"]
    if act in ("no_action_needed", "no_action"):
        return "no_action", PRIMARY_ACTION_SEVEN_STATES["no_action"]
    return "extra_investigation", PRIMARY_ACTION_LABELS_TR["extra_investigation"]

_PKG_NAME_RE = re.compile(r"^[a-zA-Z0-9@._+][a-zA-Z0-9@._+-]{0,127}$")
_ESSENTIAL_SYSTEM_PACKAGES: frozenset[str] = frozenset({
    "base", "base-devel", "glibc", "gcc-libs", "lib32-glibc", "systemd", "systemd-libs",
    "systemd-sysvcompat", "bash", "coreutils", "pacman", "pacman-mirrorlist", "archlinux-keyring",
    "cachyos-keyring", "filesystem", "linux", "linux-lts", "linux-zen", "linux-hardened",
    "linux-cachyos", "linux-cachyos-lts", "linux-cachyos-bore", "linux-cachyos-eevdf",
    "linux-firmware", "mkinitcpio", "dracut", "grub", "limine", "openssl", "ca-certificates",
    "ca-certificates-mozilla", "dbus", "dbus-broker", "polkit", "sudo", "shadow", "util-linux",
    "iproute2", "networkmanager", "plasma-desktop", "plasma-workspace", "kwin", "wayland",
    "xorg-xwayland", "mesa", "python", "pipewire", "wireplumber", "sddm", "qt6-base", "pyside6",
    "gnupg", "openssh", "btrfs-progs", "snapper", "e2fsprogs", "cryptsetup", "lvm2", "kmod",
    "zlib", "zstd", "xz", "curl", "sqlite",
})
_PROTECTED_PACKAGE_PREFIXES: tuple[str, ...] = (
    "linux-", "systemd-", "glibc", "pacman", "cachyos-", "plasma-", "kwin",
    "mesa", "wayland", "xorg-", "pipewire", "wireplumber", "nvidia-", "amd-ucode",
    "intel-ucode", "qt6-", "kf6-",
)
_PROTECTED_PACKAGE_GROUPS: frozenset[str] = frozenset({
    "base", "base-devel", "plasma", "xorg", "cachyos", "kde-system", "kde-applications",
})
_REMOVAL_IMPACT_CACHE: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
_REMOVAL_IMPACT_TTL_S = 60.0


def _pacman_local_mtime_ns() -> int:
    try:
        return Path("/var/lib/pacman/local").stat().st_mtime_ns
    except OSError:
        return 0


def _parse_pacman_qi_fields(stdout: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    last_key = ""
    for line in str(stdout or "").splitlines():
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            last_key = k.strip().casefold()
            fields[last_key] = v.strip()
        elif last_key and line.startswith(" "):
            fields[last_key] = (fields.get(last_key, "") + " " + line.strip()).strip()
    return fields


def _split_pacman_list(raw: str) -> list[str]:
    clean = str(raw or "").strip()
    if not clean or clean.casefold() in ("none", "yok", "—"):
        return []
    return [tok.strip() for tok in clean.split() if tok.strip() and tok.strip().casefold() != "none"]


def inspect_package_removal_impact(
    pkg: str,
    *,
    run_fn: Callable[..., Any] | None = None,
    which_fn: Callable[[str], str | None] | None = None,
    running_kernel_pkg: str = "",
) -> dict[str, Any]:
    """Read-only `pacman -Qi` dependency & essential-system protection inspection before suggesting removal."""
    clean_pkg = str(pkg or "").strip()
    if not clean_pkg or not _PKG_NAME_RE.match(clean_pkg):
        return {
            "package": clean_pkg,
            "checked": False,
            "installed": False,
            "is_essential": False,
            "safe_to_consider_removal": False,
            "required_by": [],
            "optional_for": [],
            "install_reason": "unknown",
            "note_tr": "Geçerli bir sistem paketi adı doğrulanamadığı için kaldırma önerilmez.",
        }

    low = clean_pkg.casefold()
    is_essential = bool(
        low in _ESSENTIAL_SYSTEM_PACKAGES
        or any(low.startswith(pref) for pref in _PROTECTED_PACKAGE_PREFIXES)
        or (running_kernel_pkg and clean_pkg == running_kernel_pkg)
    )

    use_cache = (run_fn is None and which_fn is None)
    cache_key: tuple[str, int] | None = None
    if use_cache:
        cache_key = (clean_pkg, _pacman_local_mtime_ns())
        cached = _REMOVAL_IMPACT_CACHE.get(cache_key)
        if cached is not None and (time.monotonic() - cached[0]) < _REMOVAL_IMPACT_TTL_S:
            return dict(cached[1])

    if is_essential:
        res = {
            "package": clean_pkg,
            "checked": True,
            "installed": True,
            "is_essential": True,
            "safe_to_consider_removal": False,
            "required_by": [],
            "optional_for": [],
            "install_reason": "system",
            "note_tr": f"«{clean_pkg}» temel sistem, çekirdek veya masaüstü bileşenidir; kaldırılması sistem kararlılığını bozabileceğinden önerilmez.",
        }
        if cache_key is not None:
            _REMOVAL_IMPACT_CACHE[cache_key] = (time.monotonic(), dict(res))
        return res

    which = which_fn or shutil.which
    runner = run_fn or subprocess.run
    if not which("pacman"):
        return {
            "package": clean_pkg,
            "checked": False,
            "installed": False,
            "is_essential": False,
            "safe_to_consider_removal": False,
            "required_by": [],
            "optional_for": [],
            "install_reason": "unknown",
            "note_tr": "Sistem paket yöneticisi (`pacman`) bulunamadığı için bağımlılık etkisi doğrulanamadı; kaldırma önerilmez.",
        }

    try:
        env = {**os.environ, "LC_ALL": "C"}
        proc = runner(
            ["pacman", "-Qi", clean_pkg],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
            env=env,
        )
    except Exception:
        return {
            "package": clean_pkg,
            "checked": False,
            "installed": False,
            "is_essential": False,
            "safe_to_consider_removal": False,
            "required_by": [],
            "optional_for": [],
            "install_reason": "unknown",
            "note_tr": f"«{clean_pkg}» için salt-okunur bağımlılık sorgusu tamamlanamadı; kaldırma önerilmez.",
        }

    if getattr(proc, "returncode", 1) != 0 or not str(getattr(proc, "stdout", "") or "").strip():
        res = {
            "package": clean_pkg,
            "checked": True,
            "installed": False,
            "is_essential": False,
            "safe_to_consider_removal": False,
            "required_by": [],
            "optional_for": [],
            "install_reason": "unknown",
            "note_tr": f"«{clean_pkg}» sistem paket yöneticisinde kurulu görünmüyor; paket kaldırma önerilmez.",
        }
        if cache_key is not None:
            _REMOVAL_IMPACT_CACHE[cache_key] = (time.monotonic(), dict(res))
        return res

    fields = _parse_pacman_qi_fields(str(getattr(proc, "stdout", "") or ""))
    required_by = _split_pacman_list(fields.get("required by", ""))
    optional_for = _split_pacman_list(fields.get("optional for", ""))
    groups = _split_pacman_list(fields.get("groups", ""))
    reason_raw = fields.get("install reason", "").casefold()
    install_reason = (
        "explicit" if "explicit" in reason_raw
        else ("dependency" if "dependency" in reason_raw else "unknown")
    )
    in_protected_group = any(g.casefold() in _PROTECTED_PACKAGE_GROUPS for g in groups)

    if in_protected_group:
        res = {
            "package": clean_pkg,
            "checked": True,
            "installed": True,
            "is_essential": True,
            "safe_to_consider_removal": False,
            "required_by": required_by,
            "optional_for": optional_for,
            "install_reason": install_reason,
            "note_tr": f"«{clean_pkg}» korumalı sistem grubuna ({', '.join(groups[:3])}) ait; kaldırılması önerilmez.",
        }
    elif required_by:
        shown = ", ".join(required_by[:5]) + (f" (+{len(required_by) - 5})" if len(required_by) > 5 else "")
        res = {
            "package": clean_pkg,
            "checked": True,
            "installed": True,
            "is_essential": False,
            "safe_to_consider_removal": False,
            "required_by": required_by,
            "optional_for": optional_for,
            "install_reason": install_reason,
            "note_tr": f"«{clean_pkg}» şu paketler tarafından zorunlu bağımlılık olarak kullanılıyor: {shown}. Kaldırılması önerilmez.",
        }
    else:
        opt_note = (
            f" Yalnızca şu paketler için isteğe bağlı ek olarak kayıtlı: {', '.join(optional_for[:4])}."
            if optional_for else ""
        )
        res = {
            "package": clean_pkg,
            "checked": True,
            "installed": True,
            "is_essential": False,
            "safe_to_consider_removal": True,
            "required_by": [],
            "optional_for": optional_for,
            "install_reason": install_reason,
            "note_tr": (
                f"«{clean_pkg}» temel sistem paketi değil ve başka hiçbir paket tarafından zorunlu olarak istenmiyor.{opt_note} "
                "Kullanmıyorsan onaylı biçimde kaldırmayı değerlendirebilirsin."
            ),
        }

    if cache_key is not None:
        if len(_REMOVAL_IMPACT_CACHE) > 256:
            _REMOVAL_IMPACT_CACHE.clear()
        _REMOVAL_IMPACT_CACHE[cache_key] = (time.monotonic(), dict(res))
    return res


def _short_severity_label_and_tier(
    severity: str,
    *,
    confirmed: bool,
    unverified: bool = False,
    needs_review: bool = False,
    is_standby: bool = False,
    is_clean: bool = False,
    kev: bool = False,
) -> tuple[str, str]:
    """Return `(severity_tier, severity_label)` matching the 4-tier / 6-label contract."""
    if is_clean:
        return "clean", "Bilinen açık yok"
    if unverified:
        return "unverified", "Doğrulanamadı"
    if is_standby:
        return "attention", "İncelenmeli"
    if needs_review:
        return "attention", "İncelenmeli"
    if kev:
        return "critical", "Kritik"
    sev = str(severity or "").strip().casefold()
    if sev == "critical":
        return ("critical" if confirmed else "attention"), ("Kritik" if confirmed else "İncelenmeli")
    if sev == "high":
        return ("critical" if confirmed else "attention"), ("Yüksek" if confirmed else "İncelenmeli")
    if sev == "medium":
        return "attention", "İncelenmeli"
    if sev == "low":
        return "attention", "Düşük"
    return "attention", "İncelenmeli"


def build_vulnerability_simple_card(
    item: dict[str, Any],
    *,
    plain: dict[str, Any] | None = None,
    removal_impact: dict[str, Any] | None = None,
    check_removal_impact: bool = False,
    removal_impact_fn: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the strict plain-Turkish `simple_card` model dynamically for any package/vulnerability record."""
    pkg = str(item.get("package") or item.get("name") or "paket").strip()
    installed = str(item.get("installed") or item.get("version") or "").strip()
    fixed = str(item.get("fixed") or item.get("fixed_version") or "").strip()
    impact_scope = str(item.get("impact_scope") or "active_system").strip()
    is_standby = impact_scope == "standby_kernel" or (
        pkg.startswith("linux-") and item.get("is_running_kernel") is False
    )
    running_pkg = str(item.get("running_kernel_package") or "").strip()
    status = str(item.get("status") or item.get("applicability") or "affected").strip().casefold()
    v_status, v_label = resolve_verification_status(item)
    is_clean = status in ("audited", "clean", "not_applicable", "resolved", "unaffected", "fixed") or v_status in ("unaffected", "fixed")
    is_needs_review = status == "needs_review"
    is_unverified = status in ("unverified", "unknown") or v_status == "unverified"
    is_potential_match = v_status == "potential_match" and not is_clean and not is_unverified
    is_python = bool(
        item.get("managed_by") in ("pacman", "venv", "system")
        or item.get("origin") in ("system-site-packages", "venv")
        or str(item.get("source") or "").casefold() == "osv pypi"
    )
    managed_by = str(item.get("managed_by") or ("pacman" if not is_python else "venv")).strip()
    pacman_pkg = str(item.get("pacman_package") or (pkg if not is_python else "")).strip()
    upstream_commit = str(item.get("upstream_fix_commit") or "").strip()
    fix_avail_raw = item.get("fix_available")
    if fix_avail_raw is None:
        fix_available = bool(fixed and fixed.casefold() not in ("", "henüz yok", "yok", "unknown", "yeni sürüm", "belirsiz"))
    else:
        fix_available = bool(fix_avail_raw)
    kev = bool(item.get("actively_exploited"))
    raw_sev = str(item.get("severity") or "").strip().casefold()
    reboot_required = bool(item.get("reboot_required") or item.get("needs_reboot"))
    needs_app_restart = bool(item.get("needs_app_restart") or item.get("upgraded_while_running"))
    urgency_reason_tr = ""

    tech = dict((plain or {}).get("technical_details") or {})
    if not tech:
        issues = [str(x) for x in (item.get("issues") or item.get("unverified_open") or []) if str(x)]
        cve_aliases = [str(x) for x in (item.get("cve_aliases") or []) if str(x)]
        identifiers = list(dict.fromkeys([*issues, *cve_aliases]))[:12]
        if item.get("avg") and str(item["avg"]) not in identifiers:
            identifiers.insert(0, str(item["avg"]))
        tech = mask_user_paths({
            "package": pkg,
            "pacman_package": pacman_pkg,
            "managed_by": managed_by,
            "impact_scope": impact_scope,
            "is_running_kernel": item.get("is_running_kernel"),
            "running_kernel_package": running_pkg,
            "running_kernel_release": str(item.get("running_kernel_release") or ""),
            "identifiers": identifiers,
            "installed_version": installed,
            "fixed_version": fixed or ("henüz yok" if not fix_available else ""),
            "upstream_fix_commit": upstream_commit,
            "source_db": str(item.get("source") or ("OSV PyPI" if is_python else "Arch Security Tracker")),
            "verification_status": v_status,
            "verification_label_tr": v_label,
            "path_masked": _display_path(str(item.get("path_masked") or item.get("path") or "")),
        })

    card_key = f"{'python' if is_python else 'vuln'}:{pkg}"
    impact: dict[str, Any] | None = (
        dict(removal_impact) if isinstance(removal_impact, dict)
        else (dict(item["removal_impact"]) if isinstance(item.get("removal_impact"), dict) else None)
    )

    if reboot_required:
        tier, sev_label = "attention", "İncelenmeli"
        short_title = f"{pkg} — Yeniden başlatma gerekiyor"
        affects_tr = (
            "Yeni çekirdek veya kritik sistem bileşeni kuruldu ancak bilgisayarın hâlâ önceki sürümle çalışıyor."
        )
        action = "reboot_system"
        what_to_do = "Güncellemenin etkinleşmesi için uygun bir zamanda bilgisayarını yeniden başlat."
        urgency_reason_tr = "Düzeltme diskte kurulu; yeni sürümün etkinleşmesi için yalnızca uygun zamanda yeniden başlatma gerekir."
    elif needs_app_restart:
        tier, sev_label = "attention", "İncelenmeli"
        short_title = f"{pkg} — Uygulamayı yeniden başlat"
        affects_tr = (
            "Güncel sürüm diskte kurulu ancak uygulama eski sürümle çalışmaya devam ediyor."
        )
        action = "restart_app"
        what_to_do = "Açık pencerelerini kaydedip uygulamayı kapat ve yeniden aç."
        urgency_reason_tr = "Güncel sürüm kurulu olduğu için yeni bir yükleme gerekmez; uygulamayı kapatıp açmanız yeterlidir."
    elif is_clean:
        tier, sev_label = _short_severity_label_and_tier("", confirmed=True, is_clean=True)
        short_title = (
            f"{pkg} — Düzeltildi"
            if v_status == "fixed" else
            f"{pkg} — Bilinen açık bulunamadı"
        )
        affects_tr = (
            "Bu güvenlik açığı kurulu sürümde düzeltilmiş görünüyor; ek işlem gerekmiyor."
            if v_status == "fixed" else
            "Mevcut güvenlik kayıtlarında bu paket için bilinen bir açık bulunamadı. "
            "Bu sonuç yeni keşfedilmemiş risklerin olmadığı anlamına gelmez."
        )
        action = "no_action_needed"
        what_to_do = "Şu an ek bir işlem gerekmiyor; Muhafız yeni kayıt yayımlanırsa seni bilgilendirecek."
    elif is_unverified:
        tier, sev_label = _short_severity_label_and_tier("", confirmed=False, unverified=True)
        short_title = f"{pkg} — Doğrulanamayan paket"
        affects_tr = (
            "Bu paket otomatik güvenlik veritabanlarıyla tam eşleştirilemedi; güvenli ya da riskli olarak kesin sınıflandırılamaz."
        )
        action = "extra_investigation"
        what_to_do = "Üreticinin resmî sürüm notlarını kontrol et veya Yaver ile salt-okunur incele."
    elif is_needs_review:
        tier, sev_label = _short_severity_label_and_tier("", confirmed=False, needs_review=True)
        short_title = f"{pkg} — Güvenlik kaydı incelenmeli"
        affects_tr = (
            "Bu paket için güvenlik kaydı görünüyor ancak kurulu sürümün etkilenip etkilenmediği kaynak veride kesinleşmedi."
        )
        action = "extra_investigation"
        what_to_do = "Kayıtları Yaver ile salt-okunur incele; kesinleşmeden gereksiz işlem yapma."
        urgency_reason_tr = "Kayıt doğrudan kesin eşleşme değil, olası eşleşmedir; acil müdahale öncesi üretici sürüm notları doğrulanmalıdır."
    elif is_standby:
        tier, sev_label = _short_severity_label_and_tier(raw_sev, confirmed=False, is_standby=True)
        short_title = f"{pkg} — Yedek çekirdek açığı"
        active_hint = f" ({running_pkg})" if running_pkg else ""
        affects_tr = (
            f"Aktif çalışan çekirdeğin{active_hint} etkilenmiyor; kayıtlar yalnızca kurulu yedek çekirdek için geçerli."
        )
        urgency_reason_tr = (
            "Güvenlik açığı yüksek/kritik sınıfta yer alsa da bu çekirdek şu an aktif çalışmadığı için acil değildir; "
            "bir sonraki onaylı sistem güncellemesinde yükseltmeniz yeterlidir."
        )
        if fix_available:
            action = "update_system"
            what_to_do = "Acil değil; bir sonraki onaylı sistem güncellemesinde yedek çekirdeği yükseltebilirsin."
        else:
            action = "wait_security_update"
            what_to_do = "Acil değil; yedek çekirdek için düzeltme yayımlandığında Muhafız sana haber verecek."
    else:
        # Active legitimate package vulnerability (NEVER malware, NEVER quarantine_malware!)
        tier, sev_label = _short_severity_label_and_tier(
            raw_sev,
            confirmed=(not is_potential_match),
            kev=kev,
        )
        if is_python:
            short_title = f"{pkg} — Python güvenlik açığı"
        elif pkg.startswith("linux-"):
            short_title = f"{pkg} — Çekirdek güvenlik açığı"
        else:
            short_title = f"{pkg} — Paket güvenlik açığı"

        if is_potential_match:
            urgency_reason_tr = (
                "Bu kayıt doğrudan Arch/CachyOS sürüm eşleşmesi değil, Debian vekil veritabanından gelen olası eşleşmedir; "
                "acil müdahale öncesi üretici sürüm notlarını doğrulayın."
            )

        if fix_available:
            ver_bit = f" ({fixed})" if fixed and fixed.casefold() not in ("yeni sürüm", "henüz yok") else ""
            affects_tr = (
                f"Bu paket bilgisayarında kurulu ve etkilenen sürüm aralığında. "
                f"Doğrulanmış bir düzeltme sürümü{ver_bit} yayımlanmış."
                if not is_potential_match else
                f"Bu paket bilgisayarında kurulu ve vekil güvenlik kaydıyla olası eşleşme gösteriyor. "
                f"Kayıtta düzeltme sürümü{ver_bit} belirtilmiş."
            )
            action = "update_system"
            if managed_by == "venv":
                what_to_do = f"Sanal ortamdaki {pkg} paketini {fixed or 'güncel'} sürümüne yükselt."
            else:
                what_to_do = "Root modunda onaylı tam sistem güncellemesi önizlemesini açıp güncellemeyi uygula."
        else:
            if impact is None and check_removal_impact and managed_by == "pacman":
                target_pkg = pacman_pkg or pkg
                if target_pkg:
                    fn = removal_impact_fn or (lambda p: inspect_package_removal_impact(p, running_kernel_pkg=running_pkg))
                    impact = fn(target_pkg)

            upstream_hint = " Üst kaynakta geliştirme düzeltmesi görünse de henüz kararlı paket yayımlanmamış." if upstream_commit else ""
            affects_tr = (
                "Bu paket bilgisayarında kurulu. Güvenlik kaydı mevcut ancak henüz doğrulanmış bir düzeltme yayımlanmamış."
                + upstream_hint
            )
            if not urgency_reason_tr and (kev or raw_sev in ("critical", "high")):
                if upstream_commit:
                    urgency_reason_tr = (
                        "Açık yüksek/kritik önemde olsa da dağıtım paketinde henüz kararlı düzeltme yayımlanmadı; "
                        "üst kaynak düzeltmesi paketlenene kadar takip edilmelidir."
                    )
                elif isinstance(impact, dict) and impact.get("safe_to_consider_removal") is True:
                    urgency_reason_tr = (
                        "Açık yüksek/kritik önemde ve henüz düzeltme yayımlanmadı; paket zorunlu sistem bağımlılığı "
                        "olmadığı için kullanmıyorsanız kaldırmayı değerlendirebilirsiniz."
                    )
                else:
                    urgency_reason_tr = (
                        "Açık yüksek/kritik önemde olsa da henüz kararlı düzeltme sürümü yayımlanmadı; "
                        "kısmi güncelleme veya pip müdahalesi yerine dağıtım güncellemesi beklenmelidir."
                    )
            if isinstance(impact, dict) and impact.get("safe_to_consider_removal") is True:
                action = "consider_remove_package"
                what_to_do = (
                    "Bu paket başka bir sistem bileşeni tarafından zorunlu istenmiyor. "
                    "Kullanmıyorsan kaldırmayı değerlendirebilir veya düzeltme güncellemesini takip edebilirsin."
                )
            else:
                action = "wait_security_update"
                what_to_do = "Şimdilik güncellemeyi bekle. Muhafız düzeltme yayımlandığında sana haber verecek."

    primary_action_key, primary_action_short_tr = resolve_single_primary_action(
        action,
        is_standby=is_standby,
        upstream_fix_commit=upstream_commit,
        follow_fix=bool(not is_standby and not fix_available and (upstream_commit or item.get("follow_fix"))),
    )

    return mask_user_paths({
        "card_key": card_key,
        "short_title": short_title,
        "severity_label": sev_label,
        "severity_tier": tier,
        "verification_status": v_status,
        "verification_label_tr": v_label,
        "affects_summary_tr": affects_tr,
        "what_to_do_tr": what_to_do,
        "urgency_reason_tr": urgency_reason_tr,
        "recommended_action": action,
        "primary_action": primary_action_key,
        "primary_action_short_tr": primary_action_short_tr,
        "primary_action_label_tr": PRIMARY_ACTION_LABELS_TR[action],
        "removal_impact": impact,
        "technical_details": tech,
    })


def build_issue_simple_card(
    issue: dict[str, Any],
    *,
    enriched: dict[str, Any] | None = None,
    info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the strict plain-Turkish `simple_card` model dynamically for any Guardian runtime/security issue."""
    src = enriched if isinstance(enriched, dict) else issue
    actor_info = info if isinstance(info, dict) else extract_issue_actor_and_scope(issue)
    rid = str(src.get("rule_id") or "")
    domain = str(src.get("domain") or "health")
    status = str(src.get("status") or "active")
    sev = str(src.get("severity") or "medium").casefold()
    ev = src.get("evidence") if isinstance(src.get("evidence"), dict) else {}
    confirmed = is_confirmed_threat(src)
    can_quarantine = bool(src.get("can_quarantine"))
    tech = src.get("technical_details") if isinstance(src.get("technical_details"), dict) else {}
    card_key = str(src.get("key") or rid or "guardian_issue")

    is_malware_rule = bool(
        rid.startswith("malware_")
        or rid in ("suspicious_desktop_launcher", "ransomware_note_detected", "realtime_ransomware_behavior")
    )
    is_upgraded_running = bool(
        ev.get("upgraded_while_running")
        or rid in ("app_restart_required", "browser_upgraded_while_running")
        or (actor_info.get("exe_deleted") and actor_info.get("package") and not is_malware_rule and not confirmed)
    )
    is_reboot_needed = bool(
        ev.get("reboot_required")
        or rid in ("kernel_reboot_required", "system_reboot_required")
    )

    urgency_reason_tr = ""
    if status != "active":
        is_fp = bool(src.get("false_positive"))
        tier, sev_label = ("clean", "Bilinen açık yok") if (is_fp or status == "resolved") else ("attention", "İncelenmeli")
        short_title = _strip_technical_tokens(str(src.get("title_tr") or "Kapatılan kayıt"))[:64]
        affects_tr = (
            "Bu kayıt kapatıldı; mevcut incelemede aktif bir risk görünmüyor."
            if (is_fp or status == "resolved") else
            "Bu uyarı kullanıcı tarafından kapatıldı; sorunun giderildiği otomatik doğrulanmadı."
        )
        action = "no_action_needed"
        what_to_do = "Şu an ek bir işlem gerekmiyor."
    elif is_reboot_needed:
        tier, sev_label = "attention", "İncelenmeli"
        short_title = "Sistem yeniden başlatma gerekiyor"
        affects_tr = "Yeni çekirdek veya kritik sistem bileşeni kuruldu; sistem hâlâ önceki sürümle çalışıyor."
        action = "reboot_system"
        what_to_do = "Güncellemenin etkinleşmesi için uygun bir zamanda bilgisayarını yeniden başlat."
        urgency_reason_tr = "Düzeltme diskte kurulu; yeni sürümün etkinleşmesi için yalnızca uygun zamanda yeniden başlatma gerekir."
    elif is_upgraded_running:
        app_lbl = str(actor_info.get("app_name") or ev.get("app_name") or "Uygulama").strip()
        tier, sev_label = "attention", "İncelenmeli"
        short_title = f"{app_lbl} — Uygulamayı yeniden başlat"
        affects_tr = (
            f"{app_lbl} güncellendi ancak hâlâ eski sürümle çalışmaya devam ediyor. "
            "Yeni güvenlik düzeltmeleri yeniden başlatınca etkinleşir."
        )
        action = "restart_app"
        what_to_do = f"Açık çalışmalarını kaydedip {app_lbl} uygulamasını kapat ve yeniden aç."
        urgency_reason_tr = "Güncel sürüm zaten kurulu; ek kurulum yerine uygulamayı yeniden başlatmanız yeterlidir."
    elif rid == "malware_eicar_test":
        tier, sev_label = "attention", "İncelenmeli"
        short_title = "EICAR test dosyası algılandı"
        affects_tr = "Bu dosya zararsız bir antivirüs doğrulama imzasıdır; gerçek bir zararlı yazılım değildir."
        action = "quarantine_malware" if can_quarantine else "no_action_needed"
        what_to_do = (
            "Korumayı doğrulamak için dosyayı karantinaya alabilir veya uyarıyı kapatabilirsin."
            if can_quarantine else "Doğrulama tamamlandıysa uyarıyı kapatabilirsin."
        )
        urgency_reason_tr = "EICAR yalnızca zararsız bir doğrulama imzasıdır; gerçek bir zararlı yazılım tehdidi değildir."
    elif is_malware_rule:
        tier, sev_label = _short_severity_label_and_tier(
            "critical" if confirmed else sev,
            confirmed=confirmed,
        )
        short_title = "Doğrulanmış zararlı dosya" if confirmed else "Şüpheli dosya algılandı"
        affects_tr = (
            "Dosya bilinen bir zararlı yazılım imzasıyla eşleşti ve doğrudan sistem güvenliğini etkileyebilir."
            if confirmed else
            "Dosya şüpheli kalıplar içeriyor; kesin zararlı olduğu doğrulanana kadar açılmamalıdır."
        )
        action = "quarantine_malware" if (confirmed and can_quarantine) else "extra_investigation"
        what_to_do = (
            "Dosyayı açmadan hemen karantinaya al."
            if (confirmed and can_quarantine) else
            "Dosyayı açmadan Yaver ile ayrıntılı incele ve gerekirse tam tarama başlat."
        )
        if not confirmed:
            urgency_reason_tr = "Dosya şüpheli kalıplar içeriyor ancak kesin zararlı olduğu doğrulanmadığı için otomatik karantina yerine inceleme önerilir."
    elif rid == "arch_pkg_vulnerabilities":
        # NEVER quarantine a legitimate package with CVEs!
        kev_n = int(ev.get("kev_count") or 0)
        tier, sev_label = _short_severity_label_and_tier(
            "critical" if kev_n > 0 else sev,
            confirmed=True,
            kev=kev_n > 0,
        )
        short_title = "Sistem paketlerinde güvenlik açığı"
        fix_avail = bool(ev.get("fix_available", True))
        affects_tr = (
            "Bilgisayarında kurulu sistem paketlerinde doğrulanmış güvenlik açığı kaydı eşleşti."
        )
        if fix_avail:
            action = "update_system"
            what_to_do = "Root modunda onaylı tam sistem güncellemesi önizlemesini açıp güncellemeyi uygula."
        else:
            action = "wait_security_update"
            what_to_do = "Şimdilik güncellemeyi bekle. Muhafız düzeltme yayımlandığında sana haber verecek."
            if kev_n > 0 or sev in ("critical", "high"):
                urgency_reason_tr = "Açık kritik/yüksek önemde olsa da henüz dağıtım düzeltmesi yayımlanmadığı için güncelleme beklenmelidir."
    elif domain == "security":
        title_map = {
            "realtime_password_access": "Şüpheli kimlik erişimi",
            "realtime_cookie_access": "Şüpheli tarayıcı çerez erişimi",
            "persistence_changed": "Başlangıç kaydı değişikliği",
            "realtime_persistence_event": "Başlangıç kaydı değişikliği",
            "new_listening_port": "Yeni ağ dinleme noktası",
            "realtime_suspicious_network": "Şüpheli ağ etkinliği",
            "realtime_suspicious_process": "Şüpheli çalışan süreç",
            "guardian_self_tampered": "Muhafız bütünlük uyarısı",
        }
        short_title = title_map.get(rid) or (
            "Sistem bütünlüğü incelemesi" if rid.startswith("rootkit_")
            else _strip_technical_tokens(str(src.get("title_tr") or "Güvenlik olayı"))[:64]
        )
        tier, sev_label = _short_severity_label_and_tier(sev, confirmed=confirmed)
        if not confirmed:
            tier = "attention" if sev in ("critical", "high", "medium") else "unverified"
            sev_label = "İncelenmeli" if sev in ("critical", "high", "medium") else "Düşük"
            if sev in ("critical", "high"):
                urgency_reason_tr = (
                    "Olay hassas alanı ilgilendirdiği için yüksek önceliklidir ancak kesin zararlı olduğu doğrulanmadı; "
                    "otomatik karantina veya engelleme yerine inceleme önerilir."
                )
        affects_tr = str(
            src.get("what_happened_tr") or src.get("plain_what") or "Hassas alanda olağandışı bir güvenlik olayı algılandı."
        )
        action = "extra_investigation"
        what_to_do = (
            "Bu işlemi sen başlatmadıysan Yaver ile salt-okunur ek inceleme yap."
            if not confirmed else
            str(src.get("what_to_do_tr") or "Yaver ile ayrıntılı inceleyip güvenli düzeltme adımını uygula.")
        )
    else:
        tier, sev_label = _short_severity_label_and_tier(sev, confirmed=confirmed)
        short_title = _strip_technical_tokens(str(src.get("title_tr") or "Sistem sağlığı uyarısı"))[:64]
        affects_tr = str(src.get("what_happened_tr") or src.get("measurements_tr") or "Sistem sağlığı ölçümünde dikkat gerektiren durum görüldü.")
        action = "no_action_needed" if sev == "low" else "extra_investigation"
        what_to_do = str(src.get("what_to_do_tr") or src.get("recommended_action_tr") or "Ölçümleri gözden geçirip uygun adımı seç.")

    v_status = (
        "fixed" if status == "resolved"
        else ("unaffected" if bool(src.get("false_positive"))
              else ("verified_affected" if confirmed else "potential_match"))
    )
    v_label = confirmed_label_tr(rid, domain) if v_status == "verified_affected" else VERIFICATION_STATUS_LABELS_TR[v_status]
    if v_status == "verified_affected" and rid == "malware_eicar_test":
        v_status = "unaffected"
    primary_action_key, primary_action_short_tr = resolve_single_primary_action(action)

    return mask_user_paths({
        "card_key": card_key,
        "short_title": short_title,
        "severity_label": sev_label,
        "severity_tier": tier,
        "verification_status": v_status,
        "verification_label_tr": v_label,
        "affects_summary_tr": affects_tr,
        "what_to_do_tr": what_to_do,
        "urgency_reason_tr": urgency_reason_tr,
        "recommended_action": action,
        "primary_action": primary_action_key,
        "primary_action_short_tr": primary_action_short_tr,
        "primary_action_label_tr": PRIMARY_ACTION_LABELS_TR[action],
        "removal_impact": None,
        "technical_details": tech,
    })


def build_vulnerability_plain_card(
    item: dict[str, Any],
    *,
    removal_impact: dict[str, Any] | None = None,
    check_removal_impact: bool = False,
    removal_impact_fn: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build 5-question plain-Turkish card + strict `simple_card` + structured technical drawer for any vulnerability item."""
    pkg = str(item.get("package") or item.get("name") or "paket").strip()
    installed = str(item.get("installed") or item.get("version") or "").strip()
    fixed = str(item.get("fixed") or item.get("fixed_version") or "").strip()
    impact_scope = str(item.get("impact_scope") or "active_system").strip()
    is_standby = impact_scope == "standby_kernel" or (
        pkg.startswith("linux-") and item.get("is_running_kernel") is False
    )
    running_pkg = str(item.get("running_kernel_package") or "").strip()
    running_rel = str(item.get("running_kernel_release") or "").strip()
    status = str(item.get("status") or item.get("applicability") or "affected").strip()
    v_status, v_label = resolve_verification_status(item)
    is_clean = status.casefold() in ("audited", "clean", "not_applicable", "resolved", "unaffected", "fixed") or v_status in ("unaffected", "fixed")
    is_unverified = status in ("needs_review", "unverified", "unknown") or v_status == "unverified"
    is_potential_match = v_status == "potential_match" and not is_clean and not is_unverified
    is_python = bool(item.get("managed_by") in ("pacman", "venv", "system") or item.get("origin") in ("system-site-packages", "venv"))
    managed_by = str(item.get("managed_by") or ("pacman" if not is_python else "venv")).strip()
    pacman_pkg = str(item.get("pacman_package") or (pkg if not is_python else "")).strip()
    issues = [str(x) for x in (item.get("issues") or item.get("unverified_open") or []) if str(x)]
    cve_aliases = [str(x) for x in (item.get("cve_aliases") or []) if str(x)]
    identifiers = list(dict.fromkeys([*issues, *cve_aliases]))[:12]
    if item.get("avg") and str(item["avg"]) not in identifiers:
        identifiers.insert(0, str(item["avg"]))
    upstream_commit = str(item.get("upstream_fix_commit") or "").strip()
    fix_avail_raw = item.get("fix_available")
    if fix_avail_raw is None:
        fix_available = bool(fixed and fixed.casefold() not in ("", "henüz yok", "yok", "unknown", "yeni sürüm"))
    else:
        fix_available = bool(fix_avail_raw)
    kev = bool(item.get("actively_exploited"))
    sev_raw = str(item.get("severity") or "").strip().casefold()
    sev = "" if is_clean else ("critical" if kev else (sev_raw or ("medium" if is_standby else "unknown")))
    if is_clean:
        if v_status == "fixed":
            tier, sev_tr = "clean", "Düzeltildi — kurulu sürüm etkilenen aralığın dışında"
        else:
            tier, sev_tr = "clean", "Bilinen açık yok — mevcut kayıtlarda eşleşme bulunamadı"
    else:
        tier, sev_tr = _severity_tier_and_label(
            sev,
            confirmed=(not is_unverified and not is_standby and not is_potential_match),
            unverified=is_unverified,
            is_standby=is_standby,
        )
        if kev:
            sev_tr = "Kritik (aktif istismar edilen açık — CISA KEV)"
            tier = "critical"

    if is_clean:
        if v_status == "fixed":
            plain_what = f"«{pkg}» ({installed}) paketindeki güvenlik kaydı kurulu sürümde düzeltilmiş."
            plain_affects_me = "Hayır — kurulu sürümünüz düzeltme sürümünde veya daha yeni."
        else:
            plain_what = f"«{pkg}» ({installed}) için mevcut güvenlik veritabanlarında bilinen açık bulunamadı."
            plain_affects_me = "Bilinen bir açık kaydı eşleşmedi; bu sonuç henüz keşfedilmemiş risklerin olmadığı anlamına gelmez."
    elif is_standby:
        plain_what = f"Yedek çekirdek paketi «{pkg}» ({installed}) için {len(issues) or 1} güvenlik kaydı bulunuyor."
        running_hint = f" ({running_pkg} / {running_rel})" if (running_pkg or running_rel) else ""
        plain_affects_me = (
            f"Şu an hayır — bilgisayarınız şu anda bu çekirdekle değil, başka bir çekirdekle{running_hint} çalışıyor. "
            "Yalnızca bu yedek çekirdekle açılış yaparsanız etkili olur."
        )
    elif is_unverified:
        plain_what = f"«{pkg}» ({installed}) için güvenlik kayıtlarının kurulu sürümü etkileyip etkilemediği kesinleşmedi."
        plain_affects_me = "Henüz kesin değil — kaynak veritabanında düzeltme sürümü veya kapsam bilgisi çelişkili; incelenmesi gerekiyor."
    elif is_potential_match:
        plain_what = f"«{pkg}» ({installed}) paketi için vekil/ikincil veritabanında {len(issues) or 1} olası güvenlik kaydı eşleşti."
        plain_affects_me = (
            "Olası eşleşme — bu kayıt doğrudan Arch/CachyOS kesin sürüm eşleşmesi değil, vekil kaynaktan geldi; "
            "üretici sürüm notlarıyla doğrulanması önerilir."
        )
    elif is_python:
        plain_what = (
            f"Python bağımlılığı «{pkg}» ({installed}) için {len(issues) or 1} güvenlik kaydı bulundu"
            + (f" (sistem paketi: {pacman_pkg})" if pacman_pkg else "")
            + "."
        )
        plain_affects_me = (
            "Kısmen — bu kayıtlar yalnızca ilgili Python paketi için geçerlidir; diğer Python bağımlılıklarını kapsamaz."
        )
    else:
        plain_what = f"«{pkg}» ({installed}) paketinde {len(issues) or 1} doğrulanmış güvenlik açığı kaydı eşleşti."
        plain_affects_me = "Evet — kurulu sürümünüz etkilenen aralıkta görünüyor."

    if item.get("remediation_tr"):
        plain_how = str(mask_user_paths(str(item["remediation_tr"])))
    elif managed_by == "pacman":
        target_name = pacman_pkg or pkg
        plain_how = (
            f"Root modunda onaylı tam sistem güncellemesiyle `{target_name}` paketini güncelleyin (kısmi güncelleme veya `pip` kullanmayın)."
            if fix_available else
            f"`{target_name}` için düzeltilmiş paket henüz yok. `pip` ile üzerine yazmayın; Muhafız güncellemeyi izler, "
            "paket yayınlanınca onaylı tam sistem güncellemesiyle kurun."
        )
    elif managed_by == "venv":
        plain_how = (
            f"`{pkg}` paketini sanal ortamda {fixed} veya üstüne güncelleyin."
            if fix_available and fixed else
            f"`{pkg}` için üst kaynakta kararlı düzeltme sürümü yayınlanmasını bekleyin."
        )
    else:
        plain_how = "Üretici sürüm notlarını doğrulayıp onaylı sistem güncellemesi uygulayın."

    if fix_available:
        plain_fix_available = (
            f"Evet — {fixed} sürümüyle düzeltme mevcut."
            if fixed and fixed.casefold() not in ("yeni sürüm", "henüz yok")
            else "Evet — onaylı sistem güncellemesiyle düzeltme mevcut."
        )
    elif upstream_commit:
        plain_fix_available = (
            f"Henüz kararlı paket yok — yalnızca üst kaynak git düzeltmesi ({upstream_commit[:12]}) mevcut."
        )
    else:
        plain_fix_available = "Hayır — henüz kararlı düzeltme sürümü yayınlanmadı."

    tech = {
        "package": pkg,
        "pacman_package": pacman_pkg,
        "managed_by": managed_by,
        "impact_scope": impact_scope,
        "is_running_kernel": item.get("is_running_kernel"),
        "running_kernel_package": running_pkg,
        "running_kernel_release": running_rel,
        "identifiers": identifiers,
        "installed_version": installed,
        "fixed_version": fixed or ("henüz yok" if not fix_available else ""),
        "upstream_fix_commit": upstream_commit,
        "source_db": str(item.get("source") or ("OSV PyPI" if is_python else "Arch Security Tracker")),
        "verification_status": v_status,
        "verification_label_tr": v_label,
        "path_masked": _display_path(str(item.get("path_masked") or item.get("path") or "")),
    }
    sev_names = {"critical": "Kritik", "high": "Yüksek", "medium": "Orta", "moderate": "Orta", "low": "Düşük"}
    if is_clean:
        severity_label_tr = "Yok (eşleşen kayıt yok)"
        system_risk_tr = "Bilinen açık kaydı yok; bu, sistemin tamamen güvenli olduğu anlamına gelmez."
    else:
        severity_label_tr = (
            "Kritik (etkin istismar bildirildi — CISA KEV)" if kev
            else sev_names.get(sev_raw, "Belirtilmemiş (kaynak önem derecesi vermiyor)")
        )
        if is_standby:
            system_risk_tr = "Düşük: yedek çekirdek şu an çalışmıyor."
        elif is_unverified or is_potential_match:
            system_risk_tr = "Kesinleşmedi: kurulu sürümün etkilenip etkilenmediği doğrulanamadı."
        elif kev:
            system_risk_tr = "Yüksek: açık kurulu sürümü etkiliyor ve etkin istismar bildirildi."
        elif is_python:
            system_risk_tr = "Etkilenen sürüm kurulu; yalnız bu kütüphaneyi kullanan programlar etkilenir. Etkin istismar bildirilmedi."
        else:
            system_risk_tr = "Etkilenen sürüm kurulu. Etkin istismar bildirilmedi."
    update_status_tr = (
        "Düzeltilmiş sürüm mevcut." if fix_available
        else ("Düzeltilmiş paket henüz yok; üst kaynakta düzeltme var." if upstream_commit
              else "Düzeltilmiş sürüm henüz yayınlanmadı.")
    )
    plain_out = {
        "severity_label_tr": severity_label_tr,
        "system_risk_tr": system_risk_tr,
        "update_status_tr": update_status_tr,
        "plain_what": plain_what,
        "plain_affects_me": plain_affects_me,
        "plain_risk": sev_tr,
        "plain_severity": sev_tr,
        "severity_tier": tier,
        "verification_status": v_status,
        "verification_label_tr": v_label,
        "plain_how_to_fix": plain_how,
        "plain_fix_available": plain_fix_available,
        "technical_details": mask_user_paths(tech),
    }
    sc = build_vulnerability_simple_card(
        item,
        plain=plain_out,
        removal_impact=removal_impact,
        check_removal_impact=check_removal_impact,
        removal_impact_fn=removal_impact_fn,
    )
    plain_out["simple_card"] = sc
    plain_out["severity_label"] = sc.get("severity_label") or ""
    plain_out["urgency_reason_tr"] = sc.get("urgency_reason_tr") or ""
    plain_out["recommended_action"] = sc.get("recommended_action") or ""
    plain_out["primary_action"] = sc.get("primary_action") or ""
    plain_out["primary_action_short_tr"] = sc.get("primary_action_short_tr") or ""
    plain_out["primary_action_label_tr"] = sc.get("primary_action_label_tr") or ""
    return plain_out


def enrich_issue_for_ui(issue: dict[str, Any]) -> dict[str, Any]:
    """Attach plain-Turkish 4-question explanations, honest action buttons, and collapsible technical details."""
    out = dict(issue)
    rid = str(out.get("rule_id") or "")
    domain = str(out.get("domain") or "health")
    ev = out.get("evidence") if isinstance(out.get("evidence"), dict) else {}
    info = extract_issue_actor_and_scope(out)
    confirmed = is_confirmed_threat(out)
    sev = str(out.get("severity") or "medium")
    app_label = _friendly_app_name(info["exe"], info["app_name"], info["package"])
    store_label = _STORE_FRIENDLY_TR.get(info["store"], friendly_scope_label(info["scope"]))
    target_name = info["target_name"] or "ilgili dosya"

    # ---- 1. Ne oldu? / 2. Risk nedir? / 3. Guardian ne öneriyor? / 4. Hangi işleme izin veriyorsun? ----
    perm_scope_tr = ""
    if rid in ("realtime_password_access", "realtime_cookie_access"):
        if not info["exe"]:
            what = f"{store_label} için beklenmeyen bir dosya olayı kaydedildi. İşlemi yapan uygulama belirlenemedi."
            risk = "Bu tek başına kesin bir saldırı kanıtı değildir (şüpheli olay); yedekleme veya sistem komutu kaynaklı olabilir."
            rec = "Bu saatte kendi başlattığınız bir işlem varsa uyarıyı kapatın; yoksa Yaver ile inceleyip son kayıtları denetleyin."
        elif _directory_listing_only(ev):
            what = f"Bir uygulama ({app_label}) {store_label} klasörünün içeriğini listeledi; depo dosyaları açılmadı."
            risk = "Düşük risk: dosya araması veya yedekleme gibi araçlar klasörleri bu şekilde gezer; çerez veya parola içeriği okunmadı."
            rec = "Bu saatte bir arama/yedekleme işlemi başlattıysanız uyarıyı kapatın; tanımıyorsanız Yaver ile inceleyin."
        else:
            if ev.get("event_mask") and ev.get("source") != "fanotify":
                what = (f"Denetim sırasında {app_label} uygulamasında bu dosya açıktı. "
                        "Dosya olayını hangi uygulamanın başlattığı kesinleşmedi.")
            else:
                what = f"Beklenmeyen bir uygulama ({app_label}) {store_label} alanına erişti."
            risk = (
                "Kayıtlı parolalar, oturum çerezleri veya kimlik anahtarları bu deponun dışındaki bir uygulama tarafından okunabilir (şüpheli erişim; kesin zararlı olduğu doğrulanmadı)."
                if not info["package"] else
                "Paketli olsa da bu deponun olağan uygulaması değil; beklenmedik veri okuma riski nedeniyle doğrulanması gerekir."
            )
            rec = (
                "Python/kabuk gibi genel yorumlayıcılara toplu kalıcı izin verilmez. İşlemi siz başlattıysanız yalnız bu seferlik izin verin; tanımıyorsanız Yaver ile inceleyin."
                if info["generic_interpreter"] else
                "Bu uygulamayı tanıyorsanız bir kez veya bu depo için kalıcı izin verebilirsiniz; tanımıyorsanız Yaver ile inceleyin."
            )
        if info["exe"]:
            if info["generic_interpreter"]:
                perm_scope_tr = (
                    f"‘Bir kez izin ver’ yalnızca {info['app_name'] or 'bu yorumlayıcı'} için bu olayı onaylar. "
                    "Genel yorumlayıcılara toplu kalıcı güven verilmez."
                )
            else:
                perm_scope_tr = (
                    f"‘Her zaman izin ver’ yalnızca {info['app_name']} uygulamasının '{store_label}' kapsamındaki erişimine izin verir; "
                    "diğer uygulamalara veya farklı dosyalara yetki vermez."
                )
    elif rid == "guardian_self_tampered":
        what = "Guardian'ın kendi kural, tehdit veritabanı veya arka plan hizmet dosyasında yetkisiz değişiklik algılandı."
        risk = "Yüksek risk (şüpheli müdahale): Kötü amaçlı bir işlem güvenlik korumasını devre dışı bırakmaya veya imzaları bozmaya çalışıyor olabilir."
        rec = "Değişikliği siz yapmadıysanız tehdit veritabanını yeniden güncelleyin veya önceki sağlam sürüme dönüp Yaver ile inceleyin."
    elif rid == "malware_eicar_test":
        what = f"‘{target_name}’ dosyasında standart EICAR antivirüs doğrulama imzası saptandı."
        risk = "Kesin imza eşleşmesi (zararsız güvenlik testi dosyasıdır; gerçek zararlı yazılım değildir)."
        rec = "Guardian korumasının çalıştığını doğrulamak için dosyayı karantinaya alabilir veya uyarıyı kapatabilirsiniz."
    elif rid.startswith("malware_") or rid in ("suspicious_desktop_launcher", "ransomware_note_detected"):
        threat = str(ev.get("threat_name") or "zararlı/şüpheli kalıp")
        what = f"‘{target_name}’ dosyasında ‘{threat}’ eşleşmesi bulundu."
        risk = (
            "Doğrulanmış tehdit: Dosya bilinen bir zararlı yazılım imzasıyla eşleşti; çalıştırılması sistem güvenliğini tehlikeye atar."
            if confirmed else
            "Şüpheli dosya: Zararlı yazılım kalıplarına benzer yapı içeriyor ancak kesin zararlı olduğu henüz doğrulanmadı."
        )
        rec = "Dosyayı açmadan karantinaya alın veya kaynağından emin değilseniz Yaver ile inceleyin."
    elif rid == "realtime_ransomware_behavior":
        cnt = int(ev.get("affected_count") or 0)
        what = (
            f"Kısa sürede {cnt} kullanıcı dosyasında toplu şifreleme/uzantı değişimi davranışı görüldü."
            if cnt else "Kullanıcı klasöründe fidye yazılımı notuna benzeyen dosya oluşturuldu."
        )
        risk = "Yüksek şüphe: Fidye yazılımı kişisel dosyalarınızı kilitlemeye çalışıyor olabilir (yedekleme/şifreleme aracı da benzer davranış gösterebilir)."
        rec = "Bilerek şifreleme yapmıyorsanız ilgili işlemi engelleyin veya Yaver ile inceleyin."
    elif rid == "realtime_suspicious_process":
        what = f"Alışılmadık konumdan veya doğrulanmayan kaynaktan çalışan bir süreç ({app_label}) görüldü."
        risk = "Şüpheli etkinlik: Geçici dizinden veya silinmiş dosyadan çalışan programlar gizli zararlı yazılım belirtisi olabilir."
        rec = "Programı siz çalıştırmadıysanız engelleyin veya Yaver ile inceleyin."
    elif rid in ("persistence_changed", "realtime_persistence_event"):
        what = "Oturum açılışında otomatik başlayan program veya sistem servislerinde yeni bir değişiklik algılandı."
        risk = "Şüpheli değişiklik: İstenmeyen yazılımlar bilgisayarı yeniden başlattığınızda da çalışmak için başlangıç kaydı ekleyebilir."
        rec = "Yakın zamanda yeni bir uygulama kurmadıysanız değişikliği Yaver ile inceleyin veya başlangıç kaydını karantinaya alın."
    elif rid in ("new_listening_port", "realtime_suspicious_network"):
        what = "Bilgisayarda yeni bir ağ dinleme noktası veya alışılmadık dış bağlantı saptandı."
        risk = "Şüpheli ağ etkinliği: Tanınmayan açık portlar veya uzak bağlantılar istenmeyen erişime yol açabilir."
        rec = "İlgili uygulamayı tanımıyorsanız Yaver ile inceleyin; tanıyorsanız uyarıyı kapatın."
    elif rid == "arch_pkg_vulnerabilities":
        kev_n = int(ev.get("kev_count") or 0)
        what = _strip_technical_tokens(out.get("measurements_tr") or "Kurulu paketlerde resmî güvenlik açığı kaydı eşleşti.")
        risk = (
            f"Yüksek risk: Eşleşen açıklardan {kev_n} tanesi CISA KEV listesinde aktif istismar edilen açık olarak kayıtlı."
            if kev_n > 0 else
            "Bilinen yazılım güvenlik açığı mevcut; güncel paket sürümüyle kapatılması gerekir."
        )
        rec = "Yazılım Bilgileri ekranından onaylı tam sistem güncellemesi önizlemesini inceleyin (kısmi güncelleme yapılmaz)."
    elif rid.startswith("rootkit_"):
        what = str(out.get("title_tr") or "Olağandışı sistem bütünlüğü göstergesi saptandı.")
        risk = "Şüpheli sistem bütünlüğü bulgusu (kesin rootkit kanıtı değildir; ayrıntılı inceleme gerektirir)."
        rec = "Bu ayarı siz yapmadıysanız Yaver ile inceleyin."
    else:
        what = _strip_technical_tokens(out.get("measurements_tr") or out.get("title_tr") or "")
        risk = _strip_technical_tokens(out.get("possible_cause_tr") or (
            "Kritik düzeyde dikkat gerektiren durum." if sev == "critical" else "Sistem kararlılığını veya güvenliğini etkileyebilecek bulgu."
        ))
        rec = _strip_technical_tokens(out.get("recommended_action_tr") or "Ayrıntıları inceleyip uygun işlemi seçin.")

    # ---- Capability-gated action flags (NEVER advertise unsupported actions!) ----
    is_active = str(out.get("status") or "") == "active"
    if is_active and rid.startswith("malware_") and file_is_gone(info["target_path"]):
        # Missing is not clean: malware can run and delete itself. Only the advice changes, the alert stays.
        rec = ("Dosya artık bu konumda değil; siz silmediyseniz tam tarama başlatın. "
               "Siz sildiyseniz uyarıyı kapatabilirsiniz.")
        out["recommended_action_tr"] = rec
    is_access_alert = rid in ("realtime_password_access", "realtime_cookie_access")
    can_allow_once = is_active and is_access_alert
    low_exe = str(info["exe_clean"] or "").casefold()
    in_writable_untrusted = (
        any(low_exe.startswith(p) for p in ("/tmp/", "/var/tmp/", "/dev/shm/"))
        or "/downloads/" in low_exe or "/indirilenler/" in low_exe or "/i̇ndirilenler/" in low_exe
    )
    can_allow_always = (
        is_active
        and is_access_alert
        and bool(info["exe_clean"])
        and not info["exe_deleted"]
        and not info["generic_interpreter"]
        and not in_writable_untrusted
    )
    can_block = is_active and _can_block_issue(out, info)
    can_quarantine = is_active and _can_quarantine_file(out, info)
    can_investigate = domain == "security"
    can_remediate_health = is_active and domain == "health"

    # ---- 5-question plain-Turkish contract + structured technical drawer ----
    is_unverified_issue = (domain == "security" and not confirmed and rid in _ATTRIBUTION_ONLY_RULES)
    tier, plain_sev = _severity_tier_and_label(sev, confirmed=confirmed, unverified=False)
    if domain == "security" and not confirmed:
        tier = "attention" if sev in ("critical", "high", "medium") else "unverified"
        plain_sev = (
            "Dikkat gerekli — şüpheli / belirsiz olay (kesin zararlı kanıtlanmadı)"
            if sev in ("critical", "high", "medium")
            else "İnceleme gerekiyor — düşük öncelikli belirsiz olay"
        )
    if rid == "malware_eicar_test":
        tier = "attention"
        plain_sev = "Test uyarısı — zararsız EICAR doğrulama dosyası"
        plain_affects_me = "Hayır — bu dosya zararsız bir test imzasıdır; Muhafız korumasının çalıştığını doğrulamak için kullanılır."
        plain_fix_available = "Evet — dosyayı karantinaya alabilir veya uyarıyı kapatabilirsiniz."
    elif domain == "security" and confirmed:
        plain_affects_me = (
            "Evet — sisteminizde doğrulanmış bir güvenlik bulgusu var ve doğrudan mevcut oturumu/paketi etkiliyor."
        )
        plain_fix_available = (
            "Evet — karantinaya alma, engelleme veya onaylı sistem güncellemesi uygulanabilir."
            if (can_quarantine or can_block or rid == "arch_pkg_vulnerabilities")
            else "Evet — Yaver ile inceleyip güvenli düzeltme adımı seçebilirsiniz."
        )
    elif domain == "security":
        if is_unverified_issue:
            plain_affects_me = (
                "Kesin değil — bu kayıt tek başına bir saldırı kanıtı değildir; ancak hassas alana erişim/değişiklik "
                "görüldüğü için kendi başlattığınız bir işlem değilse incelemeniz gerekir."
            )
        else:
            plain_affects_me = "İnceleme gerekiyor — şüpheli etkinlik kesinleşmediği için doğrulamanız önerilir."
        plain_fix_available = (
            "Evet — işlemi siz başlattıysanız izin verebilir/kapatabilir, aksi hâlde Yaver ile inceleyebilirsiniz."
        )
    else:
        plain_affects_me = "Evet — bilgisayarınızın mevcut sistem sağlığı ve performans ölçümlerinde gözlemlendi."
        plain_fix_available = "Evet — önerilen adımla veya sistem kontrolüyle giderilebilir."

    ev_masked = mask_user_paths(ev)
    tech_structured = {
        "rule_id": rid,
        "key": str(out.get("key") or ""),
        "identifiers": [
            str(x) for x in (
                ev_masked.get("issues")
                or ev_masked.get("critical_fingerprints")
                or ([ev_masked["threat_name"]] if ev_masked.get("threat_name") else [])
            )
            if str(x)
        ][:10],
        "installed_version": str(ev_masked.get("installed") or ""),
        "fixed_version": str(ev_masked.get("fixed") or ""),
        "source_db": str(ev_masked.get("source") or "Yaver Muhafız"),
        "managed_by": "pacman" if info["package"] else "",
        "package": info["package"],
        "path_masked": _display_path(info["target_path"] or info["exe_clean"]),
        "pid": int(info["pid"] or 0),
        "sha256": str(ev_masked.get("sha256") or ""),
        "summary_text": format_technical_details(out, info),
    }

    out.update({
        "what_happened_tr": what,
        "risk_tr": risk,
        "what_to_do_tr": rec,
        "guardian_recommends_tr": rec,
        "permission_scope_tr": perm_scope_tr,
        "technical_details_tr": tech_structured["summary_text"],
        "plain_what": what,
        "plain_affects_me": plain_affects_me,
        "plain_severity": plain_sev,
        "severity_tier": tier,
        "plain_how_to_fix": rec,
        "plain_fix_available": plain_fix_available,
        "technical_details": tech_structured,
        "actor_name": info["app_name"],
        "target_path_tr": _display_path(info["target_path"]),
        "actor_exe": _display_path(info["exe_clean"]),
        "actor_scope": info["scope"],
        "actor_scope_tr": friendly_scope_label(info["scope"]),
        "generic_interpreter": info["generic_interpreter"],
        "can_allow_once": can_allow_once,
        "can_allow_always": can_allow_always,
        "can_block": can_block,
        "can_quarantine": can_quarantine,
        "can_investigate_jarvis": can_investigate,
        "can_remediate_health": can_remediate_health,
        "threat_badge_tr": (
            "Yanlış alarm" if out.get("false_positive") else
            # A measured health fault (memory pressure, temperature) is real, but it is no threat.
            ((confirmed_label_tr(rid, domain) if confirmed else "Şüpheli olay") if domain == "security" else str(out.get("severity_tr") or ""))
        ),
    })
    # "Tümünü kaldır" closes these only after an explicit confirmation: critical by severity or shown as critical.
    out["critical_alert"] = bool(
        str(out.get("status") or "active") == "active" and not out.get("false_positive")
        and (sev == "critical" or tier == "critical")
    )
    # Changes with every new event under the same key, so a confirmation only covers what the user was shown.
    out["seen_mark"] = f"{out.get('severity')}|{out.get('last_seen')}|{out.get('occurrences')}"
    sc_issue = build_issue_simple_card(issue, enriched=out, info=info)
    out["simple_card"] = sc_issue
    out["severity_label"] = sc_issue.get("severity_label") or ""
    out["verification_status"] = sc_issue.get("verification_status") or ""
    out["verification_label_tr"] = sc_issue.get("verification_label_tr") or ""
    out["urgency_reason_tr"] = sc_issue.get("urgency_reason_tr") or ""
    out["recommended_action"] = sc_issue.get("recommended_action") or ""
    out["primary_action"] = sc_issue.get("primary_action") or ""
    out["primary_action_short_tr"] = sc_issue.get("primary_action_short_tr") or ""
    out["primary_action_label_tr"] = sc_issue.get("primary_action_label_tr") or ""
    return out


def format_guardian_spoken_text(issue: dict[str, Any]) -> str:
    """Unified simplified Turkish spoken summary using the exact same 3-question language as UI & notifications."""
    enriched = enrich_issue_for_ui(issue)
    domain = str(enriched.get("domain") or "health")
    confirmed = is_confirmed_threat(enriched)
    prefix = (
        confirmed_label_tr(str(enriched.get("rule_id") or ""), domain)
        if (domain == "security" and confirmed)
        else ("Şüpheli güvenlik olayı" if domain == "security" else "Sistem sağlığı uyarısı")
    )
    what = _strip_technical_tokens(enriched.get("what_happened_tr") or enriched.get("title_tr") or "").rstrip(".")
    risk = _strip_technical_tokens(enriched.get("risk_tr") or "").rstrip(".")
    todo = _strip_technical_tokens(enriched.get("what_to_do_tr") or enriched.get("guardian_recommends_tr") or "").rstrip(".")
    parts = [f"{prefix}: {what}." if what else f"{prefix}."]
    if risk:
        parts.append(f"{risk[:110]}.")
    if todo:
        parts.append(f"{todo[:120]}.")
    return " ".join(parts)


def format_guardian_notification_body(issue: dict[str, Any]) -> str:
    """Plain <=2-line notification body matching the UI & spoken 3-question wording (never labels suspected as confirmed)."""
    enriched = enrich_issue_for_ui(issue)
    domain = str(enriched.get("domain") or "health")
    confirmed = is_confirmed_threat(enriched)
    title = _strip_technical_tokens(enriched.get("title_tr") or "").strip()
    if domain == "security" and not confirmed and "şüpheli" not in title.casefold():
        title = f"Şüpheli olay: {title}" if title else "Şüpheli güvenlik olayı"
    what = _strip_technical_tokens(enriched.get("what_happened_tr") or "")
    todo = _strip_technical_tokens(enriched.get("what_to_do_tr") or "")
    detail = f"{what} {todo}".strip() if what else todo
    if title and detail:
        return f"{title[:100]}\n{detail[:260]}"
    return (title or detail or "Yeni durum algılandı.")[:260]


def build_jarvis_investigation_prompt(issue: dict[str, Any]) -> str:
    """Create a safe, secret-free Turkish prompt for 'Yaver ile incele'."""
    enriched = enrich_issue_for_ui(issue)
    title = str(enriched.get("title_tr") or "Güvenlik uyarısı")
    what = str(enriched.get("what_happened_tr") or "")
    risk = str(enriched.get("risk_tr") or "")
    scope_tr = str(enriched.get("actor_scope_tr") or "")
    actor = str(enriched.get("actor_name") or "")
    actor_exe = str(enriched.get("actor_exe") or "")
    target_tr = str(enriched.get("target_path_tr") or "")
    ev = issue.get("evidence") if isinstance(issue.get("evidence"), dict) else {}
    port = ev.get("port") or ev.get("local_port") or ""
    unit = str(ev.get("unit") or ev.get("service") or "")
    parts = [
        f"Guardian güvenlik uyarısını incele ve kök nedenini bana sade Türkçeyle açıkla: «{title}».",
        f"Özet: {what}",
        f"Risk değerlendirmesi: {risk}",
    ]
    if actor:
        exe_note = f" [{actor_exe}]" if actor_exe else ""
        parts.append(f"İlgili uygulama: {actor}{exe_note} (kapsam: {scope_tr}).")
    if target_tr:
        parts.append(f"Hedef konum: {target_tr}.")
    if port:
        parts.append(f"İlgili port: {port}.")
    if unit:
        parts.append(f"İlgili birim: {unit}.")
    parts.append(
        "Salt okunur sistem/süreç/dosya kontrolleriyle bunun meşru bir işlem mi yoksa gerçek bir risk mi olduğunu doğrula, "
        "parola veya gizli dosya içeriği okumadan somut ve güvenli çözüm adımlarını öner."
    )
    return " ".join(parts)
