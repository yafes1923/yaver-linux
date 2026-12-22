"""22 Aralık: forumun "yeni konu başlığı" alanı arama kutusu sanıldı; Enter formu gönderdi, yayını yalnız sitenin "mesaj boş"
uyarısı durdurdu. Tarayıcıda düz Enter, imlecin hangi alanda olduğuna göre gönderilir."""
import unittest
from unittest import mock

from yaver_linux.agent import desktop_backend as backend_module
from yaver_linux.agent.boundaries import _seen_boundary, field_kind, enter_press

PAGE = "Projeleriniz | Forum - Brave"


def item(text, x, y, width=None):
    w = width or 9 * len(text)
    return {"text": text, "box": [[x, y], [x + w, y], [x + w, y + 18], [x, y + 18]]}


class FieldKind(unittest.TestCase):
    def test_fields(self):
        for text, kind in (("Ara...", "search"), ("Search Reddit", "search"), ("Konu başlığı", "title"), ("Title*", "title"),
                           ("Mesajınız", "comment"), ("Yorumunu yaz", "comment"), ("Gövde metni", "message"), ("Ayarlar", "")):
            self.assertEqual(field_kind([item(text, 100, 100)], 300, 108), kind, text)

    def test_the_nearest_words_on_the_same_row_decide(self):
        row = [item("(Ön ek yok)", 20, 100), item("Konu başlığı", 140, 100), item("Ara", 900, 100), item("Arama", 140, 160)]
        self.assertEqual(field_kind(row, 260, 108), "title")
        self.assertEqual(field_kind(row, 915, 108), "search")

    def test_every_spelling_of_enter_is_recognised(self):
        for key, press in ((" Return ", "plain"), ("KP_Enter", "plain"), ("enter+enter", "plain"), ("shift+enter", "shift"),
                           ("ctrl+enter", "combo"), ("Control + Return", "combo"), ("meta+enter", "combo"), ("Tab", ""), ("", "")):
            self.assertEqual(enter_press(key), press, key)


class Enter(unittest.TestCase):
    def setUp(self):
        cls = next(c for c in vars(backend_module).values() if isinstance(c, type) and hasattr(c, "_enter_would_submit"))
        self.b = b = cls.__new__(cls)
        b._typed_pages, b._typed_text, b._typed_titles, b._typed_personal = {}, {}, {}, set()
        b._entry_kind, b._entry_click, b._entry_where, b.lookup_turn = "", None, (None, ""), False
        b.portal_session = None
        self.window = {"window_id": 7, "title": PAGE, "app_id": "brave-browser"}
        b.focused_target = lambda *a, **k: dict(self.window)
        b._resolve_target_app = lambda app="": app or self.window["app_id"]
        b._acquire_authorized_raw_frame = lambda **k: {"ok": True, "raw_bytes": b"now"}
        self.click_items, self.screen_items = [], []

    def click(self, *items):
        self.click_items = list(items)
        self.b._entry_kind = ""
        self.b._entry_click = {"frame": b"then", "x": 600, "y": 400, "scale": 1.0, "window_id": 7, "title": PAGE}

    def dispatch(self, action, *, precheck=None, **_):
        """The real dispatcher asks precheck last, after its own window and tab guards."""
        if precheck is not None and (why := precheck()):
            return {"ok": False, "error": why}
        self.sent.append(action)
        return {"ok": True}

    def refused(self):
        def read(png, *, crop_box=None, return_details=False):
            return {"items": self.click_items if png == b"then" else self.screen_items}
        with mock.patch("yaver_linux.agent.ocr.extract_text_from_png", read):
            return self.b._enter_would_submit("brave-browser", None)

    def test_a_title_field_never_gets_enter(self):
        self.click(item("Konu başlığı", 300, 18))
        self.assertIn("başlık/form alanında", self.refused())

    def test_a_search_box_does(self):
        self.screen_items = [item("Konu oluştur", 900, 700)]
        self.click(item("Ara...", 420, 18))
        self.assertEqual(self.refused(), "")

    def test_an_unknown_field_beside_a_publish_button_does_not(self):
        self.click(item("Linux", 420, 18))
        self.screen_items = [item("Konu oluştur", 900, 700)]
        self.assertIn("bilinmiyor", self.refused())
        self.screen_items = [item("Hava durumu", 900, 700)]
        self.assertEqual(self.refused(), "")

    def test_address_bar_and_text_body_are_free_until_the_page_changes(self):
        self.screen_items = [item("Paylaş", 900, 700)]
        self.b._note_entry_key("ctrl+l", 7)
        self.assertEqual(self.refused(), "")
        self.b._note_entry_key("Return")
        self.assertTrue(self.refused())  # the caret left the address bar with the new page
        self.b._entry_kind, self.b._entry_where = "message", (7, PAGE)
        self.assertEqual(self.refused(), "")
        self.window["title"] = "Başka sayfa - Brave"
        self.assertTrue(self.refused())

    def test_a_line_end_after_a_title_does_not_open_the_way(self):
        self.screen_items = [item("Konu oluştur", 900, 700)]
        for label, typed, free in (("Konu başlığı", "Başlık\n", False), ("Konu başlığı", "Bir\nİki", False),
                                   ("Linux", "Başlık\n", False), ("Linux", "Bir\nİki", True), ("Yorum yaz", "Bir\nİki", False)):
            self.click(item(label, 300, 18))
            with mock.patch("yaver_linux.agent.ocr.extract_text_from_png", lambda *a, **k: {"items": self.click_items}):
                self.b._note_typed_lines(typed, "brave-browser", None)
            self.assertEqual(self.refused() == "", free, (label, typed))

    def test_a_find_bar_in_one_window_says_nothing_about_a_chat(self):
        self.b._note_entry_key("ctrl+f", 7)
        self.assertEqual(self.refused(), "")
        self.window.update(window_id=9, app_id="discord", title="#genel")
        seen = self.b.read_click_target("desktop.press_key", {"key": "Return"})
        self.assertEqual(seen.get("label"), "Gönder")

    def test_control_enter_sends_however_it_is_spelled(self):
        for key in ("ctrl+enter", "control+enter", "Control+Return"):
            self.assertEqual(self.b.read_click_target("desktop.press_key", {"key": key}).get("label"), "Gönder", key)

    def test_other_apps_are_not_read(self):
        self.window["app_id"] = "org.kde.kate"
        self.b._acquire_authorized_raw_frame = mock.Mock(side_effect=AssertionError)
        self.assertEqual(self.b._enter_would_submit("org.kde.kate", None), "")

    def test_nothing_is_sent_when_refused(self):
        self.click(item("Title", 300, 18))
        self.b._copy_mark = None
        self.sent = []
        self.b._run_portal_input = self.dispatch
        with mock.patch("yaver_linux.agent.ocr.extract_text_from_png", lambda *a, **k: {"items": self.click_items}):
            result = self.b.portal_press_key(key="Return", app_id="brave-browser")
        self.assertFalse(result["ok"])
        self.assertEqual(self.sent, [])

    def type_into(self, *items, lookup):
        self.click(*items)
        self.b.lookup_turn = lookup
        self.sent = []
        self.b._run_portal_input = self.dispatch
        with mock.patch("yaver_linux.agent.ocr.extract_text_from_png", lambda *a, **k: {"items": self.click_items}):
            return self.b.portal_type_text(text="Linux", app_id="brave-browser"), bool(self.sent)

    def test_a_search_request_types_nothing_into_a_new_post(self):
        result, sent = self.type_into(item("Konu başlığı", 300, 18), lookup=True)
        self.assertFalse(sent)
        self.assertIn("arama kutusu değil", result["error"])
        self.assertTrue(self.type_into(item("Ara...", 420, 18), lookup=True)[1])
        self.assertTrue(self.type_into(item("Konu başlığı", 300, 18), lookup=False)[1])

    def test_the_request_decides_whether_it_is_a_lookup(self):
        from types import SimpleNamespace
        from yaver_linux.agent.authorization import AuthorizationEngine, AuthorizationRequest
        from yaver_linux.agent.authorization import Mode, RiskLevel
        for query, expected in (("Forumda Linux diye arat, ilk üç konunun adını yaz", True),
                                ("Konu başlığı kutusuna Btrfs yaz", False)):
            for cap in ("desktop.type_text", "desktop.run_batch"):
                backend = SimpleNamespace(lookup_turn=not expected, own_copy_ready=lambda: False)
                given = {"capability": cap, "params": {"text": "Linux"}, "user_query": query, "mode": Mode.ROOT,
                         "spec": SimpleNamespace(read_only=False, risk=RiskLevel.MEDIUM, reversible=True),
                         "desktop_service": SimpleNamespace(desktop_backend=backend)}
                AuthorizationEngine().authorize(AuthorizationRequest(**given))
                self.assertEqual(backend.lookup_turn, expected, (query, cap))

    def test_enter_in_a_chat_counts_as_sending(self):
        for window in ({"app_id": "discord", "title": "#genel"}, {"app_id": "brave-browser", "title": "(3) WhatsApp - Brave"}):
            self.window.update(window)
            seen = self.b.read_click_target("desktop.press_key", {"key": "Return"})
            self.assertEqual(seen.get("label"), "Gönder", window)
            self.assertIsNotNone(_seen_boundary(seen, "Discord'daki son mesajı oku"))
        self.window.update(app_id="brave-browser", title="Discord ve Roblox erişimi nasıl sağlanır? | Forum - Brave")
        self.assertEqual(self.b.read_click_target("desktop.press_key", {"key": "Return"}).get("label"), None)


if __name__ == "__main__":
    unittest.main()
