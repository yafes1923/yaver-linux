"""Centralized XDG user-directory resolver for localized Linux desktops (KDE Plasma / CachyOS).

Never assumes English directory names like ~/Desktop or ~/Downloads.
Reads $XDG_CONFIG_HOME/user-dirs.dirs directly (fast, zero subprocess overhead), falls back
to /usr/bin/xdg-user-dir when needed, and maps Turkish & English natural-language location
references to the real resolved user directories.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
import subprocess
import unicodedata

XDG_KEYS = (
    "DESKTOP",
    "DOWNLOAD",
    "DOCUMENTS",
    "PICTURES",
    "VIDEOS",
    "MUSIC",
    "TEMPLATES",
    "PUBLICSHARE",
    "PROJECTS",
)

_FALLBACK_NAMES: dict[str, tuple[str, ...]] = {
    "DESKTOP": ("Masaüstü", "Desktop"),
    "DOWNLOAD": ("İndirilenler", "Downloads"),
    "DOCUMENTS": ("Belgeler", "Documents"),
    "PICTURES": ("Resimler", "Pictures"),
    "VIDEOS": ("Videolar", "Videos"),
    "MUSIC": ("Müzik", "Music"),
    "TEMPLATES": ("Şablonlar", "Templates"),
    "PUBLICSHARE": ("Genel", "Public"),
    "PROJECTS": ("Projeler", "Projects"),
}

# Maps normalized Turkish & English root stems (including common locative/dative/possessive forms) -> XDG key
_STEM_TO_XDG: dict[str, str] = {
    # Desktop
    "masaustu": "DESKTOP",
    "masaustunde": "DESKTOP",
    "masaustune": "DESKTOP",
    "masaustundeki": "DESKTOP",
    "masaustum": "DESKTOP",
    "masaustumde": "DESKTOP",
    "masaustume": "DESKTOP",
    "masaustumdeki": "DESKTOP",
    "desktop": "DESKTOP",
    # Downloads
    "indirilenler": "DOWNLOAD",
    "indirilenlerde": "DOWNLOAD",
    "indirilenlere": "DOWNLOAD",
    "indirilenlerdeki": "DOWNLOAD",
    "indirilenlerim": "DOWNLOAD",
    "indirilenlerimde": "DOWNLOAD",
    "indirilenlerime": "DOWNLOAD",
    "indirilenlerimdeki": "DOWNLOAD",
    "downloads": "DOWNLOAD",
    "download": "DOWNLOAD",
    # Documents
    "belgeler": "DOCUMENTS",
    "belgelerde": "DOCUMENTS",
    "belgelere": "DOCUMENTS",
    "belgelerdeki": "DOCUMENTS",
    "belgelerim": "DOCUMENTS",
    "belgelerimde": "DOCUMENTS",
    "belgelerime": "DOCUMENTS",
    "belgelerimdeki": "DOCUMENTS",
    "documents": "DOCUMENTS",
    # Pictures
    "resimler": "PICTURES",
    "resimlerde": "PICTURES",
    "resimlere": "PICTURES",
    "resimlerdeki": "PICTURES",
    "resimlerim": "PICTURES",
    "resimlerimde": "PICTURES",
    "resimlerime": "PICTURES",
    "gorseller": "PICTURES",
    "fotograflar": "PICTURES",
    "pictures": "PICTURES",
    # Videos
    "videolar": "VIDEOS",
    "videolarda": "VIDEOS",
    "videolara": "VIDEOS",
    "videolardaki": "VIDEOS",
    "videolarim": "VIDEOS",
    "videolarimda": "VIDEOS",
    "videolarima": "VIDEOS",
    "videos": "VIDEOS",
    # Music
    "muzik": "MUSIC",
    "muzikler": "MUSIC",
    "muziklerde": "MUSIC",
    "muziklere": "MUSIC",
    "muziklerim": "MUSIC",
    "muziklerimde": "MUSIC",
    "muziklerime": "MUSIC",
    "music": "MUSIC",
    # Projects
    "projeler": "PROJECTS",
    "projelerde": "PROJECTS",
    "projelere": "PROJECTS",
    "projelerdeki": "PROJECTS",
    "projelerim": "PROJECTS",
    "projelerimde": "PROJECTS",
    "projelerime": "PROJECTS",
    "projects": "PROJECTS",
    # Home
    "ev": "HOME",
    "ev dizini": "HOME",
    "ev dizinim": "HOME",
    "ev dizininde": "HOME",
    "ev dizinimde": "HOME",
    "ev dizinine": "HOME",
    "ev dizinime": "HOME",
    "ana dizin": "HOME",
    "home": "HOME",
}

_USER_DIRS_LINE_RE = re.compile(r'^\s*XDG_([A-Z0-9_]+)_DIR\s*=\s*(.+?)\s*$')


def fold_location_token(text: str) -> str:
    """Fold Turkish characters into ASCII-clean lowercase token for reliable XDG alias matching."""
    cleaned = unicodedata.normalize("NFKC", str(text or "")).strip().strip("\"'.,!?")
    cleaned = cleaned.replace("İ", "i").replace("I", "ı").casefold()
    trans = str.maketrans({
        "ı": "i",
        "ğ": "g",
        "ü": "u",
        "ş": "s",
        "ö": "o",
        "ç": "c",
        "’": "'",
    })
    folded = cleaned.translate(trans).replace("i\u0307", "i")
    folded = re.sub(r"\s+(?:klasoru|klasorunun|klasorunde|klasorune|klasorundeki|dizini|dizininde|dizinine)$", "", folded)
    folded = re.sub(r"'(?:de|da|te|ta|e|a|ye|ya|deki|daki|den|dan|in|un|nin|nun)$", "", folded)
    return " ".join(folded.split())


def parse_xdg_user_dirs_file(
    config_file: Path | None = None,
    *,
    home: Path | None = None,
) -> dict[str, Path]:
    """Parse ~/.config/user-dirs.dirs into {KEY: resolved Path}."""
    real_home = (home or Path.home()).resolve()
    if config_file is None:
        cfg_root = Path(os.environ.get("XDG_CONFIG_HOME") or (real_home / ".config"))
        config_file = cfg_root / "user-dirs.dirs"
    result: dict[str, Path] = {}
    if not config_file.is_file():
        return result
    try:
        raw = config_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return result
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = _USER_DIRS_LINE_RE.match(stripped)
        if not m:
            continue
        key = m.group(1).strip()
        val_raw = m.group(2).strip()
        try:
            parts = shlex.split(val_raw, posix=True)
            val = parts[0] if parts else val_raw.strip("\"'")
        except ValueError:
            val = val_raw.strip("\"'")
        if val.startswith("$HOME/"):
            resolved = (real_home / val[len("$HOME/"):]).resolve(strict=False)
        elif val == "$HOME":
            resolved = real_home
        elif val.startswith("${HOME}/"):
            resolved = (real_home / val[len("${HOME}/"):]).resolve(strict=False)
        else:
            p = Path(val).expanduser()
            resolved = p.resolve(strict=False) if p.is_absolute() else (real_home / p).resolve(strict=False)
        result[key] = resolved
    return result


def resolve_xdg_dir(
    key: str,
    *,
    base_root: Path | None = None,
    config_file: Path | None = None,
) -> Path:
    """Resolve an XDG user directory key (DESKTOP, DOWNLOAD, DOCUMENTS, ...) reliably.

    - When operating on the real user's home (base_root is None or == Path.home()),
      authoritatively reads ~/.config/user-dirs.dirs (and falls back to /usr/bin/xdg-user-dir
      before checking existing localized directories).
    - When operating inside an isolated temporary workspace root (base_root != Path.home()),
      maps the XDG directory's real basename (e.g. 'Masaüstü', 'İndirilenler') inside base_root
      so isolated tests mirror the user's real localized desktop layout.
    """
    real_home = Path.home().resolve()
    boundary = (base_root or real_home).resolve()
    upper = key.strip().upper()
    if upper == "HOME":
        return boundary

    user_dirs = parse_xdg_user_dirs_file(config_file=config_file, home=real_home)

    # Real user home resolution
    if boundary == real_home:
        if upper in user_dirs:
            return user_dirs[upper]
        xdg_bin = Path("/usr/bin/xdg-user-dir")
        if xdg_bin.is_file() and upper in ("DESKTOP", "DOWNLOAD", "DOCUMENTS", "PICTURES", "VIDEOS", "MUSIC", "TEMPLATES", "PUBLICSHARE"):
            try:
                proc = subprocess.run(
                    [str(xdg_bin), upper],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                    check=False,
                )
                out = (proc.stdout or "").strip()
                if proc.returncode == 0 and out and Path(out).is_absolute():
                    cand_xdg = Path(out).resolve(strict=False)
                    if cand_xdg.is_relative_to(boundary):
                        return cand_xdg
            except (OSError, subprocess.SubprocessError):
                pass
        for name in _FALLBACK_NAMES.get(upper, ()):
            cand = boundary / name
            if cand.is_dir():
                return cand.resolve()
        # Last resort if none exist yet
        first = (_FALLBACK_NAMES.get(upper) or (upper.title(),))[0]
        return (boundary / first).resolve(strict=False)

    # Isolated temporary workspace root: prefer existing folder inside boundary, else mirror real XDG basename
    candidates: list[str] = []
    if upper in user_dirs:
        try:
            rel = user_dirs[upper].relative_to(real_home)
            if rel.parts:
                candidates.append(rel.parts[0])
        except ValueError:
            pass
    for fb in _FALLBACK_NAMES.get(upper, ()):
        if fb not in candidates:
            candidates.append(fb)
    for name in candidates:
        if (boundary / name).is_dir():
            return (boundary / name).resolve()
    chosen = candidates[0] if candidates else upper.title()
    return (boundary / chosen).resolve(strict=False)


def match_xdg_key(label: str) -> str | None:
    """Return XDG key ('DESKTOP', 'DOWNLOAD', 'DOCUMENTS', ..., 'HOME') for a Turkish/English location phrase."""
    folded = fold_location_token(label)
    if not folded:
        return None
    if folded in _STEM_TO_XDG:
        return _STEM_TO_XDG[folded]
    # Check prefix phrases like "masaüstümdeki" or "belgelerim"
    for stem, key in _STEM_TO_XDG.items():
        if folded == stem:
            return key
    return None


def resolve_location_phrase(
    label: str,
    *,
    base_root: Path | None = None,
    config_file: Path | None = None,
) -> tuple[str | None, Path | None]:
    """Resolve a natural-language location phrase like 'masaüstünde', 'indirilenlere', 'belgelerime'."""
    key = match_xdg_key(label)
    if key is None:
        return None, None
    return key, resolve_xdg_dir(key, base_root=base_root, config_file=config_file)


def all_xdg_directories(*, base_root: Path | None = None, config_file: Path | None = None) -> dict[str, Path]:
    """Return all resolved XDG directories for diagnostics and discovery."""
    return {
        k: resolve_xdg_dir(k, base_root=base_root, config_file=config_file)
        for k in ("HOME",) + XDG_KEYS
    }
