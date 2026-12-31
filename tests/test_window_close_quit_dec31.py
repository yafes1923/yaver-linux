"""X düğmesi: tepsi kapalıysa süreç biter, açıksa pencere gizlenir. Gerçek uygulama yalıtılmış profilde çalışır."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

SRC = Path(__file__).resolve().parents[1] / "src"

# Durum küresi yerine ikinci bir görünür pencere konur (küre offscreen'de kurulmaz, hatayı o tetikliyordu).
CHILD = textwrap.dedent("""
    import sys
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QWindow
    from yaver_linux import app, status_orb, tray_indicator

    tray_indicator.YaverPrivacyTrayIndicator.native_available = property(lambda self: True)

    class Orb(QWindow):
        pass

    def install(engine, controller, window):
        orb = Orb()
        orb.show()
        def close_main():
            window.close()
            QTimer.singleShot(1500, lambda: (print("ALIVE", window.isVisible(), flush=True), app_quit()))
        def app_quit():
            from PySide6.QtCore import QCoreApplication
            QCoreApplication.exit(7)
        QTimer.singleShot(1500, close_main)
        engine._test_orb = orb
        return None

    status_orb.install_status_orb = install
    sys.argv = ["yaver", "--profile", sys.argv[1]]
    sys.exit(app.main())
""")


class WindowCloseTests(unittest.TestCase):
    def close_main_window(self, **prefs):
        with tempfile.TemporaryDirectory() as tmp:
            home, profile = Path(tmp) / "ev", Path(tmp) / "profil"
            home.mkdir()
            profile.mkdir(mode=0o700)
            (profile / "preferences.json").write_text(json.dumps(prefs))
            (home / "run").mkdir(mode=0o700)
            env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "XDG_RUNTIME_DIR": str(home / "run"), "PYTHONPATH": str(SRC),
                   "PYTHONDONTWRITEBYTECODE": "1", "QT_QPA_PLATFORM": "offscreen", "LANG": "C.UTF-8",
                   "DBUS_SESSION_BUS_ADDRESS": "unix:path=/dev/null", "YAVER_NO_DESKTOP_SIDE_EFFECTS": "1",
                   "YAVER_DESKTOP_SIDE_EFFECTS": "0"}
            return subprocess.run([sys.executable, "-c", CHILD, str(profile)], env=env, capture_output=True, text=True,
                                  timeout=60)

    def test_tray_off_ends_the_process(self):
        for background in (False, True):
            with self.subTest(startInBackground=background):
                run = self.close_main_window(closeToTray=False, startInBackground=background)
                self.assertEqual(run.returncode, 0, run.stderr[-2000:])
                self.assertNotIn("ALIVE", run.stdout)

    def test_tray_on_hides_the_window_and_keeps_running(self):
        run = self.close_main_window(closeToTray=True)
        self.assertIn("ALIVE False", run.stdout, run.stderr[-2000:])
        self.assertEqual(run.returncode, 7, run.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
