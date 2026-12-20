"""Genel yerel biçim dönüştürme: görsel, belge, tablo, sunum, video, ses ve arşiv.

Desteklenen dönüşümler sabit bir "A→B" listesi değildir: her motor, kurulu aracın bildirdiği yeteneklerden kenarlar
üretir ve en kısa güvenilir rota aranır. Araçlar ağsız bubblewrap yalıtımında, özgün dosyayı salt okunur görerek çalışır.
Çıktı önce geçici klasörde üretilip doğrulanır, sonra var olan hiçbir dosyanın üzerine yazmadan yerine konur.
"""
from __future__ import annotations

import csv
import glob
import heapq
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from html import unescape
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from ..security import PolicyError, require_normal_user
from .contracts import CapabilitySpec, RiskLevel

MAX_BATCH = 200
MAX_PAGES = 300
MAX_OUTPUT_BYTES = 16 * 1024 ** 3
DEFAULT_QUALITY = 85

CATEGORIES = {"image": "görsel", "document": "belge", "sheet": "tablo", "slides": "sunum", "video": "video",
              "audio": "ses", "archive": "arşiv"}
_FORMATS: dict[str, tuple[str, ...]] = {
    "image": ("png", "jpg", "webp", "avif", "heic", "jxl", "tiff", "gif", "bmp", "ico", "svg", "psd", "jp2", "tga",
              "ppm", "eps"),
    "document": ("pdf", "docx", "odt", "rtf", "txt", "html", "md", "epub", "doc"),
    "sheet": ("xlsx", "ods", "csv", "tsv", "xls"),
    "slides": ("pptx", "odp", "ppt"),
    "video": ("mp4", "mkv", "webm", "mov", "avi", "ogv", "mpg", "ts", "wmv", "flv"),
    "audio": ("mp3", "wav", "flac", "ogg", "opus", "m4a", "aac", "aiff", "wma"),
    "archive": ("zip", "tar", "tar.gz", "tar.bz2", "tar.xz", "tar.zst", "7z", "rar", "iso"),
}
CATEGORY = {fmt: cat for cat, fmts in _FORMATS.items() for fmt in fmts}
ALIASES = {"jpeg": "jpg", "jpe": "jpg", "tif": "tiff", "heif": "heic", "htm": "html", "markdown": "md", "text": "txt",
           "m4v": "mp4", "mpeg": "mpg", "oga": "ogg", "aif": "aiff", "tgz": "tar.gz", "tbz2": "tar.bz2",
           "txz": "tar.xz", "tzst": "tar.zst", "word": "docx", "excel": "xlsx", "powerpoint": "pptx"}


class ConversionError(RuntimeError):
    """A conversion that could not produce a valid result."""


def normalize_format(name: str) -> str:
    fmt = str(name or "").strip().casefold().lstrip(".")
    fmt = ALIASES.get(fmt, fmt)
    return fmt if fmt in CATEGORY else ""


def format_of(name: str) -> str:
    low = Path(name).name.casefold()
    parts = low.split(".")
    for take in (2, 1):
        if len(parts) > take:
            fmt = normalize_format(".".join(parts[-take:]))
            if fmt:
                return fmt
    return ""


def _stem(name: str) -> str:
    """File name without its (possibly compound) format suffix."""
    for take in (2, 1):
        parts = name.rsplit(".", take)
        if len(parts) == take + 1 and normalize_format(".".join(parts[1:])):
            return parts[0] or name
    return Path(name).stem


# ---------------------------------------------------------------------------------------------- isolated execution

@dataclass
class Job:
    """One source file being converted in a private work directory."""
    work: Path
    quality: int = DEFAULT_QUALITY
    dpi: int = 0
    cancel: Any = None
    deadline: float = 0.0
    warnings: list[str] = field(default_factory=list)
    _seq: int = 0

    def new(self, suffix: str) -> Path:
        self._seq += 1
        return self.work / f"o{self._seq}.{suffix}"

    def warn(self, text: str) -> None:
        if text not in self.warnings:
            self.warnings.append(text)

    def run(self, argv: list[str], *, read: tuple[Path, ...] = (), ok_codes=(0,), limit: int = 4_000_000) -> tuple[str, str]:
        """Run one tool without network; only `read` (read-only) and the work directory are visible to it."""
        bwrap = shutil.which("bwrap", path="/usr/bin")
        if not bwrap:
            raise ConversionError("Güvenli yalıtım aracı eksik: bubblewrap (bwrap).")
        cmd = [bwrap, "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
               "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
               "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
        for extra in ("/etc/fonts", "/etc/ImageMagick-7", "/etc/ImageMagick-6", "/etc/ld.so.cache", "/etc/alternatives"):
            cmd += ["--ro-bind-try", extra, extra]
        for path in read:
            cmd += ["--ro-bind", str(path), str(path)]
        cmd += ["--bind", str(self.work), str(self.work), "--chdir", str(self.work), "--setenv", "HOME", "/tmp",
                "--setenv", "PATH", "/usr/bin", "--setenv", "LANG", "C.UTF-8", "--setenv", "TMPDIR", "/tmp"]
        prlimit = shutil.which("prlimit", path="/usr/bin")
        if prlimit:
            cmd = [prlimit, f"--fsize={MAX_OUTPUT_BYTES}", "--core=0", *cmd]
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            proc = subprocess.Popen([*cmd, *argv], stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True)
            try:
                while True:
                    try:
                        proc.wait(0.1)
                        break
                    except subprocess.TimeoutExpired:
                        if self.cancel is not None and self.cancel.is_set():
                            raise ConversionError("Dönüştürme iptal edildi.") from None
                        if self.deadline and time.monotonic() > self.deadline:
                            raise ConversionError("Dönüştürme süre sınırını aştı.") from None
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
            out.seek(0)
            err.seek(0)
            stdout, stderr = (f.read(limit).decode("utf-8", "replace") for f in (out, err))
        if proc.returncode not in ok_codes:
            detail = " ".join((stderr.strip() or stdout.strip()).replace(str(self.work), "").split())[-220:]
            raise ConversionError(f"{Path(argv[0]).name} dönüştüremedi (kod {proc.returncode}): {detail or 'ayrıntı yok'}")
        return stdout, stderr


def _probe(argv: list[str]) -> str:
    """Ask a trusted installed tool for its own capability list."""
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return ""


# ------------------------------------------------------------------------------------------------------- engines

class Engine:
    """A local tool. edges() comes from the installed tool; potential() is what it could do if installed."""
    name = ""
    package = ""
    cost = 10

    def binary(self) -> str:
        return shutil.which(self.name, path="/usr/bin:/usr/local/bin") or ""

    def potential(self) -> set[tuple[str, str]]:
        return set()

    def edges(self) -> set[tuple[str, str]]:
        return self.potential() if self.binary() else set()

    def convert(self, src: Path, sfmt: str, dfmt: str, job: Job) -> list[Path]:
        raise NotImplementedError


_MULTI_FRAME = {"gif", "webp", "tiff"}


class MagickEngine(Engine):
    name, package = "magick", "imagemagick"
    _codes = {"jpg": "JPEG", "ppm": "PPM", "jp2": "JP2"}
    _read_only = {"psd"}

    def _modes(self) -> dict[str, str]:
        rows = re.findall(r"^\s*([A-Z0-9-]+)\*?\s+(?:[A-Za-z0-9-]+\s+)?([r-][w-][+-])\s", _probe([self.binary(), "-list", "format"]), re.M)
        return dict(rows)

    def _pairs(self, can_read, can_write):
        raster = [f for f in _FORMATS["image"] if f != "svg"]
        out = {(a, b) for a in raster if can_read(a) for b in (*raster, "pdf")
               if a != b and b not in self._read_only and can_write(b)}
        return out

    def potential(self):
        return self._pairs(lambda f: True, lambda f: True)

    def edges(self):
        if not self.binary():
            return set()
        modes = self._modes()
        mode = lambda f: modes.get(self._codes.get(f, f.upper()), "---")
        return self._pairs(lambda f: mode(f)[0] == "r", lambda f: mode(f)[1] == "w")

    def frames(self, path: Path, job: Job) -> list[dict[str, Any]]:
        out, _ = job.run([self.binary(), "identify", "-format", r"%m %W %H %z %A\n", str(path)], read=(path,))
        rows = []
        for line in out.splitlines():
            p = line.split()
            if len(p) >= 5:
                rows.append({"format": p[0], "width": int(p[1]), "height": int(p[2]), "depth": int(p[3]),
                             "alpha": p[4].casefold() not in ("undefined", "false", "off")})
        if not rows:
            raise ConversionError("Görsel okunamadı veya bozuk.")
        return rows

    def convert(self, src, sfmt, dfmt, job):
        frames = self.frames(src, job) if sfmt != "psd" else self.frames(src, job)[:1]
        keep_all = len(frames) > 1 and (dfmt in ("gif", "webp") and sfmt in ("gif", "webp") or (sfmt == "tiff" and dfmt == "pdf"))
        if len(frames) > 1 and not keep_all:
            job.warn(f"Kaynakta {len(frames)} kare/sayfa var; {dfmt} için yalnız ilki dönüştürüldü.")
        argv = [self.binary(), str(src) + ("" if keep_all else "[0]")]
        if keep_all and sfmt in ("gif", "webp"):
            argv.append("-coalesce")
        argv.append("-auto-orient")
        if dfmt in ("jpg", "bmp", "pdf", "ppm", "eps", "jp2") and any(f["alpha"] for f in frames):
            argv += ["-background", "white", "-alpha", "remove", "-alpha", "off"]
            job.warn(f"{dfmt} çıktısında saydamlık beyaz zemine dönüştürüldü.")
        if dfmt == "ico":
            argv += ["-define", "icon:auto-resize=256,128,64,48,32,16"]
            job.warn("ICO için görsel en çok 256 piksele küçültüldü; kare değilse oranı değişebilir.")
        if dfmt not in ("tiff", "psd", "pdf", "eps"):
            argv += ["-colorspace", "sRGB"]
        if dfmt in LOSSY_IMAGE:
            argv += ["-quality", str(job.quality)]
            if dfmt == "webp" and job.quality >= 100:
                argv += ["-define", "webp:lossless=true"]
        if frames[0]["depth"] > 8 and dfmt in ("jpg", "webp", "bmp", "gif", "ico", "tga"):
            job.warn(f"Renk derinliği {frames[0]['depth']} bitten 8 bite indi.")
        dst = job.new(dfmt)
        job.run([*argv, f"{self._codes.get(dfmt, dfmt.upper())}:{dst}"], read=(src,))
        return [dst]

    def similarity(self, a: Path, b: Path, job: Job) -> float | None:
        """PSNR in dB against the source flattened the same way; None = pixel-identical."""
        flat = []
        for p in (a, b):
            t = job.new("cmp.png")
            job.run([self.binary(), f"{p}[0]", "-auto-orient", "-background", "white", "-alpha", "remove", "-alpha", "off",
                     "-colorspace", "sRGB", f"PNG:{t}"], read=(p,))
            flat.append(str(t))
        _, err = job.run([self.binary(), "compare", "-metric", "PSNR", *flat, "null:"], ok_codes=(0, 1))
        m = re.search(r"(inf|[0-9.]+(?:e[+-]?\d+)?)", err)
        if not m:
            raise ConversionError("Görsel benzerliği ölçülemedi.")
        value = m[1]
        # 110 dB is far below one 8-bit step anywhere in an ordinary image: only internal rounding differs
        return None if value == "inf" or float(value) >= 110 or float(value) == 0 and "(0)" in err else float(value)


LOSSY_IMAGE = {"jpg", "webp", "avif", "heic", "jxl", "jp2"}


class RsvgEngine(Engine):
    name, package, cost = "rsvg-convert", "librsvg", 5

    def potential(self):
        return {("svg", f) for f in ("png", "pdf", "eps")}

    def convert(self, src, sfmt, dfmt, job):
        dst = job.new(dfmt)
        job.run([self.binary(), "-f", dfmt, "--zoom", f"{(job.dpi or 96) / 96:.4f}", "-o", str(dst), str(src)], read=(src,))
        return [dst]


class PopplerEngine(Engine):
    name, package, cost = "pdftocairo", "poppler", 5

    def potential(self):
        return {("pdf", f) for f in ("png", "jpg", "tiff", "svg", "eps", "txt")}

    def pages(self, src: Path, job: Job) -> int:
        out, _ = job.run([self._tool("pdfinfo"), str(src)], read=(src,))
        m = re.search(r"^Pages:\s+(\d+)", out, re.M)
        if not m or int(m[1]) < 1:
            raise ConversionError("PDF sayfası okunamadı.")
        return int(m[1])

    def _tool(self, name: str) -> str:
        return str(Path(self.binary()).with_name(name))

    def text(self, src: Path, job: Job) -> str:
        return job.run([self._tool("pdftotext"), "-enc", "UTF-8", str(src), "-"], read=(src,))[0]

    def convert(self, src, sfmt, dfmt, job):
        if dfmt == "txt":
            dst = job.new("txt")
            job.run([self._tool("pdftotext"), "-enc", "UTF-8", "-layout", str(src), str(dst)], read=(src,))
            return [dst]
        pages = self.pages(src, job)
        if pages > MAX_PAGES:
            raise ConversionError(f"PDF {pages} sayfa; görsele dönüştürme sınırı {MAX_PAGES} sayfa.")
        outs = []
        for n in range(1, pages + 1):
            dst = job.new(dfmt)
            page = ["-f", str(n), "-l", str(n)]
            if dfmt in ("svg", "eps"):
                job.run([self.binary(), f"-{dfmt}", *page, str(src), str(dst)], read=(src,))
            else:
                flag = {"png": "-png", "jpg": "-jpeg", "tiff": "-tiff"}[dfmt]
                extra = ["-jpegopt", f"quality={job.quality}"] if dfmt == "jpg" else []
                base = dst.with_suffix("")
                job.run([self.binary(), flag, *extra, "-r", str(job.dpi or 150), "-singlefile", *page, str(src), str(base)], read=(src,))
                made = next(iter(self_outputs(base)), None)
                if made is None:
                    raise ConversionError(f"PDF sayfası {n} üretilemedi.")
                made.rename(dst)
            outs.append(dst)
        if dfmt not in ("svg", "eps"):
            job.warn(f"Sayfalar {job.dpi or 150} DPI görsele çevrildi; metin artık seçilemez.")
        return outs


def self_outputs(base: Path) -> list[Path]:
    return sorted(p for p in base.parent.glob(base.name + ".*") if p.is_file())


_DOC_IN, _DOC_OUT = {"docx", "odt", "rtf", "txt", "html", "doc"}, {"docx", "odt", "rtf", "txt", "html", "md", "epub", "pdf"}
_SHEET_IN, _SHEET_OUT = {"xlsx", "ods", "csv", "tsv", "xls"}, {"xlsx", "ods", "csv", "tsv", "pdf"}
_SLIDE_IN, _SLIDE_OUT = {"pptx", "odp", "ppt"}, {"pptx", "odp", "pdf"}


def _office_pairs(doc_in=_DOC_IN, doc_out=_DOC_OUT):
    return {(a, b) for ins, outs in ((doc_in, doc_out), (_SHEET_IN, _SHEET_OUT), (_SLIDE_IN, _SLIDE_OUT))
            for a in ins for b in outs if a != b}


def decode_text(raw: bytes, job: Job | None = None) -> str:
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    if job is not None:
        job.warn("Metin UTF-8 değil; Windows-1254 (Türkçe) varsayılarak okundu.")
    return raw.decode("cp1254", "replace")


def read_table(path: Path, fmt: str, job: Job | None = None) -> list[list[str]]:
    text = decode_text(path.read_bytes(), job)
    delimiter = "\t"
    if fmt == "csv":
        first = next((ln for ln in text.splitlines() if ln.strip()), "")
        delimiter = max(",;\t|", key=first.count) if any(d in first for d in ",;\t|") else ","
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))


def write_table(rows: list[list[str]], path: Path, fmt: str) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        csv.writer(fh, delimiter="\t" if fmt == "tsv" else ",", lineterminator="\n").writerows(rows)


_PLAIN_NUMBER = re.compile(r"-?(?:0|[1-9]\d{0,14})(?:\.\d{1,12})?")


def write_ods(rows: list[list[str]], path: Path) -> None:
    """Typed spreadsheet from text cells: only canonical numbers become numbers, so codes (007) and dates stay as written."""
    def cell(value: str) -> str:
        text = f"<text:p>{xml_escape(value)}</text:p>"
        if not value:
            return "<table:table-cell/>"
        if _PLAIN_NUMBER.fullmatch(value) and len(re.sub(r"\D", "", value)) <= 15:
            return f'<table:table-cell office:value-type="float" office:value="{value}">{text}</table:table-cell>'
        return f'<table:table-cell office:value-type="string">{text}</table:table-cell>'
    clean = [[re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", c) for c in row] for row in rows]
    body = "".join(f"<table:table-row>{''.join(map(cell, row)) or '<table:table-cell/>'}</table:table-row>" for row in clean)
    ns = "urn:oasis:names:tc:opendocument:xmlns"
    content = ('<?xml version="1.0" encoding="UTF-8"?>'
               f'<office:document-content xmlns:office="{ns}:office:1.0" xmlns:table="{ns}:table:1.0" xmlns:text="{ns}:text:1.0" '
               f'office:version="1.3"><office:body><office:spreadsheet><table:table table:name="Sayfa1">{body}</table:table>'
               "</office:spreadsheet></office:body></office:document-content>")
    mime = "application/vnd.oasis.opendocument.spreadsheet"
    manifest = ('<?xml version="1.0" encoding="UTF-8"?>'
                f'<manifest:manifest xmlns:manifest="{ns}:manifest:1.0" manifest:version="1.3">'
                f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>'
                '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/></manifest:manifest>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", mime, zipfile.ZIP_STORED)
        zf.writestr("content.xml", content)
        zf.writestr("META-INF/manifest.xml", manifest)


class X2tEngine(Engine):
    """OnlyOffice'in kurulu dönüştürücüsü; arayüz açmadan çalışır."""
    name, package, cost = "x2t", "onlyoffice-bin", 10

    def binary(self):
        found = shutil.which("x2t", path="/usr/bin:/usr/local/bin")
        return found or next(iter(sorted(glob.glob("/opt/onlyoffice/*/converter/x2t")
                                         + glob.glob("/usr/lib*/onlyoffice/*/converter/x2t"))), "")

    @staticmethod
    def _fonts() -> Path | None:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
        for root in (base, Path.home() / ".local/share"):
            p = root / "onlyoffice/desktopeditors/data/fonts"
            if (p / "AllFonts.js").is_file():
                return p
        return None

    def potential(self):
        return _office_pairs() | {("pdf", "docx"), ("pdf", "odt")}

    def edges(self):
        if not self.binary():
            return set()
        pairs = self.potential()
        if self._fonts() is None:  # the font index is built when the editor first starts; pages need it
            pairs = {p for p in pairs if p[1] != "pdf"}
        return pairs

    def convert(self, src, sfmt, dfmt, job):
        binary = Path(self.binary())
        options = ""
        if sfmt in ("csv", "tsv"):
            rows = read_table(src, sfmt, job)
            src = job.new("ods")
            write_ods(rows, src)
        elif sfmt == "txt":
            text = decode_text(src.read_bytes(), job)
            src = job.new("txt")
            src.write_text(text, encoding="utf-8")
        if "csv" in (src.suffix[1:], dfmt) or dfmt == "tsv":
            options = "<m_nCsvTxtEncoding>46</m_nCsvTxtEncoding><m_nCsvDelimiter>4</m_nCsvDelimiter>"
        elif "txt" in (sfmt, dfmt):
            options = "<m_nCsvTxtEncoding>46</m_nCsvTxtEncoding>"
        dst = job.new("csv" if dfmt == "tsv" else dfmt)
        tmp = Path(tempfile.mkdtemp(dir=job.work))
        read = [src, binary.parent.parent]
        fonts = self._fonts()
        if fonts:
            read.append(fonts)
            options += f"<m_sFontDir>{xml_escape(str(fonts))}</m_sFontDir><m_sAllFontsPath>{xml_escape(str(fonts / 'AllFonts.js'))}</m_sAllFontsPath>"
            user_fonts = Path.home() / ".local/share/fonts"
            if user_fonts.is_dir():
                read.append(user_fonts)
        params = job.new("xml")
        params.write_text('<?xml version="1.0" encoding="utf-8"?><TaskQueueDataConvert>'
                          f"<m_sFileFrom>{xml_escape(str(src))}</m_sFileFrom><m_sFileTo>{xml_escape(str(dst))}</m_sFileTo>"
                          f"<m_sTempDir>{xml_escape(str(tmp))}</m_sTempDir>{options}</TaskQueueDataConvert>", encoding="utf-8")
        job.run([str(binary), str(params)], read=tuple(read))
        if dfmt in ("csv", "tsv"):
            rows = read_table(dst, "csv")
            dst = job.new(dfmt)
            write_table(rows, dst, dfmt)
        return [dst]


class SofficeEngine(Engine):
    name, package, cost = "soffice", "libreoffice-fresh", 12

    def potential(self):
        return {p for p in _office_pairs(doc_out=_DOC_OUT - {"md"}) if "tsv" not in p}

    def convert(self, src, sfmt, dfmt, job):
        out = Path(tempfile.mkdtemp(dir=job.work))
        job.run([self.binary(), "--headless", "--norestore", "-env:UserInstallation=file:///tmp/lo", "--convert-to", dfmt,
                 "--outdir", str(out), str(src)], read=(src,))
        made = next(iter(sorted(out.iterdir())), None)
        if made is None:
            raise ConversionError("LibreOffice çıktı üretmedi.")
        dst = job.new(dfmt)
        made.rename(dst)
        return [dst]


class TextEngine(Engine):
    """Araç gerektirmeyen metin dönüşümleri."""
    name, package, cost = "yaver", "", 3

    def binary(self):
        return "yaver"

    def potential(self):
        return {("csv", "tsv"), ("tsv", "csv"), ("csv", "ods"), ("tsv", "ods"), ("md", "html")}

    def convert(self, src, sfmt, dfmt, job):
        dst = job.new(dfmt)
        if dfmt == "html":
            from .documents import _markdown_to_simple_html
            dst.write_text(_markdown_to_simple_html("", decode_text(src.read_bytes(), job)), encoding="utf-8")
        elif dfmt == "ods":
            write_ods(read_table(src, sfmt, job), dst)
        else:
            write_table(read_table(src, sfmt, job), dst, dfmt)
        return [dst]


# container: (muxer, video encoders by preference, audio encoders, video codecs and audio codecs it can carry unchanged)
_CONTAINERS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...], set[str], set[str]]] = {
    "mp4": ("mp4", ("libx264", "libopenh264", "mpeg4"), ("aac", "libmp3lame"), {"h264", "hevc", "av1", "mpeg4"}, {"aac", "mp3", "ac3"}),
    "mov": ("mov", ("libx264", "libopenh264", "mpeg4"), ("aac",), {"h264", "hevc", "mpeg4", "prores"}, {"aac", "mp3", "pcm_s16le"}),
    "mkv": ("matroska", ("libx264", "libopenh264", "mpeg4"), ("aac", "libopus"),
            {"h264", "hevc", "av1", "vp8", "vp9", "mpeg4", "mpeg2video", "theora"}, {"aac", "mp3", "ac3", "opus", "vorbis", "flac", "pcm_s16le"}),
    "webm": ("webm", ("libvpx-vp9", "libvpx", "libsvtav1"), ("libopus", "libvorbis"), {"vp8", "vp9", "av1"}, {"opus", "vorbis"}),
    "avi": ("avi", ("mpeg4", "libx264"), ("libmp3lame", "ac3"), {"mpeg4"}, {"mp3", "ac3"}),
    "ogv": ("ogg", ("libtheora",), ("libvorbis",), {"theora"}, {"vorbis"}),
    "mpg": ("mpeg", ("mpeg2video",), ("mp2",), {"mpeg2video"}, {"mp2"}),
    "ts": ("mpegts", ("libx264", "mpeg2video"), ("aac", "mp2"), {"h264", "hevc", "mpeg2video"}, {"aac", "mp3", "mp2", "ac3"}),
    "gif": ("gif", ("gif",), (), set(), set()),
    "mp3": ("mp3", (), ("libmp3lame",), set(), {"mp3"}),
    "wav": ("wav", (), ("pcm_s16le",), set(), {"pcm_s16le", "pcm_s24le", "pcm_f32le"}),
    "flac": ("flac", (), ("flac",), set(), {"flac"}),
    "ogg": ("ogg", (), ("libvorbis",), set(), {"vorbis"}),
    "opus": ("opus", (), ("libopus",), set(), {"opus"}),
    "m4a": ("ipod", (), ("aac",), set(), {"aac", "alac"}),
    "aac": ("adts", (), ("aac",), set(), {"aac"}),
    "aiff": ("aiff", (), ("pcm_s16be",), set(), {"pcm_s16be", "pcm_s24be"}),
}
_LOSSLESS_AUDIO = {"wav", "flac", "aiff"}


class FfmpegEngine(Engine):
    name, package = "ffmpeg", "ffmpeg"

    def potential(self):
        media = [f for f in CATEGORY if CATEGORY[f] in ("video", "audio")]
        pairs = {(a, b) for a in media for b in _CONTAINERS if a != b
                 and not (CATEGORY[a] == "audio" and CATEGORY[b] != "audio")}
        return pairs | {("gif", f) for f in ("mp4", "mkv", "webm", "mov")} | {("avif", "png"), ("png", "avif")}

    def _encoders(self) -> set[str]:
        return set(re.findall(r"^\s[VAS][\w.]{5}\s+(\S+)", _probe([self.binary(), "-hide_banner", "-encoders"]), re.M))

    def edges(self):
        if not self.binary():
            return set()
        muxers = set(re.findall(r"^\s+\w*E\w*\s+(\S+)", _probe([self.binary(), "-hide_banner", "-muxers"]), re.M))
        self.encoders = self._encoders()
        out = set()
        for a, b in self.potential():
            if b == "png":
                out.add((a, b))
            elif b == "avif":
                if "avif" in muxers and self.encoders & {"libaom-av1", "libsvtav1"}:
                    out.add((a, b))
            else:
                mux, vids, auds, *_ = _CONTAINERS[b]
                if mux in muxers and (not vids or self.encoders & set(vids)) and (not auds or self.encoders & set(auds)):
                    out.add((a, b))
        return out

    def probe(self, path: Path, job: Job) -> dict[str, Any]:
        out, _ = job.run([str(Path(self.binary()).with_name("ffprobe")), "-v", "error", "-show_format", "-show_streams",
                          "-of", "json", str(path)], read=(path,))
        data = json.loads(out or "{}")
        streams = data.get("streams") or []
        pick = lambda kind: [s for s in streams if s.get("codec_type") == kind and not (s.get("disposition") or {}).get("attached_pic")]
        if not pick("video") and not pick("audio"):
            raise ConversionError("Dosyada okunabilir ses veya görüntü akışı yok.")
        return {"video": pick("video"), "audio": pick("audio"), "subtitle": pick("subtitle"),
                "duration": float((data.get("format") or {}).get("duration") or 0)}

    def convert(self, src, sfmt, dfmt, job):
        binary, dst = self.binary(), job.new(dfmt)
        base = [binary, "-nostdin", "-v", "error", "-y", "-i", str(src)]
        if dfmt in ("png", "avif"):
            enc = [] if dfmt == "png" else ["-c:v", "libaom-av1" if "libaom-av1" in self._encoders() else "libsvtav1", "-crf",
                                           str(round(63 - job.quality * 0.5)), *(["-cpu-used", "6"] if "libaom-av1" in self._encoders() else [])]
            if dfmt == "avif":
                enc += ["-pix_fmt", "yuv420p"]
            job.run([*base, "-frames:v", "1", "-update", "1", *enc, str(dst)], read=(src,))
            return [dst]
        info = self.probe(src, job)
        mux, vids, auds, copy_v, copy_a = _CONTAINERS[dfmt]
        available = self._encoders()
        args: list[str] = []
        q = job.quality
        if dfmt == "gif":
            if not info["video"]:
                raise ConversionError("GIF için görüntü akışı gerekli.")
            args = ["-filter_complex", "[0:v:0]fps='min(15,source_fps)',split[a][b];[a]palettegen[p];[b][p]paletteuse", "-an"]
            job.warn("GIF en çok 15 kare/sn ve 256 renk taşır; ses kaldırıldı.")
        elif vids:
            if not info["video"]:
                raise ConversionError("Kaynakta görüntü akışı yok.")
            v = info["video"][0]
            args += ["-map", "0:v:0"]
            if v["codec_name"] in copy_v:
                args += ["-c:v", "copy"]
            else:
                enc = next(e for e in vids if e in available)
                quality = {"libx264": ["-crf", str(round(51 - q * 0.36)), "-preset", "medium"],
                           "libvpx-vp9": ["-crf", str(round(63 - q * 0.4)), "-b:v", "0", "-row-mt", "1", "-cpu-used", "4"],
                           "libvpx": ["-crf", str(round(63 - q * 0.6)), "-b:v", "4M"],
                           "libsvtav1": ["-crf", str(round(63 - q * 0.4))],
                           "libtheora": ["-q:v", str(max(1, round(q / 10)))]}.get(enc, ["-q:v", str(max(2, round(31 - q * 0.32)))])
                args += ["-c:v", enc, *quality, "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2,format=yuv420p"]
                job.warn(f"Görüntü {v['codec_name']} biçiminden yeniden kodlandı (kayıplı).")
                if int(v.get("width") or 0) % 2 or int(v.get("height") or 0) % 2:
                    job.warn("Tek sayılı boyut, kodlayıcı gereği 1 piksel dolguyla çifte tamamlandı.")
                if re.search(r"1[02]", str(v.get("pix_fmt") or "").removeprefix("yuv")):
                    job.warn("10/12 bit görüntü 8 bite indi (HDR korunmaz).")
        if auds and info["audio"]:
            args += ["-map", "0:a"] if vids else ["-map", "0:a:0"]
            if all(a["codec_name"] in copy_a for a in info["audio"]):
                args += ["-c:a", "copy"]
            else:
                enc = next(e for e in auds if e in available)
                bits = max(int(a.get("bits_per_raw_sample") or a.get("bits_per_sample") or 0) for a in info["audio"])
                if enc.startswith("pcm_") and bits > 16:
                    enc = enc.replace("s16", "s24")
                args += ["-c:a", enc]
                if dfmt not in _LOSSLESS_AUDIO:
                    args += ["-b:a", f"{round(64 + q * 1.5)}k"]
                    job.warn("Ses yeniden kodlandı (kayıplı).")
                elif any(a["codec_name"] in ("mp3", "aac", "vorbis", "opus", "wmav2", "ac3") for a in info["audio"]):
                    job.warn("Kaynak ses zaten kayıplı; kayıpsız biçime geçmek kaliteyi artırmaz.")
        elif auds and not vids:
            raise ConversionError("Kaynakta ses akışı yok.")
        if not vids and info["video"]:
            job.warn("Yalnız ses alındı; görüntü çıktıda yok.")
        if not vids and len(info["audio"]) > 1:
            job.warn(f"Kaynakta {len(info['audio'])} ses kanalı grubu var; yalnız ilki alındı.")
        if info["subtitle"] and vids:
            job.warn("Altyazı akışları çıktıya taşınmadı.")
        if mux in ("mp4", "mov", "ipod"):
            args += ["-movflags", "+faststart"]
        job.run([*base, *args, "-map_metadata", "0", "-f", mux, str(dst)], read=(src,))
        return [dst]


_TAR_FILTER = {"tar.gz": ["--gzip"], "tar.bz2": ["--bzip2"], "tar.xz": ["--xz"], "tar.zst": ["--zstd"]}


class BsdtarEngine(Engine):
    """Üyeleri diske çıkarmadan arşivden arşive aktarır; yol geçişi (../) diske hiç ulaşmaz."""
    name, package = "bsdtar", "libarchive"

    def potential(self):
        fmts = _FORMATS["archive"]
        return {(a, b) for a in fmts for b in fmts if a != b and b not in ("rar", "iso")}

    def digest(self, path: Path, job: Job) -> dict[str, str]:
        """member → content hash, computed by reading every member."""
        out, _ = job.run([self.binary(), "-cf", "-", "--format=mtree", "--options=mtree:!all,mtree:type,mtree:size,mtree:sha256,mtree:link",
                          f"@{path}"], read=(path,), limit=64_000_000)
        members = {}
        for line in out.splitlines():
            if not line or line.startswith(("#", "/set")):
                continue
            name, _, attrs = line.partition(" ")
            kind = re.search(r"type=(\w+)", attrs)
            digest = re.search(r"sha256(?:digest)?=(\w+)", attrs)
            link = re.search(r"link=(\S+)", attrs)
            name = re.sub(r"\\(\d{3})", lambda m: chr(int(m[1], 8)), name)
            if kind and kind[1] != "dir":
                members[name.removeprefix("./")] = digest[1] if digest else f"{kind[1]}:{link[1] if link else ''}"
        return members

    def names(self, path: Path, job: Job) -> list[str]:
        """Raw member names; the mtree listing silently cleans '..' and merges duplicates, so it cannot be trusted for this."""
        out, _ = job.run([self.binary(), "-tf", str(path)], read=(path,), limit=64_000_000)
        return [n for n in out.splitlines() if n and not n.endswith("/")]

    def convert(self, src, sfmt, dfmt, job):
        names = self.names(src, job)
        if not names:
            raise ConversionError("Arşiv boş veya okunamadı.")
        if any(n.startswith("/") or ".." in Path(n).parts for n in names):
            raise ConversionError("Arşivde güvensiz üye yolu (mutlak veya '..') var; dönüştürülmedi.")
        fmt = {"zip": "zip", "7z": "7zip"}.get(dfmt, "pax")
        dst = job.new(dfmt)
        job.run([self.binary(), "-cf", str(dst), f"--format={fmt}", *_TAR_FILTER.get(dfmt, []), f"@{src}"], read=(src,))
        if dfmt in ("zip", "7z") and sfmt.startswith("tar"):
            job.warn(f"{dfmt} biçimi Linux sahiplik bilgisini tam taşımaz.")
        return [dst]


# -------------------------------------------------------------------------------------------- routing and discovery

def _middle_allowed(src: str, mid: str, dst: str) -> bool:
    """Intermediate formats that do not silently degrade the content more than the target itself does."""
    if mid == "png":
        return CATEGORY[dst] == "image" and dst != "svg"
    if mid == "pdf":
        return (CATEGORY[dst] == "image" and CATEGORY[src] in ("document", "sheet", "slides")) or (dst == "txt" and CATEGORY[src] == "slides")
    return mid == "html" and (src == "md" or (dst == "rtf" and src in _DOC_IN))


def find_route(src: str, dst: str, graph: dict[str, list[tuple[str, Engine]]], banned=frozenset()) -> list[tuple[Engine, str, str]]:
    queue: list[tuple[int, int, str, list]] = [(0, 0, src, [])]
    n, seen = 0, set()
    while queue:
        cost, _, at, path = heapq.heappop(queue)
        if at == dst:
            return path
        if at in seen or len(path) >= 3:
            continue
        seen.add(at)
        for to, engine in graph.get(at, ()):
            if (engine.name, at, to) not in banned and (to == dst or _middle_allowed(src, to, dst)):
                n += 1
                heapq.heappush(queue, (cost + engine.cost + 20, n, to, [*path, (engine, at, to)]))
    return []


def _graph(engines: list[Engine], pairs) -> dict[str, list[tuple[str, Engine]]]:
    graph: dict[str, list[tuple[str, Engine]]] = {}
    for e in engines:
        for a, b in pairs(e):
            graph.setdefault(a, []).append((b, e))
    return graph


_UNSUPPORTED_REASON = {
    "svg": "Piksel görselden gerçek vektör (SVG) üretilemez; gömülü bitmap bunu çözmez.",
    "rar": "RAR yazmak kapalı ve lisanslı bir araç gerektirir; zip, 7z veya tar.zst kullan.",
}


class FormatConversionService:
    def __init__(self, file_service) -> None:
        self.files = file_service
        self.magick, self.poppler, self.ffmpeg, self.bsdtar, self.x2t = (
            MagickEngine(), PopplerEngine(), FfmpegEngine(), BsdtarEngine(), X2tEngine())
        self.engines: list[Engine] = [TextEngine(), RsvgEngine(), self.poppler, self.magick, self.x2t, SofficeEngine(),
                                      self.ffmpeg, self.bsdtar]
        self._lock = threading.Lock()
        self._cache: tuple[Any, dict] | None = None

    # -- discovery

    def graph(self) -> dict[str, list[tuple[str, Engine]]]:
        key = []
        for e in self.engines:
            b = e.binary()
            try:
                key.append((b, os.stat(b).st_mtime_ns))
            except OSError:
                key.append((b, 0))
        key.append(str(self.x2t._fonts()))
        with self._lock:
            if self._cache is None or self._cache[0] != key:
                self._cache = (key, _graph(self.engines, lambda e: e.edges()))
            return self._cache[1]

    def route(self, src: str, dst: str) -> list[tuple[Engine, str, str]]:
        if src == dst:
            raise ConversionError(f"Dosya zaten {dst} biçiminde.")
        path = find_route(src, dst, self.graph())
        if path:
            return path
        possible = find_route(src, dst, _graph(self.engines, lambda e: e.potential()))
        missing = [e for e, _, _ in possible if not e.binary()]
        if missing:
            names = ", ".join(dict.fromkeys(f"{e.name} (paket: {e.package})" for e in missing))
            raise ConversionError(f"{src} → {dst} için gerekli araç kurulu değil: {names}. Yaver onaysız kurulum yapmaz.")
        if possible:
            names = ", ".join(dict.fromkeys(e.name for e, _, _ in possible))
            hint = " OnlyOffice'i bir kez açmak yazı tipi dizinini oluşturur." if "x2t" in names and self.x2t._fonts() is None else ""
            raise ConversionError(f"Kurulu {names} sürümü {src} → {dst} dönüşümünü desteklemiyor.{hint}")
        reason = _UNSUPPORTED_REASON.get(dst, "Bu iki biçim arasında anlamlı bir yerel dönüşüm yok.")
        raise ConversionError(f"{src} → {dst} desteklenmiyor. {reason}")

    def targets(self, src: str) -> list[str]:
        graph = self.graph()
        return [f for f in CATEGORY if f != src and find_route(src, f, graph)]

    def formats(self, source: str = "", target: str = "", *, root_override: Path | None = None) -> dict[str, Any]:
        tools = [{"tool": e.name, "installed": bool(e.binary()), "package": e.package} for e in self.engines if e.package]
        missing = [t for t in tools if not t["installed"]]
        result: dict[str, Any] = {"ok": True, "verified": True, "tools": tools}
        if source:
            src = normalize_format(source) or format_of(source)
            if not src:
                return {**result, "ok": False, "error": f"Tanınmayan biçim: {source[:80]}", "summary": "Kaynak biçimi tanınmadı."}
            result["source_format"] = src
            if target:
                dst = normalize_format(target)
                try:
                    steps = self.route(src, dst) if dst else []
                    result.update(supported=bool(steps), route=[f"{a}→{b} ({e.name})" for e, a, b in steps])
                    summary = f"{src} → {target}: " + (", ".join(result["route"]) if steps else "desteklenmiyor.")
                except ConversionError as exc:
                    result.update(supported=False, reason=str(exc))
                    summary = str(exc)
            else:
                result["targets"] = self.targets(src)
                summary = f"{src} şu biçimlere dönüştürülebilir: {', '.join(result['targets']) or 'yok'}."
        else:
            graph = self.graph()
            result["targets_by_source"] = {f: self.targets(f) for f in CATEGORY if f in graph}
            summary = f"{len(result['targets_by_source'])} kaynak biçimi yerel araçlarla dönüştürülebilir."
            if missing:
                summary += " Kurulu olmayan isteğe bağlı araçlar: " + ", ".join(t["tool"] for t in missing) + "."
        if normalize_format(target) == "pdf" or (source and not target and "pdf" in result.get("targets", [])):
            summary += " Birden çok dosya TEK PDF olacaksa önce dönüştürme; özgün dosyaları doğrudan documents.combine_pdf aracına ver."
        result["summary"] = summary
        return result

    # -- validation: every check reads the real output again

    def _words(self, path: Path, fmt: str, job: Job) -> Counter:
        if fmt == "pdf":
            text = self.poppler.text(path, job) if self.poppler.binary() else ""
        elif fmt in ("txt", "md"):
            text = decode_text(path.read_bytes())
            if fmt == "md":
                text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", unescape(text))
        elif fmt == "html":
            text = decode_text(path.read_bytes())
            text = unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", text)))
        elif fmt in ("docx", "odt", "pptx", "odp", "epub"):
            member = {"docx": r"word/document\.xml", "odt": r"content\.xml", "pptx": r"ppt/slides/slide\d+\.xml", "odp": r"content\.xml",
                      "epub": r".*\.x?html?"}[fmt]
            with zipfile.ZipFile(path) as zf:
                xml = "\n".join(zf.read(n).decode("utf-8", "replace") for n in zf.namelist()
                                if re.fullmatch(member, n) and zf.getinfo(n).file_size < 64_000_000)
            xml = re.sub(r"(?is)<(style|head)\b.*?</\1>", " ", xml)
            xml = re.sub(r"<(wp\w*:\w+)\b[^>]*>[-\d]+</\1>", " ", xml)  # drawing offsets are not document text
            xml = re.sub(r"</(?:w:p|a:p|text:p|text:h|p|h\d|li|td|div)>|<(?:w:tab|w:br|a:br|text:tab|text:s|text:line-break|br)\b[^>]*>", " ", xml)
            text = unescape(re.sub(r"<[^>]+>", "", xml))
        else:
            out = self.x2t.convert(path, fmt, "txt", job)[0]
            text = decode_text(out.read_bytes())
        return Counter(re.findall(r"\w+", text.casefold()))

    @staticmethod
    def _parts(path: Path, fmt: str) -> int:
        """Slide or sheet count of a zipped office file (0 = unknown)."""
        try:
            with zipfile.ZipFile(path) as zf:
                if fmt == "pptx":
                    return sum(bool(re.fullmatch(r"ppt/slides/slide\d+\.xml", n)) for n in zf.namelist())
                name, tag = {"xlsx": ("xl/workbook.xml", r"<(?:\w+:)?sheet\s"), "ods": ("content.xml", r"<table:table\s"),
                             "odp": ("content.xml", r"<draw:page\s")}[fmt]
                return len(re.findall(tag, zf.read(name).decode("utf-8", "replace")))
        except (KeyError, OSError, zipfile.BadZipFile):
            return 0

    def _rows(self, path: Path, fmt: str, job: Job) -> list[list[str]]:
        if fmt not in ("csv", "tsv"):
            path, fmt = self.x2t.convert(path, fmt, "csv", job)[0], "csv"
        rows = [[c.strip() for c in r] for r in read_table(path, fmt)]
        for r in rows:
            while r and not r[-1]:
                r.pop()
        while rows and not rows[-1]:
            rows.pop()
        return rows

    @staticmethod
    def _same_cell(a: str, b: str) -> bool:
        if a == b:
            return True
        try:
            plain = re.fullmatch(r"-?(0|[1-9]\d*)(\.\d+)?", a) and len(re.sub(r"\D", "", a)) <= 15
            return bool(plain) and abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(a)))
        except ValueError:
            return False

    def _check(self, src: Path, sfmt: str, outs: list[Path], dfmt: str, job: Job) -> list[str]:
        for o in outs:
            if not o.is_file() or o.stat().st_size == 0:
                raise ConversionError("Araç boş veya eksik çıktı üretti.")
        out, scat, dcat = outs[0], CATEGORY[sfmt], CATEGORY[dfmt]
        checks: list[str] = []
        if dfmt in ("docx", "odt", "xlsx", "ods", "pptx", "odp", "epub"):
            with zipfile.ZipFile(out) as zf:
                if zf.testzip() is not None or not {"[Content_Types].xml", "mimetype"} & set(zf.namelist()):
                    raise ConversionError("Çıktı paketi bozuk.")
            checks.append("paket yapısı geçerli")
        if dfmt == "pdf" and self.poppler.binary():
            checks.append(f"{self.poppler.pages(out, job)} sayfalık geçerli PDF")

        if dcat == "image" and dfmt == "svg":
            for o in outs:
                if "<svg" not in o.read_text("utf-8", "replace")[:4000]:
                    raise ConversionError("SVG çıktısı geçersiz.")
            checks.append("geçerli SVG")
        elif dcat == "image" and self.magick.binary() and dfmt != "eps" and scat != "video":
            if sfmt in ("gif", "webp") and dfmt in ("gif", "webp"):
                want, got = len(self.magick.frames(src, job)), len(self.magick.frames(out, job))
                if want != got:
                    raise ConversionError(f"Kare sayısı uyuşmuyor: {want} → {got}.")
                checks.append(f"{got} kare")
            readable = out if dfmt != "avif" else self.ffmpeg.convert(out, "avif", "png", job)[0]
            frames = [self.magick.frames(o, job)[0] for o in (outs if dfmt != "avif" else [readable])]
            checks.append(f"{len(outs)} görsel okunabiliyor, {frames[0]['width']}×{frames[0]['height']}")
            if scat == "image" and sfmt not in ("svg", "eps"):
                ref = src if sfmt != "avif" else self.ffmpeg.convert(src, "avif", "png", job)[0]
                original = self.magick.frames(ref, job)[0]
                if dfmt != "ico":
                    if sorted((original["width"], original["height"])) != sorted((frames[0]["width"], frames[0]["height"])):
                        raise ConversionError("Çıktı boyutu kaynaktan farklı.")
                    psnr = self.magick.similarity(ref, readable, job)
                    if psnr is None:
                        checks.append("pikseller aynı")
                    else:
                        checks.append(f"benzerlik {psnr:.1f} dB PSNR")
                        job.warn(f"Kayıplı dönüşüm: benzerlik {psnr:.1f} dB PSNR.")
                        if psnr < 15:
                            raise ConversionError(f"Çıktı kaynağa benzemiyor ({psnr:.1f} dB).")
                        if psnr < 30:
                            job.warn("Görsel kalite kaybı gözle fark edilebilir.")
                if original["alpha"] and dfmt == "avif":
                    job.warn("avif çıktısında saydamlık korunmadı.")
        elif (dcat in ("video", "audio") or dfmt == "gif") and self.ffmpeg.binary():
            a, b = self.ffmpeg.probe(src, job), self.ffmpeg.probe(out, job)
            if a["duration"] and abs(a["duration"] - b["duration"]) > max(0.5, a["duration"] * 0.02) and b["duration"]:
                raise ConversionError(f"Süre uyuşmuyor: {a['duration']:.1f} sn → {b['duration']:.1f} sn.")
            if dcat == "video" and (not b["video"] or (a["audio"] and len(b["audio"]) != len(a["audio"]))):
                raise ConversionError("Çıktıda görüntü veya ses akışı eksik.")
            _, errors = job.run([self.ffmpeg.binary(), "-nostdin", "-v", "error", "-i", str(out), "-f", "null", "-"], read=(out,))
            if errors.strip():
                raise ConversionError("Çıktı baştan sona çözülürken hata verdi: " + errors.strip()[:160])
            checks.append(f"baştan sona çözüldü, {b['duration']:.1f} sn")
        elif dcat == "archive":
            before, after = self.bsdtar.digest(src, job), self.bsdtar.digest(out, job)
            if before != after or len(self.bsdtar.names(src, job)) != len(self.bsdtar.names(out, job)):
                raise ConversionError("Arşiv içeriği kaynakla birebir eşleşmedi.")
            checks.append(f"{len(after)} üyenin içeriği SHA-256 ile aynı")

        if scat == "sheet" and dcat == "sheet":
            x, y = self._rows(src, sfmt, job), self._rows(out, dfmt, job)
            cells = [(a, b) for i, row in enumerate(x) for j, a in enumerate(row)
                     for b in [y[i][j] if i < len(y) and j < len(y[i]) else ""]]
            bad = [(a, b) for a, b in cells if not self._same_cell(a, b)]
            if cells and len(bad) == len(cells):
                raise ConversionError("Tablo hücreleri çıktıya taşınmadı.")
            checks.append(f"{len(cells) - len(bad)}/{len(cells)} hücre aynı")
            if bad:
                sample = "; ".join(f"“{a[:24]}” → “{b[:24]}”" for a, b in bad[:3])
                job.warn(f"{len(bad)} hücrenin değeri veya gösterimi değişti: {sample}.")
            sheets = self._parts(src, sfmt) if sfmt in ("xlsx", "ods") else 1
            if dfmt in ("csv", "tsv") and sfmt not in ("csv", "tsv"):
                job.warn("Biçimlendirme ve formüller taşınmaz; yalnız hücre değerleri yazıldı.")
                if sheets > 1:
                    job.warn(f"Kaynakta {sheets} sayfa var; {dfmt} yalnız etkin sayfayı içerir.")
            elif sheets > 1 and dfmt in ("xlsx", "ods") and self._parts(out, dfmt) < sheets:
                raise ConversionError("Tablo sayfaları eksik.")
        elif scat == "slides" and dcat in ("slides", "image") or scat == "slides" and dfmt == "pdf":
            want = self._parts(src, sfmt) if sfmt != "ppt" else 0
            got = len(outs) if dcat == "image" else self.poppler.pages(out, job) if dfmt == "pdf" and self.poppler.binary() else self._parts(out, dfmt)
            if want and got and got != want:
                raise ConversionError(f"Slayt sayısı uyuşmuyor: {want} → {got}.")
            checks.append(f"{got} slayt")
            job.warn("Animasyon, geçiş ve konuşmacı notları korunmayabilir.")
        if scat in ("document", "slides") and (dcat in ("document", "slides")) and "ppt" != sfmt:
            before, after = self._words(src, sfmt, job), self._words(out, dfmt, job)
            total = sum(before.values())
            if total:
                kept = sum((before & after).values()) / total
                if kept < 0.5:
                    raise ConversionError(f"Metnin yalnız %{kept * 100:.0f} kadarı çıktıda bulundu.")
                checks.append(f"metnin %{kept * 100:.0f} kadarı korundu")
                if kept < 0.97:
                    job.warn(f"Metnin yaklaşık %{(1 - kept) * 100:.0f} kadarı çıktıda bulunamadı.")
            elif sfmt == "pdf":
                raise ConversionError("PDF'te metin katmanı yok (taranmış olabilir); önce OCR gerekir.")
            if sfmt == "pdf" and dfmt != "txt":
                job.warn("PDF sayfa düzeni yaklaşık olarak yeniden kuruldu; tablo ve sütunları kontrol et.")
            elif dfmt in ("txt", "md"):
                job.warn("Görseller ve sayfa düzeni taşınmaz" + ("; biçimlendirme kaldırıldı." if dfmt == "txt" else "."))
            if sfmt in ("html", "md") and re.search(r"<img\b[^>]*src=[\"'](?!data:)|!\[[^\]]*\]\(", decode_text(src.read_bytes())):
                job.warn("Dış dosyaya bağlı görseller çıktıya gömülmedi.")
        return checks

    # -- conversion

    @staticmethod
    def _place(tmp: Path, directory: Path, stem: str, fmt: str) -> Path:
        """Publish under a free name; an existing file is never replaced, even in a race."""
        for n in range(1, 1000):
            target = directory / (f"{stem}.{fmt}" if n == 1 else f"{stem} ({n}).{fmt}")
            try:
                os.link(tmp, target)
            except FileExistsError:
                continue
            except OSError:  # file systems without hard links
                try:
                    with tmp.open("rb") as a, target.open("xb") as b:
                        shutil.copyfileobj(a, b, 1 << 20)
                except FileExistsError:
                    continue
            tmp.unlink()
            target.chmod(0o644)
            return target
        raise ConversionError("Çıktı için boş dosya adı bulunamadı.")

    def _convert_one(self, src: Path, dfmt: str, out_dir: Path | None, options: dict[str, Any], cancel) -> dict[str, Any]:
        started = time.monotonic()
        sfmt = format_of(src.name)
        if not sfmt:
            raise ConversionError("Dosya biçimi uzantısından tanınmadı.")
        steps = self.route(sfmt, dfmt)
        before = src.stat()
        if before.st_size == 0:
            raise ConversionError("Kaynak dosya boş.")
        directory = out_dir or src.parent
        if shutil.disk_usage(directory).free < before.st_size * 2 + 64 * 1024 ** 2:
            raise ConversionError("Hedef diskte yeterli boş alan yok.")
        media = CATEGORY[sfmt] in ("video", "audio", "archive")
        try:
            work = tempfile.TemporaryDirectory(prefix=".yaver-donusum-", dir=directory)
        except OSError as exc:
            raise ConversionError(f"Çıktı klasörüne yazılamıyor: {exc.strerror}") from None
        with work as tmp:
            job = Job(Path(tmp), quality=options.get("quality") or DEFAULT_QUALITY, dpi=options.get("dpi") or 0, cancel=cancel,
                      deadline=started + (3600 if media else 240))
            banned: set[tuple[str, str, str]] = set()
            while True:
                try:
                    current = [src]
                    for engine, a, b in steps:
                        current = [o for item in current for o in engine.convert(item, a, b, job)]
                    checks = self._check(src, sfmt, current, dfmt, job)
                    break
                except ConversionError:
                    # A tool may claim a conversion and still write a bad file: try another route before giving up.
                    if (cancel is not None and cancel.is_set()) or time.monotonic() > job.deadline:
                        raise
                    engine, a, b = steps[-1]
                    banned.add((engine.name, a, b))
                    other = find_route(sfmt, dfmt, self.graph(), banned) if len(banned) < 3 else []
                    if not other:
                        raise
                    steps, job.warnings = other, []
            after = src.stat()
            if (after.st_size, after.st_mtime_ns, after.st_ino) != (before.st_size, before.st_mtime_ns, before.st_ino):
                raise ConversionError("Kaynak dosya dönüştürme sırasında değişti; çıktı bırakılmadı.")
            stem = _stem(src.name)
            if len(current) == 1:
                placed = [self._place(current[0], directory, stem, dfmt)]
            else:
                for n in range(1, 1000):
                    folder = directory / (f"{stem}-{dfmt}" if n == 1 else f"{stem}-{dfmt} ({n})")
                    try:
                        folder.mkdir()
                        break
                    except FileExistsError:
                        continue
                width = len(str(len(current)))
                placed = [self._place(o, folder, f"{stem}-{i:0{width}d}", dfmt) for i, o in enumerate(current, 1)]
        return {"source": str(src), "outputs": [str(p) for p in placed], "bytes": sum(p.stat().st_size for p in placed),
                "route": [f"{a}→{b} ({e.name})" for e, a, b in steps], "checks": checks, "warnings": job.warnings,
                "seconds": round(time.monotonic() - started, 2)}

    def expand_sources(self, sources: list[str], source_format: str, boundary: Path) -> list[Path]:
        wanted = normalize_format(source_format) if source_format else ""
        if source_format and not wanted:
            raise PolicyError(f"Tanınmayan kaynak biçimi: {source_format[:40]}")
        found: list[Path] = []
        for raw in sources:
            path = self.files.resolve_safe_path(raw, must_exist=True, root_override=boundary)
            if path.is_dir():
                if not wanted:
                    raise PolicyError("Klasör dönüştürmek için source_format (kaynak biçimi) belirt.")
                found += [p for p in sorted(path.iterdir()) if p.is_file() and not p.is_symlink()
                          and not p.name.startswith(".") and format_of(p.name) == wanted]
            elif not wanted or format_of(path.name) == wanted:
                found.append(path)
        found = list(dict.fromkeys(found))
        if not found:
            raise PolicyError("Dönüştürülecek uygun dosya bulunamadı.")
        if len(found) > MAX_BATCH:
            raise PolicyError(f"Tek seferde en çok {MAX_BATCH} dosya dönüştürülür; {len(found)} dosya bulundu.")
        return found

    def convert(self, sources: list[str], target_format: str, *, source_format: str = "", output_dir: str = "", quality: int = 0,
                dpi: int = 0, root_override: Path | None = None, conversation_id: str = "", cancel_event=None) -> dict[str, Any]:
        require_normal_user()
        boundary = (root_override or self.files.root).resolve()
        dfmt = normalize_format(target_format)
        if not dfmt:
            raise PolicyError(f"Tanınmayan hedef biçimi: {str(target_format)[:40]}")
        items = self.expand_sources(sources, source_format, boundary)
        out_dir = None
        if output_dir:
            out_dir = self.files.resolve_safe_path(output_dir, root_override=boundary)
            if out_dir.exists() and not out_dir.is_dir():
                raise PolicyError("Çıktı hedefi bir klasör değil.")
            out_dir.mkdir(parents=True, exist_ok=True)
        options = {"quality": quality, "dpi": dpi}

        def one(src: Path) -> dict[str, Any]:
            if cancel_event is not None and cancel_event.is_set():
                return {"source": str(src), "error": "İptal edildi."}
            try:
                return self._convert_one(src, dfmt, out_dir, options, cancel_event)
            except (ConversionError, PolicyError) as exc:
                return {"source": str(src), "error": str(exc)}
            except (OSError, ValueError, KeyError, zipfile.BadZipFile, csv.Error) as exc:
                return {"source": str(src), "error": f"Dosya işlenemedi ({type(exc).__name__})."}

        # ffmpeg already uses every core for one file; short single-threaded tools gain from a small pool
        heavy = any(CATEGORY.get(format_of(p.name)) == "video" for p in items)
        if len(items) == 1 or heavy:
            results = [one(p) for p in items]
        else:
            with ThreadPoolExecutor(max_workers=min(4, len(items), os.cpu_count() or 1)) as pool:
                results = list(pool.map(one, items))
        done = [r for r in results if "outputs" in r]
        failed = [r for r in results if "error" in r]
        outputs = [o for r in done for o in r["outputs"]]
        for o in outputs:
            self.files.record_jarvis_artifact(o, capability="convert.files", conversation_id=conversation_id, root_override=boundary)
        return {"ok": bool(done), "verified": bool(done) and not failed, "partial": bool(done and failed), "target_format": dfmt,
                "converted": done, "failed": failed, "outputs": outputs[:MAX_BATCH], "output_path": outputs[0] if outputs else "",
                "originals_preserved": True,
                "tell_the_user": list(dict.fromkeys(w for r in done for w in r["warnings"]))[:8],
                "error": "" if done else "; ".join(dict.fromkeys(r["error"] for r in failed))[:600],
                "summary": self._summary(done, failed, dfmt, boundary)}

    # -- joining and picking PDF pages

    @staticmethod
    def _page_list(spec: str, total: int, name: str) -> list[int]:
        """"2", "1-3,5" or "" (all pages), in the order written."""
        pages: list[int] = []
        for part in (p.strip() for p in str(spec or "").split(",") if p.strip()):
            m = re.fullmatch(r"(\d{1,5})(?:\s*-\s*(\d{1,5}))?", part)
            if not m:
                raise ConversionError(f"Sayfa aralığı anlaşılmadı: {part[:20]} (örnek: 1-3,5).")
            a, b = int(m[1]), int(m[2] or m[1])
            if not (1 <= a <= total and 1 <= b <= total):
                raise ConversionError(f"{name} {total} sayfa; istenen sayfa yok: {part}.")
            pages += list(range(a, b + 1)) if a <= b else list(range(a, b - 1, -1))
        return pages or list(range(1, total + 1))

    def _as_pdf(self, src: Path, job: Job) -> tuple[Path, list[str]]:
        fmt = format_of(src.name)
        if fmt == "pdf":
            return src, []
        if CATEGORY.get(fmt) == "image" and self.magick.binary():
            # A picture becomes one A4 page of its own orientation instead of a page as large as its pixels.
            picture = src if fmt in ("png", "jpg") else Path(self._convert_one(src, "png", job.work, {}, job.cancel)["outputs"][0])
            size = self.magick.frames(picture, job)[0]
            w, h = (2339, 1654) if size["width"] > size["height"] else (1654, 2339)
            dst = job.new("pdf")
            try:
                job.run([self.magick.binary(), f"{picture}[0]", "-auto-orient", "-background", "white", "-alpha", "remove",
                         "-resize", f"{w - 160}x{h - 160}>", "-gravity", "center", "-extent", f"{w}x{h}",
                         "-units", "PixelsPerInch", "-density", "200", str(dst)], read=(picture,))
                if dst.is_file():
                    return dst, []
            except ConversionError:
                pass  # this ImageMagick may not write PDF; the ordinary route below may
        made = self._convert_one(src, "pdf", job.work, {}, job.cancel)
        pdf = Path(made["outputs"][0])
        info, _ = job.run([self.poppler._tool("pdfinfo"), str(pdf)])
        size = re.search(r"^Page size:\s+([\d.]+) x ([\d.]+)", info, re.M)
        if size and CATEGORY.get(fmt) == "document" and float(size[1]) < float(size[2]) and abs(float(size[2]) - 842) > 3:
            # Converters pick their own paper (often Letter); joined papers should all be A4.
            a4 = job.new("pdf")
            job.run([self.poppler._tool("pdftocairo"), "-pdf", "-paper", "A4", str(pdf), str(a4)])
            pdf = a4
        return pdf, made["warnings"]

    def combine_pdf(self, parts: list[dict[str, Any]], output_path: str, *, root_override: Path | None = None,
                    conversation_id: str = "", cancel_event=None) -> dict[str, Any]:
        """Join files (or chosen PDF pages) into one new PDF and compare every page with its source."""
        require_normal_user()
        boundary = (root_override or self.files.root).resolve()
        sources = [(self.files.resolve_safe_path(str(p.get("path") or ""), must_exist=True, allow_dir=False, root_override=boundary),
                    str(p.get("pages") or "")) for p in parts]
        target = self.files.resolve_safe_path(output_path, allow_dir=False, root_override=boundary)
        if target.suffix.lower() != ".pdf":
            raise PolicyError("Çıktı adı .pdf ile bitmeli.")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            if not self.poppler.binary():
                raise ConversionError("Gerekli araç kurulu değil: pdfunite (paket: poppler). Yaver onaysız kurulum yapmaz.")
            with tempfile.TemporaryDirectory(prefix=".yaver-donusum-", dir=target.parent) as tmp:
                job = Job(Path(tmp), cancel=cancel_event, deadline=time.monotonic() + 600)
                pieces: list[Path] = []
                expected: list[str] = []
                page_map: list[dict[str, Any]] = []
                ready: dict[Path, tuple[Path, int, list[str]]] = {}
                for src, spec in sources:
                    if src not in ready:
                        pdf, warnings = self._as_pdf(src, job)
                        for w in warnings:
                            job.warn(w)
                        ready[src] = (pdf, self.poppler.pages(pdf, job), self.poppler.text(pdf, job).split("\f"))
                    pdf, total, texts = ready[src]
                    wanted = self._page_list(spec, total, src.name)
                    if len(expected) + len(wanted) > MAX_PAGES:
                        raise ConversionError(f"Tek seferde en çok {MAX_PAGES} sayfa birleştirilir.")
                    first = len(expected) + 1
                    expected += [texts[n - 1] if n <= len(texts) else "" for n in wanted]
                    page_map.append({"pages": f"{first}-{len(expected)}" if len(wanted) > 1 else str(first), "from": src.name,
                                     "source_pages": spec or "tümü"})
                    if wanted == list(range(1, total + 1)):
                        pieces.append(pdf)
                        continue
                    for n in wanted:
                        one = job.new("pdf")
                        job.run([self.poppler._tool("pdfseparate"), "-f", str(n), "-l", str(n), str(pdf), str(one)], read=(pdf,))
                        pieces.append(one)
                out = job.new("pdf")
                if len(pieces) == 1:
                    shutil.copyfile(pieces[0], out)
                else:
                    outside = tuple(dict.fromkeys(p for p in pieces if not p.is_relative_to(job.work)))
                    job.run([self.poppler._tool("pdfunite"), *map(str, pieces), str(out)], read=outside)
                got = self.poppler.text(out, job).split("\f")
                plain = lambda t: " ".join(t.split())
                if self.poppler.pages(out, job) != len(expected) or [plain(t) for t in got[:len(expected)]] != [plain(t) for t in expected]:
                    raise ConversionError("Birleşik PDF'in sayfaları kaynaklarla eşleşmedi; çıktı bırakılmadı.")
                placed = self._place(out, target.parent, target.stem, "pdf")
                notes = list(job.warnings)
        except (ConversionError, OSError) as exc:
            return {"ok": False, "verified": False, "error": str(exc), "summary": f"PDF hazırlanamadı: {exc}"}
        self.files.record_jarvis_artifact(placed, capability="documents.combine_pdf", conversation_id=conversation_id, root_override=boundary)
        return {"ok": True, "verified": True, "output_path": str(placed), "outputs": [str(placed)], "page_count": len(expected),
                "page_map": page_map, "originals_preserved": True, "tell_the_user": notes[:8],
                "summary": f"{len(expected)} sayfalık PDF hazır, her sayfa kaynağıyla karşılaştırıldı: "
                           f"`{self.files.display_path(placed, boundary)}`"}

    def _summary(self, done, failed, dfmt, boundary) -> str:
        shown = lambda p: self.files.display_path(Path(p), boundary)
        lines = []
        if len(done) == 1 and not failed:
            r = done[0]
            where = shown(r["outputs"][0]) if len(r["outputs"]) == 1 else f"{shown(Path(r['outputs'][0]).parent)} ({len(r['outputs'])} dosya)"
            lines.append(f"**{Path(r['source']).name}** {dfmt} biçimine dönüştürüldü: `{where}`")
            lines.append("Doğrulama: " + ", ".join(r["checks"]) + ".")
        else:
            lines.append(f"{len(done) + len(failed)} dosyadan {len(done)} tanesi {dfmt} biçimine dönüştürüldü.")
            for r in done[:12]:
                lines.append(f"- {Path(r['source']).name} → `{shown(r['outputs'][0])}`")
            if len(done) > 12:
                lines.append(f"- … ve {len(done) - 12} dosya daha")
        notes = Counter(w for r in done for w in r["warnings"])
        for text, count in list(notes.items())[:6]:
            lines.append(f"- Uyarı: {text}" + (f" ({count} dosya)" if count > 1 else ""))
        for r in failed[:8]:
            lines.append(f"- Dönüştürülemedi: {Path(r['source']).name} — {r['error']}")
        if len(failed) > 8:
            lines.append(f"- … ve {len(failed) - 8} başarısız dosya daha")
        if done:
            lines.append("Özgün dosyalara dokunulmadı.")
        return "\n".join(lines)

    def register_capabilities(self, registry) -> None:
        def _root(ctx):
            return Path(str(ctx["workspace_root"])).resolve() if ctx and ctx.get("workspace_root") else None

        registry.register(CapabilitySpec(
            name="convert.formats",
            title_tr="Dönüştürülebilir biçimleri göster",
            description_tr="Kurulu yerel araçlarla hangi dosya biçiminin hangisine dönüşebildiğini, rotayı ve eksik araçları bildirir.",
            category="files", risk=RiskLevel.READ_ONLY, read_only=True, source="convert", timeout_s=30.0,
            input_schema={"type": "object", "properties": {
                "source": {"type": "string", "maxLength": 400, "description": "Dosya adı veya biçim, ör. docx"},
                "target": {"type": "string", "maxLength": 20}}, "additionalProperties": False},
            handler=lambda p, ctx, h: self.formats(p.get("source", ""), p.get("target", ""), root_override=_root(ctx)),
        ))
        registry.register(CapabilitySpec(
            name="documents.combine_pdf",
            title_tr="Her tür dosyadan tek PDF yap, sayfa ayır",
            description_tr=("PDF, metin, Markdown, Word ve görsel dosyalarını verilen sırayla tek PDF yapar; PDF'ten sayfa ayırır, sayfa "
                            "sırasını değiştirir (birleştir, ekle, böl, çıkar, sırala). Her dosya yeni sayfada başlar. Dosyaları önce "
                            "elle dönüştürme veya sunuma çevirme. pages örneği: 1-3,5; boşsa tümü. Özgünler korunur."),
            category="documents", risk=RiskLevel.LOW, read_only=False, reversible=True, idempotent=False,
            requires_approval_in_root=False, source="convert", timeout_s=620.0,
            input_schema={"type": "object", "required": ["parts", "output_path"], "properties": {
                "parts": {"type": "array", "minItems": 1, "maxItems": 60, "items": {
                    "type": "object", "required": ["path"], "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 400},
                        "pages": {"type": "string", "maxLength": 200}}, "additionalProperties": False}},
                "output_path": {"type": "string", "minLength": 5, "maxLength": 400}}, "additionalProperties": False},
            handler=lambda p, ctx, h: self.combine_pdf(
                p["parts"], p["output_path"], root_override=_root(ctx), conversation_id=(ctx or {}).get("conversation_id", ""),
                cancel_event=getattr(h, "cancel_event", None)),
        ))
        registry.register(CapabilitySpec(
            name="convert.files",
            title_tr="Dosya biçimini dönüştür",
            description_tr=("Görsel, belge, tablo, sunum, video, ses ve arşiv dosyalarını tekli veya toplu dönüştürür (dönüştür, çevir, "
                            "farklı biçimde kaydet). Birden çok dosyadan TEK PDF için bunu değil documents.combine_pdf aracını kullan. Yerel ve ağsız çalışır, özgünleri korur, çıktıyı doğrular, kaybı bildirir. "
                            "Klasör için source_format ver. tell_the_user içindeki kayıp uyarılarını yanıtta mutlaka belirt."),
            category="files", risk=RiskLevel.LOW, read_only=False, reversible=True, idempotent=False,
            requires_approval_in_root=False, source="convert", timeout_s=3600.0,
            input_schema={"type": "object", "required": ["sources", "target_format"], "properties": {
                "sources": {"type": "array", "minItems": 1, "maxItems": MAX_BATCH, "items": {"type": "string", "minLength": 1, "maxLength": 400}},
                "target_format": {"type": "string", "minLength": 1, "maxLength": 20},
                "source_format": {"type": "string", "maxLength": 20},
                "output_dir": {"type": "string", "maxLength": 400},
                "quality": {"type": "integer", "minimum": 1, "maximum": 100},
                "dpi": {"type": "integer", "minimum": 36, "maximum": 600}}, "additionalProperties": False},
            handler=lambda p, ctx, h: self.convert(
                p["sources"], p["target_format"], source_format=p.get("source_format", ""), output_dir=p.get("output_dir", ""),
                quality=int(p.get("quality", 0)), dpi=int(p.get("dpi", 0)), root_override=_root(ctx),
                conversation_id=(ctx or {}).get("conversation_id", ""), cancel_event=getattr(h, "cancel_event", None)),
        ))


# ------------------------------------------------------------------------------------------- model-free requests

_VERB = re.compile(r"^(?:yaver[, ]+)?(?:lütfen\s+)?(.+?)\s+(\S+?)(?:\s+(?:format|biçim)[ıi]na|\s+(?:format|biçim)ine)?\s+"
                   r"(?:dönüştür|çevir)(?:ür müsün|ir misin|ebilir misin|sene)?(?:\s+lütfen)?[.!? ]*$", re.I)
_FOLDER = re.compile(r"^(?:(.+?)\s+(?:klasöründeki|dizinindeki|klasörümdeki)\s+)(?:(?:tüm|bütün)\s+)?(\S+)\s+"
                     r"(?:dosya|görsel|resim|belge|tablo|sunum|video|ses|arşiv)\w*$", re.I)


def _target_token(token: str) -> str:
    token = token.replace("’", "'").casefold()
    base = token.split("'", 1)[0]
    for cand in (base, re.sub(r"(?:y|n)?[ae]$", "", base)):
        if normalize_format(cand):
            return normalize_format(cand)
    return ""


def parse_request(text: str) -> dict[str, Any] | None:
    """A complete, literal conversion request; anything conditional or vague is left to the agent."""
    match = _VERB.match(str(text or "").strip())
    target = _target_token(match[2]) if match else ""
    if not target or len(text) > 400:
        return None
    subject = match[1].strip()
    folder = _FOLDER.match(subject)
    if folder:
        fmt = normalize_format(folder[2])
        return {"sources": [folder[1].strip("\"'")], "source_format": fmt, "target_format": target} if fmt else None
    sources = []
    for part in re.split(r"\s*,\s*|\s+ve\s+", subject):
        part = re.sub(r"\s+(?:dosya|belge|görsel|resm|video|tablo|sunu|arşiv)\w*$", "", part.strip(), flags=re.I)
        part = re.sub(r"['’]\w{1,3}$", "", part).strip("\"'")
        if not format_of(part):
            return None
        sources.append(part)
    return {"sources": sources, "target_format": target} if sources else None
