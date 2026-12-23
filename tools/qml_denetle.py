#!/usr/bin/env python3
"""Arayüz dosyalarındaki gerçek hataları arar; gerçek ayarlara dokunmaz, geçici bir profil kullanır.

  üye    QML'in istediği backend/learning/setupWizard üyesi çalışan nesnede yok
  ad     hiçbir yerde tanımlanmamış ad (qmllint; yaklaşık 15 sn, --hizli ile atlanır)
  tema   Theme.qml'de olmayan renk veya ölçü
  açılış sayfalar ve ayar bölümleri açılırken Qt'nin yazdığı hatalar

    PYTHONPATH=src python tools/qml_denetle.py [--hizli]
Bulgu varsa çıkış kodu 1."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

UI = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"
KNOWN = {"backend", "learning", "setupWizard", "yaverFaceReference", "yaverFaceDefaultSource", "yaverFaceAnchors", "backgroundLaunch", "statusOrb"}

DECLARED = re.compile(r"\bid:\s*(\w+)|\bproperty\s+[\w<>.]+\s+(\w+)|\bfunction\s+(\w+)|\bsignal\s+(\w+)|\b(?:var|let|const)\s+(\w+)")
REAL = {"syntax", "duplicate-property-binding", "duplicated-name", "required", "unresolved-type", "incompatible-type", "read-only-property",
        "signal-handler-parameters"}
TIDY = {"unused-imports", "id-shadows-member"}  # nothing breaks; shown, not counted


def without_comments(text: str) -> str:
    """Comments and strings blanked out; the positions stay."""
    pattern = r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|//[^\n]*|/\*.*?\*/'
    return re.sub(pattern, lambda m: re.sub(r"[^\n]", " ", m.group()), text, flags=re.S)


def check_members(sources: dict[str, str], objects: dict[str, object]) -> list[str]:
    from PySide6.QtCore import QObject
    found = {}
    for name, text in sources.items():
        roots = dict(objects)
        # A page's own short name for one of them: readonly property var hub: backend.knowledgeHub
        for short, path in re.findall(r"property\s+\w+\s+(\w+):\s*(?:\([^\n?]*\)\s*\?\s*)?((?:%s)(?:\.\w+)*)\s*(?::\s*null)?\n" % "|".join(objects), text):
            target = objects[path.split(".")[0]]
            for part in path.split(".")[1:]:
                target = target.property(part) if isinstance(target, QObject) else None
            if isinstance(target, QObject) and short not in roots:
                roots[short] = target
        for m in re.finditer(r"(?<![\w.])(%s)((?:\.\w+)+)" % "|".join(roots), text):
            at, path = roots[m.group(1)], m.group(1)
            for part in m.group(2).split(".")[1:]:
                if not isinstance(at, QObject):
                    break
                meta = at.metaObject()
                signal = part[2:3].lower() + part[3:] if part.startswith("on") else ""
                methods = {bytes(meta.method(i).name()).decode() for i in range(meta.methodCount())}
                path += "." + part
                if meta.indexOfProperty(part) >= 0:
                    at = at.property(part)
                elif part in methods or signal in methods or part == "objectName":
                    break
                else:
                    line = text.count("\n", 0, m.start()) + 1
                    if not re.search(r"typeof\s+%s\b" % re.escape(path), text):
                        found.setdefault(path, f"{name}:{line}")
                    break
    return [f"üye    {where}  {path}" for path, where in sorted(found.items())]


def check_theme(sources: dict[str, str]) -> list[str]:
    known = set(re.findall(r"readonly property \w+ (\w+)", sources["Theme.qml"])) | {"pick", "destroy"}
    return sorted({f"tema   {name}:{text.count(chr(10), 0, m.start()) + 1}  theme.{m.group(1)}" for name, text in sources.items()
                   for m in re.finditer(r"(?<![\w.])theme\.(\w+)", text) if m.group(1) not in known})


def check_names(sources: dict[str, str]) -> list[str]:
    import PySide6
    lint = Path(PySide6.__file__).parent / "qmllint"
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "lint.json"
        subprocess.run([lint, "--json", out, *(UI / n for n in sources)], capture_output=True, timeout=120)
        report = json.loads(out.read_text(encoding="utf-8"))
    declared = set(KNOWN)
    for text in sources.values():
        declared |= {n for t in DECLARED.findall(text) for n in t if n}
    declared |= {"modelData", "index", "model", "parent"}
    found = []
    for file in report["files"]:
        name = Path(file["filename"]).name
        units = (UI / name).read_text(encoding="utf-8").encode("utf-16-le")  # qmllint counts UTF-16 units
        for w in file["warnings"]:
            kind = w.get("id")
            if kind == "unqualified" and "charOffset" in w:
                word = re.match(r"\w+", units[2 * w["charOffset"]:][:120].decode("utf-16-le", "ignore"))
                if word and word.group() not in declared:
                    found.append(f"ad     {name}:{w['line']}  {word.group()}")
            elif kind in REAL:
                found.append(f"{kind}  {name}:{w.get('line')}  {w['message'].splitlines()[0]}")
            elif kind in TIDY and "Id defined here" not in w["message"]:
                print(f"(düzen)  {name}:{w.get('line')}  {w['message'].splitlines()[0]}")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--hizli", action="store_true", help="qmllint'i atlar")
    args = parser.parse_args()
    sources = {p.name: without_comments(p.read_text(encoding="utf-8")) for p in sorted(UI.glob("*.qml"))}
    found = check_theme(sources)
    if not args.hizli:
        found += check_names(sources)
    with tempfile.TemporaryDirectory(prefix="yaver-qml-") as folder:
        os.environ.update({"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software",
                           **{f"XDG_{k}_HOME": f"{folder}/{k}" for k in ("STATE", "DATA", "CONFIG", "CACHE")}})
        messages: list[str] = []
        from PySide6.QtCore import QObject, QUrl, qInstallMessageHandler
        from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterType
        from PySide6.QtQuickControls2 import QQuickStyle
        from PySide6.QtWidgets import QApplication
        from yaver_linux.controller import Controller
        from yaver_linux.setup_wizard import SetupWizardBridge
        from yaver_linux.ui.holographic_face import BUNDLED_FACE_ANCHORS, HolographicFaceItem, bundled_face_source_url
        QQuickStyle.setStyle("Basic")
        app = QApplication([])
        qInstallMessageHandler(lambda _kind, _where, text: messages.append(text))
        home = Path(folder)
        backend = Controller(home, auto_connect=False, memory_directory=home / "personal", background_launch=False, alternate_profile=home,
                             startup_greeting_allowed=False, automatic_startup=False)
        qmlRegisterType(HolographicFaceItem, "YaverUi", 1, 0, "HolographicFace")
        engine = QQmlApplicationEngine()
        engine.addImageProvider("screen-preview", backend.visionImages)
        engine.addImageProvider("attachment-preview", backend.attachmentImages)
        wizard = SetupWizardBridge(backend.preferences, fresh_profile=False, isolated_profile=True, parent=backend)
        names = dict(backend=backend, learning=backend.learning, setupWizard=wizard, yaverFaceReference="",
                     yaverFaceDefaultSource=bundled_face_source_url(), yaverFaceAnchors=list(BUNDLED_FACE_ANCHORS))
        for key, value in names.items():
            engine.rootContext().setContextProperty(key, value)
        engine.setInitialProperties({"backgroundLaunch": False})
        found += check_members(sources, {k: names[k] for k in ("backend", "learning", "setupWizard")})
        engine.load(QUrl.fromLocalFile(str(UI / "Main.qml")))

        def spin(seconds: float) -> None:
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                app.processEvents()
                time.sleep(0.005)

        if not engine.rootObjects():
            messages.append("Main.qml açılamadı")
        else:
            window = engine.rootObjects()[0]
            backend.attachWindow(window)
            pages = window.property("pageKeys")
            for page in range(len(pages.toVariant() if hasattr(pages, "toVariant") else pages)):
                window.setProperty("page", page)
                spin(0.4)
            settings = window.findChild(QObject, "settingsPage")
            for category in range(9 if settings else 0):
                settings.setProperty("currentCategory", category)
                spin(0.2)
        seen = {m.replace(UI.as_uri() + "/", "") for m in messages if re.search(r"Error|Unable to assign|Cannot |is not |[Bb]inding loop|undefined|açılamadı", m)}
        found += [f"açılış {m}" for m in sorted(seen)]
        print("\n".join(found) or "Bulgu yok.")
        print(f"{len(found)} bulgu, {len(sources)} dosya")
        sys.stdout.flush()
        shutil.rmtree(folder, ignore_errors=True)
        os._exit(1 if found else 0)


if __name__ == "__main__":
    raise SystemExit(main())
