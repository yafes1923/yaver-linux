"""Prepare the speech files of a normal installation in <project>/.models: the Turkish Piper voice and Whisper base.

Digests are pinned in yaver_linux/model_assets.py; valid copies are not downloaded again."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from yaver_linux.model_assets import PIPER_TR, WHISPER_BASE, fetch as fetch_assets  # noqa: E402

FILES = {**PIPER_TR.files, **WHISPER_BASE.files}


def fetch(models_dir: Path) -> bool:
    """Both sets are tried: a voice that works is worth having while the other download fails."""
    ok = True
    for assets in (PIPER_TR, WHISPER_BASE):
        try:
            fetch_assets(assets, models_dir)
            print(f"  · {assets.label}: hazır")
        except (OSError, ValueError) as exc:
            print(f"  · {assets.label}: indirilemedi ({exc})", file=sys.stderr)
            ok = False
    return ok


if __name__ == "__main__":
    sys.exit(0 if fetch(ROOT / ".models") else 1)
