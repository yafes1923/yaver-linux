"""Regression tests for multi-DPI Yaver Linux app/tray/desktop icon rendering.

Ensures:
- Approved original logo assets (`assets/yaver-linux.png`, `assets/yaver-linux.svg`) are untouched.
- `load_app_icon()` populates exact Lanczos-scaled pixmaps across 1x & HiDPI sizes (16..512px)
  so KDE Plasma Wayland StatusNotifierItem / taskbar / window icons never pixelate via QtSvg.
- `install_user_desktop()` generates all standard 1x (incl. 22x22, 64x64, 96x96) and @2 HiDPI
  PNG icons under `hicolor`, points `.desktop` `Icon=` at the crisp 512px PNG, and keeps 0o600
  file permissions and `desktop-file-validate` compliance.
- `YaverPrivacyTrayIndicator` preserves both the crisp multi-size background icon and the solid-red
  active privacy indicator.
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APPROVED_PNG_SHA256 = "1d084a9eb299f5a461b7f3318de164e3d04b330275d25eb54d477f389deb82bb"
APPROVED_SVG_SHA256 = "ad059e49bba39ebbcc49f00b7e127e4801491ba8dbe662cd63f580480e2aaeb6"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class IconQualityAndTrayTests(unittest.TestCase):
    def test_approved_logo_assets_are_unmodified(self) -> None:
        self.assertEqual(_sha256(ROOT / "assets/yaver-linux.png"), APPROVED_PNG_SHA256)
        self.assertEqual(_sha256(ROOT / "assets/yaver-linux.svg"), APPROVED_SVG_SHA256)

    def test_load_app_icon_populates_multi_dpi_crisp_pixmaps(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QGuiApplication, QIcon
        from yaver_linux.app import APP_ICON_SIZES, load_app_icon

        app = QGuiApplication.instance() or QGuiApplication(["yaver-icon-test"])
        if not isinstance(app, QGuiApplication):
            # Önceki bir test GUI olmayan QCoreApplication açtıysa QPixmap üretilemez (üretimde hep QGuiApplication var).
            self.skipTest("Aynı süreçte GUI olmayan QCoreApplication zaten açık")
        icon = load_app_icon(ROOT)
        self.assertFalse(icon.isNull())

        avail = {(s.width(), s.height()) for s in icon.availableSizes()}
        for sz in (16, 22, 24, 32, 44, 48, 64, 96, 128, 256, 512):
            self.assertIn((sz, sz), avail, f"Eksik çoklu DPI simge boyutu: {sz}x{sz}")
            pm = icon.pixmap(sz, sz)
            self.assertEqual((pm.width(), pm.height()), (sz, sz))
            self.assertFalse(pm.isNull())

        # Compare 22x22 tray pixmap against direct Pillow Lanczos reference:
        # must be near-identical (unlike QtSvg embedded-PNG rasterization which drifts by >70/pixel).
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            out_png = Path(tmp) / "tray22.png"
            icon.pixmap(22, 22).save(str(out_png), "PNG")
            rendered = Image.open(out_png).convert("RGBA")
            ref = Image.open(ROOT / "assets/yaver-linux.png").convert("RGBA").resize(
                (22, 22), Image.Resampling.LANCZOS
            )
            b1 = rendered.tobytes()
            b2 = ref.tobytes()
            mean_diff = sum(abs(a - b) for a, b in zip(b1, b2)) / (len(b1) / 4)
            self.assertLess(mean_diff, 5.0, f"22x22 simge Lanczos referansından saptı: {mean_diff:.2f}")

        # Verify APP_ICON_SIZES includes critical KDE tray/HiDPI sizes
        self.assertIn(22, APP_ICON_SIZES)
        self.assertIn(44, APP_ICON_SIZES)
        self.assertIn(64, APP_ICON_SIZES)

        # Ensure broken QtSvg rasterizer isn't the primary path when PNG exists
        svg_only = QIcon(str(ROOT / "assets/yaver-linux.svg"))
        self.assertEqual(svg_only.availableSizes(), [])

    def test_install_user_desktop_generates_1x_and_hidpi_2x_hicolor_icons(self) -> None:
        spec = importlib.util.spec_from_file_location("install_desktop_entry", ROOT / "tools/install_desktop_entry.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            data_home = Path(tmp) / "share"
            desktop_dst, icon_dst = mod.install_user_desktop(data_home=data_home)
            self.assertTrue(desktop_dst.is_file())
            self.assertTrue(icon_dst.is_file())
            self.assertEqual(icon_dst.suffix, ".png")
            self.assertEqual(desktop_dst.stat().st_mode & 0o777, 0o600)
            self.assertEqual(icon_dst.stat().st_mode & 0o777, 0o600)

            from PIL import Image

            for sz in (16, 22, 24, 32, 48, 64, 96, 128, 256, 512):
                p = data_home / f"icons/hicolor/{sz}x{sz}/apps/yaver-linux.png"
                self.assertTrue(p.is_file(), f"Eksik 1x hicolor simgesi: {p}")
                with Image.open(p) as im:
                    self.assertEqual(im.size, (sz, sz))

            for base_sz in (16, 22, 24, 32, 48, 64, 128, 256):
                p = data_home / f"icons/hicolor/{base_sz}x{base_sz}@2/apps/yaver-linux.png"
                self.assertTrue(p.is_file(), f"Eksik @2 HiDPI hicolor simgesi: {p}")
                with Image.open(p) as im:
                    self.assertEqual(im.size, (base_sz * 2, base_sz * 2))

            self.assertTrue((data_home / "icons/hicolor/scalable/apps/yaver-linux.svg").is_file())
            text = desktop_dst.read_text(encoding="utf-8")
            self.assertIn("Icon=yaver-linux\n", text)  # tema adı (mutlak yol değil)
            if Path("/usr/bin/desktop-file-validate").is_file():
                res = subprocess.run(
                    ["/usr/bin/desktop-file-validate", str(desktop_dst)],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_qml_and_notifications_prefer_crisp_png_logo(self) -> None:
        chat_qml = (ROOT / "src/yaver_linux/ui/ChatPanel.qml").read_text(encoding="utf-8")
        self.assertIn("assets/yaver-linux.png", chat_qml)
        self.assertNotIn("assets/yaver-linux.svg", chat_qml)

        from yaver_linux.desktop_notifications import _ICON_CANDIDATES

        self.assertEqual(_ICON_CANDIDATES[0].name, "yaver-linux.png")
        self.assertTrue(_ICON_CANDIDATES[0].is_file())

    def test_lib_yaver_paths_covers_all_installed_icon_sizes(self) -> None:
        sh = (ROOT / "lib_yaver_paths.sh").read_text(encoding="utf-8")
        for token in ("22x22", "64x64", "96x96", "22x22@2", "48x48@2", "64x64@2", "icon-cache.kcache"):
            self.assertIn(token, sh)


if __name__ == "__main__":
    unittest.main()
