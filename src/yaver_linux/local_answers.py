"""What Yaver says in chat after a local check. The raw tool report stays in the message details and İşlem Kayıtları."""
from __future__ import annotations

import re
from typing import Any

_FOLD = str.maketrans("ıİşŞğĞüÜöÖçÇ", "iissgguuoocc")
_QUESTION_RE = re.compile(r"\?|\b(?:m[iu](?:y\w+)?|ne|neler|neyi|nesi|nasil|neden|niye|niçin|nicin|hangi\w*|kac\w*|kim|nerede)\b")
_POLITE_ORDER_RE = re.compile(r"\w+[aeiu]r\s+m[iu]s[iu]n")
_FRESH_RE = re.compile(r"\btekrar\b|\byeniden\s+(?:kontrol|bak|denetle|tara|olc)|\bkontrol\s+et|\bdenetle|\btara\b|\bsu\s+an|\byeni\s+(?:bir\s+)?(?:guncelleme|sonuc)")
_COMMON = ("siste", "yaver", "kadar", "durum", "bugun", "simdi", "nasil", "neler", "hangi", "bilgi", "olara", "kulla")


def _fold(text: str) -> str:
    return str(text or "").translate(_FOLD).casefold().replace("i̇", "i")


def continues_last_answer(text: str, last_answer: str) -> bool:
    """A short question about what was just said ("Neler var güncellemede?"): the chat already holds the answer, so a
    keyword shortcut must not start the same check again. Orders and requests for a fresh check are not follow-ups."""
    asked = _fold(text)
    if len(asked.split()) > 14 or not _QUESTION_RE.search(asked) or _POLITE_ORDER_RE.search(asked) or _FRESH_RE.search(asked):
        return False
    def stems(value):
        return {w[:5] for w in re.findall(r"[a-z]{5,}", value)} - set(_COMMON)
    return bool(stems(asked) & stems(_fold(last_answer)))


def _n(value: Any, digits: int = 0) -> str:
    return f"{float(value or 0):.{digits}f}".replace(".", ",")


def _list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " ve " + items[-1] if items else ""


def _disk(d, _q):
    disks = d.get("disks") or []
    main = next((c for c in disks if "/" in (c.get("mountpoints") or [])), disks[0] if disks else None)
    if not main:
        return ""
    text = f"Diskinde {_n(main['free'] / 2**30)} GiB boş yer var; {_n(main['total'] / 2**30)} GiB'lık alanın yüzde {_n(main['percent'])} kadarı dolu."
    others = [c for c in disks if c is not main and float(c.get("percent") or 0) >= 85]
    if others:
        text += f" {_list([str(c['title']) for c in others])} ise dolmak üzere."
    return text


def _parse_pending_entry(raw: Any) -> tuple[str, str, str]:
    if isinstance(raw, dict):
        return (
            str(raw.get("name") or "").strip(),
            str(raw.get("old_version") or raw.get("old") or "").strip(),
            str(raw.get("new_version") or raw.get("new") or "").strip(),
        )
    s = str(raw or "").strip()
    m = re.match(r"^(\S+)\s+(\S+)\s*(?:->|→)\s*(\S+)", s)
    if m:
        return m.group(1), m.group(2), m.group(3)
    parts = s.split()
    return (parts[0], "", "") if parts else ("", "", "")


def _updates(d, _q):
    count = int(d.get("pending_count") or 0)
    if not count:
        return "Sistemin güncel, bekleyen paket yok."
    crit_raw = d.get("critical_pending") or []
    sample_raw = d.get("pending_sample") or []
    struct_raw = d.get("structured_updates") or []

    ver_by_name: dict[str, tuple[str, str]] = {}
    for entry in list(struct_raw) + list(crit_raw) + list(sample_raw):
        nm, ov, nv = _parse_pending_entry(entry)
        if nm and ov and nv and nm not in ver_by_name:
            ver_by_name[nm] = (ov, nv)

    names = list(dict.fromkeys(str(x).split()[0] for x in crit_raw if str(x).strip()))[:4]
    text = f"{count} paket güncelleme bekliyor."
    rest = list(dict.fromkeys(str(x).split()[0] for x in sample_raw if str(x).strip()))
    rest = [n for n in rest if n not in names][:4]
    if names:
        text += f" Önemli olanlar: {_list(names)}."
    elif rest:
        text += " Aralarında çekirdek, ekran kartı sürücüsü veya temel sistem paketi yok."
    if rest:
        text += f" {'Diğerlerinden' if names else 'Bekleyenlerden'} bazıları: {_list(rest)}."
    shown_order = [*names, *rest][:5]
    ver_pairs = [f"{n} ({ver_by_name[n][0]} → {ver_by_name[n][1]})" for n in shown_order if n in ver_by_name]
    if ver_pairs:
        text += f" Sürüm farkları: {', '.join(ver_pairs)}."
    need_reboot = bool(d.get("reboot_required")) or any(
        n == "linux" or n.startswith(("linux-", "systemd", "glibc", "nvidia", "mesa", "amd-ucode", "intel-ucode"))
        for n in names
    )
    need_session = bool(d.get("session_restart_recommended"))
    if need_reboot:
        text += " Çekirdek veya temel sistem bileşenleri için güncelleme sonrası yeniden başlatma gerekir."
    elif need_session:
        text += " Masaüstü veya ses bileşenleri için oturumu yeniden başlatma önerilir."
    return text + " Henüz bir şey kurmadım."


def _cleanup(d, _q):
    parts = [(d.get("pacman_cache_bytes"), "paket önbelleği"), (d.get("user_cache_bytes"), "uygulama önbelleği"), (d.get("trash_bytes"), "Çöp Kutusu")]
    parts = [(float(b), name) for b, name in parts if b and float(b) >= 100 * 2**20]
    orphans = int(d.get("orphan_count") or 0)
    if not parts and not orphans:
        return "Temizlenecek kayda değer bir şey görünmüyor."
    text = ""
    if parts:
        text = f"En fazla {_n(sum(b for b, _ in parts) / 2**30)} GiB yer açılabilir: " + _list(
            [f"{name} {_n(b / 2**30, 1)} GiB" for b, name in sorted(parts, reverse=True)]) + "."
    if orphans:
        text += f" Artık kullanılmayan {orphans} paket de var."
    return (text + " Henüz hiçbir şey silmedim.").strip()


def _processes(d, query):
    rows = [r for r in d.get("grouped_processes") or [] if r.get("name")]
    if not rows or re.search(r"\bcpu|islemci", _fold(query)):
        return ""
    top = [f"{r['name']} ({_n(r.get('pss_mib') or r.get('rss_mib'))} MB)" for r in rows[:3]]
    used = (d.get("memory_breakdown") or {}).get("used_percent")
    return f"Belleği en çok {_list(top)} kullanıyor." + (f" Toplam belleğin yüzde {_n(used)} kadarı dolu." if used else "")


def _drive_health(d, _q):
    out = []
    for r in d.get("drives") or []:
        if not (r.get("smart_available") and r.get("critical_warning_clean") and not r.get("media_errors")):
            return str(d.get("spoken_text") or "")
        out.append(f"{r.get('model') or 'Diskin'} sağlıklı" + (
            f"; ömrünün yaklaşık yüzde {_n(r['wear_percentage_used'])} kadarı kullanılmış" if r.get("wear_percentage_used") is not None else "") + (
            f", sıcaklığı {_n(r['temperature_c'])} derece" if r.get("temperature_c") else "") + ".")
    return " ".join(out)


def _doctor(d, _q):
    rows = d.get("checks") or []
    bad = [r for r in rows if r.get("state") in ("failed", "warning")]
    yours = [str(r.get("title_tr")) for r in rows if r.get("state") == "owner_action"]
    untested = sum(r.get("state") == "not_tested" for r in rows)
    text = " ".join(f"{r.get('title_tr')}: {r.get('detail_tr')}" for r in bad[:3]) if bad else "Yaver'in denetlenen bölümlerinde arıza yok."
    if yours:
        text += f" Senin tamamlaman gerekenler: {_list(yours)}."
    return text + (f" {untested} bölüm henüz denenmedi." if untested else "")


def _power(d, _q):
    active = (d.get("power") or d).get("active_profile")
    label = {"performance": "performans", "balanced": "dengeli", "power-saver": "güç tasarrufu"}.get(active, active)
    return f"Güç profili şu anda {label}." if label else ""


def _apps(d, _q):
    names = list(dict.fromkeys(str(r.get("name")) for r in d.get("items") or [] if r.get("name")))
    total = int((d.get("totals") or {}).get("desktop_entries") or 0)
    if not names:
        return ""
    return (f"Sistemde {total} uygulama kurulu. " if total else "") + f"Bazıları: {_list(names[:12])}."


_WELL_KNOWN = (("linux", "Linux çekirdeği"), ("nvidia", "NVIDIA sürücüsü"), ("mesa", "Mesa grafik sürücüleri"), ("plasma", "KDE Plasma"),
               ("kwin", "KDE Plasma"), ("systemd", "systemd"), ("glibc", "glibc"), ("firefox", "Firefox"), ("brave", "Brave"),
               ("steam", "Steam"), ("pipewire", "PipeWire"), ("openssl", "OpenSSL"), ("python", "Python"))


def _known_names(names: list[str]) -> list[str]:
    found = [label for key, label in _WELL_KNOWN for n in names
             if n == key or n.startswith(key + "-") and not n.startswith(("linux-firmware", "linux-api", "python-"))]
    return list(dict.fromkeys(found))


def package_answer(operation: str, d: Any, security: dict[str, Any] | None = None) -> str:
    """Result of a finished package operation. `security` is the advisory comparison, None while it is still running."""
    rows = [r for r in (d.get("changes") or [] if isinstance(d, dict) else []) if r.get("name")]
    if not rows or d.get("success") is not True or operation not in ("update", "install"):
        return ""
    names = [str(r["name"]) for r in rows]
    if operation == "install":
        return f"{_list([n for n in names if any(r['name'] == n and not r.get('old') for r in rows)][:3] or names[:3])} kuruldu."
    known = _known_names(names)
    text = f"Güncelleme tamamlandı, {len(rows)} paket yenilendi." + (f" Öne çıkanlar: {_list(known[:4])}." if known else "")
    if security is not None:
        closed, still = security.get("closed") or [], security.get("open") or []
        if not security.get("checked"):
            text += " Bilinen güvenlik açıklarının kapanıp kapanmadığını şu an doğrulayamadım."
        elif closed or still:
            if closed:
                text += f" Bilinen güvenlik açığı kapanan paketler: {_list(closed[:4])}."
            if still:
                text += f" Şu paketlerde bilinen açık hâlâ duruyor: {_list(still[:4])}."
        else:
            text += " Güncellenen paketlerde bilinen bir güvenlik açığı görünmüyor."
    if d.get("reboot_recommended") or "Linux çekirdeği" in known:
        text += " Tamamının devreye girmesi için uygun bir zamanda bilgisayarı yeniden başlat."
    return text


_ANSWERS = {
    "disk.usage": _disk, "system.check_updates": _updates, "packages.inspect_cleanup": _cleanup,
    "system.processes_inspect": _processes, "system.storage_health": _drive_health, "yaver.doctor": _doctor,
    "admin.inspect_state": _power, "packages.software_inventory": _apps,
}


def chat_answer(capability: str, data: Any, query: str = "") -> str:
    """A short spoken-style answer from the verified fields; '' when this result has no such form."""
    build = _ANSWERS.get(str(capability or ""))
    if build is None or not isinstance(data, dict) or data.get("ok") is False:
        return ""
    try:
        return build(data, query).strip()
    except (KeyError, TypeError, ValueError):
        return ""
