"""The installer's last look: does Yaver's window load, do the chosen Python features really load and are their files there?
Prints what does not work; nothing when all does."""
from __future__ import annotations

import importlib
import os
from pathlib import Path
import platform
import sys

CORE = ("Yaver penceresi", ("PySide6.QtQuickControls2", "PySide6.QtWidgets", "PySide6.QtNetwork", "PySide6.QtDBus"))
FEATURES = {
    "voice": ("Ses", ("faster_whisper", "piper", "onnxruntime", "av")),
    "ocr": ("Görüntüden yazı okuma", ("rapidocr", "PIL")),
    "web": ("Web sayfası okuma", ("trafilatura",)),
    "documents": ("Belgeler", ("pypdf",)),
    "browser": ("Yerleşik tarayıcı", ("playwright",)),
    "guardian": ("Muhafız taraması", ("yara_x", "cryptography")),
}


def _problem(label: str, modules: tuple[str, ...]) -> str:
    for module in modules:
        try:
            importlib.import_module(module)
        except Exception as exc:  # any reason is a feature that will not work
            library = str(exc).partition(":")[0]
            return f"{label} ({module}: {library if '.so' in library else type(exc).__name__})"
    return ""


def broken(extras: list[str]) -> list[str]:
    """Really imports: a package that is there but cannot load its library is not a working feature."""
    return [said for name in extras if (said := _problem(*FEATURES.get(name, ("", ()))))]


def missing_files(extras: list[str], root: Path, *, full: bool) -> list[str]:
    """What is downloaded beside the packages. `full`: a normal installation, which also brings the desktop control engine."""
    from .model_assets import PIPER_TR, WHISPER_BASE, present
    out = []
    if "voice" in extras:
        out += [assets.label for assets in (PIPER_TR, WHISPER_BASE) if not present(assets, root / ".models")]
    browsers = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or root / ".playwright-browsers")
    if "browser" in extras and not any(browsers.glob("chromium-*/chrome-linux*/chrome")):
        out.append("Chromium")
    if full and platform.machine() == "x86_64" and not (root / ".tools/computer-use/current").is_file():
        out.append("Masaüstü kontrol motoru")
    return out


if __name__ == "__main__":
    chosen = [e for e in (sys.argv[1] if len(sys.argv) > 1 else "").split(",") if e]
    found = [said for said in (_problem(*CORE),) if said] + broken(chosen)
    if len(sys.argv) > 2:
        found += missing_files(chosen, Path(sys.argv[2]), full=sys.argv[3:] == ["normal"])
    print(", ".join(found))
