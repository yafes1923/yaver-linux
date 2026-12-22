"""The speech files a normal installation needs, with their published SHA-256. Standard library only: the installer runs this
before anything else is known to work.

A file that already has the right digest is never downloaded again, and an unverified file never gets its final name."""
from __future__ import annotations

import hashlib
import os
import urllib.request
from pathlib import Path
from typing import Callable, NamedTuple


class AssetSet(NamedTuple):
    label: str
    base: str
    folder: str  # below the models directory
    files: dict[str, str]


PIPER_TR = AssetSet(
    "Türkçe Piper sesi", "https://huggingface.co/rhasspy/piper-voices/resolve/375a0fe641dea077c2a47b4e9a056d6da521eed3/tr/tr_TR/dfki/medium/", "", {
        "tr_TR-dfki-medium.onnx": "2844717f524ab965d3fe86e60562cbb601d3e456836efcc2196cc3a14112a8fb",
        "tr_TR-dfki-medium.onnx.json": "13ebd7810f1b61b5027583cf3131a0a233b6ea81c38f2200ebc4ff41c3cca039",
    })
# Systran/faster-whisper-base, MIT. The digest of model.bin is the one Hugging Face publishes for this revision (2026-12-22).
WHISPER_BASE = AssetSet(
    "Whisper konuşma tanıma modeli",
    "https://huggingface.co/Systran/faster-whisper-base/resolve/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66/", "faster-whisper-base", {
        "config.json": "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a",
        "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
        "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
        "model.bin": "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
    })


class Cancelled(Exception):
    pass


def sha256(path: Path) -> str:
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def paths(assets: AssetSet, models_dir: Path) -> list[Path]:
    return [Path(models_dir) / assets.folder / name for name in assets.files]


def present(assets: AssetSet, models_dir: Path) -> bool:
    """Quick look for the user interface; digests are checked when the files are installed."""
    try:
        return all(p.is_file() and p.stat().st_size > 0 for p in paths(assets, models_dir))
    except OSError:
        return False


def fetch(assets: AssetSet, models_dir: Path, *, progress: Callable[[float, str], None] = lambda share, text: None,
          cancelled: Callable[[], bool] = lambda: False, temporary: Callable[[Path], None] = lambda path: None,
          opener=urllib.request.urlopen) -> None:
    """Install every missing or damaged file. Raises Cancelled, ValueError (digest) or OSError (network, disk)."""
    folder = Path(models_dir) / assets.folder
    folder.mkdir(parents=True, exist_ok=True)
    count = len(assets.files)
    for index, (name, want) in enumerate(assets.files.items()):
        dest = folder / name
        if dest.is_file() and sha256(dest) == want:
            progress((index + 1) / count, f"Doğrulandı: {name}")
            continue
        if cancelled():
            raise Cancelled
        part = dest.with_name(dest.name + ".part")
        temporary(part)
        try:
            request = urllib.request.Request(assets.base + name, headers={"User-Agent": "YaverLinux-Setup/1.0"})
            with opener(request, timeout=60) as response, open(part, "wb") as out:
                total, done = int(response.headers.get("Content-Length") or 0), 0
                while chunk := response.read(1 << 18):
                    if cancelled():
                        raise Cancelled
                    out.write(chunk)
                    done += len(chunk)
                    if total:
                        progress((index + min(1.0, done / total)) / count, f"İndiriliyor: {name} (%{int(done / total * 100)})")
            if sha256(part) != want:
                raise ValueError(f"SHA-256 özet doğrulaması uyuşmadı: {name}.")
            os.chmod(part, 0o644)
            os.replace(part, dest)
        finally:
            part.unlink(missing_ok=True)
