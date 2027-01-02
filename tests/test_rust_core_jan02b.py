"""File name search and Turkish text: Rust and Python must give the same answer (2027-01-02)."""
from __future__ import annotations

import os
import random
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux import _native
from yaver_linux.agent import files
from yaver_linux.learning import turkish_nlp

LETTERS = "abcdeghiklmnorstuyzABCDEGIKLMNORSTUYZçğıöşüÇĞİÖŞÜ0123456789 _-. "
ODD = "ßéñÅK\u017fﬁ漢字🙂\u0307\u0308\u0327\u0345\u200d\u00a0’—Σς"


def python_only(call, *args):
    with patch.object(_native, "_LIB", None), patch.object(_native, "_LOADED", True):
        return call(*args)


@unittest.skipUnless(_native.is_available(), "Rust library is not built")
class ParityTests(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(20270102)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def word(self, low=1, high=12, odd=0.05):
        return "".join(self.rng.choice(ODD if self.rng.random() < odd else LETTERS) for _ in range(self.rng.randint(low, high)))

    def same(self, call, *args):
        native, plain = call(*args), python_only(call, *args)
        self.assertEqual(native, plain, args)
        return native

    def find(self, query, limit=40, root=None, cancelled=lambda: False):
        needle = query.strip().casefold()
        return self.same(files._find_names, str(root or self.root), needle, files._find_key(needle).split(), limit, cancelled)

    def test_every_code_point_folds_the_same(self):
        for first in range(0, 0x110000, 4096):
            self.same(turkish_nlp.tokenize_turkish, "".join(f"a{chr(c)}b{c:x} " for c in range(first, first + 4096)))

    def test_random_and_turkish_text(self):
        known = [*turkish_nlp._TR_SUFFIXES, *turkish_nlp._TR_STOPWORDS]
        for _ in range(1500):
            self.same(turkish_nlp.tokenize_turkish, " ".join(
                self.word() + self.rng.choice(["", self.rng.choice(known)]) for _ in range(self.rng.randint(0, 12))))
        for text in ("", None, 0, 42, "\0", "a\0b", "\udcff x", "ğ" * 200_000, "Dosyalarından " * 5_000, "kalemler kalem"):
            self.same(turkish_nlp.tokenize_turkish, text)

    def test_both_tables_are_the_same(self):
        source = (Path(__file__).parents[1] / "rust/yaver_core/src/turkish_nlp.rs").read_text(encoding="utf-8")
        tables = [re.findall(r'"(\w+)"', part.split("];")[0]) for part in source.split("= &[")[1:]]
        self.assertEqual(tables, [list(turkish_nlp._TR_SUFFIXES), sorted(turkish_nlp._TR_STOPWORDS)])
        ends = [stem + suffix for stem in ("ab", "abc", "kalem", "kitag") for suffix in turkish_nlp._TR_SUFFIXES]
        for word in ends:
            self.same(turkish_nlp.tokenize_turkish, word)
        pairs = {a + b for a in "abcdefghijklmnopqrstuvwxyz" for b in "abcdefghijklmnopqrstuvwxyz"}
        left = self.same(turkish_nlp.tokenize_turkish, " ".join(sorted(pairs | turkish_nlp._TR_STOPWORDS)))
        self.assertFalse(turkish_nlp._TR_STOPWORDS & set(left))

    def test_every_letter_in_a_file_name(self):
        """Letters Rust folds itself and those it hands back to Python, each against the real tables."""
        for c in [*range(1, 0x250), *map(ord, ODD)]:
            if chr(c) != "/":
                (self.root / f"x{chr(c)}y").touch()
        for c in [*range(1, 0x250), *map(ord, ODD)]:
            self.find(f"x{chr(c)}y", 500)

    def test_random_trees(self):
        names = []
        for _ in range(8):
            base = self.root / f"t{_}"
            folders = [base]
            base.mkdir()
            for _ in range(150):
                name = self.word().replace("\0", "").strip("/") or "x"
                path = self.rng.choice(folders) / self.rng.choice([name, name, "build", "node_modules"])
                if os.path.lexists(path) or path.name in (".", ".."):
                    continue
                kind = self.rng.random()
                if kind < 0.4:
                    path.mkdir()
                    folders.append(path)
                elif kind < 0.5:
                    path.symlink_to(self.rng.choice([base, "/", "yok"]))
                else:
                    path.touch()
                names.append(path.name)
            for _ in range(60):
                picked = self.rng.choice(names)
                cut = self.rng.randint(0, len(picked) - 1)
                query = self.rng.choice([picked, picked[cut:cut + 3], picked.upper(), " ".join(reversed(picked.split())), self.word(1, 3)])
                if query.strip():
                    self.find(query, self.rng.choice([1, 3, 40]), base)

    def test_undecodable_unreadable_and_special_entries(self):
        for raw in (b"rapor-\xff.txt", b"rapor-\xc3.txt", b"rapor-\xed\xa0\x80", b"rapor\n\"\\x", "rapor-\ue000".encode(), "rapor-漢".encode()):
            Path(os.fsdecode(os.fsencode(self.root) + b"/" + raw)).touch()
        odd_dir = Path(os.fsdecode(os.fsencode(self.root) + b"/\xfeklasor"))
        odd_dir.mkdir()
        (odd_dir / "rapor").touch()
        closed = self.root / "kapali"
        closed.mkdir()
        (closed / "rapor").touch()
        closed.chmod(0)
        self.addCleanup(closed.chmod, 0o700)
        os.mkfifo(self.root / "rapor-boru")
        (self.root / ".rapor").touch()
        (self.root / "rapor-bag").symlink_to("/etc")
        found = [path for path, _ in self.find("rapor")["found"]]
        self.assertEqual(len(found), 8)
        self.assertTrue(all(os.path.lexists(path) for path in found))
        self.assertEqual(self.find("rapor", root=odd_dir)["scanned"], 1)  # a base that is no UTF-8 is left to Python
        self.assertEqual(self.find("rapor", root=self.root / "yok")["found"], [])
        self.assertEqual(self.find("yok-boyle")["found"], [])

    def test_words_in_text_never_differs_from_python(self):
        def fold(value):
            return value.replace("İ", "i").casefold().replace("ı", "i")
        known = 0
        for c in [*range(0xD800), *range(0xE000, 0x20000)]:
            text = f"1{chr(c)}2"
            held = _native.words_in_text(text.encode(), [fold(text), "12"])
            if held is not None:
                known += 1
                self.assertEqual(held, [True, "12" in fold(text)], hex(c))
        self.assertGreater(known, 4000)
        for _ in range(3000):
            text = " ".join(self.word(odd=0.005) for _ in range(20))
            words = [fold(w) for w in [text[5:9], self.word(1, 2), *text.split()[:3]]]
            held = _native.words_in_text(text.encode(), words)
            if held is not None:
                self.assertEqual(held, [w in fold(text) for w in words])

    def test_search_text_gives_the_same_answer(self):
        service = files.FileOperationService(self.root)
        for i in range(60):
            lines = [" ".join(self.word(odd=0.01) for _ in range(6)) for _ in range(20)]
            (self.root / f"d{i:02}.txt").write_text("\n".join(lines), encoding="utf-8")
        (self.root / "bos.txt").touch()
        (self.root / "ikili.bin").write_bytes("IŞIK\0".encode())
        (self.root / "bozuk.txt").write_bytes(b"\xff ISIK")
        (self.root / "turkce.txt").write_text("Kapı IŞIKLI\r\nİSTANBUL — Straße\nson", encoding="utf-8")
        (self.root / "buyuk.txt").write_text("Ağaç kökü\n" * 130_000, encoding="utf-8")
        (self.root / "bag.txt").symlink_to("turkce.txt")
        for query in ("ışık", "IŞIK", "isik", "istanbul", "STRASSE", "straße", "son kapı", "yok kapı", "kök", "a", "Ğ", "—", "ı", "bulunmaz"):
            for sensitive in (False, True):
                call = lambda: service.search_text(query, case_sensitive=sensitive)
                with patch.object(files.time, "monotonic", return_value=0.0):  # no cut by the clock in either
                    self.same(call)

    def test_limits_and_cancel(self):
        for i in range(300):
            (self.root / f"k{i:03}").mkdir()
            (self.root / f"k{i:03}" / "dosya.txt").touch()
        self.assertEqual(len(self.find("dosya", 7)["found"]), 7)
        with patch.object(files, "MAX_FIND_ENTRIES", 100):
            self.assertFalse(self.find("yok")["complete"])
        with patch.object(files, "FIND_SECONDS", 0.0):
            self.assertFalse(self.find("yok")["complete"])
        self.assertTrue(self.find("yok", cancelled=lambda: True)["cancelled"])
        stop = threading.Event()
        stop.set()
        service = files.FileOperationService.__new__(type("S", (files.FileOperationService,), {"root": self.root}))
        self.assertEqual(service.find_files("dosya", cancel_event=stop)["error"], "Dosya araması iptal edildi.")
        self.assertEqual(self.same(service.find_files, "dosya")["scanned"], 340)  # 300 folders, then enough matches
        self.assertEqual(self.same(service.find_files, "yok")["scanned"], 600)


if __name__ == "__main__":
    unittest.main()
