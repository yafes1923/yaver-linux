"""Download the Turkish Piper voice into <project>/.models with pinned SHA-256 (no overwrite of a valid copy)."""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/tr/tr_TR/dfki/medium/"
FILES = {
    "tr_TR-dfki-medium.onnx": "2844717f524ab965d3fe86e60562cbb601d3e456836efcc2196cc3a14112a8fb",
    "tr_TR-dfki-medium.onnx.json": "13ebd7810f1b61b5027583cf3131a0a233b6ea81c38f2200ebc4ff41c3cca039",
}


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(models_dir: Path) -> bool:
    models_dir.mkdir(parents=True, exist_ok=True)
    for name, want in FILES.items():
        dest = models_dir / name
        if dest.is_file() and _sha(dest) == want:
            continue
        tmp = dest.with_suffix(dest.suffix + ".part")
        with urllib.request.urlopen(BASE + name, timeout=60) as resp, open(tmp, "wb") as out:
            while chunk := resp.read(1 << 20):
                out.write(chunk)
        if _sha(tmp) != want:
            tmp.unlink(missing_ok=True)
            print(f"Özet uyuşmadı: {name}", file=sys.stderr)
            return False
        tmp.replace(dest)
    return True


if __name__ == "__main__":
    sys.exit(0 if fetch(Path(__file__).resolve().parents[1] / ".models") else 1)
