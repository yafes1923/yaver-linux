"""What a written document has and has not been checked for.

"The file exists" says nothing about its code samples or how it looks, so each check is reported on its own.
Samples are only parsed here, never executed; running them belongs to the offline sandbox tool.
"""
from __future__ import annotations

import ast
import html
import re
import textwrap
import warnings
from typing import Any

_GUIDE_SUFFIXES = {".html", ".htm", ".md", ".markdown", ".bbcode", ".txt"}
_FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*([\w+#.-]*)[^\n]*\n(.*?)^[ \t]*\1[ \t]*$", re.M | re.S)
_HTML_RE = re.compile(r"<pre\b([^>]*)>(.*?)</pre>", re.I | re.S)
_BB_RE = re.compile(r"\[(code|php|python)(?:=([\w+-]+))?\](.*?)\[/\1\]", re.I | re.S)
_PYTHON_NAMES = {"python", "py", "python3"}
_PYTHON_HINT_RE = re.compile(r"^(?:from\s+[\w.]+\s+import\s|import\s+\w|def\s+\w+\(|class\s+\w+[(:])", re.M)


def code_samples(text: str, suffix: str) -> list[tuple[str, str]]:
    """(language, code) pairs; language is '' when the document does not say."""
    if suffix in (".html", ".htm"):
        found = []
        for attrs, body in _HTML_RE.findall(text):
            inner = re.match(r"\s*<code\b([^>]*)>", body, re.I)
            lang = re.search(r"(?:language|lang)-([\w+#-]+)", attrs + (inner[1] if inner else ""), re.I)
            found.append(((lang[1] if lang else "").casefold(), html.unescape(re.sub(r"<[^>]+>", "", body)).strip("\n")))
        return found
    found = [(lang.casefold(), body) for _mark, lang, body in _FENCE_RE.findall(text)]
    found += [((lang or ("python" if tag.casefold() == "python" else "")).casefold(), body.strip("\n"))
              for tag, lang, body in _BB_RE.findall(text)]
    return found


def document_checks(text: str, suffix: str, *, content_matches: bool) -> dict[str, Any]:
    checks: dict[str, Any] = {
        "file_tr": "dosya diskte var",
        "content_tr": "yazılan içerik geri okunup karşılaştırıldı" if content_matches else "içerik karşılaştırması başarısız",
    }
    suffix = suffix.casefold()
    if suffix not in _GUIDE_SUFFIXES:
        return checks
    if suffix in (".html", ".htm"):
        checks["preview_tr"] = "görünüm henüz denetlenmedi (`browser.open_local_preview`)"
    samples = [(lang, code) for lang, code in code_samples(text, suffix) if code.strip()]
    python = [code for lang, code in samples if lang in _PYTHON_NAMES or (not lang and _PYTHON_HINT_RE.search(code))]
    broken = []
    for number, code in enumerate(python, 1):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ast.parse(textwrap.dedent(code))
        except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
            broken.append(f"{number}. Python örneği, satır {getattr(exc, 'lineno', None) or '?'}")
    if broken:
        checks["sample_code_tr"] = "sözdizimi hatası: " + "; ".join(broken[:5])
        checks["sample_code_broken"] = True
    elif python:
        checks["sample_code_tr"] = (f"{len(python)} Python örneğinin sözdizimi geçerli, örnekler çalıştırılmadı "
                                    "(`system.verify_python_script` ile ağsız yalıtımda denenebilir)")
    elif samples:
        checks["sample_code_tr"] = f"{len(samples)} örnek kod çalıştırılmadı"
    return checks


def checks_note(checks: dict[str, Any]) -> str:
    """Short addition for the tool summary: only what is still open."""
    parts = [checks[k] for k in ("preview_tr", "sample_code_tr") if checks.get(k)]
    return f" Ayrı denetimler: {'; '.join(parts)}. Yapılmayan denetimi yapılmış gibi anlatma." if parts else ""
