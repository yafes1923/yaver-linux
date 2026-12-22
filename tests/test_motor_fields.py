import unittest

import numpy as np

from yaver_linux.motor.fields import empty_boxes, label_of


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

    def test_a_label_that_touches_the_border_does_not_hide_the_field(self):
        picture = sheet()
        frame(picture, 40, 100, 185, 21, 110, 240)
        self.assertEqual(len(empty_boxes(picture, [(40, 78, 55, 25)])), 1)  # "Şehir" right above it
        self.assertEqual(empty_boxes(picture, [(46, 98, 90, 20)]), [])  # written in it, a little high

    def test_a_picture_and_loose_lines_are_not_fields(self):
        picture = sheet()
        picture[100, 40:640] = 100
        picture[300, 40:640] = 100  # two rules without sides
        rng = np.random.default_rng(1)
        picture[400:600, 40:640] = rng.integers(0, 255, (200, 600))
        self.assertEqual(empty_boxes(picture, []), [])


class LabelTest(unittest.TestCase):
    def test_the_words_above_or_before_a_box_name_it(self):
        lines = [(40, 100, 60, 20, "Şehir *"), (40, 300, 80, 20, "Ad soyad:"), (40, 60, 500, 20, "Bir cümle " * 9)]
        self.assertEqual(label_of((40, 124, 420, 40), lines), "Şehir")
        self.assertEqual(label_of((140, 292, 300, 36), lines), "Ad soyad")
        self.assertEqual(label_of((40, 500, 300, 36), lines), "")

    def test_a_click_on_the_label_goes_into_the_field(self):
        from test_motor_runner import FakeDesk, page
        from yaver_linux.motor.fields import FIELD_TR
        from yaver_linux.motor.program import parse_line
        from yaver_linux.motor.runner import Runner
        desk = FakeDesk(page("Form", (60, 100, "Şehir", 40), (250, 140, FIELD_TR, 420, "Şehir", "Şehir")))
        runner = Runner(desk)
        runner.look()
        runner.run([parse_line('click "Şehir"'), parse_line('type "Ankara"')])
        (sent,) = [p for c, p in desk.sent if c == "desktop.click"]
        self.assertEqual((sent["x"], sent["y"]), (250, 140))


if __name__ == "__main__":
    unittest.main()
