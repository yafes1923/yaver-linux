"""The installer's last look: do the chosen Python features really load? Prints the ones that do not; nothing when all do."""
from __future__ import annotations

import importlib
import sys

FEATURES = {
    "voice": ("Ses", ("faster_whisper", "piper", "onnxruntime", "av")),
    "ocr": ("Görüntüden yazı okuma", ("rapidocr", "PIL")),
    "web": ("Web sayfası okuma", ("trafilatura",)),
    "documents": ("Belgeler", ("pypdf",)),
    "browser": ("Yerleşik tarayıcı", ("playwright",)),
    "guardian": ("Muhafız taraması", ("yara_x", "cryptography")),
}


def broken(extras: list[str]) -> list[str]:
    """Really imports: a package that is there but cannot load its library is not a working feature."""
    out = []
    for name in extras:
        label, modules = FEATURES.get(name, ("", ()))
        for module in modules:
            try:
                importlib.import_module(module)
            except Exception as exc:  # any reason is a feature that will not work
                out.append(f"{label} ({module}: {type(exc).__name__})")
                break
    return out


if __name__ == "__main__":
    print(", ".join(broken([e for e in (sys.argv[1] if len(sys.argv) > 1 else "").split(",") if e])))
