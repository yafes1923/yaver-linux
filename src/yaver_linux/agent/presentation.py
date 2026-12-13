"""Dependency-free OpenDocument presentations (.odp) for office.create_presentation.

The file is plain ODF 1.2 (zip + XML) that LibreOffice Impress, ONLYOFFICE and Calligra open natively. Layout
is fixed and checked before writing, so a slide whose text would overflow is refused instead of shipped.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

PAGE_W, PAGE_H = 28.0, 15.75  # cm, 16:9
MARGIN = 1.2
TITLE_Y, TITLE_H = 0.8, 2.4
BODY_Y, BODY_H = 3.7, 9.9
IMAGE_X, IMAGE_W, IMAGE_H = 15.6, 11.2, 6.3
FOOTER_Y, FOOTER_H = 14.1, 1.0
TITLE_PT, BODY_PT, FOOTER_PT = 28, 18, 11
MIME = "application/vnd.oasis.opendocument.presentation"

_NS = (' xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
       ' xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"'
       ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
       ' xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"'
       ' xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"'
       ' xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"'
       ' xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0"'
       ' xmlns:xlink="http://www.w3.org/1999/xlink" office:version="1.2"')


@dataclass
class Slide:
    title: str
    bullets: list[str]
    footer: str = ""
    notes: str = ""
    image: bytes | None = None  # JPEG bytes
    image_size: tuple[int, int] = (0, 0)


def _lines(text: str, width_cm: float, pt: float, factor: float) -> int:
    per_line = max(8, int(width_cm / (pt * factor * 2.54 / 72)))
    return sum(max(1, math.ceil(len(part) / per_line)) for part in text.split("\n"))


def fit_problems(index: int, slide: Slide) -> list[str]:
    """Conservative capacity check (average glyph width ~0.5 em, bold titles ~0.56 em)."""
    problems = []
    if _lines(slide.title, PAGE_W - 2 * MARGIN, TITLE_PT, 0.56) > 2:
        problems.append(f"{index}. slayt başlığı iki satıra sığmıyor; kısalt.")
    width = (IMAGE_X - MARGIN - 0.6) if slide.image else (PAGE_W - 2 * MARGIN)
    capacity = int(BODY_H / (BODY_PT * 1.45 * 2.54 / 72))
    used = sum(_lines(b, width - 0.8, BODY_PT, 0.5) for b in slide.bullets)
    if used > capacity:
        problems.append(f"{index}. slayttaki maddeler sığmıyor (yaklaşık {used} satır, alan {capacity} satır); "
                        "maddeleri kısalt veya azalt.")
    if _lines(slide.footer, PAGE_W - 2 * MARGIN, FOOTER_PT, 0.5) > 1:
        problems.append(f"{index}. slayt alt bilgisi tek satıra sığmıyor; kısalt.")
    return problems


def image_box(size: tuple[int, int]) -> tuple[float, float, float, float]:
    """Letterbox (never crop) an image into the fixed image frame: x, y, w, h in cm."""
    w, h = size
    scale = min(IMAGE_W / w, IMAGE_H / h)
    bw, bh = w * scale, h * scale
    return IMAGE_X + (IMAGE_W - bw) / 2, BODY_Y + (IMAGE_H - bh) / 2, bw, bh


def _frame(name: str, x: float, y: float, w: float, h: float, inner: str, style: str = "gr_text") -> str:
    return (f'<draw:frame draw:style-name="{style}" draw:name="{name}" svg:x="{x:.2f}cm" svg:y="{y:.2f}cm" '
            f'svg:width="{w:.2f}cm" svg:height="{h:.2f}cm">{inner}</draw:frame>')


def _paragraphs(text: str, style: str) -> str:
    return "".join(f'<text:p text:style-name="{style}">{escape(line)}</text:p>' for line in text.split("\n"))


def _content(deck_title: str, slides: list[Slide]) -> str:
    pages = []
    for index, slide in enumerate(slides, 1):
        body_w = (IMAGE_X - MARGIN - 0.6) if slide.image else (PAGE_W - 2 * MARGIN)
        items = "".join(f'<text:list-item>{_paragraphs(b, "P_body")}</text:list-item>' for b in slide.bullets)
        parts = [
            _frame("Başlık", MARGIN, TITLE_Y, PAGE_W - 2 * MARGIN, TITLE_H,
                   f"<draw:text-box>{_paragraphs(slide.title, 'P_title')}</draw:text-box>"),
            f'<draw:rect draw:style-name="gr_accent" svg:x="{MARGIN:.2f}cm" svg:y="{TITLE_Y + TITLE_H + 0.15:.2f}cm" '
            f'svg:width="3.00cm" svg:height="0.12cm"/>',
            _frame("Maddeler", MARGIN, BODY_Y, body_w, BODY_H,
                   f'<draw:text-box><text:list text:style-name="L_bullets">{items}</text:list></draw:text-box>'),
        ]
        if slide.image:
            x, y, w, h = image_box(slide.image_size)
            parts.append(_frame("Görsel", x, y, w, h,
                                f'<draw:image xlink:href="Pictures/slide{index}.jpg" xlink:type="simple" '
                                f'xlink:show="embed" xlink:actuate="onLoad"/>', style="gr_image"))
        if slide.footer:
            parts.append(_frame("Alt bilgi", MARGIN, FOOTER_Y, PAGE_W - 2 * MARGIN, FOOTER_H,
                                f"<draw:text-box>{_paragraphs(slide.footer, 'P_footer')}</draw:text-box>"))
        notes = ""
        if slide.notes:
            notes = ('<presentation:notes><draw:frame presentation:class="notes" svg:x="2cm" svg:y="14cm" '
                     f'svg:width="17cm" svg:height="10cm"><draw:text-box>{_paragraphs(slide.notes, "P_footer")}'
                     '</draw:text-box></draw:frame></presentation:notes>')
        pages.append(f'<draw:page draw:name="{escape(f"Slayt {index}")}" draw:style-name="dp_slide" '
                     f'draw:master-page-name="Yaver">{"".join(parts)}{notes}</draw:page>')
    return (f'<?xml version="1.0" encoding="UTF-8"?><office:document-content{_NS}>'
            '<office:automatic-styles>'
            '<style:style style:name="dp_slide" style:family="drawing-page">'
            '<style:drawing-page-properties draw:fill="solid" draw:fill-color="#ffffff"/></style:style>'
            '<style:style style:name="gr_text" style:family="graphic"><style:graphic-properties draw:stroke="none" '
            'draw:fill="none" draw:textarea-vertical-align="top" fo:padding="0cm" draw:auto-grow-height="false"/>'
            '</style:style>'
            '<style:style style:name="gr_image" style:family="graphic"><style:graphic-properties draw:stroke="none" '
            'draw:fill="none"/></style:style>'
            '<style:style style:name="gr_accent" style:family="graphic"><style:graphic-properties draw:stroke="none" '
            'draw:fill="solid" draw:fill-color="#167d87"/></style:style>'
            '<style:style style:name="P_title" style:family="paragraph"><style:paragraph-properties fo:line-height="110%"/>'
            f'<style:text-properties fo:font-size="{TITLE_PT}pt" fo:font-weight="bold" fo:color="#10263c" '
            'style:font-name="DejaVu Sans" fo:language="tr" fo:country="TR"/></style:style>'
            '<style:style style:name="P_body" style:family="paragraph">'
            '<style:paragraph-properties fo:margin-bottom="0.25cm" fo:line-height="120%"/>'
            f'<style:text-properties fo:font-size="{BODY_PT}pt" fo:color="#1b2c40" style:font-name="DejaVu Sans" fo:language="tr" fo:country="TR"/>'
            '</style:style>'
            '<style:style style:name="P_footer" style:family="paragraph">'
            f'<style:text-properties fo:font-size="{FOOTER_PT}pt" fo:color="#5b7082" style:font-name="DejaVu Sans" fo:language="tr" fo:country="TR"/>'
            '</style:style>'
            '<text:list-style style:name="L_bullets"><text:list-level-style-bullet text:level="1" text:bullet-char="•">'
            '<style:list-level-properties text:space-before="0cm" text:min-label-width="0.6cm"/>'
            '<style:text-properties fo:color="#167d87"/></text:list-level-style-bullet></text:list-style>'
            '</office:automatic-styles>'
            f'<office:body><office:presentation>{"".join(pages)}</office:presentation></office:body>'
            '</office:document-content>')


def _styles() -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?><office:document-styles{_NS}>'
            '<office:font-face-decls/>'
            '<office:styles>'
            '<style:default-style style:family="graphic">'
            '<style:text-properties fo:language="tr" fo:country="TR" style:font-name="DejaVu Sans"/>'
            '</style:default-style>'
            '<style:default-style style:family="paragraph">'
            '<style:text-properties fo:language="tr" fo:country="TR" style:font-name="DejaVu Sans"/>'
            '</style:default-style>'
            '</office:styles>'
            '<office:automatic-styles><style:page-layout style:name="PM_16x9">'
            f'<style:page-layout-properties fo:page-width="{PAGE_W}cm" fo:page-height="{PAGE_H}cm" '
            'fo:margin-top="0cm" fo:margin-bottom="0cm" fo:margin-left="0cm" fo:margin-right="0cm" '
            'style:print-orientation="landscape"/></style:page-layout></office:automatic-styles>'
            '<office:master-styles><style:master-page style:name="Yaver" style:page-layout-name="PM_16x9"/>'
            '</office:master-styles></office:document-styles>')


def _meta(title: str) -> str:
    return ('<?xml version="1.0" encoding="UTF-8"?><office:document-meta'
            ' xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
            ' xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0"'
            f' office:version="1.2"><office:meta><dc:title>{escape(title)}</dc:title>'
            '<meta:generator>Yaver Linux</meta:generator><dc:language>tr-TR</dc:language></office:meta></office:document-meta>')


def _manifest(slides: list[Slide]) -> str:
    entries = [f'<manifest:file-entry manifest:full-path="/" manifest:version="1.2" manifest:media-type="{MIME}"/>']
    for name in ("content.xml", "styles.xml", "meta.xml"):
        entries.append(f'<manifest:file-entry manifest:full-path="{name}" manifest:media-type="text/xml"/>')
    for index, slide in enumerate(slides, 1):
        if slide.image:
            entries.append(f'<manifest:file-entry manifest:full-path="Pictures/slide{index}.jpg" '
                           'manifest:media-type="image/jpeg"/>')
    return ('<?xml version="1.0" encoding="UTF-8"?><manifest:manifest '
            'xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
            + "".join(entries) + "</manifest:manifest>")


def write_odp(dst: Path, deck_title: str, slides: list[Slide]) -> None:
    with zipfile.ZipFile(dst, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype"), MIME, compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/manifest.xml", _manifest(slides), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("content.xml", _content(deck_title, slides), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("styles.xml", _styles(), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("meta.xml", _meta(deck_title), compress_type=zipfile.ZIP_DEFLATED)
        for index, slide in enumerate(slides, 1):
            if slide.image:
                zf.writestr(f"Pictures/slide{index}.jpg", slide.image, compress_type=zipfile.ZIP_STORED)


def verify_odp(path: Path, slides: list[Slide]) -> list[str]:
    """Reopen the written file and check structure, slide count, images and text. Returns problems."""
    ns = {"draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0", "xlink": "http://www.w3.org/1999/xlink"}
    problems: list[str] = []
    try:
        with zipfile.ZipFile(path) as zf:
            first = zf.infolist()[0]
            if first.filename != "mimetype" or zf.read("mimetype").decode() != MIME:
                problems.append("ODF mimetype girdisi hatalı.")
            content = ET.fromstring(zf.read("content.xml"))
            ET.fromstring(zf.read("styles.xml"))
            ET.fromstring(zf.read("META-INF/manifest.xml"))
            pages = content.findall(".//draw:page", ns)
            if len(pages) != len(slides):
                problems.append(f"Slayt sayısı {len(pages)}; beklenen {len(slides)}.")
            names = set(zf.namelist())
            for index, (page, slide) in enumerate(zip(pages, slides), 1):
                hrefs = [img.get(f"{{{ns['xlink']}}}href") for img in page.findall(".//draw:image", ns)]
                if bool(slide.image) != bool(hrefs) or any(h not in names for h in hrefs):
                    problems.append(f"{index}. slayttaki görsel dosyada bulunamadı.")
                text = "".join(page.itertext())
                if slide.title not in text:
                    problems.append(f"{index}. slayt başlığı dosyada okunamadı.")
    except (OSError, zipfile.BadZipFile, KeyError, ET.ParseError, IndexError) as exc:
        problems.append(f"Sunum dosyası yeniden açılamadı: {type(exc).__name__}.")
    return problems
