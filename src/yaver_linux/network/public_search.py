"""Zero-API-key general public web research using standard RSS search and official public APIs.

Strictly read-only, SSRF-checked, and never attempts CAPTCHA or anti-bot bypasses
(e.g. intentionally excludes DuckDuckGo endpoints returning HTTP 202 bot challenges).
Used automatically as a general fallback when paid search API keys (Serper, Brave,
Exa, Tavily) are absent and no local/configured SearXNG instance is reachable.
"""
from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import html
import json
import re
import time
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

from ..presentation import canonical_source_url
from ..time_format import TURKEY_TZ
from . import keyless_sources as keyless
from .search import is_fresh_query
from .ssrf import is_blocked_metadata_host, is_blocked_non_global_ip, parse_ip_any_form


def safe_public_url(url: str) -> bool:
    """Validate that a URL is an external public HTTP(S) target without SSRF/local hosts."""
    try:
        p = urlsplit(str(url or "").strip())
    except ValueError:
        return False
    if p.scheme not in ("http", "https"):
        return False
    host = (p.hostname or "").strip().lower().rstrip(".")
    if not host or "." not in host:
        return False
    if host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal", ".home", ".lan")):
        return False
    if is_blocked_metadata_host(host):
        return False
    ip_obj, _ = parse_ip_any_form(host)
    if ip_obj is not None and is_blocked_non_global_ip(ip_obj):
        return False
    return True

USER_AGENT = "Yaver-Linux/1.0 (Read-Only Research; KDE Plasma Linux)"
_TAG_RE = re.compile(r"<[^>]+>")
_STEAM_APP_ID_RE = re.compile(r"/apps/(\d+)/")
_STEAM_QUERY_RE = re.compile(r"(?i)\bsteam\b")
_STEAM_FREE_RE = re.compile(
    r"(?i)(?:ücretsiz|ucretsiz|bedava|free|indirim|kampanya|hafta\s*sonu|weekend|giveaway|dağıt|dagit)"
)
_GITHUB_QUERY_RE = re.compile(
    r"(?i)\b(?:github|repo|repositor\w*|açık\s+kaynak|acik\s+kaynak|open\s+source|"
    r"plasmoid|plasma\s+widget|cli\s+tool|release\s+notes?|sürüm\s+not\w*|surum\s+not\w*)\b"
)
_ARCH_QUERY_RE = re.compile(
    r"(?i)\b(?:arch\s*linux|cachyos|pacman|paket\w*|package\w*)\b"
)


def _clean_text(raw: str, max_len: int = 260) -> str:
    txt = html.unescape(_TAG_RE.sub(" ", str(raw or "")))
    txt = " ".join(txt.split())
    return txt[:max_len]


def _parse_rfc2822_iso(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(TURKEY_TZ).isoformat()
    except Exception:
        return ""


def _http_get_bytes(url: str, *, timeout: float = 6.0, max_bytes: int = 384_000, accept: str = "*/*") -> bytes:
    if not safe_public_url(url):
        raise ValueError("Yalnızca güvenli kamusal HTTP(S) adresleri sorgulanabilir.")
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    with urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        if status != 200:
            raise ValueError(f"Beklenmeyen HTTP yanıtı: {status}")
        return resp.read(max_bytes)


def _unwrap_bing_url(raw_link: str) -> str:
    link = str(raw_link or "").strip()
    if not link:
        return ""
    parts = urlsplit(link)
    if (parts.hostname or "").casefold().endswith("bing.com") and "apiclick" in parts.path.casefold():
        qs = parse_qs(parts.query)
        target = (qs.get("url") or [""])[0].strip()
        if target.startswith(("http://", "https://")):
            return target
    return link


def search_bing_news_rss(
    query: str,
    *,
    language: str = "tr",
    limit: int = 8,
    timeout: float = 6.0,
) -> list[dict[str, Any]]:
    """Query Bing's standard public News RSS feed and unwrap canonical publisher URLs."""
    q = " ".join(str(query or "").split())
    if len(q) < 2:
        return []
    setlang = "tr-TR" if str(language or "").lower().startswith("tr") else "en-US"
    mkt = "tr-TR" if setlang == "tr-TR" else "en-US"
    url = f"https://www.bing.com/news/search?{urlencode({'q': q, 'format': 'rss', 'setlang': setlang, 'mkt': mkt})}"
    raw = _http_get_bytes(url, timeout=timeout, accept="application/rss+xml, application/xml, text/xml")
    root = ET.fromstring(raw)
    hits: list[dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = _clean_text(item.findtext("title") or "", 180)
        link = _unwrap_bing_url(item.findtext("link") or "")
        if not title or not link or not safe_public_url(link):
            continue
        desc = _clean_text(item.findtext("description") or "", 260)
        pub = _parse_rfc2822_iso(item.findtext("pubDate") or "")
        hits.append({
            "title": title,
            "url": link,
            "target_url": link,
            "snippet": desc,
            "published": pub,
            "published_source": "publisher_feed" if pub else "",
            "provider": "Ücretsiz RSS Arama (Bing News RSS)",
            "search_engine": "public_rss",
            "content_kind": "news",
            "is_official": False,
        })
        if len(hits) >= max(1, min(12, int(limit or 8))) * 2:
            break
    # Prefer recent dated articles over multi-year-old archive items when dates are available
    hits.sort(key=lambda h: str(h.get("published") or ""), reverse=True)
    return hits[: max(1, min(12, int(limit or 8)))]


def search_google_news_rss(
    query: str,
    *,
    language: str = "tr",
    limit: int = 6,
    timeout: float = 6.0,
) -> list[dict[str, Any]]:
    """Query Google News's standard public RSS search feed for dated corroboration."""
    q = " ".join(str(query or "").split())
    if len(q) < 2:
        return []
    is_tr = str(language or "").lower().startswith("tr")
    params = (
        {"q": q, "hl": "tr", "gl": "TR", "ceid": "TR:tr"}
        if is_tr
        else {"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"}
    )
    url = f"https://news.google.com/rss/search?{urlencode(params)}"
    raw = _http_get_bytes(url, timeout=timeout, accept="application/rss+xml, application/xml, text/xml")
    root = ET.fromstring(raw)
    hits: list[dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = _clean_text(item.findtext("title") or "", 180)
        link = str(item.findtext("link") or "").strip()
        if not title or not link or not safe_public_url(link):
            continue
        src_el = item.find("source")
        src_name = _clean_text(src_el.text if src_el is not None and src_el.text else "", 80)
        pub = _parse_rfc2822_iso(item.findtext("pubDate") or "")
        snippet = f"Kaynak: {src_name}" if src_name else _clean_text(item.findtext("description") or "", 200)
        hits.append({
            "title": title,
            "url": link,
            "target_url": link,
            "snippet": snippet,
            "published": pub,
            "published_source": "publisher_feed" if pub else "",
            "provider": "Ücretsiz RSS Arama (Google News RSS)",
            "search_engine": "public_rss",
            "content_kind": "news",
            "is_official": False,
        })
        if len(hits) >= max(1, min(10, int(limit or 6))):
            break
    return hits


def classify_steam_offer(title: str, snippet: str = "", offer_kind: str = "") -> tuple[str, str]:
    """Distinguish product type and explicit temporary, keep-forever, or always-free offers."""
    blob = f"{title} {snippet} {offer_kind}".casefold()
    if (
        offer_kind == "free_weekend"
        or re.search(r"(?:free\s+weekend|ücretsiz\s+hafta\s+sonu|geçici\s+oynama|gecici\s+oynama|temporary\s+free|play\s+for\s+free\s+for)", blob)
    ):
        return "temporary_free", "Geçici Ücretsiz Erişim"
    if re.search(r"(?:\bdemo\b|\bprologue\b|\btrial\b|deneme\s+sürümü|deneme\s+surumu)", blob):
        return "demo", "Demo"
    if re.search(
        r"(?:\bdlc\b|starter\s+pack|costume\s+pack|skin\s+pack|music\s+pack|weapon\s+pack|character\s+pack|"
        r"item\s+pack|bonus\s+pack|booster\s+pack|soundtrack|\bost\b|expansion|season\s+pass|add-?on|"
        r"ek\s+paket|eklenti|kostüm\s+paketi|kostum\s+paketi|başlangıç\s+paketi|baslangic\s+paketi)",
        blob,
    ):
        return "dlc", "DLC / Ek Paket"
    if offer_kind == "free_to_play" or re.search(
        r"\b(?:free[- ]to[- ]play|her zaman ücretsiz|kalıcı ücretsiz)\b", blob
    ):
        return "free_to_play", "Kalıcı Ücretsiz"
    if (offer_kind == "free_to_keep" or re.search(
            r"\b(?:free to keep|keep it forever|keep forever|kalıcı olarak ücretsiz|kalıcı olarak ekle|"
            r"sonsuza kadar sende|ücretsiz al ve sakla|süreli ücretsiz edinme)\b", blob)):
        return "permanent_free", "Süreli ücretsiz edinme"
    return "base_game", "Ana Oyun"


_STEAM_APP_TYPES = {
    "dlc": ("dlc", "DLC / Ek Paket"),
    "demo": ("demo", "Demo"),
    "music": ("dlc", "DLC / Ek Paket"),
    "video": ("dlc", "DLC / Ek Paket"),
    "mod": ("dlc", "Mod / Ek Paket"),
    "series": ("dlc", "Video / Seri"),
    "episode": ("dlc", "Video / Bölüm"),
    "advertising": ("demo", "Tanıtım"),
}


def _steam_app_metadata(app_id: str, *, timeout: float, country: str = "TR") -> dict[str, Any]:
    if not re.fullmatch(r"\d{1,10}", str(app_id or "")):
        return {}
    try:
        raw = _http_get_bytes(
            f"https://store.steampowered.com/api/appdetails?appids={app_id}&cc={country}&filters=basic,platforms",
            timeout=timeout, accept="application/json")
        node = (json.loads(raw.decode("utf-8", "replace")) or {}).get(str(app_id)) or {}
        data = node.get("data") if node.get("success") else None
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def steam_app_type(app_id: str, *, timeout: float = 5.0) -> str:
    """Official product type from the keyless store appdetails endpoint ('game', 'dlc', 'demo', ...); '' if unknown.

    Name heuristics called "Dying Light - Hellraid" a base game; the store itself says dlc (2026-12-13).
    """
    data = _steam_app_metadata(app_id, timeout=timeout)
    return str(data.get("type") or "").strip().lower()


def _apply_official_steam_types(hits: list[dict], *, timeout: float, country: str) -> None:
    ids = list(dict.fromkeys(hit["steam_app_id"] for hit in hits if hit.get("steam_app_id")))
    if not ids:
        return
    with ThreadPoolExecutor(max_workers=min(5, len(ids)), thread_name_prefix="yaver-steamtype") as pool:
        metadata = dict(zip(ids, pool.map(lambda app: _steam_app_metadata(app, timeout=timeout, country=country), ids)))
    for hit in hits:
        data = metadata.get(hit.get("steam_app_id"), {})
        kind = str(data.get("type") or "").strip().lower()
        if kind:
            hit["official_app_type"] = kind
            if kind in _STEAM_APP_TYPES:
                hit["item_type"], hit["item_type_label_tr"] = _STEAM_APP_TYPES[kind]
            elif kind == "game" and hit.get("item_type") in ("dlc", "demo"):
                hit["item_type"], hit["item_type_label_tr"] = "base_game", "Ana Oyun"
        platforms = data.get("platforms")
        if isinstance(platforms, dict) and isinstance(platforms.get("linux"), bool):
            hit["linux_native"] = platforms["linux"]
        hit["snippet"] = re.sub(r"\(([^()]*)\): ", f"({hit['item_type_label_tr']}): ", str(hit.get("snippet") or ""), count=1)


def steam_offer_end(item: dict) -> str:
    """An explicit offer expiry only. A fetch/publication timestamp is not an end date."""
    raw = item.get("expiration") or item.get("discount_expiration")
    try:
        ts = int(raw)
        if ts > 0:
            return datetime.fromtimestamp(ts, TURKEY_TZ).isoformat(timespec="minutes")
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return ""


def steam_store_details(app_ids, *, timeout: float = 6.0, country: str = "TR") -> dict[str, dict[str, Any]]:
    """Official keyless store record per app: full-size cover, whether it is free right now, offer end.

    The search endpoint only returns a 120 px thumbnail and no price state, so cards were blurry and a
    finished promotion stayed "free" (2026-12-19). ``free`` is None when the store gives no clear answer.
    """
    ids = [int(a) for a in dict.fromkeys(str(a) for a in app_ids) if re.fullmatch(r"\d{1,10}", a)][:20]
    if not ids:
        return {}
    query = json.dumps({
        "ids": [{"appid": a} for a in ids],
        "context": {"language": "turkish" if country == "TR" else "english", "country_code": country},
        "data_request": {"include_assets": True, "include_all_purchase_options": True},
    })
    try:
        raw = _http_get_bytes(
            "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/?input_json=" + quote(query),
            timeout=timeout, accept="application/json")
        rows = json.loads(raw.decode("utf-8", "replace"))["response"]["store_items"]
    except Exception:
        return {}
    found: dict[str, dict[str, Any]] = {}
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict) or row.get("success") != 1 or row.get("appid") not in ids:
            continue
        app = str(row["appid"])
        options = [o for o in row.get("purchase_options") or () if isinstance(o, dict)]
        free_options = [o for o in options if str(o.get("final_price_in_cents")) == "0"]
        free = True if row.get("is_free") or free_options else (False if options else None)
        discounted_to_zero = any(
            str(o.get("discount_pct")) == "100" or str(o.get("original_price_in_cents") or "0").isdigit()
            and int(o.get("original_price_in_cents") or 0) > 0
            for o in free_options
        )
        ends = [end for o in free_options for d in o.get("active_discounts") or ()
                if isinstance(d, dict) and (end := steam_offer_end({"expiration": d.get("discount_end_date")}))]
        assets = row.get("assets") if isinstance(row.get("assets"), dict) else {}
        path = str(assets.get("asset_url_format") or "").replace("${FILENAME}", str(assets.get("header") or ""))
        image = ""
        if assets.get("header") and re.fullmatch(rf"steam/apps/{app}/[\w./-]+[.](?:jpg|png)(?:[?]t=\d+)?", path) and ".." not in path:
            image = "https://shared.fastly.steamstatic.com/store_item_assets/" + path
        found[app] = {
            "image_url": image, "free": free, "ends_at": min(ends) if ends else "",
            "offer_kind": "free_to_keep" if discounted_to_zero else ("free_to_play" if row.get("is_free") else ""),
        }
    return found


def _apply_official_steam_details(hits: list[dict], *, timeout: float, country: str = "TR") -> list[dict]:
    """Sharp cover and offer end for every hit; drop only what the store clearly sells at a price."""
    apps = [(h, m.group(1)) for h in hits if (m := re.search(r"/app/(\d+)", str(h.get("url") or "")))]
    details = steam_store_details([a for _h, a in apps], timeout=timeout, country=country)
    drop = set()
    for hit, app in apps:
        info = details.get(app)
        if not info:
            continue
        hit["image_url"] = info["image_url"] or hit.get("image_url") or ""
        if hit.get("offer_kind") == "free_weekend" or hit.get("item_type") == "temporary_free":
            continue
        if info["free"] is False:
            drop.add(id(hit))
            continue
        if info.get("offer_kind"):
            hit["offer_kind"] = info["offer_kind"]
        if hit.get("offer_kind") == "free_to_play":
            hit["ends_at"] = ""
            hit["ends_at_source"] = ""
            if hit.get("item_type") not in ("dlc", "demo"):
                hit["item_type"], hit["item_type_label_tr"] = "free_to_play", "Kalıcı Ücretsiz"
            raw_title = str(hit.get("title") or "")
            if raw_title.startswith("Steam Ücretsiz Promosyon: "):
                hit["title"] = raw_title.replace("Steam Ücretsiz Promosyon: ", "Steam Kalıcı Ücretsiz: ", 1)
            raw_snip = str(hit.get("snippet") or "")
            if "ücretsiz kampanya kapsamında" in raw_snip:
                hit["snippet"] = raw_snip.replace(
                    "şu anda ücretsiz kampanya kapsamında",
                    "her zaman ücretsiz (süreli kampanya değil)",
                )
        elif info["ends_at"]:
            hit["ends_at"] = info["ends_at"]
            hit["ends_at_source"] = "steam_discount"

    return [h for h in hits if id(h) not in drop]


def search_steam_store_official(
    query: str,
    *,
    language: str = "tr",
    limit: int = 6,
    timeout: float = 6.0,
) -> list[dict[str, Any]]:
    """Query Steam's official public Store JSON endpoints for active free promotions."""
    lang = "turkish" if str(language or "").lower().startswith("tr") else "english"
    cc = "TR" if lang == "turkish" else "US"
    now_iso = datetime.now(TURKEY_TZ).isoformat()
    hits: list[dict[str, Any]] = []
    seen_offers: set[tuple[str, str]] = set()

    # 1. Active limited-time free specials (maxprice=free&specials=1)
    try:
        sp_url = (
            f"https://store.steampowered.com/search/results/"
            f"?query=&maxprice=free&specials=1&json=1&l={lang}&cc={cc}"
        )
        data = json.loads(_http_get_bytes(sp_url, timeout=timeout, accept="application/json").decode("utf-8", "replace"))
        for item in (data.get("items") or [])[:limit]:
            name = _clean_text(item.get("name") or "", 160)
            logo = str(item.get("logo") or "")
            m = _STEAM_APP_ID_RE.search(logo)
            if not name or not m:
                continue
            app_id = m.group(1)
            app_url = f"https://store.steampowered.com/app/{app_id}/"
            if (app_id, "discount") in seen_offers:
                continue
            seen_offers.add((app_id, "discount"))
            item_type, item_type_tr = classify_steam_offer(name, "")
            image_url = (
                logo.split("?", 1)[0]
                if logo.startswith("https://") and "steamstatic.com/store_item_assets/steam/apps/" in logo
                else f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg"
            )
            hits.append({
                "title": f"Steam Ücretsiz Promosyon: {name}",
                "url": app_url,
                "target_url": app_url,
                "image_url": image_url,
                "steam_app_id": app_id,
                "offer_kind": "unconfirmed_free",
                "ends_at": steam_offer_end({"discount_expiration": item.get("discount_expiration")}),
                "ends_at_source": "steam_discount" if item.get("discount_expiration") else "",
                "item_type": item_type,
                "item_type_label_tr": item_type_tr,
                "snippet": f"Steam resmî mağazasında şu anda ücretsiz kampanya kapsamında ({item_type_tr}): {name} (AppID {app_id}).",
                "published": now_iso,
                "published_source": "official_api",
                "provider": "Steam Resmî Mağaza API",
                "search_engine": "official_api",
                "content_kind": "web",
                "is_official": True,
            })
    except Exception:
        pass

    # 2. Featured categories: Free Weekend / 100% off spotlights & specials
    try:
        fc_url = f"https://store.steampowered.com/api/featuredcategories?l={lang}&cc={cc}"
        fc = json.loads(_http_get_bytes(fc_url, timeout=timeout, accept="application/json").decode("utf-8", "replace"))
        for _, cat in fc.items():
            if not isinstance(cat, dict):
                continue
            for it in (cat.get("items") or []):
                if not isinstance(it, dict):
                    continue
                name = _clean_text(it.get("name") or "", 160)
                body = _clean_text(it.get("body") or "", 200)
                discount = int(it.get("discount_percent") or 0)
                final_price = it.get("final_price")
                is_free_promo = (
                    discount >= 100
                    or (final_price == 0 and discount > 0)
                    or bool(re.search(r"(?i)ücretsiz\s+hafta\s+sonu|free\s+weekend|100%\s*off", f"{name} {body}"))
                )
                if not is_free_promo:
                    continue
                raw_url = str(it.get("url") or "").strip()
                app_link = re.fullmatch(r"https://store[.]steampowered[.]com/app/(\d{1,10})(?:/[^?#]*)?(?:[?#].*)?", raw_url)
                app_id = app_link[1] if app_link else str(it.get("id") or "") if not raw_url else ""
                if not re.fullmatch(r"\d{1,10}", app_id):
                    continue
                is_weekend = bool(re.search(r"(?i)free\s+weekend|ücretsiz\s+hafta\s+sonu", f"{name} {body}"))
                offer_slot = "free_weekend" if is_weekend else "discount"
                if (app_id, offer_slot) in seen_offers:
                    continue
                seen_offers.add((app_id, offer_slot))
                target_url = f"https://store.steampowered.com/app/{app_id}/"
                clean_body = "" if re.search(r"%\d*\$?[sd]", body) else body
                display_name = name
                if app_id and re.fullmatch(r"(?i)(?:ücretsiz\s+hafta\s+sonu|free\s+weekend|midweek\s+deal|special\s+offer)", name):
                    try:
                        ad = json.loads(
                            _http_get_bytes(
                                f"https://store.steampowered.com/api/appdetails?appids={app_id}&filters=basic",
                                timeout=min(timeout, 3.5),
                                accept="application/json",
                            ).decode("utf-8", "replace")
                        )
                        real_name = _clean_text(((ad.get(str(app_id)) or {}).get("data") or {}).get("name") or "", 140)
                        if real_name:
                            display_name = f"{real_name} ({name})"
                    except Exception:
                        pass
                is_weekend = bool(re.search(r"(?i)free\s+weekend|ücretsiz\s+hafta\s+sonu", f"{name} {display_name} {body}"))
                event_label = ("Ücretsiz Hafta Sonu (geçici oynama, kalıcı değil)" if is_weekend
                               else "Ücretsiz Etkinlik")
                title_str = (
                    f"Steam {display_name}: {clean_body}"
                    if clean_body and clean_body.casefold() != display_name.casefold()
                    else f"Steam {event_label}: {display_name}"
                )
                item_type, item_type_tr = classify_steam_offer(display_name, clean_body, "free_weekend" if is_weekend else "free_event")
                raw_img = str(it.get("header_image") or it.get("large_capsule_image") or it.get("small_capsule_image") or "").strip()
                image_url = (
                    raw_img.split("?", 1)[0]
                    if raw_img.startswith("https://") and "steamstatic.com/store_item_assets/steam/apps/" in raw_img
                    else (f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg" if app_id else "")
                )
                hits.append({
                    "title": title_str,
                    "url": target_url,
                    "target_url": target_url,
                    "image_url": image_url,
                    "steam_app_id": app_id,
                    "ends_at": steam_offer_end({"expiration": it.get("expiration")}) if is_weekend
                        else steam_offer_end({"discount_expiration": it.get("discount_expiration") or it.get("expiration")}),
                    "ends_at_source": ("steam_weekend" if it.get("expiration") else "") if is_weekend
                        else ("steam_discount" if it.get("discount_expiration") or it.get("expiration") else ""),
                    "item_type": item_type,
                    "item_type_label_tr": item_type_tr,
                    "snippet": f"Steam Resmî Mağaza öne çıkan ücretsiz kampanya ({item_type_tr}): {display_name}. {clean_body}".strip(),
                    "offer_kind": "free_weekend" if is_weekend else "free_to_keep" if discount >= 100 else "unconfirmed_free",
                    "published": now_iso,
                    "published_source": "official_api",
                    "provider": "Steam Resmî Mağaza API",
                    "search_engine": "official_api",
                    "content_kind": "web",
                    "is_official": True,
                })
                if len(hits) >= min(20, limit * 2):
                    break
            if len(hits) >= min(20, limit * 2):
                break
    except (ValueError, OSError, TypeError):
        pass

    hits = _apply_official_steam_details(hits, timeout=min(timeout, 5.0), country=cc)
    _apply_official_steam_types(hits, timeout=min(timeout, 5.0), country=cc)
    active = []
    now = datetime.now(TURKEY_TZ)
    for hit in hits:
        end = hit["ends_at"]
        if end and datetime.fromisoformat(end) <= now:
            continue
        if not end:
            hit["ends_at_source"] = ""
        active.append(hit)
    # Reserve room for verified limited-time offers ahead of unconfirmed/always-free items.
    def _offer_rank(hit: dict[str, Any]) -> int:
        k = hit.get("offer_kind")
        if k in ("free_weekend", "free_to_keep"):
            return 0
        if k == "unconfirmed_free":
            return 1
        return 2
    active.sort(key=_offer_rank)
    return active[:limit]


def search_github_official(
    query: str,
    *,
    limit: int = 4,
    timeout: float = 6.0,
) -> list[dict[str, Any]]:
    """Query GitHub's official public repository search API (unauthenticated read-only)."""
    # GitHub requires every word, so only the subject is sent; its own order is by relevance, not by last push.
    skip = {"github", "repo", "repositor", "acik", "kaynak", "kaynakli", "open", "source", "proje", "projesi", "projeleri", "release", "notes", "surum", "notlari"}
    q = " ".join([t for t in keyless.key_terms(query) if keyless.fold(t) not in skip][:5])
    if len(q) < 2:
        return []
    url = f"https://api.github.com/search/repositories?{urlencode({'q': q, 'per_page': max(1, min(6, limit))})}"
    data = json.loads(
        _http_get_bytes(url, timeout=timeout, accept="application/vnd.github+json").decode("utf-8", "replace")
    )
    hits: list[dict[str, Any]] = []
    for repo in (data.get("items") or [])[:limit]:
        html_url = str(repo.get("html_url") or "").strip()
        full_name = str(repo.get("full_name") or "").strip()
        if not html_url or not full_name or not safe_public_url(html_url):
            continue
        desc = _clean_text(repo.get("description") or "", 240)
        stars = int(repo.get("stargazers_count") or 0)
        pushed = str(repo.get("pushed_at") or "").strip()
        hits.append({
            "title": f"{full_name} (GitHub)",
            "url": html_url,
            "target_url": html_url,
            "snippet": f"{desc} (★{stars})".strip(),
            "published": pushed,
            "published_source": "official_api" if pushed else "",
            "provider": "GitHub Resmî API",
            "search_engine": "official_api",
            "content_kind": "web",
            "is_official": True,
        })
    return hits


def search_arch_packages_official(
    query: str,
    *,
    limit: int = 4,
    timeout: float = 6.0,
) -> list[dict[str, Any]]:
    """Query Arch Linux's official public package search JSON API."""
    tokens = [
        t for t in keyless.key_terms(query) if re.fullmatch(r"[A-Za-z0-9._+-]{2,}", t)
        and not re.fullmatch(r"arch|linux|cachyos|pacman|paket\w*|package|son|surum\w*|guncel|yeni\w*|depo\w*", keyless.fold(t))
    ]
    if not tokens:
        return []
    q = " ".join(tokens[:3])
    url = f"https://archlinux.org/packages/search/json/?{urlencode({'q': q})}"
    data = json.loads(_http_get_bytes(url, timeout=timeout, accept="application/json").decode("utf-8", "replace"))
    hits: list[dict[str, Any]] = []
    for pkg in (data.get("results") or [])[:limit]:
        repo = str(pkg.get("repo") or "").strip()
        arch = str(pkg.get("arch") or "").strip()
        name = str(pkg.get("pkgname") or "").strip()
        ver = str(pkg.get("pkgver") or "").strip()
        rel = str(pkg.get("pkgrel") or "").strip()
        if not (repo and arch and name):
            continue
        pkg_url = f"https://archlinux.org/packages/{quote(repo)}/{quote(arch)}/{quote(name)}/"
        updated = str(pkg.get("last_update") or "").strip()
        hits.append({
            "title": f"Arch Linux Paketi: {name} {ver}-{rel} ({repo})",
            "url": pkg_url,
            "target_url": pkg_url,
            "snippet": _clean_text(pkg.get("pkgdesc") or "", 240),
            "published": updated,
            "published_source": "official_api" if updated else "",
            "provider": "Arch Linux Resmî Paket API",
            "search_engine": "official_api",
            "content_kind": "web",
            "is_official": True,
        })
    return hits


def search_wikipedia_official(
    query: str,
    *,
    language: str = "tr",
    limit: int = 4,
    timeout: float = 6.0,
) -> list[dict[str, Any]]:
    """Encyclopedia articles through Wikimedia's official API."""
    return keyless.search_wikipedia(query, language=language, limit=limit, timeout=timeout)


# Vikipedi'nin yanıtlayamayacağı, açık bir kaynağı da olmayan sorular: bunlarda ilgisiz madde göstermek yanıltır.
_NEEDS_FULL_WEB_RE = re.compile(
    r"\b(?:fiyat\w*|kac\s+(?:tl|lira|para)|satin\s+al\w*|nereden\s+al\w*|en\s+(?:iyi|ucuz)|oner\w*|tavsiye\w*|yakinimda\w*|"
    r"restoran\w*|otel\w*|bilet\w*|indirim\w*|kampanya\w*|inceleme\w*|yorumlari)\b")
GRACE_S = 1.5


def _gather(tasks: list[tuple[int, str, Any]], timeout: float) -> list[tuple[int, list[dict[str, Any]]]]:
    """Ask every source at once. After the first hits only a source that holds the answer itself (0) is waited for."""
    buckets: list[tuple[int, list[dict[str, Any]]]] = []
    pool = ThreadPoolExecutor(max_workers=max(1, len(tasks)), thread_name_prefix="jarvis-pubsearch")
    try:
        running = {pool.submit(fn): prio for prio, _name, fn in tasks}
        end = time.monotonic() + timeout + 2.5
        enough = None
        while running:
            until = end if enough is None or 0 in running.values() else min(end, enough)
            done, _ = wait(running, timeout=max(0.0, until - time.monotonic()), return_when=FIRST_COMPLETED)
            if not done:
                break
            for fut in done:
                prio = running.pop(fut)
                try:
                    hits = list(fut.result() or [])
                except Exception:
                    continue
                if hits:
                    buckets.append((prio, hits))
                    enough = enough or time.monotonic() + GRACE_S
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return buckets


def search_public_web(
    query: str,
    *,
    language: str = "tr",
    kind: str = "web",
    recent: bool = False,
    limit: int = 8,
    timeout: float = 6.0,
) -> list[dict[str, Any]]:
    """General zero-API-key research combining official public APIs + standard public RSS search.

    Returns deduplicated, SSRF-verified hits prioritizing official structured sources
    and direct canonical publisher links over redirect feeds.
    """
    q = " ".join(str(query or "").split())
    if len(q) < 2:
        return []
    max_n = max(1, min(12, int(limit or 8)))

    tasks: list[tuple[int, str, Any]] = []
    folded = keyless.fold(q)
    trouble = bool(keyless.stack_site(q))
    # Domain-aware official public JSON APIs (priority 0)
    if _STEAM_QUERY_RE.search(q) and _STEAM_FREE_RE.search(q):
        tasks.append((0, "steam_official", lambda: search_steam_store_official(q, language=language, limit=5, timeout=timeout)))
    if _GITHUB_QUERY_RE.search(q):
        tasks.append((0, "github_official", lambda: search_github_official(q, limit=4, timeout=timeout)))
    if _ARCH_QUERY_RE.search(q) and not trouble and not re.search(r"\b(?:debian|ubuntu|fedora)", folded):
        tasks.append((0, "arch_official", lambda: search_arch_packages_official(q, limit=4, timeout=timeout)))
    for prio, name, fn in keyless.routes(q, kind=kind):
        tasks.append((prio, name, lambda fn=fn: fn(q, timeout=timeout)))
    has_own_source = any(prio == 0 for prio, _name, _fn in tasks)

    # Encyclopedia for lookups (priority 3); it does not answer a price, shop, recommendation or error-message question.
    if kind != "news" and not recent and not trouble and not _NEEDS_FULL_WEB_RE.search(folded):
        tasks.append((3, "wikipedia", lambda: search_wikipedia_official(q, language=language, limit=4, timeout=timeout)))

    # News search feeds (Bing 1, Google 2) only for news and "what is new" questions that no official source covers:
    # both publishers limit these feeds to personal, non-commercial reading.
    feeds = [
        (1, "bing_rss", lambda: search_bing_news_rss(q, language=language, limit=max_n, timeout=timeout)),
        (2, "google_news_rss", lambda: search_google_news_rss(q, language=language, limit=min(max_n, 6), timeout=timeout)),
    ] if is_fresh_query(q, recent=recent, kind=kind) else []
    if not has_own_source:
        tasks += feeds
        feeds = []
    buckets = _gather(tasks, timeout) if tasks else []
    if feeds and not any(prio == 0 for prio, _hits in buckets):
        buckets += _gather(feeds, timeout)

    buckets.sort(key=lambda pair: pair[0])
    # If Steam's authoritative official live Store API already returned active free promotions,
    # do NOT dilute them with unrelated third-party RSS clickbait (e.g. Kick GTA 6 or months-old giveaways).
    is_steam_free_q = bool(_STEAM_QUERY_RE.search(q) and _STEAM_FREE_RE.search(q))
    has_official_steam = any(
        prio == 0 and any("store.steampowered.com" in str(h.get("url") or "") for h in items)
        for prio, items in buckets
    )
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    direct_count = 0
    for prio, items in buckets:
        if is_steam_free_q and has_official_steam and prio > 0:
            continue
        # If official APIs + direct canonical RSS hits already gave >=3 strong results,
        # skip opaque news.google.com redirect links so every clickable link is direct.
        if prio == 2 and direct_count >= 3:
            continue
        for h in items:
            u = str(h.get("url") or "").strip()
            if not u or not safe_public_url(u):
                continue
            if is_steam_free_q and prio > 0:
                blob = f"{h.get('title') or ''} {h.get('snippet') or ''} {u}".casefold()
                if "steam" not in blob:
                    continue
            key = canonical_source_url(u)
            if prio == 0 and h.get("steam_app_id"):
                key += "#" + str(h.get("offer_kind") or "")
            if key in seen:
                continue
            seen.add(key)
            merged.append(h)
            if prio in (0, 1):
                direct_count += 1
            if len(merged) >= max_n * 2:
                break
        if len(merged) >= max_n * 2:
            break
    return merged[:max_n]


class PublicWebSearch:
    """SearchProvider-compatible adapter wrapping Yaver's zero-API-key public search stack."""

    name = "public"
    supports_context = False

    def search(self, query: str, *, kind: str = "web", recent: bool = False, language: str = "tr", limit: int = 8) -> dict[str, Any]:
        hits = search_public_web(query, language=language, kind=kind, recent=recent, limit=limit)
        if not hits:
            raise ValueError("Ücretsiz kamusal kaynaklarda bu sorgu için doğrulanabilir sonuç bulunamadı.")
        return {
            "hits": hits,
            "images": [],
            "provider": "Ücretsiz Resmî/RSS Arama",
        }


def open_sources(data: dict[str, Any]) -> dict[str, Any] | None:
    """A text search without any key or own server asks the open sources first; None leaves it to the search broker."""
    from ..memory_store import credential
    from ..sensitive_text import contains_secret, mask_personal
    from .providers import VERIFIED_PUBLIC_PROVIDERS
    query, kind = str(data.get("query") or ""), data.get("kind", "web")
    if (kind not in ("web", "news") or data.get("force") or data.get("endpoint") not in (None, "", *VERIFIED_PUBLIC_PROVIDERS)
            or any(data.get(k) for k in ("configured", "serper_configured", "exa_configured", "tavily_configured"))
            or credential(query) or contains_secret(query) or mask_personal(query) != query or re.search(r"@|(?:^|\s)[~/]\S", query)):
        return None
    try:
        return dict(PublicWebSearch().search(query, kind=kind, recent=bool(data.get("recent"))), warning="", cached=False)
    except ValueError:
        return None
