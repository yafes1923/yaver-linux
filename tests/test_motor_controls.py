"""What the program itself says about its controls, laid over the words read on the screen."""
import unittest

from yaver_linux.motor.controls import FRAME_TR, frame_named, Control, merged, tree_of
from yaver_linux.motor.fields import FIELD_TR

FRAME = (100, 50, 800, 630)  # a title bar of 30 above an inside of 800 x 600
SIZE = (800, 600)


def button(x, y, name, w=80, h=30, role="push button", **more):
    return Control(x, y, w, h, name, role, **more)


class MergedTest(unittest.TestCase):
    def test_an_icon_gets_its_name_and_its_place_below_the_title_bar(self):
        out = merged([(180, 95, "Dosya", 40), (280, 95, "Düzen", 40)], FRAME, SIZE,
                     [button(40, 0, "Dosya"), button(140, 0, "Düzen"), button(700, 0, "Menüyü Aç", w=30)])
        self.assertIn((815, 95, "Menüyü Aç", 30, "simge", "Menüyü Aç"), out)

    def test_a_tree_that_does_not_fit_the_words_is_not_used(self):
        lines = [(180, 95, "Dosya", 40), (280, 95, "Düzen", 40)]
        self.assertEqual(merged(lines, FRAME, SIZE, [button(400, 300, "Dosya"), button(500, 300, "Düzen"), button(10, 10, "Sil", w=20)]), lines)

    def test_a_switch_says_whether_it_is_on(self):
        out = merged([(200, 200, "Animasyonlar", 90)], FRAME, SIZE, [button(20, 100, "Animasyonlar", w=300, role="check box", on=True)])
        self.assertEqual(out[0][4:], ("açık", "Animasyonlar"))

    def test_the_name_of_the_program_goes_along_when_the_words_differ(self):
        out = merged([(180, 95, "Tamam", 40)], FRAME, SIZE, [button(40, 0, "Dosyayı sil")])
        self.assertEqual(out[0][5], "Dosyayı sil")

    def test_two_buttons_read_as_one_line_are_two_again(self):
        out = merged([(260, 95, "Kopyala Yapıştır", 200)], FRAME, SIZE, [button(60, 0, "Kopyala", w=90), button(160, 0, "Yapıştır", w=90)])
        self.assertEqual([line[2] for line in out], ["Kopyala", "Yapıştır"])
        self.assertNotIn("simge", out[0][4])

    def test_an_empty_field_has_its_label(self):
        out = merged([(130, 200, "Ad", 20)], FRAME, SIZE, [Control(100, 105, 200, 30, "Klasör adı", "field", empty=True)])
        self.assertIn((300, 200, FIELD_TR, 200, "Klasör adı", "Klasör adı"), out)

    def test_the_face_of_a_button_is_no_empty_field(self):
        out = merged([(300, 50, "Dosya", 40), (400, 50, "Düzen", 40), (300, 200, FIELD_TR, 60)], (0, 0, 800, 600), (800, 600),
                     [button(280, 40, "Dosya", 40, 20), button(380, 40, "Düzen", 40, 20), button(260, 180, "Topla", 80, 40)])
        self.assertEqual([line[2] for line in out], ["Dosya", "Düzen", "Topla"])

    def test_the_corner_of_a_window_is_no_key_of_the_program(self):
        lines = frame_named([(1282, 306, "√^×", 50), (1000, 307, "KCalc", 40), (1210, 306, "×", 12), (1200, 500, "×", 12)], (680, 292, 640, 508))
        self.assertEqual([line[2] for line in lines], [FRAME_TR, "KCalc", FRAME_TR, "×"])


class Bridge:
    """A program with one window: a shown button, a hidden one, a password field and a sheet with too many cells."""
    refuse_app = None
    SHOWN = [1 << 8 | 1 << 24 | 1 << 25 | 1 << 30, 0]
    TREE = {"/win": ("frame", "Belge", ["/a", "/b", "/c", "/d"]), "/a": ("push button", "Kaydet", []), "/b": ("push button", "Gizli", []),
            "/c": ("password text", "Parola", []), "/d": ("table", "Tablo", ["/e"]), "/e": ("table cell", "A1", [])}

    def __init__(self):
        self.asked = []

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

    def get_extents(self, bus, path):
        return {"x": 0, "y": 0, "width": 800, "height": 600} if path == "/win" else {"x": 10, "y": 10, "width": 50, "height": 20}


class TreeTest(unittest.TestCase):
    def test_only_what_shows_is_read_and_never_a_password_field(self):
        bridge = Bridge()
        size, found = tree_of(bridge, {"pid": 7, "title": "Belge"})
        self.assertEqual((size, [c.name for c in found]), (SIZE, ["Kaydet"]))
        self.assertNotIn("/d", bridge.asked)  # a sheet is not walked cell by cell

    def test_another_process_with_the_same_title_is_not_read(self):
        self.assertEqual(tree_of(Bridge(), {"pid": 99, "title": "Belge"}), ((0, 0), []))


if __name__ == "__main__":
    unittest.main()
