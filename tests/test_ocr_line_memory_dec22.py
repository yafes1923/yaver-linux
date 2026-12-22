"""22 Aralık: değişmemiş ekranın yeniden okunması 3,1 saniye sürdü; satırların çoğu bir önceki kareyle aynıydı."""
import unittest
from types import SimpleNamespace

try:
    import numpy as np
except ImportError:
    np = None
from yaver_linux.agent.ocr_worker import LineMemory


@unittest.skipIf(np is None, "numpy yok")
class OcrLineMemory(unittest.TestCase):
    def setUp(self):
        self.read = []

        def recognizer(args):
            self.read.append(len(args.img))
            return SimpleNamespace(imgs=args.img, txts=tuple(str(int(im.flat[0])) for im in args.img),
                                   scores=tuple(0.9 for _ in args.img), word_results=(), elapse=0.1)
        self.memory = LineMemory(recognizer, limit=4)

    def lines(self, *values):
        return SimpleNamespace(img=[np.full((8, 20, 3), v, dtype=np.uint8) for v in values], return_word_box=False)

    def test_only_changed_lines_are_read_and_the_order_stays(self):
        self.assertEqual(self.memory(self.lines(1, 2, 3)).txts, ("1", "2", "3"))
        out = self.memory(self.lines(3, 9, 1))
        self.assertEqual((out.txts, len(out.scores), len(out.imgs)), (("3", "9", "1"), 3, 3))
        self.assertEqual(self.read, [3, 1])

    def test_the_same_text_twice_on_one_screen_and_a_bounded_memory(self):
        self.assertEqual(self.memory(self.lines(5, 5, 6, 7, 8, 9)).txts, ("5", "5", "6", "7", "8", "9"))
        self.assertLessEqual(len(self.memory._known), 4)

    def test_another_shape_with_the_same_bytes_is_another_line(self):
        a = SimpleNamespace(img=[np.full((8, 20, 3), 4, np.uint8)], return_word_box=False)
        b = SimpleNamespace(img=[np.full((20, 8, 3), 4, np.uint8)], return_word_box=False)
        self.memory(a); self.memory(b)
        self.assertEqual(self.read, [1, 1])


if __name__ == "__main__":
    unittest.main()
