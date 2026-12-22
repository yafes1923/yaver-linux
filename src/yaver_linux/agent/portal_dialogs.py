"""Tell KDE Portal file dialogs apart from KDE Portal consent dialogs.

xdg-desktop-portal-kde draws two kinds of windows under one app id:

* file choosers requested by browsers and sandboxed apps (OpenFile/SaveFile). Their title is
  supplied by the calling application ("Farklı Kaydet", "Upload file"...), or one of the
  portal's own FileChooser defaults ("Dosya Aç", "Dosyayı Kaydet", "Klasör Seç");
* consent and selection dialogs (remote control, screen sharing, device access, input capture,
  application chooser, background activity, user info...). Their title comes from the portal's
  own translation catalog and only the owner answers them.

Rule (fail closed): a portal window is a file dialog only when its title is not one of the
portal's own strings (other than the FileChooser defaults) and contains no consent or credential
words. Everything else stays protected.

KWin keeps every portal window out of screen casts and the portal exposes no AT-SPI tree, so a
file dialog is invisible to screenshots; it is driven only through the window list plus the
keyboard (focused file-name field: full path + Return) and verified by the dialog closing and,
for saves, by the file on disk.
"""
from __future__ import annotations

import gettext
import re
from functools import lru_cache
from pathlib import Path

PORTAL_APP_IDS = (
    "org.freedesktop.impl.portal.desktop.kde",
    "xdg-desktop-portal-kde",
)

# Default FileChooser titles the portal uses when the caller gives none.
_FILE_CHOOSER_DEFAULTS = frozenset(
    s.casefold() for s in (
        "Open File", "Save File", "Select Folder", "Open", "Select",
        "Dosya Aç", "Dosyayı Kaydet", "Klasör Seç", "Aç", "Seç",
    )
)

# Consent / authorization vocabulary of portal and KDE dialogs (TR + EN). Any hit -> protected.
_PROTECTED_TITLE_RE = re.compile(
    r"(?i)(?:istendi|requested|uzaktan|remote|denetim|control|paylaş|share|sharing|aygıt|device|"
    r"giriş\s+yakalama|input\s+capture|ekran\s+görüntüsü|screenshot|screencast|ekran\s+yayın|"
    r"arka\s+plan|background|kullanıcı\s+bilgisi|user\s+info|başlatıcı|launcher|kısayol|shortcut|"
    r"uygulama\s+seç|choose\s+application|birlikte\s+aç|open\s+with|konum|location|izin|permission|"
    r"erişim|access|\?)"
)

_CREDENTIAL_TITLE_RE = re.compile(
    r"(?i)(?:parola|şifre|sifre|password|passphrase|pin\s*kodu|polkit|yetkilendirme|authentication|"
    r"kimlik\s+doğrula|kwallet|\bsudo\b|keyring|anahtarlık)"
)

# Windows that are always protected regardless of title.
_AUTH_APP_PARTS = (
    "polkit-kde-authentication-agent", "polkit-gnome-authentication-agent", "kwalletd", "ksecretd",
    "pinentry", "kscreenlocker_greet", "pkexec", "keepassxc", "bitwarden", "1password", "seahorse",
)


def is_portal_app(app_id: str) -> bool:
    low = str(app_id or "").casefold()
    return any(p in low for p in PORTAL_APP_IDS)


@lru_cache(maxsize=1)
def _portal_owned_titles() -> frozenset[str]:
    """Short UI strings from the installed xdg-desktop-portal-kde catalogs (msgid and msgstr)."""
    out: set[str] = set()
    for mo in Path("/usr/share/locale").glob("*/LC_MESSAGES/xdg-desktop-portal-kde.mo"):
        try:
            with mo.open("rb") as fh:
                cat = gettext.GNUTranslations(fh)._catalog  # noqa: SLF001 - read-only lookup table
        except Exception:
            continue
        for key, val in cat.items():
            msgid = key if isinstance(key, str) else key[0]
            for s in (msgid.split("\x04")[-1], str(val)):
                s = s.strip()
                if s and len(s) <= 80 and "%" not in s and "\n" not in s:
                    out.add(s.casefold())
    return frozenset(out - _FILE_CHOOSER_DEFAULTS)


def classify_portal_window(app_id: str, title: str) -> str | None:
    """'file_dialog', 'protected', or None when the window does not belong to the KDE portal."""
    if not is_portal_app(app_id):
        return None
    t = str(title or "").strip()
    if not t:
        return "protected"
    low = t.casefold()
    if low in _FILE_CHOOSER_DEFAULTS:
        return "file_dialog"
    if low in _portal_owned_titles() or _PROTECTED_TITLE_RE.search(t) or _CREDENTIAL_TITLE_RE.search(t):
        return "protected"
    return "file_dialog"


def asks_the_user(app_id: str, title: str = "") -> bool:
    """A window that waits for a permission or a password. A password manager that is merely open does not count."""
    if classify_portal_window(app_id, title) == "protected":
        return True
    low = str(app_id or "").casefold()
    return any(p in low for p in ("polkit-kde-authentication-agent", "polkit-gnome-authentication-agent", "kwalletd", "ksecretd", "pinentry",
                                  "kscreenlocker_greet", "pkexec"))


def input_block_reason(app_id: str, title: str = "") -> str | None:
    """Why physical/semantic input to this window is refused, or None when it is allowed."""
    from ..safety_constitution import is_sensitive_or_financial_window

    kind = classify_portal_window(app_id, title)
    if kind == "protected":
        return "KDE Portal izin/yetkilendirme penceresine girdi gönderilemez; bu pencereyi yalnız kullanıcı yanıtlar."
    blob = f"{app_id or ''} {title or ''}".casefold()
    if kind != "file_dialog":
        if any(p in blob for p in _AUTH_APP_PARTS) or _CREDENTIAL_TITLE_RE.search(blob):
            return "Güvenlik/kimlik doğrulama penceresine (Polkit, KWallet, parola/sudo) girdi gönderilemez."
    sens, cat = is_sensitive_or_financial_window(str(title or ""), str(app_id or ""))
    if sens:
        return ("Ödeme/satın alma/bankacılık penceresine otonom girdi engellendi." if cat == "financial_safety"
                else "Parola yöneticisi veya kimlik doğrulama penceresine girdi engellendi.")
    return None


_SENSITIVE_NAME_RE = re.compile(
    r"(?i)(?:\.(?:kdbx?|kdb|psafe3|agilekeychain|opvault|keychain|keystore|jks|p12|pfx|pem|key|gpg|asc|ovpn|"
    r"sqlite-wal)$|^id_(?:rsa|dsa|ecdsa|ed25519)(?:\.pub)?$|^(?:cookies|login\s*data|logins\.json|key[34]\.db|"
    r"cert[89]\.db|signons\.sqlite|web\s*data|local\s*state|wallet\.dat|credentials(?:\.json)?|"
    r"\.?env(?:\..+)?|\.netrc|\.pgpass|shadow|gshadow|known_hosts|authorized_keys|token(?:s)?\.json)$|"
    r"parola|şifre|sifre|password|secret|gizli\s*anahtar|private[_ -]?key)"
)
_SENSITIVE_DIR_PARTS = frozenset({
    ".ssh", ".gnupg", ".password-store", "keyrings", ".mozilla", ".pki", "kwalletd",
    "brave-browser", "google-chrome", "chromium", "bravesoftware", ".aws", ".kube", ".docker",
})


def sensitive_upload_reason(path: str) -> str | None:
    """Refuse credential stores, keys, browser profiles and secret-named files (name/path only; never read)."""
    p = Path(str(path or ""))
    if any(part.casefold() in _SENSITIVE_DIR_PARTS for part in p.parts):
        return "Tarayıcı profili, anahtar veya kimlik deposu dizinindeki dosya seçilemez."
    if _SENSITIVE_NAME_RE.search(p.name):
        return "Parola, anahtar, çerez veya kimlik bilgisi içerebilecek dosya otomatik seçilemez."
    return None
