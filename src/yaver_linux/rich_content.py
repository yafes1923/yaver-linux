"""Structured rich-content engine for Yaver Linux conversations.

Provides:
- Safe, zero-dependency syntax highlighting (`highlight_code_html`) with strict HTML escaping
  and credential redaction.
- Validated rich block parsing (`parse_rich_blocks`) for Markdown, code blocks, interactive
  tables, structured charts (`yaver-chart`), and semantic info cards (`yaver-card`) with
  streaming-safe handling of incomplete fences/JSON.
- Verified generated file & PDF/document preview builder (`build_file_card`) using native
  PySide6 `QtPdf` (zero external dependencies) and safe bounded text/ODS/DOCX snippets.
- Incremental sentence segmenter (`StreamingSpeechSegmenter`) for low-latency streaming TTS.
- Honest tool-activity progress text (`friendly_tool_progress`) derived strictly from real tool calls.
"""
from __future__ import annotations

import base64
import hashlib
from html import escape
import ipaddress
import json
import math
from pathlib import Path
import re
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlparse
import xml.etree.ElementTree as ET
import zipfile

from .presentation import command_preview_allowed, _SOURCE_APPENDIX, _is_table_sep, _split_table_row

# ---------------------------------------------------------------------------
# 1. Syntax Highlighting (Zero-dependency, strict HTML-escaped)
# ---------------------------------------------------------------------------

_LANG_ALIASES: dict[str, str] = {
    "py": "python", "python3": "python", "python": "python",
    "sh": "bash", "bash": "bash", "shell": "bash", "zsh": "bash", "console": "bash", "fish": "fish",
    "js": "javascript", "javascript": "javascript", "mjs": "javascript",
    "ts": "typescript", "typescript": "typescript", "jsx": "javascript", "tsx": "typescript",
    "json": "json", "jsonl": "json",
    "html": "html", "xml": "html", "qml": "qml",
    "css": "css", "scss": "css",
    "sql": "sql",
    "yaml": "yaml", "yml": "yaml", "toml": "yaml",
    "md": "markdown", "markdown": "markdown",
    "c": "c", "cpp": "cpp", "c++": "cpp", "h": "c", "hpp": "cpp", "rs": "rust", "rust": "rust", "go": "go",
}

_KEYWORDS: dict[str, frozenset[str]] = {
    "python": frozenset({
        "False", "None", "True", "and", "as", "assert", "async", "await", "break", "class",
        "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global",
        "if", "import", "in", "is", "lambda", "match", "case", "nonlocal", "not", "or", "pass",
        "raise", "return", "try", "while", "with", "yield",
    }),
    "bash": frozenset({
        "if", "then", "else", "elif", "fi", "for", "in", "do", "done", "while", "until",
        "case", "esac", "function", "return", "local", "export", "readonly", "unset", "exit",
        "echo", "printf", "cd", "sudo", "set", "source",
    }),
    "fish": frozenset({
        "if", "else", "end", "for", "in", "while", "switch", "case", "function", "return",
        "set", "and", "or", "not", "begin", "break", "continue", "echo", "printf", "cd", "status",
    }),
    "javascript": frozenset({
        "async", "await", "break", "case", "catch", "class", "const", "continue", "default",
        "delete", "do", "else", "export", "extends", "false", "finally", "for", "from",
        "function", "if", "import", "in", "instanceof", "let", "new", "null", "of", "return",
        "static", "super", "switch", "this", "throw", "true", "try", "typeof", "undefined",
        "var", "void", "while", "yield",
    }),
    "typescript": frozenset({
        "async", "await", "boolean", "break", "case", "catch", "class", "const", "continue",
        "default", "do", "else", "enum", "export", "extends", "false", "finally", "for",
        "from", "function", "if", "implements", "import", "in", "interface", "let", "new",
        "null", "number", "of", "private", "public", "readonly", "return", "string", "switch",
        "this", "throw", "true", "try", "type", "typeof", "undefined", "void", "while",
    }),
    "sql": frozenset({
        "SELECT", "FROM", "WHERE", "INSERT", "INTO", "VALUES", "UPDATE", "SET", "DELETE",
        "CREATE", "TABLE", "INDEX", "VIEW", "DROP", "ALTER", "JOIN", "LEFT", "RIGHT", "INNER",
        "OUTER", "ON", "AS", "AND", "OR", "NOT", "IN", "IS", "NULL", "ORDER", "BY", "GROUP",
        "HAVING", "LIMIT", "OFFSET", "DISTINCT", "COUNT", "SUM", "AVG", "MIN", "MAX", "CASE",
        "WHEN", "THEN", "ELSE", "END", "PRIMARY", "KEY", "FOREIGN", "REFERENCES", "UNION",
    }),
    "rust": frozenset({
        "as", "async", "await", "break", "const", "continue", "crate", "else", "enum", "extern",
        "false", "fn", "for", "if", "impl", "in", "let", "loop", "match", "mod", "move", "mut",
        "pub", "ref", "return", "self", "Self", "static", "struct", "super", "trait", "true",
        "type", "unsafe", "use", "where", "while",
    }),
    "go": frozenset({
        "break", "case", "chan", "const", "continue", "default", "defer", "else", "fallthrough",
        "for", "func", "go", "goto", "if", "import", "interface", "map", "package", "range",
        "return", "select", "struct", "switch", "type", "var", "true", "false", "nil",
    }),
    "c": frozenset({
        "auto", "break", "case", "char", "const", "continue", "default", "do", "double", "else",
        "enum", "extern", "float", "for", "goto", "if", "inline", "int", "long", "return",
        "short", "signed", "sizeof", "static", "struct", "switch", "typedef", "union",
        "unsigned", "void", "volatile", "while", "NULL", "true", "false",
    }),
    "cpp": frozenset({
        "auto", "bool", "break", "case", "catch", "char", "class", "const", "constexpr",
        "continue", "default", "delete", "do", "double", "else", "enum", "explicit", "false",
        "float", "for", "if", "inline", "int", "long", "namespace", "new", "nullptr", "override",
        "private", "protected", "public", "return", "short", "sizeof", "static", "struct",
        "switch", "template", "this", "throw", "true", "try", "typename", "using", "virtual",
        "void", "while",
    }),
    "qml": frozenset({
        "import", "property", "readonly", "required", "signal", "function", "var", "const",
        "let", "if", "else", "for", "while", "return", "true", "false", "null", "Component",
        "Item", "Rectangle", "Text", "ColumnLayout", "RowLayout", "ListView", "Repeater",
    }),
}

_PY_BUILTINS = frozenset({
    "print", "input", "len", "range", "int", "float", "str", "bool", "list", "dict", "set",
    "tuple", "sum", "min", "max", "round", "abs", "sorted", "enumerate", "zip", "map",
    "filter", "open", "type", "isinstance", "Exception", "ValueError", "TypeError",
})

_GENERIC_TOKEN_RE = re.compile(
    r'(?P<comment>#[^\n]*|//[^\n]*|--[^\n]*|/\*[\s\S]*?\*/)'
    r'|(?P<string>"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`(?:\\.|[^`\\])*`)'
    r'|(?P<number>\b0x[0-9a-fA-F]+\b|\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)'
    r'|(?P<var>\$\{?[A-Za-z_][A-Za-z0-9_]*\}?)'
    r'|(?P<ident>\b[A-Za-z_][A-Za-z0-9_]*\b)'
)

_HTML_TOKEN_RE = re.compile(
    r'(?P<comment><!--[\s\S]*?-->)'
    r'|(?P<tag></?[A-Za-z][A-Za-z0-9:-]*)'
    r'|(?P<attr>\b[A-Za-z_:][A-Za-z0-9_.:-]*(?=\s*=))'
    r'|(?P<string>"[^"]*"|\'[^\']*\')'
)


def _palette(theme: str) -> dict[str, str]:
    if theme == "sandstone":
        # Dark ink on the light sand code background (all ≥4.5:1 on #F3EDE2).
        return {"text": "#1C2433", "keyword": "#8E3514", "builtin": "#1F5A82", "string": "#6B4A00",
                "number": "#14633B", "comment": "#5E6470", "key": "#1F5A82", "var": "#6B3C8C",
                "tag": "#8E3514", "attr": "#1F5A82"}
    is_blue = theme == "classic_blue"
    return {
        "text": "#e4eef7" if is_blue else "#e6edf3",
        "keyword": "#58e0d8" if is_blue else "#22D3EE",
        "builtin": "#9fd3ff" if is_blue else "#93C5FD",
        "string": "#f2cc8f" if is_blue else "#E5C07B",
        "number": "#7ee787" if is_blue else "#6EE7B7",
        "comment": "#7a95ab" if is_blue else "#8C959E",
        "key": "#79c0ff" if is_blue else "#67E8F9",
        "var": "#d2a8ff" if is_blue else "#C4B5FD",
        "tag": "#58e0d8" if is_blue else "#22D3EE",
        "attr": "#9fd3ff" if is_blue else "#93C5FD",
    }


def highlight_code_html(code: str, language: str = "", theme: str = "obsidian") -> str:
    """Return safe, strictly HTML-escaped syntax-highlighted HTML for Qt TextEdit.RichText."""
    raw = str(code or "")
    if not raw:
        return ""
    if not command_preview_allowed(raw):
        return f'<span style="color:#D4A742">{escape("Gizli bilgi içeren komut gösterilmiyor.")}</span>'

    pal = _palette(theme)
    lang = _LANG_ALIASES.get(str(language or "").strip().lower(), str(language or "").strip().lower())
    # Cap highlighting work on gigantic code blocks so UI never stalls
    if len(raw) > 24_000:
        return f'<pre style="margin:0;font-family:monospace;color:{pal["text"]}">{escape(raw)}</pre>'

    if lang == "json":
        out = _highlight_json(raw, pal)
    elif lang == "html":
        out = _highlight_html(raw, pal)
    elif lang == "yaml":
        out = _highlight_yaml(raw, pal)
    elif lang == "css":
        out = _highlight_css(raw, pal)
    elif lang == "markdown":
        out = _highlight_markdown_code(raw, pal)
    elif lang in _KEYWORDS:
        out = _highlight_generic(raw, lang, pal)
    else:
        out = escape(raw)

    return f'<pre style="margin:0;font-family:monospace;white-space:pre;color:{pal["text"]}">{out}</pre>'


def _span(color: str, text: str, *, bold: bool = False, italic: bool = False) -> str:
    style = f"color:{color}"
    if bold:
        style += ";font-weight:600"
    if italic:
        style += ";font-style:italic"
    return f'<span style="{style}">{escape(text)}</span>'


def _highlight_generic(raw: str, lang: str, pal: dict[str, str]) -> str:
    kws = _KEYWORDS.get(lang, frozenset())
    is_sql = lang == "sql"
    is_py = lang == "python"
    parts: list[str] = []
    pos = 0
    for m in _GENERIC_TOKEN_RE.finditer(raw):
        if m.start() > pos:
            parts.append(escape(raw[pos:m.start()]))
        kind = m.lastgroup
        tok = m.group(0)
        if kind == "comment":
            # Avoid matching '--' in non-SQL/bash contexts unless SQL
            if tok.startswith("--") and not is_sql:
                parts.append(escape(tok))
            elif tok.startswith("#") and lang in ("javascript", "typescript", "c", "cpp", "rust", "go", "qml"):
                parts.append(escape(tok))
            else:
                parts.append(_span(pal["comment"], tok, italic=True))
        elif kind == "string":
            parts.append(_span(pal["string"], tok))
        elif kind == "number":
            parts.append(_span(pal["number"], tok))
        elif kind == "var":
            parts.append(_span(pal["var"], tok))
        elif kind == "ident":
            probe = tok.upper() if is_sql else tok
            if probe in kws:
                parts.append(_span(pal["keyword"], tok, bold=True))
            elif is_py and tok in _PY_BUILTINS:
                parts.append(_span(pal["builtin"], tok))
            else:
                parts.append(escape(tok))
        pos = m.end()
    if pos < len(raw):
        parts.append(escape(raw[pos:]))
    return "".join(parts)


def _highlight_json(raw: str, pal: dict[str, str]) -> str:
    token_re = re.compile(
        r'(?P<key>"(?:\\.|[^"\\\n])*"(?=\s*:))'
        r'|(?P<string>"(?:\\.|[^"\\\n])*")'
        r'|(?P<number>-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)'
        r'|(?P<lit>\b(?:true|false|null)\b)'
    )
    parts: list[str] = []
    pos = 0
    for m in token_re.finditer(raw):
        if m.start() > pos:
            parts.append(escape(raw[pos:m.start()]))
        k = m.lastgroup
        t = m.group(0)
        if k == "key":
            parts.append(_span(pal["key"], t))
        elif k == "string":
            parts.append(_span(pal["string"], t))
        elif k == "number":
            parts.append(_span(pal["number"], t))
        elif k == "lit":
            parts.append(_span(pal["keyword"], t, bold=True))
        pos = m.end()
    if pos < len(raw):
        parts.append(escape(raw[pos:]))
    return "".join(parts)


def _highlight_html(raw: str, pal: dict[str, str]) -> str:
    parts: list[str] = []
    pos = 0
    for m in _HTML_TOKEN_RE.finditer(raw):
        if m.start() > pos:
            parts.append(escape(raw[pos:m.start()]))
        k = m.lastgroup
        t = m.group(0)
        if k == "comment":
            parts.append(_span(pal["comment"], t, italic=True))
        elif k == "tag":
            parts.append(_span(pal["tag"], t, bold=True))
        elif k == "attr":
            parts.append(_span(pal["attr"], t))
        elif k == "string":
            parts.append(_span(pal["string"], t))
        pos = m.end()
    if pos < len(raw):
        parts.append(escape(raw[pos:]))
    return "".join(parts)


def _highlight_yaml(raw: str, pal: dict[str, str]) -> str:
    lines_out: list[str] = []
    for line in raw.splitlines():
        if line.lstrip().startswith("#"):
            lines_out.append(_span(pal["comment"], line, italic=True))
            continue
        m = re.match(r'^(\s*-?\s*)([A-Za-z0-9_.-]+)(\s*[:=]\s*)(.*)$', line)
        if m:
            prefix, key, sep, val = m.groups()
            val_html = _span(pal["string"], val) if val.startswith(('"', "'")) else (
                _span(pal["number"], val) if re.fullmatch(r'-?\d+(?:\.\d+)?', val.strip()) else (
                    _span(pal["keyword"], val, bold=True) if val.strip().lower() in ("true", "false", "null", "none") else escape(val)
                )
            )
            lines_out.append(escape(prefix) + _span(pal["key"], key) + escape(sep) + val_html)
        else:
            lines_out.append(escape(line))
    return "\n".join(lines_out)


def _highlight_css(raw: str, pal: dict[str, str]) -> str:
    token_re = re.compile(
        r'(?P<comment>/\*[\s\S]*?\*/)'
        r'|(?P<prop>\b[a-z-]+(?=\s*:))'
        r'|(?P<color>#[0-9a-fA-F]{3,8}\b)'
        r'|(?P<num>\b\d+(?:\.\d+)?(?:px|rem|em|%|vh|vw|s|ms)?\b)'
        r'|(?P<string>"[^"]*"|\'[^\']*\')'
    )
    parts: list[str] = []
    pos = 0
    for m in token_re.finditer(raw):
        if m.start() > pos:
            parts.append(escape(raw[pos:m.start()]))
        k = m.lastgroup
        t = m.group(0)
        if k == "comment":
            parts.append(_span(pal["comment"], t, italic=True))
        elif k == "prop":
            parts.append(_span(pal["key"], t))
        elif k == "color":
            parts.append(_span(pal["var"], t, bold=True))
        elif k == "num":
            parts.append(_span(pal["number"], t))
        elif k == "string":
            parts.append(_span(pal["string"], t))
        pos = m.end()
    if pos < len(raw):
        parts.append(escape(raw[pos:]))
    return "".join(parts)


def _highlight_markdown_code(raw: str, pal: dict[str, str]) -> str:
    out: list[str] = []
    for line in raw.splitlines():
        if re.match(r'^\s{0,3}#{1,6}\s+', line):
            out.append(_span(pal["keyword"], line, bold=True))
        elif line.lstrip().startswith(">"):
            out.append(_span(pal["comment"], line, italic=True))
        else:
            out.append(escape(line))
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 2. Validated Structured Content Blocks (Tables, Charts, Info Cards, Code)
# ---------------------------------------------------------------------------

_CHART_PALETTE = (
    "#22D3EE",  # Cyan (primary)
    "#3EB472",  # Green
    "#D4A742",  # Amber
    "#818CF8",  # Indigo
    "#F472B6",  # Rose
    "#38BDF8",  # Sky
    "#A78BFA",  # Violet
    "#FB923C",  # Orange
)

_ALLOWED_TONES = frozenset({"neutral", "success", "warning", "danger", "info"})
_ALLOWED_CHART_TYPES = frozenset({
    "bar", "horizontal_bar", "line", "timeseries", "finance", "pie", "donut", "progress",
})
_NUMERIC_CELL_RE = re.compile(r'^[~≈<>+\-₺$€£%]?\s*\d[\d.,\s]*(?:\s*(?:%|GB|GiB|MB|MiB|KB|TB|GHz|MHz|W|°C|ms|sn|TL|USD|EUR|₺|\$|€))?$')

_SAFE_LOCAL_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_YOUTUBE_ID_RE = re.compile(r'^[A-Za-z0-9_-]{11}$')
_VIMEO_ID_RE = re.compile(r'^\d{5,15}$')
_TED_SLUG_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_/-]{1,140}$')

_LANG_LABELS: dict[str, str] = {
    "tr": "Türkçe",
    "en": "İngilizce",
    "de": "Almanca",
    "fr": "Fransızca",
    "es": "İspanyolca",
    "ar": "Arapça",
    "ru": "Rusça",
    "ja": "Japonca",
    "ko": "Korece",
    "zh": "Çince",
    "it": "İtalyanca",
}

_ALLOWED_CALC_MODES = frozenset({
    "unit",
    "currency_rate",
    "percentage",
    "loan_emi",
    "compound",
    "power_cost",
    "download_time",
    "bmi",
    "tip_split",
})

_CALC_DEFAULT_TITLES: dict[str, str] = {
    "unit": "Birim Dönüştürücü",
    "currency_rate": "Döviz / Kur Hesaplayıcı",
    "percentage": "Yüzde Hesaplayıcı",
    "loan_emi": "Kredi Taksit Hesaplayıcı",
    "compound": "Bileşik Getiri Hesaplayıcı",
    "power_cost": "Elektrik Tüketim ve Maliyet",
    "download_time": "İndirme Süresi Hesaplayıcı",
    "bmi": "Vücut Kitle İndeksi (VKİ)",
    "tip_split": "Hesap Bölüşüm ve Bahşiş",
}

# What the calculator asks for. A value nobody gave is only an example, and the card has to say so.
_CALC_LABELS: dict[str, str] = {
    "value": "değer", "amount": "tutar", "rate": "kur", "base": "ana sayı", "percent": "yüzde", "principal": "tutar",
    "annualRate": "yıllık oran", "months": "vade", "years": "süre", "watts": "güç", "hoursPerDay": "günlük kullanım", "days": "gün",
    "kwhPrice": "kWh fiyatı", "sizeValue": "boyut", "speedMbps": "hız", "weightKg": "kilo", "heightCm": "boy", "bill": "hesap",
    "tipPercent": "bahşiş oranı", "people": "kişi sayısı",
}

_ALLOWED_UNIT_CATEGORIES = frozenset({"length", "weight", "temperature", "data", "speed"})
_ALLOWED_UNITS_BY_CAT: dict[str, frozenset[str]] = {
    "length": frozenset({"mm", "cm", "m", "km", "in", "ft", "mi"}),
    "weight": frozenset({"mg", "g", "kg", "t", "oz", "lb"}),
    "temperature": frozenset({"C", "F", "K"}),
    "data": frozenset({"KB", "MB", "GB", "TB", "KiB", "MiB", "GiB", "TiB"}),
    "speed": frozenset({"m/s", "km/h", "mph", "Mbps", "MB/s"}),
}
_ALLOWED_PERCENT_OPS = frozenset({"of", "increase", "decrease", "change"})


def _clean_text(value: Any, max_len: int = 200) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    s = str(value).replace("\x00", "").strip()
    return s[:max_len]


def _is_private_or_local_host(hostname: str) -> bool:
    host = (hostname or "").strip().lower().rstrip(".")
    if not host:
        return True
    if host in ("localhost", "localhost.localdomain", "ip6-localhost", "0.0.0.0"):
        return True
    if host.endswith((".local", ".internal", ".localhost", ".home.arpa")):
        return True
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        return (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        )
    except ValueError:
        return "." not in host


def _sanitize_http_url(url: Any, *, https_only: bool = False) -> str:
    """Allow only safe public HTTP(S) URLs. Blocks javascript:, file:, data:, private/loopback IPs."""
    raw = _clean_text(url, max_len=2048)
    if not raw or any(ch.isspace() for ch in raw):
        return ""
    try:
        parsed = urlparse(raw)
    except Exception:
        return ""
    scheme = (parsed.scheme or "").lower()
    if https_only:
        if scheme != "https":
            return ""
    elif scheme not in ("https", "http"):
        return ""
    if parsed.username or parsed.password:
        return ""
    host = (parsed.hostname or "").strip().lower()
    if _is_private_or_local_host(host):
        return ""
    return raw


# A card loads its picture as soon as it is seen, and the address is written by the model: any other host could be told
# something through it without a click. The owner of a page cannot read the logs of these.
_CARD_IMAGE_HOSTS = frozenset({"i.ytimg.com", "img.youtube.com", "i.vimeocdn.com", "upload.wikimedia.org"})


def _sanitize_image_url(url: Any, *, allow_local: bool = True) -> str:
    """Allow raster images of a few public picture hosts or verified non-sensitive local raster files."""
    raw = _clean_text(url, max_len=2048)
    if not raw:
        return ""
    low = raw.lower()
    if low.startswith(("javascript:", "vbscript:", "data:", "blob:")):
        return ""
    if low.startswith("file://") or (allow_local and raw.startswith("/")):
        if not allow_local:
            return ""
        try:
            local_str = urlparse(raw).path if low.startswith("file://") else raw
            p = Path(local_str).expanduser().resolve()
            if any(part in _SENSITIVE_PREVIEW_PARTS for part in p.parts):
                return ""
            if p.suffix.lower() not in _SAFE_LOCAL_IMAGE_EXTS:
                return ""
            if not p.is_file():
                return ""
            return p.as_uri()
        except Exception:
            return ""
    safe = _sanitize_http_url(raw, https_only=False)
    if not safe:
        return ""
    path_low = (urlparse(safe).path or "").lower()
    if path_low.endswith((".svg", ".svgz")) or (urlparse(safe).hostname or "").lower() not in _CARD_IMAGE_HOSTS:
        return ""
    return safe


def sanitize_video_embed_url(url: Any) -> tuple[str, str, bool, str, str]:
    """Validate and normalize a video URL into a privacy-safe HTTPS embed URL.

    Returns `(embed_url, source_url, embed_allowed, provider, auto_thumbnail_url)`.
    Only allowlisted HTTPS embed hosts are permitted:
    - youtube-nocookie.com/embed/<id>
    - youtube.com / youtu.be -> normalized to https://www.youtube-nocookie.com/embed/<id>?autoplay=0&rel=0
    - player.vimeo.com/video/<id> / vimeo.com/<id> -> https://player.vimeo.com/video/<id>?autoplay=0&dnt=1
    - embed.ted.com/talks/<slug>
    """
    safe = _sanitize_http_url(url, https_only=False)
    if not safe:
        return "", "", False, "", ""
    parsed = urlparse(safe)
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    query = parse_qs(parsed.query or "")

    # 1. YouTube / youtu.be / youtube-nocookie.com
    yt_id = ""
    if host in ("youtu.be", "www.youtu.be"):
        parts = [p for p in path.split("/") if p]
        if parts:
            yt_id = parts[0]
    elif host in ("youtube.com", "www.youtube.com", "m.youtube.com", "youtube-nocookie.com", "www.youtube-nocookie.com"):
        parts = [p for p in path.split("/") if p]
        if parts and parts[0] in ("embed", "shorts", "live") and len(parts) >= 2:
            yt_id = parts[1]
        elif path == "/watch" or (parts and parts[0] == "watch"):
            vals = query.get("v") or []
            if vals:
                yt_id = vals[0]
    if yt_id:
        if _YOUTUBE_ID_RE.fullmatch(yt_id):
            embed_url = f"https://www.youtube-nocookie.com/embed/{yt_id}?autoplay=0&rel=0"
            source_url = f"https://www.youtube.com/watch?v={yt_id}"
            thumb_url = f"https://i.ytimg.com/vi/{yt_id}/hqdefault.jpg"
            return embed_url, source_url, True, "youtube", thumb_url
        return "", "", False, "", ""

    # 2. Vimeo
    vimeo_id = ""
    if host == "player.vimeo.com":
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 2 and parts[0] == "video":
            vimeo_id = parts[1]
    elif host in ("vimeo.com", "www.vimeo.com"):
        parts = [p for p in path.split("/") if p]
        if len(parts) == 1:
            vimeo_id = parts[0]
    if vimeo_id:
        if _VIMEO_ID_RE.fullmatch(vimeo_id):
            embed_url = f"https://player.vimeo.com/video/{vimeo_id}?autoplay=0&dnt=1"
            source_url = f"https://vimeo.com/{vimeo_id}"
            return embed_url, source_url, True, "vimeo", ""
        return "", "", False, "", ""

    # 3. TED Talks embed
    if host == "embed.ted.com":
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 2 and parts[0] == "talks":
            slug = "/".join(parts[1:])
            if ".." not in slug and _TED_SLUG_RE.fullmatch(slug):
                embed_url = f"https://embed.ted.com/talks/{slug}"
                source_url = f"https://www.ted.com/talks/{slug}"
                return embed_url, source_url, True, "ted", ""
        return "", "", False, "", ""

    # Unknown but valid public HTTPS/HTTP video page -> external browser fallback only
    return "", safe, False, "external", ""


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, str):
        s = value.strip().replace(" ", "")
        # Handle Turkish decimal comma when there is no dot or dot is thousands sep
        if "," in s and "." in s:
            if s.rfind(",") > s.rfind("."):
                s = s.replace(".", "").replace(",", ".")
            else:
                s = s.replace(",", "")
        elif "," in s and s.count(",") == 1:
            s = s.replace(",", ".")
        s = re.sub(r'[^0-9eE.+\-]', '', s)
        if not s:
            return None
        try:
            f = float(s)
            return f if math.isfinite(f) else None
        except ValueError:
            return None
    return None


def _format_num(value: float, unit: str = "") -> str:
    if float(value).is_integer():
        txt = f"{int(value):,}".replace(",", ".")
    elif abs(value) >= 1_000_000:
        txt = f"{value:,.1f}".translate(str.maketrans(",.", ".,"))
    elif abs(value) >= 100:
        txt = f"{value:.1f}".replace(".", ",")
    else:
        txt = f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")
    return f"{txt} {unit}".strip() if unit else txt


def validate_chart_payload(raw_json: str, *, force_type: str = "") -> dict[str, Any] | None:
    """Strictly validate a `yaver-chart` / `yaver-finance` JSON payload. Never executes code or accepts NaN/Inf."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    ctype = (force_type or str(data.get("type") or data.get("chartType") or "bar")).strip().lower()
    if ctype == "time_series":
        ctype = "timeseries"
    if ctype not in _ALLOWED_CHART_TYPES:
        ctype = "bar"
    title = _clean_text(data.get("title"), 140)
    subtitle = _clean_text(data.get("subtitle"), 200)
    unit = _clean_text(data.get("unit") or data.get("currency"), 24)
    symbol = _clean_text(data.get("symbol") or data.get("ticker"), 32)
    currency = _clean_text(data.get("currency"), 16)
    period = _clean_text(data.get("period") or data.get("range"), 32)
    as_of = _clean_text(data.get("asOf") or data.get("timestamp") or data.get("updatedAt"), 48)

    raw_items = data.get("items") or data.get("data") or data.get("points") or data.get("series") or []
    if not isinstance(raw_items, list) or not raw_items:
        # Support `{labels: [...], values: [...]}` shorthand cleanly
        labels = data.get("labels")
        values = data.get("values")
        if isinstance(labels, list) and isinstance(values, list) and labels and len(labels) == len(values):
            raw_items = [{"label": l, "value": v} for l, v in zip(labels, values)]
        else:
            raw_items = []

    max_points = 48 if ctype in ("timeseries", "finance", "line") else 20
    items: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items[:max_points]):
        if not isinstance(item, dict):
            continue
        label = _clean_text(
            item.get("label") or item.get("name") or item.get("date") or item.get("time") or item.get("x") or f"Öğe {idx + 1}",
            80,
        )
        val = _safe_float(
            item.get("value") if "value" in item else (
                item.get("price") if "price" in item else (
                    item.get("close") if "close" in item else item.get("y")
                )
            )
        )
        if val is None:
            continue
        max_v = _safe_float(item.get("max"))
        tone = _clean_text(item.get("tone"), 16).lower()
        color_override = _clean_text(item.get("color"), 16)
        if not re.fullmatch(r'#[0-9a-fA-F]{6}', color_override):
            color_override = {
                "success": "#3EB472",
                "warning": "#D4A742",
                "danger": "#DC5C5C",
                "info": "#22D3EE",
            }.get(tone, _CHART_PALETTE[idx % len(_CHART_PALETTE)])
        items.append({
            "label": label,
            "value": round(val, 4),
            "displayValue": _clean_text(item.get("displayValue"), 40) or _format_num(val, currency or unit),
            "color": color_override,
            "max": round(max_v, 4) if (max_v is not None and max_v > 0) else 0.0,
            "note": _clean_text(item.get("note"), 80),
        })

    # Finance metadata (price, change, changePct, direction)
    current_price = _safe_float(data.get("price") if "price" in data else data.get("currentPrice"))
    if current_price is None and ctype == "finance" and items:
        current_price = items[-1]["value"]
    change_val = _safe_float(data.get("change"))
    change_pct = _safe_float(data.get("changePct") if "changePct" in data else data.get("changePercent"))

    if ctype == "finance" and len(items) >= 2:
        first_v = items[0]["value"]
        last_v = items[-1]["value"]
        if change_val is None:
            change_val = round(last_v - first_v, 4)
        if change_pct is None and abs(first_v) > 1e-9:
            change_pct = round(((last_v - first_v) / abs(first_v)) * 100.0, 2)

    if not items and not (ctype == "finance" and current_price is not None):
        return None

    values = [it["value"] for it in items] if items else [current_price]
    # Pie/donut charts cannot meaningfully render negative or all-zero totals -> switch safely to bar
    if ctype in ("pie", "donut") and (any(v < 0 for v in values) or sum(values) <= 0):
        ctype = "bar"

    min_v = min(values)
    max_v = max(values)
    total_v = sum(max(0.0, v) for v in values)
    explicit_max = _safe_float(data.get("maxValue") or data.get("max"))
    scale_max = explicit_max if (explicit_max is not None and explicit_max > 0) else max(abs(max_v), abs(min_v), 1e-9)

    for it in items:
        denom = it["max"] if (ctype == "progress" and it["max"] > 0) else scale_max
        it["ratio"] = max(0.0, min(1.0, abs(it["value"]) / max(denom, 1e-9)))
        it["sharePct"] = round((max(0.0, it["value"]) / total_v) * 100.0, 1) if total_v > 0 else 0.0

    # Finance display & trend direction
    direction = "flat"
    trend_probe = change_pct if change_pct is not None else change_val
    if trend_probe is not None:
        if trend_probe > 1e-9:
            direction = "up"
        elif trend_probe < -1e-9:
            direction = "down"

    change_display = ""
    if change_pct is not None:
        sign = "+" if change_pct > 0 else ("-" if change_pct < 0 else "")
        pct_str = f"{abs(change_pct):.2f}".replace(".", ",")
        change_display = f"{sign}%{pct_str}"
        if change_val is not None:
            c_sign = "+" if change_val > 0 else ("-" if change_val < 0 else "")
            change_display = f"{c_sign}{_format_num(abs(change_val), currency or unit)} ({change_display})"
    elif change_val is not None:
        c_sign = "+" if change_val > 0 else ("-" if change_val < 0 else "")
        change_display = f"{c_sign}{_format_num(abs(change_val), currency or unit)}"

    display_price = ""
    if current_price is not None:
        display_price = _clean_text(data.get("displayPrice"), 40) or _format_num(current_price, currency or unit)

    default_title = (f"{symbol} Piyasa Özeti" if symbol else "Finans Grafiği") if ctype == "finance" else (
        "Zaman Serisi Grafiği" if ctype == "timeseries" else "Veri Grafiği"
    )

    return {
        "type": "chart",
        "code": False,
        "text": "",
        "language": "",
        "chartType": ctype,
        "title": title or default_title,
        "subtitle": subtitle,
        "unit": unit,
        "symbol": symbol,
        "currency": currency,
        "period": period,
        "asOf": as_of,
        "currentPrice": round(current_price, 4) if current_price is not None else 0.0,
        "hasPrice": current_price is not None,
        "displayPrice": display_price,
        "change": round(change_val, 4) if change_val is not None else 0.0,
        "changePct": round(change_pct, 2) if change_pct is not None else 0.0,
        "hasChange": (change_pct is not None or change_val is not None),
        "changeDirection": direction,
        "changeDisplay": change_display,
        "minValue": round(min_v, 4),
        "maxValue": round(scale_max, 4),
        "hasNegative": any(v < 0 for v in values),
        "items": items,
    }


def validate_info_card_payload(raw_json: str) -> dict[str, Any] | None:
    """Strictly validate a `yaver-card` semantic info card payload."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    title = str(data.get("title") or "").strip()[:140]
    subtitle = str(data.get("subtitle") or "").strip()[:240]
    tone = str(data.get("tone") or "neutral").strip().lower()
    if tone not in _ALLOWED_TONES:
        tone = "neutral"
    badge = str(data.get("badge") or "").strip()[:48]
    summary = str(data.get("summary") or "").strip()[:400]

    raw_items = data.get("items") or data.get("metrics") or []
    items: list[dict[str, str]] = []
    if isinstance(raw_items, list):
        for entry in raw_items[:16]:
            if not isinstance(entry, dict):
                continue
            lbl = str(entry.get("label") or entry.get("key") or "").strip()[:80]
            val = str(entry.get("value") or "").strip()[:180]
            if not lbl and not val:
                continue
            item_tone = str(entry.get("tone") or "neutral").strip().lower()
            if item_tone not in _ALLOWED_TONES:
                item_tone = "neutral"
            items.append({"label": lbl, "value": val, "tone": item_tone})

    if not title and not items and not summary:
        return None

    return {
        "type": "card",
        "code": False,
        "text": "",
        "language": "",
        "title": title or "Özet Bilgi",
        "subtitle": subtitle,
        "tone": tone,
        "badge": badge,
        "summary": summary,
        "items": items,
    }


def validate_weather_card_payload(raw_json: str) -> dict[str, Any] | None:
    """Parse and validate a `yaver-weather` / `jarvis-weather` structured forecast card payload."""
    try:
        data = json.loads(raw_json)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    location = _clean_text(data.get("location"), 120)
    horizon = _clean_text(data.get("horizon"), 80)
    provider = _clean_text(data.get("provider"), 60)
    cached = bool(data.get("cached", False))
    raw_cur = data.get("current") if isinstance(data.get("current"), dict) else {}
    current = {
        "temp": _clean_text(raw_cur.get("temp"), 32),
        "feelsLike": _clean_text(raw_cur.get("feelsLike"), 32),
        "condition": _clean_text(raw_cur.get("condition"), 64),
        "icon": _clean_text(raw_cur.get("icon") or "🌤️", 8) or "🌤️",
        "wind": _clean_text(raw_cur.get("wind"), 32),
        "humidity": _clean_text(raw_cur.get("humidity"), 16),
    } if raw_cur else {}

    hourly: list[dict[str, Any]] = []
    raw_hourly = data.get("hourly") if isinstance(data.get("hourly"), list) else []
    for entry in raw_hourly[:24]:
        if not isinstance(entry, dict):
            continue
        hr_time = _clean_text(entry.get("time") or entry.get("hour") or entry.get("label"), 16)
        raw_temp = entry.get("temp")
        if isinstance(raw_temp, (int, float)) and not isinstance(raw_temp, bool) and math.isfinite(float(raw_temp)):
            hr_temp = f"{round(float(raw_temp))}°C"
        else:
            hr_temp = _clean_text(raw_temp, 24)
        if not hr_time or not hr_temp:
            continue
        p_val = entry.get("precipProb") if "precipProb" in entry else entry.get("precip")
        try:
            p_int = max(0, min(100, int(round(float(p_val))))) if p_val is not None and not isinstance(p_val, bool) else -1
        except (ValueError, TypeError):
            p_int = -1
        hourly.append({
            "time": hr_time,
            "icon": _clean_text(entry.get("icon") or "🌤️", 8) or "🌤️",
            "temp": hr_temp,
            "precipProb": p_int,
            "condition": _clean_text(entry.get("condition"), 48),
            "wind": _clean_text(entry.get("wind"), 24),
        })

    days: list[dict[str, Any]] = []
    raw_days = data.get("days") if isinstance(data.get("days"), list) else []
    for entry in raw_days[:16]:
        if not isinstance(entry, dict):
            continue
        day_lbl = _clean_text(entry.get("day"), 48)
        if not day_lbl:
            continue
        prob_val = entry.get("precipProb")
        try:
            prob_int = max(0, min(100, int(round(float(prob_val))))) if prob_val is not None and not isinstance(prob_val, bool) else -1
        except (ValueError, TypeError):
            prob_int = -1
        try:
            snow_val = float(entry.get("snowfallCm") or 0.0)
            snow_cm = round(snow_val, 1) if math.isfinite(snow_val) and snow_val >= 0 else 0.0
        except (ValueError, TypeError):
            snow_cm = 0.0
        days.append({
            "day": day_lbl,
            "date": _clean_text(entry.get("date"), 16),
            "icon": _clean_text(entry.get("icon") or "🌤️", 8) or "🌤️",
            "condition": _clean_text(entry.get("condition"), 64),
            "tempMin": _clean_text(entry.get("tempMin"), 24),
            "tempMax": _clean_text(entry.get("tempMax") or "—", 24) or "—",
            "precipProb": prob_int,
            "snowfallCm": snow_cm,
            "isSnow": bool(entry.get("isSnow", False)),
            "windMax": _clean_text(entry.get("windMax"), 32),
        })
    if not days and not hourly and not current.get("temp"):
        return None
    return {
        "type": "weather",
        "code": False,
        "text": "",
        "language": "",
        "location": location or "Hava Durumu",
        "horizon": horizon,
        "provider": provider,
        "cached": cached,
        "current": current,
        "hourly": hourly,
        "days": days,
    }


def validate_compare_payload(raw_json: str) -> dict[str, Any] | None:
    """Strictly validate a `yaver-compare` visual product/technology comparison payload."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    raw_products = data.get("products") or data.get("items") or []
    if not isinstance(raw_products, list) or not raw_products:
        return None

    winner_name = _clean_text(data.get("winner"), 80)
    products: list[dict[str, Any]] = []
    for entry in raw_products[:6]:
        if not isinstance(entry, dict):
            continue
        name = _clean_text(entry.get("name") or entry.get("title"), 80)
        if not name:
            continue
        img_url = _sanitize_image_url(entry.get("imageUrl") or entry.get("image") or entry.get("thumbnailUrl"))
        src_url = _sanitize_http_url(entry.get("url") or entry.get("sourceUrl"))
        price = _clean_text(entry.get("price"), 40)
        rating_raw = entry.get("rating")
        rating_num = _safe_float(rating_raw)
        if rating_num is not None and 0.0 <= rating_num <= 10.0:
            rating = f"{rating_num:.1f}".replace(".", ",")
        else:
            rating = _clean_text(rating_raw, 24)
        badge = _clean_text(entry.get("badge"), 40)
        tone = _clean_text(entry.get("tone") or "neutral", 16).lower()
        if tone not in _ALLOWED_TONES:
            tone = "neutral"

        specs: list[dict[str, str]] = []
        raw_specs = entry.get("specs") or entry.get("features") or []
        if isinstance(raw_specs, dict):
            for k, v in list(raw_specs.items())[:12]:
                kl = _clean_text(k, 60)
                vl = _clean_text(v, 140)
                if kl and vl:
                    specs.append({"label": kl, "value": vl})
        elif isinstance(raw_specs, list):
            for sp in raw_specs[:12]:
                if isinstance(sp, dict):
                    kl = _clean_text(sp.get("label") or sp.get("key"), 60)
                    vl = _clean_text(sp.get("value"), 140)
                    if kl and vl:
                        specs.append({"label": kl, "value": vl})

        pros = [_clean_text(p, 120) for p in (entry.get("pros") or [])[:8] if _clean_text(p, 120)] if isinstance(entry.get("pros"), list) else []
        cons = [_clean_text(c, 120) for c in (entry.get("cons") or [])[:8] if _clean_text(c, 120)] if isinstance(entry.get("cons"), list) else []
        is_winner = bool(entry.get("isWinner", False)) or (bool(winner_name) and winner_name.casefold() == name.casefold())

        products.append({
            "name": name,
            "imageUrl": img_url,
            "url": src_url,
            "price": price,
            "rating": rating,
            "badge": badge or ("Önerilen" if is_winner else ""),
            "tone": "success" if is_winner and tone == "neutral" else tone,
            "isWinner": is_winner,
            "specs": specs,
            "pros": pros,
            "cons": cons,
        })

    if not products:
        return None

    feature_rows: list[dict[str, Any]] = []
    raw_rows = data.get("featureRows") or data.get("rows") or []
    if isinstance(raw_rows, list):
        for r in raw_rows[:16]:
            if not isinstance(r, dict):
                continue
            lbl = _clean_text(r.get("label") or r.get("feature"), 60)
            vals = r.get("values")
            if lbl and isinstance(vals, list) and vals:
                clean_vals = [_clean_text(v, 120) for v in vals[:len(products)]]
                while len(clean_vals) < len(products):
                    clean_vals.append("—")
                feature_rows.append({"label": lbl, "values": clean_vals})

    return {
        "type": "compare",
        "code": False,
        "text": "",
        "language": "",
        "title": _clean_text(data.get("title"), 140) or "Karşılaştırma",
        "subtitle": _clean_text(data.get("subtitle"), 200),
        "winner": winner_name,
        "verdict": _clean_text(data.get("verdict") or data.get("recommendation") or data.get("winnerNote"), 400),
        "products": products,
        "featureRows": feature_rows,
    }


def validate_news_payload(raw_json: str) -> dict[str, Any] | None:
    """Strictly validate a `yaver-news` visual news & verified source cards payload."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    raw_items = data.get("items") or data.get("articles") or []
    if not isinstance(raw_items, list) or not raw_items:
        return None

    items: list[dict[str, str]] = []
    for entry in raw_items[:12]:
        if not isinstance(entry, dict):
            continue
        title = _clean_text(entry.get("title") or entry.get("headline"), 180)
        url = _sanitize_http_url(entry.get("url") or entry.get("link"))
        if not title or not url:
            continue
        host = (urlparse(url).hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        source = _clean_text(entry.get("source") or entry.get("publisher") or entry.get("domain"), 80) or host
        published = _clean_text(entry.get("published") or entry.get("publishedAt") or entry.get("date"), 48)
        summary = _clean_text(entry.get("summary") or entry.get("snippet") or entry.get("description"), 360)
        thumb = _sanitize_image_url(entry.get("thumbnailUrl") or entry.get("imageUrl") or entry.get("image"), allow_local=False)
        category = _clean_text(entry.get("category") or entry.get("badge"), 40)
        items.append({
            "title": title,
            "source": source,
            "domain": host,
            "published": published,
            "summary": summary,
            "thumbnailUrl": thumb,
            "url": url,
            "category": category,
        })

    if not items:
        return None
    return {
        "type": "news",
        "code": False,
        "text": "",
        "language": "",
        "title": _clean_text(data.get("title"), 140) or "Güncel Haberler",
        "subtitle": _clean_text(data.get("subtitle"), 200),
        "items": items,
    }


def _validate_single_video_dict(data: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    candidate_embed = data.get("embedUrl") or ""
    candidate_source = data.get("url") or data.get("sourceUrl") or ""

    embed_url, source_url, embed_allowed, provider, auto_thumb = "", "", False, "", ""
    if candidate_embed:
        embed_url, source_url, embed_allowed, provider, auto_thumb = sanitize_video_embed_url(candidate_embed)
    if not embed_allowed and candidate_source:
        e2, s2, ok2, p2, t2 = sanitize_video_embed_url(candidate_source)
        if ok2:
            embed_url, source_url, embed_allowed, provider, auto_thumb = e2, s2, ok2, p2, t2
        elif s2 and not source_url:
            source_url, provider = s2, p2 or "external"
    elif candidate_source:
        safe_src = _sanitize_http_url(candidate_source)
        if safe_src:
            source_url = safe_src

    if not source_url and not embed_url:
        return None

    title = _clean_text(data.get("title"), 180) or "Video"
    channel = _clean_text(data.get("channel") or data.get("author") or data.get("creator"), 100)
    duration = _clean_text(data.get("duration"), 24)
    published = _clean_text(data.get("published") or data.get("publishedAt") or data.get("date"), 48)
    summary = _clean_text(data.get("summary") or data.get("description"), 300)

    lang_raw = _clean_text(data.get("lang") or data.get("language"), 16).lower()
    lang_code = re.split(r'[-_]', lang_raw)[0] if lang_raw else ""
    if lang_code and not re.fullmatch(r'[a-z]{2,3}', lang_code):
        lang_code = ""
    lang_label = _LANG_LABELS.get(lang_code, lang_code.upper() if lang_code else "")
    requested_lang = _clean_text(data.get("requestedLang"), 12).lower()
    if requested_lang and not re.fullmatch(r'[a-z]{2,3}', requested_lang):
        requested_lang = ""
    language_verified = bool(data.get("languageVerified", False))

    thumb = _sanitize_image_url(
        data.get("thumbnailUrl") or data.get("thumbnail") or data.get("posterUrl") or data.get("image"),
        allow_local=False,
    )
    if not thumb and auto_thumb:
        thumb = auto_thumb

    id_seed = f"{embed_url or source_url}|{title}".encode("utf-8", errors="ignore")
    video_id = "vid_" + hashlib.sha256(id_seed).hexdigest()[:12]

    provider_label = {
        "youtube": "YouTube (Gizlilik Modu)",
        "vimeo": "Vimeo",
        "ted": "TED",
    }.get(provider, "Harici Video")

    return {
        "type": "video",
        "code": False,
        "text": "",
        "language": "",
        "videoId": video_id,
        "title": title,
        "channel": channel,
        "duration": duration,
        "published": published,
        "summary": summary,
        "lang": lang_code,
        "langLabel": lang_label,
        "requestedLang": requested_lang,
        "languageVerified": language_verified,
        "thumbnailUrl": thumb,
        "sourceUrl": source_url or embed_url,
        "embedUrl": embed_url if embed_allowed else "",
        "embedAllowed": bool(embed_allowed and embed_url),
        "provider": provider or "external",
        "providerLabel": provider_label,
    }


def validate_video_payload(raw_json: str) -> dict[str, Any] | None:
    """Strictly validate a single `yaver-video` payload with allowlisted HTTPS embed sanitization."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return None
    if isinstance(data, dict):
        return _validate_single_video_dict(data)
    return None


def validate_video_list_payload(raw_json: str) -> list[dict[str, Any]]:
    """Validate either a single video object or `{videos: [...]}` / `[...]` array (up to 6)."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return []
    if isinstance(data, dict):
        if isinstance(data.get("videos") or data.get("items"), list):
            raw_list = data.get("videos") or data.get("items") or []
            out: list[dict[str, Any]] = []
            for entry in raw_list[:6]:
                v = _validate_single_video_dict(entry) if isinstance(entry, dict) else None
                if v is not None:
                    out.append(v)
            return out
        single = _validate_single_video_dict(data)
        return [single] if single is not None else []
    if isinstance(data, list):
        out = []
        for entry in data[:6]:
            v = _validate_single_video_dict(entry) if isinstance(entry, dict) else None
            if v is not None:
                out.append(v)
        return out
    return []


def _clamped_float(val: Any, default: float, lo: float, hi: float) -> float:
    f = _safe_float(val)
    if f is None:
        return default
    return max(lo, min(hi, f))


def validate_calc_payload(raw_json: str) -> dict[str, Any] | None:
    """Strictly validate a declarative `yaver-calc` payload. ZERO arbitrary JS/formulas/eval."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    # Reject explicit code/expression injection attempts
    for forbidden in ("eval", "js", "javascript", "script", "code", "formula", "expression", "qml"):
        if forbidden in data and data.get(forbidden):
            return None
    mode = _clean_text(data.get("mode") or data.get("type"), 32).lower()
    if mode not in _ALLOWED_CALC_MODES:
        return None

    raw_def = data.get("defaults") if isinstance(data.get("defaults"), dict) else data
    title = _clean_text(data.get("title"), 120) or _CALC_DEFAULT_TITLES[mode]
    subtitle = _clean_text(data.get("subtitle"), 200)
    note = _clean_text(data.get("note"), 240)
    currency = _clean_text(raw_def.get("currency") or data.get("currency") or "₺", 8) or "₺"

    defaults: dict[str, Any] = {}
    if mode == "unit":
        cat = _clean_text(raw_def.get("category") or "length", 24).lower()
        if cat not in _ALLOWED_UNIT_CATEGORIES:
            cat = "length"
        allowed_u = _ALLOWED_UNITS_BY_CAT[cat]
        default_pair = {
            "length": ("km", "m"),
            "weight": ("kg", "lb"),
            "temperature": ("C", "F"),
            "data": ("GB", "MB"),
            "speed": ("Mbps", "MB/s"),
        }[cat]
        from_u = _clean_text(raw_def.get("fromUnit"), 12)
        to_u = _clean_text(raw_def.get("toUnit"), 12)
        if from_u not in allowed_u:
            from_u = default_pair[0]
        if to_u not in allowed_u:
            to_u = default_pair[1]
        defaults = {
            "category": cat,
            "fromUnit": from_u,
            "toUnit": to_u,
            "value": _clamped_float(raw_def.get("value"), 1.0, -1e9, 1e9),
        }
    elif mode == "currency_rate":
        from_c = re.sub(r'[^A-Za-z₺$€£]', '', _clean_text(raw_def.get("fromCurrency") or "USD", 8))[:6] or "USD"
        to_c = re.sub(r'[^A-Za-z₺$€£]', '', _clean_text(raw_def.get("toCurrency") or "TRY", 8))[:6] or "TRY"
        defaults = {
            "amount": _clamped_float(raw_def.get("amount"), 100.0, 0.0, 1e12),
            "rate": _clamped_float(raw_def.get("rate"), 1.0, 1e-6, 1e9),
            "fromCurrency": from_c,
            "toCurrency": to_c,
        }
    elif mode == "percentage":
        op = _clean_text(raw_def.get("operation") or "of", 16).lower()
        if op not in _ALLOWED_PERCENT_OPS:
            op = "of"
        defaults = {
            "base": _clamped_float(raw_def.get("base"), 1000.0, -1e12, 1e12),
            # For "change" this field is the final value, not a percentage.
            "percent": _clamped_float(raw_def.get("percent"), 18.0, *((-1e12, 1e12) if op == "change" else (-10000.0, 10000.0))),
            "operation": op,
        }
    elif mode == "loan_emi":
        defaults = {
            "principal": _clamped_float(raw_def.get("principal"), 100000.0, 1.0, 1e12),
            "annualRate": _clamped_float(
                raw_def.get("annualRate") if "annualRate" in raw_def else (
                    (_safe_float(raw_def.get("monthlyRate")) or 3.0) * 12.0 if "monthlyRate" in raw_def else 36.0
                ),
                36.0, 0.0, 500.0,
            ),
            "months": int(round(_clamped_float(raw_def.get("months"), 12.0, 1.0, 600.0))),
            "currency": currency,
        }
    elif mode == "compound":
        defaults = {
            "principal": _clamped_float(raw_def.get("principal"), 10000.0, 0.0, 1e12),
            "annualRate": _clamped_float(raw_def.get("annualRate"), 25.0, 0.0, 500.0),
            "years": _clamped_float(raw_def.get("years"), 3.0, 0.1, 100.0),
            "compoundsPerYear": int(round(_clamped_float(raw_def.get("compoundsPerYear"), 12.0, 1.0, 365.0))),
            "monthlyContribution": _clamped_float(raw_def.get("monthlyContribution"), 0.0, 0.0, 1e9),
            "currency": currency,
        }
    elif mode == "power_cost":
        defaults = {
            "watts": _clamped_float(raw_def.get("watts"), 500.0, 0.1, 1e6),
            "hoursPerDay": _clamped_float(raw_def.get("hoursPerDay"), 4.0, 0.0, 24.0),
            "days": int(round(_clamped_float(raw_def.get("days"), 30.0, 1.0, 366.0))),
            "kwhPrice": _clamped_float(raw_def.get("kwhPrice"), 3.5, 0.0, 1000.0),
            "currency": currency,
        }
    elif mode == "download_time":
        su = _clean_text(raw_def.get("sizeUnit") or "GB", 8).upper()
        if su not in ("MB", "GB", "TB"):
            su = "GB"
        defaults = {
            "sizeValue": _clamped_float(raw_def.get("sizeValue"), 50.0, 0.01, 1e6),
            "sizeUnit": su,
            "speedMbps": _clamped_float(raw_def.get("speedMbps"), 100.0, 0.1, 1e6),
        }
    elif mode == "bmi":
        defaults = {
            "weightKg": _clamped_float(raw_def.get("weightKg"), 75.0, 10.0, 400.0),
            "heightCm": _clamped_float(raw_def.get("heightCm"), 175.0, 50.0, 260.0),
        }
    elif mode == "tip_split":
        defaults = {
            "bill": _clamped_float(raw_def.get("bill"), 1200.0, 0.0, 1e9),
            "tipPercent": _clamped_float(raw_def.get("tipPercent"), 10.0, 0.0, 100.0),
            "people": int(round(_clamped_float(raw_def.get("people"), 2.0, 1.0, 100.0))),
            "currency": currency,
        }

    assumed = [_CALC_LABELS[k] for k in defaults if k in _CALC_LABELS and _safe_float(raw_def.get(k)) is None
               and not (k == "annualRate" and _safe_float(raw_def.get("monthlyRate")) is not None)]
    if assumed:
        note = " ".join(filter(None, (note, f"Örnek değer: {', '.join(assumed)}. Kendi değerini yaz.")))

    return {
        "type": "calc",
        "code": False,
        "text": "",
        "language": "",
        "mode": mode,
        "title": title,
        "subtitle": subtitle,
        "note": note,
        "defaults": defaults,
    }


def validate_map_payload(raw_json: str) -> dict[str, Any] | None:
    """Strictly validate a `yaver-map` location/route card payload with safe OpenStreetMap links."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    title = _clean_text(data.get("title"), 140)
    location = _clean_text(data.get("location") or data.get("place"), 140)
    origin = _clean_text(data.get("origin") or data.get("from"), 140)
    destination = _clean_text(data.get("destination") or data.get("to"), 140)
    distance = _clean_text(data.get("distance"), 48)
    duration = _clean_text(data.get("duration"), 48)
    travel_mode = _clean_text(data.get("mode") or data.get("travelMode"), 32)
    note = _clean_text(data.get("note") or data.get("summary"), 300)

    lat = _safe_float(data.get("lat") if "lat" in data else data.get("latitude"))
    lon = _safe_float(data.get("lon") if "lon" in data else data.get("longitude"))
    if lat is not None and not (-90.0 <= lat <= 90.0):
        lat = None
    if lon is not None and not (-180.0 <= lon <= 180.0):
        lon = None
    has_coords = lat is not None and lon is not None

    dest_lat = _safe_float(data.get("destLat"))
    dest_lon = _safe_float(data.get("destLon"))
    if dest_lat is not None and not (-90.0 <= dest_lat <= 90.0):
        dest_lat = None
    if dest_lon is not None and not (-180.0 <= dest_lon <= 180.0):
        dest_lon = None
    has_dest_coords = dest_lat is not None and dest_lon is not None

    zoom_f = _safe_float(data.get("zoom"))
    zoom = max(1, min(19, int(round(zoom_f)))) if zoom_f is not None else 13

    waypoints: list[str] = []
    if isinstance(data.get("waypoints"), list):
        for wp in data["waypoints"][:10]:
            w_txt = _clean_text(wp, 100)
            if w_txt:
                waypoints.append(w_txt)

    if not has_coords and not location and not origin and not destination:
        return None

    # Validate or synthesize safe OpenStreetMap HTTPS URL ONLY
    map_url = ""
    raw_url = _sanitize_http_url(data.get("mapUrl") or data.get("url"), https_only=True)
    if raw_url:
        h = (urlparse(raw_url).hostname or "").lower()
        if h in ("openstreetmap.org", "www.openstreetmap.org"):
            map_url = raw_url
    if not map_url:
        if has_coords and has_dest_coords:
            map_url = (
                f"https://www.openstreetmap.org/directions?engine=fossgis_osrm_car"
                f"&route={lat:.6f}%2C{lon:.6f}%3B{dest_lat:.6f}%2C{dest_lon:.6f}"
            )
        elif has_coords:
            map_url = f"https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}#map={zoom}/{lat:.6f}/{lon:.6f}"
        elif origin and destination:
            map_url = f"https://www.openstreetmap.org/directions?from={quote_plus(origin)}&to={quote_plus(destination)}"
        else:
            q = origin or destination or location
            map_url = f"https://www.openstreetmap.org/search?query={quote_plus(q)}"

    is_route = bool(origin and destination) or bool(has_coords and has_dest_coords)
    default_title = f"{origin} → {destination}" if (origin and destination) else (location or "Konum ve Rota")

    return {
        "type": "map",
        "code": False,
        "text": "",
        "language": "",
        "title": title or default_title,
        "location": location,
        "origin": origin,
        "destination": destination,
        "isRoute": is_route,
        "distance": distance,
        "duration": duration,
        "travelMode": travel_mode,
        "waypoints": waypoints,
        "hasCoords": has_coords,
        "lat": round(lat, 6) if has_coords else 0.0,
        "lon": round(lon, 6) if has_coords else 0.0,
        "hasDestCoords": has_dest_coords,
        "destLat": round(dest_lat, 6) if has_dest_coords else 0.0,
        "destLon": round(dest_lon, 6) if has_dest_coords else 0.0,
        "zoom": zoom,
        "mapUrl": map_url,
        "note": note,
    }


def validate_details_payload(raw_json: str, *, theme: str = "obsidian") -> dict[str, Any] | None:
    """Strictly validate a `yaver-details` collapsible technical details payload (collapsed by default)."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    title = _clean_text(data.get("title"), 140) or "Teknik Ayrıntılar"
    summary = _clean_text(data.get("summary") or data.get("subtitle"), 300)
    badge = _clean_text(data.get("badge"), 40)

    items: list[dict[str, str]] = []
    raw_items = data.get("items") or data.get("rows") or []
    if isinstance(raw_items, list):
        for entry in raw_items[:24]:
            if isinstance(entry, dict):
                lbl = _clean_text(entry.get("label") or entry.get("key"), 80)
                val = _clean_text(entry.get("value"), 240)
                if lbl or val:
                    items.append({"label": lbl, "value": val})
            elif isinstance(entry, str) and entry.strip():
                items.append({"label": "", "value": _clean_text(entry, 240)})

    code_raw = str(data.get("code") or data.get("json") or "").rstrip("\n")
    if isinstance(data.get("json"), (dict, list)):
        try:
            code_raw = json.dumps(data["json"], ensure_ascii=False, indent=2)
        except Exception:
            code_raw = ""
    code_raw = code_raw[:8000]
    code_lang = _clean_text(data.get("codeLanguage") or ("json" if "json" in data else ""), 24)
    code_html = ""
    if code_raw:
        if not command_preview_allowed(code_raw):
            code_raw = "Gizli bilgi içeren teknik içerik gösterilmiyor."
            code_html = ""
        else:
            code_html = highlight_code_html(code_raw, code_lang, theme=theme)

    if not summary and not items and not code_raw:
        return None

    return {
        "type": "details",
        "code": False,
        "text": "",
        "language": "",
        "title": title,
        "summary": summary,
        "badge": badge,
        "expanded": False,
        "items": items,
        "codeText": code_raw,
        "codeLanguage": code_lang,
        "codeHtml": code_html,
    }


def validate_system_payload(raw_json: str) -> dict[str, Any] | None:
    """Strictly validate a `yaver-system` real measured system resources payload."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    title = _clean_text(data.get("title"), 140) or "Sistem Kaynakları"
    subtitle = _clean_text(data.get("subtitle") or data.get("hostname"), 200)
    badge = _clean_text(data.get("badge") or data.get("asOf"), 48)
    summary = _clean_text(data.get("summary"), 360)
    tone = _clean_text(data.get("tone") or "info", 16).lower()
    if tone not in _ALLOWED_TONES:
        tone = "info"

    raw_metrics = data.get("metrics") or data.get("items") or []
    if not isinstance(raw_metrics, list) or not raw_metrics:
        return None

    items: list[dict[str, Any]] = []
    for entry in raw_metrics[:16]:
        if not isinstance(entry, dict):
            continue
        lbl = _clean_text(entry.get("label") or entry.get("name") or entry.get("key"), 64)
        if not lbl:
            continue
        val_num = _safe_float(entry.get("value"))
        max_num = _safe_float(entry.get("max"))
        unit = _clean_text(entry.get("unit"), 16)
        display_val = _clean_text(entry.get("displayValue"), 64)
        if not display_val:
            if val_num is not None:
                if max_num is not None and max_num > 0 and unit != "%":
                    pct = round((val_num / max_num) * 100.0)
                    display_val = f"{_format_num(val_num)} / {_format_num(max_num, unit)} (%{pct})"
                else:
                    display_val = _format_num(val_num, unit)
            else:
                display_val = _clean_text(entry.get("value"), 120)
        if not display_val:
            continue

        ratio = -1.0
        if val_num is not None:
            if max_num is not None and max_num > 0:
                ratio = max(0.0, min(1.0, val_num / max_num))
            elif unit == "%":
                ratio = max(0.0, min(1.0, val_num / 100.0))

        item_tone = _clean_text(entry.get("tone"), 16).lower()
        if item_tone not in _ALLOWED_TONES:
            if ratio >= 0.90:
                item_tone = "danger"
            elif ratio >= 0.75:
                item_tone = "warning"
            elif ratio >= 0.0:
                item_tone = "info"
            else:
                item_tone = "neutral"

        items.append({
            "label": lbl,
            "value": display_val,
            "detail": _clean_text(entry.get("detail") or entry.get("note"), 120),
            "tone": item_tone,
            "ratio": round(ratio, 4) if ratio >= 0.0 else -1.0,
        })

    if not items:
        return None
    return {
        "type": "system",
        "code": False,
        "text": "",
        "language": "",
        "title": title,
        "subtitle": subtitle,
        "tone": tone,
        "badge": badge,
        "summary": summary,
        "items": items,
    }


def _extract_markdown_tables(text: str, *, show_sources: bool = True) -> list[dict[str, Any]]:
    """Split a non-code Markdown chunk into prose segments and structured table segments."""
    lines = text.splitlines()
    segments: list[dict[str, Any]] = []
    prose_buf: list[str] = []

    def flush_prose() -> None:
        chunk = "\n".join(prose_buf).strip("\n")
        if chunk.strip():
            segments.append({"type": "markdown", "code": False, "language": "", "text": chunk})
        prose_buf.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        if "|" in line and i + 1 < len(lines) and _is_table_sep(lines[i + 1]):
            headers = _split_table_row(line)
            sep_cells = _split_table_row(lines[i + 1])
            alignments: list[str] = []
            for idx in range(len(headers)):
                sc = sep_cells[idx] if idx < len(sep_cells) else ""
                if sc.startswith(":") and sc.endswith(":"):
                    alignments.append("center")
                elif sc.endswith(":"):
                    alignments.append("right")
                else:
                    alignments.append("left")
            rows: list[list[str]] = []
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                row = _split_table_row(lines[i])
                # Normalize column count safely
                if len(row) < len(headers):
                    row.extend([""] * (len(headers) - len(row)))
                elif len(row) > len(headers):
                    row = row[:len(headers)]
                rows.append(row)
                i += 1
            if headers and rows:
                # Auto right-align numeric columns when explicit alignment wasn't set
                for col_idx in range(len(headers)):
                    if alignments[col_idx] == "left":
                        non_empty = [r[col_idx] for r in rows if r[col_idx].strip()]
                        if non_empty and all(_NUMERIC_CELL_RE.match(c.strip()) for c in non_empty):
                            alignments[col_idx] = "right"
                flush_prose()
                copy_lines = ["\t".join(headers)] + ["\t".join(r) for r in rows]
                segments.append({
                    "type": "table",
                    "code": False,
                    "language": "",
                    "text": "",
                    "headers": headers,
                    "rows": rows,
                    "alignments": alignments,
                    "copyText": "\n".join(copy_lines),
                })
                continue
        prose_buf.append(line)
        i += 1
    flush_prose()
    return segments


def parse_rich_blocks(
    text: str,
    *,
    show_sources: bool = True,
    streaming: bool = False,
    theme: str = "obsidian",
) -> list[dict[str, Any]]:
    """Parse assistant text into safe, validated rich blocks for QML rendering.

    Handles incomplete code/chart/card fences gracefully during real-time streaming.
    Never crashes or executes untrusted instructions on malformed structured blocks.
    """
    raw = str(text or "")
    if not raw.strip():
        return []

    blocks: list[dict[str, Any]] = []
    start = 0
    fence_re = re.compile(r'```([^\n`]*)\n(.*?)(```|\Z)', re.S)

    for match in fence_re.finditer(raw):
        if match.start() > start:
            prose_part = raw[start:match.start()]
            if not show_sources:
                footer = _SOURCE_APPENDIX.search(prose_part)
                if footer:
                    prose_part = prose_part[:footer.start()]
                    blocks.extend(_extract_markdown_tables(prose_part, show_sources=show_sources))
                    return blocks
            blocks.extend(_extract_markdown_tables(prose_part, show_sources=show_sources))

        lang = match.group(1).strip()[:32]
        body = match.group(2).rstrip("\n")
        closed = match.group(3) == "```"
        lang_low = lang.lower()

        def _streaming_placeholder(title_txt: str, sub_txt: str = "Veriler akışla alınıyor.") -> dict[str, Any]:
            return {
                "type": "card",
                "code": False,
                "text": "",
                "language": "",
                "title": title_txt,
                "subtitle": sub_txt,
                "tone": "info",
                "badge": "Akış",
                "summary": "",
                "items": [],
            }

        if lang_low in ("yaver-chart", "chart", "yaver-finance", "finance"):
            force_t = "finance" if lang_low in ("yaver-finance", "finance") else ""
            chart = validate_chart_payload(body, force_type=force_t) if closed else None
            if chart is not None:
                blocks.append(chart)
            elif streaming and not closed:
                blocks.append(_streaming_placeholder(
                    "Finans grafiği hazırlanıyor…" if force_t == "finance" else "Grafik hazırlanıyor…"
                ))
            elif body.strip():
                # Malformed chart JSON: safe plain fallback without crashing
                blocks.append({
                    "type": "markdown",
                    "code": False,
                    "language": "",
                    "text": "Grafik verisi doğrulanamadı; ham metin güvenli biçimde gösterildi:\n\n" + body[:800],
                })
        elif lang_low in ("yaver-weather", "jarvis-weather", "weather"):
            wcard = validate_weather_card_payload(body) if closed else None
            if wcard is not None:
                blocks.append(wcard)
            elif streaming and not closed:
                blocks.append(_streaming_placeholder("Hava durumu kartı hazırlanıyor…", ""))
        elif lang_low in ("yaver-card", "card"):
            card = validate_info_card_payload(body) if closed else None
            if card is not None:
                blocks.append(card)
            elif streaming and not closed:
                blocks.append(_streaming_placeholder("Özet kartı hazırlanıyor…", ""))
            elif body.strip():
                blocks.append({
                    "type": "markdown",
                    "code": False,
                    "language": "",
                    "text": body[:800],
                })
        elif lang_low in ("yaver-compare", "compare"):
            cmp_block = validate_compare_payload(body) if closed else None
            if cmp_block is not None:
                blocks.append(cmp_block)
            elif streaming and not closed:
                blocks.append(_streaming_placeholder("Karşılaştırma kartı hazırlanıyor…"))
            elif body.strip():
                blocks.append({"type": "markdown", "code": False, "language": "", "text": body[:800]})
        elif lang_low in ("yaver-news", "news"):
            news_block = validate_news_payload(body) if closed else None
            if news_block is not None:
                blocks.append(news_block)
            elif streaming and not closed:
                blocks.append(_streaming_placeholder("Haber kartları hazırlanıyor…"))
            elif body.strip():
                blocks.append({"type": "markdown", "code": False, "language": "", "text": body[:800]})
        elif lang_low in ("yaver-video", "video"):
            vids = validate_video_list_payload(body) if closed else []
            if vids:
                blocks.extend(vids)
            elif streaming and not closed:
                blocks.append(_streaming_placeholder("Video kartı hazırlanıyor…"))
            elif body.strip():
                blocks.append({
                    "type": "markdown",
                    "code": False,
                    "language": "",
                    "text": "Video kartı doğrulanamadı veya geçerli kaynak adresi bulunamadı.",
                })
        elif lang_low in ("yaver-calc", "calc"):
            calc_block = validate_calc_payload(body) if closed else None
            if calc_block is not None:
                blocks.append(calc_block)
            elif streaming and not closed:
                blocks.append(_streaming_placeholder("Hesaplayıcı hazırlanıyor…"))
            elif body.strip():
                blocks.append({
                    "type": "markdown",
                    "code": False,
                    "language": "",
                    "text": "Hesaplayıcı şeması doğrulanamadı (yalnız izinli güvenli modlar desteklenir).",
                })
        elif lang_low in ("yaver-map", "map"):
            map_block = validate_map_payload(body) if closed else None
            if map_block is not None:
                blocks.append(map_block)
            elif streaming and not closed:
                blocks.append(_streaming_placeholder("Harita ve rota kartı hazırlanıyor…"))
            elif body.strip():
                blocks.append({"type": "markdown", "code": False, "language": "", "text": body[:800]})
        elif lang_low in ("yaver-details", "details"):
            det_block = validate_details_payload(body, theme=theme) if closed else None
            if det_block is not None:
                blocks.append(det_block)
            elif streaming and not closed:
                blocks.append(_streaming_placeholder("Teknik ayrıntılar hazırlanıyor…"))
            elif body.strip():
                blocks.append({"type": "markdown", "code": False, "language": "", "text": body[:800]})
        elif lang_low in ("yaver-system", "system"):
            sys_block = validate_system_payload(body) if closed else None
            if sys_block is not None:
                blocks.append(sys_block)
            elif streaming and not closed:
                blocks.append(_streaming_placeholder("Sistem kaynak kartı hazırlanıyor…"))
            elif body.strip():
                blocks.append({"type": "markdown", "code": False, "language": "", "text": body[:800]})
        else:
            blocks.append({
                "type": "code",
                "code": True,
                "language": lang,
                "text": body,
                "html": highlight_code_html(body, lang, theme=theme),
            })
        start = match.end()

    if start < len(raw):
        tail = raw[start:]
        if not show_sources:
            footer = _SOURCE_APPENDIX.search(tail)
            if footer:
                tail = tail[:footer.start()]
        blocks.extend(_extract_markdown_tables(tail, show_sources=show_sources))

    return blocks


# ---------------------------------------------------------------------------
# 3. Verified Generated File & PDF / Document Preview Cards
# ---------------------------------------------------------------------------

_NEWS_SECTION_RE = re.compile(r"(?m)^### \d{1,2}\. ")
_DATE_LINE_RE = re.compile(r"(?i)^\W*(?:yayın|tarih|\d{1,2}\s+\w+\s+20\d\d|\d{4}-\d\d-\d\d)")
_MD_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")
_LIST_START_RE = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)]|#{1,4})\s+")
MAX_VIDEO_CARDS = 3  # a longer list is quicker to read as a list


def _fence(kind: str, data: dict[str, Any]) -> str:
    return f"```yaver-{kind}\n{json.dumps(data, ensure_ascii=False)}\n```"


def _without_links(text: str) -> str:
    """One plain line: a link keeps its words, a bare address and a source number go."""
    text = re.sub(r"\[Kaynak\s+\d+\]|https?://[^\s<>)]+", "", _MD_LINK_RE.sub(r"\1", text))
    return re.sub(r"(?i)\s*\bkaynak(?:lar)?\s*:\s*$", "", " ".join(re.sub(r"[*`]", "", text).split()))


def _news_shown(text: str, sources: Any) -> str:
    """The "### 1. Başlık" sections as one card; the address and the date of each come from the verified source."""
    from .network.news_outcome import match_news_section_sources
    from .time_format import format_source_datetime

    lead, *sections = _NEWS_SECTION_RE.split(text)
    if not 2 <= len(sections) <= 12:
        return ""
    items, rest = [], ""
    for number, section in enumerate(sections, 1):
        title, _, body = section.strip().partition("\n")
        found = match_news_section_sources(section, sources)
        if len(found) != 1 or re.search(r"(?m)^\s*(?:[-*•|]|#)", body):
            return ""
        parts = [p for p in re.split(r"\n\s*\n", body.strip()) if p.strip()]
        if number == len(sections):  # what follows the last item belongs to the whole answer
            end = next((i for i, p in enumerate(parts) if i and not _DATE_LINE_RE.match(p)), len(parts))
            parts, rest = parts[:end], "\n\n".join(parts[end:])
        # The card shows the verified date; a line that only says it again is left out.
        parts = [p for p in parts if not (found[0].get("published") and len(p) < 60 and _DATE_LINE_RE.match(p))]
        title, summary = _without_links(title), _without_links(" ".join(parts))
        if len(title) > 180 or len(summary) > 360:
            return ""  # the card would cut it
        items.append({"title": title, "summary": summary, "url": found[0]["url"],
                      "published": format_source_datetime(str(found[0].get("published") or "")),
                      "thumbnailUrl": str(found[0].get("thumbnail_url") or "")})
    return "\n\n".join(filter(None, (lead.strip(), _fence("news", {"title": "Haberler", "items": items}), rest)))


def _videos_shown(text: str, videos: Any) -> str:
    """Each listed video the search really returned becomes a card; channel, duration and picture are the tool's."""
    from .agent.video_research import parse_video_url

    known = {str(v.get("url") or ""): v for v in videos if isinstance(v, dict)}
    lines, out, count, i = text.splitlines(), [], 0, 0
    while i < len(lines):
        links = _MD_LINK_RE.findall(lines[i])
        parsed = parse_video_url(links[0][1]) if len(links) == 1 and not re.search(r"[?&#]t=", links[0][1]) else None
        video = known.get(parsed["canonical_url"]) if parsed else None
        if video is None or not (_LIST_START_RE.match(lines[i]) or _MD_LINK_RE.match(lines[i].lstrip("* "))):
            out.append(lines[i])
            i += 1
            continue
        end = i + 1
        while end < len(lines) and lines[end].strip() and not _LIST_START_RE.match(lines[end]) and not _MD_LINK_RE.search(lines[end]):
            end += 1
        said = " ".join([_MD_LINK_RE.sub("", _LIST_START_RE.sub("", lines[i])), *lines[i + 1:end]])
        for part in (video.get("channel"), video.get("duration")):
            said = said.replace(str(part), "", 1) if part else said
        said = re.sub(r"^(?:[\s·—–:,()-]|kanal\b|süre\b)+", "", _without_links(said), flags=re.I)
        count += 1
        if len(said) > 300 or count > MAX_VIDEO_CARDS:
            return ""
        out += ["", _fence("video", {"title": video.get("title") or links[0][0], "url": video["url"], "channel": video.get("channel") or "",
                                     "duration": video.get("duration") or "", "thumbnailUrl": video.get("thumbnail_url") or "",
                                     "summary": said}), ""]
        i = end
    return "\n".join(out).strip() if count else ""


def shown_answer(text: str, *, news: Any = (), records: Any = ()) -> str:
    """The same answer with news sections or video links as cards, made from real tool results; "" when it stays text.

    Only what is shown changes: copying, saving and history keep the written answer."""
    if "```" in text:
        return ""
    videos = [v for r in records if getattr(r, "capability", "") == "web.search_videos" and getattr(r, "ok", False)
              and isinstance(getattr(r, "data", None), dict) for v in r.data.get("videos") or ()]
    return (news and _news_shown(text, news)) or (videos and _videos_shown(text, videos)) or ""


def blocks_as_text(text: str) -> str:
    """Cards as Markdown, for copying: nobody wants the JSON of a card on the clipboard."""
    def row(label: str, value: str) -> str:
        return f"- {label}: {value}" if label and value else f"- {label or value}" if label or value else ""

    def written(match: re.Match) -> str:
        found = [b for b in parse_rich_blocks(match.group()) if b.get("type") in ("compare", "news", "video", "calc", "map", "details", "system")]
        out: list[str] = []
        for b in found:
            kind = b["type"]
            out += [f"### {b['title']}", b.get("subtitle") or "", b.get("summary") or ""]
            if kind == "compare":
                for p in b["products"]:
                    out += ["", f"**{' · '.join(filter(None, (p['name'], p['price'], p['rating'] and '★ ' + p['rating'], p['badge'])))}**"]
                    out += [row(s["label"], s["value"]) for s in p["specs"]] + [f"- + {t}" for t in p["pros"]] + [f"- − {t}" for t in p["cons"]]
                out += [""] + [row(r["label"], " / ".join(r["values"])) for r in b["featureRows"]] + [b["verdict"]]
            elif kind == "news":
                for n in b["items"]:
                    out += ["", f"**{n['title']}**", n["summary"], " · ".join(filter(None, (n["published"], n["url"])))]
            elif kind == "video":
                out += [" · ".join(filter(None, (b["channel"], b["duration"]))), b["sourceUrl"]]
            elif kind == "calc":
                out += [row(_CALC_LABELS[k].capitalize(), _format_num(v)) for k, v in b["defaults"].items() if k in _CALC_LABELS] + [b["note"]]
            elif kind == "map":
                out += [b["location"], " · ".join(filter(None, (b["distance"], b["duration"]))), b["note"], b["mapUrl"]]
            else:
                out += [row(i["label"], i["value"]) for i in b["items"]]
                if b.get("codeText"):
                    out += [f"```{b['codeLanguage']}", b["codeText"], "```"]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(l for i, l in enumerate(out) if l or i)).strip() if found else match.group()

    return re.sub(r"```(?:yaver-)?(?:compare|news|video|calc|map|details|system)[ \t]*\n.*?```", written, text, flags=re.S)


_SENSITIVE_PREVIEW_PARTS = frozenset({
    ".ssh", ".gnupg", ".aws", ".kube", ".codex", ".gemini", ".pki", "keyrings", "kwalletd",
})

_FILE_TYPE_LABELS = {
    ".pdf": "PDF Belgesi",
    ".docx": "Word Belgesi (DOCX)",
    ".odt": "OpenDocument Metin (ODT)",
    ".ods": "Hesap Tablosu (ODS)",
    ".odp": "Sunum (ODP)",
    ".pptx": "PowerPoint Sunumu (PPTX)",
    ".xlsx": "Excel Tablosu (XLSX)",
    ".csv": "CSV Tablosu",
    ".tsv": "TSV Tablosu",
    ".txt": "Metin Dosyası",
    ".md": "Markdown Belgesi",
    ".markdown": "Markdown Belgesi",
    ".png": "PNG Görseli",
    ".jpg": "JPEG Görseli",
    ".jpeg": "JPEG Görseli",
    ".webp": "WebP Görseli",
    ".json": "JSON Dosyası",
    ".html": "HTML Belgesi",
}

_FILE_CATEGORIES = {
    ".pdf": "pdf",
    ".docx": "document",
    ".odt": "document",
    ".txt": "document",
    ".md": "document",
    ".markdown": "document",
    ".odp": "presentation",
    ".pptx": "presentation",
    ".ods": "spreadsheet",
    ".xlsx": "spreadsheet",
    ".csv": "spreadsheet",
    ".tsv": "spreadsheet",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".json": "code",
    ".html": "code",
    ".py": "code",
    ".sh": "code",
    ".yaml": "code",
    ".yml": "code",
}


def _human_size(num_bytes: int) -> str:
    n = max(0, int(num_bytes))
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB".replace(".", ",")
    return f"{n / (1024 * 1024):.2f} MB".replace(".", ",")


def _render_pdf_preview(path: Path) -> tuple[str, int]:
    """Render first page of a verified local PDF to a compact PNG data URL via PySide6.QtPdf."""
    try:
        from PySide6.QtCore import QBuffer, QIODevice, QSize
        from PySide6.QtPdf import QPdfDocument
        doc = QPdfDocument(None)
        status = doc.load(str(path))
        if status != QPdfDocument.Error.None_ or doc.pageCount() <= 0:
            doc.close()
            return "", 0
        pages = int(doc.pageCount())
        pts = doc.pagePointSize(0)
        w_pt = max(1.0, float(pts.width()))
        h_pt = max(1.0, float(pts.height()))
        target_w = 420
        target_h = max(160, min(600, int(round(target_w * (h_pt / w_pt)))))
        img = doc.render(0, QSize(target_w, target_h))
        doc.close()
        if img.isNull():
            return "", pages
        # Composite transparent PDF page onto crisp white paper so dark text is clearly readable in dark themes
        from PySide6.QtGui import QColor, QImage, QPainter
        paper = QImage(img.size(), QImage.Format.Format_RGB32)
        paper.fill(QColor(250, 250, 250))
        painter = QPainter(paper)
        painter.drawImage(0, 0, img)
        painter.end()
        for k in paper.textKeys():
            paper.setText(k, "")
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        if not paper.save(buf, "PNG") or buf.size() > 450_000:
            return "", pages
        return "data:image/png;base64," + base64.b64encode(bytes(buf.data())).decode("ascii"), pages
    except Exception:
        return "", 0


def _render_local_image_preview(path: Path) -> str:
    try:
        from PySide6.QtCore import QBuffer, QIODevice, Qt
        from PySide6.QtGui import QImageReader
        reader = QImageReader(str(path))
        reader.setAllocationLimit(32)
        img = reader.read()
        if img.isNull():
            return ""
        img = img.scaled(420, 280, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        for k in img.textKeys():
            img.setText(k, "")
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        if not img.save(buf, "JPEG", 82) or buf.size() > 300_000:
            return ""
        return "data:image/jpeg;base64," + base64.b64encode(bytes(buf.data())).decode("ascii")
    except Exception:
        return ""


def _safe_read_zip_member(zf: zipfile.ZipFile, name: str, max_bytes: int = 400_000) -> bytes:
    info = zf.getinfo(name)
    if info.file_size > 20_000_000:
        return b""
    with zf.open(info, "r") as fh:
        return fh.read(max_bytes)


def _inspect_document_preview(path: Path) -> tuple[str, int, str]:
    """Return `(preview_text, unit_count, unit_label)` for safe bounded document/presentation/sheet previews."""
    ext = path.suffix.lower()
    try:
        if ext in (".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".py", ".sh", ".yaml", ".yml"):
            raw = path.read_bytes()[:12_000].decode("utf-8", errors="replace")
            all_lines = [ln.rstrip() for ln in raw.splitlines()]
            preview = "\n".join(all_lines[:16]).strip()
            safe = preview[:1400] if command_preview_allowed(preview) else ""
            if ext in (".csv", ".tsv"):
                non_empty = sum(1 for ln in all_lines if ln.strip())
                return safe, non_empty, "satır"
            return safe, 0, ""

        if ext == ".ods":
            with zipfile.ZipFile(path, "r") as zf:
                xml_bytes = _safe_read_zip_member(zf, "content.xml")
            if not xml_bytes:
                return "", 0, ""
            root = ET.fromstring(xml_bytes)
            sheet_count = sum(1 for el in root.iter() if el.tag.endswith("}table"))
            rows_out: list[str] = []
            for row in root.iter():
                if row.tag.endswith("}table-row"):
                    cells: list[str] = []
                    for cell in row:
                        if cell.tag.endswith("}table-cell"):
                            txt = "".join(t.text or "" for t in cell.iter() if t.tag.endswith("}p")).strip()
                            if txt:
                                cells.append(txt[:48])
                    if cells:
                        rows_out.append(" · ".join(cells[:6]))
                    if len(rows_out) >= 10:
                        break
            preview = "\n".join(rows_out)
            safe = preview[:1400] if command_preview_allowed(preview) else ""
            return safe, sheet_count, "çalışma sayfası" if sheet_count > 0 else ""

        if ext == ".xlsx":
            with zipfile.ZipFile(path, "r") as zf:
                names = set(zf.namelist())
                sheet_count = 0
                if "xl/workbook.xml" in names:
                    wb_bytes = _safe_read_zip_member(zf, "xl/workbook.xml")
                    if wb_bytes:
                        wb_root = ET.fromstring(wb_bytes)
                        sheet_count = sum(1 for el in wb_root.iter() if el.tag.endswith("}sheet"))
                shared: list[str] = []
                if "xl/sharedStrings.xml" in names:
                    ss_bytes = _safe_read_zip_member(zf, "xl/sharedStrings.xml")
                    if ss_bytes:
                        ss_root = ET.fromstring(ss_bytes)
                        for si in ss_root.iter():
                            if si.tag.endswith("}si"):
                                shared.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t")).strip())
                rows_out = []
                sheet_candidates = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
                if sheet_candidates:
                    sh_bytes = _safe_read_zip_member(zf, sheet_candidates[0])
                    if sh_bytes:
                        sh_root = ET.fromstring(sh_bytes)
                        for row in sh_root.iter():
                            if row.tag.endswith("}row"):
                                cells = []
                                for c in row:
                                    if not c.tag.endswith("}c"):
                                        continue
                                    ctype = c.attrib.get("t", "")
                                    val_el = next((ch for ch in c if ch.tag.endswith("}v")), None)
                                    is_el = next((ch for ch in c if ch.tag.endswith("}is")), None)
                                    val_txt = ""
                                    if ctype == "s" and val_el is not None and (val_el.text or "").isdigit():
                                        idx = int(val_el.text)
                                        if 0 <= idx < len(shared):
                                            val_txt = shared[idx]
                                    elif ctype == "inlineStr" and is_el is not None:
                                        val_txt = "".join(t.text or "" for t in is_el.iter() if t.tag.endswith("}t")).strip()
                                    elif val_el is not None and val_el.text:
                                        val_txt = val_el.text.strip()
                                    if val_txt:
                                        cells.append(val_txt[:48])
                                if cells:
                                    rows_out.append(" · ".join(cells[:6]))
                                if len(rows_out) >= 10:
                                    break
            preview = "\n".join(rows_out)
            safe = preview[:1400] if command_preview_allowed(preview) else ""
            return safe, max(sheet_count, len(sheet_candidates)), "çalışma sayfası"

        if ext == ".odp":
            with zipfile.ZipFile(path, "r") as zf:
                xml_bytes = _safe_read_zip_member(zf, "content.xml")
            if not xml_bytes:
                return "", 0, ""
            root = ET.fromstring(xml_bytes)
            slides_out: list[str] = []
            slide_count = 0
            for page in root.iter():
                if page.tag.endswith("}page"):
                    slide_count += 1
                    if len(slides_out) < 8:
                        texts = [
                            "".join(t.itertext()).strip()
                            for t in page.iter()
                            if t.tag.endswith("}p")
                        ]
                        clean = [t for t in texts if t]
                        if clean:
                            slides_out.append(f"Slayt {slide_count}: " + " — ".join(clean[:3])[:140])
            preview = "\n".join(slides_out)
            safe = preview[:1400] if command_preview_allowed(preview) else ""
            return safe, slide_count, "slayt" if slide_count > 0 else ""

        if ext == ".pptx":
            with zipfile.ZipFile(path, "r") as zf:
                slide_names = [
                    n for n in zf.namelist()
                    if re.fullmatch(r'ppt/slides/slide\d+\.xml', n)
                ]
                slide_names.sort(key=lambda s: int(re.search(r'(\d+)\.xml$', s).group(1)))
                slide_count = len(slide_names)
                slides_out = []
                for idx, sname in enumerate(slide_names[:8], start=1):
                    sbytes = _safe_read_zip_member(zf, sname)
                    if not sbytes:
                        continue
                    sroot = ET.fromstring(sbytes)
                    texts = [el.text.strip() for el in sroot.iter() if el.tag.endswith("}t") and el.text and el.text.strip()]
                    if texts:
                        slides_out.append(f"Slayt {idx}: " + " — ".join(texts[:4])[:140])
            preview = "\n".join(slides_out)
            safe = preview[:1400] if command_preview_allowed(preview) else ""
            return safe, slide_count, "slayt" if slide_count > 0 else ""

        if ext == ".odt":
            with zipfile.ZipFile(path, "r") as zf:
                xml_bytes = _safe_read_zip_member(zf, "content.xml")
            if not xml_bytes:
                return "", 0, ""
            root = ET.fromstring(xml_bytes)
            paras: list[str] = []
            for p in root.iter():
                if p.tag.endswith("}p"):
                    txt = "".join(p.itertext()).strip()
                    if txt:
                        paras.append(txt[:160])
                    if len(paras) >= 12:
                        break
            preview = "\n".join(paras)
            safe = preview[:1400] if command_preview_allowed(preview) else ""
            return safe, 0, ""

        if ext == ".docx":
            with zipfile.ZipFile(path, "r") as zf:
                xml_bytes = _safe_read_zip_member(zf, "word/document.xml")
            if not xml_bytes:
                return "", 0, ""
            root = ET.fromstring(xml_bytes)
            paras = []
            for p in root.iter():
                if p.tag.endswith("}p"):
                    txt = "".join(t.text or "" for t in p.iter() if t.tag.endswith("}t")).strip()
                    if txt:
                        paras.append(txt[:160])
                    if len(paras) >= 12:
                        break
            preview = "\n".join(paras)
            safe = preview[:1400] if command_preview_allowed(preview) else ""
            return safe, 0, ""
    except Exception:
        return "", 0, ""
    return "", 0, ""


def _read_document_text_preview(path: Path) -> str:
    preview, _, _ = _inspect_document_preview(path)
    return preview


# Opening one of these could run it, so the chat only opens the folder.
SCRIPT_EXTS = frozenset({".sh", ".bash", ".zsh", ".fish", ".desktop", ".appimage", ".run", ".bin", ".exe", ".py"})


def build_file_card(file_path: str | Path, *, title: str = "") -> dict[str, Any] | None:
    """Build a verified file preview card ONLY when the file truly exists on disk."""
    try:
        p = Path(str(file_path or "")).expanduser().resolve()
    except Exception:
        return None
    if any(part in _SENSITIVE_PREVIEW_PARTS for part in p.parts):
        return None
    if not p.is_file():
        return None
    try:
        st = p.stat()
    except OSError:
        return None
    ext = p.suffix.lower()
    type_label = _FILE_TYPE_LABELS.get(ext, f"{ext.lstrip('.').upper()} Dosyası" if ext else "Dosya")
    category = _FILE_CATEGORIES.get(ext, "file")
    preview_image = ""
    preview_text = ""
    page_count = 0
    unit_label = ""
    if ext == ".pdf":
        preview_image, page_count = _render_pdf_preview(p)
        unit_label = "sayfa" if page_count > 0 else ""
    elif ext in (".png", ".jpg", ".jpeg", ".webp"):
        preview_image = _render_local_image_preview(p)
    else:
        preview_text, page_count, unit_label = _inspect_document_preview(p)

    return {
        "name": p.name,
        "title": title or p.name,
        "path": str(p),
        "folder": str(p.parent),
        "ext": ext.lstrip("."),
        "category": category,
        "typeLabel": type_label,
        "sizeBytes": int(st.st_size),
        "sizeLabel": _human_size(st.st_size),
        "pageCount": page_count,
        "unitLabel": unit_label or ("sayfa" if page_count > 0 else ""),
        "previewImage": preview_image,
        "previewText": preview_text,
        "openable": ext not in SCRIPT_EXTS,
        "verified": True,
    }


# ---------------------------------------------------------------------------
# 4. Streaming Speech Segmenter (Incremental TTS Sentence Splitter)
# ---------------------------------------------------------------------------

_SENTENCE_BOUNDARY_RE = re.compile(r'(?<=[.!?…])["”’»)\]*_]*\s+')
# "3. katta", "II. baskı", "M. Akif", "Dr. Ayşe", "kimlik vb. belgeler": the dot does not end a sentence.
_DOT_INSIDE_SENTENCE_RE = re.compile(
    r'(?:^|[\s("“\'])(?:\d{1,2}|[IVX]+|(?:[A-ZÇĞİÖŞÜ]\.)*[A-ZÇĞİÖŞÜ]'
    r'|(?i:dr|prof|doç|yrd|öğr|av|sn|vb|vs|vd|örn|bkz|cad|sok|mah|apt|tel|ltd|şti|alb))\.$')
_LIST_OR_HEADING_RE = re.compile(r'\s*(?:[-*+•]|\d{1,2}[.)]|#{1,6})\s+\S')


class StreamingSpeechSegmenter:
    """Incrementally extracts natural, clean Turkish speech segments from streamed Markdown.

    - Skips fenced code blocks, raw JSON chart/card blocks, URLs, and Markdown pipes.
    - Summarizes structured tables/charts naturally once instead of reading raw syntax.
    - Never reads incomplete words; waits for clean sentence/paragraph boundaries.
    """

    _SPEECH_PATH_RE = re.compile(
        r'(?:~(?:/[A-Za-z0-9._-]+)+|(?:/[A-Za-z0-9._-]+){2,}|'
        r'\b[A-Za-z0-9_-]+(?:/[A-Za-z0-9._-]+)+\.(?:md|html|pdf|py|qml|json|txt|csv|log|sh|cfg|vcfg|conf|sqlite3|yaml|yml|toml|ods|docx|pptx|mp4)\b)'
    )
    _SPEECH_CAP_ID_RE = re.compile(
        r'\b(?:web|files|desktop|browser|system|office|packages|kde|task|tasks|memory|learning|guardian|admin|media|video|research|automation|clipboard)\.[a-z][a-z0-9_]{2,}\b'
    )

    def __init__(self, *, min_segment_chars: int = 24, max_segment_chars: int = 260) -> None:
        self._min = max(10, int(min_segment_chars))
        self._max = max(80, int(max_segment_chars))
        self._buf = ""
        self._in_fence = False
        self._fence_lang = ""
        self._in_table = False
        self._emitted_count = 0
        self._mentioned_table = False
        self._mentioned_chart = False
        self._mentioned_code = False

    def reset(self) -> None:
        self._buf = ""
        self._in_fence = False
        self._fence_lang = ""
        self._in_table = False
        self._emitted_count = 0
        self._mentioned_table = False
        self._mentioned_chart = False
        self._mentioned_code = False

    @property
    def emitted_count(self) -> int:
        return self._emitted_count

    @staticmethod
    def _clean_for_speech(text: str) -> str:
        s = str(text or "")
        # Drop technical metadata lines (dates/sources/tool stdout) that sound robotic when spoken.
        kept_lines: list[str] = []
        for ln in s.split("\n"):
            stripped = ln.strip()
            if re.match(
                r'^(?:veri zamanı|erişim(?: zamanı)?|tarama(?: zamanı)?|sorgu zamanı|'
                r'yayın(?:/güncelleme|/sayfa| tarihi)?|güncelleme|kaynak(?:lar)?|kaynakça|'
                r'stdout|stderr|exit_?code)\s*:',
                stripped,
                re.I,
            ):
                continue
            kept_lines.append(ln)
        s = "\n".join(kept_lines)
        if "\n" in s or _LIST_OR_HEADING_RE.match(s):
            # A list item or heading ends with a pause; a soft-wrapped prose line does not.
            s = "\n".join(
                ln.rstrip() + "." if _LIST_OR_HEADING_RE.match(ln) and re.search(r'\w[*_`~)\]"”]*\s*$', ln) else ln
                for ln in s.split("\n"))
        s = re.sub(r'\{[^{}]*"[^"\n]{1,64}"\s*:[^{}]*\}', '', s)
        s = re.sub(r'\[Kaynak\s*\d+\]', '', s)
        s = re.sub(r'!?\[([^\]\n]+)\]\([^)\n]+\)', r'\1', s)
        s = re.sub(r'https?://\S+', '', s)
        s = re.sub(r'`([^`\n]+)`', r'\1', s)
        s = StreamingSpeechSegmenter._SPEECH_PATH_RE.sub('ilgili dosya', s)
        s = StreamingSpeechSegmenter._SPEECH_CAP_ID_RE.sub('', s)
        s = re.sub(r'\(\s*\)', '', s)
        s = re.sub(r'(?m)^\s{0,3}#{1,6}\s+', '', s)
        s = re.sub(r'(?m)^\s*[-*+•]\s+', '', s)
        s = re.sub(r'(?m)^\s*>\s?', '', s)
        s = re.sub(r'[*_~]+', '', s)
        s = re.sub(r'\s+([.,!?;:])', r'\1', s)
        s = re.sub(r'\s+', ' ', s).strip()
        return s

    def feed(self, delta: str) -> list[str]:
        if not delta:
            return []
        self._buf += delta
        out: list[str] = []
        self._process(out, final=False)
        return out

    def finish(self) -> list[str]:
        out: list[str] = []
        self._process(out, final=True)
        return out

    def _emit_clean(self, raw_chunk: str, out: list[str]) -> None:
        cleaned = self._clean_for_speech(raw_chunk)
        if not cleaned or len(cleaned) < 2:
            return
        # Avoid reading lone punctuation
        if not re.search(r'[A-Za-zÇĞİÖŞÜçğıöşü0-9]', cleaned):
            return
        self._emitted_count += 1
        out.append(cleaned)

    def _process(self, out: list[str], *, final: bool) -> None:
        # Consume complete lines first for reliable fence/table state tracking, while still
        # allowing sentence emission mid-paragraph!
        while True:
            if self._in_fence:
                end_idx = self._buf.find("```")
                if end_idx < 0:
                    # Wait for closing fence (or discard incomplete fence on final)
                    if final:
                        self._buf = ""
                    return
                self._buf = self._buf[end_idx + 3:]
                self._in_fence = False
                lang = self._fence_lang.lower()
                self._fence_lang = ""
                if lang in ("yaver-chart", "chart", "yaver-finance", "finance") and not self._mentioned_chart:
                    self._mentioned_chart = True
                    self._emit_clean("Verileri grafikte özetledim.", out)
                elif lang in (
                    "yaver-card", "card", "yaver-chart", "chart", "yaver-finance", "finance",
                    "yaver-weather", "jarvis-weather", "weather", "yaver-compare", "compare",
                    "yaver-news", "news", "yaver-video", "video", "yaver-calc", "calc",
                    "yaver-map", "map", "yaver-details", "details", "yaver-system", "system",
                ):
                    pass
                elif not self._mentioned_code:
                    self._mentioned_code = True
                    if self._emitted_count == 0:
                        self._emit_clean("Kod örneğini ekranda paylaştım.", out)
                continue

            # Check for opening code/chart/card fence
            fence_idx = self._buf.find("```")
            if fence_idx >= 0:
                before = self._buf[:fence_idx]
                after = self._buf[fence_idx + 3:]
                nl = after.find("\n")
                if nl < 0 and not final:
                    # Still receiving fence language token
                    if before.strip():
                        self._drain_prose(before, out, final=True)
                        self._buf = self._buf[fence_idx:]
                    return
                if before.strip():
                    self._drain_prose(before, out, final=True)
                self._fence_lang = after[:nl].strip() if nl >= 0 else after.strip()
                self._buf = after[nl + 1:] if nl >= 0 else ""
                self._in_fence = True
                continue

            # Hold back trailing backticks that could be the start of a fence
            if not final and self._buf.endswith(("`", "``")):
                return

            # Drain prose lines/sentences safely
            self._buf = self._drain_prose(self._buf, out, final=final)
            return

    def _drain_prose(self, text: str, out: list[str], *, final: bool) -> str:
        # Filter out Markdown table lines cleanly
        if "|" in text:
            lines = text.splitlines(keepends=True)
            kept: list[str] = []
            for idx, ln in enumerate(lines):
                if not final and idx == len(lines) - 1 and not ln.endswith("\n") and ln.lstrip().startswith("|"):
                    # Keep partial table line in buffer
                    prefix = "".join(kept)
                    rem = self._drain_sentences(prefix, out, final=True)
                    return rem + ln
                stripped = ln.strip()
                if stripped.startswith("|") or _is_table_sep(stripped):
                    if kept:
                        prefix = "".join(kept)
                        kept.clear()
                        rem = self._drain_sentences(prefix, out, final=True)
                        if rem.strip():
                            self._emit_clean(rem, out)
                    if not self._mentioned_table:
                        self._mentioned_table = True
                        self._emit_clean("Ayrıntıları tabloda düzenledim.", out)
                    self._in_table = True
                    continue
                self._in_table = False
                kept.append(ln)
            text = "".join(kept)
        return self._drain_sentences(text, out, final=final)

    def _next_cut(self, text: str, *, min_chars: int | None = None) -> int:
        """End of the first complete sentence or list line that is long enough to speak, or 0."""
        threshold = self._min if min_chars is None else min_chars
        cuts = [m.end() for m in _SENTENCE_BOUNDARY_RE.finditer(text)
                if not _DOT_INSIDE_SENTENCE_RE.search(text[:m.start()])]
        start = 0
        while (nl := text.find("\n", start)) >= 0:
            if _LIST_OR_HEADING_RE.match(text[start:nl]) or _LIST_OR_HEADING_RE.match(text[nl + 1:]):
                cuts.append(nl + 1)
            start = nl + 1
        return min((c for c in cuts if len(text[:c].rstrip()) >= threshold), default=0)

    def _drain_sentences(self, text: str, out: list[str], *, final: bool) -> str:
        cur = text
        while cur:
            eff_min = min(self._min, 10) if self._emitted_count == 0 else self._min
            para = cur.find("\n\n")
            cut = self._next_cut(cur if para < 0 else cur[:para + 1], min_chars=eff_min)
            if not cut and para >= 0:
                cut = para + 2  # a paragraph break always flushes
            if cut:
                self._emit_clean(cur[:cut], out)
                cur = cur[cut:].lstrip()
                continue

            # For the very first spoken segment, if the opening sentence runs past 75 chars
            # without a period yet, split early at a meaningful comma/colon/semicolon boundary
            # so audible TTS starts promptly instead of waiting for a 260-char wall.
            if self._emitted_count == 0 and len(cur) >= 75:
                window = cur[:min(len(cur), self._max)]
                clause_cut = max(window.rfind(mark) + 1 for mark in (", ", "; ", ": "))
                if clause_cut >= 32:
                    out_before = len(out)
                    self._emit_clean(cur[:clause_cut], out)
                    if len(out) > out_before and cur[clause_cut - 1] not in ".!?…":
                        out[-1] = out[-1].rstrip(".")
                    cur = cur[clause_cut:].lstrip()
                    continue

            # No boundary for a long time: split at a comma if there is one, else between words.
            if len(cur) >= self._max:
                window = cur[:self._max]
                cut = max(window.rfind(mark) + 1 for mark in (", ", "; ", ": "))
                if cut <= eff_min:
                    cut = window.rfind(" ")
                if cut > eff_min:
                    out_before = len(out)
                    self._emit_clean(cur[:cut], out)
                    if len(out) > out_before and cur[cut - 1] not in ".!?…":
                        out[-1] = out[-1].rstrip(".")  # the line goes on: no closing pause here
                    cur = cur[cut:].lstrip()
                    continue

            if final:
                self._emit_clean(cur, out)
                return ""
            break
        return cur


# ---------------------------------------------------------------------------
# 5. Concise Natural Turkish Tool-Activity Progress Messages
# ---------------------------------------------------------------------------

_TOOL_PROGRESS_MAP: dict[str, str] = {
    "system.hardware_inventory": "Bilgisayarın donanım bilgilerini kontrol ediyorum.",
    "system.privileged_hardware_info": (
        "Ayrıcalıklı donanım bilgisini okumak için KDE sistem yetkilendirmesi (Polkit) açılıyor. "
        "Lütfen güvenilir sistem penceresinden onay ver; parolanı sohbete veya sesle paylaşma."
    ),
    "system.processes_inspect": "Çalışan uygulamaların bellek ve işlemci kullanımını ölçüyorum.",
    "system.storage_health": "Disk sağlığı ve depolama durumunu kontrol ediyorum.",
    "system.app_storage_usage": "Uygulamaların disk kullanımını hesaplıyorum.",
    "memory.save_note": "Kalıcı hafızaya kaydediyorum.",
    "memory.update_note": "Kalıcı hafıza kaydını güncelliyorum.",
    "memory.delete_note": "Kalıcı hafıza kaydını siliyorum.",
    "memory.list_notes": "Kayıtlı hafıza notlarını kontrol ediyorum.",
    "yaver.get_settings": "Yaver ayarlarını okuyorum.",
    "yaver.update_setting": "Yaver ayarını güncelleyip doğruluyorum.",
    "task.update_plan": "Görev adımlarını düzenliyorum.",
    "system.journal_query": "Sistem günlüklerini ve hata kayıtlarını inceliyorum.",
    "system.services_inspect": "Sistem ve kullanıcı servislerini, bağımlılıklarını ve kaynak kullanımını inceliyorum.",
    "system.services_failed": "Sorunlu sistem servislerini kontrol ediyorum.",
    "system.disks_inspect": "Disk durumunu ve bölümlerini kontrol ediyorum.",
    "system.diagnose_performance": "Sistem performansını ve kaynak kullanımını inceliyorum.",
    "system.coredump_inspect": "Son çökme kayıtlarını analiz ediyorum.",
    "system.diagnose_hardware_audio_gpu": "Donanım, ses ve ekran kartı durumunu tanılıyorum.",
    "system.verify_python_script": "Betiği yalıtılmış ortamda doğruluyorum.",
    "system.verify_gui_app": "Arayüz uygulamasını açıp doğruluyorum.",
    "packages.software_inventory": "Kurulu yazılım ve paket bilgilerini kontrol ediyorum.",
    "packages.discover_sources": "Yazılım kaynaklarını ve paket seçeneklerini araştırıyorum.",
    "packages.find_for_format": "Bu dosya türünü açan programlara bakıyorum.",
    "packages.discover_external_sources": "Resmî depo dışındaki AUR ve resmî sürüm kaynaklarını inceliyorum.",
    "system.network_quality": "Gecikme, paket kaybı ve indirme hızını ölçüyorum.",
    "system.process_network_usage": "Programların ağ kullanımını ölçüyorum.",
    "desktop.open_local_device": "Yerel cihaz arayüzünü tarayıcıda açıyorum.",
    "packages.install_user_release": "Resmî sürüm dosyasını özetini doğrulayarak kuruyorum.",
    "packages.run_user_release": "Kurulan resmî sürümü çevrimdışı kum havuzunda doğruluyorum.",
    "packages.remove_user_release": "Kullanıcı alanındaki kurulumu çöpe taşıyarak kaldırıyorum.",
    "packages.build_user_release_from_source": "Kaynak kodu ağı kapalı kum havuzunda derliyorum.",
    "packages.update_user_release": "Kurulu sürümü aynı doğrulanmış yöntemle güncelliyorum.",
    "packages.repair_user_release_launcher": "Kurulu programın menü başlatıcısını indirmeden onarıyorum.",
    "packages.prepare_install": "Paket kurulum önizlemesini hazırlıyorum.",
    "packages.prepare_uninstall": "Paket kaldırma önizlemesini hazırlıyorum.",
    "packages.prepare_system_update": "Sistem güncelleme önizlemesini hazırlıyorum.",
    "packages.prepare_app_update": "Uygulama güncelleme önizlemesini hazırlıyorum.",
    "packages.execute_cleanup": (
        "Paket önbelleğini güvenli biçimde temizlemek için KDE sistem yetkilendirmesi (Polkit) açılıyor. "
        "Parolanı yalnızca açılan sistem penceresine gir; sohbete yazma."
    ),
    "admin.power_profile": "Güç profilini güncelleyip doğruluyorum.",
    "admin.manage_service": (
        "Servis işlemini uygulamak için KDE sistem yetkilendirmesi (Polkit) açılıyor. "
        "Parolanı yalnızca açılan sistem penceresine gir; sohbete yazma."
    ),
    "admin.apply_dropin": (
        "Servis yapılandırma ekini uygulamak için KDE sistem yetkilendirmesi (Polkit) açılıyor. "
        "Parolanı yalnızca açılan sistem penceresine gir; sohbete yazma."
    ),
    "admin.set_sysctl": (
        "Çekirdek ayarını uygulamak için KDE sistem yetkilendirmesi (Polkit) açılıyor. "
        "Parolanı yalnızca açılan sistem penceresine gir; sohbete yazma."
    ),
    "admin.set_permissions": (
        "Dosya izinlerini güncellemek için KDE sistem yetkilendirmesi (Polkit) açılıyor. "
        "Parolanı yalnızca açılan sistem penceresine gir; sohbete yazma."
    ),
    "admin.rollback": (
        "Önceki sistem değişikliğini geri almak için KDE sistem yetkilendirmesi (Polkit) açılıyor. "
        "Parolanı yalnızca açılan sistem penceresine gir; sohbete yazma."
    ),
    "web.search": "İnternette güncel bilgileri araştırıyorum.",
    "web.search_images": "İlgili görselleri güvenli kaynaklardan arıyorum.",
    "web.read_page": "Kaynak sayfasının içeriğini okuyorum.",
    "web.read_pages": "Kaynak sayfalarını karşılaştırarak okuyorum.",
    "web.download_file": "Dosyayı güvenli biçimde indiriyorum.",
    "research.ai_benchmarks": "Güncel yapay zekâ karşılaştırma verilerini inceliyorum.",
    "research.software_release": "Güncel yazılım sürüm bilgilerini kontrol ediyorum.",
    "research.news_digest": "Güncel haber başlıklarını derliyorum.",
    "weather.forecast": "Güncel hava durumu bilgilerini kontrol ediyorum.",
    "office.export_pdf": "PDF dosyasını hazırlıyorum.",
    "office.create_document": "Belgeyi hazırlıyorum.",
    "office.create_spreadsheet": "Hesap tablosunu hazırlıyorum.",
    "office.create_presentation": "Sunumu hazırlıyorum.",
    "documents.read_document": "Belge içeriğini okuyorum.",
    "workspace.inspect": "Çalışma alanındaki dosya ve dizinleri inceliyorum.",
    "files.list": "Klasör içeriğini listeliyorum.",
    "files.search_text": "Dosyalar içinde aranan ifadeyi tarıyorum.",
    "files.write_text": "Dosyayı kaydediyorum.",
    "files.patch_text": "Dosyada hedefli değişikliği uyguluyorum.",
    "files.read_text": "Dosya içeriğini okuyorum.",
    "files.mkdir": "Yeni klasörü oluşturuyorum.",
    "files.copy": "Dosyayı kopyalıyorum.",
    "files.move": "Dosyayı taşıyorum.",
    "files.restore_trashed": "Dosyaları çöpten geri getiriyorum.",
    "files.trash": "Dosyayı çöp kutusuna taşıyorum.",
    "files.export_to_user_folder": "Dosyayı seçilen kullanıcı klasörüne aktarıyorum.",
    "desktop.launch_app": "Uygulamayı açıyorum.",
    "desktop.close_app": "Uygulamayı güvenli biçimde kapatıyorum.",
    "desktop.focus_app": "İlgili uygulamayı öne getiriyorum.",
    "desktop.open_path": "Dosyayı veya klasörü açıyorum.",
    "desktop.open_url": "Tarayıcıda sayfayı açıyorum.",
    "desktop.capture_screen": "Güncel ekran görünümünü inceliyorum.",
    "desktop.screen_share_start": "Ekran paylaşımını başlatıyorum.",
    "desktop.cursor_context": "İmlecin bulunduğu yeri kontrol ediyorum.",
    "desktop.show_step": "Ekrandaki ilgili adımı işaretliyorum.",
    "desktop.wait_for_change": "Ekrandaki değişimi bekliyorum.",
    "desktop.run_batch": "Ekran adımlarını sırayla uyguluyorum.",
    "desktop.activate_window": "İlgili pencereyi öne getiriyorum.",
    "desktop.list_windows": "Açık pencereleri kontrol ediyorum.",
    "desktop.inspect_region": "Bu bilgi küçük görünüyor, ilgili ekran bölgesini daha ayrıntılı inceliyorum.",
    "desktop.hover": "Ekrandaki öğenin önizlemesini kontrol ediyorum.",
    "desktop.get_app_state": "Uygulamanın erişilebilirlik bilgilerini kontrol ediyorum.",
    "desktop.click": "Ekrandaki öğeyle etkileşime geçiyorum.",
    "desktop.scroll": "Sayfayı kaydırıyorum.",
    "desktop.type_text": "İlgili alana metni yazıyorum.",
    "desktop.press_key": "Klavye kısayolunu uyguluyorum.",
    "browser.navigate": "Web sayfasını açıyorum.",
    "browser.open_local_preview": "Taslak önizlemesini izole tarayıcıda açıyorum.",
    "browser.aria_snapshot": "Sayfanın erişilebilirlik yapısını inceliyorum.",
    "browser.discover_elements": "Sayfadaki etkileşimli öğeleri tarıyorum.",
    "browser.read_content": "Sayfa içeriğini okuyorum.",
    "browser.fill_input": "Form alanını dolduruyorum.",
    "browser.click_element": "Sayfadaki öğeye tıklıyorum.",
    "browser.upload_file": "Seçilen dosyayı yükleme alanına ekliyorum.",
    "browser.screenshot": "Sayfanın ekran görüntüsünü alıyorum.",
    "browser.dom_summary": "Sayfanın yapısal içeriğini inceliyorum.",
    "browser.extract_text": "Sayfa metnini okuyorum.",
    "video.record_screen": "İzinli KDE Wayland ekran kaydını alıyorum.",
    "video.tts_export": "Yerel seslendirme ve zamanlı altyazıları hazırlıyorum.",
    "video.render_motion_graphic": "Hareketli grafik veya kapak görselini oluşturuyorum.",
    "video.render_timeline": "Video sahnelerini, geçişleri, altyazıyı ve sesi birleştirip MP4 işliyorum.",
    "video.verify_output": "Üretilen videoyu teknik ve görsel olarak doğruluyorum.",
    "automation.create_task": "Kalıcı otomasyon görevini oluşturuyorum.",
    "automation.list_tasks": "Kayıtlı otomasyon görevlerini ve geçmişini okuyorum.",
    "automation.control_task": "Otomasyon görevini güncelliyorum.",
    "guardian.scan": "Yaver Guardian ile yerel sistem ve güvenlik taraması yapıyorum.",
    "guardian.status": "Yaver Guardian sağlık özetini okuyorum.",
    "agent.delegate_subtasks": "Alt görevleri paralel olarak işliyorum.",
}

_POLKIT_PROGRESS_CAPABILITIES: frozenset[str] = frozenset({
    "system.privileged_hardware_info",
    "packages.execute_cleanup",
    "admin.manage_service",
    "admin.apply_dropin",
    "admin.set_sysctl",
    "admin.set_permissions",
    "admin.rollback",
})


def is_polkit_guidance_status(status: str) -> bool:
    """Return True when a live status message explains a pending native OS Polkit authorization."""
    low = str(status or "").casefold()
    return "polkit" in low or "sistem yetkilendirmesi" in low


def polkit_guidance_progress(capability: str, params: dict[str, Any] | None = None) -> str:
    """Explain why OS authentication is needed and guide the user to the trusted native KDE Polkit dialog."""
    cap = str(capability or "").strip()
    p = params if isinstance(params, dict) else {}
    tail = "Parolanı yalnızca açılan güvenilir KDE sistem penceresine gir; sohbete veya sesle paylaşma."
    if cap == "system.privileged_hardware_info":
        target = str(p.get("target") or "").strip().lower()
        if target == "ram_dmi":
            return f"RAM modüllerinin ayrıntılı DMI bilgisini okumak için sistem yetkilendirmesi (Polkit) gerekiyor. {tail}"
        if target == "smart_nvme":
            return f"Diskin ayrıntılı SMART ve NVMe sağlık verilerini okumak için sistem yetkilendirmesi (Polkit) gerekiyor. {tail}"
        if target == "snapper_snapshots":
            return f"Snapper sistem anlık görüntülerini okumak için sistem yetkilendirmesi (Polkit) gerekiyor. {tail}"
        return f"Ayrıcalıklı donanım bilgisini okumak için sistem yetkilendirmesi (Polkit) gerekiyor. {tail}"
    if cap == "admin.manage_service":
        unit = _sanitize_progress_note(p.get("unit"))
        action = _sanitize_progress_note(p.get("action"))
        if unit and action:
            return f"'{unit}' servisinde '{action}' işlemini uygulamak için sistem yetkilendirmesi (Polkit) gerekiyor. {tail}"
        if unit:
            return f"'{unit}' servisini yönetmek için sistem yetkilendirmesi (Polkit) gerekiyor. {tail}"
    if cap == "admin.apply_dropin":
        unit = _sanitize_progress_note(p.get("unit"))
        if unit:
            return f"'{unit}' servisi için yapılandırma ekini uygulamak üzere sistem yetkilendirmesi (Polkit) gerekiyor. {tail}"
    if cap == "admin.set_sysctl":
        key = _sanitize_progress_note(p.get("key"))
        if key:
            return f"'{key}' çekirdek ayarını uygulamak için sistem yetkilendirmesi (Polkit) gerekiyor. {tail}"
    if cap == "packages.execute_cleanup":
        return f"Seçilen paket önbelleğini temizlemek için sistem yetkilendirmesi (Polkit) gerekiyor. {tail}"
    if cap == "admin.set_permissions":
        return f"Dosya izinlerini güncellemek için sistem yetkilendirmesi (Polkit) gerekiyor. {tail}"
    if cap == "admin.rollback":
        return f"Önceki sistem değişikliğini geri almak için sistem yetkilendirmesi (Polkit) gerekiyor. {tail}"
    return _TOOL_PROGRESS_MAP.get(cap, f"Sistem yetkilendirmesi (Polkit) gerekiyor. {tail}")


def spoken_collaboration_notice(
    detail: str,
    *,
    kind: str = "polkit",
    address_name: str = "",
    capability: str = "",
    summary_tr: str = "",
) -> str:
    """Build a concise, natural spoken Turkish guidance sentence for voice & text approval alerts (never asks for passwords)."""
    clean_detail = " ".join(str(detail or "").split()).strip()
    clean_summary = " ".join(str(summary_tr or "").split()).strip()
    cap = str(capability or "").strip()
    name = " ".join(str(address_name or "").split()).strip()
    prefix = f"{name}, " if name and len(name) <= 32 else ""
    if kind == "polkit" or cap in _POLKIT_PROGRESS_CAPABILITIES:
        if clean_detail and ("kde" in clean_detail.casefold() or "pencere" in clean_detail.casefold()):
            spoken = clean_detail.replace("(Polkit)", "").replace("  ", " ").strip()
            if prefix and spoken:
                first_word = spoken.split(None, 1)[0]
                if len(first_word) > 1 and first_word[0].isupper() and first_word[1].islower():
                    lead = "i" if spoken[0] == "İ" else ("ı" if spoken[0] == "I" else spoken[0].lower())
                    spoken = lead + spoken[1:]
                return f"{prefix}{spoken}"
            return spoken
        if clean_detail and "parola" not in clean_detail.casefold():
            spoken = clean_detail.replace("(Polkit)", "").replace("  ", " ").strip()
            return f"{prefix}devam etmek için sistem parolanızı girmeniz gerekiyor. {spoken}"
        return f"{prefix}devam etmek için sistem parolanızı girmeniz gerekiyor."
    if kind == "approval":
        combined_low = f"{clean_detail} {clean_summary}".casefold()
        if cap in ("files.delete", "files.delete_permanent") or (
            "kalıcı" in combined_low and "sil" in combined_low
        ):
            return f"{prefix}bu işlem dosyaların kalıcı olarak silinmesine neden olabilir. Onaylıyor musunuz?"
        ask_phrase = "onayını bekliyorum" if prefix else "onayınızı bekliyorum"
        if cap in ("files.trash", "files.trash_batch"):
            return f"{prefix}dosya silme işlemi için {ask_phrase}."
        if "parola" in combined_low or "polkit" in combined_low or "yetkilendirme" in combined_low:
            return f"{prefix}devam etmek için sistem parolanızı girmeniz gerekiyor."
        if clean_detail:
            return f"{prefix}{clean_detail} için {ask_phrase}."
        return f"{prefix}bu işlem için {ask_phrase}."
    return clean_detail


_TECHNICAL_TOOL_NAME_RE = re.compile(
    r"\b(?:desktop|system|web|browser|files|workspace|documents|office|packages|admin|video|agent|guardian|automation|memory|research|yaver|task|mcp)[._][a-z0-9_.-]+\b",
    re.IGNORECASE,
)

_DOMAIN_PROGRESS_FALLBACKS: dict[str, str] = {
    "desktop": "Ekranı kontrol ediyorum.",
    "system": "Sistem durumunu kontrol ediyorum.",
    "web": "İnternette bilgileri kontrol ediyorum.",
    "research": "Güncel kaynakları inceliyorum.",
    "browser": "Web sayfasını kontrol ediyorum.",
    "files": "Dosyaları kontrol ediyorum.",
    "workspace": "Çalışma alanını kontrol ediyorum.",
    "documents": "Belgeyi okuyorum.",
    "office": "Belgeyi hazırlıyorum.",
    "packages": "Paket bilgilerini kontrol ediyorum.",
    "admin": "Sistem ayarını kontrol ediyorum.",
    "video": "Medya içeriğini hazırlıyorum.",
    "agent": "Görevi düzenliyorum.",
    "guardian": "Güvenlik ve sağlık durumunu kontrol ediyorum.",
    "automation": "Otomasyon görevini kontrol ediyorum.",
    "memory": "Hafıza kayıtlarını kontrol ediyorum.",
}


def _is_mechanical_or_technical_progress(text: str) -> bool:
    s = " ".join(str(text or "").split()).strip()
    if not s:
        return True
    low = s.casefold()
    if any(
        tok in low
        for tok in (
            "işlem gerçekleştiriliyor",
            "çalıştırılıyor:",
            "(acp)",
            "dynamictools",
            "system prompt",
        )
    ):
        return True
    if _TECHNICAL_TOOL_NAME_RE.search(s):
        return True
    return False


def _sanitize_progress_note(raw: Any) -> str:
    txt = " ".join(str(raw or "").split()).strip()
    if not txt:
        return ""
    if any(bad in txt.casefold() for bad in ("sk-", "bearer ", "token=", "password", "system prompt", "dynamictools")):
        return ""
    if _is_mechanical_or_technical_progress(txt):
        return ""
    return txt[:140]


_LOOKING = frozenset((
    "desktop.capture_screen", "desktop.screenshot", "desktop.ocr_image", "desktop.inspect_region", "desktop.get_app_state",
    "desktop.get_tree_page", "desktop.read_window_text", "desktop.focused_window", "desktop.list_windows", "desktop.cursor_context",
    "desktop.running_apps", "browser.aria_snapshot", "browser.read_content", "browser.discover_elements", "browser.screenshot",
    "browser.verify_preview_images",
))
_WAITING = frozenset(("desktop.wait_for_change", "browser.wait_for"))
_PROGRESS_KINDS: dict[str, str] = {}


def progress_kind(text: str) -> str:
    """"look", "wait" or "act" for a sentence `friendly_tool_progress` gave; the model may have worded it, the kind is the tool's."""
    return _PROGRESS_KINDS.get(str(text or "").strip(), "act")


def friendly_tool_progress(capability: str, title_tr: str = "", params: dict[str, Any] | None = None) -> str:
    """Return a concise, calm, natural Turkish progress sentence for an actually running tool."""
    text = _tool_progress_text(capability, title_tr, params)
    cap = str(capability or "").strip()
    if len(_PROGRESS_KINDS) > 200:
        _PROGRESS_KINDS.clear()
    _PROGRESS_KINDS[text.strip()] = "look" if cap in _LOOKING else "wait" if cap in _WAITING else "act"
    return text


def _tool_progress_text(capability: str, title_tr: str, params: dict[str, Any] | None) -> str:
    cap = str(capability or "").strip()
    if cap in _POLKIT_PROGRESS_CAPABILITIES:
        return polkit_guidance_progress(cap, params)
    if isinstance(params, dict):
        note = _sanitize_progress_note(params.get("progress_tr"))
        if note:
            return note
    if cap in _TOOL_PROGRESS_MAP:
        if cap == "web.search" and isinstance(params, dict):
            q = str(params.get("query") or "").strip()
            if q and any(k in q.casefold() for k in ("fiyat", "price", "tl", "akakçe", "cimri")):
                return "İnternette güncel fiyatları araştırıyorum."
        if cap == "desktop.capture_screen" and isinstance(params, dict):
            if params.get("fresh") or params.get("wait_for_stable"):
                return "Güncel ekran görüntüsünü yeniden alıyorum."
        return _TOOL_PROGRESS_MAP[cap]
    clean_title = " ".join(str(title_tr or "").split()).strip()
    clean_title = re.sub(r"^(?:çalıştırılıyor|işlem gerçekleştiriliyor)\s*[:：-]?\s*", "", clean_title, flags=re.IGNORECASE).strip()
    if clean_title and not _is_mechanical_or_technical_progress(clean_title):
        clean_title = clean_title.rstrip(".…").strip()
        if clean_title:
            return f"{clean_title}…"
    domain = cap.split(".", 1)[0].split("_", 1)[0].casefold() if cap else ""
    if domain in _DOMAIN_PROGRESS_FALLBACKS:
        return _DOMAIN_PROGRESS_FALLBACKS[domain]
    return "Kontrol ediliyor…"


def order_sources_by_citation(sources, answer: str):
    """Put sources whose URL the answer cites first (in citation order); keep every other source after them."""
    import re as _re
    items = list(sources or [])

    def norm(url):
        return str(url or "").strip().rstrip("/").lower()

    cited = [norm(u) for u in _re.findall(r"https?://[^\s)\]>\"'`]+", str(answer or ""))]
    rank = {}
    for u in cited:
        rank.setdefault(u, len(rank))
    if not rank:
        return items
    keyed = [(rank.get(norm(s.get("url")) if isinstance(s, dict) else "", len(rank) + i), i, s)
             for i, s in enumerate(items)]
    return [s for _, _, s in sorted(keyed, key=lambda t: (t[0], t[1]))]

