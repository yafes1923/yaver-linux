import unittest

import numpy as np

from yaver_linux.motor.fields import empty_boxes


def sheet(dark=False):
    return np.full((900, 900), 30 if dark else 240, np.uint8)


def frame(picture, x, y, w, h, line, fill):
    picture[y:y + h, x:x + w] = line
    picture[y + 1:y + h - 1, x + 1:x + w - 1] = fill


class FieldsTest(unittest.TestCase):
    def test_empty_fields_in_light_and_dark(self):
        for dark in (False, True):
            picture = sheet(dark)
            line, fill = (80, 40) if dark else (190, 255)
            frame(picture, 40, 100, 600, 34, line, fill)
            frame(picture, 40, 200, 600, 300, line, fill)
            found = empty_boxes(picture, [])
            self.assertEqual(len(found), 2, found)
            for (x, y, w, h), want in zip(found, ((40, 100, 600, 34), (40, 200, 600, 300))):
                self.assertTrue(all(abs(a - b) <= 3 for a, b in zip((x, y, w, h), want)), (x, y, w, h))

    def test_a_filled_field_and_a_button_are_no_empty_field(self):
        picture = sheet()
        frame(picture, 40, 100, 600, 34, 190, 255)
        self.assertEqual(empty_boxes(picture, [(50, 108, 90, 18)]), [])

    def test_a_picture_and_loose_lines_are_not_fields(self):
        picture = sheet()
        picture[100, 40:640] = 100
        picture[300, 40:640] = 100  # two rules without sides
        rng = np.random.default_rng(1)
        picture[400:600, 40:640] = rng.integers(0, 255, (200, 600))
        self.assertEqual(empty_boxes(picture, []), [])


if __name__ == "__main__":
    unittest.main()
