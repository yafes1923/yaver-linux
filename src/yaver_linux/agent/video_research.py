# SPDX-License-Identifier: GPL-3.0-or-later
"""Hafif video araştırması ve erişilebilir altyazı/zaman damgası inceleme araçları.

Temel ilkeler:
- Ağır yerel model, yeni servis veya ücretli API gerektirmez (yalnız standart kütüphane + mevcut web araması).
- Video bulma (`search_videos`, `analyzed=False`) ile video içeriğini gerçekten inceleme
  (`inspect_video_transcript`, `analyzed=True`) kesin olarak ayrılır.
- Altyazı/döküme erişilemeyen hiçbir video izlenmiş gibi yorumlanmaz; zaman damgası uydurulmaz.
- Dışarıdan gelen tüm altyazı metinleri `UntrustedContent` sınırıyla sarılır.
"""
from __future__ import annotations

import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from .contracts import TrustBoundary, UntrustedContent

_VIDEO_HOSTS = frozenset({
    "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
    "vimeo.com", "www.vimeo.com", "dailymotion.com", "www.dailymotion.com",
})
_YOUTUBE_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"})
_YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_MAX_HTML_BYTES = 2 * 1024 * 1024
_MAX_CAPTION_BYTES = 1 * 1024 * 1024


def format_timestamp(seconds: float) -> str:
    sec = max(0, int(seconds))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _parse_t_param(raw: str) -> int:
    s = str(raw or "").strip().lower()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?", s)
    if not m or not any(m.groups()):
        return 0
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


def parse_video_url(url: str) -> dict[str, Any] | None:
    """Kamusal video bağlantısını ayrıştırır; geçersiz veya güvensiz URL için None döndürür."""
    u = str(url or "").strip()
    parts = urllib.parse.urlsplit(u)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or host not in _VIDEO_HOSTS or parts.username or parts.password:
        return None
    qs = urllib.parse.parse_qs(parts.query)
    start_s = _parse_t_param((qs.get("t") or qs.get("start") or [""])[0])
    if host in _YOUTUBE_HOSTS:
        vid = ""
        if host == "youtu.be":
            vid = parts.path.strip("/").split("/", 1)[0]
        elif parts.path.startswith("/watch"):
            vid = (qs.get("v") or [""])[0]
        elif parts.path.startswith(("/shorts/", "/embed/", "/live/")):
            segs = [s for s in parts.path.split("/") if s]
            vid = segs[1] if len(segs) >= 2 else ""
        if not _YT_ID_RE.fullmatch(vid):
            return None
        canonical = f"https://www.youtube.com/watch?v={vid}"
        deep = f"{canonical}&t={start_s}s" if start_s > 0 else canonical
        return {"platform": "youtube", "video_id": vid, "canonical_url": canonical, "url": deep, "start_seconds": start_s}
    canonical = urllib.parse.urlunsplit(("https", host, parts.path.rstrip("/") or "/", "", ""))
    return {"platform": host.removeprefix("www.").split(".", 1)[0], "video_id": parts.path.strip("/"),
            "canonical_url": canonical, "url": u, "start_seconds": start_s}


def build_timestamp_url(canonical_url: str, seconds: float) -> str:
    parsed = parse_video_url(canonical_url)
    sec = max(0, int(seconds))
    if not parsed:
        return canonical_url
    if parsed["platform"] == "youtube":
        return f"{parsed['canonical_url']}&t={sec}s" if sec > 0 else parsed["canonical_url"]
    return f"{parsed['canonical_url']}#t={sec}s" if sec > 0 else parsed["canonical_url"]


def _turkish_score(title: str, snippet: str) -> int:
    txt = f"{title} {snippet}".casefold()
    score = 0
    if any(ch in txt for ch in "çğıöşü"):
        score += 3
    if any(w in txt for w in ("türkçe", "turkce", "nasıl", "kurulum", "rehber", "ders", "anlatım", "ayar")):
        score += 2
    return score


def _extract_yt_initial_data(search_html: str) -> dict[str, Any] | None:
    marker_idx = search_html.find("ytInitialData")
    if marker_idx < 0:
        return None
    obj_start = search_html.find("{", marker_idx)
    if obj_start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    obj_end = -1
    for pos in range(obj_start, min(len(search_html), obj_start + 1_800_000)):
        ch = search_html[pos]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    obj_end = pos + 1
                    break
    if obj_end <= obj_start:
        return None
    try:
        parsed = json.loads(search_html[obj_start:obj_end])
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _iter_video_renderers(node: Any):
    if isinstance(node, dict):
        vr = node.get("videoRenderer")
        if isinstance(vr, dict):
            yield vr
        for v in node.values():
            if isinstance(v, (dict, list)):
                yield from _iter_video_renderers(v)
    elif isinstance(node, list):
        for item in node:
            if isinstance(item, (dict, list)):
                yield from _iter_video_renderers(item)


def _search_youtube_public(
    query: str,
    *,
    prefer_turkish: bool,
    limit: int,
    fetch_fn: Callable[[str], str],
) -> list[dict[str, Any]]:
    params = {"search_query": query, "sp": "EgIQAQ=="}
    if prefer_turkish:
        params.update({"hl": "tr", "gl": "TR"})
    url = "https://www.youtube.com/results?" + urllib.parse.urlencode(params)
    try:
        html_doc = fetch_fn(url)
    except Exception:
        return []
    data = _extract_yt_initial_data(html_doc)
    if not data:
        return []
    rows: list[dict[str, Any]] = []
    for vr in _iter_video_renderers(data):
        vid = str(vr.get("videoId") or "").strip()
        if not _YT_ID_RE.fullmatch(vid):
            continue
        title_runs = (vr.get("title") or {}).get("runs") or ()
        title = "".join(str(r.get("text") or "") for r in title_runs if isinstance(r, dict)).strip()
        if not title:
            title = str(((vr.get("title") or {}).get("simpleText")) or "").strip()
        owner_runs = ((vr.get("longBylineText") or vr.get("ownerText") or {}).get("runs")) or ()
        owner = "".join(str(r.get("text") or "") for r in owner_runs if isinstance(r, dict)).strip()
        dur = str(((vr.get("lengthText") or {}).get("simpleText")) or "").strip()
        snip_parts = []
        for dm in (vr.get("detailedMetadataSnippets") or ()):
            if not isinstance(dm, dict):
                continue
            for sr in ((dm.get("snippetText") or {}).get("runs") or ()):
                if isinstance(sr, dict) and sr.get("text"):
                    snip_parts.append(str(sr["text"]))
        description = " ".join("".join(snip_parts).split()).strip()[:200]
        thumb_url = ""
        thumbs = (vr.get("thumbnail") or {}).get("thumbnails") or ()
        if isinstance(thumbs, list):
            for th in reversed(thumbs):
                if isinstance(th, dict):
                    cand = str(th.get("url") or "").strip()
                    if cand.startswith("https://"):
                        thumb_url = cand
                        break
        snippet = " · ".join(p for p in (owner, dur, description) if p)
        rows.append({
            "title": title,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "channel": owner[:80],
            "duration": dur[:20],
            "thumbnail_url": thumb_url[:260],
            "description": description,
            "snippet": snippet[:240],
        })
        if len(rows) >= max(limit * 2, 10):
            break
    return rows


def search_videos(
    query: str,
    *,
    search_fn: Callable[[str, int], list[dict[str, Any]]],
    prefer_turkish: bool = True,
    max_results: int = 6,
    fetch_fn: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Mevcut web aramasıyla gerçek video bağlantıları bulur (içeriği izlemiş gibi davranmaz)."""
    q = str(query or "").strip()
    if not q:
        return {"ok": False, "verified": False, "analyzed": False, "videos": [], "error": "Video arama sorgusu boş."}
    limit = max(1, min(10, int(max_results or 6)))
    queries = [f"{q} site:youtube.com" + (" Türkçe" if prefer_turkish and "türkçe" not in q.casefold() else "")]
    if prefer_turkish:
        queries.append(f"{q} site:youtube.com")

    seen_ids: set[str] = set()
    videos: list[dict[str, Any]] = []

    def _collect_rows(raw_rows: list[dict[str, Any]]) -> None:
        for row in raw_rows:
            if not isinstance(row, dict):
                continue
            parsed = parse_video_url(str(row.get("url") or ""))
            if not parsed:
                continue
            key = f"{parsed['platform']}:{parsed['video_id']}"
            if key in seen_ids:
                continue
            seen_ids.add(key)
            title = str(row.get("title") or "").strip()
            snippet = str(row.get("snippet") or "").strip()
            channel = str(row.get("channel") or "").strip()[:80]
            duration = str(row.get("duration") or "").strip()[:20]
            raw_thumb = str(row.get("thumbnail_url") or "").strip()
            thumbnail_url = raw_thumb[:260] if raw_thumb.startswith("https://") else ""
            description = str(row.get("description") or "").strip()[:200]
            if not description and snippet:
                # Extract clean short description only from actual returned snippet; never fabricate.
                desc_cand = snippet
                for part in (channel, duration):
                    if part and desc_cand.startswith(part):
                        desc_cand = desc_cand[len(part):].lstrip(" ·-—")
                description = desc_cand[:200]
            tr_score = _turkish_score(title, snippet)
            videos.append({
                "title": title or parsed["canonical_url"],
                "url": parsed["canonical_url"],
                "platform": parsed["platform"],
                "video_id": parsed["video_id"],
                "channel": channel,
                "duration": duration,
                "thumbnail_url": thumbnail_url,
                "description": description,
                "snippet": snippet[:240],
                "likely_turkish": tr_score >= 2,
                "_tr_score": tr_score,
                "analyzed": False,
            })

    # YouTube's own search answers in ~0.4 s with channel and duration; two web searches took 4.5 s, spent search
    # quota and found fewer videos. The web is asked only when that is not enough.
    yt_q = q + (" Türkçe" if prefer_turkish and "türkçe" not in q.casefold() else "")
    asked_youtube = callable(fetch_fn)
    if asked_youtube:
        # The word "Türkçe" pulls YouTube away from the subject, so the plain query is asked too and goes first.
        plain = re.sub(r"(?i)\s*\bt[üu]rk[çc]e\b", "", q).strip() or q
        asked = list(dict.fromkeys((plain, yt_q))) if prefer_turkish else [q]
        with ThreadPoolExecutor(max_workers=2) as pool:
            for rows in pool.map(lambda one: _search_youtube_public(
                    one, prefer_turkish=prefer_turkish, limit=limit, fetch_fn=fetch_fn), asked):
                _collect_rows(rows)
        words = {w[:5] for w in re.findall(r"\w{4,}", plain.casefold())}
        for video in videos:
            text = f"{video['title']} {video['description']}".casefold()
            video["_match"] = sum(w in text for w in words)

    for sq in queries:
        if len(videos) >= min(limit, 3):
            break
        try:
            raw_rows = search_fn(sq, limit * 2) or []
        except Exception:
            raw_rows = []
        _collect_rows(raw_rows)
        if len(videos) >= limit:
            break

    # SearXNG/ücretsiz RSS web araması video bağlantısı döndüremediğinde kamusal YouTube arama akışını dene
    # (aynı HTTPS istemcisi; API anahtarı veya anti-bot aşımı yok).
    if not videos:
        effective_fetch = fetch_fn if callable(fetch_fn) else _default_fetch_text
        if not asked_youtube:
            _collect_rows(_search_youtube_public(yt_q, prefer_turkish=prefer_turkish, limit=limit, fetch_fn=effective_fetch))
        if not videos and prefer_turkish:
            _collect_rows(_search_youtube_public(q, prefer_turkish=False, limit=limit, fetch_fn=effective_fetch))

    if prefer_turkish:
        # On the subject first, Turkish second: a Turkish video about something else is not an answer.
        best = max((int(v.get("_match", 0)) for v in videos), default=0)
        videos.sort(key=lambda v: (int(v.get("_match", 0)) * 2 < best, -int(v.get("_tr_score", 0)), -int(v.get("_match", 0))))
    for v in videos:
        v.pop("_tr_score", None)
        v.pop("_match", None)
    videos = videos[:limit]
    if not videos:
        return {
            "ok": False,
            "verified": True,
            "analyzed": False,
            "videos": [],
            "error": "Bu sorgu için doğrulanmış video bağlantısı bulunamadı.",
            "summary": "Bu sorgu için doğrulanmış video bağlantısı bulunamadı.",
        }
    lines = []
    for v in videos:
        meta = " · ".join(p for p in (v.get("channel"), v.get("duration")) if p)
        lang_tag = " (Türkçe)" if v["likely_turkish"] else ""
        tail = f" — {meta}" if meta else ""
        desc = str(v.get("description") or "").strip()
        if desc:
            tail += f": {desc[:120]}"
        lines.append(f"- [{v['title']}]({v['url']}){lang_tag}{tail}")
    return {
        "ok": True,
        "verified": True,
        "analyzed": False,
        "query": q,
        "prefer_turkish": prefer_turkish,
        "count": len(videos),
        "videos": videos,
        "honesty_note_tr": "Yalnızca gerçek video bağlantıları bulundu; video içeriği/altyazısı henüz incelenmedi.",
        "summary": f"{len(videos)} doğrulanmış video bağlantısı bulundu (içerik henüz incelenmedi):\n" + "\n".join(lines),
    }


def _default_fetch_text(url: str, *, max_bytes: int = _MAX_HTML_BYTES, timeout_s: float = 10.0) -> str:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not (host in _YOUTUBE_HOSTS or host.endswith(".youtube.com")):
        raise ValueError("Yalnızca güvenilir HTTPS video/altyazı adresleri okunabilir.")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
            "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.7",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raw = raw[:max_bytes]
    return raw.decode("utf-8", errors="replace")


def _extract_caption_tracks(watch_html: str) -> tuple[str, list[dict[str, Any]]]:
    title_m = re.search(r"<title>(.*?)</title>", watch_html, re.S | re.I)
    title = html.unescape(re.sub(r"\s*-\s*YouTube\s*$", "", title_m.group(1)).strip()) if title_m else ""
    idx = watch_html.find('"captionTracks":')
    if idx < 0:
        return title, []
    arr_start = watch_html.find("[", idx)
    if arr_start < 0:
        return title, []
    depth = 0
    in_str = False
    esc = False
    arr_end = -1
    for pos in range(arr_start, min(len(watch_html), arr_start + 120_000)):
        ch = watch_html[pos]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    arr_end = pos + 1
                    break
    if arr_end <= arr_start:
        return title, []
    try:
        tracks = json.loads(watch_html[arr_start:arr_end])
        return title, [t for t in tracks if isinstance(t, dict) and t.get("baseUrl")]
    except ValueError:
        return title, []


def _parse_timedtext(raw: str) -> list[dict[str, Any]]:
    text = raw.strip()
    if not text:
        return []
    segments: list[dict[str, Any]] = []
    if text.startswith("{"):
        try:
            data = json.loads(text)
            for ev in data.get("events") or ():
                if not isinstance(ev, dict):
                    continue
                segs = ev.get("segs") or ()
                line = "".join(str(s.get("utf8") or "") for s in segs if isinstance(s, dict)).replace("\n", " ").strip()
                if not line:
                    continue
                start_s = float(ev.get("tStartMs") or 0) / 1000.0
                dur_s = float(ev.get("dDurationMs") or 0) / 1000.0
                segments.append({"start_s": round(start_s, 1), "duration_s": round(dur_s, 1),
                                 "timestamp": format_timestamp(start_s), "text": html.unescape(line)})
            return segments
        except ValueError:
            return []
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    for elem in root.findall(".//text"):
        line = html.unescape("".join(elem.itertext())).replace("\n", " ").strip()
        if not line:
            continue
        start_s = float(elem.attrib.get("start") or 0.0)
        dur_s = float(elem.attrib.get("dur") or 0.0)
        segments.append({"start_s": round(start_s, 1), "duration_s": round(dur_s, 1),
                         "timestamp": format_timestamp(start_s), "text": line})
    return segments


def _match_topic_segments(segments: list[dict[str, Any]], topic: str, canonical_url: str, *, limit: int = 5) -> list[dict[str, Any]]:
    words = [w for w in re.findall(r"[a-zçğıöşü0-9]{3,}", str(topic or "").casefold())]
    if not words or not segments:
        return []
    scored: list[tuple[int, dict[str, Any]]] = []
    for seg in segments:
        low = seg["text"].casefold()
        score = sum(1 for w in words if w in low)
        if score > 0:
            scored.append((score, {
                "start_s": seg["start_s"],
                "timestamp": seg["timestamp"],
                "url": build_timestamp_url(canonical_url, seg["start_s"]),
                "text": seg["text"][:220],
            }))
    scored.sort(key=lambda x: (-x[0], x[1]["start_s"]))
    return [item for _, item in scored[:limit]]


def inspect_video_transcript(
    url: str,
    *,
    topic: str = "",
    prefer_langs: tuple[str, ...] = ("tr", "en"),
    max_chars: int = 5500,
    fetch_fn: Callable[[str], str] = _default_fetch_text,
) -> dict[str, Any]:
    """Erişilebilir video altyazılarını okuyup doğrulanabilir zaman damgaları çıkarır.

    Altyazıya erişilemezse KESİNLİKLE tahmin/uydurma yapmaz (`analyzed=False, transcript_available=False`).
    """
    parsed = parse_video_url(url)
    if not parsed:
        return {
            "ok": False, "verified": True, "analyzed": False, "transcript_available": False,
            "error": "Geçerli ve desteklenen bir kamusal video bağlantısı verilmedi.",
            "summary": "Geçerli bir video bağlantısı verilmedi; içerik incelenemedi.",
        }
    if parsed["platform"] != "youtube":
        return {
            "ok": False, "verified": True, "analyzed": False, "transcript_available": False,
            "url": parsed["canonical_url"],
            "error": f"{parsed['platform']} için doğrudan altyazı dökümü desteklenmiyor; video izlenmiş gibi yorumlanamaz.",
            "summary": f"{parsed['platform']} videosunun altyazısına erişilemedi; içerik izlenmiş gibi yorumlanamaz.",
        }
    try:
        watch_html = fetch_fn(parsed["canonical_url"])
    except Exception as exc:
        return {
            "ok": False, "verified": True, "analyzed": False, "transcript_available": False,
            "url": parsed["canonical_url"],
            "error": f"Video sayfasına erişilemedi ({exc}); içerik izlenmiş gibi yorumlanamaz.",
            "summary": "Video sayfasına erişilemedi; içerik analiz edilemedi.",
        }

    title, tracks = _extract_caption_tracks(watch_html)
    if not tracks:
        return {
            "ok": False, "verified": True, "analyzed": False, "transcript_available": False,
            "title": title, "url": parsed["canonical_url"],
            "error": "Bu videoda erişilebilir altyazı (caption) bulunamadı; içerik izlenmiş gibi yorumlanamaz.",
            "summary": f"'{title or parsed['canonical_url']}' için erişilebilir altyazı bulunamadı; içerik izlenmiş gibi anlatılamaz.",
        }

    def _track_rank(tr: dict[str, Any]) -> tuple[int, int]:
        lang = str(tr.get("languageCode") or "").lower().split("-", 1)[0]
        is_asr = 1 if str(tr.get("kind") or "").lower() == "asr" else 0
        try:
            lang_idx = prefer_langs.index(lang)
        except ValueError:
            lang_idx = len(prefer_langs) + 1
        return (lang_idx, is_asr)

    chosen = sorted(tracks, key=_track_rank)[0]
    cap_url = str(chosen.get("baseUrl") or "")
    if "fmt=" not in cap_url:
        cap_url += ("&" if "?" in cap_url else "?") + "fmt=json3"
    try:
        raw_cap = fetch_fn(cap_url)
    except Exception as exc:
        return {
            "ok": False, "verified": True, "analyzed": False, "transcript_available": False,
            "title": title, "url": parsed["canonical_url"],
            "error": f"Altyazı akışı okunamadı ({exc}); içerik analiz edilemedi.",
            "summary": "Altyazı akışı okunamadı; içerik analiz edilemedi.",
        }

    segments = _parse_timedtext(raw_cap)
    if not segments:
        return {
            "ok": False, "verified": True, "analyzed": False, "transcript_available": False,
            "title": title, "url": parsed["canonical_url"],
            "error": "Altyazı içeriği boş veya çözümlenemedi; içerik izlenmiş gibi yorumlanamaz.",
            "summary": "Altyazı içeriği çözümlenemedi; içerik analiz edilemedi.",
        }

    matched = _match_topic_segments(segments, topic, parsed["canonical_url"]) if topic else []
    formatted_lines = [f"[{s['timestamp']}] {s['text']}" for s in segments]
    joined = "\n".join(formatted_lines)
    limit = max(800, min(9000, int(max_chars or 5500)))
    clipped = joined[:limit]
    wrapped = UntrustedContent.wrap(
        TrustBoundary.EXTERNAL_DOCUMENT,
        clipped,
        origin_label=f"video_transcript:{parsed['video_id']}",
        max_chars=limit,
    )
    lang_code = str(chosen.get("languageCode") or "unknown")
    is_auto = str(chosen.get("kind") or "").lower() == "asr"
    best_jump = matched[0]["url"] if matched else parsed["url"]
    return {
        "ok": True,
        "verified": True,
        "analyzed": True,
        "transcript_available": True,
        "title": title,
        "url": parsed["canonical_url"],
        "best_timestamp_url": best_jump,
        "language": lang_code,
        "auto_generated_captions": is_auto,
        "segment_count": len(segments),
        "matched_sections": matched,
        "transcript_excerpt": clipped,
        "untrusted": wrapped.to_safe_dict(),
        "summary": (
            f"'{title or parsed['video_id']}' altyazısı incelendi ({lang_code}"
            + (", otomatik altyazı" if is_auto else ", resmî altyazı")
            + f", {len(segments)} zaman damgalı bölüm)."
            + (f" İlgili başlangıç: {matched[0]['timestamp']} ({matched[0]['url']})." if matched else "")
        ),
    }
