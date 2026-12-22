"""The names of the programs on this computer, as the menu shows them. No program is known to the engine by heart."""
from __future__ import annotations

import os
from pathlib import Path
import re

from .world import fold

# Names that are also everyday words: they mean the program only with a case ending behind an apostrophe.
_EVERYDAY = frozenset({"ara", "saat", "harita", "takvim", "notlar", "dosyalar", "sistem", "yardım", "bilgi", "rapor", "haber", "haberler",
                       "resim", "müzik", "video", "kamera", "belge", "tablo", "sunum", "code", "about", "help", "files", "calls", "python"})
_KEPT: dict = {"stamp": None, "names": ()}


def _folders() -> list[Path]:
    home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    dirs = [home, *(os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":"),
            f"{home}/flatpak/exports/share", "/var/lib/flatpak/exports/share"]
    return [Path(d) / "applications" for d in dict.fromkeys(d for d in dirs if d)]


def _names_in(text: str) -> set[str]:
    head = text.split("[Desktop Entry]", 1)[-1].split("\n[", 1)[0]
    keys = dict(line.split("=", 1) for line in head.splitlines() if "=" in line and not line.startswith("#"))
    if keys.get("NoDisplay", "").strip() == "true" or keys.get("Hidden", "").strip() == "true" or keys.get("Type", "Application").strip() != "Application":
        return set()
    return {fold(keys[k].strip()) for k in ("Name", "Name[tr]") if keys.get(k, "").strip()}


def names() -> tuple[str, ...]:
    """Longest first. Read again only when a program was installed or removed."""
    folders = [d for d in _folders() if d.is_dir()]
    stamp = tuple((str(d), d.stat().st_mtime_ns) for d in folders)
    if stamp != _KEPT["stamp"]:
        found: set[str] = set()
        for folder in folders:
            for entry in folder.rglob("*.desktop"):
                try:
                    found |= _names_in(entry.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
        # "ONLYOFFICE Masaüstü Düzenleyicileri" is called ONLYOFFICE.
        found |= {first for name in found if len(first := name.split()[0]) >= 6 and first not in _EVERYDAY and len(name.split()) > 1
                  and not any(other != name and other.split()[0] == first for other in found)}
        _KEPT.update(stamp=stamp, names=tuple(sorted((n for n in found if len(n) >= 3), key=len, reverse=True)))
    return _KEPT["names"]


def named_in(request: str) -> str:
    """The program the request wants to be worked in: "KWrite'ta …", "KWrite'ı …", "kwrite aç"; "" without one."""
    words = fold(str(request or "").replace("’", "'"))
    for name in names():
        if m := re.search(rf"(?<![\w.]){re.escape(name)}(?:'\w{{1,6}}|(?P<bare>\s+(?:program\w*\s+|uygulama\w*\s+)?(?:aç|ac|başlat|baslat|kapat)(?![ıi]l)))", words):
            if not m["bare"] or name not in _EVERYDAY:
                return name
    return ""
