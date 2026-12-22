"""Ortak ekran okuması: yalnız değişen yer yeniden okunur; okunan yer değiştiyse tıklanmaz."""
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np
from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.screen_diff import changed_regions, gray, same_place

W, H = 800, 600
WINDOW = {"window_id": 7, "app_id": "brave", "title": "Forum", "bounds": {"x": 0, "y": 0, "width": W, "height": H}}


def screen(*blocks, back="white"):
    """Blocks of stripes stand for words: (x, y, w)."""
    image = QImage(W, H, QImage.Format.Format_RGB32)
    image.fill(QColor(back))
    painter = QPainter(image)
    for x, y, w in blocks:
        for i in range(0, w, 6):
            painter.fillRect(QRect(x + i, y, 3, 14), Qt.GlobalColor.black)
    painter.end()
    return image


def png(image):
    data = QBuffer()
    data.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(data, "PNG")
    return bytes(data.data())


class Fake(DesktopBackendAdapter):
    native_windows = False

    def __init__(self, image):
        self.image, self.read_sizes = image, []
        self._lock, self._last_raw_frame = threading.RLock(), None
        self.portal_session = SimpleNamespace(active=True, generation=1)
        self.portal_input = SimpleNamespace(_stream_position=(0, 0))
        self._last_observed_window_title = {}

    def _acquire_authorized_raw_frame(self, **_k):
        return {"ok": True, "raw_bytes": png(self.image), "logical_size": (W, H), "monitor_pos": (0, 0)}

    def recognise(self, data, **_k):
        """A stand-in recogniser: one "line" per separate row of stripes."""
        image = QImage.fromData(data)
        self.read_sizes.append((image.width(), image.height()))
        dark = gray(image) < 90
        rows, items, start = dark.any(axis=1), [], None
        for y in range(len(rows) + 1):
            on = y < len(rows) and rows[y]
            if on and start is None:
                start = y
            elif not on and start is not None:
                xs = np.flatnonzero(dark[start:y].any(axis=0))
                a, b = int(xs[0]), int(xs[-1]) + 1
                items.append({"text": f"w{b - a}", "score": 0.9, "box": [[a, start], [b, start], [b, y], [a, y]]})
                start = None
        return {"ok": True, "items": items}

    def lines(self):
        with mock.patch("yaver_linux.agent.ocr.extract_text_from_png", side_effect=self.recognise):
            items, _place, _look = self._read_window(WINDOW)
        return sorted((i["text"], i["box"][0][0], i["box"][0][1]) for i in items)


class ReadingTests(unittest.TestCase):
    def test_the_same_screen_is_not_read_twice(self):
        b = Fake(screen((50, 50, 60), (50, 300, 90)))
        first = b.lines()
        self.assertEqual((b.lines(), len(b.read_sizes)), (first, 1))

    def test_only_the_changed_part_is_read_and_the_result_is_that_of_a_full_reading(self):
        b = Fake(screen((50, 50, 60), (50, 300, 90), (400, 420, 120)))
        b.lines()
        for blocks in (((50, 50, 60), (50, 300, 90), (400, 420, 150)),          # one line grew
                       ((50, 50, 60), (400, 420, 150)),                         # one went away
                       ((50, 50, 60), (400, 420, 150), (100, 500, 30), (600, 100, 48))):  # two came
            b.image = screen(*blocks)
            got = b.lines()
            self.assertLess(max(w * h for w, h in b.read_sizes[1:]), W * H * 0.2)
            self.assertEqual(got, Fake(b.image).lines())

    def test_a_line_overlooked_in_a_small_part_is_kept_while_its_pixels_are_the_same(self):
        class Overlooks(Fake):
            def recognise(self, data, **k):
                got = super().recognise(data, **k)
                if len(self.read_sizes) > 1:
                    got["items"] = [i for i in got["items"] if i["text"] != "w93"]  # the button below the field
                return got
        b = Overlooks(screen((50, 50, 60), (50, 330, 96)))
        self.assertIn("w93", [text for text, *_ in b.lines()])
        b.image = screen((50, 50, 60), (50, 300, 120), (50, 330, 96))  # words came right above it
        self.assertEqual([text for text, *_ in b.lines()].count("w93"), 1)
        b.image = screen((50, 50, 60), (50, 300, 120))  # and one that really went is gone
        self.assertNotIn("w93", [text for text, *_ in b.lines()])

    def test_a_scrolled_page_is_moved_not_read_again(self):
        page = [(260 + 7 * i % 90, 20 + 34 * i, 60 + 24 * (i % 7)) for i in range(40)]
        side = [(20, 100 + 30 * i, 36) for i in range(5)]  # a menu that stays

        def at(top):
            return screen(*side, *((x, y - top, w) for x, y, w in page if -14 < y - top < H))
        b = Fake(at(0))
        with mock.patch("yaver_linux.agent.ocr.extract_text_from_png", side_effect=self.blocks(b)):
            self.items(b)
            for top in (120, 257, 90):
                b.read_sizes.clear()
                b.image = at(top)
                got = self.items(b)
                self.assertLess(sum(w * h for w, h in b.read_sizes), W * H * 0.6)
                whole = Fake(at(top))
                with mock.patch("yaver_linux.agent.ocr.extract_text_from_png", side_effect=self.blocks(whole)):
                    self.assertEqual(got, self.items(whole))

    @staticmethod
    def items(b):
        return sorted((i["text"], i["box"][0][0], i["box"][0][1]) for i in b._read_window(WINDOW)[0])

    @staticmethod
    def blocks(b):
        def split(data, **_k):
            image, out = QImage.fromData(data), []
            b.read_sizes.append((image.width(), image.height()))
            dark = gray(image) < 90
            for a, z in ((0, 200), (200, image.width())) if image.width() == W else ((0, image.width()),):
                for i in b.recognise(png(image.copy(a, 0, z - a, image.height())))["items"] if dark[:, a:z].any() else []:
                    b.read_sizes.pop()
                    out.append({**i, "box": [[x + a, y] for x, y in i["box"]]})
                    b.read_sizes.append((0, 0))
            return {"ok": True, "items": out}
        return split

    def test_another_page_or_window_is_read_whole(self):
        b = Fake(screen((50, 50, 60)))
        b.lines()
        b.image = screen((50, 50, 60), back="lightblue")
        b.lines()
        self.assertEqual(b.read_sizes[-1], (W, H))

    def test_regions(self):
        old = np.zeros((200, 300), np.uint8)
        new = old.copy()
        self.assertEqual(changed_regions(old, new, []), [])
        new[100, 150] = 200
        (region,), line = changed_regions(old, new, [(20, 95, 160, 110)]), (20, 95, 160, 110)
        self.assertTrue(region[0] <= line[0] and region[1] <= line[1] and region[2] >= line[2] and region[3] >= line[3])
        self.assertIsNone(changed_regions(old, new[:-1], []))


class AimTests(unittest.TestCase):
    RECT = [50, 48, 60, 18]

    def aimed(self, before, after):
        b = Fake(before)
        b.lines()
        look, b.image = b._look, after
        return b._stale_target((self.RECT, look), 80, 57)

    def test_a_moved_or_covered_target_is_not_clicked(self):
        before = screen((50, 50, 60))
        self.assertEqual(self.aimed(before, before), "")
        self.assertEqual(self.aimed(before, screen((50, 50, 60), (300, 400, 90))), "")
        for after in (screen((50, 58, 60)), screen(), screen((53, 50, 60))):
            self.assertIn("değişti", self.aimed(before, after))

    def test_a_shade_or_a_caret_is_not_a_change(self):
        a = gray(screen((50, 50, 60)))
        self.assertTrue(same_place(a, np.clip(a.astype(int) - 25, 0, 255).astype(np.uint8), 50, 48, 110, 66))
        empty, caret = np.full((40, 200), 250, np.uint8), np.full((40, 200), 250, np.uint8)
        caret[10:26, 60] = 0
        self.assertTrue(same_place(empty, caret, 0, 0, 200, 40))

    def test_a_place_the_model_saw_before_a_change_is_questioned_once_for_each_look(self):
        b = Fake(screen((50, 50, 60)))
        with mock.patch("yaver_linux.agent.ocr.extract_text_from_png", side_effect=b.recognise):
            b.focused_target = lambda *a, **k: dict(WINDOW)
            b._resolve_target_app = lambda a="": "brave"
            b.visible_text()
        self.assertEqual(b._stale_target(None, 80, 57), "")
        b.image = screen((50, 58, 60))
        self.assertIn("değişti", b._stale_target(None, 80, 57))
        self.assertIn("değişti", b._stale_target(None, 80, 57))  # nobody has looked again
        with mock.patch("yaver_linux.agent.ocr.extract_text_from_png", side_effect=b.recognise):
            b.visible_text()
        b.image = screen((50, 66, 60))
        self.assertEqual(b._stale_target(None, 80, 57), "")  # a video never holds still

    def test_the_place_is_found_again_when_it_moved_while_aiming(self):
        b = Fake(screen())
        tried = []
        b.click_target = lambda p, **k: dict(p, x=1, y=len(tried), coordinate_space="global")
        b.read_click_target = lambda *a: {}
        b.portal_click = lambda **k: tried.append(k["y"]) or ({"ok": True} if len(tried) > 1 else {"ok": False, "stale_target": True})
        self.assertTrue(b._click_call({"target_text": "Ara"}, None)["ok"])
        self.assertEqual(tried, [0, 1])


class AnswerTests(unittest.TestCase):
    """The answer to an input carries the words that changed; a picture only where words do not do."""

    def answer(self, lines, *, reacted=True, looked=0.0, given=None, **more):
        import time
        b = Fake(screen())
        b._settle_after_input = mock.Mock(return_value=reacted)
        b.visible_text = mock.Mock(return_value=lines)
        b.capture_authorized_screen = mock.Mock(return_value={"ok": True, "image_data_url": "data:", "fresh_image": True})
        b._text_given = time.monotonic() if given is None else given
        b._last_capture_mono = looked and time.monotonic() - looked
        return b._with_after_image({"ok": True, "summary": "Tıklandı."}, None, settle_s=0, **more), b

    def test_words_are_enough(self):
        got, b = self.answer(["1,2 Sonuçlar"])
        self.assertEqual((got["new_text"], "image_data_url" in got), (["1,2 Sonuçlar"], False))
        b.capture_authorized_screen.assert_not_called()

    def test_a_change_without_words_comes_as_a_picture(self):
        self.assertIn("image_data_url", self.answer([])[0])
        got, b = self.answer([], reacted=False)
        self.assertIn("tepki yok", got["summary"])
        b.capture_authorized_screen.assert_not_called()

    def test_who_works_from_pictures_gets_pictures(self):
        self.assertIn("image_data_url", self.answer(["1,2 Sonuçlar"], looked=10)[0])

    def test_nothing_is_added_when_the_model_is_not_working_on_the_screen(self):
        self.assertEqual(self.answer(["1,2 a"], given=0.0)[0], {"ok": True, "summary": "Tıklandı."})

    def test_an_opened_page_with_few_words_also_comes_as_a_picture(self):
        self.assertNotIn("image_data_url", self.answer([f"1,{i} satır" for i in range(9)], still="Açıldı.")[0])
        got, _b = self.answer(["1,2 a"], still="Açıldı.")
        self.assertTrue(got["image_data_url"] and got["visible_text"])

    def test_a_scroll_that_already_waited_does_not_wait_again(self):
        _got, b = self.answer(["1,2 a"], reacted=True)
        b._settle_after_input.assert_called_once()
        b._settle_after_input.reset_mock()
        b._with_after_image({"ok": True}, None, settle_s=0, **{"reacted": True})
        b._settle_after_input.assert_not_called()


class WarmTests(unittest.TestCase):
    def test_warming_returns_at_once_and_an_unused_reader_is_closed(self):
        from yaver_linux.agent.ocr import _IsolatedRapidOcrClient
        client, asked = _IsolatedRapidOcrClient(), threading.Event()
        client._ask = lambda request, **k: (asked.set(), self.assertEqual((request, k["idle_s"]), ({"op": "warm"}, 20.0)))
        client.warm()
        self.assertTrue(asked.wait(2))
        client._proc = mock.Mock(poll=lambda: None, stdin=None, stdout=None)
        client._close_locked = mock.Mock()
        client._last_used = 0.0
        client._idle_check(20.0)
        client._close_locked.assert_called_once()

    def test_less_free_memory_means_a_shorter_stay(self):
        from yaver_linux.agent.ocr import _IsolatedRapidOcrClient
        for free, want in ((8_000_000, 45.0), (900_000, 15.0)):
            with mock.patch("builtins.open", mock.mock_open(read_data=f"MemTotal: 1 kB\nMemAvailable: {free} kB\n")):
                self.assertEqual(_IsolatedRapidOcrClient()._idle_after(), want)


if __name__ == "__main__":
    unittest.main()
