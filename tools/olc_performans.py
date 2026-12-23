"""Yaver'in açılış, sayfa, bellek ve boşta işlemci ölçümü. Ayrı ve boş bir profil kullanır; ağa bağlanmaz.

    .venv/bin/python tools/olc_performans.py --json once.json          # bir buçuk dakika; --acilis ile yarım dakika
    .venv/bin/python tools/olc_performans.py --json sonra.json --karsilastir once.json
    .venv/bin/python tools/olc_performans.py --pencere          # gerçek KDE penceresi, kare aralıkları

Koşular sırayla yapılır. İlk koşu yalnız önbellekleri doldurur ve sayılmaz; sonuç diğerlerinin ortancasıdır.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def _pss() -> int:
    with open("/proc/self/smaps_rollup", encoding="ascii") as fh:
        return next(int(line.split()[1]) for line in fh if line.startswith("Pss:")) // 1024


def one_run(profile: Path, idle_s: float, only_start: bool = False) -> dict[str, float]:
    out: dict[str, float] = {}
    start = time.perf_counter()

    def lap(name: str) -> None:
        nonlocal start
        out[name] = round(time.perf_counter() - start, 3)
        start = time.perf_counter()

    from PySide6.QtCore import QEventLoop, QTimer, QUrl
    from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterType
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtWidgets import QApplication
    import yaver_linux
    from yaver_linux.controller import Controller
    from yaver_linux.setup_wizard import SetupWizardBridge
    from yaver_linux.ui.holographic_face import BUNDLED_FACE_ANCHORS, HolographicFaceItem, bundled_face_source_url
    lap("içe aktarma sn")
    QQuickStyle.setStyle("Basic")
    app = QApplication(["yaver-olcum"])
    start = time.perf_counter()
    backend = Controller(profile, auto_connect=False, memory_directory=profile / "personal", background_launch=False,
                         alternate_profile=profile, startup_greeting_allowed=False, automatic_startup=False)
    lap("denetleyici sn")
    qmlRegisterType(HolographicFaceItem, "YaverUi", 1, 0, "HolographicFace")
    engine = QQmlApplicationEngine()
    engine.addImageProvider("screen-preview", backend.visionImages)
    engine.addImageProvider("attachment-preview", backend.attachmentImages)
    wizard = SetupWizardBridge(backend.preferences, fresh_profile=False, isolated_profile=True, parent=backend)
    for name, value in {"backend": backend, "learning": backend.learning, "yaverFaceReference": "", "setupWizard": wizard,
                        "yaverFaceDefaultSource": bundled_face_source_url(), "yaverFaceAnchors": list(BUNDLED_FACE_ANCHORS)}.items():
        engine.rootContext().setContextProperty(name, value)
    engine.setInitialProperties({"backgroundLaunch": False})
    engine.load(QUrl.fromLocalFile(str(Path(yaver_linux.__file__).parent / "ui/Main.qml")))
    window = engine.rootObjects()[0]
    backend.attachWindow(window)
    app.processEvents()
    lap("ana pencere sn")
    out["açılış toplam sn"] = round(sum(out.values()), 3)

    def rest(seconds: float) -> None:
        loop = QEventLoop()
        QTimer.singleShot(int(seconds * 1000), loop.quit)
        loop.exec()

    rest(1.5)
    out["açılıştan sonra PSS MB"] = _pss()
    if only_start:
        return out
    keys = window.property("pageKeys")
    keys = keys.toVariant() if hasattr(keys, "toVariant") else keys
    for idle_page in ("overview", "yaver"):  # before the other pages: what an ordinary day looks like
        window.setProperty("page", keys.index(idle_page))
        rest(2)
        frames: list[float] = []
        seen = lambda: frames.append(time.perf_counter())
        window.frameSwapped.connect(seen)
        cpu, wall = time.process_time(), time.perf_counter()
        rest(idle_s)
        out[f"{idle_page} boşta işlemci %"] = round(100 * (time.process_time() - cpu) / (time.perf_counter() - wall), 1)
        window.frameSwapped.disconnect(seen)
        gaps = sorted(1000 * (b - a) for a, b in zip(frames, frames[1:]))
        out[f"{idle_page} kare/sn"] = round(len(frames) / idle_s, 1)
        if len(gaps) > 20:
            out[f"{idle_page} kare aralığı %95 ms"] = round(gaps[int(len(gaps) * .95)], 1)
    for key in keys:
        if key in ("overview", "yaver"):
            continue
        began = time.perf_counter()
        window.setProperty("page", keys.index(key))
        app.processEvents()
        out[f"sayfa {key} sn"] = round(time.perf_counter() - began, 3)
        rest(.4)
    window.setProperty("page", 0)
    rest(1.5)
    out["bütün sayfalardan sonra PSS MB"] = _pss()
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tekrar", type=int, default=3)
    parser.add_argument("--bosta", type=float, default=4, help="boşta ölçüm süresi (sn)")
    parser.add_argument("--pencere", action="store_true", help="gerçek pencere açar; ekran kartı ve kare hızı ölçülür")
    parser.add_argument("--acilis", action="store_true", help="yalnız açılışı ölçer (yaklaşık yarım dakika)")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--karsilastir", type=Path)
    parser.add_argument("--kosu", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.kosu:
        print("OLCUM " + json.dumps(one_run(args.kosu, args.bosta, args.acilis)), flush=True)
        os._exit(0)  # the helpers of a measured window need no orderly end
    runs = []
    with tempfile.TemporaryDirectory(prefix="yaver-olcum-") as folder:
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "MALLOC_ARENA_MAX": "2", "YAVER_NO_DESKTOP_SIDE_EFFECTS": "1",
               **{f"XDG_{n}_HOME": f"{folder}/{n.lower()}" for n in ("STATE", "DATA", "CONFIG", "CACHE")}}
        env.pop("PYTHONDONTWRITEBYTECODE", None)  # without it changed files would be compiled again in every run
        if not args.pencere:
            env.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
        for number in range(args.tekrar + 1):
            done = subprocess.run([sys.executable, __file__, "--kosu", f"{folder}/profil", "--bosta", str(args.bosta)]
                                  + (["--acilis"] if args.acilis or not number else []),
                                  env=env, capture_output=True, text=True, timeout=180)
            line = next((x for x in done.stdout.splitlines() if x.startswith("OLCUM ")), "")
            if not line:
                print(done.stderr[-2000:], file=sys.stderr)
                return 1
            if number:
                runs.append(json.loads(line[6:]))
    names = list(runs[0])
    result = {n: {"ortanca": statistics.median(v), "en az": min(v), "en çok": max(v)}
              for n in names if (v := [r[n] for r in runs if n in r])}
    before = json.loads(args.karsilastir.read_text())["ölçümler"] if args.karsilastir else {}
    for name, row in result.items():
        old = before.get(name)
        # A difference counts only when the two ranges do not touch.
        apart = old and (row["en çok"] < old["en az"] or row["en az"] > old["en çok"])
        print(f"{name:34} {row['ortanca']:8g}  ({row['en az']:g}–{row['en çok']:g})"
              + (f"   önce {old['ortanca']:g}{'  *' if apart else ''}" if old else ""))
    if args.json:
        commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
        args.json.write_text(json.dumps({"commit": commit, "pencere": args.pencere, "tekrar": args.tekrar, "ölçümler": result},
                                        ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
