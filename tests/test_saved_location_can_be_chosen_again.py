"""2026-12-24: "Kaydet" was greyed out for an unchanged name, so a wrongly chosen place could not be asked for again."""
import unittest
from types import SimpleNamespace

from yaver_linux.network.controller import NetworkTools


class ChosenPlaceTest(unittest.TestCase):
    def test_a_chosen_place_can_be_asked_for_again(self):
        chosen = NetworkTools.savedPlaceChosen.fget
        for values, expected in (({}, False), ({"savedLocation": "Merkez"}, False), ({"savedLocation": "Merkez", "weatherPlace": {"name": "Merkez"}}, True)):
            self.assertEqual(chosen(SimpleNamespace(preferences=SimpleNamespace(values=values))), expected)


if __name__ == "__main__":
    unittest.main()
