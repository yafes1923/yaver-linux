"""Render a small Markdown subset using only application-generated safe HTML."""
from html import escape
import re

# A full digest has up to 24 entries with two sources each, plus weather.
MAX_MESSAGE_SOURCES = 50
_SOURCE_APPENDIX = re.compile(
    r'(?im)^\s*(?:#{1,6}\s*)?(?:\*\*)?'
    r'(?:kaynaklar(?:\s+ve\s+[^\n:*]+)?|kaynakça|referanslar|sources)'
    r'(?:\*\*)?\s*(?:[—–-].*)?[:：]?\s*$'
)


def command_preview_allowed(text):
    """Keep explicit credential material out of rendered and copied previews."""
    from .memory_store import credential

    return not (credential(text) or re.search(
        r"(?i)(?:-----BEGIN [A-Z ]*PRIVATE KEY-----"
        r"|[\w+.-]+://[^/\s:@]+:[^/\s@]+@"
        r"|(?:authorization|x[-_](?:api[-_]key|auth[-_]token))\s*:"
        r"|(?:--(?:password|passphrase|api[-_]key|token|secret|client[-_]secret)"
        r"|\b(?:curl|wget)\b[^\n]*\s(?:-u|--user|--http-password)"
        r"|\bsshpass\b[^\n]*\s-p)(?:=|\s+)"
        r"|[?&](?:key|token|api[-_]?key|password|secret)="
        r"|\b(?:token|secret|client_secret|access_key|private_key)\s*[:=]\s*\S+"
        r"|\b(?:github_pat_|gh[pousr]_|xox[baprs]-|AKIA)[\w-]{12,}"
        r"|\b[\w-]*(?:TOKEN|API_KEY|PASSWORD|SECRET)=[^\s]+)", text
    ))


def message_blocks(text):
    blocks = []
    start = 0
    for match in re.finditer(r'```([^\n`]*)\n(.*?)(?:```|\Z)', text, re.S):
        if match.start() > start:
            blocks.append({'code': False, 'language': '', 'text': text[start:match.start()]})
        blocks.append({'code': True, 'language': match[1][:30], 'text': match[2].rstrip('\n')})
        start = match.end()
    if start < len(text):
        blocks.append({'code': False, 'language': '', 'text': text[start:]})
    return blocks


def message_display_blocks(text, show_sources):
    if show_sources:
        return message_blocks(text)
    visible = []
    for block in message_blocks(text):
        footer = None if block['code'] else _SOURCE_APPENDIX.search(block['text'])
        visible.append(dict(block, text=block['text'][:footer.start()]) if footer else block)
        if footer:
            break
    return visible


_PLAIN_VALUE_RE = re.compile(
    r'^(?:'
    r'[+-]?\d+(?:[.,]\d+)?(?:\s*[-–]\s*[+-]?\d+(?:[.,]\d+)?)?(?:\s*(?:°C|°F|%|ms|sn|s|dk|sa|Hz|kHz|MHz|GHz|B|KB|MB|GB|TB|KiB|MiB|GiB|TiB|W|mW|V|mV|RPM|FPS|px|km/sa))?'
    r'|%\d+(?:[.,]\d+)?'
    r'|\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2})?'
    r'|v?\d+\.\d+(?:\.\d+)*(?:-[A-Za-z0-9._-]+)?'
    r')$',
    re.I,
)
_PLAIN_TECH_WORD_RE = re.compile(
    r'^[A-Za-zÇĞİÖŞÜçğıöşü0-9]+(?:[\s-][A-Za-zÇĞİÖŞÜçğıöşü0-9]+){0,2}$'
)


def _is_genuine_inline_code(literal: str) -> bool:
    """Keep monospace code chips for commands, paths, flags, config keys, and code identifiers.

    Ordinary numbers, temperatures, percentages, units, and plain hardware/OS nouns
    render cleanly as regular text rather than bright inline-code chips.
    """
    val = str(literal or '').strip()
    if not val:
        return False
    if _PLAIN_VALUE_RE.fullmatch(val):
        return False
    # Paths, flags, key=value, dotted/underscored identifiers, function calls, hex/PCI/USB IDs, pipes/globs
    if re.search(r'[/\\=~<>*|&;$`{}()\[\]:_.]|--[A-Za-z0-9]|^[.-][A-Za-z0-9]', val):
        return True
    # Multi-token shell commands (e.g. "pacman -Syu", "systemctl status foo")
    if ' ' in val and re.search(r'(?:^|\s)-[A-Za-z0-9]|^(?:sudo|pkexec|pacman|paru|yay|flatpak|systemctl|journalctl|lsusb|lspci|ip|git|python|python3|pip|uv|bwrap|kwin|agy|codex|snapper|btrfs|mount|umount|chmod|chown|cat|grep|find|curl)\b', val):
        return True
    if _PLAIN_TECH_WORD_RE.fullmatch(val) and len(val) <= 28:
        return False
    return True


def _soft_break_url(url_text: str) -> str:
    """Insert zero-width space break opportunities into long URLs so Qt RichText wraps without overflow."""
    escaped = escape(url_text)
    if len(url_text) < 28:
        return escaped
    return re.sub(r'([/?&=#._-])', r'\1&#8203;', escaped)


def canonical_source_url(url: str) -> str:
    """Normalize URL for citation deduplication (strip tracking params, fragment, www., trailing slash)."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    try:
        parts = urlsplit(str(url or '').strip())
    except Exception:
        return str(url or '').strip()
    scheme = (parts.scheme or 'https').lower()
    host = (parts.hostname or '').lower()
    if host.startswith('www.'):
        host = host[4:]
    port = f':{parts.port}' if parts.port and not ((scheme == 'https' and parts.port == 443) or (scheme == 'http' and parts.port == 80)) else ''
    path = re.sub(r'/+', '/', parts.path or '/')
    if path != '/' and path.endswith('/'):
        path = path[:-1]
    drop_keys = {
        'utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content',
        'fbclid', 'gclid', 'ref', 'ref_src', 'mc_cid', 'mc_eid', 'spm', 'si', 'yclid',
    }
    kept_q = [
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in drop_keys and not k.lower().startswith('utm_')
    ]
    query = urlencode(kept_q, doseq=True)
    return urlunsplit((scheme, host + port, path, query, ''))


_LINK_PRIVATE_PARTS = frozenset({
    '.ssh', '.gnupg', '.aws', '.kube', '.codex', '.gemini', '.pki', 'keyrings', 'kwalletd', '.mozilla',
})


def local_file_uri(raw):
    """file:// address for an existing file of the owner that may be shown as a link; '' otherwise.

    Scripts and programs are linked too, but a click only opens their folder (Controller.openSource).
    """
    from pathlib import Path
    from urllib.parse import unquote, urlsplit
    value = str(raw or '').strip().strip('<>')
    if value.startswith('file://'):
        parts = urlsplit(value)
        if parts.netloc not in ('', 'localhost'):
            return ''
        value = unquote(parts.path)
    if not value.startswith(('/', '~/')) or len(value) > 1000 or '\0' in value:
        return ''
    try:
        path = Path(value).expanduser()
        if not path.is_file() and '%' in value:
            path = Path(unquote(value)).expanduser()
        path = path.resolve()
        home = Path.home().resolve()
        if not path.is_file() or not (path.is_relative_to(home) or path.is_relative_to('/tmp')):
            return ''
    except (OSError, RuntimeError, ValueError):
        return ''
    if _LINK_PRIVATE_PARTS & set(path.parts):
        return ''
    return path.as_uri()


_DIRECT_VIDEO_LINK_RE = re.compile(
    r'^https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?[^\s<>]*v=|shorts/|live/|embed/)|youtu\.be/|vimeo\.com/\d+|dailymotion\.com/video/)',
    re.I,
)
_GENERIC_LINK_LABEL_RE = re.compile(
    r'(?i)\s*(?:kaynak(?:\s*\d+)?|source(?:\s*\d+)?|link|bağlantı|baglanti|https?://\S+)\s*'
)


def _is_direct_video_link(url: str) -> bool:
    return bool(url and _DIRECT_VIDEO_LINK_RE.match(url))


def _inline(text, show_sources, sources, link_color='#22D3EE', code_color='#E2E2E5', code_bg='#242426', *, explicit_links=False, light_export=False):
    # Model HTML is always escaped; images never become resource-loading tags.
    tokens = re.compile(
        r'`([^`\n]+)`|!?\[([^\]\n]*)\]\((<[^>\n]*>|(?:file://|~/|/)[^)\n]*|[^\s)]*)(?:\s+"[^"]*")?\)|(https?://[^\s<>]+)'
        r'|\[Kaynak ([1-9][0-9]?)\]'
        r'|((?<![\w/.~])(?:file://|~/|/home/|/tmp/)[^\s<>`*"\')\]]+\.[A-Za-z0-9]{1,8}(?![\w/]))'
        r'|\\([*`_{}\[\]()#+.!|>~-])'
    )

    def _semantic_badges(html_val):
        # Color + explicit text label only for clear key: status patterns (never color alone).
        def _repl(m):
            prefix, word = m.group(1), m.group(2)
            low = word.casefold()
            if low in ('sağlıklı', 'başarılı', 'doğrulandı', 'aktif', 'tamamlandı'):
                col = '#3EB472'
            elif low in ('başarısız', 'kritik', 'hata', 'engellendi', 'çöktü'):
                col = '#DC5C5C'
            elif low in ('yüksek', 'uyarı', 'bekliyor', 'kısmi', 'sınırlı'):
                col = '#D4A742'
            else:
                return m.group(0)
            return f'{prefix}<span style="color:{col};font-weight:600">{word}</span>'
        return re.sub(
            r'((?:^|:\s+|·\s+))(Sağlıklı|Başarılı|Doğrulandı|Aktif|Tamamlandı|Başarısız|Kritik|Hata|Engellendi|Yüksek|Uyarı|Bekliyor|Kısmi)\b',
            _repl,
            html_val,
        )

    def emphasis(value):
        value = escape(value)
        value = re.sub(r'~~(.+?)~~', r'<s>\1</s>', value)
        value = re.sub(r'\*\*(.+?)\*\*|__(.+?)__', lambda m: '<b>' + (m[1] or m[2]) + '</b>', value)
        value = re.sub(r'(?<!\w)\*([^*\n]+)\*(?!\w)', r'<i>\1</i>', value)
        value = re.sub(r'(?<!\w)_([^_\n]+)_(?!\w)', r'<i>\1</i>', value)
        value = value.replace('**', '').replace('__', '')
        return _semantic_badges(value)

    parts, position = [], 0
    for match in tokens.finditer(text):
        parts.append(emphasis(text[position:match.start()]))
        if match[7] is not None:
            parts.append(escape(match[7]))
        elif match[1] is not None:
            literal = match[1] if command_preview_allowed(match[1]) else 'Gizli bilgi gizlendi.'
            local = '' if light_export else local_file_uri(literal)
            if local:
                parts.append(f'<a style="color:{link_color}" href="{escape(local, quote=True)}">{_soft_break_url(literal)}</a>')
            elif _is_genuine_inline_code(literal):
                if light_export:
                    parts.append(
                        f'<code style="font-family:monospace;background-color:{code_bg};color:{code_color};padding:1px 4px;border-radius:3px">'
                        + escape(literal) + '</code>'
                    )
                else:
                    parts.append(
                        f'<span style="font-family:monospace;background-color:{code_bg};color:{code_color}">&nbsp;'
                        + escape(literal) + '&nbsp;</span>'
                    )
            else:
                parts.append('<span style="font-weight:600">' + escape(literal) + '</span>')
        elif match[6] is not None:
            local = '' if light_export else local_file_uri(match[6])
            parts.append(f'<a style="color:{link_color}" href="{escape(local, quote=True)}">{_soft_break_url(match[6])}</a>'
                         if local else escape(match[6]))
        elif match[3] is not None and not light_export and not match[0].startswith('!') and (local := local_file_uri(match[3])):
            # The owner's own file is not a citation; it stays clickable when sources are hidden.
            parts.append(f'<a style="color:{link_color}" href="{escape(local, quote=True)}">{emphasis(match[2] or match[3])}</a>')
        elif match[5] is not None:
            idx = int(match[5]) - 1
            url = sources[idx] if idx < len(sources) else ''
            if url and show_sources:
                parts.append(f'<a style="color:{link_color};text-decoration:none;font-weight:600" href="{escape(url, quote=True)}">[Kaynak&nbsp;{idx+1}]</a>')
            elif show_sources:
                parts.append(emphasis(match[0]))
        else:
            label, url = match[2], match[3] or match[4] or ''
            try:
                from .network.web import safe_url
                url = safe_url(url.rstrip('.,;'))
            except ValueError:
                url = ''
            raw_lbl = label if label is not None else ''
            is_named_video_link = bool(
                url
                and not match[0].startswith('!')
                and _is_direct_video_link(url)
                and (label is not None and bool(raw_lbl.strip()) and not _GENERIC_LINK_LABEL_RE.fullmatch(raw_lbl))
            )
            allow_link = (show_sources or explicit_links or is_named_video_link) and bool(url) and not match[0].startswith('!')
            # When sources are hidden by default, drop generic citation labels ("Kaynak", "Kaynak 1", "Link") too.
            if not show_sources and not explicit_links and not is_named_video_link and label is not None and _GENERIC_LINK_LABEL_RE.fullmatch(raw_lbl):
                label_out = ''
            else:
                if label is not None:
                    label_out = _soft_break_url(label) if label.startswith(('http://', 'https://')) else emphasis(label)
                else:
                    label_out = _soft_break_url(url) if allow_link else ''
            if allow_link:
                parts.append(f'<a style="color:{link_color}" href="' + escape(url, quote=True) + '">' + label_out + '</a>')
            else:
                parts.append(label_out)
        position = match.end()
    parts.append(emphasis(text[position:]))
    value = ''.join(parts)
    if not show_sources:
        value = re.sub(r'\s*\(\s*\)', '', value)
        value = re.sub(r'\s*\[\d+(?:[,–-]\s*\d+)*\]', '', value)
    return value


def _split_table_row(line):
    row = line.strip()
    if row.startswith('|'):
        row = row[1:]
    if row.endswith('|'):
        row = row[:-1]
    return [cell.strip() for cell in row.split('|')]


def _is_table_sep(line):
    return bool(re.fullmatch(r'\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*', line))


def _render_table(rows, show_sources, sources, link_color, inline_code, border_col, header_bg, alt_bg, inline_bg='#242426', *, explicit_links=False, light_export=False):
    if not rows:
        return ''
    header = rows[0]
    body = rows[1:]
    out = [f'<table style="border-collapse:collapse;margin:8px 0 12px 0;width:100%">']
    out.append('<thead><tr>' if light_export else '<tr>')
    for cell in header:
        out.append(
            f'<th align="left" style="padding:6px 10px;background-color:{header_bg};'
            f'border:1px solid {border_col};font-weight:bold">'
            + _inline(cell, show_sources, sources, link_color, inline_code, inline_bg, explicit_links=explicit_links, light_export=light_export) + '</th>'
        )
    out.append('</tr></thead><tbody>' if light_export else '</tr>')
    for ridx, row in enumerate(body):
        bg = f'background-color:{alt_bg};' if ridx % 2 == 1 else ''
        out.append('<tr>')
        for cell in row:
            out.append(
                f'<td style="padding:6px 10px;{bg}border:1px solid {border_col}">'
                + _inline(cell, show_sources, sources, link_color, inline_code, inline_bg, explicit_links=explicit_links, light_export=light_export) + '</td>'
            )
        out.append('</tr>')
    out.append('</tbody></table>' if light_export else '</table>')
    return ''.join(out)


def message_html(text, show_sources=False, source_items=(), theme='obsidian', *, explicit_links=False, light_export=False):
    from .network.web import safe_url
    is_blue = theme == 'classic_blue'
    if light_export:
        code_bg = '#F3F4F6'
        inline_bg = '#F1F5F9'
        code_fg = '#111827'
        link_color = '#0369A1'
        inline_code = '#0F172A'
        quote_bg = '#F8FAFC'
        quote_border = '#0284C7'
        hr_color = '#CBD5E1'
        table_border = '#CBD5E1'
        table_header = '#F1F5F9'
        table_alt = '#F8FAFC'
    elif theme == 'sandstone':
        code_bg = '#F3EDE2'
        inline_bg = '#EDE4D6'
        code_fg = '#1C2433'
        link_color = '#8E3514'
        inline_code = '#1C2433'
        quote_bg = '#F5EDE2'
        quote_border = '#A8401A'
        hr_color = '#D3C7B3'
        table_border = '#D3C7B3'
        table_header = '#EFE6D8'
        table_alt = '#F8F3EA'
    else:
        code_bg = '#0b1523' if is_blue else '#101010'
        inline_bg = '#1F242B' if is_blue else '#242426'
        code_fg = '#e2e4e8' if is_blue else '#e8e8e8'
        link_color = '#73ded1' if is_blue else '#22D3EE'
        inline_code = '#E2E4E8' if is_blue else '#E2E2E5'
        quote_bg = '#0e1e2e' if is_blue else '#141A1C'
        quote_border = '#39d9eb' if is_blue else '#22D3EE'
        hr_color = '#294256' if is_blue else '#2C2C2C'
        table_border = '#294256' if is_blue else '#292929'
        table_header = '#122536' if is_blue else '#1f1f1f'
        table_alt = '#0d1a28' if is_blue else '#151515'

    heading_color = '#1C2433' if theme == 'sandstone' else '#F2F5F8'
    quote_text = '#384255' if theme == 'sandstone' else '#B8C7D1'
    sources = []
    for item in source_items[:MAX_MESSAGE_SOURCES]:
        try:
            sources.append(safe_url(item.get('url', '')))
        except (ValueError, AttributeError):
            sources.append('')
    if not show_sources:
        text = re.sub(
            r'(?im)^\s*(?:Arama/veri kaynağı:.*|Kaynak:\s*[^\n]*|(?:Brave LLM Context(?: \+ Brave News)?|Brave Search|SearXNG)(?: · Önbellek)?)\s*$',
            '', text,
        )
        text = re.sub(
            r'(?im)^\s*(?:Tarama|Erişim)(?: zamanı| tarihi)?:[^\n]*$',
            lambda m: m[0] if re.search(r'doğrulanamadı|okunamadı|alınamadı', m[0], re.I) else '',
            text,
        )
        text = re.sub(r'(?im)^\s*\[resmî kaynak:[^\]\n]*\]\(https?://[^)\n]+\)\s*$', '', text)
        footer = _SOURCE_APPENDIX.search(text)
        if footer:
            text = text[:footer.start()]
    text = re.sub(r'[^]*', '', text)
    # Collapse excessive blank lines cleanly for tidy presentation.
    text = re.sub(r'\n{3,}', '\n\n', text).strip()
    rendered = []
    for block in message_blocks(text):
        if block['code']:
            lang_low = str(block.get('language') or '').strip().lower()
            if lang_low in ('yaver-chart', 'chart'):
                rendered.append(
                    f'<p style="margin:6px 0;padding:8px 10px;background-color:{quote_bg};'
                    f'border:1px solid {table_border};color:{link_color}"><b>Grafik hazırlanıyor…</b></p>'
                )
                continue
            if lang_low in ('yaver-card', 'card', 'jarvis-weather', 'weather'):
                lbl = 'Hava durumu kartı hazırlanıyor…' if 'weather' in lang_low else 'Özet kartı hazırlanıyor…'
                rendered.append(
                    f'<p style="margin:6px 0;padding:8px 10px;background-color:{quote_bg};'
                    f'border:1px solid {table_border};color:{link_color}"><b>{lbl}</b></p>'
                )
                continue
            rendered.append(
                f'<pre style="font-family:monospace;background-color:{code_bg};color:{code_fg};margin:8px 0">'
                + escape(block['text'] if command_preview_allowed(block['text'])
                         else 'Gizli bilgi içeren komut gösterilmiyor.') + '</pre>'
            )
            continue
        paragraph, list_stack, quote_lines = [], [], []

        def flush():
            if paragraph:
                if light_export:
                    rendered.append('<p style="margin:0 0 10px 0;line-height:1.55">' + '<br/>'.join(paragraph) + '</p>')
                else:
                    rendered.append('<p style="margin-top:0;margin-bottom:9px;line-height:148%">' + '<br/>'.join(paragraph) + '</p>')
                paragraph.clear()

        def flush_quote():
            if quote_lines:
                if light_export:
                    rendered.append(
                        f'<blockquote style="margin:8px 0 12px 0;padding:8px 12px;border-left:3px solid {quote_border};'
                        f'background-color:{quote_bg};color:#374151">'
                        + '<br/>'.join(quote_lines)
                        + '</blockquote>'
                    )
                else:
                    rendered.append(
                        f'<table style="border-collapse:collapse;margin:6px 0 10px 0;width:100%"><tr>'
                        f'<td width="3" style="background-color:{quote_border};padding:0"></td>'
                        f'<td style="background-color:{quote_bg};padding:7px 11px;color:{quote_text};line-height:145%">'
                        + '<br/>'.join(quote_lines)
                        + '</td></tr></table>'
                    )
                quote_lines.clear()

        def close_lists(target_depth=0):
            while len(list_stack) > target_depth:
                _, tag = list_stack.pop()
                rendered.append(f'</{tag}>')

        raw_lines = block['text'].splitlines()
        i = 0
        while i < len(raw_lines):
            line = raw_lines[i]
            # Detect Markdown table: header row with '|' followed by separator row
            if '|' in line and i + 1 < len(raw_lines) and _is_table_sep(raw_lines[i + 1]):
                close_lists(0)
                flush_quote()
                flush()
                table_rows = [_split_table_row(line)]
                i += 2
                while i < len(raw_lines) and '|' in raw_lines[i] and raw_lines[i].strip():
                    table_rows.append(_split_table_row(raw_lines[i]))
                    i += 1
                rendered.append(_render_table(
                    table_rows, show_sources, sources, link_color, inline_code,
                    table_border, table_header, table_alt, inline_bg,
                    explicit_links=explicit_links, light_export=light_export,
                ))
                continue

            heading = re.match(r'^(\s{0,3})(#{1,6})\s+(.+?)\s*#*$', line)
            quote = re.match(r'^\s*>\s?(.*)$', line)
            bullet = re.match(r'^(\s*)(?:([-+*])|(\d+[.)]))\s+(.+)$', line)

            if not quote:
                flush_quote()

            if not bullet:
                close_lists(0)

            if not line.strip():
                flush()
            elif re.fullmatch(r'\s*(?:-{3,}|\*{3,}|_{3,})\s*', line):
                flush()
                if light_export:
                    rendered.append(f'<hr style="border:none;border-top:1px solid {hr_color};margin:10px 0"/>')
                else:
                    rendered.append(
                        f'<table style="border-collapse:collapse;margin:8px 0;width:100%"><tr>'
                        f'<td style="border-top:1px solid {hr_color};height:1px;font-size:1px">&nbsp;</td>'
                        f'</tr></table>'
                    )
            elif quote:
                flush()
                qtxt = quote.group(1).strip()
                if qtxt:
                    quote_lines.append(_inline(qtxt, show_sources, sources, link_color, inline_code, inline_bg, explicit_links=explicit_links, light_export=light_export))
            elif heading:
                flush()
                level = len(heading.group(2))
                if light_export:
                    h_tag = f'h{min(level, 4)}'
                    hsize = {1: 20, 2: 17, 3: 15, 4: 14}.get(level, 14)
                    rendered.append(
                        f'<{h_tag} style="margin:12px 0 6px 0;font-size:{hsize}px;color:#0F172A;font-weight:700">'
                        + _inline(heading.group(3), show_sources, sources, link_color, inline_code, inline_bg, explicit_links=explicit_links, light_export=light_export)
                        + f'</{h_tag}>'
                    )
                else:
                    hsize = {1: 18, 2: 16, 3: 15}.get(level, 14)
                    hcolor = link_color if level == 1 else heading_color
                    rendered.append(
                        f'<p style="margin-top:10px;margin-bottom:6px;font-size:{hsize}px;color:{hcolor}"><b>'
                        + _inline(heading.group(3), show_sources, sources, link_color, inline_code, inline_bg, explicit_links=explicit_links, light_export=light_export)
                        + '</b></p>'
                    )
            elif bullet:
                flush()
                indent = len(bullet.group(1).replace('\t', '  '))
                kind = 'ol' if bullet.group(3) else 'ul'
                ol_start = 1
                if kind == 'ol':
                    num_m = re.match(r'^(\d+)', bullet.group(3))
                    if num_m:
                        ol_start = max(1, int(num_m.group(1)))
                open_tag = (
                    f'<ol start="{ol_start}" style="margin-top:2px;margin-bottom:8px">'
                    if kind == 'ol' and ol_start > 1
                    else f'<{kind} style="margin-top:2px;margin-bottom:8px">'
                )
                item_body = bullet.group(4)
                # Task list checkboxes (- [x] / - [ ])
                task_m = re.match(r'^\[([ xX])\]\s+(.+)$', item_body)
                if task_m:
                    checked = task_m.group(1).lower() == 'x'
                    box = '<span style="color:#3EB472;font-weight:bold">&#9745;</span>&nbsp;' if checked else '<span style="color:#8A8A8A">&#9744;</span>&nbsp;'
                    item_html = box + _inline(task_m.group(2), show_sources, sources, link_color, inline_code, inline_bg, explicit_links=explicit_links, light_export=light_export)
                else:
                    item_html = _inline(item_body, show_sources, sources, link_color, inline_code, inline_bg, explicit_links=explicit_links, light_export=light_export)
                while list_stack and indent < list_stack[-1][0]:
                    _, tag = list_stack.pop()
                    rendered.append(f'</{tag}>')
                if not list_stack or indent > list_stack[-1][0]:
                    list_stack.append((indent, kind))
                    rendered.append(open_tag)
                elif list_stack[-1][1] != kind:
                    _, tag = list_stack.pop()
                    rendered.append(f'</{tag}>')
                    list_stack.append((indent, kind))
                    rendered.append(open_tag)
                rendered.append('<li>' + item_html + '</li>')
            else:
                paragraph.append(_inline(line, show_sources, sources, link_color, inline_code, inline_bg, explicit_links=explicit_links, light_export=light_export))
            i += 1
        close_lists(0)
        flush_quote()
        flush()
    return ''.join(rendered)


def source_reply_index(messages):
    """Sources belong to the latest user turn, including split assistant replies."""
    start = next((i + 1 for i in range(len(messages) - 1, -1, -1) if messages[i].get('role') == 'user'), 0)
    return next((i for i in range(len(messages) - 1, start - 1, -1) if messages[i].get('role') == 'assistant' and message_sources(messages[i])), -1)


def message_sources(message):
    from .network.web import safe_url
    if (message.get('researchOutcome') == 'insufficient'
            or (message.get('status') == 'Tamamlanamadı' and message.get('researchVerified') is not True)):
        return []
    sources, seen = [], set()
    candidates = list(message.get('sources') or [])
    for item in candidates:
        try:
            url = safe_url(item.get('url', ''))
        except (ValueError, AttributeError):
            continue
        dedup_key = canonical_source_url(url)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        sources.append(dict(item, url=url))
        if len(sources) >= MAX_MESSAGE_SOURCES:
            break
    return sources


def headline_and_body(text):
    """Split a grounded claim at a sentence boundary, preserving all its words."""
    clean = ' '.join(text.replace('**', '').split())
    if not clean:
        return 'Haber', ''
    boundary = re.search(r'(?<=[!?;])\s+|(?<=[a-zçğıöşü]{3}\.)\s+(?=[A-ZÇĞİÖŞÜ])', clean, re.I)
    first, rest = (clean[:boundary.start()], clean[boundary.end():]) if boundary else (clean, '')
    # Source links and publisher attribution are kept by the agenda renderer.
    # A title is never created by chopping off a fixed number of words.
    attribution = re.match(
        r"^[A-ZÇĞİÖŞÜ][^.?!;,:]{1,65}?['’](?:e|a|ye|ya) göre\s*,?\s+",
        first,
    )
    if attribution and len(first[attribution.end():].split()) >= 4:
        headline = first[attribution.end():].rstrip('.…;')
    else:
        headline = first.rstrip('.…;')
    return headline[:1].upper() + headline[1:], rest


def article_sources(message, number):
    """Only our verified headline blocks can resolve ordinal source requests."""
    if message.get('researchVerified') is not True:
        return []
    blocks = re.findall(r'(?m)^### (?!#)([^\n]+)\n([\s\S]*?)(?=^#{1,3} |\Z)', message.get('text',''))
    if not 0 < number <= len(blocks):
        return []
    ordinals = {int(index) for index in re.findall(r'\[Kaynak ([1-9][0-9]?)\]', blocks[number - 1][1])}
    verified = message.get('sources') or ()
    if ordinals:
        return message_sources(dict(sources=[item for index, item in enumerate(verified,1) if index in ordinals]))
    items = message.get('items') or ()
    if isinstance(items, list) and len(items) >= number:
        item = items[number - 1]
        if isinstance(item, dict):
            item_sources = item.get('sources')
            if isinstance(item_sources, list) and item_sources:
                return message_sources(dict(sources=item_sources))
            item_url = item.get('id') or item.get('url') or ''
            if item_url:
                matched = [s for s in verified if isinstance(s, dict) and s.get('url') == item_url]
                if matched:
                    return message_sources(dict(sources=matched))
    if 0 < number <= len(verified):
        block_title = (blocks[number - 1][0] or '').casefold()
        matched = [
            s for s in verified
            if isinstance(s, dict) and (s.get('title') or '').casefold()
            and (s['title'].casefold() in block_title or block_title in s['title'].casefold())
        ]
        if matched:
            return message_sources(dict(sources=matched))
        return message_sources(dict(sources=[verified[number - 1]]))
    return []
