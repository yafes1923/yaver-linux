"""A program or module a step needs is not on this computer: a fork in the road, not the end of the task.

Recognised from the failed tool's own words, so no model call is spent on it. The note goes to the model with the first such
failure; the turn is not taken as finished while the missing piece was met and no way past it was tried. Installing is never
done from here: it goes through the ordinary package tools, where the owner's words and the approval card decide.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

_NAME = r"[A-Za-z0-9][\w.+-]{1,60}"
_FORMS = tuple(re.compile(p, re.I) for p in (
    rf"kurulu değil: (?P<n>{_NAME})",
    rf"['\"‘“`]?(?P<n>{_NAME})['\"’”`]? (?:(?:bu )?(?:sistemde|bilgisayarda) )?(?:kurulu değil|yüklü değil)",
    rf"\((?P<n>{_NAME})\) kurulu değil",
    rf"no module named ['\"](?P<n>{_NAME})['\"]",
    rf"(?P<n>{_NAME}): (?:command not found|komut (?:yok|bulunamadı))",
    rf"no such file or directory: ['\"](?:/usr(?:/local)?/s?bin/)?(?P<n>{_NAME})['\"]",
    rf"dosya ya da dizin yok: ['\"]/usr(?:/local)?/s?bin/(?P<n>{_NAME})['\"]",
    rf"['\"‘“`]?(?:/usr(?:/local)?/s?bin/)(?P<n>{_NAME})['\"’”`]? bulunamadı",
))
_FILE_RE = re.compile(r"\.(?:txt|md|pdf|png|jpe?g|webp|json|ya?ml|toml|conf|cfg|ini|log|csv|docx?|xlsx?|odt|html?|iso|zip|service|timer|desktop)$", re.I)
# Words in front of "kurulu değil" that name a kind of thing, not a thing to look for.
_NOT_A_NAME = frozenset("sistemde bu paketi paket program uygulama araç şu motoru aracı yardımcısı tam henüz hiç şeması widget module".split())
_SEARCHED = ("packages.", "desktop.discover_apps", "system.inspect_executable", "web.", "research.")


def missing_program(text: Any) -> str:
    """The program, package or module the message says is not installed, or ""."""
    if re.search(r"kurulu\s+uygulama\s+bulamadım", str(text or ""), re.I):
        return "istenen uygulama"
    for form in _FORMS:
        for found in form.finditer(str(text or "")[:2000]):
            name = (found.group("n") or "").strip(".-")
            if len(name) > 1 and name.casefold() not in _NOT_A_NAME and not _FILE_RE.search(name):
                return name
    return ""


def way_on(name: str) -> str:
    return (f"Eksik araç: {name}. Bu yüzden görevi bırakma. Önce aynı sonucu verecek başka kurulu araç veya yöntem dene. Yoksa "
            "`packages.discover_sources` ile güvenilir kaynağını bul ve `packages.prepare_install` ile kurulumunu hazırla; kurulum izni ve "
            "onayı Yaver'indir, kullanıcı kurulum istemediyse kurma, yalnız öner. Bu araca bağlı olmayan adımları her durumda tamamla.")


_FORMAT = re.compile(r"(?:desteklenmeyen (?:metin dosyası uzantısı|belge biçimi)|metin okuma için desteklenmiyor): (?P<n>\.[\w+-]{1,15})(?![\w.])", re.I)


def unreadable_format(text: Any) -> str:
    """The file ending Yaver's own tool said it cannot read, or ""."""
    found = _FORMAT.search(str(text or "")[:2000])
    return found.group("n").casefold() if found else ""


def format_way(ending: str) -> str:
    return (f"Bu araç {ending} dosyasını işleyemiyor; bu yüzden görevi bırakma. `convert.formats` ile dönüştürme yoluna, "
            f"`packages.find_for_format` ile bu türü açan kurulu programa bak ve onunla sürdür.")


def _message(record: Any) -> str:
    data = getattr(record, "data", None)
    data = data if isinstance(data, dict) else {}
    return " ".join(str(x) for x in (data.get("error"), data.get("summary"), getattr(record, "summary_tr", "")) if x)


def left_missing(records: Iterable[Any]) -> str:
    """The missing program this turn ran into and then did nothing about, or ""."""
    records = list(records)
    for at, record in enumerate(records):
        if getattr(record, "ok", False) or getattr(record, "denied", False):
            continue
        if not (name := missing_program(_message(record))):
            continue
        cap = str(getattr(record, "capability", ""))
        later = records[at + 1:]
        # Looked for it, got the same tool to work, or changed something by another way: the fork was taken.
        if any(str(getattr(r, "capability", "")).startswith(_SEARCHED) or (
                getattr(r, "ok", False) and (getattr(r, "capability", "") == cap or getattr(r, "verified", None) is True)) for r in later):
            continue
        return name
    return ""
