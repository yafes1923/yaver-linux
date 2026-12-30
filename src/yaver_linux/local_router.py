"""Shared deterministic local capability router (provider-independent, zero AI quota, zero local LLM).

Routes read-only local operations (cleanup inspection, stored-memory recall/search,
storage health, process inspection, installed software inventory, power profile
inspection, Yaver self-health, and local system telemetry) directly to Yaver's
verified local services so they remain 100% usable even when ALL AI providers are
disconnected, unauthenticated, or quota-limited.

Design invariants:
- Compositional domain-stem × intent-class classification (NO brittle question-specific
  sentence regexes and NO local LLM).
- Strictly read-only (R0): never executes mutations, deletions, or installs automatically.
- Never hijacks general knowledge, coding, writing, comparisons, web research, or
  multi-step reasoning requests.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any

from .local_system import classify_local_query, classify_local_time_date, has_second_request
from .request_shape import analyze_request
from .memory_store import fold


@dataclass(frozen=True)
class LocalRoute:
    capability: str
    params: dict[str, Any]
    domain: str = "system"


# Broad AI-reasoning / mutating / web-research guards that must NOT be hijacked by read-only local routing.
_AI_ONLY_VERBS = re.compile(
    r'\b(?:'
    r'karsilastir\w*|vs\b|fark(?:i|lari|li)?|hangisi\s+daha|daha\s+iyi|tavsiye|oner\w*|'
    r'nasil\s+(?:cozulur|duzeltilir|kurulur|yapilir|yazilir|calisir|temizlenir|silinir|degistirilir)|'
    r'ne\s+ise\s+yarar|ne\s+demek|acikla\w*|anlat\w*|ozetle\w*|cevir\w*|'
    r'kod\s+yaz|betik\s+yaz|uygulama\s+yap|olustur\w*|duzenle\w*|degistir\w*|'
    r'internette|webde|arastir\w*|haber\w*|gundem\w*|fiyat\w*|satin\s+al\w*|'
    r'guncelle\w*|kur\b|yukle\b|indir\b|baslat\b|durdur\b|kapat\b|yeniden\s+baslat'
    r')\b'
)

# Mutating cleanup verbs (when used imperatively rather than as passive adjectives like "silinebilecek/temizlenecek").
_MUTATING_CLEANUP_RE = re.compile(
    r'\b(?:sil|silsene|sil\s+bunlari|temizle|temizlesene|bosalt|kaldir|yok\s+et)\b'
)

# Domains that must NEVER be misrouted to package/cache cleanup inspection
# (e.g. "gereksiz çalışan servisler", "gereksiz süreçler", "gereksiz başlangıç uygulamaları").
_NON_CLEANUP_DOMAIN_RE = re.compile(
    r'\b(?:'
    r'servis\w*|daemon\w*|systemd\w*|birim\w*|timer\w*|zamanlayici\w*|'
    r'surec\w*|islem\w*|otomatik\s+basla\w*|startup|arka\s+plan\w*|'
    r'port\w*|ag\s+\w*|internet\w*|gpu\w*|ekran\s+kart\w*|cpu\w*|islemci\w*|'
    r'ram\w*|bellek\w*|cekirdek\w*|kernel\w*|surucu\w*|driver\w*|'
    r'hata\w*|log\w*|gunluk\w*|cokus\w*|cokme\w*'
    r')\b'
)

# Detailed SMART / wear cues that benefit from Root privileged smart_nvme when a model is connected.
_DETAILED_SMART_RE = re.compile(
    r'\b(?:detay\w*|ayrinti\w*|kapsamli|omur\w*|wear|tbw|yazilan|medya\s+hata\w*|yedek\s+alan|tam\s+smart|smartctl)\b'
)

# Turkish stopwords & meta-words stripped when extracting topic keywords for memory search.
_MEMORY_STOPWORDS = frozenset({
    'ben', 'beni', 'bana', 'benim', 'benimle', 'sen', 'sana', 'seni', 'senin', 'biz', 'bizim',
    'bu', 'su', 'o', 'bir', 've', 'veya', 'ile', 'icin', 'gibi', 'gore', 'kadar', 'daha', 'cok',
    'ne', 'neyi', 'neler', 'neleri', 'nasil', 'hangi', 'hangisi', 'nerede', 'ne zaman', 'mi', 'mu',
    'var', 'yok', 'olan', 'olarak', 'ilgili', 'hakkinda', 'uzerine', 'konusunda', 'dair',
    'hatirla', 'hatirlat', 'hatirliyorsun', 'hatirlamani', 'hatirlaman', 'hatirlar', 'hatirladin',
    'hafiza', 'hafizam', 'hafizamda', 'hafizanda', 'hafizana', 'hafizadan',
    'not', 'notlar', 'notlarim', 'notlarimda', 'notlarimi', 'notlarda', 'almistin', 'aldin',
    'kaydet', 'kayitli', 'kaydettin', 'kaydetmistin', 'kaydetmeni', 'kaydettir', 'kaydettirmistim',
    'soyle', 'soyledim', 'soylemistim', 'demistim', 'dedim', 'yazmistim', 'yazdim', 'vermistim',
    'biliyorsun', 'bilgi', 'bilgiler', 'taniyor', 'taniyorsun', 'goster', 'listele', 'oku', 'bak',
    'once', 'daha', 'gecen', 'az', 'son', 'jarvis', 'yaver', 'lutfen', 'acaba', 'mısın', 'misin', 'musun',
})


def _tokens(text: str) -> list[str]:
    q = fold(text).replace("'", " ").replace("’", " ")
    return [tok for tok in re.findall(r'[a-z0-9_.-]+', q) if tok]


_INSTALLED_ADJ_RE = re.compile(r'^(?:kurulu|yuklu)(?:lar|ler)?(?:i|in|ini|da|de)?$')
_INSTALLED_QUESTION_RE = re.compile(
    r'^(?P<pkg>[a-z0-9][a-z0-9+._-]{1,40})(?:\s+(?:paketi|uygulamasi|programi))?'
    r'(?:\s+(?:bilgisayarimda|sistemimde|sistemde|bende))?\s+(?:kurulu|yuklu)\s+mu\w*$'
)


def _has_stem(tokens: list[str], stems: tuple[str, ...]) -> bool:
    return any(tok.startswith(st) for tok in tokens for st in stems)


def _extract_memory_topic_terms(text: str) -> list[str]:
    """Extract meaningful subject terms from a natural Turkish memory-recall question."""
    raw_q = fold(text).replace("'", " ").replace("’", " ")
    # Split compound Turkish possessive/instrumental suffixes lightly (e.g. "hatasiyla" -> "hata")
    out: list[str] = []
    for tok in re.findall(r'[a-z0-9_.-]+', raw_q):
        if len(tok) < 3 or tok in _MEMORY_STOPWORDS:
            continue
        if any(tok.startswith(meta) for meta in (
            'hatirla', 'hafiza', 'kaydet', 'kayitli', 'soylemis', 'soyledi', 'demist',
            'notlar', 'aklin', 'biliyor', 'taniyor', 'unutm', 'hakkim', 'beniml',
        )):
            continue
        # Strip multi-char Turkish inflection suffixes while preserving root words like "klavye"
        base = re.sub(r'(?:siyla|siyle|yla|yle|lari|leri|ndan|nden|inda|inde|dan|den|tan|ten|nin|nun|in|un|im|um|si|su|yi|yu)$', '', tok)
        term = base if len(base) >= 3 else tok
        if term not in _MEMORY_STOPWORDS and term not in out:
            out.append(term)
    return out[:6]


# Paths and file names are the objects of a file task, never routing words: "/var/lib" is not
# "var mı?" and "cop-listesi.txt" is not a trash question.
_PATH_OR_FILE_RE = re.compile(
    r"(?:(?<=\s)|^)(?:~|\.{1,2})?/[^\s,;]+"
    r"|\b[\w-]+\.(?:md|txt|pdf|docx?|odt|ods|html?|csv|xlsx?|png|jpe?g|webp|json|ya?ml|py|sh|log|conf|zip|tar|gz)\b",
    re.I,
)


def _is_compound_request(raw: str) -> bool:
    """Several sentences/clauses or a named file/path: a task, not a one-line state question.
    The local routes answer one plain question; a compound message needs the model's reading."""
    if _PATH_OR_FILE_RE.search(raw):
        return True
    sentences = [part for part in re.split(r"[.!?;:]+(?:\s+|$)", raw.strip()) if part.strip()]
    return len(sentences) >= 2


def classify_local_capability(
    text: str,
    *,
    provider_connected: bool = False,
    mode_is_root: bool = False,
) -> LocalRoute | None:
    """Classify a natural Turkish user utterance into a deterministic local R0 capability route."""
    if not text or not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw or len(raw) > 220 or raw.startswith('/'):
        return None
    q = fold(_PATH_OR_FILE_RE.sub(" ", raw)).replace("'", " ").replace("’", " ").strip(' ?!.,')
    q = re.sub(r'^yaver[, ]+', '', q).strip()
    if not q:
        return None
    toks = _tokens(q)
    if not toks:
        return None

    # A message that leans on earlier turns ("aynı PDF'e ekle", "onu da kur", "peki ya diğerleri")
    # is the model's: no deterministic rule can resolve what it refers to.
    shape = analyze_request(raw)
    if shape.follow_up:
        return None
    # A multi-sentence task or one naming files/paths is read by the model when one is connected.
    if provider_connected and _is_compound_request(raw):
        return None

    # 0. Plain local R0 time/date queries ("saat kaç", "bugün tarih ne", "ayın kaçı", "hangi gündeyiz")
    # Evaluated before hardware/cleanup routes; cities/timezones/events/compounds always return None -> model.
    td_match = classify_local_time_date(raw)
    if td_match is not None:
        return LocalRoute(capability=td_match[0], params=dict(td_match[1]), domain="system")

    # 1. Stored-memory recall & topic-filtered memory search (evaluated BEFORE _AI_ONLY_VERBS
    # because memory recall questions often mention past commands/errors like "klavye hatası"!)
    has_memory_domain = (
        _has_stem(toks, ('hatirla', 'hafiza', 'aklin', 'kaydetti', 'kayitli', 'notlar'))
        or ('not' in toks and _has_stem(toks, ('almist', 'aldin', 'tutt', 'tutmus', 'yazmist', 'var')))
    )
    has_recall_cue = (
        _has_stem(toks, ('ne', 'neyi', 'neler', 'hangi', 'goster', 'listele', 'soylemis', 'soyledig', 'demist', 'almist', 'yazmist', 'biliyor', 'var', 'taniyor'))
        or '?' in raw
    )
    # Exclude explicit save/forget commands (those belong to remember_intent / forget_intent)
    is_save_or_forget = bool(re.search(
        r'\b(?:bunu\s+(?:hatirla|unut|kaydet)|aklinda\s+tut|hafizana\s+(?:kaydet|ekle)|unut\b|not\s+al\b|hatirla\s*:)\b',
        q,
    ))
    # "notlar_b klasöründe aynı dosya var mı?", "notlar.txt dosyasında ne yazıyor?": files named "notlar", not Yaver's memory.
    about_files = (_has_stem(toks, ('klasor', 'dizin', 'dosya', 'belge'))
                   and not _has_stem(toks, ('hatirla', 'hafiza', 'aklin', 'kaydetti')))
    if has_memory_domain and not about_files and has_recall_cue and not is_save_or_forget and not re.search(r'\b(?:sil|temizle)\b', q):
        # Also distinguish "şifremi hatırla" / general knowledge ("tarihi hatırla") from Yaver's own memory
        self_or_memory_anchor = (
            _has_stem(toks, ('hafiza', 'notlar', 'kaydetti', 'kayitli', 'aklin', 'soylemis', 'demist', 'almist', 'yazmist', 'hatirlaman', 'benim', 'hakkim', 'sana', 'bana'))
            or bool(re.search(r'\b(?:ne\s+hatirliyorsun|neler\s+hatirliyorsun|beni\s+taniyor)\b', q))
        )
        if self_or_memory_anchor:
            topic_terms = _extract_memory_topic_terms(raw)
            return LocalRoute(
                capability="memory.recall",
                params={"topic_terms": topic_terms, "raw_query": raw},
                domain="memory",
            )

    # Guard against hijacking AI-reasoning / web-research / mutating requests, including
    # conditional ("kurulursa"), negated ("kurma"), planned ("kurmayı düşünüyorum") and polite
    # ("kurar mısın") action requests: the model can preview without acting.
    if _AI_ONLY_VERBS.search(q) or shape.shaped_action:
        return None

    # Single installed-or-not question about one named app/package ("htop kurulu mu?").
    installed_q = _INSTALLED_QUESTION_RE.match(q)
    if installed_q:
        return LocalRoute(capability="packages.discover_sources",
                          params={"query": installed_q.group("pkg")}, domain="system")

    # 2. Cleanup / waste / cache / orphan package inspection (strictly read-only!)
    # Require explicit storage/cache/package/waste nouns (NEVER match generic "bilgisayar"/"sistem" + "gereksiz"
    # when the user is asking about services, processes, startup units, logs, or hardware!).
    has_cleanup_domain = (
        not _NON_CLEANUP_DOMAIN_RE.search(q)
        # "Birini çöpe at" sends something there (often what the last answer was about); it does not ask what can be cleaned.
        and not re.search(r'\bcop(?:e|\s+kutusuna)\b', q)
        and _has_stem(toks, ('gereksiz', 'kalinti', 'artik', 'yetim', 'orphan', 'onbellek', 'cache', 'temizlik', 'temizlen', 'cop'))
        and _has_stem(toks, ('dosya', 'paket', 'alan', 'yer', 'disk', 'cache', 'onbellek', 'yetim', 'orphan', 'cop', 'kalinti', 'artik', 'temizlik', 'temizlen', 'flatpak'))
    )
    has_inspect_cue = (
        _has_stem(toks, ('kontrol', 'bak', 'incele', 'goster', 'listele', 'tara', 'durum', 'var', 'neler', 'ne', 'kac', 'kadar', 'hangi', 'aktif', 'nasil'))
        or '?' in raw
    )
    several = provider_connected and has_second_request(raw)
    if has_cleanup_domain and has_inspect_cue and not several and not _MUTATING_CLEANUP_RE.search(q):
        filesystem_scope = _has_stem(toks, (
            'dosya', 'klasor', 'dizin', 'masaustu', 'indirilen', 'belgeler', 'test', 'deneme', 'gecici',
        ))
        if filesystem_scope and provider_connected:
            return None
        return LocalRoute(capability="packages.inspect_cleanup", params={}, domain="system")

    # 3. Existing local system telemetry (CPU/GPU/RAM/Disk/Temps/Fans/OS/Kernel/Network/Summary)
    sys_match = classify_local_query(raw)
    if sys_match is not None:
        return LocalRoute(capability=sys_match[0], params=dict(sys_match[1]), domain="system")
    if several:
        return None  # the routes below answer one question only

    # 4. SSD / NVMe SMART storage health (read-only)
    # Never hijack compound/conceptual interpretation questions ("normal mi?", "ne anlama gelir?", 2+ questions)
    # when an AI provider is connected; also defer detailed SMART/wear/TBW in Root mode to smart_nvme.
    if _has_stem(toks, ('ssd', 'nvme', 'disk', 'depolama')) and _has_stem(toks, ('saglik', 'saglig', 'omur', 'wear', 'smart', 'bozukluk')):
        if provider_connected and (
            raw.count('?') >= 2
            or re.search(r'\b(?:normal\s+mi|ne\s+demek|ne\s+anlama|yorumla\w*|acikla\w*|kesinlikle|garanti|unsafe_shutdown\w*|passed)\b', q)
        ):
            return None
        if provider_connected and mode_is_root and _DETAILED_SMART_RE.search(q):
            return None
        return LocalRoute(capability="system.storage_health", params={}, domain="system")

    # 5. Top CPU/RAM consuming processes (read-only)
    if _has_stem(toks, ('islem', 'surec', 'uygulama', 'program')) and _has_stem(toks, ('en', 'cok', 'fazla', 'yuksek')) and _has_stem(toks, ('ram', 'bellek', 'cpu', 'islemci', 'tuketen', 'kullanan', 'yiyen', 'harca')):
        return LocalRoute(capability="system.processes_inspect", params={"group_only": True, "limit": 12}, domain="system")

    # 6. Installed software inventory (read-only). "kurulu/yüklü" must be the adjective itself, not a
    # verb form ("kurulursa", "yüklenirse", "kurulacak"), and an install/preview request goes to the model.
    installed_adjective = any(_INSTALLED_ADJ_RE.match(tok) for tok in toks)
    if (
        installed_adjective
        and _has_stem(toks, ('uygulama', 'paket', 'program', 'yazilim'))
        and has_inspect_cue
    ):
        return LocalRoute(capability="packages.software_inventory", params={"limit": 25}, domain="system")

    # 7. Current power profile inspection (read-only)
    if _has_stem(toks, ('guc', 'enerji')) and _has_stem(toks, ('profil', 'modu', 'mod')) and has_inspect_cue:
        return LocalRoute(capability="admin.inspect_state", params={"kind": "power"}, domain="system")

    # 8. Yaver self-health / doctor (read-only)
    if ('yaver' in toks or 'yaver' in _tokens(raw) or 'jarvis' in toks or 'jarvis' in _tokens(raw)) and _has_stem(toks, ('saglik', 'saglig', 'doctor', 'tani', 'tanila', 'durum', 'kontrol')):
        return LocalRoute(capability="yaver.doctor", params={}, domain="system")

    return None


def format_cleanup_inspection_answer(data: dict[str, Any], *, disk_hogs: dict[str, Any] | None = None) -> tuple[str, str]:
    """Render deterministic cleanup inspection data as a concise Turkish answer + `yaver-card`."""
    orphans = list(data.get("orphans") or ())
    pkg_gib = float(data.get("pacman_cache_gib") or 0.0)
    pkg_files = int(data.get("pacman_cache_files") or 0)
    user_gib = float(data.get("user_cache_gib") or 0.0)
    unused_fp = list(data.get("unused_flatpaks") or ())
    top_caches = list(data.get("top_user_caches") or ())

    reclaimable_bits = []
    if pkg_gib >= 0.5:
        reclaimable_bits.append(f"pacman paket önbelleği ({pkg_gib:.2f} GiB)".replace(".", ","))
    if user_gib >= 0.5:
        reclaimable_bits.append(f"kullanıcı uygulama önbelleği ({user_gib:.2f} GiB)".replace(".", ","))
    if orphans:
        reclaimable_bits.append(f"{len(orphans)} yetim paket")
    if unused_fp:
        reclaimable_bits.append(f"{len(unused_fp)} kullanılmayan Flatpak çalışma zamanı")

    if reclaimable_bits:
        lead = (
            "Evet, salt okunur kontrolde temizlik adayı alanlar bulundu: "
            + ", ".join(reclaimable_bits)
            + ". Güvenlik gereği hiçbir dosya veya paket otomatik silinmedi."
        )
    else:
        lead = "Sistemde göze çarpan büyük bir gereksiz önbellek veya yetim paket birikimi görünmüyor (salt okunur kontrol)."

    items = [
        {
            "label": "Pacman paket önbelleği",
            "value": f"{pkg_gib:.2f} GiB ({pkg_files} dosya · güvenli temizlikte son 2 sürüm korunur)".replace(".", ","),
            "tone": "warning" if pkg_gib >= 5.0 else "neutral",
        },
        {
            "label": "Kullanıcı önbelleği (~/.cache)",
            "value": f"{user_gib:.2f} GiB".replace(".", ",") + (
                " · En büyükler: " + ", ".join(f"{c['name']} ({c['mib']} MiB)" for c in top_caches[:4])
                if top_caches else ""
            ),
            "tone": "warning" if user_gib >= 3.0 else "neutral",
        },
        {
            "label": "Yetim (orphan) paketler",
            "value": f"{len(orphans)} paket ({', '.join(orphans[:8])}{'…' if len(orphans) > 8 else ''})" if orphans else "0 paket",
            "tone": "info" if orphans else "success",
        },
        {
            "label": "Kullanılmayan Flatpak",
            "value": f"{len(unused_fp)} çalışma zamanı" if unused_fp else "0",
            "tone": "info" if unused_fp else "success",
        },
    ]
    if isinstance(disk_hogs, dict):
        if disk_hogs.get("trash_summary"):
            items.append({"label": "Çöp Kutusu", "value": str(disk_hogs["trash_summary"]), "tone": "neutral"})
        if disk_hogs.get("journal_summary"):
            items.append({"label": "Sistem günlükleri (journal)", "value": str(disk_hogs["journal_summary"]), "tone": "neutral"})

    card = {
        "title": "Gereksiz Dosya ve Önbellek İncelemesi",
        "subtitle": "Salt okunur analiz · Otomatik silme yapılmaz",
        "tone": "warning" if (pkg_gib >= 5.0 or user_gib >= 3.0 or orphans) else "success",
        "badge": "Temizlik Adayı Var" if reclaimable_bits else "Temiz",
        "summary": "İstersen seçtiğin bir yetim paketi kaldırmak için adını söyleyebilirsin; kişisel veriler ve paylaşılan bağımlılıklar korunur.",
        "items": items,
    }
    full = lead + "\n\n```yaver-card\n" + json.dumps(card, ensure_ascii=False) + "\n```"
    return full, lead
