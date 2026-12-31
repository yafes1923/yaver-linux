"""Yaver'in açılış, sayfa, bellek, bileşen ve boşta işlemci ölçümü. Ayrı ve boş bir profil kullanır; ağa bağlanmaz.

    .venv/bin/python tools/olc_performans.py --json once.json          # bir buçuk dakika; --acilis ile yarım dakika
    .venv/bin/python tools/olc_performans.py --mikro --json mikro.json  # hızlı bileşen mikro ölçümleri (~3 sn)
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


def _rss_mib() -> float:
    with open("/proc/self/status", encoding="ascii") as fh:
        for line in fh:
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 2)
    return 0.0


def _micro_import_probe(env: dict[str, str]) -> dict[str, float]:
    code = (
        "import json, sys, time; "
        "t0 = time.perf_counter(); import yaver_linux.app; t1 = time.perf_counter(); "
        "import yaver_linux.ui.holographic_face; t2 = time.perf_counter(); "
        "import yaver_linux.learning.bundled_skills; t3 = time.perf_counter(); "
        "import yaver_linux.agent.ocr; t4 = time.perf_counter(); "
        "rss = 0.0\n"
        "with open('/proc/self/status', encoding='ascii') as fh:\n"
        "    for ln in fh:\n"
        "        if ln.startswith('VmRSS:'): rss = round(int(ln.split()[1]) / 1024.0, 2); break\n"
        "print(json.dumps({'içe aktarma süresi ms': round((t4 - t0) * 1000, 2), "
        "'açılış bellek RSS MB': rss, 'numpy erken yüklenmedi': float('numpy' not in sys.modules)}))"
    )
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60, check=True)
    return json.loads(done.stdout.strip().splitlines()[-1])


def _micro_hf_probe(env: dict[str, str]) -> dict[str, float]:
    code = (
        "import json, sys, time; "
        "from PySide6.QtGui import QGuiApplication; app = QGuiApplication(['yaver-hf']); "
        "t0 = time.perf_counter(); from yaver_linux.ui import holographic_face as hf; t1 = time.perf_counter(); "
        "lazy_ok = float(('numpy' not in sys.modules) and (getattr(hf, '_HEAD_MESH_CACHE', None) is None)); "
        "it = hf.HolographicFaceItem(); t2 = time.perf_counter(); "
        "it._compute_frame(400.0, 400.0); t3 = time.perf_counter(); "
        "print(json.dumps({'holographic_face içe aktarma ms': round((t1 - t0) * 1000, 2), "
        "'holographic_face ilk kurulum ms': round((t2 - t1) * 1000, 2), "
        "'holographic_face kare ms': round((t3 - t2) * 1000, 2), "
        "'holographic_face tembel başlangıç': lazy_ok}))"
    )
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60, check=True)
    return json.loads(done.stdout.strip().splitlines()[-1])


def run_micro_once(env: dict[str, str], *, with_ocr: bool = False) -> dict[str, float]:
    out: dict[str, float] = {}
    out.update(_micro_import_probe(env))
    out.update(_micro_hf_probe(env))

    from yaver_linux.learning import bundled_skills
    from yaver_linux.learning.guard import LearningSecurityGuard
    from yaver_linux.network.research_cache import ResearchCache
    from yaver_linux.agent.ocr_worker import _dirty_rects, _merge_rects

    bundled_skills._CATALOG_CACHE.clear()
    bundled_skills._REFUSED.clear()
    guard_calls = 0
    orig_inspect = LearningSecurityGuard.inspect_text

    def counted_inspect(self, *a, **k):
        nonlocal guard_calls
        guard_calls += 1
        return orig_inspect(self, *a, **k)

    LearningSecurityGuard.inspect_text = counted_inspect  # type: ignore[method-assign]
    try:
        t0 = time.perf_counter()
        lib1 = bundled_skills.BundledSkillLibrary()
        t1 = time.perf_counter()
        _ = lib1.count
        t2 = time.perf_counter()
        lib2 = bundled_skills.BundledSkillLibrary()
        _ = lib2.count
        t3 = time.perf_counter()
    finally:
        LearningSecurityGuard.inspect_text = orig_inspect  # type: ignore[method-assign]

    out["bundled_skills __init__ ms"] = round((t1 - t0) * 1000, 2)
    out["bundled_skills ilk yükleme ms"] = round((t2 - t1) * 1000, 2)
    out["bundled_skills önbellek ms"] = round((t3 - t2) * 1000, 2)
    out["bundled_skills güvenlik çağrısı"] = float(guard_calls)

    with tempfile.TemporaryDirectory(prefix="yaver-rc-olcum-") as td:
        rc = ResearchCache(Path(td) / "cache.sqlite3")
        for idx in range(20):
            rc.put("weather", f"k{idx}", {"temp": idx, "payload": "x" * 128})
        t0 = time.perf_counter()
        for idx in range(100):
            rc.get("weather", f"k{idx % 20}", max_age=3600.0)
        t1 = time.perf_counter()
    out["research_cache 100 okuma ms"] = round((t1 - t0) * 1000, 2)
    out["research_cache okuma başına ms"] = round((t1 - t0) * 10, 3)

    # _merge_rects + _dirty_rects + ROI crop preprocessing speed
    sample_rects = [(10 + (i % 5) * 40, 10 + i * 18, 80 + (i % 5) * 40, 32 + i * 18) for i in range(24)]
    t0 = time.perf_counter()
    for _ in range(200):
        _merge_rects(sample_rects)
    t1 = time.perf_counter()
    out["ocr_worker _merge_rects 200x ms"] = round((t1 - t0) * 1000, 2)

    try:
        import cv2  # noqa: F401
        import numpy as np

        a = np.full((768, 1366, 3), 240, dtype=np.uint8)
        b = a.copy()
        b[180:202, 730:980] = 30
        prev_items = [
            {"text": "Sağ 2", "box": [[710, 130], [970, 130], [970, 158], [710, 158]]},
            {"text": "Sol 2", "box": [[40, 150], [345, 150], [345, 179], [40, 179]]},
            {"text": "Sağ 3", "box": [[710, 174], [990, 174], [990, 204], [710, 204]]},
        ]
        t0 = time.perf_counter()
        for _ in range(10):
            _dirty_rects(a, b, prev_items)
        t1 = time.perf_counter()
        out["ocr_worker _dirty_rects 10x ms"] = round((t1 - t0) * 1000, 2)

        t0 = time.perf_counter()
        for _ in range(100):
            _ = np.ascontiguousarray(b[660:760, 1050:1350])
        t1 = time.perf_counter()
        out["ocr_worker ROI kırpma 100x ms"] = round((t1 - t0) * 1000, 2)
    except ImportError:
        pass

    if with_ocr:
        import importlib.util

        if importlib.util.find_spec("rapidocr") is not None:
            from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt
            from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter
            from yaver_linux.agent.ocr import clear_ocr_caches, close_ocr_worker, extract_text_from_png

            _app = QGuiApplication.instance() or QGuiApplication(["yaver-ocr-olcum"])

            def render(status_line: str, btn_label: str) -> bytes:
                w, h = 1366, 768
                img = QImage(w, h, QImage.Format.Format_RGB32)
                img.fill(QColor("#f0f2f7"))
                p = QPainter(img)
                f = QFont("Noto Sans")
                f.setPixelSize(16)
                p.setFont(f)
                p.setPen(QColor("#1e293b"))
                for idx, line in enumerate(["Sistem Güvenlik Özeti — İstanbul, Öğrenci, Şehir", "Durum: Etkin.", status_line]):
                    p.drawText(QRect(92, 116 + idx * 42, w - 184, 32), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
                btn = QRect(w - 280, h - 82, 200, 42)
                p.fillRect(btn, QColor("#c62828"))
                p.setPen(QColor("#ffffff"))
                p.drawText(btn, Qt.AlignmentFlag.AlignCenter, btn_label)
                p.end()
                buf = QBuffer()
                buf.open(QIODevice.OpenModeFlag.WriteOnly)
                img.save(buf, "PNG")
                return bytes(buf.data())

            s1 = render("Son kontrol: 15:30 — Bekleyen onay yok.", "Kaydet")
            s2 = render("Son kontrol: 15:35 — Yeni onay bekleniyor!", "Onayla ve Yayınla")
            clear_ocr_caches()
            try:
                t0 = time.perf_counter()
                extract_text_from_png(s1, return_details=True, timeout_s=25.0)
                t1 = time.perf_counter()
                extract_text_from_png(s2, return_details=True, timeout_s=25.0)
                t2 = time.perf_counter()
                extract_text_from_png(s2, region=(1050, 660, 300, 100), return_details=True, timeout_s=25.0)
                t3 = time.perf_counter()
                out["ocr tam ekran ms"] = round((t1 - t0) * 1000, 2)
                out["ocr fark ms"] = round((t2 - t1) * 1000, 2)
                out["ocr hedef bölge ms"] = round((t3 - t2) * 1000, 2)
            finally:
                close_ocr_worker()
                clear_ocr_caches()

    return out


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
    parser.add_argument("--mikro", action="store_true", help="hızlı bileşen mikro ölçümlerini çalıştırır")
    parser.add_argument("--ocr", action="store_true", help="--mikro içinde gerçek RapidOCR tam/fark/bölge süresini de ölçer")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--karsilastir", type=Path)
    parser.add_argument("--kosu", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--mikro-kosu", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.kosu:
        print("OLCUM " + json.dumps(one_run(args.kosu, args.bosta, args.acilis)), flush=True)
        os._exit(0)  # the helpers of a measured window need no orderly end
    if args.mikro_kosu:
        print("OLCUM " + json.dumps(run_micro_once(dict(os.environ), with_ocr=args.ocr)), flush=True)
        return 0
    runs = []
    with tempfile.TemporaryDirectory(prefix="yaver-olcum-") as folder:
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "MALLOC_ARENA_MAX": "2", "YAVER_NO_DESKTOP_SIDE_EFFECTS": "1",
               "YAVER_DESKTOP_SIDE_EFFECTS": "0",
               **{f"XDG_{n}_HOME": f"{folder}/{n.lower()}" for n in ("STATE", "DATA", "CONFIG", "CACHE")}}
        env.pop("PYTHONDONTWRITEBYTECODE", None)  # without it changed files would be compiled again in every run
        if not args.pencere:
            env.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
        for number in range(args.tekrar + 1):
            if args.mikro:
                cmd = [sys.executable, __file__, "--mikro-kosu"] + (["--ocr"] if args.ocr else [])
            else:
                cmd = [sys.executable, __file__, "--kosu", f"{folder}/profil", "--bosta", str(args.bosta)] + (["--acilis"] if args.acilis or not number else [])
            done = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=180)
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
