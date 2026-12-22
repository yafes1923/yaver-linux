"""Remember the page where a kind of work was really done, so the next similar task starts there.

A finished forum post used to teach "open an app, click, type", which helps nobody, while finding the right section cost
half a minute every time. The address is kept only when the user named the site in the request, Yaver itself opened the page
and then worked in it, and the turn was verified. It is advice: the page is looked at again before anything is entered."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote, urlsplit

from .turkish_nlp import normalize_turkish_text

SCOPE_PREFIX = "place:"
_WORK = frozenset({"desktop.type_text", "desktop.set_value", "desktop.paste_image", "desktop.file_dialog_select",
                   "browser.fill_input", "browser.upload_file", "interaction.enter_text"})
_OPENS = frozenset({"desktop.open_url", "browser.navigate"})
# Ids, tokens and one-off pages say something about one visit, not about where this kind of work is done.
_ONE_OFF_RE = re.compile(r"(?i)[0-9a-f]{16,}|[A-Za-z0-9_-]{28,}|\d{7,}|token|session|auth|login|giris|reset|invite")
# Pages of one person: the address carries their name.
_PERSON_RE = re.compile(r"(?i)(?:^|/)(?:u|user|users|uye|uyeler|member|members|profile|profil|kullanici|people)(?:/|\.|$)|/@")
_SECOND_LEVEL = frozenset({"com", "org", "net", "gov", "edu", "co", "gen", "web", "bel", "k12", "av", "dr", "info", "ac"})
_SKIP_WORDS = frozenset({"www", "com", "org", "net", "html", "php", "index", "http", "https"})

# Every section of a site has these in its address, so they do not tell one section from another.
_ANY_SECTION_RE = re.compile(r"(?:bolum|forum|kategori|konu|baslik|post|thread|topic|submit|yeni|new|create|olustur|sosyal|community|user)")


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{3,}", normalize_turkish_text(text)))


def site_name(url: str) -> str:
    """'https://old.reddit.com/r/x' -> 'reddit'. The registered name, never a subdomain anyone can choose."""
    labels = (urlsplit(url).hostname or "").casefold().split(".")
    if len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL:
        labels = labels[:-1]
    return labels[-2] if len(labels) > 1 else ""


def named_site(request: str, url: str) -> bool:
    names = re.findall(r"[a-z0-9]+", normalize_turkish_text(site_name(url)))
    asked = re.findall(r"[a-z0-9]+", normalize_turkish_text(request))
    return len("".join(names)) >= 4 and any(
        asked[i + len(names) - 1].startswith(names[-1]) and asked[i:i + len(names) - 1] == names[:-1]
        for i in range(len(asked) - len(names) + 1))


def clean_address(url: str) -> str:
    """The page without query and fragment, or "" when it is not a page worth returning to."""
    try:
        parts = urlsplit(str(url or "").strip())
        port = parts.port
    except ValueError:
        return ""
    path = parts.path.rstrip("/")
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or port not in (None, 443):
        return ""
    if len(path) < 2 or len(path) > 120 or _ONE_OFF_RE.search(unquote(path)) or _PERSON_RE.search(unquote(path)):
        return ""
    return f"https://{parts.hostname}{path}"


def worked_page(chain: list[dict[str, Any]], request: str) -> str:
    """The page opened by Yaver on the site the user named, in which it then entered something."""
    page = found = ""
    for step in chain or []:
        if not isinstance(step, dict) or not step.get("ok", True):
            continue
        cap = str(step.get("cap") or step.get("capability") or "")
        if cap in _OPENS:
            page = clean_address(step.get("url") or "")
        elif page and (cap in _WORK or (cap == "desktop.run_batch" and step.get("typed"))):
            found = page
    # A site's entry page is no lesson: the model opens it anyway, and measured with it the task got no shorter.
    return found if found and _section_words(found) and named_site(request, found) else ""


# A control's own short name. Longer or numbered text is content of that day ("3 yeni mesaj", a topic title).
_CONTROL_RE = re.compile(r"[^\W\d_]+(?:[ -][^\W\d_]+){0,3}")


def route_of(capability: str, data: dict[str, Any]) -> list[str]:
    """The named steps of one call: ["“Ara” tıkla", "yaz", "Enter"]. "?" is a step that cannot be repeated by name."""
    if capability == "desktop.run_batch":
        out = []
        for step in data.get("steps") or []:
            if isinstance(step, dict) and step.get("ok"):
                out += route_of("desktop." + str(step.get("action") or ""), step)
        return out
    if capability == "desktop.click":
        name = " ".join(str(data.get("clicked_text") or "").split())
        return [f"“{name}” tıkla"] if len(name) <= 32 and _CONTROL_RE.fullmatch(name) else ["?"]
    if capability in _WORK:
        return ["yaz"]
    if capability == "desktop.press_key":
        key = str(data.get("key") or "").casefold()
        return ["Enter"] if key in ("enter", "return") else ["?"]
    return []


def worked_route(chain: list[dict[str, Any]], page: str) -> list[str]:
    """How it got from the opened page to the first entry, when every step there has a name that can be found again."""
    from ..agent.boundaries import PUBLISH_TEXT_RE
    from ..memory_trust import scan_prompt_injection
    route: list[str] | None = None
    for step in chain or []:
        if not isinstance(step, dict) or not step.get("ok", True):
            continue
        cap = str(step.get("cap") or step.get("capability") or "")
        if cap in _OPENS:
            route = [] if clean_address(step.get("url") or "") == page else None
        elif route is not None:
            route += step.get("route") or []
    if not route or "yaz" not in route:
        return []
    end = route.index("yaz") + 1
    end += route[end:end + 1] == ["Enter"]
    route = route[:end]
    return route if 2 <= len(route) <= 6 and "?" not in route and not any(
        PUBLISH_TEXT_RE.search(r) or not scan_prompt_injection(r).is_clean for r in route) else []


def _section_words(url: str) -> set[str]:
    path = unquote(urlsplit(url).path)
    return {w for w in _words(path) if w not in _SKIP_WORDS and not _ANY_SECTION_RE.match(w)}


def place_lesson(url: str, route: list[str] | None = None) -> dict[str, str]:
    parts = urlsplit(url)
    words = [w for w in re.findall(r"[^\W_]{3,}", unquote(parts.path)) if w.casefold() not in _SKIP_WORDS and not w.isdigit()]
    label = " › ".join([site_name(url), *words[-3:]])
    return {
        "scope_key": f"{SCOPE_PREFIX}{parts.hostname}{parts.path}"[:96],
        "title_tr": f"Çalışılan sayfa: {label}"[:120],
        "lesson_tr": f"Doğrudan aç: {url} (benzer iş daha önce burada tamamlandı). Açılan sayfa istenen yer değilse adresi bırak, olağan yoldan bul."
                     + (f" Orada işe yarayan sıra: {' → '.join(route)}. Tek desktop_run_batch içinde target_text ile dene; yazı ekranda yoksa "
                        "güncel ekrana göre ilerle." if route else ""),
    }


def place_fits(lesson: dict[str, Any], request: str) -> bool:
    """The site must be named again, and so must the section when the address has one."""
    scope = str(lesson.get("scope_key") or "")
    if not scope.startswith(SCOPE_PREFIX):
        return False
    url = "https://" + scope[len(SCOPE_PREFIX):]
    if not named_site(request, url):
        return False
    path, asked = _section_words(url), _words(request)
    return any(
        a == p or (min(len(p), len(a)) >= 5 and (a.startswith(p[:6]) or p.startswith(a[:6]))) for p in path for a in asked)
