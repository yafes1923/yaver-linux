"""Byte-preserving edits to one app-specific Plasma window rule."""
from __future__ import annotations

import configparser
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile

from ..security import PolicyError

RULE_PREFIX = "yaver-window-"
_HEADER = re.compile(r"^\[[^\r\n]+\][ \t]*$", re.M)
_MAX_RULE_BOOK = 1024 * 1024


def rule_key(window_class: str, title: str) -> str:
    return RULE_PREFIX + hashlib.sha256(f"{window_class}\0{title}".encode()).hexdigest()[:24]


def _load(text: str) -> configparser.ConfigParser:
    book = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    book.optionxform = str
    try:
        book.read_string(text)
    except configparser.Error as exc:
        raise PolicyError("KWin kural biçimi güvenle ayrıştırılamadı.") from exc
    general = book["General"] if book.has_section("General") else {}
    if book.defaults() or any(key in general for key in ("rules", "count", "Order[$d]", "Order[$i]")):
        raise PolicyError("Bu KWin kural biçimi güvenle düzenlenemiyor.")
    return book


def _sections(text: str) -> dict[str, tuple[int, int]]:
    headers = list(_HEADER.finditer(text))
    return {m[0].strip(): (m.start(), headers[i + 1].start() if i + 1 < len(headers) else len(text))
            for i, m in enumerate(headers)}


def _order(text: str, rule_ids: list[str]) -> str:
    span = _sections(text).get("[General]")
    entry = "Order=" + ",".join(rule_ids) + "\n"
    if span is None:
        return "[General]\n" + entry + "\n" + text
    start, end = span
    block, substitutions = re.subn(r"^Order[ \t]*=[^\n]*\n?", lambda _: entry, text[start:end], flags=re.M)
    if not substitutions:
        header_end = block.index("\n") + 1 if "\n" in block else len(block)
        block = block[:header_end].rstrip("\n") + "\n" + entry + block[header_end:]
    return text[:start] + block + text[end:]


def update_rule(text: str, key: str, entries: dict[str, str], *, remove: bool = False) -> str:
    if not re.fullmatch(r"(?:yaver|jarvis)-window-[a-f0-9]{24}", key) or "\r" in text:
        raise PolicyError("Kural kimliği veya dosya biçimi desteklenmiyor.")
    book = _load(text)
    order = book.get("General", "Order", fallback="").split(",")
    order = [item for item in order if item]
    present = book.has_section(key)
    if present:
        if dict(book[key]) != entries or order.count(key) != 1:
            raise PolicyError("Kural dışarıdan değişmiş; mevcut ayar korunuyor.")
        if not remove:
            return text
        span = _sections(text).get(f"[{key}]")
        if span is None:
            raise PolicyError("Geri alınacak kuralın sınırı belirlenemedi.")
        start, end = span
        return _order(text[:start] + text[end:], [item for item in order if item != key])
    if remove or key in order:
        raise PolicyError("Geri alınacak kural güvenle doğrulanamadı.")
    values = "".join(f"{name}={value}\n" for name, value in entries.items())
    updated = _order(text, [*order, key])
    return updated.rstrip("\n") + f"\n\n[{key}]\n" + values


def read_rule_book(path: Path) -> str:
    try:
        info = path.lstat()
    except FileNotFoundError:
        if path.parent.is_symlink():
            raise PolicyError("KWin ayar dizini sembolik bağlantı.")
        return ""
    if (path.parent.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or info.st_mode & 0o022 or info.st_size > _MAX_RULE_BOOK):
        raise PolicyError("KWin kural dosyası güvenle düzenlenemiyor.")
    return path.read_bytes().decode()


def replace_rule_book(path: Path, before: str, after: str) -> None:
    fd, name = tempfile.mkstemp(prefix=".yaver-window-rule-", dir=path.parent)
    staged = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(after.encode())
            stream.flush()
            os.fsync(stream.fileno())
        if read_rule_book(path) != before:
            raise PolicyError("KWin kural dosyası eşzamanlı değişti. Güncel ayarlar korundu.")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
