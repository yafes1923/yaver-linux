"""Dec 6 real GUI: undoing a global theme re-ran plasma-apply-lookandfeel, which reset the owner's
disabled splash screen (ksplashrc [KSplash] Engine=none/Theme=None was wiped). Undo must restore it."""
from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import unittest

from yaver_linux.agent.kde_personalize import KdePersonalizationService


class GlobalThemeSplashUndoTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cfg = {("kdeglobals", "KDE", "LookAndFeelPackage"): "org.kde.breezedark.desktop",
                    ("ksplashrc", "KSplash", "Engine"): "none",
                    ("ksplashrc", "KSplash", "Theme"): "None"}

        def runner(argv, **kw):
            name = Path(argv[0]).name
            out = ""
            if name == "kreadconfig6":
                key = (argv[argv.index("--file") + 1], argv[argv.index("--group") + 1], argv[argv.index("--key") + 1])
                out = self.cfg.get(key, argv[argv.index("--default") + 1] if "--default" in argv else "")
            elif name == "kwriteconfig6":
                key = (argv[argv.index("--file") + 1], argv[argv.index("--group") + 1], argv[argv.index("--key") + 1])
                if "--delete" in argv:
                    self.cfg.pop(key, None)
                else:
                    self.cfg[key] = argv[-1]
            elif name == "plasma-apply-lookandfeel":
                self.cfg[("kdeglobals", "KDE", "LookAndFeelPackage")] = argv[-1]
                self.cfg.pop(("ksplashrc", "KSplash", "Engine"), None)  # what the real tool does
                self.cfg.pop(("ksplashrc", "KSplash", "Theme"), None)
            return subprocess.CompletedProcess(argv, 0, out, "")

        self.s = KdePersonalizationService(Path(self._td.name) / "rt", runner=runner)

    def tearDown(self):
        self._td.cleanup()

    def test_undo_restores_disabled_splash(self):
        self.s.apply_appearance(kind="global_theme", value="org.kde.breeze.desktop")
        self.assertNotIn(("ksplashrc", "KSplash", "Engine"), self.cfg)
        self.assertTrue(self.s.undo_last_change(scope="appearance")["ok"])
        self.assertEqual(self.cfg[("kdeglobals", "KDE", "LookAndFeelPackage")], "org.kde.breezedark.desktop")
        self.assertEqual(self.cfg.get(("ksplashrc", "KSplash", "Engine")), "none")
        self.assertEqual(self.cfg.get(("ksplashrc", "KSplash", "Theme")), "None")

    def test_undo_deletes_splash_keys_that_were_absent(self):
        self.cfg.pop(("ksplashrc", "KSplash", "Engine"))
        self.cfg.pop(("ksplashrc", "KSplash", "Theme"))

        def lf_sets_splash(argv, _orig=self.s._runner, **kw):
            r = _orig(argv, **kw)
            if Path(argv[0]).name == "plasma-apply-lookandfeel":
                self.cfg[("ksplashrc", "KSplash", "Theme")] = "org.kde.breeze.desktop"
            return r
        self.s._runner = lf_sets_splash
        self.s.apply_appearance(kind="global_theme", value="org.kde.breeze.desktop")
        self.s.undo_last_change(scope="appearance")
        self.assertNotIn(("ksplashrc", "KSplash", "Theme"), self.cfg)


if __name__ == "__main__":
    unittest.main()
