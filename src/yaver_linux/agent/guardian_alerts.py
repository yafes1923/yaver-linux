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
from typing import Any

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


def _can_quarantine_file(issue: dict[str, Any], info: dict[str, Any]) -> bool:
    rid = str(issue.get("rule_id") or "")
    ev = issue.get("evidence") if isinstance(issue.get("evidence"), dict) else {}
    if rid in ("realtime_password_access", "realtime_cookie_access"):
        return False  # Never quarantine the user's own password wallet or browser cookies!
    tp = info.get("target_path") or ""
    if not tp:
        return False
    p = Path(tp)
    if not (p.exists() and not p.is_symlink() and p.is_file()):
        return False
    # Only allow quarantining files inside user's home or /tmp (never /etc, /usr, or critical shell/credential dotfiles!)
    _PROTECTED_DOTFILES = frozenset({
        ".bashrc", ".bash_profile", ".profile", ".zshrc", ".zprofile",
        ".bash_logout", ".xinitrc", ".xprofile",
    })
    _PROTECTED_DOTDIRS = frozenset({".ssh", ".gnupg", ".password-store", ".pki", ".local/share/kwalletd", ".local/share/keyrings"})
    try:
        home_real = Path.home().resolve()
        p_real = p.resolve()
        p_real_str = str(p_real)
        home_str = str(home_real)
        if not (p_real_str.startswith(home_str + os.sep) or p_real_str.startswith("/tmp/")):
            return False
        if p_real_str.startswith(home_str + os.sep):
            rel = p_real.relative_to(home_real)
            rel_posix = rel.as_posix()
            if rel.name in _PROTECTED_DOTFILES and len(rel.parts) == 1:
                return False
            if any(rel_posix == d or rel_posix.startswith(d + "/") for d in _PROTECTED_DOTDIRS):
                return False
    except OSError:
        return False
    return bool(
        ev.get("quarantinable")
        or rid.startswith("malware_")
        or rid in ("suspicious_desktop_launcher", "ransomware_note_detected", "persistence_changed", "realtime_persistence_event")
    )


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


def format_technical_details(issue: dict[str, Any], info: dict[str, Any]) -> str:
    """Build concise, structured technical breakdown for the expandable drawer."""
    ev = issue.get("evidence") if isinstance(issue.get("evidence"), dict) else {}
    lines: list[str] = [
        f"Kural kimliği: {issue.get('rule_id') or '—'}",
        f"Olay anahtarı: {issue.get('key') or '—'}",
        f"Sınıflandırma: {('Ölçülen sağlık sorunu' if str(issue.get('domain') or '') == 'health' else 'Kesin tehdit') if is_confirmed_threat(issue) else 'Şüpheli / inceleme gerekir'} (güven: {issue.get('confidence') or 'orta'})",
    ]
    if info["app_name"]:
        lines.append(f"Uygulama / süreç: {info['app_name']}" + (f" (PID {info['pid']})" if info["pid"] else ""))
    if info["uid"] is not None:
        lines.append(f"Kullanıcı kimliği (UID): {info['uid']}")
    if info["exe"]:
        lines.append(f"Yürütülebilir dosya: {info['exe']}")
    if info["package"]:
        lines.append(f"Sistem paketi: {info['package']}")
    if info["target_path"]:
        lines.append(f"Hedef konum: {info['target_path']}")
    if ev.get("sha256"):
        lines.append(f"SHA-256: {ev['sha256']}")
    if ev.get("source"):
        lines.append(f"Algılama kaynağı: {ev['source']}")
    lines.append("")
    lines.append("Ham kanıt:")
    lines.append(json.dumps(ev, ensure_ascii=False, indent=2))
    return "\n".join(lines)


# Rules whose finding_class "confirmed" only means the accessing/changing process was identified. That
# is proof of an event, not proof of malice, so these are never labelled "Kesin tehdit".
_ATTRIBUTION_ONLY_RULES = frozenset((
    "realtime_password_access", "realtime_cookie_access", "realtime_persistence_event",
    "realtime_suspicious_process", "persistence_changed",
))
_IN_ISDIR = 0x40000000
_INOTIFY_WRITE_BITS = 0x00000002 | 0x00000008 | 0x00000040 | 0x00000080 | 0x00000100 | 0x00000200 | 0x00000400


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
    home = str(Path.home())
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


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
            "Kesin tehdit: Dosya bilinen bir zararlı yazılım imzasıyla eşleşti; çalıştırılması sistem güvenliğini tehlikeye atar."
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

    out.update({
        "what_happened_tr": what,
        "risk_tr": risk,
        "what_to_do_tr": rec,
        "guardian_recommends_tr": rec,
        "permission_scope_tr": perm_scope_tr,
        "technical_details_tr": format_technical_details(out, info),
        "actor_name": info["app_name"],
        "target_path_tr": _display_path(info["target_path"]),
        "actor_exe": info["exe_clean"],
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
            (("Kesin tehdit" if confirmed else "Şüpheli olay") if domain == "security" else str(out.get("severity_tr") or ""))
        ),
    })
    return out


def format_guardian_spoken_text(issue: dict[str, Any]) -> str:
    """Unified simplified Turkish spoken summary using the exact same 3-question language as UI & notifications."""
    enriched = enrich_issue_for_ui(issue)
    domain = str(enriched.get("domain") or "health")
    confirmed = is_confirmed_threat(enriched)
    prefix = (
        "Kesin güvenlik tehdidi"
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
