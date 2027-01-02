"""Turkish normalization, light stemming, and zero-RAM synset expansion for Learning FTS5."""
from __future__ import annotations

import re

from .. import _native

_TR_FOLD_MAP = str.maketrans({
    "İ": "i",
    "I": "i",
    "ı": "i",
    "Ş": "s",
    "ş": "s",
    "Ğ": "g",
    "ğ": "g",
    "Ü": "u",
    "ü": "u",
    "Ö": "o",
    "ö": "o",
    "Ç": "c",
    "ç": "c",
})

_TR_SUFFIXES = (
    "larindan", "lerinden", "larinda", "lerinde", "larimiz", "lerimiz",
    "lariniz", "leriniz", "larina", "lerine", "larini", "lerini",
    "makla", "mekle", "maktan", "mekten", "madan", "meden",
    "dikca", "dikce", "tikca", "tikce", "dugu", "tugu",
    "umdeki", "imdeki", "indeki", "undaki", "sindan", "sinden",
    "sinda", "sinde", "sini", "sunu", "daki", "deki", "taki", "teki",
    "yarak", "yerek", "miyor", "muyor", "iyor", "uyor", "yor",
    "lara", "lere", "lari", "leri", "lar", "ler",
    "ndan", "nden", "dan", "den", "tan", "ten",
    "nda", "nde", "da", "de", "ta", "te",
    "nin", "nun", "ini", "unu", "in", "un",
    "sin", "sun", "mis", "mus", "dik", "duk", "tik", "tuk",
    "lik", "luk", "ci", "cu", "li", "lu", "siz", "suz",
    "mak", "mek", "yup", "yip", "ma", "me", "yi", "yu", "ya", "ye",
    "im", "um", "iz", "uz", "si", "su", "ni", "nu",
)

_TR_STOPWORDS = frozenset({
    "ve", "veya", "ile", "icin", "gibi", "daha", "cok", "bir", "bu", "su", "o",
    "ama", "fakat", "ancak", "da", "de", "mi", "mu", "ne", "nasil", "neden",
    "kadar", "sonra", "once", "olan", "olarak", "uzere", "her", "tum", "hepsi",
    "bana", "beni", "benim", "sen", "senin", "biz", "bize", "var", "yok",
    "yap", "et", "ol", "ver", "al", "gel", "git", "bak", "gor", "sor",
    "the", "and", "for", "with", "that", "this", "from", "into", "over",
})

# Domain-aligned Turkish <-> technical synonym groups (zero external models, zero RAM overhead)
_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("sicaklik", "isinma", "termal", "derece", "fan", "sogutma", "thermal", "temp"),
    ("bellek", "ram", "hafiza", "swap", "oom", "memory"),
    ("islemci", "cpu", "cekirdek", "yuk", "processor"),
    ("ekran", "goruntu", "monitor", "cozunurluk", "wayland", "kwin", "display", "screen"),
    ("ekran_karti", "gpu", "radeon", "amd", "vulkan", "mesa", "radv", "grafik"),
    ("disk", "ssd", "nvme", "depolama", "smart", "asinma", "storage", "alan"),
    ("dosya", "belge", "klasor", "dizin", "pdf", "dokuman", "file", "files", "document", "read", "write", "oku", "yaz"),
    ("tablo", "elektronik_tablo", "hesap_tablosu", "ods", "csv", "xlsx", "spreadsheet", "office"),
    ("tarayici", "browser", "web", "site", "sayfa", "playwright", "brave", "firefox", "chromium"),
    ("ses", "mikrofon", "hoparlor", "tts", "stt", "pipewire", "konusma", "piper", "pocket", "whisper", "audio"),
    ("ag", "internet", "baglanti", "wifi", "dns", "port", "soket", "network"),
    ("paket", "guncelleme", "kurulum", "pacman", "cachyos", "arch", "flatpak", "aur", "package", "packages", "yazilim"),
    ("servis", "hizmet", "systemd", "daemon", "arkaplan", "service", "services", "surec", "process", "processes"),
    ("guvenlik", "guardian", "tehdit", "zararli", "antivirus", "karantina", "yara", "clamav", "security"),
    ("parola", "sifre", "kwallet", "anahtar", "cerez", "cookie", "kimlik", "password"),
    ("pencere", "uygulama", "odak", "tikla", "yaz", "kaydir", "atspi", "dbus", "portal", "window", "windows", "desktop", "masaustu"),
    ("hesap", "hesap_makinesi", "kcalc", "matematik", "carp", "topla"),
    ("oyun", "gaming", "steam", "proton", "lutris", "mangohud", "gamemode", "fps"),
    ("derleme", "compile", "build", "cargo", "rustc", "gcc", "clang", "ninja", "cmake", "pytest"),
    ("hata", "ariza", "cokme", "coredump", "journal", "gunluk", "log", "error", "crash"),
    ("kota", "limit", "sinir", "abonelik", "codex", "gemini", "acp", "quota"),
    ("yedek", "geri_al", "geri_don", "snapper", "snapshot", "rollback", "backup"),
    ("otomasyon", "zamanlayici", "hatirlatici", "gorev", "timer", "schedule", "automation"),
    ("hiz", "performans", "gecikme", "latency", "yavas", "darbogaz", "speed"),
    ("kisaltma", "ozet", "kisa", "sade", "brief", "summary"),
    ("renk", "tema", "koyu", "siyah", "acik", "obsidian", "theme", "simge", "ikon", "duvar", "panel"),
    ("izin", "onay", "yetki", "polkit", "root", "advice", "permission"),
    ("alternatif", "yerine", "muadil", "karsilik", "windows", "program"),
    ("photoshop", "gimp", "krita", "illustrator", "inkscape", "grafik", "fotograf"),
    ("word", "excel", "powerpoint", "office", "ofis", "libreoffice", "onlyoffice"),
    ("winrar", "7zip", "arsiv", "rar", "zip", "ark", "okular"),
    ("bluetooth", "bt", "kulaklik", "gamepad", "kol"),
    ("firewall", "ufw", "firewalld", "guvenlik_duvari", "port"),
    ("wine", "bottles", "proton", "exe", "heroic", "lutris"),
    ("temizlik", "gereksiz", "onbellek", "cache", "yetim", "orphan", "cop"),
)

_SYNONYM_INDEX: dict[str, tuple[str, ...]] = {}
for _grp in _SYNONYM_GROUPS:
    _norm_grp = tuple(dict.fromkeys(w.replace("_", " ").split()[0] for w in _grp if len(w) >= 2))
    for _w in _norm_grp:
        existing = _SYNONYM_INDEX.get(_w, ())
        _SYNONYM_INDEX[_w] = tuple(dict.fromkeys([*existing, *(x for x in _norm_grp if x != _w)]))


def normalize_turkish_text(text: str) -> str:
    """Fold Turkish characters to ASCII lowercase while normalizing whitespace."""
    s = str(text or "").strip().translate(_TR_FOLD_MAP).lower()
    s = re.sub(r"[^a-z0-9_.\-/:\s]", " ", s)
    return " ".join(s.split())


def turkish_light_stem(token: str) -> str:
    """Lightweight deterministic Turkish suffix stripper (no heavy NLP library)."""
    tok = normalize_turkish_text(token).strip()
    if len(tok) <= 3:
        return tok
    cur = tok
    for _ in range(2):
        changed = False
        for suf in _TR_SUFFIXES:
            if cur.endswith(suf) and (len(cur) - len(suf)) >= 3:
                cur = cur[: -len(suf)]
                changed = True
                break
        if not changed:
            break
    # Softened consonant normalization (e.g. sicaklig -> sicaklik, ag -> ak avoided for short stems)
    if len(cur) >= 5 and cur.endswith("g"):
        cur = cur[:-1] + "k"
    return cur


def tokenize_turkish(text: str) -> list[str]:
    native = _native.turkish_tokens(str(text or ""))
    if native is not None:
        return native
    folded = normalize_turkish_text(text)
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in re.findall(r"[a-z0-9]{2,}", folded):
        if raw in _TR_STOPWORDS:
            continue
        stem = turkish_light_stem(raw)
        for cand in (raw, stem):
            if len(cand) >= 2 and cand not in seen:
                seen.add(cand)
                tokens.append(cand)
    return tokens


def build_fts_search_text(*parts: str) -> str:
    """Build combined original-folded + light-stemmed token string for SQLite FTS5 indexing."""
    joined = " ".join(str(p or "") for p in parts if p)
    folded = normalize_turkish_text(joined)
    toks = tokenize_turkish(joined)
    if not toks:
        return folded
    return f"{folded} {' '.join(toks)}".strip()


def expand_turkish_query_synonyms(query: str, *, max_expansions: int = 14) -> list[str]:
    """Expand query tokens via domain synsets for high Turkish recall without embeddings."""
    folded = normalize_turkish_text(query)
    raw_tokens = [t for t in re.findall(r"[a-z0-9]{2,}", folded) if t not in _TR_STOPWORDS]
    orig_set: set[str] = set()
    for t in raw_tokens:
        orig_set.add(t)
        orig_set.add(turkish_light_stem(t))
    expansions: list[str] = []
    seen: set[str] = set(orig_set)
    for tok in raw_tokens:
        for cand in (tok, turkish_light_stem(tok)):
            for syn in _SYNONYM_INDEX.get(cand, ()):
                if syn not in seen:
                    seen.add(syn)
                    expansions.append(syn)
                    if len(expansions) >= max_expansions:
                        return expansions
    return expansions


_ADVISORY_TAG_RE = re.compile(
    r"<YAVER_LEARNING_ADVISORY\b[^>]*>.*?</YAVER_LEARNING_ADVISORY>",
    re.I | re.S,
)
_INTERNAL_BRACKET_START_RE = re.compile(
    r"\[(?:"
    r"Doğrulanmış\s+sistem\s+bağlamı|Dogrulanmis\s+sistem\s+baglami|"
    r"Doğrulanmış\s+yerel\s+donanım|Dogrulanmis\s+yerel\s+donanim|"
    r"Verified\s+system\s+context|Sistem\s+bağlamı|"
    r"Otomatik\s+bağlam|Yaver\s+bağlamı|"
    r"Kullanıcının\s+paylaşmayı\s+seçtiği|Kullanıcının\s+adı|"
    r"ARŞİV\s*/\s*HAFIZA|ARSIV\s*/\s*HAFIZA|"
    r"İZİNLİ\s+EKRAN\s+GÖZLEMİ|IZINLI\s+EKRAN\s+GOZLEMI|"
    r"YANIT\s+BİÇİMİ|YANIT\s+BICIMI|YANIT\s+DİLİ|YANIT\s+DILI"
    r")\b",
    re.I,
)
_ARCHIVE_TAIL_RE = re.compile(
    r"\n?\[(?:ARŞİV\s*/\s*HAFIZA|ARSIV\s*/\s*HAFIZA|İZİNLİ\s+EKRAN\s+GÖZLEMİ|IZINLI\s+EKRAN\s+GOZLEMI)\b.*",
    re.I | re.S,
)


def strip_internal_prompt_context(text: str, *, preserve_format: bool = False) -> str:
    """Remove internal Yaver system/archive/advisory annotations (including nested brackets) before UI/FTS5/skill matching."""
    cleaned = _ADVISORY_TAG_RE.sub(" ", str(text or ""))
    cleaned = _ARCHIVE_TAIL_RE.sub(" ", cleaned)
    # Strip balanced [...] internal blocks even when they contain nested Python lists like ['pacman']
    while True:
        m = _INTERNAL_BRACKET_START_RE.search(cleaned)
        if not m:
            break
        start = m.start()
        depth = 0
        end = len(cleaned)
        for idx in range(start, len(cleaned)):
            ch = cleaned[idx]
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    end = idx + 1
                    break
        cleaned = cleaned[:start] + " " + cleaned[end:]
    return cleaned.strip() if preserve_format else " ".join(cleaned.split()).strip()
