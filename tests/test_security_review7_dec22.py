"""Seventh independent review (2026-12-22): ways a press reached the outside without a question, each found by reading the code."""
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QPoint

from test_bare_buttons_dec22 import BLUE, INK, Page
from test_gate_evidence_dec22 import APP, WINDOW, backend, stops
from yaver_linux.agent import desktop_backend
from yaver_linux.agent.effect import asked_for, press_boundary

CLS = next(c for c in vars(desktop_backend).values() if isinstance(c, type) and "_click_call" in c.__dict__)


class NameAtTheLastMomentTest(unittest.TestCase):
    def press(self, name, there, judged=None):
        clicked = []
        fake = SimpleNamespace(
            click_target=lambda p, **k: dict(p, x=5, y=5, coordinate_space="global"), read_click_target=lambda cap, p: there,
            visible_text=lambda **k: [], portal_click=lambda **k: clicked.append(k) or {"ok": True})
        if judged:
            fake._judged = judged
        fake._click_once = lambda p, cancel: CLS._click_once(fake, p, cancel)
        CLS._click_call(fake, {"target_text": name}, None)
        return bool(clicked)

    def test_on_a_written_page(self):
        def page(button):
            return {"label": button.split()[-1], "button": button, "typed": True, "editor": False}
        self.assertFalse(self.press("Devam", page("Kaydet ve devam et")))
        self.assertFalse(self.press("Gönderi", page("Gönder")))
        self.assertFalse(self.press("Kaydet", page("Kaydet ve yayınla")))
        self.assertFalse(self.press("Kaydet", page("Kaydet ve bitir")))
        self.assertTrue(self.press("Kaydet", page("Kaydet")))
        self.assertTrue(self.press("Devam", page("Devam")))

    def test_what_the_gate_has_already_judged_is_pressed(self):
        there = {"label": "Kaydet", "button": "Kaydet ve bitir", "typed": True}
        self.assertTrue(self.press("Kaydet", there, judged=("Kaydet", "Kaydet ve bitir")))
        self.assertFalse(self.press("Kaydet", there, judged=("Başka", "Kaydet ve bitir")))


class AskedForTest(unittest.TestCase):
    def test_writing_something_is_not_handing_it_over(self):
        for name, said in (("Konu Oluştur", "Forumda yeni konu için bir taslak oluştur"), ("Ekle", "Yorumuma şu cümleyi ekle: selam"),
                           ("Create", "create a draft for the new thread"), ("Yanıt yaz", "bu konuya bir yanıt yaz ama taslak kalsın"),
                           ("Gönder", "göndermeden önce bana göster, taslak kalsın")):
            self.assertFalse(asked_for(name, said), name)
            self.assertIsNotNone(press_boundary({}, {"label": name, "button": name, "typed": True}, said), name)

    def test_asked_for_by_name(self):
        for name, said in (("Kaydet", "formu kaydet"), ("Save", "formu kaydet"), ("Save changes", "değişiklikleri kaydet"), ("Kaydet", "save it"),
                           ("Kaydet ve kapat", "kaydet"), ("Taslağı kaydet", "taslağı kaydet"), ("Ekle", "takvime toplantı ekle"),
                           ("Apply", "ayarı uygula")):
            self.assertTrue(asked_for(name, said), f"{name} / {said}")
        for name, said in (("Kaydet ve yayınla", "kaydet"), ("Save", "kaydetme"), ("Send", "kaydet")):
            self.assertFalse(asked_for(name, said), f"{name} / {said}")

    def test_a_topic_button_on_a_page_that_is_not_called_an_editor(self):
        seen = {"label": "Oluştur", "button": "Konu Oluştur", "typed": True, "editor": False}
        self.assertEqual(press_boundary({}, seen, "formu doldur").kind, "publish")


class SignInAFieldTest(unittest.TestCase):
    def message_box(self):
        page = Page()
        page.frame(100, 600, 420, 44)
        page.p.setBrush(BLUE)
        page.p.drawPolygon([QPoint(486, 612), QPoint(508, 622), QPoint(486, 632)])
        return page

    def test_a_send_sign_inside_the_message_box(self):
        self.assertTrue(self.message_box().asks((494, 622)))

    def test_the_arrow_of_a_list_stays_free(self):
        page = Page()
        page.frame(100, 600, 420, 44)
        page.p.setBrush(INK)
        page.p.drawPolygon([QPoint(490, 619), QPoint(502, 619), QPoint(496, 626)])
        self.assertFalse(page.asks((496, 621)))


class OwnTextTest(unittest.TestCase):
    def test_a_button_whose_name_is_part_of_a_word(self):
        page = Page()
        self.assertTrue(page.asks(page.words("Ekle", 300, 400), typed=("Eklenti ayarları kayboluyor",)))
        page = Page()
        self.assertFalse(page.asks(page.words("ayarları kayboluyor", 300, 400, INK), typed=("Eklenti ayarları kayboluyor",)))


class PageShortcutTest(unittest.TestCase):
    def test_a_shortcut_of_the_page(self):
        b = backend()
        self.assertFalse(stops(b, "desktop.press_key", {"key": "alt+s"}))
        b.portal_type_text(text="Ada", app_id=APP)
        for key in ("alt+s", "Alt+Shift+S", "alt + 1"):
            self.assertTrue(stops(b, "desktop.press_key", {"key": key}), key)
        for key in ("alt+d", "alt+left", "ctrl+c", "s", "alt+tab"):
            self.assertFalse(stops(b, "desktop.press_key", {"key": key}), key)


class ControlTakenAwayTest(unittest.TestCase):
    def test_the_backend_comes_back_without_the_input_devices(self):
        from yaver_linux.actions import screen_share
        from yaver_linux.security import Mode
        cls = next(c for c in vars(screen_share).values() if isinstance(c, type) and "_backend_lost" in c.__dict__)
        fake = SimpleNamespace(active=True, control_active=True, _requested_mode=Mode.ROOT, source_label=lambda: "ekran",
                               controlChanged=mock.Mock(), changed=mock.Mock(), control_revoked=False, pending=False, generation=4, request=mock.Mock())
        fake._mode_again = Mode.ROOT  # the backend was lost with control on, and the owner changes the mode while it is waited for
        cls.disable_control(fake, "Mod Sadece Öneri oldu", user_initiated=False)
        fake.active = False
        cls._take_up_again(fake, 4, "HDMI-A-1")
        self.assertEqual(fake.request.call_args.args[0], Mode.ADVICE)

    def test_a_loss_after_the_mode_was_changed(self):
        from yaver_linux.actions import screen_share
        from yaver_linux.security import Mode
        cls = next(c for c in vars(screen_share).values() if isinstance(c, type) and "_backend_lost" in c.__dict__)
        for control, expected in ((False, Mode.ADVICE), (True, Mode.ROOT)):
            fake = SimpleNamespace(active=True, pending=False, locked=False, control_active=control, control_revoked=False, _requested_mode=Mode.ROOT,
                                   _selected_monitor="", _restored_at=-1000.0, has_saved_restore_token=lambda _m: True, stop=lambda: None,
                                   changed=mock.Mock(), generation=1)
            with mock.patch.object(screen_share.QTimer, "singleShot"):
                cls._backend_lost(fake)
            self.assertEqual(fake._mode_again, expected)


class SmallThingsTest(unittest.TestCase):
    def test_another_folder_keeps_its_decisions(self):
        from yaver_linux import knowledge_hub
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE excluded_documents (file_path TEXT)")
        db.executemany("INSERT INTO excluded_documents VALUES (?)", [("/n/Notlar_1/a",), ("/n/Notlar-1/a",), ("/n/notlar_1/b",), ("/n/Notlar_1",)])
        knowledge_hub.forget_exclusions(db, "/n/Notlar_1")
        self.assertEqual([r[0] for r in db.execute("SELECT file_path FROM excluded_documents")], ["/n/Notlar-1/a", "/n/notlar_1/b"])

    def test_a_browser_folder_that_was_there_is_checked_too(self):
        import sys
        sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
        import locked_browsers as lb
        with tempfile.TemporaryDirectory() as tmp:
            new, old, record = Path(tmp, "new"), Path(tmp, "old"), Path(tmp, "r.json")
            for root, text in ((new, "good"), (old, "changed")):
                (root / "chromium-1").mkdir(parents=True)
                (root / "chromium-1" / "chrome").write_text(text)
            record.write_text(json.dumps({"x": {"chromium-1": lb.digest(new / "chromium-1")}}))
            self.assertEqual(lb.place(new, old, record=record, machine="x"), 0)
            self.assertEqual((old / "chromium-1" / "chrome").read_text(), "good")


if __name__ == "__main__":
    unittest.main()
