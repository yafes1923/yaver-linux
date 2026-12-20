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
from html import escape
import json
import math
from pathlib import Path
import re
from typing import Any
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
        "comment": "#7a95ab" if is_blue else "#7A828E",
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
_ALLOWED_CHART_TYPES = frozenset({"bar", "horizontal_bar", "line", "pie", "donut", "progress"})
_NUMERIC_CELL_RE = re.compile(r'^[~≈<>+\-₺$€£%]?\s*\d[\d.,\s]*(?:\s*(?:%|GB|GiB|MB|MiB|KB|TB|GHz|MHz|W|°C|ms|sn|TL|USD|EUR|₺|\$|€))?$')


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
    if abs(value) >= 1_000_000:
        txt = f"{value:,.1f}".replace(",", ".")
    elif float(value).is_integer():
        txt = f"{int(value):,}".replace(",", ".")
    elif abs(value) >= 100:
        txt = f"{value:.1f}".replace(".", ",")
    else:
        txt = f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")
    return f"{txt} {unit}".strip() if unit else txt


def validate_chart_payload(raw_json: str) -> dict[str, Any] | None:
    """Strictly validate a `yaver-chart` JSON payload. Never executes code or accepts NaN/Inf."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    ctype = str(data.get("type") or data.get("chartType") or "bar").strip().lower()
    if ctype not in _ALLOWED_CHART_TYPES:
        ctype = "bar"
    title = str(data.get("title") or "").strip()[:140]
    subtitle = str(data.get("subtitle") or "").strip()[:200]
    unit = str(data.get("unit") or "").strip()[:24]

    raw_items = data.get("items") or data.get("data") or []
    if not isinstance(raw_items, list) or not raw_items:
        # Support `{labels: [...], values: [...]}` shorthand cleanly
        labels = data.get("labels")
        values = data.get("values")
        if isinstance(labels, list) and isinstance(values, list) and labels and len(labels) == len(values):
            raw_items = [{"label": l, "value": v} for l, v in zip(labels, values)]
        else:
            return None

    items: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items[:20]):
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or item.get("name") or f"Öğe {idx + 1}").strip()[:80]
        val = _safe_float(item.get("value"))
        if val is None:
            continue
        max_v = _safe_float(item.get("max"))
        tone = str(item.get("tone") or "").strip().lower()
        color_override = str(item.get("color") or "").strip()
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
            "displayValue": str(item.get("displayValue") or _format_num(val, unit))[:40],
            "color": color_override,
            "max": round(max_v, 4) if (max_v is not None and max_v > 0) else 0.0,
            "note": str(item.get("note") or "").strip()[:80],
        })

    if not items:
        return None

    values = [it["value"] for it in items]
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

    return {
        "type": "chart",
        "code": False,
        "text": "",
        "language": "",
        "chartType": ctype,
        "title": title or "Veri Grafiği",
        "subtitle": subtitle,
        "unit": unit,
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
    """Parse and validate a `jarvis-weather` structured forecast card payload."""
    try:
        data = json.loads(raw_json)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    location = str(data.get("location") or "").strip()[:120]
    horizon = str(data.get("horizon") or "").strip()[:80]
    provider = str(data.get("provider") or "").strip()[:60]
    cached = bool(data.get("cached", False))
    raw_cur = data.get("current") if isinstance(data.get("current"), dict) else {}
    current = {
        "temp": str(raw_cur.get("temp") or "").strip()[:32],
        "feelsLike": str(raw_cur.get("feelsLike") or "").strip()[:32],
        "condition": str(raw_cur.get("condition") or "").strip()[:64],
        "icon": str(raw_cur.get("icon") or "🌤️").strip()[:8],
        "wind": str(raw_cur.get("wind") or "").strip()[:32],
        "humidity": str(raw_cur.get("humidity") or "").strip()[:16],
    } if raw_cur else {}
    days: list[dict[str, Any]] = []
    for entry in (data.get("days") or [])[:16]:
        if not isinstance(entry, dict):
            continue
        day_lbl = str(entry.get("day") or "").strip()[:48]
        if not day_lbl:
            continue
        prob_val = entry.get("precipProb")
        try:
            prob_int = int(prob_val) if prob_val is not None else -1
        except (ValueError, TypeError):
            prob_int = -1
        try:
            snow_cm = round(float(entry.get("snowfallCm") or 0.0), 1)
        except (ValueError, TypeError):
            snow_cm = 0.0
        days.append({
            "day": day_lbl,
            "date": str(entry.get("date") or "").strip()[:16],
            "icon": str(entry.get("icon") or "🌤️").strip()[:8],
            "condition": str(entry.get("condition") or "").strip()[:64],
            "tempMin": str(entry.get("tempMin") or "").strip()[:24],
            "tempMax": str(entry.get("tempMax") or "—").strip()[:24],
            "precipProb": prob_int,
            "snowfallCm": snow_cm,
            "isSnow": bool(entry.get("isSnow", False)),
            "windMax": str(entry.get("windMax") or "").strip()[:32],
        })
    if not days and not current.get("temp"):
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
        "days": days,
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

        if lang_low in ("yaver-chart", "chart"):
            chart = validate_chart_payload(body) if closed else None
            if chart is not None:
                blocks.append(chart)
            elif streaming and not closed:
                blocks.append({
                    "type": "card",
                    "code": False,
                    "text": "",
                    "language": "",
                    "title": "Grafik hazırlanıyor…",
                    "subtitle": "Veriler akışla alınıyor.",
                    "tone": "info",
                    "badge": "Akış",
                    "summary": "",
                    "items": [],
                })
            elif body.strip():
                # Malformed chart JSON: safe plain fallback without crashing
                blocks.append({
                    "type": "markdown",
                    "code": False,
                    "language": "",
                    "text": "Grafik verisi doğrulanamadı; ham metin güvenli biçimde gösterildi:\n\n" + body[:800],
                })
        elif lang_low in ("jarvis-weather", "weather"):
            wcard = validate_weather_card_payload(body) if closed else None
            if wcard is not None:
                blocks.append(wcard)
            elif streaming and not closed:
                blocks.append({
                    "type": "card",
                    "code": False,
                    "text": "",
                    "language": "",
                    "title": "Hava durumu kartı hazırlanıyor…",
                    "subtitle": "",
                    "tone": "info",
                    "badge": "Akış",
                    "summary": "",
                    "items": [],
                })
        elif lang_low in ("yaver-card", "card"):
            card = validate_info_card_payload(body) if closed else None
            if card is not None:
                blocks.append(card)
            elif streaming and not closed:
                blocks.append({
                    "type": "card",
                    "code": False,
                    "text": "",
                    "language": "",
                    "title": "Özet kartı hazırlanıyor…",
                    "subtitle": "",
                    "tone": "info",
                    "badge": "Akış",
                    "summary": "",
                    "items": [],
                })
            elif body.strip():
                blocks.append({
                    "type": "markdown",
                    "code": False,
                    "language": "",
                    "text": body[:800],
                })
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

_SENSITIVE_PREVIEW_PARTS = frozenset({
    ".ssh", ".gnupg", ".aws", ".kube", ".codex", ".gemini", ".pki", "keyrings", "kwalletd",
})

_FILE_TYPE_LABELS = {
    ".pdf": "PDF Belgesi",
    ".docx": "Word Belgesi (DOCX)",
    ".odt": "OpenDocument Metin (ODT)",
    ".ods": "Hesap Tablosu (ODS)",
    ".odp": "Sunum (ODP)",
    ".xlsx": "Excel Tablosu (XLSX)",
    ".csv": "CSV Tablosu",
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


def _read_document_text_preview(path: Path) -> str:
    ext = path.suffix.lower()
    try:
        if ext in (".txt", ".md", ".markdown", ".csv", ".json", ".py", ".sh", ".yaml", ".yml"):
            raw = path.read_bytes()[:4096].decode("utf-8", errors="replace")
            lines = [ln.rstrip() for ln in raw.splitlines()[:8]]
            preview = "\n".join(lines).strip()
            return preview[:420] if command_preview_allowed(preview) else ""
        if ext == ".ods":
            with zipfile.ZipFile(path, "r") as zf:
                xml_bytes = zf.read("content.xml")[:200_000]
            root = ET.fromstring(xml_bytes)
            rows_out: list[str] = []
            for row in root.iter():
                if row.tag.endswith("}table-row"):
                    cells: list[str] = []
                    for cell in row:
                        if cell.tag.endswith("}table-cell"):
                            txt = "".join(t.text or "" for t in cell.iter() if t.tag.endswith("}p")).strip()
                            if txt:
                                cells.append(txt[:40])
                    if cells:
                        rows_out.append(" · ".join(cells[:5]))
                    if len(rows_out) >= 5:
                        break
            preview = "\n".join(rows_out)
            return preview[:420] if command_preview_allowed(preview) else ""
        if ext == ".docx":
            with zipfile.ZipFile(path, "r") as zf:
                xml_bytes = zf.read("word/document.xml")[:200_000]
            root = ET.fromstring(xml_bytes)
            paras: list[str] = []
            for p in root.iter():
                if p.tag.endswith("}p"):
                    txt = "".join(t.text or "" for t in p.iter() if t.tag.endswith("}t")).strip()
                    if txt:
                        paras.append(txt[:120])
                    if len(paras) >= 5:
                        break
            preview = "\n".join(paras)
            return preview[:420] if command_preview_allowed(preview) else ""
    except Exception:
        return ""
    return ""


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
    preview_image = ""
    preview_text = ""
    page_count = 0
    if ext == ".pdf":
        preview_image, page_count = _render_pdf_preview(p)
    elif ext in (".png", ".jpg", ".jpeg", ".webp"):
        preview_image = _render_local_image_preview(p)
    else:
        preview_text = _read_document_text_preview(p)

    return {
        "name": p.name,
        "title": title or p.name,
        "path": str(p),
        "folder": str(p.parent),
        "ext": ext.lstrip("."),
        "typeLabel": type_label,
        "sizeBytes": int(st.st_size),
        "sizeLabel": _human_size(st.st_size),
        "pageCount": page_count,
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

    def __init__(self, *, min_segment_chars: int = 24, max_segment_chars: int = 260) -> None:
        self._min = max(12, int(min_segment_chars))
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
        s = re.sub(r'(?m)^\s{0,3}#{1,6}\s+', '', s)
        s = re.sub(r'(?m)^\s*[-*+•]\s+', '', s)
        s = re.sub(r'(?m)^\s*>\s?', '', s)
        s = re.sub(r'[*_~]+', '', s)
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
                if lang in ("yaver-chart", "chart") and not self._mentioned_chart:
                    self._mentioned_chart = True
                    self._emit_clean("Verileri grafikte özetledim.", out)
                elif lang not in ("yaver-card", "card", "yaver-chart", "chart") and not self._mentioned_code:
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

    def _next_cut(self, text: str) -> int:
        """End of the first complete sentence or list line that is long enough to speak, or 0."""
        cuts = [m.end() for m in _SENTENCE_BOUNDARY_RE.finditer(text)
                if not _DOT_INSIDE_SENTENCE_RE.search(text[:m.start()])]
        start = 0
        while (nl := text.find("\n", start)) >= 0:
            if _LIST_OR_HEADING_RE.match(text[start:nl]) or _LIST_OR_HEADING_RE.match(text[nl + 1:]):
                cuts.append(nl + 1)
            start = nl + 1
        return min((c for c in cuts if len(text[:c].rstrip()) >= self._min), default=0)

    def _drain_sentences(self, text: str, out: list[str], *, final: bool) -> str:
        cur = text
        while cur:
            para = cur.find("\n\n")
            cut = self._next_cut(cur if para < 0 else cur[:para + 1])
            if not cut and para >= 0:
                cut = para + 2  # a paragraph break always flushes
            if cut:
                self._emit_clean(cur[:cut], out)
                cur = cur[cut:].lstrip()
                continue

            # No boundary for a long time: split at a comma if there is one, else between words.
            if len(cur) >= self._max:
                window = cur[:self._max]
                cut = max(window.rfind(mark) + 1 for mark in (", ", "; ", ": "))
                if cut <= self._min:
                    cut = window.rfind(" ")
                if cut > self._min:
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
    "system.coredump_inspect": "Son çökme kayıtlarını analiz ediyorum.",
    "system.diagnose_hardware_audio_gpu": "Donanım, ses ve ekran kartı durumunu tanılıyorum.",
    "system.verify_python_script": "Betiği yalıtılmış ortamda doğruluyorum.",
    "system.verify_gui_app": "Arayüz uygulamasını açıp doğruluyorum.",
    "packages.software_inventory": "Kurulu yazılım ve paket bilgilerini kontrol ediyorum.",
    "packages.discover_sources": "Yazılım kaynaklarını ve paket seçeneklerini araştırıyorum.",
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


def _sanitize_progress_note(raw: Any) -> str:
    txt = " ".join(str(raw or "").split()).strip()
    if not txt:
        return ""
    if any(bad in txt.casefold() for bad in ("sk-", "bearer ", "token=", "password", "system prompt", "dynamictools")):
        return ""
    return txt[:140]


def friendly_tool_progress(capability: str, title_tr: str = "", params: dict[str, Any] | None = None) -> str:
    """Return a concise, honest Turkish progress sentence for an actually running tool."""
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
    if title_tr:
        return f"{title_tr}…"
    return "İsteğini işliyorum…"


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

