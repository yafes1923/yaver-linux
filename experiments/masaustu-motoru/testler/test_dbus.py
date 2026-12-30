import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
from yk import dbus as D


class Tel(unittest.TestCase):
    def test_gidis_donus(self):
        for t, v in (("s", "ğüş€"), ("a(so)", [("a", "/b"), ("", "/")]), ("a{sv}", None), ("(ybnqiuxtd)", (1, True, -2, 3, -4, 5, -6, 7, .5)), ("ay", b"\0\1"), ("aai", [[1], [], [2, 3]]), ("a(yv)", None)):
            for kayma in range(8):
                b = bytearray(kayma)
                D.yaz(b, t, v if v is not None else ({"k": D.V("as", ["x"]), "l": D.V("(iiii)", (1, 2, 3, 4))} if "{" in t else [(1, D.V("o", "/x"))]))
                got, son = D.oku(bytes(b), kayma, t)
                self.assertEqual(son, len(b))
                self.assertEqual(got, v if v is not None else ({"k": ["x"], "l": (1, 2, 3, 4)} if "{" in t else [(1, "/x")]))

    def test_canli_yol(self):  # yalnız D-Bus arka plan sürecinin kendisine sorar
        y = D.oturum()
        self.assertTrue(y.ad.startswith(":"))
        s = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")
        r = y.cok([(*s, "NameHasOwner", "s", ("org.freedesktop.DBus",))] * 200 + [(*s, "YokBoyle")])
        self.assertEqual((r[:200], r[200]), ([[True]] * 200, None))
        with self.assertRaises(D.Hata):
            y.sor(*s, "YokBoyle")


unittest.main()
