"""Safe Archive, Document/PDF Export, and Spreadsheet Service for Yaver Linux.

Design & Safety:
- Operates strictly within `FileOperationService` path-safety boundaries (no traversal, no symlinks,
  no sensitive directories, no silent overwrites).
- Archives: `.zip` and `.tar.gz` creation, listing, and Zip-Slip-safe extraction (compatible with KDE Ark).
- Documents & PDF export: creates Markdown/HTML/plain documents and exports genuine valid PDFs using
  `PySide6.QtGui.QTextDocument` + `QPdfWriter` (works natively even without LibreOffice installed),
  independently verified with `%PDF-` header check and `/usr/bin/pdftotext`.
- Spreadsheets: creates `.csv` or OpenDocument `.ods` spreadsheets with real headers, rows, and
  `SUM`/`AVERAGE`/`MIN`/`MAX` calculations, independently re-parsed from disk for verification.
"""
from __future__ import annotations

import csv
import base64
import html
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
from typing import Any
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape
import zipfile

from ..security import PolicyError, require_normal_user
from .contracts import CapabilitySpec, RiskLevel
from .files import FileOperationService, format_bytes_tr
from .registry import CapabilityRegistry

MAX_ARCHIVE_MEMBERS = 500
MAX_ARCHIVE_EXTRACT_BYTES = 128 * 1024 * 1024  # 128 MiB cap


def _extract_pdf_text(pdf_path: Path) -> str:
    pdftotext = Path("/usr/bin/pdftotext")
    if not pdftotext.is_file():
        return ""
    try:
        proc = subprocess.run(
            [str(pdftotext), str(pdf_path), "-"],
            capture_output=True,
            text=True,
            timeout=6.0,
            check=False,
        )
        # Form feeds separate pages: stripping them would renumber a document that starts with a picture page.
        text = proc.stdout or ""
        return text if proc.returncode == 0 and text.strip() else ""
    except (OSError, subprocess.SubprocessError):
        return ""


_SEMANTIC_BLOCKS = ("section", "article", "header", "footer", "main", "figure", "figcaption", "aside", "nav")


def _qt_page_structure(markup: str) -> str:
    """Make page breaks written for browsers work in Qt's rich-text engine (2026-12-13 live PDF).

    * Qt ignores HTML5 block elements such as <section>; their class-based page breaks were lost. They become
      <div> with the same attributes.
    * ``page-break-after:always`` on a repeated class leaves a blank last page in Qt. Such rules turn into
      ``page-break-before:always``. Qt also ignores ``:first-child``, so the first element of any class with a
      before-break opts out inline: one page per block, no blank first or last page.
    """
    names = "|".join(_SEMANTIC_BLOCKS)
    markup = re.sub(rf"<({names})(\s[^>]*)?>", lambda m: f"<div{m.group(2) or ''}>", markup, flags=re.IGNORECASE)
    markup = re.sub(rf"</({names})\s*>", "</div>", markup, flags=re.IGNORECASE)

    after_classes: list[str] = []

    def _style_block(m: re.Match[str]) -> str:
        def _rule(r: re.Match[str]) -> str:
            selector, body = r.group(1), r.group(2)
            if not re.search(r"page-break-(?:after|before)\s*:\s*always", body, re.IGNORECASE):
                return r.group(0)
            simple = re.fullmatch(r"\s*(?:div|section|article)?\.([A-Za-z0-9_-]+)\s*", selector)
            if not simple:
                return r.group(0)
            # Qt has no :first-child, so a break before the first such block would open with a blank page.
            after_classes.append(simple.group(1))
            body = re.sub(r"page-break-after\s*:\s*always", "page-break-before:always", body, flags=re.IGNORECASE)
            return f"{selector}{{{body}}}"
        return m.group(1) + re.sub(r"([^{}]+)\{([^{}]*)\}", _rule, m.group(2)) + m.group(3)

    markup = re.sub(r"(<style[^>]*>)(.*?)(</style>)", _style_block, markup, flags=re.IGNORECASE | re.DOTALL)
    for name in dict.fromkeys(after_classes):
        pattern = re.compile(rf'<([a-z0-9]+)(\s[^>]*?\bclass\s*=\s*"(?:[^"]*\s)?{re.escape(name)}(?:\s[^"]*)?"[^>]*)>',
                             re.IGNORECASE)
        first = pattern.search(markup)
        if not first:
            continue
        before = markup[:first.start()]
        before = re.sub(r"<style[^>]*>.*?</style>|<head[^>]*>.*?</head>", "", before, flags=re.IGNORECASE | re.DOTALL)
        if re.search(r"<img\b", before, re.IGNORECASE) or re.sub(r"<[^>]+>|&nbsp;", "", before).strip():
            continue  # content already precedes it, so its break is a real one
        tag, attrs = first.group(1), first.group(2)
        if re.search(r'\bstyle\s*=\s*"', attrs, re.IGNORECASE):
            attrs = re.sub(r'(\bstyle\s*=\s*")', r"\1page-break-before:auto;", attrs, count=1, flags=re.IGNORECASE)
        else:
            attrs += ' style="page-break-before:auto"'
        markup = markup[:first.start()] + f"<{tag}{attrs}>" + markup[first.end():]
    return markup


def _prepare_html_for_qt_pdf(html_body: str) -> tuple[str, int]:
    """Convert inline <svg> blocks to 2x HiDPI PNG data URIs and normalize CSS linear-gradients for QTextDocument.

    Qt's QTextDocument silently strips inline <svg> tags (dumping inner <text> as raw prose) and
    ignores CSS linear-gradient() backgrounds (causing white-on-white invisible headers).
    """
    import base64
    processed = str(html_body or "")

    # 0. Qt writes link targets into PDF literal strings without escaping "(", ")" or "\". A source URL such
    # as Wikimedia's "File:..._(cropped).jpg" then left an unterminated string and a syntactically broken
    # PDF (2026-12-13 live). Percent-encoding keeps the same URL and a valid file.
    def _href_repl(m: re.Match[str]) -> str:
        value = m.group(2).replace("\\", "%5C").replace("(", "%28").replace(")", "%29")
        return f"{m.group(1)}{value}{m.group(3)}"

    processed = re.sub(r'(<a\b[^>]*?\bhref\s*=\s*")([^"]*)(")', _href_repl, processed, flags=re.IGNORECASE)
    processed = re.sub(r"(<a\b[^>]*?\bhref\s*=\s*')([^']*)(')", _href_repl, processed, flags=re.IGNORECASE)
    processed = _qt_page_structure(processed)

    # 1. Replace CSS linear-gradient(...) backgrounds with solid fallback background-color using first hex/rgb color
    def _grad_repl(m: re.Match[str]) -> str:
        full = m.group(0)
        hex_m = re.search(r"#[0-9a-fA-F]{3,8}", full)
        if hex_m:
            return f"background-color: {hex_m.group(0)}"
        return "background-color: #1e293b"

    processed = re.sub(
        r"background(?:-image)?\s*:\s*linear-gradient\([^;{}]+\)",
        _grad_repl,
        processed,
        flags=re.IGNORECASE,
    )

    # 2. Rasterize inline <svg ...>...</svg> into crisp 2x HiDPI PNG <img> elements via QtSvg
    svg_count = 0
    svg_re = re.compile(r"<svg\b[^>]*>.*?</svg>", re.IGNORECASE | re.DOTALL)
    matches = list(svg_re.finditer(processed))
    if not matches:
        return processed, 0

    try:
        from PySide6.QtCore import QBuffer, QByteArray, QCoreApplication, QIODevice, QRectF
        from PySide6.QtGui import QGuiApplication, QImage, QPainter
        from PySide6.QtSvg import QSvgRenderer

        if not isinstance(QCoreApplication.instance(), QGuiApplication):
            return processed, 0

        def _svg_to_img(m: re.Match[str]) -> str:
            nonlocal svg_count
            svg_text = m.group(0)
            renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
            if not renderer.isValid():
                return svg_text
            dsz = renderer.defaultSize()
            w = max(240, min(1200, int(dsz.width() or 720)))
            h = max(120, min(900, int(dsz.height() or 360)))
            # Fit cleanly onto A4 content width (~620 logical px at 150dpi) while rendering at 2x sharpness
            disp_w = min(620, w)
            disp_h = max(100, int(round(h * (disp_w / max(1, w)))))
            scale = 2
            img = QImage(disp_w * scale, disp_h * scale, QImage.Format.Format_ARGB32)
            img.fill(0xFFFFFFFF)
            painter = QPainter(img)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            renderer.render(painter, QRectF(0, 0, disp_w * scale, disp_h * scale))
            painter.end()
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            ok = img.save(buf, "PNG")
            raw = bytes(buf.data())
            buf.close()
            if not ok or not raw:
                return svg_text
            svg_count += 1
            b64 = base64.b64encode(raw).decode("ascii")
            return f'<p style="text-align:center;margin:10px 0;"><img src="data:image/png;base64,{b64}" width="{disp_w}" height="{disp_h}" /></p>'

        processed = svg_re.sub(_svg_to_img, processed)
    except Exception:
        pass
    return processed, svg_count


def _tidy_layout(doc) -> None:
    """What Qt's HTML import gets wrong in print: tables without inner space, and line spacing applied to pictures."""
    from PySide6.QtGui import QTextBlockFormat, QTextCursor, QTextFormat, QTextTable

    block = doc.begin()
    while block.isValid():
        # "line-height: 1.45" also makes a picture's line 1.45 times its height: a gap below it, and a picture that
        # fits the page is cut in two and printed on both.
        if any(f.format.isImageFormat() for f in block.textFormats()):
            cursor = QTextCursor(block)
            fmt = QTextBlockFormat()
            fmt.setLineHeight(100, QTextBlockFormat.LineHeightTypes.SingleHeight.value)
            cursor.mergeBlockFormat(fmt)
        block = block.next()
    pending = [doc.rootFrame()]
    while pending:
        frame = pending.pop()
        pending.extend(frame.childFrames())
        if not isinstance(frame, QTextTable) or frame.columns() < 2:
            continue
        fmt = frame.format()
        if fmt.topMargin() <= 0:
            fmt.setTopMargin(8)
        if fmt.bottomMargin() <= 0:
            fmt.setBottomMargin(10)
        frame.setFormat(fmt)
        room = fmt.cellPadding() if fmt.cellPadding() > 0 else 5
        for row in range(min(frame.rows(), 2000)):
            for column in range(frame.columns()):
                cell = frame.cellAt(row, column)
                if cell.row() != row or cell.column() != column:
                    continue  # part of a merged cell
                own = cell.format().toTableCellFormat()
                # "padding: 6pt" arrives as an explicit zero, which also switches the table's own padding off.
                if own.leftPadding() <= 0 and own.topPadding() <= 0 and (
                        fmt.cellPadding() <= 0 or own.hasProperty(QTextFormat.Property.TableCellLeftPadding)):
                    own.setPadding(room)
                    cell.setFormat(own)


def _print_html(html_body: str, output_pdf: Path) -> None:
    from PySide6.QtCore import QMarginsF
    from PySide6.QtGui import QPageLayout, QPageSize, QPdfWriter, QTextDocument

    prepared_html, _ = _prepare_html_for_qt_pdf(html_body)
    writer = QPdfWriter(str(output_pdf))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    # QTextDocument.print_ adds its own 2 cm around the text and the page number; a margin here would come on top of it.
    writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    writer.setResolution(150)
    doc = QTextDocument()
    doc.setHtml(prepared_html)
    _tidy_layout(doc)
    doc.print_(writer)


def _render_html_to_pdf(html_body: str, output_pdf: Path) -> None:
    """Render HTML into a valid PDF file using PySide6 QTextDocument + QPdfWriter.

    Automatically rasterizes inline <svg> diagrams/charts to crisp 2x PNG images and normalizes
    CSS linear-gradient backgrounds so QTextDocument renders rich visual reports accurately.
    """
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QGuiApplication

    if not isinstance(QCoreApplication.instance(), QGuiApplication):
        import sys
        code = (
            "import sys; from pathlib import Path; "
            "from PySide6.QtGui import QGuiApplication; "
            "from yaver_linux.agent.documents import _print_html; "
            "app = QGuiApplication([]); "
            "_print_html(sys.stdin.read(), Path(sys.argv[1]))"
        )
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
        proc = subprocess.run(
            [sys.executable, "-c", code, str(output_pdf)],
            input=html_body,
            text=True,
            capture_output=True,
            env=env,
            timeout=20.0,
            check=False,
        )
        if proc.returncode != 0 or not output_pdf.is_file():
            raise PolicyError(f"PDF oluşturulamadı (alt süreç kod {proc.returncode}).")
        return

    _print_html(html_body, output_pdf)


def _render_inline_markdown(text: str) -> str:
    """Safely render inline Markdown (bold, italic, inline code, links) with HTML escaping."""
    escaped = html.escape(text)
    # Inline code first so formatting inside backticks is preserved literally
    code_slots: list[str] = []

    def _stash_code(m: re.Match[str]) -> str:
        code_slots.append(f"<code>{m.group(1)}</code>")
        return f"\x00CODE{len(code_slots) - 1}\x00"

    escaped = re.sub(r"`([^`]+)`", _stash_code, escaped)
    # Markdown links [label](https://...)
    def _link_repl(m: re.Match[str]) -> str:
        label = m.group(1)
        href = m.group(2).strip()
        if href.startswith(("https://", "http://")):
            return f'<a href="{href}">{label}</a>'
        return label

    # One level of balanced parentheses belongs to the URL (Wikimedia "File:..._(cropped).jpg").
    escaped = re.sub(r"\[([^\]]+)\]\((https?://(?:[^()\s]|\([^()\s]*\))+)\)", _link_repl, escaped)
    # Bare URLs not already inside href="..."
    escaped = re.sub(
        r'(?<!href=")(?<!>)(https?://[^\s<>"\')]+)',
        r'<a href="\1">\1</a>',
        escaped,
    )
    # Bold (**text**) and italic (*text*)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)
    for idx, snippet in enumerate(code_slots):
        escaped = escaped.replace(f"\x00CODE{idx}\x00", snippet)
    return escaped


def _is_table_separator(line: str) -> bool:
    s = line.strip()
    if "|" not in s:
        return False
    cells = [c.strip() for c in s.strip("|").split("|")]
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", c) for c in cells)


def _split_table_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _document_figure(kind: str, raw: str) -> str:
    """Render bounded semantic figures using the existing PDF SVG pipeline."""
    if kind == "jarvis-flow":
        try:
            steps = json.loads(raw)
        except ValueError:
            steps = None
        if not (isinstance(steps, list) and 2 <= len(steps) <= 8
                and all(isinstance(step, str) and 0 < len(step) <= 70 for step in steps)):
            raise PolicyError("jarvis-flow için 2–8 kısa adım metni içeren JSON dizisi gerekli.")
        rows = []
        for index, step in enumerate(steps):
            y = 52 * index
            rows.append(f'<rect x="18" y="{y + 4}" width="584" height="36" rx="5" fill="#e7effb"/>'
                        f'<text x="30" y="{y + 27}" fill="#142b52">{index + 1}. {html.escape(step)}</text>')
            if index < len(steps) - 1:
                rows.append(f'<path d="M310 {y + 41} v9 m-4 -4 l4 4 l4 -4" stroke="#27568b" fill="none"/>')
    else:
        from ..rich_content import validate_chart_payload
        chart = validate_chart_payload(raw)
        if not chart or chart["chartType"] != "bar":
            raise PolicyError("PDF yaver-chart için sayısal verili bar grafiği gerekli.")
        rows = [f'<text x="18" y="20" fill="#142b52">{html.escape(chart["title"])}</text>']
        steps = chart["items"]
        for index, item in enumerate(steps):
            y = 30 + index * 52
            origin = 305 if chart["hasNegative"] else 20
            width = round(item["ratio"] * (280 if chart["hasNegative"] else 560), 1)
            x = origin - width if item["value"] < 0 else origin
            caption = html.escape(f'{item["label"]} · {item["displayValue"]}')
            rows.append(f'<text x="20" y="{y + 15}" fill="#142b52">{caption}</text>'
                        f'<rect x="{x}" y="{y + 20}" width="{width}" height="14" fill="{item["color"]}"/>')
    height = 52 * len(steps) + 32
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="620" height="{height}" font-size="14">{"".join(rows)}</svg>'


def _markdown_to_simple_html(title: str, body: str, *, image=None) -> str:
    """Convert Markdown text into clean, styled A4-ready HTML without duplicating the document title."""
    raw_lines = body.splitlines()
    clean_title = (title or "").strip()

    # Prevent duplicate H1 title when body already starts with a matching or primary `# Heading`
    first_nonempty_idx = next((i for i, ln in enumerate(raw_lines) if ln.strip()), None)
    emit_top_title = bool(clean_title)
    if first_nonempty_idx is not None:
        first_line = raw_lines[first_nonempty_idx].strip()
        if first_line.startswith("# "):
            body_h1 = first_line[2:].strip()
            if not clean_title or body_h1.casefold() == clean_title.casefold() or len(body_h1) >= 3:
                # Use the body's H1 as the single canonical title instead of printing two H1s!
                emit_top_title = False

    blocks: list[str] = []
    if emit_top_title:
        blocks.append(f"<h1>{html.escape(clean_title)}</h1>")

    i = 0
    n = len(raw_lines)
    in_ul = False
    in_ol = False
    in_code = False
    code_buf: list[str] = []
    figure = ""
    figure_blocks: set[int] = set()

    def _close_lists() -> None:
        nonlocal in_ul, in_ol
        if in_ul:
            blocks.append("</ul>")
            in_ul = False
        if in_ol:
            blocks.append("</ol>")
            in_ol = False

    while i < n:
        raw = raw_lines[i]
        s = raw.strip()

        if s.startswith("```"):
            _close_lists()
            if not in_code:
                in_code = True
                code_buf = []
                figure = s[3:].strip()
            else:
                in_code = False
                content = "\n".join(code_buf)
                if figure in ("yaver-chart", "jarvis-flow"):
                    blocks.append(_document_figure(figure, content))
                else:
                    blocks.append(f"<pre><code>{html.escape(content)}</code></pre>")
                code_buf = []
            i += 1
            continue
        if in_code:
            code_buf.append(raw)
            i += 1
            continue

        if not s:
            _close_lists()
            i += 1
            continue

        picture = re.fullmatch(r"!\[([^\]]{0,240})\]\(([^()\r\n]{1,400})\)", s) if image else None
        if picture:
            _close_lists()
            blocks.append(image(picture[1], picture[2].strip()))
            figure_blocks.add(len(blocks) - 1)
            i += 1
            continue

        # Markdown pipe table detection
        if "|" in s and i + 1 < n and _is_table_separator(raw_lines[i + 1]):
            _close_lists()
            headers = _split_table_row(s)
            i += 2
            table_rows: list[list[str]] = []
            while i < n and raw_lines[i].strip() and "|" in raw_lines[i]:
                table_rows.append(_split_table_row(raw_lines[i]))
                i += 1
            thead = "".join(f"<th>{_render_inline_markdown(h)}</th>" for h in headers)
            tbody_parts: list[str] = []
            for r_idx, row_cells in enumerate(table_rows):
                padded = row_cells + [""] * max(0, len(headers) - len(row_cells))
                row_cls = ' class="alt"' if r_idx % 2 == 1 else ""
                tds = "".join(f"<td>{_render_inline_markdown(c)}</td>" for c in padded[: len(headers)])
                tbody_parts.append(f"<tr{row_cls}>{tds}</tr>")
            blocks.append(
                f'<table cellpadding="6" cellspacing="0"><thead><tr>{thead}</tr></thead><tbody>{"".join(tbody_parts)}</tbody></table>'
            )
            continue

        if re.fullmatch(r"[-*_]{3,}", s):
            _close_lists()
            blocks.append("<hr/>")
            i += 1
            continue

        if s.startswith("### "):
            _close_lists()
            blocks.append(f"<h3>{_render_inline_markdown(s[4:].strip())}</h3>")
            i += 1
            continue
        if s.startswith("## "):
            _close_lists()
            blocks.append(f"<h2>{_render_inline_markdown(s[3:].strip())}</h2>")
            i += 1
            continue
        if s.startswith("# "):
            _close_lists()
            blocks.append(f"<h1>{_render_inline_markdown(s[2:].strip())}</h1>")
            i += 1
            continue

        if s.startswith("> "):
            _close_lists()
            quote_lines = [s[2:].strip()]
            i += 1
            while i < n and raw_lines[i].strip().startswith("> "):
                quote_lines.append(raw_lines[i].strip()[2:].strip())
                i += 1
            blocks.append(f"<blockquote>{_render_inline_markdown(' '.join(quote_lines))}</blockquote>")
            continue

        if s.startswith(("- ", "• ", "* ")):
            if in_ol:
                blocks.append("</ol>")
                in_ol = False
            if not in_ul:
                blocks.append("<ul>")
                in_ul = True
            blocks.append(f"<li>{_render_inline_markdown(s[2:].strip())}</li>")
            i += 1
            continue

        m_ol = re.match(r"^([0-9]{1,9})[.)]\s+(.+)$", s)
        if m_ol:
            if in_ul:
                blocks.append("</ul>")
                in_ul = False
            if not in_ol:
                start = int(m_ol.group(1))
                blocks.append("<ol>" if start == 1 else f'<ol start="{start}">')
                in_ol = True
            blocks.append(f"<li>{_render_inline_markdown(m_ol.group(2).strip())}</li>")
            i += 1
            continue

        _close_lists()
        blocks.append(f"<p>{_render_inline_markdown(s)}</p>")
        i += 1

    _close_lists()
    if in_code and code_buf:
        blocks.append(f"<pre><code>{html.escape(chr(10).join(code_buf))}</code></pre>")

    # Illustrated sections (a heading with its own picture, e.g. one news item each) start on a fresh page
    # from the second one on: Qt cannot keep a heading with the following image, which stranded headings at
    # page bottoms and pushed images to the next page (2026-12-13 live). Plain text sections flow as before.
    section_starts = [k for k, b in enumerate(blocks) if b.startswith("<h2>")]
    illustrated = [k for n_, k in enumerate(section_starts)
                   if any(k < f < (section_starts[n_ + 1] if n_ + 1 < len(section_starts) else len(blocks))
                          for f in figure_blocks)]
    if len(illustrated) >= 3:
        for k in illustrated[1:]:
            blocks[k] = '<h2 style="page-break-before:always">' + blocks[k][len("<h2>"):]

    css = (
        "body{font-family:'Noto Sans','DejaVu Sans',sans-serif;font-size:10pt;line-height:1.45;color:#1a2230;}"
        "h1{font-size:17pt;font-weight:700;color:#102a43;border-bottom:2px solid #2b6cb0;padding-bottom:6pt;margin:0 0 12pt 0;}"
        "h2{font-size:13pt;font-weight:700;color:#1e3a5f;margin:14pt 0 6pt 0;border-bottom:1px solid #d9e2ec;padding-bottom:3pt;}"
        "h3{font-size:11pt;font-weight:700;color:#243b53;margin:10pt 0 4pt 0;}"
        "p{margin:4pt 0 6pt 0;}"
        "ul,ol{margin:4pt 0 8pt 14pt;padding-left:6pt;}"
        "li{margin:2.5pt 0;}"
        "table{width:100%;border-collapse:collapse;margin:8pt 0 12pt 0;font-size:9pt;}"
        "th{background-color:#1e3a5f;color:#ffffff;font-weight:700;text-align:left;padding:6pt 7pt;border:1px solid #1e3a5f;}"
        "td{padding:5.5pt 7pt;border:1px solid #cbd5e1;vertical-align:top;}"
        "tr.alt td{background-color:#f4f7fb;}"
        "code{font-family:'DejaVu Sans Mono',monospace;font-size:9pt;background-color:#eef2f7;padding:1pt 3pt;}"
        "pre{font-family:'DejaVu Sans Mono',monospace;font-size:8.5pt;background-color:#f4f6f9;border:1px solid #d9e2ec;padding:7pt;margin:6pt 0 10pt 0;}"
        "blockquote{border-left:3px solid #2b6cb0;background-color:#f0f5fa;padding:6pt 10pt;margin:8pt 0;color:#243b53;}"
        "a{color:#1d4ed8;text-decoration:underline;}"
        "hr{border:none;border-top:1px solid #cbd5e1;margin:10pt 0;}"
    )
    return f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>{css}</style></head><body>{''.join(blocks)}</body></html>"


def _build_ods_bytes(sheet_name: str, headers: list[str], rows: list[list[Any]], summary_row: list[Any] | None = None) -> bytes:
    """Build a standards-compliant, styled OpenDocument Spreadsheet (.ods) readable by OnlyOffice/LibreOffice."""
    def cell_xml(val: Any, *, is_header: bool = False) -> str:
        style_attr = ' table:style-name="ce_header"' if is_header else ' table:style-name="ce_body"'
        if isinstance(val, dict) and "formula" in val:
            num = float(val["value"])
            formula = xml_escape(str(val["formula"]), {'"': "&quot;"})
            return (
                f'<table:table-cell{style_attr} office:value-type="float" office:value="{num}" '
                f'table:formula="of:={formula}"><text:p>{num:g}</text:p></table:table-cell>'
            )
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return (
                f'<table:table-cell{style_attr} office:value-type="float" office:value="{val}">'
                f'<text:p>{val:g}</text:p></table:table-cell>'
            )
        raw_s = str(val)
        s = xml_escape(raw_s)
        if not is_header and raw_s.startswith(("https://", "http://")) and " " not in raw_s:
            href = xml_escape(raw_s, {'"': "&quot;"})
            return (
                f'<table:table-cell{style_attr} office:value-type="string">'
                f'<text:p><text:a xlink:type="simple" xlink:href="{href}">{s}</text:a></text:p></table:table-cell>'
            )
        return f'<table:table-cell{style_attr} office:value-type="string"><text:p>{s}</text:p></table:table-cell>'

    # Compute readable column widths based on header & cell content length (bounded 2.8cm..11cm)
    col_count = len(headers) if headers else (len(rows[0]) if rows else 0)
    col_styles: list[str] = []
    col_defs: list[str] = []
    for c_idx in range(col_count):
        max_len = len(str(headers[c_idx])) if c_idx < len(headers) else 8
        for r in rows:
            if c_idx < len(r):
                max_len = max(max_len, len(str(r[c_idx])))
        width_cm = max(2.8, min(11.0, round(max_len * 0.23 + 0.9, 2)))
        col_styles.append(
            f'<style:style style:name="co_{c_idx}" style:family="table-column">'
            f'<style:table-column-properties style:column-width="{width_cm}cm"/></style:style>'
        )
        col_defs.append(f'<table:table-column table:style-name="co_{c_idx}"/>')

    xml_rows: list[str] = []
    if headers:
        xml_rows.append("<table:table-row>" + "".join(cell_xml(h, is_header=True) for h in headers) + "</table:table-row>")
    for r in rows:
        xml_rows.append("<table:table-row>" + "".join(cell_xml(c) for c in r) + "</table:table-row>")
    if summary_row:
        xml_rows.append("<table:table-row>" + "".join(cell_xml(c, is_header=True) for c in summary_row) + "</table:table-row>")

    auto_styles = (
        "<office:automatic-styles>"
        + "".join(col_styles)
        + '<style:style style:name="ce_header" style:family="table-cell">'
          '<style:table-cell-properties fo:background-color="#1e3a5f" fo:wrap-option="wrap"/>'
          '<style:text-properties fo:color="#ffffff" fo:font-weight="bold"/>'
          "</style:style>"
        + '<style:style style:name="ce_body" style:family="table-cell">'
          '<style:table-cell-properties fo:wrap-option="wrap"/>'
          "</style:style>"
        + "</office:automatic-styles>"
    )

    content_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content '
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
        'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
        'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" '
        'xmlns:of="urn:oasis:names:tc:opendocument:xmlns:of:1.2" '
        'office:version="1.2">'
        + auto_styles
        + "<office:body><office:spreadsheet>"
        f'<table:table table:name="{xml_escape(sheet_name)}">'
        + "".join(col_defs)
        + "".join(xml_rows)
        + "</table:table></office:spreadsheet></office:body></office:document-content>"
    )
    manifest_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
        '<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.spreadsheet"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
        "</manifest:manifest>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet", compress_type=zipfile.ZIP_STORED)
        zf.writestr("content.xml", content_xml.encode("utf-8"))
        zf.writestr("META-INF/manifest.xml", manifest_xml.encode("utf-8"))
    return buf.getvalue()


def _docx_runs(text: str) -> str:
    """Inline **bold** and *italic* as WordprocessingML runs (everything else is literal text)."""
    from xml.sax.saxutils import escape
    out = []
    for part in re.split(r"(\*\*[^*]+\*\*|\*[^*\s][^*]*\*)", text):
        if not part:
            continue
        props = ""
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            part, props = part[2:-2], "<w:rPr><w:b/></w:rPr>"
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            part, props = part[1:-1], "<w:rPr><w:i/></w:rPr>"
        part = part.replace("`", "")
        out.append(f'<w:r>{props}<w:t xml:space="preserve">{escape(part)}</w:t></w:r>')
    return "".join(out)


def _write_docx(title: str, content: str, dst: Path) -> None:
    """Write a minimal, valid Office Open XML document (headings, lists, tables as rows, paragraphs)
    with the standard library only; Word, ONLYOFFICE and LibreOffice open it."""
    def para(text: str, style: str = "", indent: int = 0) -> str:
        ppr = ""
        if style or indent:
            ppr = "<w:pPr>" + (f'<w:pStyle w:val="{style}"/>' if style else "") + (
                f'<w:ind w:left="{indent}" w:hanging="280"/>' if indent else "") + "</w:pPr>"
        return f"<w:p>{ppr}{_docx_runs(text)}</w:p>"

    def table(rows: list[list[str]]) -> str:
        width = max(len(r) for r in rows)
        col = max(1, 9638 // width)
        border = "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="A0A0A0"/>'
                         for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
        out = [f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{border}</w:tblBorders>'
               '<w:tblCellMar><w:left w:w="80" w:type="dxa"/><w:right w:w="80" w:type="dxa"/></w:tblCellMar></w:tblPr>'
               '<w:tblGrid>' + f'<w:gridCol w:w="{col}"/>' * width + '</w:tblGrid>']
        for n, cells in enumerate(rows):
            cells = cells + [""] * (width - len(cells))
            text = (lambda c: f"**{c}**" if c and not c.startswith("**") else c) if n == 0 else (lambda c: c)
            out.append("<w:tr>" + "".join(
                f'<w:tc><w:tcPr><w:tcW w:w="{col}" w:type="dxa"/></w:tcPr>{para(text(c))}</w:tc>' for c in cells)
                + "</w:tr>")
        return "".join(out) + "</w:tbl>"

    body = [para(title, "Title")] if title and not re.match(r"#\s", content.lstrip()) else []
    rows: list[list[str]] = []
    for raw in content.splitlines() + [""]:
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith("|"):
            if not re.fullmatch(r"\|?[\s:|-]*-{3,}[\s:|-]*", stripped):  # skip the |---| separator
                rows.append([c.strip() for c in stripped.strip("|").split("|")])
            continue
        if rows:
            body.append(table(rows))
            body.append("<w:p/>")
            rows = []
        if not stripped or stripped.startswith("```") or re.fullmatch(r"[-*_]{3,}", stripped):
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            level = len(heading.group(1))
            body.append(para(heading.group(2), "Title" if level == 1 and not body else f"Heading{min(level, 3)}"))
            continue
        bullet = re.match(r"^[-*+]\s+(.*)$", stripped)
        numbered = re.match(r"^(\d+)[.)]\s+(.*)$", stripped)
        if bullet:
            body.append(para("• " + bullet.group(1), indent=560))
        elif numbered:
            body.append(para(f"{numbered.group(1)}. {numbered.group(2)}", indent=560))
        else:
            body.append(para(stripped))
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        + "".join(body)
        + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" w:header="709" w:footer="709" w:gutter="0"/>'
        "</w:sectPr></w:body></w:document>"
    )
    def style(sid: str, name: str, size: int, bold: bool) -> str:
        return (f'<w:style w:type="paragraph" w:styleId="{sid}"><w:name w:val="{name}"/><w:basedOn w:val="Normal"/>'
                f'<w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/></w:pPr>'
                f'<w:rPr>{"<w:b/>" if bold else ""}<w:sz w:val="{size}"/></w:rPr></w:style>')
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Noto Sans" w:hAnsi="Noto Sans" w:cs="Noto Sans"/>'
        '<w:sz w:val="22"/><w:lang w:val="tr-TR"/></w:rPr></w:rPrDefault>'
        '<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
        + style("Title", "Title", 40, True) + style("Heading1", "heading 1", 32, True)
        + style("Heading2", "heading 2", 28, True) + style("Heading3", "heading 3", 24, True)
        + "</w:styles>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        "</Relationships>"
    )
    import zipfile
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)
        z.writestr("word/styles.xml", styles)
        z.writestr("word/_rels/document.xml.rels", doc_rels)


def _write_odt(html_doc: str, dst: Path) -> None:
    """OpenDocument Text through Qt's own ODF writer (no external office suite)."""
    from PySide6.QtGui import QTextDocument, QTextDocumentWriter
    doc = QTextDocument()
    doc.setHtml(html_doc)
    writer = QTextDocumentWriter(str(dst), b"ODF")
    if not writer.write(doc):
        raise OSError(f"ODT yazılamadı: {writer.device().errorString() if writer.device() else 'bilinmeyen hata'}")


def _word_package_text(path: Path) -> str:
    import zipfile
    member = "word/document.xml" if path.suffix.lower() == ".docx" else "content.xml"
    with zipfile.ZipFile(path) as z:
        return re.sub(r"<[^>]+>", " ", z.read(member).decode("utf-8", "replace"))


class ArchiveAndDocumentService:
    """Provides safe archive, document/PDF export, and spreadsheet capabilities."""

    def __init__(self, file_service: FileOperationService, *, gui_invoke=None) -> None:
        self.files = file_service
        self._gui_invoke = gui_invoke

    def _on_gui(self, fn):
        return self._gui_invoke(fn) if self._gui_invoke is not None else fn()

    # ---- Archive Operations ----

    def create_archive(
        self,
        source: str,
        archive_path: str,
        *,
        overwrite: bool = False,
        root_override: Path | None = None,
        conversation_id: str = "",
        sources: list[str] | None = None,
    ) -> dict[str, Any]:
        require_normal_user()
        boundary = (root_override or self.files.root).resolve()
        wanted = [s for s in (source, *(sources or [])) if str(s or "").strip()]
        if not wanted:
            raise PolicyError("Arşivlenecek dosya veya klasörü belirt.")
        chosen = list(dict.fromkeys(self.files.resolve_safe_path(s, must_exist=True, root_override=boundary) for s in wanted))
        dst = self.files.resolve_safe_path(archive_path, must_not_exist=not overwrite, allow_dir=False, root_override=boundary)
        if not dst.parent.is_dir():
            raise PolicyError(f"Hedef arşiv üst klasörü mevcut değil: {self.files.display_path(dst.parent, boundary)}")

        name_low = dst.name.casefold()
        is_zip = name_low.endswith(".zip")
        is_targz = name_low.endswith(".tar.gz") or name_low.endswith(".tgz")
        if not (is_zip or is_targz):
            raise PolicyError("Yalnızca .zip veya .tar.gz arşiv biçimleri desteklenir.")

        existed_before = dst.exists()
        was_jarvis_owned = existed_before and self.files.is_jarvis_owned_artifact(dst, root_override=boundary, require_unmodified=True)
        backup_path = self.files.backup_existing_user_file(dst) if (overwrite and existed_before) else ""

        files_to_pack: list[tuple[Path, str]] = []
        for src in chosen:
            if src.is_file():
                files_to_pack.append((src, src.name))
                continue
            for root_dir, dirnames, filenames in os.walk(src, followlinks=False):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
                for fn in sorted(filenames):
                    if fn.startswith("."):
                        continue
                    fp = Path(root_dir) / fn
                    if fp.is_symlink():
                        continue
                    rel = fp.relative_to(src.parent).as_posix()
                    files_to_pack.append((fp, rel))
                    if len(files_to_pack) >= MAX_ARCHIVE_MEMBERS:
                        break
                if len(files_to_pack) >= MAX_ARCHIVE_MEMBERS:
                    break

        # The archive never contains itself, and a file chosen twice is packed once.
        files_to_pack = [(fp, arc) for fp, arc in dict(files_to_pack).items() if fp != dst]
        names = [arc for _fp, arc in files_to_pack]
        if len(set(names)) != len(names):
            # Equal names from different folders keep their folders, so that none replaces another.
            common = Path(os.path.commonpath([fp.parent for fp, _arc in files_to_pack]))
            files_to_pack = [(fp, fp.relative_to(common).as_posix()) for fp, _arc in files_to_pack]
        if not files_to_pack:
            raise PolicyError("Arşivlenecek görünür dosya bulunamadı.")

        if is_zip:
            with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for fp, arcname in files_to_pack:
                    zf.write(fp, arcname=arcname)
            # Independent verification: re-open and test CRC
            with zipfile.ZipFile(dst, "r") as zf:
                bad = zf.testzip()
                members = zf.namelist()
            verified = bad is None and len(members) == len(files_to_pack)
        else:
            with tarfile.open(dst, "w:gz") as tf:
                for fp, arcname in files_to_pack:
                    tf.add(fp, arcname=arcname, recursive=False)
            with tarfile.open(dst, "r:gz") as tf:
                members = tf.getnames()
            verified = len(members) == len(files_to_pack)

        size_b = dst.stat().st_size if dst.is_file() else 0
        if verified and (not existed_before or was_jarvis_owned):
            self.files.record_jarvis_artifact(
                dst, capability="archive.create", conversation_id=conversation_id, root_override=boundary
            )
        disp = self.files.display_path(dst, boundary)
        backup_note = " (önceki sürüm yedeklendi)" if backup_path else ""
        res = {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "archive_path": str(dst),
            "absolute_path": str(dst),
            "last_file": str(dst),
            "member_count": len(members),
            "members": members[:30],
            "size": size_b,
            "summary": f"Arşiv oluşturuldu ve bütünlüğü doğrulandı: {disp} ({len(members)} dosya, {format_bytes_tr(size_b)}){backup_note}",
        }
        if backup_path:
            res["backup_path"] = backup_path
        return res

    def list_archive(self, archive_path: str, *, root_override: Path | None = None) -> dict[str, Any]:
        require_normal_user()
        boundary = (root_override or self.files.root).resolve()
        src = self.files.resolve_safe_path(archive_path, must_exist=True, allow_dir=False, root_override=boundary)
        low = src.name.casefold()
        if low.endswith(".zip"):
            with zipfile.ZipFile(src, "r") as zf:
                members = zf.namelist()[:MAX_ARCHIVE_MEMBERS]
        elif low.endswith((".tar.gz", ".tgz", ".tar")):
            with tarfile.open(src, "r:*") as tf:
                members = tf.getnames()[:MAX_ARCHIVE_MEMBERS]
        else:
            raise PolicyError("Desteklenmeyen arşiv biçimi (yalnız .zip / .tar.gz).")
        disp = self.files.display_path(src, boundary)
        lines = [f"• {m}" for m in members[:25]]
        return {
            "ok": True,
            "verified": True,
            "archive_path": str(src),
            "members": members,
            "summary": f"{disp} arşiv içeriği ({len(members)} öge):\n" + "\n".join(lines),
        }

    def extract_archive(
        self,
        archive_path: str,
        destination_dir: str,
        *,
        overwrite: bool = False,
        root_override: Path | None = None,
    ) -> dict[str, Any]:
        """Zip-Slip, dotfile, zip-bomb, overwrite, and symlink safe archive extraction."""
        require_normal_user()
        boundary = (root_override or self.files.root).resolve()
        src = self.files.resolve_safe_path(archive_path, must_exist=True, allow_dir=False, root_override=boundary)
        dst = self.files.resolve_safe_path(destination_dir, must_exist=False, allow_file=False, root_override=boundary)
        home_real = Path.home().resolve()
        if dst.resolve(strict=False) == home_real:
            raise PolicyError("Güvenlik politikası gereği arşiv doğrudan ev dizini köküne çıkarılamaz; bir alt klasör seçin.")
        dst.mkdir(parents=True, exist_ok=True)
        dst_resolved = dst.resolve()

        extracted: list[str] = []
        newly_created: list[str] = []
        total_bytes = 0
        low = src.name.casefold()

        def _safe_member_target(member_name: str) -> Path:
            norm = Path(member_name)
            if norm.is_absolute() or ".." in norm.parts:
                raise PolicyError(f"Güvensiz arşiv yolu engellendi (Zip-Slip): {member_name}")
            if any(part.startswith(".") and part not in ("",) for part in norm.parts):
                raise PolicyError(f"Arşiv içindeki gizli dosya/klasör güvenlik için engellendi: {member_name}")
            out = (dst_resolved / norm).resolve(strict=False)
            if not out.is_relative_to(dst_resolved):
                raise PolicyError(f"Arşiv üyesi hedef klasör dışına çıkamaz: {member_name}")
            if out.exists() and out.is_symlink():
                raise PolicyError(f"Arşiv hedefi sembolik bağlantı olamaz: {member_name}")
            return out

        def _stream_extract(rfp, target: Path) -> None:
            nonlocal total_bytes
            existed = target.exists()
            if existed:
                if not overwrite:
                    raise PolicyError(
                        f"Hedef dosya zaten mevcut (üzerine yazma kapalı): {target.name}. "
                        "Mevcut kullanıcı dosyalarını korumak için farklı klasör seçin veya açık onaylı üzerine yazma kullanın."
                    )
                if not self.files.is_jarvis_created_artifact(target):
                    self.files.backup_existing_user_file(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp_target = target.with_name(f".jarvis-extract-{os.getpid()}-{len(extracted)}.tmp")
            try:
                fd = os.open(tmp_target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as wfp:
                    while True:
                        chunk = rfp.read(65536)
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        if total_bytes > MAX_ARCHIVE_EXTRACT_BYTES:
                            raise PolicyError("Arşiv açılmış boyutu 128 MiB güvenlik sınırını aşıyor (zip-bomb koruması).")
                        wfp.write(chunk)
                    wfp.flush()
                os.replace(tmp_target, target)
            except Exception:
                tmp_target.unlink(missing_ok=True)
                raise
            extracted.append(str(target))
            if not existed:
                newly_created.append(str(target))

        if low.endswith(".zip"):
            with zipfile.ZipFile(src, "r") as zf:
                infos = zf.infolist()
                if len(infos) > MAX_ARCHIVE_MEMBERS:
                    raise PolicyError("Arşivdeki dosya sayısı güvenli çıkarma sınırını aşıyor.")
                for info in infos:
                    if info.is_dir():
                        _safe_member_target(info.filename).mkdir(parents=True, exist_ok=True)
                        continue
                    if info.file_size > MAX_ARCHIVE_EXTRACT_BYTES:
                        raise PolicyError("Arşiv açılmış boyutu 128 MiB güvenlik sınırını aşıyor.")
                    target = _safe_member_target(info.filename)
                    with zf.open(info, "r") as rfp:
                        _stream_extract(rfp, target)
        elif low.endswith((".tar.gz", ".tgz", ".tar")):
            with tarfile.open(src, "r:*") as tf:
                members = tf.getmembers()
                if len(members) > MAX_ARCHIVE_MEMBERS:
                    raise PolicyError("Arşivdeki dosya sayısı güvenli çıkarma sınırını aşıyor.")
                for m in members:
                    if m.issym() or m.islnk() or m.isdev():
                        raise PolicyError(f"Arşivdeki sembolik/özel bağlantı güvenlik için engellendi: {m.name}")
                    if m.isdir():
                        _safe_member_target(m.name).mkdir(parents=True, exist_ok=True)
                        continue
                    if m.size > MAX_ARCHIVE_EXTRACT_BYTES:
                        raise PolicyError("Arşiv açılmış boyutu 128 MiB güvenlik sınırını aşıyor.")
                    target = _safe_member_target(m.name)
                    rfp = tf.extractfile(m)
                    if rfp is not None:
                        with rfp:
                            _stream_extract(rfp, target)
        else:
            raise PolicyError("Desteklenmeyen arşiv biçimi (yalnız .zip / .tar.gz).")

        verified = bool(extracted) and all(Path(p).is_file() for p in extracted)
        if verified:
            # ONLY register newly created paths as Yaver-owned (never hijack pre-existing user files!)
            for ep in newly_created[:64]:
                self.files.record_jarvis_artifact(ep, capability="archive.extract", root_override=boundary)
        disp = self.files.display_path(dst_resolved, boundary)
        return {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "destination": str(dst_resolved),
            "last_dir": str(dst_resolved),
            "extracted_count": len(extracted),
            "extracted_files": extracted[:30],
            "summary": f"Arşiv güvenle çıkarıldı ve doğrulandı: {disp} ({len(extracted)} dosya)",
        }

    # ---- Document & PDF Export ----

    def _encode_safe_image_data_uri(
        self,
        path: Path,
        *,
        max_display_width: int = 570,
        max_display_height: int | None = None,
        frame: tuple[int, int] | None = None,
    ) -> tuple[str, int, int]:
        """Encode a workspace image. With ``frame`` (aspect ratio) it is fitted into that ratio and shown at
        exactly ``max_display_width``, letterboxed (never cropped), so every figure of a report has the same size."""
        try:
            from PIL import Image
        except ImportError as exc:
            raise PolicyError("Belgeye görsel gömmek için Pillow gerekli.") from exc
        try:
            with path.open("rb") as stream:
                data = stream.read(8 * 1024 * 1024 + 1)
            if len(data) > 8 * 1024 * 1024:
                raise PolicyError("Belge görseli 8 MiB sınırını aşıyor.")
            with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as original:
                if original.width * original.height > 16_000_000 or getattr(original, "is_animated", False):
                    raise PolicyError("Belge görselinin piksel sayısı veya biçimi desteklenmiyor.")
                original.thumbnail((1200, 1200))
                rgb = original.convert("RGBA")
                if frame:
                    # Fit inside one shared frame without cropping (charts and screenshots keep every pixel).
                    fw, fh = frame
                    box_w = max(rgb.width, round(rgb.height * fw / fh))
                    box_h = round(box_w * fh / fw)
                    canvas = Image.new("RGB", (box_w, box_h), "#eef2f7")
                    canvas.paste(rgb, ((box_w - rgb.width) // 2, (box_h - rgb.height) // 2), mask=rgb.getchannel("A"))
                else:
                    canvas = Image.new("RGB", rgb.size, "white")
                    canvas.paste(rgb, mask=rgb.getchannel("A"))
                buffer = io.BytesIO()
                canvas.save(buffer, format="JPEG", quality=88, optimize=True)
                scale = min(1.0, max_display_width / max(1, canvas.width))
                if max_display_height is not None and canvas.height * scale > max_display_height:
                    scale = min(scale, max_display_height / max(1, canvas.height))
                width = max(1, round(canvas.width * scale))
                height = max(1, round(canvas.height * scale))
                if frame:
                    width = max_display_width
                    height = round(max_display_width * frame[1] / frame[0])
        except (OSError, Image.DecompressionBombError) as exc:
            raise PolicyError("Belge görseli okunamadı. PNG, JPEG veya WebP dosyası kullan.") from exc
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{encoded}", width, height

    def _inline_html_images(self, html_text: str, base_dir: Path, boundary: Path) -> tuple[str, int]:
        """Inline safe local <img src="..."> references in HTML documents as data URIs for Qt PDF rendering."""
        inlined = 0
        img_tag_re = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
        src_attr_re = re.compile(r"""(\bsrc\s*=\s*)(["'])([^"']+)\2""", re.IGNORECASE)

        def _box(declarations: str) -> tuple[int, int] | None:
            # Both width and height in the same absolute unit mean "one fixed frame" (Qt has no object-fit).
            w = re.search(r"(?<![-\w])width\s*:\s*([\d.]+)\s*(mm|cm|in|px|pt)\b", declarations, re.IGNORECASE)
            h = re.search(r"(?<![-\w])height\s*:\s*([\d.]+)\s*(mm|cm|in|px|pt)\b", declarations, re.IGNORECASE)
            if not (w and h) or w.group(2).lower() != h.group(2).lower():
                return None
            fw, fh = float(w.group(1)), float(h.group(1))
            if not (fw > 0 and fh > 0 and 0.2 <= fw / fh <= 5):
                return None
            return round(fw * 100), round(fh * 100)

        css_frame = None
        for style in re.findall(r"<style[^>]*>(.*?)</style>", html_text, re.IGNORECASE | re.DOTALL):
            for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", style):
                if any(re.fullmatch(r"(?:[.#\w-]+\s+)?img", part.strip(), re.IGNORECASE) for part in selector.split(",")):
                    css_frame = _box(body) or css_frame

        def _replace_img(tag_match: re.Match[str]) -> str:
            nonlocal inlined
            tag = tag_match.group(0)
            src_m = src_attr_re.search(tag)
            if not src_m:
                return tag
            raw_ref = html.unescape(src_m.group(3)).strip()
            if not raw_ref or raw_ref.startswith("data:") or raw_ref.startswith(("http://", "https://")):
                return tag
            if inlined >= 16:
                return tag
            ref_path_str = raw_ref
            if ref_path_str.startswith("file://"):
                from urllib.parse import unquote, urlparse
                ref_path_str = unquote(urlparse(ref_path_str).path)
            candidate_roots = []
            if not Path(ref_path_str).is_absolute():
                candidate_roots.append((base_dir / ref_path_str))
            candidate_roots.append(Path(ref_path_str))
            resolved_path: Path | None = None
            for cand in candidate_roots:
                try:
                    resolved_path = self.files.resolve_safe_path(
                        str(cand), must_exist=True, allow_dir=False, root_override=boundary
                    )
                    break
                except Exception:
                    continue
            if resolved_path is None:
                return tag
            style_m = re.search(r"""\bstyle\s*=\s*(["'])(.*?)\1""", tag, re.IGNORECASE | re.DOTALL)
            frame = (_box(style_m.group(2)) if style_m else None) or css_frame
            try:
                if frame:
                    data_uri, width, height = self._encode_safe_image_data_uri(
                        resolved_path, max_display_width=480, frame=frame)
                else:
                    data_uri, width, height = self._encode_safe_image_data_uri(
                        resolved_path, max_display_width=420, max_display_height=210
                    )
            except PolicyError:
                return tag
            inlined += 1
            new_tag = src_attr_re.sub(lambda m: f'{m.group(1)}"{data_uri}"', tag, count=1)
            if not re.search(r"\bwidth\s*=", new_tag, re.IGNORECASE):
                new_tag = new_tag[:-2] + f' width="{width}" height="{height}" />' if new_tag.endswith("/>") else new_tag[:-1] + f' width="{width}" height="{height}">'
            return new_tag

        return img_tag_re.sub(_replace_img, html_text), inlined

    def _document_markdown(self, title, content, boundary):
        images = 0

        def picture(caption, reference):
            nonlocal images
            if images >= 8:
                raise PolicyError("Bir belgede en fazla sekiz çalışma alanı görseli kullanılabilir.")
            full = Path(os.path.normpath(Path.home() / reference[2:] if reference.startswith("~/") else reference))
            if full.is_absolute() and full.is_relative_to(Path(boundary).resolve()):
                reference = str(full.relative_to(Path(boundary).resolve()))  # the same file; every check below still runs
            if Path(reference).is_absolute() or ":" in reference or reference.startswith("~"):
                raise PolicyError("Belge görseli için çalışma alanına göre göreli dosya yolu gerekli.")
            path = self.files.resolve_safe_path(reference, must_exist=True, allow_dir=False, root_override=boundary)
            data_uri, width, height = self._encode_safe_image_data_uri(path, max_display_width=480, frame=(16, 9))
            images += 1
            label = html.escape(caption)
            return (f'<p style="text-align:center"><img src="{data_uri}" '
                    f'width="{width}" height="{height}" alt="{label}"><br>{label}</p>')

        return _markdown_to_simple_html(title, content, image=picture), images

    def _publish_pdf(self, html_doc, dst, expected_text, overwrite, *, required_images=0):
        with tempfile.TemporaryDirectory(prefix=".jarvis-pdf-", dir=dst.parent) as directory:
            staged = Path(directory) / "document.pdf"
            self._on_gui(lambda: _render_html_to_pdf(html_doc, staged))
            if not staged.is_file():
                return False, False, ""
            with staged.open("rb") as fp:
                header_ok = fp.read(5) == b"%PDF-"
            extracted = _extract_pdf_text(staged) if header_ok else ""
            first_token = next((w for w in expected_text.split() if len(w) >= 3 and w.isalnum()), "")
            text_ok = bool(extracted) and (not first_token or first_token.casefold() in extracted.casefold())
            verified = header_ok and (text_ok or not Path("/usr/bin/pdftotext").is_file())
            if verified and self._pdf_syntax_errors(staged):
                # Text extraction tolerates broken objects; viewers and uploads may not (2026-12-13 live).
                raise PolicyError("PDF oluşturuldu ancak dosya yapısında sözdizimi hatası bulundu; yayımlanmadı.")
            if verified and required_images and self._pdf_dimensions(staged)[1] < required_images:
                raise PolicyError("PDF içine istenen görsellerin gömüldüğü doğrulanamadı.")
            if verified:
                staged.chmod(0o600)
                if overwrite:
                    os.replace(staged, dst)
                else:
                    os.link(staged, dst)
            return verified, text_ok, extracted

    def create_document(
        self,
        path: str,
        title: str,
        content: str,
        *,
        export_pdf: bool = False,
        pdf_path: str = "",
        overwrite: bool = False,
        root_override: Path | None = None,
        conversation_id: str = "",
    ) -> dict[str, Any]:
        require_normal_user()
        boundary = (root_override or self.files.root).resolve()
        doc_path = self.files.resolve_safe_path(path, must_not_exist=not overwrite, allow_dir=False, root_override=boundary)
        if doc_path.suffix.lower() not in (".md", ".txt", ".html", ".htm", ".pdf", ".docx", ".odt"):
            raise PolicyError(
                f"Desteklenen belge uzantıları: .md, .txt, .html, .pdf, .docx, .odt (verilen: {doc_path.suffix or 'yok'}). "
                "Tablolar için office.create_spreadsheet (.csv/.ods) kullan."
            )
        if not doc_path.parent.is_dir():
            if doc_path.parent.name in ("Desktop", "Masaüstü", "Documents", "Belgeler", "Downloads", "İndirilenler"):
                doc_path.parent.mkdir(parents=True, exist_ok=True)
            else:
                raise PolicyError(f"Üst klasör mevcut değil: {self.files.display_path(doc_path.parent, boundary)}")

        existed_before = doc_path.exists()
        was_jarvis_owned = existed_before and self.files.is_jarvis_owned_artifact(doc_path, root_override=boundary, require_unmodified=True)
        backup_path = self.files.backup_existing_user_file(doc_path) if (overwrite and existed_before) else ""

        full_text = f"# {title}\n\n{content.strip()}\n" if (title and not content.lstrip().startswith("#")) else content
        pdf_out: dict[str, Any] | None = None
        if doc_path.suffix.lower() == ".pdf":
            # Render real PDF directly (NEVER write plain text into a .pdf file!)
            html_doc, images = self._document_markdown(title or doc_path.stem, content, boundary)
            pdf_verified, text_ok, _ = self._publish_pdf(html_doc, doc_path, title or content, overwrite,
                                                         required_images=images)
            pdf_out = {
                "ok": pdf_verified,
                "verified": pdf_verified,
                "pdf_path": str(doc_path),
                "pdf_text_verified": text_ok,
                "summary": (
                    f"PDF doğrudan oluşturuldu ve doğrulandı: {self.files.display_path(doc_path, boundary)}"
                    if pdf_verified
                    else "PDF oluşturma veya içerik doğrulaması başarısız oldu."
                ),
            }
        elif doc_path.suffix.lower() in (".docx", ".odt"):
            # Real Word/OpenDocument package, staged then moved so a failure leaves nothing behind.
            html_doc, images = self._document_markdown(title or doc_path.stem, content, boundary)
            with tempfile.TemporaryDirectory(prefix=".jarvis-doc-", dir=doc_path.parent) as directory:
                staged = Path(directory) / ("document" + doc_path.suffix.lower())
                if doc_path.suffix.lower() == ".docx":
                    _write_docx(title, content, staged)
                else:
                    self._on_gui(lambda: _write_odt(html_doc, staged))
                # First real word of the text (markup such as #, |, *, ` is not content).
                words = re.findall(r"\w[\w'’.,:-]*", f"{content}\n{title}")
                if not words or words[0] not in _word_package_text(staged):
                    raise OSError("Belge yazıldı ancak içerik geri okunarak doğrulanamadı; dosya bırakılmadı.")
                staged.chmod(0o600)
                if overwrite:
                    os.replace(staged, doc_path)
                else:
                    os.link(staged, doc_path)
            if export_pdf:
                pdf_target = self.files.resolve_safe_path(
                    pdf_path or str(doc_path.with_suffix(".pdf")), must_not_exist=not overwrite,
                    allow_dir=False, root_override=boundary)
                pdf_existed = pdf_target.exists()
                pdf_jarvis = pdf_existed and self.files.is_jarvis_owned_artifact(pdf_target, root_override=boundary, require_unmodified=True)
                if overwrite and pdf_existed:
                    self.files.backup_existing_user_file(pdf_target)
                pdf_verified, text_ok, _ = self._publish_pdf(html_doc, pdf_target, title or content, overwrite,
                                                             required_images=images)
                if pdf_verified and (not pdf_existed or pdf_jarvis):
                    self.files.record_jarvis_artifact(
                        pdf_target, capability="office.create_document", conversation_id=conversation_id, root_override=boundary
                    )
                pdf_out = {
                    "ok": pdf_verified, "verified": pdf_verified, "pdf_path": str(pdf_target),
                    "pdf_text_verified": text_ok,
                    "summary": (f"PDF oluşturuldu ve doğrulandı: {self.files.display_path(pdf_target, boundary)}"
                                if pdf_verified else "PDF oluşturma veya içerik doğrulaması başarısız oldu."),
                }
        else:
            if doc_path.suffix.lower() in (".html", ".htm"):
                html_doc, _ = self._document_markdown(title, content, boundary)
                doc_path.write_text(html_doc, encoding="utf-8")
            else:
                doc_path.write_text(full_text, encoding="utf-8")
            os.chmod(doc_path, 0o600)
            if export_pdf:
                target_pdf = pdf_path or str(doc_path.with_suffix(".pdf"))
                pdf_out = self.export_pdf(
                    str(doc_path), target_pdf, title=title, overwrite=overwrite, root_override=boundary, conversation_id=conversation_id
                )

        verified = doc_path.is_file() and (pdf_out["verified"] if pdf_out else True)
        if verified and (not existed_before or was_jarvis_owned):
            self.files.record_jarvis_artifact(
                doc_path, capability="office.create_document", conversation_id=conversation_id, root_override=boundary
            )
        disp = self.files.display_path(doc_path, boundary)
        backup_note = " (önceki sürüm yedeklendi)" if backup_path else ""
        summary = f"Belge oluşturuldu ve doğrulandı: {disp}{backup_note}"
        if pdf_out:
            summary += f"\n• PDF dışa aktarımı: {pdf_out['summary']}"
        pages, embedded_images = (0, 0)
        if verified and pdf_out:
            if "pages" in pdf_out:
                pages, embedded_images = pdf_out["pages"], pdf_out["embedded_images_count"]
            else:
                pages, embedded_images = self._pdf_dimensions(Path(pdf_out["pdf_path"]))
        res = {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "created_path": str(doc_path),
            "absolute_path": str(doc_path),
            "last_file": str(doc_path),
            "pdf_path": pdf_out["pdf_path"] if pdf_out else "",
            "pages": pages,
            "embedded_images_count": embedded_images,
            "pdf_text_verified": bool(pdf_out and pdf_out.get("pdf_text_verified")),
            "summary": summary,
        }
        if backup_path:
            res["backup_path"] = backup_path
        return res

    @staticmethod
    def _pdf_syntax_errors(dst: Path) -> list[str]:
        """Poppler's structural complaints (unterminated strings, broken dictionaries). Empty when unavailable."""
        pdfinfo = Path("/usr/bin/pdfinfo")
        if not pdfinfo.is_file():
            return []
        try:
            proc = subprocess.run([str(pdfinfo), str(dst)], capture_output=True, text=True, timeout=5.0, check=False)
        except (OSError, subprocess.SubprocessError):
            return []
        return [ln for ln in (proc.stderr or "").splitlines() if "Syntax Error" in ln][:5]

    @staticmethod
    def _pdf_page_layout(dst: Path, pages: int) -> tuple[list[dict[str, Any]], list[str]]:
        """Per-page text start, word and image counts, so the model can check layout without a screenshot."""
        layout: list[dict[str, Any]] = []
        warnings: list[str] = []
        if pages <= 0 or not Path("/usr/bin/pdftotext").is_file():
            return layout, warnings
        images_on: dict[int, int] = {}
        widths_in: list[float] = []
        try:
            listing = subprocess.run(["pdfimages", "-list", str(dst)], capture_output=True, text=True,
                                     timeout=5.0, check=False).stdout
            for ln in listing.splitlines()[2:]:
                parts = ln.split()
                if len(parts) >= 14 and parts[2] == "image" and (int(parts[3]) > 16 or int(parts[4]) > 16):
                    images_on[int(parts[0])] = images_on.get(int(parts[0]), 0) + 1
                    if float(parts[12]) > 0:
                        widths_in.append(int(parts[3]) / float(parts[12]))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        for page in range(1, min(pages, 40) + 1):
            try:
                text = subprocess.run(["pdftotext", "-layout", "-f", str(page), "-l", str(page), str(dst), "-"],
                                      capture_output=True, text=True, timeout=5.0, check=False).stdout
            except (OSError, subprocess.SubprocessError):
                continue
            words = [w for w in text.split() if w != str(page)]
            first = " ".join(" ".join(line.split()) for line in text.splitlines() if line.strip())[:90]
            layout.append({"page": page, "starts_with": first, "words": len(words),
                           "images": images_on.get(page, 0)})
            if not words and not images_on.get(page):
                warnings.append(f"{page}. sayfa boş (yalnız sayfa numarası veya hiçbir şey yok).")
        if len(widths_in) >= 2 and max(widths_in) > min(widths_in) * 1.15:
            warnings.append("Görsellerin baskı genişlikleri birbirinden %15'ten fazla farklı.")
        return layout, warnings

    @staticmethod
    def _pdf_dimensions(dst: Path) -> tuple[int, int]:
        pages = 0
        embedded_images = 0
        if dst.is_file():
            try:
                pinfo = subprocess.run(["pdfinfo", str(dst)], capture_output=True, text=True, timeout=3.0, check=False).stdout
                for ln in pinfo.splitlines():
                    if ln.startswith("Pages:"):
                        pages = int(ln.split(":", 1)[1].strip())
                        break
            except Exception:
                pass
            try:
                pimgs = subprocess.run(["pdfimages", "-list", str(dst)], capture_output=True, text=True, timeout=3.0, check=False).stdout
                real_imgs = 0
                for ln in pimgs.splitlines()[2:]:
                    parts = ln.split()
                    if len(parts) >= 5 and parts[2] == "image":
                        try:
                            w_px, h_px = int(parts[3]), int(parts[4])
                            if w_px > 16 or h_px > 16:
                                real_imgs += 1
                        except ValueError:
                            real_imgs += 1
                embedded_images = real_imgs
            except Exception:
                pass
        return pages, embedded_images

    def export_pdf(
        self,
        source_path: str,
        output_pdf: str = "",
        *,
        title: str = "",
        overwrite: bool = False,
        root_override: Path | None = None,
        conversation_id: str = "",
    ) -> dict[str, Any]:
        require_normal_user()
        boundary = (root_override or self.files.root).resolve()
        src = self.files.resolve_safe_path(source_path, must_exist=True, allow_dir=False, root_override=boundary)
        dst_raw = output_pdf or str(src.with_suffix(".pdf"))
        dst = self.files.resolve_safe_path(dst_raw, must_not_exist=not overwrite, allow_dir=False, root_override=boundary)
        if dst.suffix.lower() != ".pdf":
            raise PolicyError("PDF dışa aktarım hedefi .pdf uzantılı olmalıdır.")
        if not dst.parent.is_dir():
            if dst.parent.name in ("Desktop", "Masaüstü", "Documents", "Belgeler", "Downloads", "İndirilenler"):
                dst.parent.mkdir(parents=True, exist_ok=True)
            else:
                raise PolicyError(f"Hedef üst klasör mevcut değil: {self.files.display_path(dst.parent, boundary)}")

        existed_before = dst.exists()
        was_jarvis_owned = existed_before and self.files.is_jarvis_owned_artifact(dst, root_override=boundary, require_unmodified=True)
        backup_path = self.files.backup_existing_user_file(dst) if (overwrite and existed_before) else ""

        raw_text = src.read_text(encoding="utf-8", errors="replace")
        if src.suffix.lower() in (".html", ".htm"):
            html_doc, images = self._inline_html_images(raw_text, src.parent, boundary)
            stripped = re.sub(r"<(style|script|head)\b[^>]*>.*?</\1>", " ", raw_text, flags=re.IGNORECASE | re.DOTALL)
            visible_text = html.unescape(re.sub(r"<[^>]+>", " ", stripped))
            expected_probe = visible_text.strip() or title or raw_text
        else:
            html_doc, images = self._document_markdown(title or src.stem, raw_text, boundary)
            expected_probe = title or raw_text
        verified, text_ok, extracted = self._publish_pdf(html_doc, dst, expected_probe, overwrite,
                                                        required_images=images)
        if verified and (not existed_before or was_jarvis_owned):
            self.files.record_jarvis_artifact(
                dst, capability="office.export_pdf", conversation_id=conversation_id, root_override=boundary
            )
        pages, embedded_images = self._pdf_dimensions(dst) if verified else (0, 0)
        disp = self.files.display_path(dst, boundary)
        meta_bits = []
        if pages > 0:
            meta_bits.append(f"{pages} sayfa")
        if embedded_images > 0:
            meta_bits.append(f"{embedded_images} gömülü görsel")
        meta_str = (", " + ", ".join(meta_bits)) if meta_bits else ""
        backup_note = " (önceki sürüm yedeklendi)" if backup_path else ""
        res = {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "pdf_path": str(dst),
            "absolute_path": str(dst),
            "last_file": str(dst),
            "size": dst.stat().st_size if dst.is_file() else 0,
            "pages": pages,
            "embedded_images_count": embedded_images,
            "pdf_text_verified": text_ok,
            "extracted_preview": extracted[:300],
            "summary": f"PDF oluşturuldu ve içeriği doğrulandı: {disp} ({format_bytes_tr(dst.stat().st_size)}{meta_str}){backup_note}" if verified else f"PDF oluşturulamadı veya doğrulanamadı: {disp}",
        }
        if verified:
            res["page_layout"], res["layout_warnings"] = self._pdf_page_layout(dst, pages)
            if res["layout_warnings"]:
                res["summary"] += " Düzen uyarısı: " + " ".join(res["layout_warnings"])
        if backup_path:
            res["backup_path"] = backup_path
        return res

    # ---- Spreadsheet Creation & Calculation ----

    def create_spreadsheet(
        self,
        path: str,
        headers: list[str],
        rows: list[list[Any]],
        *,
        sum_column: int | None = None,
        overwrite: bool = False,
        root_override: Path | None = None,
        conversation_id: str = "",
    ) -> dict[str, Any]:
        """Create a verified .ods or .csv spreadsheet with optional SUM/AVERAGE calculation row."""
        require_normal_user()
        boundary = (root_override or self.files.root).resolve()
        dst = self.files.resolve_safe_path(path, must_not_exist=not overwrite, allow_dir=False, root_override=boundary)
        if not dst.parent.is_dir():
            raise PolicyError(f"Üst klasör mevcut değil: {self.files.display_path(dst.parent, boundary)}")
        ext = dst.suffix.lower()
        if ext not in (".ods", ".csv"):
            raise PolicyError("Elektronik tablo dosyası .ods veya .csv uzantılı olmalıdır.")
        existed_before = dst.exists()
        was_jarvis_owned = existed_before and self.files.is_jarvis_owned_artifact(dst, root_override=boundary, require_unmodified=True)
        backup_path = self.files.backup_existing_user_file(dst) if (overwrite and existed_before) else ""

        if not isinstance(headers, list) or not 1 <= len(headers) <= 21 or any(type(h) is not str for h in headers):
            raise PolicyError("Başlıkları 1–21 metin öğesinden oluşan bir dizi olarak ver.")
        if not isinstance(rows, list) or len(rows) > 500:
            raise PolicyError("Satırları en fazla 500 hücre dizisi olarak ver.")
        for index, row in enumerate(rows, 1):
            if not isinstance(row, list) or len(row) != len(headers):
                raise PolicyError(f"{index}. satır {len(headers)} hücreli bir dizi olmalı. Örnek: [\"Uygulama\", 1486.0].")
            if any(type(cell) not in (str, int, float) or (type(cell) is float and not math.isfinite(cell))
                   for cell in row):
                raise PolicyError(f"{index}. satırdaki hücreler metin veya sonlu sayı olmalı.")

        computed_sum = computed_avg = None
        summary_row = None
        if sum_column is not None:
            if type(sum_column) is not int or not 0 <= sum_column < len(headers):
                raise PolicyError("Toplam sütunu, var olan bir sütunun sıfırdan başlayan numarası olmalı.")
            nums = [row[sum_column] for row in rows]
            if not nums or any(type(num) not in (int, float) for num in nums):
                raise PolicyError("Toplam alınacak sütundaki değerleri JSON sayısı olarak ver. Örnek: 1486.0.")
            try:
                total = math.fsum(nums)
            except (OverflowError, ValueError):
                raise PolicyError("Sütun toplamı desteklenen sayı aralığını aşıyor.") from None
            computed_sum = total
            computed_avg = total / len(nums)
            col = chr(ord("A") + sum_column)
            summary_row = [""] * len(headers)
            if sum_column:
                summary_row[0] = "Toplam"
            summary_row[sum_column] = (
                {"formula": f"SUM([.{col}2:.{col}{len(rows) + 1}])", "value": computed_sum}
                if ext == ".ods" else computed_sum
            )

        expected = [headers, *rows] + ([summary_row] if summary_row is not None else [])
        with tempfile.NamedTemporaryFile(dir=dst.parent, prefix=".jarvis-table-", delete=False) as work:
            staged = Path(work.name)
        try:
            if ext == ".ods":
                staged.write_bytes(_build_ods_bytes("Tablo1", headers, rows, summary_row=summary_row))
                with zipfile.ZipFile(staged) as archive:
                    tree = ET.fromstring(archive.read("content.xml"))
                ns = {kind: f"urn:oasis:names:tc:opendocument:xmlns:{kind}:1.0"
                      for kind in ("office", "table", "text")}
                def attr(node, group, key):
                    return node.get(f"{{{ns[group]}}}{key}")

                actual = []
                for row in tree.findall("office:body/office:spreadsheet/table:table/table:table-row", ns):
                    cells = []
                    for cell in row.findall("table:table-cell", ns):
                        typ = attr(cell, "office", "value-type")
                        formula = attr(cell, "table", "formula")
                        number = attr(cell, "office", "value")
                        p_el = cell.find("text:p", ns)
                        cell_txt = "".join(p_el.itertext()) if p_el is not None else ""
                        cells.append((typ, number, formula, cell_txt))
                    actual.append(cells)
                def expected_cell(value):
                    if isinstance(value, dict):
                        return ("float", str(value["value"]), "of:=" + value["formula"], f'{value["value"]:g}')
                    if type(value) in (int, float):
                        return ("float", str(value), None, f"{value:g}")
                    return ("string", None, None, value)

                verified = actual == [[expected_cell(cell) for cell in row] for row in expected]
            else:
                with staged.open("w", encoding="utf-8", newline="") as fp:
                    csv.writer(fp).writerows(expected)
                with staged.open("r", encoding="utf-8", newline="") as fp:
                    verified = list(csv.reader(fp)) == [[str(cell) for cell in row] for row in expected]
            if not verified:
                raise PolicyError("Tablo içerik doğrulaması başarısız oldu; hedef dosya kaydedilmedi.")
            if overwrite:
                staged.replace(dst)
            else:
                os.link(staged, dst, follow_symlinks=False)
        finally:
            staged.unlink(missing_ok=True)

        if verified and (not existed_before or was_jarvis_owned):
            self.files.record_jarvis_artifact(
                dst, capability="office.create_spreadsheet", conversation_id=conversation_id, root_override=boundary
            )
        disp = self.files.display_path(dst, boundary)
        calc_note = f" (Toplam: {computed_sum:g}, Ortalama: {computed_avg:g})" if computed_sum is not None and computed_avg is not None else ""
        backup_note = " (önceki sürüm yedeklendi)" if backup_path else ""
        res = {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "created_path": str(dst),
            "absolute_path": str(dst),
            "last_file": str(dst),
            "row_count": len(rows),
            "computed_sum": computed_sum,
            "computed_avg": computed_avg,
            "summary": f"Elektronik tablo oluşturuldu ve doğrulandı: {disp} ({len(rows)} satır){calc_note}{backup_note}",
        }
        if backup_path:
            res["backup_path"] = backup_path
        return res

    # ---- Presentations ----

    def create_presentation(
        self,
        path: str,
        title: str,
        slides: list[dict[str, Any]],
        *,
        overwrite: bool = False,
        root_override: Path | None = None,
        conversation_id: str = "",
    ) -> dict[str, Any]:
        """Write a verified 16:9 OpenDocument presentation (.odp) without any office suite installed."""
        from .presentation import Slide, fit_problems, image_box, verify_odp, write_odp

        require_normal_user()
        boundary = (root_override or self.files.root).resolve()
        dst = self.files.resolve_safe_path(path, must_not_exist=not overwrite, allow_dir=False, root_override=boundary)
        if dst.suffix.lower() != ".odp":
            raise PolicyError("Sunum dosyası .odp uzantılı olmalı (LibreOffice Impress, ONLYOFFICE ve PowerPoint açar).")
        if not dst.parent.is_dir():
            raise PolicyError(f"Üst klasör mevcut değil: {self.files.display_path(dst.parent, boundary)}")
        if not isinstance(slides, list) or not 1 <= len(slides) <= 30:
            raise PolicyError("Sunum 1–30 slayttan oluşmalı.")
        built: list[Slide] = []
        problems: list[str] = []
        for index, raw in enumerate(slides, 1):
            if not isinstance(raw, dict) or not str(raw.get("title") or "").strip():
                raise PolicyError(f"{index}. slaytın başlığı eksik.")
            bullets = raw.get("bullets") or []
            if not isinstance(bullets, list) or len(bullets) > 8 or any(not isinstance(b, str) for b in bullets):
                raise PolicyError(f"{index}. slaytın maddeleri en fazla 8 metinden oluşan bir dizi olmalı.")
            slide = Slide(title=str(raw["title"]).strip()[:200], bullets=[b.strip()[:400] for b in bullets if b.strip()],
                          footer=str(raw.get("footer") or "").strip()[:200], notes=str(raw.get("notes") or "").strip()[:2000])
            reference = str(raw.get("image") or "").strip()
            if reference:
                image_path = self.files.resolve_safe_path(reference, must_exist=True, allow_dir=False,
                                                          root_override=boundary)
                data_uri, width, height = self._encode_safe_image_data_uri(image_path, max_display_width=100_000)
                slide.image = base64.b64decode(data_uri.split(",", 1)[1])
                slide.image_size = (width, height)
            problems += fit_problems(index, slide)
            built.append(slide)
        if problems:
            raise PolicyError(" ".join(problems))

        existed_before = dst.exists()
        was_jarvis_owned = existed_before and self.files.is_jarvis_owned_artifact(dst, root_override=boundary, require_unmodified=True)
        backup_path = self.files.backup_existing_user_file(dst) if (overwrite and existed_before) else ""
        deck_title = str(title or "").strip()[:200] or built[0].title
        with tempfile.TemporaryDirectory(prefix=".jarvis-odp-", dir=dst.parent) as directory:
            staged = Path(directory) / dst.name
            write_odp(staged, deck_title, built)
            issues = verify_odp(staged, built)
            if issues:
                raise PolicyError("Sunum doğrulanamadı; dosya yazılmadı: " + " ".join(issues))
            os.replace(staged, dst)
        issues = verify_odp(dst, built)
        verified = not issues
        if verified and (not existed_before or was_jarvis_owned):
            self.files.record_jarvis_artifact(dst, capability="office.create_presentation",
                                              conversation_id=conversation_id, root_override=boundary)
        layout = []
        for index, slide in enumerate(built, 1):
            row: dict[str, Any] = {"slide": index, "title": slide.title, "bullets": len(slide.bullets),
                                   "image": bool(slide.image), "footer": slide.footer}
            if slide.image:
                row["image_box_cm"] = [round(v, 2) for v in image_box(slide.image_size)[2:]]
            layout.append(row)
        images = sum(1 for slide in built if slide.image)
        disp = self.files.display_path(dst, boundary)
        backup_note = " (önceki sürüm yedeklendi)" if backup_path else ""
        res: dict[str, Any] = {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "created_path": str(dst),
            "absolute_path": str(dst),
            "last_file": str(dst),
            "slides": len(built),
            "embedded_images_count": images,
            "slide_layout": layout,
            "fit_checked": True,
            "summary": (f"Sunum oluşturuldu ve doğrulandı: {disp} ({len(built)} slayt, {images} görsel; metinlerin "
                        f"slayta sığdığı denetlendi){backup_note}") if verified
                       else f"Sunum yazıldı ancak doğrulanamadı: {' '.join(issues)}",
        }
        if backup_path:
            res["backup_path"] = backup_path
        return res

    def register_capabilities(self, registry: CapabilityRegistry) -> None:
        def _root(ctx):
            ws = ctx.get("workspace_root") if isinstance(ctx, dict) else None
            return Path(ws).resolve() if ws else self.files.root

        specs = [
            CapabilitySpec(
                name="archive.create",
                title_tr="Arşiv oluştur (.zip / .tar.gz)",
                description_tr="Dosya veya klasörü sıkıştırır ve doğrular. Seçilmiş dosyaları kopyalamadan `sources` ile ver.",
                category="files",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["archive_path"],
                    "properties": {
                        "source": {"type": "string", "minLength": 1, "maxLength": 400},
                        "sources": {"type": "array", "items": {"type": "string"}, "maxItems": 60},
                        "archive_path": {"type": "string", "minLength": 5, "maxLength": 400},
                        "overwrite": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.create_archive(
                    p.get("source", ""), p["archive_path"], overwrite=bool(p.get("overwrite", False)), root_override=_root(ctx),
                    conversation_id=ctx.get("conversation_id", ""), sources=p.get("sources"),
                ),
                source="documents",
            ),
            CapabilitySpec(
                name="archive.list",
                title_tr="Arşiv içeriğini listele",
                description_tr=".zip veya .tar.gz arşivindeki dosyaları çıkarmadan listeler.",
                category="files",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["archive_path"],
                    "properties": {"archive_path": {"type": "string", "minLength": 5, "maxLength": 400}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.list_archive(p["archive_path"], root_override=_root(ctx)),
                source="documents",
            ),
            CapabilitySpec(
                name="archive.extract",
                title_tr="Arşivi güvenle çıkar",
                description_tr="Zip-Slip ve sembolik bağlantı korumasıyla arşivi hedef klasöre çıkarır ve doğrular.",
                category="files",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["archive_path", "destination_dir"],
                    "properties": {
                        "archive_path": {"type": "string", "minLength": 5, "maxLength": 400},
                        "destination_dir": {"type": "string", "minLength": 1, "maxLength": 400},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.extract_archive(
                    p["archive_path"], p["destination_dir"], root_override=_root(ctx)
                ),
                source="documents",
            ),
            CapabilitySpec(
                name="office.create_document",
                title_tr="Belge oluştur ve isteğe bağlı PDF dışa aktar",
                description_tr="Word (.docx), ODT, PDF, Markdown veya HTML belge oluşturur; başlık, liste ve tablolarla.",
                category="documents",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["path", "title", "content"],
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 400},
                        "title": {"type": "string", "maxLength": 200},
                        "content": {"type": "string", "maxLength": 64000},
                        "export_pdf": {"type": "boolean"},
                        "pdf_path": {"type": "string", "maxLength": 400},
                        "overwrite": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.create_document(
                    p["path"],
                    str(p["title"]),
                    str(p["content"]),
                    export_pdf=bool(p.get("export_pdf", False)),
                    pdf_path=str(p.get("pdf_path", "")),
                    overwrite=bool(p.get("overwrite", False)),
                    root_override=_root(ctx),
                    conversation_id=ctx.get("conversation_id", ""),
                ),
                source="documents",
            ),
            CapabilitySpec(
                name="office.export_pdf",
                title_tr="Belgeyi PDF olarak dışa aktar",
                description_tr=("Mevcut metin/Markdown/HTML belgesini PDF’e dönüştürür ve okunabilirliğini doğrular. "
                                "Sonuçtaki page_layout her sayfanın başlangıç metnini, kelime ve görsel sayısını; "
                                "layout_warnings boş sayfa ve farklı görsel boyutlarını bildirir. Ekran görüntüsü "
                                "olmadan sayfa düzenini denetlemek için deneme çıktısına aktarıp bu alanları oku."),
                category="documents",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["source_path"],
                    "properties": {
                        "source_path": {"type": "string", "minLength": 1, "maxLength": 400},
                        "output_pdf": {"type": "string", "maxLength": 400},
                        "title": {"type": "string", "maxLength": 200},
                        "overwrite": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.export_pdf(
                    p["source_path"],
                    str(p.get("output_pdf", "")),
                    title=str(p.get("title", "")),
                    overwrite=bool(p.get("overwrite", False)),
                    root_override=_root(ctx),
                    conversation_id=ctx.get("conversation_id", ""),
                ),
                source="documents",
            ),
            CapabilitySpec(
                name="office.create_presentation",
                title_tr="Sunum (slayt) oluştur",
                description_tr=("16:9 OpenDocument sunumu (.odp) oluşturur: her slaytta başlık, maddeler, isteğe bağlı "
                                "çalışma alanı görseli (kırpılmadan çerçeveye sığdırılır), tarih/kaynak alt bilgisi ve "
                                "konuşmacı notu. LibreOffice Impress, ONLYOFFICE ve PowerPoint açar; ofis programı "
                                "veya ekran paylaşımı gerekmez. Taşacak metin yazmadan önce reddedilir; sonuç "
                                "slide_layout ile slayt başına içeriği bildirir. Sunum, slayt, presentation, Impress."),
                category="documents",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["path", "slides"],
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 400},
                        "title": {"type": "string", "maxLength": 200},
                        "slides": {
                            "type": "array", "minItems": 1, "maxItems": 30,
                            "items": {
                                "type": "object",
                                "required": ["title"],
                                "properties": {
                                    "title": {"type": "string", "minLength": 1, "maxLength": 200},
                                    "bullets": {"type": "array", "maxItems": 8,
                                                "items": {"type": "string", "maxLength": 400}},
                                    "image": {"type": "string", "maxLength": 400},
                                    "footer": {"type": "string", "maxLength": 200},
                                    "notes": {"type": "string", "maxLength": 2000},
                                },
                                "additionalProperties": False,
                            },
                        },
                        "overwrite": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.create_presentation(
                    p["path"],
                    str(p.get("title", "")),
                    p["slides"],
                    overwrite=bool(p.get("overwrite", False)),
                    root_override=_root(ctx),
                    conversation_id=ctx.get("conversation_id", ""),
                ),
                source="documents",
            ),
            CapabilitySpec(
                name="office.create_spreadsheet",
                title_tr="Elektronik tablo oluştur ve hesapla (.ods / .csv)",
                description_tr="Her satır başlıklarla aynı sayıda metin veya sayı hücresi içeren JSON dizisidir; örnek rows: [[\"Konsole\", 1486.0]]. sum_column sıfır tabanlıdır. Tablo diskten yeniden okunur.",
                category="documents",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["path", "headers", "rows"],
                    "properties": {
                        "path": {"type": "string", "minLength": 5, "maxLength": 400},
                        "headers": {"type": "array", "items": {"type": "string"}},
                        "rows": {"type": "array", "items": {"type": "array", "items": {"type": ["string", "number"]}}},
                        "sum_column": {"type": "integer", "minimum": 0, "maximum": 20},
                        "overwrite": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.create_spreadsheet(
                    p["path"],
                    list(p["headers"]),
                    list(p["rows"]),
                    sum_column=p.get("sum_column"),
                    overwrite=bool(p.get("overwrite", False)),
                    root_override=_root(ctx),
                    conversation_id=ctx.get("conversation_id", ""),
                ),
                source="documents",
            ),
            CapabilitySpec(
                name="documents.read_document",
                title_tr="Belge içeriğini sayfa referanslarıyla oku (PDF/DOCX/MD/CSV/TXT)",
                description_tr=(
                    "İzin verilen çalışma alanındaki PDF, DOCX, Markdown, CSV veya metin belgelerini "
                    "yerel ayrıştırıcılarla (pdftotext / stdlib XML) sayfa veya bölüm referanslarıyla salt okunur okur."
                ),
                category="documents",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 400},
                        "query": {"type": "string", "maxLength": 160},
                        "max_chars": {"type": "integer", "minimum": 400, "maximum": 12000},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.read_document(
                    p["path"],
                    query=str(p.get("query") or ""),
                    max_chars=int(p.get("max_chars", 6000)),
                    root_override=_root(ctx),
                ),
                source="documents",
            ),
        ]
        for spec in specs:
            registry.register(spec, replace=True)

    def read_document(
        self,
        path: str,
        *,
        query: str = "",
        max_chars: int = 6000,
        root_override: Path | None = None,
    ) -> dict[str, Any]:
        """Read PDF/DOCX/ODS/CSV/MD/TXT document locally with page/section citations (zero heavy ML deps)."""
        import xml.etree.ElementTree as ET
        import zipfile

        boundary = (root_override or self.files.root).resolve()
        target = self.files.resolve_safe_path(path, must_exist=True, allow_dir=False, root_override=boundary)
        disp = self.files.display_path(target, boundary)
        ext = target.suffix.casefold()
        limit = max(400, min(12000, int(max_chars or 6000)))
        pages: list[dict[str, Any]] = []
        no_text: list[int] = []

        if ext == ".pdf":
            raw_pdf = _extract_pdf_text(target)
            if not raw_pdf:
                return {
                    "ok": False,
                    "verified": False,
                    "path": disp,
                    "error": "PDF metni çıkarılamadı (taranmış görüntü tabanlı PDF veya pdftotext eksik olabilir).",
                    "summary": f"{disp} PDF metni çıkarılamadı.",
                }
            for idx, page_txt in enumerate(raw_pdf.removesuffix("\f").split("\f"), start=1):
                cleaned = page_txt.strip()
                if cleaned:
                    pages.append({"page": idx, "text": cleaned})
                else:
                    no_text.append(idx)
        elif ext == ".docx":
            try:
                with zipfile.ZipFile(target, "r") as zf:
                    xml_bytes = zf.read("word/document.xml")
                root_el = ET.fromstring(xml_bytes)
                paras: list[str] = []
                for p_el in root_el.iter():
                    if p_el.tag.endswith("}p"):
                        texts = [t.text for t in p_el.iter() if t.tag.endswith("}t") and t.text]
                        if texts:
                            paras.append("".join(texts))
                full_txt = "\n".join(paras).strip()
                pages.append({"page": 1, "text": full_txt})
            except Exception as exc:
                return {"ok": False, "verified": False, "path": disp, "error": f"DOCX okunamadı: {exc}", "summary": f"{disp} okunamadı."}
        elif ext in (".txt", ".md", ".csv", ".tsv", ".json", ".log", ".py", ".html", ".htm", ".yaml", ".yml", ".toml", ".ini"):
            raw = target.read_text(encoding="utf-8", errors="replace")
            pages.append({"page": 1, "text": raw})
        else:
            raise PolicyError(f"Desteklenmeyen belge biçimi: {ext or '(uzantısız)'}")

        q_low = str(query or "").strip().casefold()
        matched_pages: list[dict[str, Any]] = []
        used = 0
        for pg in pages:
            txt = pg["text"]
            if q_low and q_low not in txt.casefold():
                continue
            rem = limit - used
            if rem <= 0:
                break
            chunk = txt[:rem]
            used += len(chunk)
            matched_pages.append({"page": pg["page"], "text": chunk, "truncated": len(txt) > len(chunk)})

        total = len(pages) + len(no_text)
        blank = {"pages_without_text": no_text[:40]} if no_text else {}
        blank_note = (f" {len(no_text)} sayfada metin yok (sayfa {', '.join(map(str, no_text[:12]))}"
                      + (", …" if len(no_text) > 12 else "") + "); bunlar görsel veya taranmış sayfa olabilir." if no_text else "")
        if q_low and not matched_pages:
            return {
                "ok": True,
                "verified": True,
                "path": disp,
                "page_count": total,
                **blank,
                "matched_pages": [],
                "summary": f"{disp} ({total} sayfa) içinde '{query}' eşleşmesi bulunamadı.{blank_note}",
            }

        return {
            "ok": True,
            "verified": True,
            "path": disp,
            "format": ext.lstrip("."),
            "page_count": total,
            **blank,
            "pages": matched_pages,
            "summary": (
                f"{disp} okundu ({total} sayfa, {len(matched_pages)} sayfa döndürüldü"
                + (f", sorgu='{query}'" if q_low else "")
                + ")." + blank_note
            ),
        }
