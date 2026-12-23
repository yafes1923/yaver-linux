"""Yaver can follow the desktop between light and dark; a theme picked by hand always wins."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).parents[1]
CODE = r'''
import os, sys
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from yaver_linux.controller import Controller
from yaver_linux.preferences import Preferences
app = QApplication([]); home = Path(sys.argv[1])
c = Controller(home, auto_connect=False, memory_directory=home / "personal", background_launch=False, alternate_profile=home,
               startup_greeting_allowed=False, automatic_startup=False)
told = []; c.preferencesChanged.connect(lambda: told.append(c.themeName))
def desktop(scheme):  # the offscreen platform has no scheme of its own
    Controller._system_color_scheme = staticmethod(lambda: scheme)
    app.styleHints().colorSchemeChanged.emit(scheme)
    return c.themeName
light, dark = Qt.ColorScheme.Light, Qt.ColorScheme.Dark
desktop(dark)
assert not c.themeFollowsSystem and desktop(light) == "obsidian" and not told  # off unless chosen
desktop(dark); c.setThemeName("classic_blue"); c.setThemeFollowsSystem(True)
assert c.themeName == "classic_blue"
told.clear(); assert desktop(light) == "sandstone" and told[-1] == "sandstone"
assert desktop(dark) == "classic_blue"  # back to the dark theme chosen last
desktop(light); c.setThemeName("sandstone")  # picked by hand, though it is already shown
assert not c.themeFollowsSystem and desktop(dark) == "sandstone"
c.setThemeFollowsSystem(True); assert c.themeName == "obsidian"  # dark desktop, light choice
assert type(c.preferences)(c.preferences.path.parent).values["themeFollowsSystem"] is True  # kept for the next start
print("TAMAM"); sys.stdout.flush(); os._exit(0)
'''


class SystemThemeTest(unittest.TestCase):
    def test_it_follows_only_when_asked(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), QT_QPA_PLATFORM="offscreen",
                       **{f"XDG_{k}_HOME": f"{folder}/{k}" for k in ("STATE", "DATA", "CONFIG", "CACHE")})
            done = subprocess.run([sys.executable, "-c", CODE, folder], env=env, capture_output=True, text=True, timeout=60)
        self.assertIn("TAMAM", done.stdout, done.stdout + done.stderr[-3000:])


if __name__ == "__main__":
    unittest.main()
