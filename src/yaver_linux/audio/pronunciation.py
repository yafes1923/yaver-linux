"""Extensible multilingual pronunciation normalization for Yaver TTS & Video Studio.

Separates written display text (preserved intact in chat, subtitles, and scripts)
from spoken text fed to TTS engines. Supports:
  - Per-language built-in lexicons (Turkish `tr`, English `en`, `default`)
  - Longest-match-first replacement with Turkish apostrophe/suffix preservation
    (e.g. "CachyOS'te" -> "Keşiyos'te", "Wayland'de" -> "Veylend'de")
  - User-extensible JSON dictionary at XDG config (`yaver-linux/pronunciation.json`)
    or explicit `custom_dict_path` / inline `overrides`
  - Technical units, symbols, and language-appropriate number/date reading
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any

from . import text as tr_text

# Built-in multilingual pronunciation lexicons (written -> spoken).
# Case-insensitive matching unless an entry uses explicit case-sensitive override.
BUILTIN_LEXICON: dict[str, dict[str, str]] = {
    "tr": {
        # Operating systems, desktop environments & Linux stack
        "CachyOS": "Keşiyos",
        "Arch Linux": "Arç Linuks",
        "KDE Plasma": "Ka De E Plazma",
        "KDE": "Ka De E",
        "Plasma": "Plazma",
        "Wayland": "Veylend",
        "Linux": "Linuks",
        "PipeWire": "Paypvayr",
        "WirePlumber": "Vayrplambır",
        "PulseAudio": "Palsodyo",
        "systemd": "Sistem Di",
        "Polkit": "Polkit",
        "Snapper": "Snepır",
        "Btrfs": "Biter Ef Es",
        "Pacman": "Pekmen",
        "Flatpak": "Fletpek",
        "Limine": "Limayn",
        "XDG": "İks De Ge",
        "D-Bus": "Di Bas",
        "KWin": "Ka Vin",
        "KWallet": "Ka Volıt",
        "AMDGPU": "A Em De Ci Pi Yu",
        "Mesa": "Mesa",
        "Vulkan": "Vulkan",
        # Yaver, AI & voice stack
        "Yaver Muhafız": "Yaver Muhafız",
        "Yaver Linux": "Yaver Linuks",
        "Yaver": "Yaver",
        "Muhafız": "Muhafız",
        "Guardian": "Muhafız",
        "OpenAI": "Opın Ey Ay",
        "ChatGPT": "Çet Ci Pi Ti",
        "Codex": "Kodeks",
        "Antigravity": "Antigraviti",
        "Gemini": "Ceminay",
        "Whisper": "Vispır",
        "Piper": "Paypır",
        "Pocket TTS": "Pokıt Ti Ti Es",
        "Pocket": "Pokıt",
        "Silero": "Silero",
        "PySide6": "Paysayd altı",
        "PySide": "Paysayd",
        "Python": "Paytın",
        "Qt Quick": "Kü Ti Kuik",
        "QML": "Kü Em El",
        "Playwright": "Pleyrayt",
        "Chromium": "Kromyum",
        "FFmpeg": "Ef Ef Em Peg",
        "GStreamer": "Ci Strimır",
        "SQLite": "Es Kü El Layt",
        "Markdown": "Markdavn",
        "GitHub": "Githab",
        "YouTube": "Yutub",
        "Steam": "Stim",
        "Discord": "Diskord",
        "WhatsApp": "Vatsap",
        "Brave": "Breyv",
        "Firefox": "Fayrfoks",
        "SearXNG": "Sörç İks En Ci",
        "Proton Mail": "Proton Meyl",
        "Gmail": "Ci Meyl",
        # Common hardware & software acronyms
        "NVMe": "En Vi Em İ",
        "VRAM": "Vi Rem",
        "DDR5": "Di Di Ar beş",
        "DDR4": "Di Di Ar dört",
        "CPU": "Si Pi Yu",
        "GPU": "Ci Pi Yu",
        "RAM": "Rem",
        "SSD": "Es Es Di",
        "HDD": "Eyç Di Di",
        "BIOS": "Bayos",
        "UEFI": "Yu E Ef Ay",
        "USB": "Yu Es Bi",
        "HDMI": "Eyç Di Em Ay",
        "Wi-Fi": "Vayfay",
        "WiFi": "Vayfay",
        "Bluetooth": "Blutut",
        "OAuth": "O Ot",
        "API": "Ey Pi Ay",
        "MCP": "Em Si Pi",
        "ACP": "Ey Si Pi",
        "TTS": "Ti Ti Es",
        "STT": "Es Ti Ti",
        "VAD": "Ve A De",
        "PSS": "Pi Es Es",
        "RSS": "Ar Es Es",
        "JSON": "Ceyson",
        "HTML5": "Eyç Ti Em El beş",
        "HTML": "Eyç Ti Em El",
        "CSS": "Si Es Es",
        "SVG": "Es Vi Ci",
        "URL": "Yu Ar El",
        "HTTP": "Eyç Ti Ti Pi",
        "HTTPS": "Eyç Ti Ti Pi Es",
        "SMART": "Smart",
        "PSI": "Pi Es Ay",
        "AI": "Ey Ay",
        "UI": "Yu Ay",
        "GUI": "Gu i",
        "CLI": "Si El Ay",
        "FPS": "Ef Pi Es",
        "HDR": "Eyç Di Ar",
        "VAAPI": "Ve A A Pi Ay",
        "CPU/GPU": "Si Pi Yu ve Ci Pi Yu",
    },
    "en": {
        "CachyOS": "Cashy O S",
        "PySide6": "Pie Side six",
        "NVMe": "N V M E",
        "Btrfs": "Butter F S",
        "FFmpeg": "F F mpeg",
        "SQLite": "S Q Lite",
        "PipeWire": "Pipe Wire",
        "KWin": "K Win",
        "QML": "Q M L",
        "VAAPI": "V A A P I",
        "systemd": "system D",
        "Pacman": "Pack man",
    },
    "default": {},
}

_UNIT_REPLACEMENTS_TR: tuple[tuple[str, str], ...] = (
    (r"(\d+(?:[.,]\d+)?)\s*°\s*C\b", r"\1 derece"),
    (r"(\d+(?:[.,]\d+)?)\s*°\s*F\b", r"\1 fahrenhayt"),
    (r"\b(\d+(?:[.,]\d+)?)\s*GiB\b", r"\1 cigabayt"),
    (r"\b(\d+(?:[.,]\d+)?)\s*MiB\b", r"\1 megabayt"),
    (r"\b(\d+(?:[.,]\d+)?)\s*KiB\b", r"\1 kilobayt"),
    (r"\b(\d+(?:[.,]\d+)?)\s*TB\b", r"\1 terabayt"),
    (r"\b(\d+(?:[.,]\d+)?)\s*GB\b", r"\1 cigabayt"),
    (r"\b(\d+(?:[.,]\d+)?)\s*MB\b", r"\1 megabayt"),
    (r"\b(\d+(?:[.,]\d+)?)\s*KB\b", r"\1 kilobayt"),
    (r"\b(\d+(?:[.,]\d+)?)\s*GHz\b", r"\1 cigahertz"),
    (r"\b(\d+(?:[.,]\d+)?)\s*MHz\b", r"\1 megahertz"),
    (r"\b(\d+(?:[.,]\d+)?)\s*kHz\b", r"\1 kilohertz"),
    (r"\b(\d+(?:[.,]\d+)?)\s*MT/s\b", r"\1 megatransfer"),
    (r"\b(\d+(?:[.,]\d+)?)\s*dB\b", r"\1 desibel"),
    (r"\b(\d+(?:[.,]\d+)?)\s*ms\b", r"\1 milisaniye"),
    (r"\b(\d+(?:[.,]\d+)?)\s*sn\b", r"\1 saniye"),
    (r"\b(\d+(?:[.,]\d+)?)\s*dk\b", r"\1 dakika"),
    (r"\b(\d+(?:[.,]\d+)?)\s*sa\b", r"\1 saat"),
    (r"\b(\d+(?:[.,]\d+)?)\s*fps\b", r"\1 ef pi es"),
)

_TOKEN_BOUNDARY_LEFT = r"(?<![A-Za-z0-9ÇĞİÖŞÜçğıöşü_])"
# Allow Turkish apostrophe suffixes (e.g. CachyOS'te, Wayland'de) after the matched term
_TOKEN_BOUNDARY_RIGHT = r"(?=(?:['’][A-Za-zÇĞİÖŞÜçğıöşü]+)?(?![A-Za-z0-9ÇĞİÖŞÜçğıöşü_]))"


def default_user_dictionary_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
    return base / "yaver-linux" / "pronunciation.json"


def load_pronunciation_dictionary(
    language: str = "tr",
    *,
    custom_dict_path: Path | str | None = None,
    overrides: dict[str, str] | None = None,
) -> dict[str, str]:
    """Load merged pronunciation dictionary: built-in defaults + user JSON + inline overrides."""
    lang = str(language or "tr").strip().lower().split("-")[0].split("_")[0] or "tr"
    merged: dict[str, str] = {}
    merged.update(BUILTIN_LEXICON.get("default", {}))
    merged.update(BUILTIN_LEXICON.get(lang, {}))

    dict_path = Path(custom_dict_path).expanduser() if custom_dict_path else default_user_dictionary_path()
    if dict_path.is_file():
        try:
            raw = json.loads(dict_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                # Support both flat {"CachyOS": "Keşiyos"} and language-keyed {"tr": {...}, "en": {...}}
                if any(isinstance(v, dict) for v in raw.values()):
                    for bucket in ("default", lang):
                        section = raw.get(bucket)
                        if isinstance(section, dict):
                            for k, v in section.items():
                                if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                                    merged[k.strip()] = v.strip()
                else:
                    for k, v in raw.items():
                        if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                            merged[k.strip()] = v.strip()
        except Exception:
            pass

    if isinstance(overrides, dict):
        for k, v in overrides.items():
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                merged[k.strip()] = v.strip()
    return merged


def save_user_pronunciation_entry(
    term: str,
    spoken: str,
    *,
    language: str = "tr",
    custom_dict_path: Path | str | None = None,
) -> Path:
    """Persist a custom pronunciation mapping in the user's JSON dictionary."""
    clean_term = str(term or "").strip()
    clean_spoken = str(spoken or "").strip()
    if not clean_term or not clean_spoken:
        raise ValueError("Terim ve okunuş boş olamaz.")
    lang = str(language or "tr").strip().lower().split("-")[0].split("_")[0] or "tr"
    dict_path = Path(custom_dict_path).expanduser() if custom_dict_path else default_user_dictionary_path()
    doc: dict[str, Any] = {}
    if dict_path.is_file():
        try:
            loaded = json.loads(dict_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                doc = loaded
        except Exception:
            doc = {}
    if doc and not any(isinstance(v, dict) for v in doc.values()):
        doc = {lang: doc}
    bucket = doc.get(lang)
    if not isinstance(bucket, dict):
        bucket = {}
    bucket[clean_term] = clean_spoken
    doc[lang] = bucket
    dict_path.parent.mkdir(parents=True, exist_ok=True)
    dict_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return dict_path


def apply_pronunciation_lexicon(
    text: str,
    lexicon: dict[str, str],
) -> str:
    """Replace terms using longest-match-first boundary-safe regex (preserves Turkish suffixes)."""
    if not text or not lexicon:
        return str(text or "")
    out = str(text)
    # Sort longest terms first so "KDE Plasma" matches before "KDE", "Pocket TTS" before "Pocket"
    ordered = sorted(lexicon.items(), key=lambda kv: (-len(kv[0]), kv[0]))
    for term, spoken in ordered:
        if not term or not spoken:
            continue
        pattern = _TOKEN_BOUNDARY_LEFT + re.escape(term) + _TOKEN_BOUNDARY_RIGHT
        # Short all-caps 2-letter acronyms (like "AI", "UI") match case-sensitively to avoid
        # mangling ordinary lowercase words in other languages; longer terms match case-insensitively.
        flags = 0 if (len(term) <= 2 and term.isupper()) else re.IGNORECASE
        out = re.sub(pattern, lambda _m, rep=spoken: rep, out, flags=flags)
    return out


def normalize_for_speech(
    text: str,
    *,
    language: str = "tr",
    custom_dict_path: Path | str | None = None,
    overrides: dict[str, str] | None = None,
) -> str:
    """Normalize display text into natural spoken text while leaving original display text untouched."""
    raw = " ".join(str(text or "").split()).strip()
    if not raw:
        return ""
    lang = str(language or "tr").strip().lower().split("-")[0].split("_")[0] or "tr"
    lexicon = load_pronunciation_dictionary(
        lang,
        custom_dict_path=custom_dict_path,
        overrides=overrides,
    )
    out = apply_pronunciation_lexicon(raw, lexicon)
    if lang == "tr":
        for pat, rep in _UNIT_REPLACEMENTS_TR:
            out = re.sub(pat, rep, out, flags=re.IGNORECASE)
        # Convert slash-separated concepts like "CPU/GPU" already handled, or "ses/görüntü" -> "ses ve görüntü"
        out = re.sub(r"(?<=[A-Za-zÇĞİÖŞÜçğıöşü])/(?=[A-Za-zÇĞİÖŞÜçğıöşü])", " ve ", out)
        out = tr_text.normalize(out)
    out = " ".join(out.split()).strip()
    return out
