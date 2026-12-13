"""Process lookup by abbreviation (2026-12-12 live: "ASF" reported not running while ArchiSteamFarm ran)."""
import unittest

from yaver_linux.agent.system_ops import _abbreviation_matches, _name_acronyms


class ProcessAbbreviationTests(unittest.TestCase):
    def test_camel_case_and_multi_word_initials(self):
        self.assertIn("asf", _name_acronyms("ArchiSteamFarm"))
        self.assertIn("vsc", _name_acronyms("Visual Studio Code"))
        self.assertTrue(_abbreviation_matches("asf", "ArchiSteamFarm"))
        self.assertTrue(_abbreviation_matches("vsc", "", "Visual Studio Code"))

    def test_no_false_positive_for_prefixes_or_long_needles(self):
        self.assertFalse(_abbreviation_matches("fir", "firefox"))
        self.assertFalse(_abbreviation_matches("kde", "konsole"))
        self.assertFalse(_abbreviation_matches("archisteam", "ArchiSteamFarm"))
        self.assertFalse(_abbreviation_matches("a", "ArchiSteamFarm"))


if __name__ == "__main__":
    unittest.main()
