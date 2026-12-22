"""Playwright's own installer checks no digest. kur.sh downloads into an empty folder and moves only what matches this record.

`--record DIR` (developer) writes packaging/kilit/chromium.json from a fresh download of the locked Playwright version.
`--place FROM TO` (kur.sh) checks every downloaded folder, then moves the ones TO does not have yet.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import shutil
import time
import sys

RECORD = Path(__file__).resolve().parents[1] / "packaging" / "kilit" / "chromium.json"
MARKERS = {"INSTALLATION_COMPLETE", "DEPENDENCIES_VALIDATED"}  # empty files Playwright adds itself
NOT_RECORDED = 3


def digest(folder: Path) -> str:
    total = hashlib.sha256()
    for path in sorted(folder.rglob("*"), key=lambda p: p.relative_to(folder).as_posix()):
        name = path.relative_to(folder).as_posix()
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise SystemExit(f"Beklenmeyen dosya türü: {folder.name}/{name}")
        if path.is_dir() or (name in MARKERS and not path.stat().st_size):
            continue
        with path.open("rb") as stream:
            total.update(f"{name}\0{int(bool(path.stat().st_mode & 0o100))}\0{hashlib.file_digest(stream, 'sha256').hexdigest()}\n".encode())
    return total.hexdigest()


def folders(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))


def place(source: Path, target: Path, *, record: Path = RECORD, machine: str = platform.machine()) -> int:
    known = json.loads(record.read_text(encoding="utf-8")).get(machine, {})
    found = folders(source)
    if not found:
        raise SystemExit("İndirilen tarayıcı bulunamadı.")
    unknown = [f.name for f in found if f.name not in known]
    for folder in found:
        if folder.name in known and digest(folder) != known[folder.name]:
            raise SystemExit(f"{folder.name} kayıtlı SHA-256 özetiyle eşleşmiyor; kurulmadı.")
    target.mkdir(parents=True, exist_ok=True)
    for folder in [*found, *(source / ".links").glob("*")]:
        to = target / folder.relative_to(source)
        if folder.name in known and to.is_dir() and digest(to) != known[folder.name]:  # half a download, or changed since
            to.rename(to.with_name(f".{to.name}.eski-{time.time_ns()}"))
        if not to.exists():
            to.parent.mkdir(exist_ok=True)
            shutil.move(folder, to)
    if unknown:
        print("Özeti kayıtlı olmayan sürüm: " + ", ".join(unknown), file=sys.stderr)
        return NOT_RECORDED
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", type=Path)
    ap.add_argument("--place", type=Path, nargs=2, metavar=("FROM", "TO"))
    args = ap.parse_args()
    if args.record:
        saved = json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.is_file() else {}
        from locked_requirements import LOCK_DIR, parse_lock
        pins = parse_lock((LOCK_DIR / "browser.txt").read_text(encoding="utf-8"))
        saved["playwright"] = next(v for k, (v, _b) in pins.items() if k.startswith("playwright|"))
        saved[platform.machine()] = {f.name: digest(f) for f in folders(args.record)}
        RECORD.write_text(json.dumps(saved, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return 0
    if not args.place:
        ap.error("--record veya --place gerekli")
    return place(*args.place)


if __name__ == "__main__":
    raise SystemExit(main())
