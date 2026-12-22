"""One place that knows what a credential or an identity number looks like.

Every log, tool, sub-agent and provider path used its own list, so the same key was hidden on one path and
visible on another. Two levels keep ordinary work possible:

* mask_secrets(): passwords, keys, sessions, one-time codes and payment cards. Used on every path.
* mask_personal(): IBAN, T.C. identity number and phone. Only for what is stored or leaves the computer as a
  search, because the owner may well ask Yaver to read the IBAN on an invoice.

The list of token prefixes was compared with OpenUltron's ultron_safety.py (Apache-2.0); no code was copied.
"""
from __future__ import annotations

import re

MARK = "[gizlendi]"

_PEM_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S)
_TOKEN_RE = re.compile(
    r"\b(?:(?:sk|rk|pk)-(?=[\w-]{0,200}\d)[\w-]{16,}|nvapi-[\w-]{20,}|gsk_\w{20,}|hf_\w{20,}|glpat-[\w-]{16,}"
    r"|(?:gh[pousr]|github_pat)_\w{16,}|(?:AKIA|ASIA)[0-9A-Z]{16}\b|AIza[\w-]{20,}|xox[abeprs]-[\w-]{10,}"
    r"|(?:[srp]k_(?:live|test)|whsec|npm|dop_v1|shp(?:at|ss|ca|pa))_\w{16,}|pypi-[\w-]{30,}|SG\.[\w-]{16,}\.[\w-]{16,}|AGE-SECRET-KEY-1\w{40,}"
    r"|\d{8,10}:AA[\w-]{30,}|ya29\.[\w.-]{16,}|eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{4,})")
_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)(?!\[)[\w.~+/=-]{12,}")
_COOKIE_RE = re.compile(r"(?i)\b((?:set-)?cookie\s*:(?!\s*\[)\s*)[^\r\n]+")
_URL_LOGIN_RE = re.compile(r"(?i)\b([a-z][a-z0-9+.-]{0,20}://)[^/\s:@\"']+:[^/\s@\"']+@")
_LABEL = (r"(?:parola|şifre|sifre)(?:m|n|si|sı|niz|nız|miz|mız)?|password|passwd|passphrase|pwd|cvv|cvc"
          r"|api[ _-]?(?:key|anahtar[ıi]?m?)|gizli[ _-]?anahtar[ıi]?|(?:access|refresh|auth|id)[ _-]?token"
          r"|erişim[ _-]?belirteci|client[ _-]?secret|secret[ _-]?key|private[ _-]?key|session[ _-]?id")
# "parola: en az 8 karakter" is advice; a value has a digit or symbol, is quoted, or stands alone on its line.
_LABELLED_RE = re.compile(
    rf"(?i)(?<![\w-])([\"']?(?:\w*_)?(?:{_LABEL})[\"']?\s{{0,20}}(?:[:=]|\s(?:şu|şudur)\s{{0,20}}:?)\s{{0,20}})(?!\[)"
    r"(\"[^\"\r\n]{3,400}\"|'[^'\r\n]{3,400}'|(?=[^\s,;]{0,200}[\d!@#$%^&*+_?])[^\s,;\"']{3,}|[^\s,;\"']{3,200}(?=[ \t]{0,20}(?:$|[\r\n])))")
# DB_PASS=…, DISCORD_TOKEN=…, AWS_SECRET_ACCESS_KEY=… A key or token needs a digit, so SORT_KEY="created_at" stays readable.
_ENV_RE = re.compile(
    r"(?m)(?<![\w-])([A-Z][A-Z0-9_]{0,60}(?:_PASS(?:WORD|WD|PHRASE)?=|_(?:TOKEN|SECRET|KEY)=(?=['\"]?[^\s'\"]{0,200}\d))['\"]?)(?!\[)[^\s'\"]{6,}")
_NETRC_RE = re.compile(r"(?i)(\bmachine[ \t]+\S{1,200}\s+login[ \t]+\S{1,200}\s+password[ \t]+|\blogin[ \t]+\S{1,200}\s+password[ \t]+(?=\S{0,200}\d))(?!\[)\S+")
_FIRST_PERSON_RE = re.compile(r"(?i)\b((?:parolam|şifrem|sifrem)\s+)(?=\S{0,200}\d)(?!\[)[^\s,;]{4,}")
_ONE_TIME_RE = re.compile(
    r"(?i)\b((?:(?:doğrulama|onay|güvenlik|giriş|sms|tek kullanımlık)\s+(?:kod|şifre)\w*|otp|verification code)"
    r"[^\d\r\n]{0,16})\d{4,8}\b")
_CARD_RE = re.compile(r"(?<![\w.,-])\d(?:[ -]?\d){12,18}(?![\w-]|[.,]\d)")
_IBAN_RE = re.compile(r"(?i)\bTR\d{2}(?:[ ]?\d{4}){5}[ ]?\d{2}\b")
_TCKN_RE = re.compile(r"(?<![\w.,-])[1-9]\d{10}(?![\w-]|[.,]\d)")
_PHONE_RE = re.compile(r"(?<![\w.,-])(?:\+90[ -]?|0)\(?5\d{2}\)?[ -]?\d{3}[ -]?\d{2}[ -]?\d{2}(?![\w-]|[.,]\d)")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (1 + i % 2)
        total += n - 9 if n > 9 else n
    return total % 10 == 0 and len(set(digits)) > 2


def _tckn(d: str) -> bool:
    n = [int(c) for c in d]
    return (sum(n[0:9:2]) * 7 - sum(n[1:8:2])) % 10 == n[9] and sum(n[:10]) % 10 == n[10]


def _card(m: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", m[0])
    return f"[kart gizlendi ···{digits[-4:]}]" if digits[0] in "3456" and _luhn(digits) else m[0]


def mask_tokens(text: str) -> str:
    """Only unmistakable keys, for the owner's own message: a Wi-Fi password given on purpose must still work."""
    s = str(text or "")
    if "PRIVATE KEY" in s:
        s = _PEM_RE.sub("[özel anahtar gizlendi]", s)
    return _TOKEN_RE.sub(MARK, s)


def mask_secrets(text: str) -> str:
    s = str(text or "")
    if "PRIVATE KEY" in s:
        s = _PEM_RE.sub("[özel anahtar gizlendi]", s)
    s = _TOKEN_RE.sub(MARK, s)
    s = _BEARER_RE.sub(rf"\1{MARK}", s)
    s = _COOKIE_RE.sub(rf"\1{MARK}", s)
    if "://" in s:
        s = _URL_LOGIN_RE.sub(rf"\1{MARK}@", s)
    s = _LABELLED_RE.sub(rf"\1{MARK}", s)
    s = _FIRST_PERSON_RE.sub(rf"\1{MARK}", s)
    s = _ENV_RE.sub(rf"\1{MARK}", s)
    s = _NETRC_RE.sub(rf"\1{MARK}", s)
    s = _ONE_TIME_RE.sub(rf"\1{MARK}", s)
    return _CARD_RE.sub(_card, s)


def contains_secret(text: str) -> bool:
    s = str(text or "")
    return mask_secrets(s) != s


def mask_added(before: str, after: str) -> bool:
    """A model only sees masked values; writing the mask back would destroy the real one."""
    return any(after.count(m) > before.count(m) for m in (MARK, "[özel anahtar gizlendi]", "[kart gizlendi",
                                                          "[GİZLİ_VERİ_MASKELENDİ]", "[kimlik bilgili bağlantı gizlendi]"))


def mask_personal(text: str) -> str:
    s = _IBAN_RE.sub("[IBAN gizlendi]", str(text or ""))
    s = _PHONE_RE.sub("[telefon gizlendi]", s)
    return _TCKN_RE.sub(lambda m: "[kimlik no gizlendi]" if _tckn(m[0]) else m[0], s)
