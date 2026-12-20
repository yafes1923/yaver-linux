"""Dosya/klasör isteklerinde fiilin nesnesini ayırt eder: içerik mi, bulunduğu yer mi, düzenleme mi?

Türkçede fiilden hemen önceki ad isteğin nesnesidir: "klasördeki raporu aç" raporu, "raporun klasörünü aç" klasörü
ister. Belirli dosya, uygulama veya cümle listesi tutulmaz; yalnız bu dil kuralı uygulanır.
"""
from __future__ import annotations

import mimetypes
import re
import unicodedata

PURPOSES = ("open", "view", "edit", "location")

_FILLERS = frozenset({"bana", "lutfen", "bir", "hemen", "simdi", "once", "sonra", "da", "de", "tekrar", "yeniden"})
_OPEN = re.compile(r"ac(?:ar|in|iniz|abilir|alim|sana|ip|iver)?|goster\w*")
_VIEW = re.compile(r"(?:goruntule|onizle)(?!yici)\w*")
_EDIT = re.compile(r"duzenle(?!yici)\w*")
# "konumum" is the owner's own (geographic) location, not a file's.
_PLACE = re.compile(r"konum(?!um)\w*|yol(?:u|unu|una|unda|lari|larini)|(?:klasor|dizin)\w*")
_FILE_OBJECT = re.compile(r"dosya\w*|(?:resim|gorsel|fotograf|belge|rapor|tablo|sunum|video)\w+")


def fold(text: str) -> str:
    low = str(text or "").replace("İ", "i").replace("I", "i").casefold().replace("ı", "i")
    return "".join(c for c in unicodedata.normalize("NFKD", low) if not unicodedata.combining(c))


def _head(tokens: list[str], verb: int) -> str:
    """The noun right before the verb (its object), skipping politeness and filler words."""
    for tok in reversed(tokens[:verb]):
        if tok not in _FILLERS:
            return tok
    return ""


def _purposes(text: str) -> set[str]:
    tokens = re.findall(r"\w+", fold(text))
    found = set()
    for i, tok in enumerate(tokens):
        if _EDIT.fullmatch(tok):
            found.add("edit")
        elif _VIEW.fullmatch(tok):
            found.add("view")
        elif _OPEN.fullmatch(tok):
            found.add("location" if _PLACE.fullmatch(_head(tokens, i)) else "open")
    return found


def path_purpose(text: str) -> str:
    """location | edit | view | open, or "" when the request states none or several of them."""
    found = _purposes(text)
    return found.pop() if len(found) == 1 else ""


def asks_to_open(text: str) -> bool:
    """True when the owner asked to open or be shown something, so the opened window is the result itself."""
    return bool(_purposes(text))


def names_path_object(target: str) -> bool:
    """True when the object of "... aç" is a file, folder or location, so it cannot be an application name."""
    words = re.findall(r"\w+", fold(target))
    if not words:
        return False
    if _PLACE.fullmatch(words[-1]) or _FILE_OBJECT.fullmatch(words[-1]):
        return True
    return bool(re.search(r"\w\.\w{1,5}$", target.strip()) and mimetypes.guess_type(target.strip())[0])
