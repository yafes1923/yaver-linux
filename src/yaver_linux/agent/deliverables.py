"""Which files of a turn are the result the user asked for, and which are only working material.

A turn may write many files: the requested document, a script that checks it, a draft, the pictures inside it.
Only the requested results are shown as cards. Everything else stays on disk and is listed in the operation log.
The rules look at the request, the answer and the files themselves; they know nothing about particular tasks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote, unquote, urlsplit

CODE_EXTS = frozenset({
    ".py", ".sh", ".bash", ".zsh", ".fish", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".c", ".h", ".cpp", ".hpp", ".cc", ".rs",
    ".go", ".java", ".kt", ".rb", ".php", ".pl", ".lua", ".sql", ".qml", ".css", ".scss", ".ps1", ".bat", ".ipynb", ".r",
})
IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".avif", ".bmp"})
_TEXT_EXTS = frozenset({".html", ".htm", ".md", ".markdown", ".bbcode", ".txt", ".css", ".tex", ".svg"})
_KIND_EXTS: dict[str, frozenset[str]] = {
    "html": frozenset({".html", ".htm"}),
    "pdf": frozenset({".pdf"}),
    "slides": frozenset({".pptx", ".odp", ".ppt"}),
    "sheet": frozenset({".xlsx", ".ods", ".csv", ".xls"}),
    "word": frozenset({".docx", ".odt", ".doc", ".rtf"}),
    "markdown": frozenset({".md", ".markdown"}),
    "text": frozenset({".txt", ".bbcode"}),
    "image": IMAGE_EXTS,
    "video": frozenset({".mp4", ".webm", ".mkv", ".mov"}),
    "audio": frozenset({".mp3", ".wav", ".ogg", ".flac", ".m4a", ".opus"}),
    "archive": frozenset({".zip", ".7z", ".tar", ".gz", ".xz", ".zst"}),
    "data": frozenset({".json", ".yaml", ".yml", ".toml", ".xml"}),
    "code": CODE_EXTS,
}
_KIND_WORDS: dict[str, str] = {
    "html": r"html|web\s*sayfas\w*|internet\s*sayfas\w*",
    "pdf": r"pdf",
    "slides": r"sunu\w*|slayt\w*|pptx?|powerpoint|odp",
    "sheet": r"excel|xlsx?|csv|ods|hesap\s*tablo\w*|elektronik\s*tablo\w*",
    "word": r"word|docx?|odt",
    "markdown": r"markdown|\.md",
    "text": r"txt|metin\s*dosya\w*|bbcode",
    "image": r"görsel\w*|gorsel\w*|resi?m\w*|fotoğra\w*|fotogra\w*|çizim\w*|logo\w*|afiş\w*|poster\w*|png|jpe?g|webp|svg",
    "video": r"video\w*|mp4|webm|animasyon\w*",
    "audio": r"ses\s*dosya\w*|seslendir\w*|mp3|wav",
    "archive": r"zip\w*|arşiv\w*|arsiv\w*",
    "data": r"json|yaml|xml",
    "code": r"beti[kğ]\w*|script\w*|kod\w*|python\w*|bash|program\w*|fonksiyon\w*",
}
_TOPIC_AFTER = r"(?:\s+\S+){0,2}?\s*(?:anlat\w*|açıkla\w*|acikla\w*|hakkında|hakkinda|üzerine|uzerine|konulu|öğret\w*|ogret\w*|tanıt\w*|tanit\w*|ile\s+ilgili|kullan\w*)"
_MAKE = r"(?:yaz|oluştur|olustur|hazırla|hazirla|üret|uret|ver|yap|kodla|geliştir|gelistir|çıkar|cikar|kaydet|dönüştür|donustur|çevir|cevir)\w*"
_SHOW_CODE_RE = re.compile(
    r"\b(?:kod\w*|beti[kğ]\w*|script\w*|kaynak\w*)\b[^.!?\n]{0,30}\b(?:göster|goster|görmek|gormek|görebil|gorebil|önizle|onizle|yazdır|yazdir)\w*", re.I)
_WORKING_NAME_RE = re.compile(
    r"(?:^|[\W_])(?:test|tests|doğrulama|dogrulama|doğrula|dogrula|kontrol|denetim|verify|check|tmp|temp|geçici|gecici|taslak|draft|"
    r"ara|yardımcı|yardimci|helper|build|render|olustur|oluştur|generate|uret|üret)(?:[\W_]|\d|$)", re.I)


@dataclass
class Deliverables:
    final: list[str] = field(default_factory=list)
    working: list[str] = field(default_factory=list)
    show_code: bool = False


def requested_kinds(request: str) -> set[str]:
    """Output types the request asks to be made. "X'i anlatan rehber" names X as a topic, not as an output."""
    kinds: set[str] = set()
    for sentence in re.split(r"[.!?\n;]+(?=\s|$)", str(request or "")):
        for kind, words in _KIND_WORDS.items():
            for match in re.finditer(rf"(?<!\w)(?:{words})(?!\w)(?:['’]\w+)?", sentence, re.I):
                rest = sentence[match.end():]
                if re.match(_TOPIC_AFTER, rest, re.I):
                    continue
                # "Örnek kod çalışsın" talks about code inside the result; a script is an output only when it is made.
                if kind == "code" and not re.match(rf"[^,]{{0,45}}?\b{_MAKE}", rest, re.I):
                    continue
                kinds.add(kind)
    return kinds


def _kind_of(path: Path) -> str:
    ext = path.suffix.lower()
    return next((kind for kind, exts in _KIND_EXTS.items() if ext in exts), "")


def _used_inside(path: Path, others: Iterable[Path]) -> bool:
    """True when another result of the turn already contains or links this file."""
    names = {path.name, quote(path.name)}
    for other in others:
        if other == path or other.suffix.lower() not in _TEXT_EXTS:
            continue
        try:
            text = other.read_bytes()[:400_000].decode("utf-8", "replace") if other.stat().st_size < 8_000_000 else ""
        except OSError:
            continue
        if any(name in text for name in names):
            return True
    return False


def select_outputs(request: str, answer: str, paths: Iterable[str]) -> Deliverables:
    files: list[Path] = []
    for raw in paths:
        try:
            path = Path(str(raw)).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if path not in files and path.is_file():
            files.append(path)
    result = Deliverables(show_code=bool(_SHOW_CODE_RE.search(str(request or ""))))
    if not files:
        return result
    request_l = str(request or "").casefold()
    kinds = requested_kinds(request)
    named = {p for p in files if p.name.casefold() in request_l}

    def is_working(path: Path) -> bool:
        if path in named:
            return False
        kind = _kind_of(path)
        if _WORKING_NAME_RE.search(path.stem):
            return True
        if kind == "code" and "code" not in kinds:
            return True
        # A draft turned into the requested format: rapor.md -> rapor.pdf.
        if kind not in kinds and any(o != path and o.stem == path.stem and o.suffix != path.suffix and _kind_of(o) in kinds
                                     for o in files):
            return True
        return kind not in kinds and _used_inside(path, files)

    final = [p for p in files if not is_working(p)]
    if kinds:
        asked = [p for p in final if p in named or _kind_of(p) in kinds]
        final = asked or final
    if not final:  # nothing matched the rules: never hide the only result
        said = [p for p in files if p.name in str(answer or "")]
        final = said or files[-1:]
    result.final = [str(p) for p in final]
    result.working = [str(p) for p in files if p not in final]
    return result


def without_citation_debris(answer: str) -> str:
    """Drop broken citation brackets a model sometimes leaves at the very end ("...md`】【。")."""
    text = str(answer or "")
    tail = re.search(r"[\s【】。]*[【】][\s【】。]*$", text)
    if tail is None or text.count("【") == text.count("】") and re.search(r"【[^【】]+】\s*。?\s*$", text):
        return text
    return text[:tail.start()].rstrip()


def without_repeated_files(answer: str, shown: Iterable[str]) -> str:
    """The card already opens the file, so the text keeps its name but not a second link or its full path."""
    text = str(answer or "")
    for raw in shown:
        path = Path(raw)
        home = str(Path.home())
        spellings = {str(path), path.as_uri(), "file://" + str(path), quote(str(path))}
        if str(path).startswith(home + "/"):
            spellings |= {"~" + str(path)[len(home):]}
        # A line that is nothing but a link to the file ("[PDF'yi indir](rapor.pdf)") is what the card already offers.
        targets = "|".join(re.escape(t) for t in sorted(spellings | {path.name, "./" + path.name, quote(path.name)}, key=len, reverse=True))
        link = rf"(?<!!)\[([^\]\n]+)\]\(<?(?:{targets})>?(?:\s+\"[^\"]*\")?\)"
        shorter = re.sub(rf"(?m)^[ \t]*(?:[-*•][ \t]*)?(?:\*\*)?{link}(?:\*\*)?[ \t]*\.?[ \t]*(?:\n|$)", "", text)
        text = shorter if shorter.strip() else text
        text = re.sub(link, lambda m: path.name if _is_path(m[1]) else m[1], text)
        for spelling in sorted(spellings, key=len, reverse=True):
            s = re.escape(spelling)
            # A line that only says where the file is adds nothing next to the card.
            text = re.sub(rf"(?m)^[ \t]*(?:[-*•][ \t]*)?(?:\*\*)?(?:[^\W\d][\w .’']{{0,40}}:)?(?:\*\*)?[ \t]*`?{s}`?[ \t]*\.?[ \t]*(?:\n|$)", "", text)
            text = re.sub(rf"`{s}`|(?<![\w/]){s}(?![\w/])", path.name, text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _is_path(label: str) -> bool:
    value = unquote(urlsplit(label).path if label.startswith("file://") else label)
    return value.startswith(("/", "~/"))


def trim_card(card: dict[str, Any], *, show_code: bool) -> dict[str, Any]:
    """Source code appears in the chat only when the user asked to see it."""
    if not show_code and _kind_of(Path(str(card.get("path") or ""))) in ("code", "html", "data"):
        card["previewText"] = ""
    return card


def pictures_in_answer(images: list[dict], answer: str) -> list[dict]:
    """Found pictures that belong to something the answer names; all of them when it names none."""
    text = " ".join(str(answer or "").casefold().split())

    def named(im: dict) -> bool:
        name = " ".join(re.split(r"\s[(·|–—-]", str(im.get("title") or ""))[0].casefold().split())
        link = str(im.get("source_url") or "").rstrip("/").casefold()
        return (len(name) >= 3 and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text) is not None
                or link.count("/") >= 3 and re.search(rf"{re.escape(link)}(?![\w/-])", text) is not None)

    # The answer links to a page of the same site that none of the pictures shows: they belong to other options.
    sites = {urlsplit(str(im.get("source_url") or "")).hostname for im in images} - {None}
    linked = [u.rstrip("/.,") for u in re.findall(r"https?://[^\s)\]>]+", text) if urlsplit(u).hostname in sites]
    pages = {str(im.get("source_url") or "").rstrip("/").casefold() for im in images}
    if linked and not pages & set(linked):
        return [im for im in images if im.get("generated")]
    return [im for im in images if im.get("generated") or named(im)] or list(images)
