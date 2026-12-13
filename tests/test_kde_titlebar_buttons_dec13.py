"""Window decoration button layout is a reversible, validated KDE setting (2026-12-13 live KDE acceptance).

The owner asked Yaver to change the title bar button layout and restore it exactly; kde.set_window_behavior refused
kwinrc/org.kde.kdecoration2/ButtonsOnRight=AIX because only enumerated keys existed. The layout keys are now allowed,
but only as KDE decoration button codes (no repeats, bounded length) - never free text.
"""
import unittest

from yaver_linux.agent.kde_personalize import window_behavior_value_allowed


class TitlebarButtonLayoutTests(unittest.TestCase):
    def test_valid_layouts(self):
        for value in ("IAX", "XAI", "M", "MS", "HIAX", "N_S", "FBLIAX"):
            self.assertTrue(window_behavior_value_allowed("kwinrc", "org.kde.kdecoration2", "ButtonsOnRight", value), value)
        self.assertTrue(window_behavior_value_allowed("kwinrc", "org.kde.kdecoration2", "ButtonsOnLeft", "MS"))

    def test_invalid_layouts(self):
        for value in ("", "IAXZ", "XX", "I A X", "IAX;rm", "IAXIAXIAXIAXI", "iax"):
            self.assertFalse(window_behavior_value_allowed("kwinrc", "org.kde.kdecoration2", "ButtonsOnRight", value), value)

    def test_other_decoration_keys_stay_closed(self):
        self.assertFalse(window_behavior_value_allowed("kwinrc", "org.kde.kdecoration2", "theme", "Breeze"))
        self.assertFalse(window_behavior_value_allowed("kwinrc", "org.kde.kdecoration2", "library", "x"))

    def test_enumerated_keys_unchanged(self):
        self.assertTrue(window_behavior_value_allowed("kwinrc", "Windows", "FocusPolicy", "ClickToFocus"))
        self.assertFalse(window_behavior_value_allowed("kwinrc", "Windows", "FocusPolicy", "Anything"))


if __name__ == "__main__":
    unittest.main()
