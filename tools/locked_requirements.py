"""Hash-locked Python dependencies for kur.sh.

`--compile` (developer) rebuilds packaging/kilit/*.txt from the official PyPI index with uv.
`--extras a,b --output FILE` (kur.sh) writes the locked lines the target environment still needs; installing that file
with `--require-hashes --no-deps` can only ever fetch the exact archives recorded here.
"""
from __future__ import annotations

import argparse
import importlib.metadata
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LOCK_DIR = ROOT / "packaging" / "kilit"
EXTRAS = ("voice", "browser", "ocr", "web", "guardian", "documents", "chirp3")
# Its Chromium revision must match; playwright_updates.py moves the two together.
KEEP_INSTALLED = frozenset({"playwright"})
_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_lock(text: str) -> dict[str, tuple[str, str]]:
    """name -> (version, full requirement block). Every block must be pinned and carry a sha256."""
    out: dict[str, tuple[str, str]] = {}
    for block in re.split(r"\n(?=\S)", text.strip()):
        if not block.strip() or block.startswith("#"):
            continue
        m = _PIN.match(block)
        if not m or not re.search(r"--hash=sha256:[0-9a-f]{64}\b", block):
            raise SystemExit(f"Kilit satırı sabit sürüm ve sha256 içermiyor: {block.splitlines()[0][:80]}")
        # A universal lock may pin one name twice with different environment markers.
        key = norm(m.group(1)) + "|" + block.splitlines()[0].partition(";")[2].rstrip("\\ ").strip()
        out[key] = (m.group(2), block.rstrip())
    return out


def _release(version: str) -> tuple[int, ...]:
    m = re.match(r"\d+(?:\.\d+)*", version)
    return tuple(int(p) for p in m.group(0).split(".")) if m else ()


def _place(version: str) -> tuple[tuple[int, ...], int]:
    """Where it stands: a pre-release comes before its own number, a post-release after it."""
    rest = version.partition("+")[0][len(".".join(map(str, _release(version)))):]
    return _release(version), 1 if "post" in rest else -1 if re.search(r"dev|a|b|rc", rest) else 0


def _installed(name: str, prefix: Path) -> str:
    """Version inside this environment only; distribution packages seen through --system-site-packages do not count."""
    try:
        dist = importlib.metadata.distribution(name)
        where = Path(str(dist.locate_file(""))).resolve()
        return dist.version if where.is_relative_to(prefix) else ""
    except importlib.metadata.PackageNotFoundError:
        return ""


def select(extras: list[str], *, lock_dir: Path = LOCK_DIR, installed=None) -> list[str]:
    prefix = Path(sys.prefix).resolve()
    look = installed or (lambda name: _installed(name, prefix))
    merged: dict[str, tuple[str, str]] = {}
    for name in ("cekirdek", *extras):
        if name != "cekirdek" and name not in EXTRAS:
            raise SystemExit(f"Kilidi olmayan özellik: {name}")
        merged.update(parse_lock((lock_dir / f"{name}.txt").read_text(encoding="utf-8")))
    lines = []
    for key, (version, block) in sorted(merged.items()):
        name = key.partition("|")[0]
        have = look(name)
        if have and (name in KEEP_INSTALLED or _place(have) >= _place(version)):
            continue  # same, or already moved forward by the verified in-app component updater
        lines.append(block)
    return lines


def rollback(freeze: str, lock_dirs: list[Path], *, installed=None) -> tuple[list[str], list[str]]:
    """Lines that put the frozen versions back, and the packages left alone because no recorded sha256 covers that version."""
    prefix = Path(sys.prefix).resolve()
    look = installed or (lambda name: _installed(name, prefix))
    known: dict[tuple[str, str], list[str]] = {}
    for folder in lock_dirs:
        found: dict[tuple[str, str], dict[str, str]] = {}
        for file in sorted(folder.glob("*.txt")) if folder.is_dir() else ():
            if file.name != "pocket.txt":  # its own environment
                for key, (version, block) in parse_lock(file.read_text(encoding="utf-8")).items():
                    found.setdefault((key.partition("|")[0], version), {})[key] = block
        for pin, blocks in found.items():
            known.setdefault(pin, list(blocks.values()))
    lines, unknown = [], []
    for row in freeze.splitlines():
        m = _PIN.match(row.strip())
        if not m or look(norm(m.group(1))) == m.group(2):
            continue
        blocks = known.get((norm(m.group(1)), m.group(2)))
        lines.extend(blocks or ())
        if not blocks:
            unknown.append(f"{m.group(1)}=={m.group(2)}")
    return lines, unknown


def compile_locks() -> None:
    base = ["uv", "pip", "compile", "--quiet", "--universal", "--python-version", "3.12", "--generate-hashes",
            "--only-binary", ":all:", "--no-annotate", "--no-header", "--no-config", "--default-index", "https://pypi.org/simple"]
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        build = Path(tmp) / "build.in"
        build.write_text("setuptools>=77\n", encoding="utf-8")
        full = Path(tmp) / "hepsi.txt"
        everything = [a for e in EXTRAS for a in ("--extra", e)]
        subprocess.run([*base, str(ROOT / "pyproject.toml"), str(build), *everything, "-o", str(full)], check=True)
        pins = Path(tmp) / "pins.txt"
        pins.write_text("\n".join(b.splitlines()[0].rstrip("\\ ") for _v, b in parse_lock(full.read_text()).values()) + "\n")
        for name in ("cekirdek", *EXTRAS):
            extra = [] if name == "cekirdek" else ["--extra", name]
            subprocess.run([*base, "-c", str(pins), str(ROOT / "pyproject.toml"), str(build), *extra,
                            "-o", str(LOCK_DIR / f"{name}.txt")], check=True)
        pocket = Path(tmp) / "pocket.in"
        pocket.write_text("pocket-tts-turkish\n", encoding="utf-8")
        subprocess.run([*base, str(pocket), "-o", str(LOCK_DIR / "pocket.txt")], check=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--compile", action="store_true")
    ap.add_argument("--extras", default="")
    ap.add_argument("--output", type=Path)
    ap.add_argument("--rollback", type=Path, help="pip freeze of the version to return to")
    ap.add_argument("--locks", type=Path, action="append", default=[], help="lock folders, the older one first")
    args = ap.parse_args()
    if args.compile:
        compile_locks()
        return 0
    if not args.output:
        ap.error("--output gerekli")
    if args.rollback:
        lines, unknown = rollback(args.rollback.read_text(encoding="utf-8"), [*args.locks, LOCK_DIR])
        args.output.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        print(len(lines), *unknown)
        return 0
    lines = select([e.strip() for e in args.extras.split(",") if e.strip()])
    args.output.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    print(len(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
