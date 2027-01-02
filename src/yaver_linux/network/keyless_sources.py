"""Anahtarsız resmî kaynaklar: her soru türü kendi açık API'sine gider.

Yalnız belgelenmiş herkese açık API'ler kullanılır; sayfa kazıma, robot denetimini aşma ya da sahte kimlik yoktur.
İstekler `web.request` ile yapılır: doğrulanmış HTTPS, yönlendirme izlenmez, özel ağ adresi ve büyük yanıt reddedilir.
429 yanıtında kaynağın istediği süre beklenir.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html
import json
import re
import threading
import time
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from ..time_format import TURKEY_TZ
from .ranking import _STOPWORDS, _token_matches, tokenize
from .relevance import build_technical_search_query, fold
from .web import request

MAX_BYTES = 600_000
_TURKISH_RE = re.compile(r"[çğışöüÇĞİŞÖÜ]")
_QUESTION_WORDS = _STOPWORDS | {
    "kim", "kimdir", "zaman", "nedeni", "anlami", "anlamina", "gelir", "gelmez", "gelmiyor", "calismiyor", "hakkinda",
    "bilgi", "ver", "anlat", "acikla", "ozellikleri", "kullanimi", "internetten", "internette", "ara", "arastir",
}
_SCHOLAR_WORDS = re.compile(
    r"\b(?:akademik|bilimsel)\s+(?:makale|calisma|yayin|arastirma)\w*|\bmakale(?:si|ler|leri)?\b|\bliteratur\w*|\barxiv\b|\bdoi\b|"
    r"\b(?:research|scientific|academic|journal)\s+(?:paper|article)s?\b|\bpapers?\b")
_TROUBLE_RE = re.compile(
    r"\b(?:hata\w*|sorun\w*|cozul\w*|coz\w*|nasil|calismiyor|acilmiyor|gelmiyor|yakalan\w*|ayarla\w*|yapilandir\w*|"
    r"error|failed|fix|how\s+to|exception|traceback|troubleshoot\w*)\b")
_END = r"(?:['’]\w+|[dt][ae])?\b"  # Linux'ta, linuxta
# Konu → Stack Exchange sitesi. İlk eşleşen kazanır.
_STACK_SITES = (
    ("askubuntu", r"\bk?ubuntu" + _END),
    ("unix", r"\b(?:linux|arch|cachyos|debian|fedora|pacman|systemd|btrfs|wayland|kde|plasma|pipewire|bash|grub|kernel|ssh)" + _END),
    ("stackoverflow", r"\b(?:python|java|javascript|typescript|rust|golang|php|sql|postgresql|sqlite|docker|css|html|react|nodejs|"
                      r"qt|pyside6?|pyqt\d?|asyncio|django|flask|kotlin|regex|git\s+(?:commit|push|pull|merge|rebase|branch|clone|stash))"
                      + _END + r"|\bc(?:\+\+|#)"),
)
_ARCHWIKI_RE = re.compile(r"\b(?:linux|arch|cachyos|pacman|systemd|btrfs|wayland|kde|plasma|pipewire|grub|nvidia)" + _END)
_QUAKE_RE = re.compile(r"\bdeprem\w*|\bearthquakes?\b")
_QUAKE_NOT_RE = re.compile(r"\b(?:nedir|neden|nasil|hazirlik|cantasi|sigorta\w*|yonetmelig\w*|bolgeleri|tarihi|1999|2023)\b")
_DEBIAN_RE = re.compile(r"\bdebian\w*")
_PACKAGE_RE = re.compile(r"\b(?:paket\w*|surum\w*|versiyon\w*|package|version)\b")
_RETRY: dict[str, float] = {}
_RETRY_LOCK = threading.Lock()


def _wait(host: str, seconds: float) -> None:
    with _RETRY_LOCK:
        _RETRY[host] = time.monotonic() + max(1.0, min(900.0, seconds))


def _json(url: str, *, timeout: float) -> Any:
    host = urlsplit(url).hostname or ""
    if time.monotonic() < _RETRY.get(host, 0.0):
        raise ValueError(f"{host} istek sınırında; beklenen süre dolmadı.")
    status, headers, raw = request(url, limit=MAX_BYTES, accept="application/json", timeout=timeout)
    if status in (429, 503):
        after = str(headers.get("retry-after") or "")
        _wait(host, float(after) if after.isdigit() else 60.0)
    if status != 200:
        raise ValueError(f"{host} yanıt vermedi (HTTP {status}).")
    data = json.loads(raw)
    if isinstance(data, dict) and isinstance(data.get("backoff"), int):  # Stack Exchange: bu kadar saniye bekle
        _wait(host, data["backoff"])
    return data


def _text(value: Any, limit: int = 260) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(value or ""))).split())[:limit]


def _hit(title: str, url: str, snippet: str, provider: str, *, published: str = "", official: bool = True) -> dict[str, Any]:
    return {
        "title": _text(title, 180), "url": url, "target_url": url, "snippet": _text(snippet, 300),
        "published": published, "published_source": "official_api" if published else "",
        "provider": provider, "search_engine": "official_api", "content_kind": "web", "is_official": official,
    }


def key_terms(query: str) -> list[str]:
    """The words that carry the subject: no question words, no case endings after an apostrophe."""
    words = re.findall(r"[\w.+#-]+(?:['’]\w+)?", str(query or ""))
    words = [re.split(r"['’]", w)[0].strip(".-") for w in words]
    return list(dict.fromkeys(w for w in words if len(w) > 1 and fold(w) not in _QUESTION_WORDS))


def _about(terms: list[str], text: str) -> bool:
    found = set(tokenize(text))
    return any(_token_matches(t, found) for term in terms for t in tokenize(term))


def search_wikipedia(query: str, *, language: str = "tr", limit: int = 4, timeout: float = 6.0) -> list[dict[str, Any]]:
    """Wikipedia articles with their opening text. The last edit is not a publication date, so none is given."""
    terms = key_terms(query)[:8]
    if not terms:
        return []
    lang = "tr" if str(language or "").lower().startswith("tr") or _TURKISH_RE.search(query) else "en"
    label = "Vikipedi" if lang == "tr" else "Wikipedia"

    def ask(text: str) -> list[dict[str, Any]]:
        data = _json(f"https://{lang}.wikipedia.org/w/api.php?" + urlencode({
            "action": "query", "generator": "search", "gsrsearch": text, "gsrlimit": max(1, min(6, limit)),
            "prop": "extracts", "exintro": 1, "explaintext": 1, "exlimit": "max", "exchars": 300,
            "format": "json", "formatversion": 2}), timeout=timeout)
        pages = (data.get("query") or {}).get("pages") or []
        return [p for p in sorted(pages, key=lambda p: p.get("index", 99)) if p.get("title")
                and _about(terms, f"{p['title']} {p.get('extract') or ''}")]

    pages = ask(" ".join(terms))
    if len(terms) > 1 and not any(_about(terms, p["title"]) for p in pages):
        # Every word was required; the article on the subject itself often lacks one of them.
        wider = ask(" OR ".join(terms))
        subject = next((t for t in terms if any(_about([t], p["title"]) for p in wider)), "")  # the subject comes first in the question
        wider = [p for p in wider if subject and _about([subject], p["title"])]
        pages = wider + [p for p in pages if p["title"] not in {w["title"] for w in wider}]
    return [_hit(f"{p['title']} — {label}", f"https://{lang}.wikipedia.org/wiki/{quote(p['title'].replace(' ', '_'))}",
                 p.get("extract") or "", label, official=False) for p in pages[:limit]]


def _english(query: str) -> str:
    """Technical names stay, Turkish problem words become one English word each."""
    words = build_technical_search_query(query).split()
    filler = {"failed", "troubleshooting", "locked", "lck", "issue", "problem", "troubleshoot", "arch", "linux"}
    kept = [w for w in words if fold(w) not in filler | _QUESTION_WORDS]
    if len(kept) > 2:
        kept = [w for w in kept if w != "error"]
    return " ".join((kept if len(kept) > 1 else words)[:6])


def stack_site(query: str) -> str:
    text = fold(query)
    return next((site for site, pattern in _STACK_SITES if re.search(pattern, text)), "") if _TROUBLE_RE.search(text) else ""


def search_stack_exchange(query: str, *, limit: int = 4, timeout: float = 6.0) -> list[dict[str, Any]]:
    """Answered questions and their best answers from the Stack Exchange API (keyless: 300 requests a day per address).

    The pages themselves refuse automated reading, so the answer text comes from the API too.
    """
    site = stack_site(query)
    if not site:
        return []
    data = _json("https://api.stackexchange.com/2.3/similar?" + urlencode({
        "order": "desc", "sort": "relevance", "title": _english(query), "site": site, "pagesize": 10}), timeout=timeout)
    rows = [r for r in data.get("items") or [] if r.get("is_answered") and str(r.get("link") or "").startswith("https://")][:limit]
    best: dict[int, str] = {}
    if rows:
        try:
            ids = ";".join(str(int(r["question_id"])) for r in rows)
            for a in _json(f"https://api.stackexchange.com/2.3/questions/{ids}/answers?" + urlencode({
                    "order": "desc", "sort": "votes", "site": site, "pagesize": 12, "filter": "withbody"}), timeout=timeout).get("items") or []:
                best.setdefault(a.get("question_id"), _text(a.get("body"), 600))
        except (ValueError, OSError, KeyError, TypeError):
            pass  # the questions are still useful without their answers
    name = {"stackoverflow": "Stack Overflow", "askubuntu": "Ask Ubuntu", "unix": "Unix & Linux Stack Exchange"}[site]
    return [dict(_hit(r.get("title") or "", r["link"],
                 best.get(r.get("question_id")) or f"{r.get('answer_count') or 0} yanıt, {r.get('score') or 0} puan. Etiketler: {', '.join(r.get('tags') or [])}", name,
                 published=datetime.fromtimestamp(int(r["creation_date"]), TURKEY_TZ).isoformat() if r.get("creation_date") else "",
                 official=False), text=best.get(r.get("question_id"), "")) for r in rows]


def search_archwiki(query: str, *, limit: int = 3, timeout: float = 6.0) -> list[dict[str, Any]]:
    words = _english(query)
    data = _json("https://wiki.archlinux.org/api.php?" + urlencode({
        "action": "query", "list": "search", "srsearch": words, "srwhat": "text", "srlimit": 50, "srprop": "snippet",
        "format": "json"}), timeout=timeout)
    # Every translation is a separate page; only the English and Turkish ones are useful here.
    rows = [r for r in (data.get("query") or {}).get("search") or []
            if r.get("title") and not re.search(r"\((?!Türkçe)[^)]*\)", r["title"])]
    subject = words.split()[:1]
    rows = [r for r in rows if _about(subject, r["title"])] or rows
    rows.sort(key=lambda r: "/" in r["title"])
    return [_hit(f"{r['title']} — ArchWiki", f"https://wiki.archlinux.org/title/{quote(r['title'].replace(' ', '_'))}",
                 re.sub(r"[\[\]{}|=']{2,}", " ", str(r.get("snippet") or "")), "ArchWiki") for r in rows[:limit]]


def search_debian(query: str, *, limit: int = 1, timeout: float = 6.0) -> list[dict[str, Any]]:
    """Versions of one Debian source package per release."""
    skip = {"debian", "linux", "stable", "testing", "kararli", "depo", "deposunda", "surumde", "son", "guncel", "yeni"}
    name = next((t.lower() for t in key_terms(query) if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+-]+", t)
                 and fold(t) not in skip and not _PACKAGE_RE.fullmatch(fold(t)) and not re.fullmatch(r"[\d.]+", t)), "")
    if not name:
        return []
    data = _json(f"https://sources.debian.org/api/src/{quote(name)}/", timeout=timeout)
    rows = [(", ".join(v.get("suites") or ()), str(v.get("version") or "")) for v in data.get("versions") or ()]
    rows = [(s, v) for s, v in rows if s and v]
    if not rows:
        return []
    return [_hit(f"Debian paketi: {name}", f"https://sources.debian.org/src/{quote(name)}/",
                 "Debian sürümlerinde: " + "; ".join(f"{s}: {v}" for s, v in rows[:6]), "Debian Kaynak API")][:limit]


def search_scholar(query: str, *, limit: int = 5, timeout: float = 6.0) -> list[dict[str, Any]]:
    """Articles from OpenAlex; Crossref when OpenAlex has no answer or its shared daily allowance is used up."""
    kind = re.compile(r"(?:akademik|bilimsel|makale|calisma|yayin|arastirma|literatur|arxiv|paper|article|research|scientific|academic|journal)\w*")
    words = " ".join(t for t in key_terms(query) if not kind.fullmatch(fold(t)))
    if not words:
        return []
    try:
        data = _json("https://api.openalex.org/works?" + urlencode({
            "search": words, "per-page": limit, "select": "title,doi,publication_date,cited_by_count"}), timeout=timeout)
        hits = [_hit(r["title"], r["doi"], f"{r.get('cited_by_count') or 0} atıf.", "OpenAlex",
                     published=str(r.get("publication_date") or ""), official=False)
                for r in data.get("results") or [] if r.get("title") and str(r.get("doi") or "").startswith("https://doi.org/")]
        if hits:
            return hits
    except (ValueError, OSError):
        pass
    data = _json("https://api.crossref.org/works?" + urlencode({
        "query.bibliographic": words, "rows": limit, "filter": "type:journal-article", "select": "title,URL,issued,container-title"}),
        timeout=timeout)
    hits = []
    for r in (data.get("message") or {}).get("items") or []:
        parts = [p for p in ((r.get("issued") or {}).get("date-parts") or [[]])[0] if p]
        if r.get("title") and str(r.get("URL") or "").startswith("https://doi.org/"):
            hits.append(_hit(r["title"][0], r["URL"], ", ".join(r.get("container-title") or ()), "Crossref",
                             published="-".join(f"{p:02d}" for p in parts) if len(parts) == 3 else "", official=False))
    return hits


def search_earthquakes(query: str, *, limit: int = 8, timeout: float = 6.0) -> list[dict[str, Any]]:
    """Latest earthquakes around Turkey from AFAD; USGS when AFAD does not answer."""
    text = fold(query)
    big = bool(re.search(r"\bbuyuk\b", text))
    now = datetime.now(timezone.utc)
    skip = {"deprem", "turkiye", "buyuk", "oldu", "olmus", "son", "dakika", "bugun", "dun", "siddetinde", "buyuklugunde", "liste", "listesi", "saat", "gun"}
    places = [] if re.search(r"\bturkiye", text) else [
        t for t in key_terms(query) if not fold(t).startswith("deprem") and fold(t) not in skip and not t.isdigit()]
    try:
        rows = _json("https://servisnet.afad.gov.tr/apigateway/deprem/apiv2/event/filter?" + urlencode({
            "start": f"{now - timedelta(days=30 if big else 2):%Y-%m-%dT%H:%M:%S}", "end": f"{now:%Y-%m-%dT%H:%M:%S}",
            "minmag": 4.5 if big else 2 if places else 3, "orderby": "timedesc", "limit": 200 if places else limit}), timeout=timeout)
        quakes = [(str(r["magnitude"]), str(r["location"]), datetime.fromisoformat(r["date"]).replace(tzinfo=timezone.utc),
                   f"{float(r['depth']):.0f}", f"https://deprem.afad.gov.tr/event-detail/{int(r['eventID'])}") for r in rows]
        source = "AFAD"
    except (ValueError, OSError, KeyError, TypeError):
        data = _json("https://earthquake.usgs.gov/fdsnws/event/1/query?" + urlencode({
            "format": "geojson", "limit": 50 if places else limit, "minlatitude": 35, "maxlatitude": 43, "minlongitude": 25, "maxlongitude": 45,
            "minmagnitude": 4.5 if big else 2.5, "orderby": "time"}), timeout=timeout)
        quakes = [(f"{r['properties']['mag']:.1f}", str(r["properties"]["place"]), datetime.fromtimestamp(r["properties"]["time"] / 1000, timezone.utc),
                   f"{r['geometry']['coordinates'][2]:.0f}", str(r["properties"]["url"])) for r in data.get("features") or ()]
        source = "USGS"
    here = [q for q in quakes if places and _about(places, q[1])]
    hits = []
    asked = re.search(r"\b([A-ZÇĞİÖŞÜ]\w+)['’][dt][ae]\b", query)
    none_here = (f"{asked[1]} için son {30 if big else 2} günde {4.5 if big else 2} ve üzeri kayıt yok; başka yerdeki deprem: "
                 if asked and places and not here and source == "AFAD" and len(quakes) < 200 else "")
    for mag, place, when, depth, url in (here or quakes)[:limit]:
        local = when.astimezone(TURKEY_TZ)
        hits.append(_hit(f"Deprem {mag} · {place}", url, f"{none_here}Büyüklük {mag}, {place}, {local:%d.%m.%Y %H:%M} (Türkiye saati), derinlik {depth} km.",
                         source, published=local.isoformat()))
    return hits


def routes(query: str, *, kind: str = "web") -> list[tuple[int, str, Any]]:
    """(priority, name, search) for the sources that fit this question; 0 means the source holds the answer itself."""
    text, found = fold(query), []
    if _QUAKE_RE.search(text) and not _QUAKE_NOT_RE.search(text):
        found.append((0, "earthquakes", search_earthquakes))
    if kind == "news":
        return found
    if _DEBIAN_RE.search(text) and _PACKAGE_RE.search(text) and not _TROUBLE_RE.search(text):
        found.append((0, "debian", search_debian))
    if _SCHOLAR_WORDS.search(text):
        found.append((0, "scholar", search_scholar))
    if stack_site(query):
        found.append((1, "stack_exchange", search_stack_exchange))
        if _ARCHWIKI_RE.search(text):
            found.append((1, "archwiki", search_archwiki))
    return found
