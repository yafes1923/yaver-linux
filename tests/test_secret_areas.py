"""A picture or a line of the screen goes to a model without passwords, card numbers and keys."""
import unittest
from unittest.mock import patch

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage

from yaver_linux.agent import secret_areas
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.sensitive_text import beside_a_label

KEY = "sk-proj-abcdefghij0123456789"
WINDOW = {"window_id": 3, "pid": 7, "title": "Belge", "app_id": "belge", "bounds": {"x": 100, "y": 50, "width": 800, "height": 600}, "on_this_desktop": True}


def picture(width=1000, height=700, kind="PNG"):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    out = QBuffer()
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(out, kind)
    return bytes(out.data())


def dark(raw, x, y):
    return QImage.fromData(raw).pixelColor(x, y).lightness() < 40


class Bridge:
    """A minimal AT-SPI test double for secret field scanning."""
    refuse_app = None
    SHOWN = [1 << 8 | 1 << 24 | 1 << 25 | 1 << 30, 0]
    TREE = {"/win": ("frame", "Belge", ["/a", "/b", "/c", "/d"]), "/a": ("push button", "Kaydet", []), "/b": ("push button", "Gizli", []),
            "/c": ("password text", "Parola", []), "/d": ("table", "Tablo", ["/e"]), "/e": ("table cell", "A1", [])}

    def __init__(self):
        self.asked, self.read = [], []

    def list_applications(self, cancel_event=None):
        return [{"bus_name": ":1.1", "path": "/root", "name": "baska"}, {"bus_name": ":1.2", "path": "/root", "name": "belge"}]

    def _check_not_auth_app(self, name):
        pass

    def _call_qt(self, bus, path, iface, method, args=None, timeout_ms=0):
        if method == "GetConnectionUnixProcessID":
            return True, 7 if args == [":1.2"] else 8
        return True, [1 << 8, 0] if path == "/b" else self.SHOWN

    def _get_children(self, bus, path):
        self.asked.append(path)
        return [(bus, p) for p in (["/win"] if path == "/root" else self.TREE[path][2])]

    def _get_role(self, bus, path):
        return self.TREE[path][0]

    def _get_prop(self, bus, path, iface, prop):
        return {"Name": self.TREE[path][1], "ChildCount": 10**9 if path == "/d" else len(self.TREE[path][2])}.get(prop, "")

    def _get_text(self, bus, path, limit):
        return ""

    def read_many(self, questions):
        ask = {"state": lambda b, p: self._call_qt(b, p, "", "GetState")[1], "role": self._get_role, "children": self._get_children, "extents": self.get_extents,
               "name": lambda b, p: self._get_prop(b, p, "", "Name"), "description": lambda b, p: self._get_prop(b, p, "", "Description"),
               "count": lambda b, p: self._get_prop(b, p, "", "ChildCount"), "text": lambda b, p: self._get_text(b, p, 40),
               "size": lambda b, p: len(getattr(self, "texts", {}).get(p, "")), "whole text": lambda b, p: getattr(self, "texts", {}).get(p, "")}
        self.read += [(path, what) for _bus, path, what in questions]
        return [ask[what](bus, path) for bus, path, what in questions]

    def get_extents(self, bus, path):
        return {"x": 0, "y": 0, "width": 800, "height": 600} if path == "/win" else {"x": 10, "y": 10, "width": 50, "height": 20}


class Tree(Bridge):
    TREE = {"/win": ("frame", "Belge", ["/a", "/p", "/k", "/n"]), "/a": ("push button", "Parolayı göster", []), "/p": ("password text", "", []),
            "/k": ("text", "Kart numarası", []), "/n": ("text", "Ad", [])}
    PLACES = {"/win": (0, 0, 800, 600), "/a": (300, 100, 80, 20), "/p": (20, 100, 200, 24), "/k": (20, 200, 200, 24), "/n": (20, 300, 200, 24)}

    def get_extents(self, bus, path):
        return dict(zip(("x", "y", "width", "height"), self.PLACES[path]))

    def _process_of(self, app):
        return 7 if app["bus_name"] == ":1.2" else 8

    def title_bar(self, top, frame):
        return 0, 0


def backend(bridge, windows=(WINDOW,), words=(0, {}, [])):
    made = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
    made.atspi_bridge, made._shown, made._secret_words = bridge, None, words
    made._list_windows_raw = lambda: (True, [dict(w) for w in windows])
    made.focused_window = lambda **_k: {"ok": True, "window": dict(windows[0])}
    return made


class FieldsTest(unittest.TestCase):
    def test_password_and_card_fields_are_found_but_not_buttons_or_names(self):
        found, whole = secret_areas.fields_in(Tree(), WINDOW)
        self.assertEqual((found, whole), ([(120, 150, 200, 24), (120, 250, 200, 24)], True))

    def test_the_text_of_a_field_is_never_asked_for(self):
        bridge = Tree()
        secret_areas.fields_in(bridge, WINDOW)
        self.assertFalse([what for _path, what in bridge.read if "text" in what])

    def test_names(self):
        for name in ("Parola", "Şifreniz", "Password", "PIN", "CVV", "Kart numarası", "Güvenlik kodu", "API key", "Doğrulama kodu"):
            self.assertTrue(secret_areas.names_a_secret(name), name)
        for name in ("Ad", "Şifreleme türü", "Şehir", "Pinterest", "Kartvizit", "Posta kodu", "Passat"):
            self.assertFalse(secret_areas.names_a_secret(name), name)


class PictureTest(unittest.TestCase):
    def test_secret_fields_are_black_and_the_rest_stays(self):
        for kind in ("PNG", "JPG", "BMP"):
            raw = picture(kind=kind)
            given = backend(Tree())._for_model(raw, (1000, 700), (0, 0))
            self.assertTrue(dark(given, 200, 160) and dark(given, 200, 262), kind)
            self.assertFalse(dark(given, 200, 362) or dark(given, 440, 160), kind)

    def test_a_scaled_and_moved_screen(self):
        given = backend(Tree())._for_model(picture(2000, 1400), (1000, 700), (100, 50))
        self.assertTrue(dark(given, 2 * 100, 2 * 110))
        self.assertFalse(dark(given, 2 * 200, 2 * 310))

    def test_nothing_secret_gives_the_same_bytes(self):
        bridge, raw = Tree(), picture()
        bridge.TREE = {"/win": ("frame", "Belge", ["/n"]), "/n": ("text", "Ad", [])}
        self.assertIs(backend(bridge)._for_model(raw, (1000, 700), (0, 0)), raw)

    def test_a_window_behind_is_looked_at_too(self):
        front = {**WINDOW, "window_id": 9, "pid": 99, "title": "Başka", "stacking": 5}
        self.assertTrue(dark(backend(Tree(), (front, WINDOW))._for_model(picture(), (1000, 700), (0, 0)), 200, 160))

    def test_a_picture_that_cannot_be_painted_is_not_given(self):
        made = backend(Tree())
        made._painted = lambda *_a: None
        with self.assertRaises(Exception):
            made._for_model(picture(), (1000, 700), (0, 0))

    def test_a_key_among_the_words_read_is_painted_where_it_stood(self):
        made = backend(None)
        made.note_secrets(WINDOW, [(300, 400, 260, 20, KEY), (300, 500, 90, 20, "Merhaba")])
        self.assertEqual(made._secret_words[2], [(300, 400, 260, 20)])
        made._looks_as_read = lambda *_a: True
        given = made._for_model(picture(), (1000, 700), (0, 0))
        self.assertTrue(dark(given, 400, 410))
        self.assertFalse(dark(given, 320, 510))

    def test_a_key_that_moved_is_looked_for_again(self):
        made = backend(None)
        made.note_secrets(WINDOW, [(300, 400, 260, 20, KEY)])
        again = {"items": [{"text": KEY, "box": [[300, 200], [560, 200], [560, 220], [300, 220]]}]}
        with patch("yaver_linux.agent.ocr.extract_text_from_png", return_value=again):
            given = made._for_model(picture(), (1000, 700), (0, 0))
        self.assertTrue(dark(given, 400, 210))


class WordsTest(unittest.TestCase):
    def test_words_in_finds_secrets_and_neighbour_values_not_buttons(self):
        boxes = secret_areas.words_in([
            (30, 90, 60, 20, "Parola"),
            (30, 125, 120, 20, "cokgizli-4711"),
            (300, 90, 60, 20, "Göster"),
            (30, 190, 60, 20, "Ad"),
            (30, 225, 80, 20, "ayse-1"),
            (30, 300, 260, 20, KEY),
        ])
        self.assertEqual(boxes, [(30, 125, 120, 20), (30, 300, 260, 20)])

    def test_only_a_value_beside_the_label_counts(self):
        self.assertTrue(beside_a_label("Parola:", "x7!kQ92"))
        for label, value in (("Parola", "Göster"), ("Ad", "x7!kQ92"), ("Parola", "en az 8 karakter")):
            self.assertFalse(beside_a_label(label, value), (label, value))


if __name__ == "__main__":
    unittest.main()
