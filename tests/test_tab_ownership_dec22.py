"""22 Aralık: arama bitince model sekmeyi kapatan tuşa bastı, altından kullanıcının özel sohbeti çıktı ve okundu."""
import unittest
from unittest import mock

from yaver_linux.agent import desktop_backend as backend_module, tab_ownership as t

PAGE, CHAT = "Arama Sonuçları - Brave", "Özel sohbet - Brave"


class Own(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        p = mock.patch.object(t.time, "monotonic", side_effect=lambda: self.now)
        p.start(); self.addCleanup(p.stop)
        cls = next(c for c in vars(backend_module).values() if isinstance(c, type) and hasattr(c, "_closes_someone_elses_tab"))
        self.b = b = cls.__new__(cls)
        b._last_observed_window_title, b._copy_mark, b.portal_session = {}, None, None
        b._entry_kind, b._entry_click = "", None
        self.window = {"window_id": 7, "title": PAGE, "app_id": "brave-browser", "bounds": {"y": 0}}
        b.focused_target = lambda *a, **k: dict(self.window)
        b._resolve_target_app = lambda app="": app or self.window["app_id"]
        b._sleep_cancelable = lambda *a: True
        self.sent = []

        def dispatch(action, *, precheck=None, **_):
            if precheck is not None and (why := precheck()):
                return {"ok": False, "error": why}
            target = dict(self.window)
            action(mock.Mock(send_shortcut=lambda key, **k: self.pressed(key)))
            return {"ok": True, "verified": False, "target_window": target}
        b._run_portal_input = dispatch

    def pressed(self, key):
        self.sent.append(key)
        if t.closes(key):
            self.window["title"] = CHAT

    def press(self, key="ctrl+w"):
        return self.b.portal_press_key(key=key, app_id="brave-browser")

    def test_its_own_tab_is_closed_and_proven_and_the_next_one_is_not(self):
        self.b.page_opened(7, PAGE)
        got = self.press("Control + W")
        self.assertTrue(got["verified"])
        self.assertIn("okuma", got["summary"])
        self.assertEqual(self.press()["error"], t.NOT_OURS_TR)
        self.assertEqual(self.sent, ["Control + W"])

    def test_a_tab_yaver_did_not_open_stays(self):
        self.assertEqual(self.press()["error"], t.NOT_OURS_TR)
        self.b.page_opened(7, PAGE)
        for key in ("ctrl+shift+w", "alt+f4", "ctrl+q"):  # these take the user's other tabs along
            self.assertEqual(self.press(key)["error"], t.NOT_OURS_TR, key)
        self.assertEqual(self.sent, [])

    def test_the_users_own_words_allow_it_and_other_programs_are_not_concerned(self):
        self.b.close_tab_asked = True
        self.assertTrue(self.press()["ok"])
        self.b.close_tab_asked = False
        self.window["app_id"] = "org.kde.kate"
        self.assertTrue(self.press()["ok"])

    def test_following_a_link_keeps_the_tab_and_switching_loses_it(self):
        own = t.OwnTab()
        for act, kept in ((dict(click_y=400), True), (dict(key="Return"), True), (dict(click_y=20), False),
                          (dict(key="ctrl+Tab"), False), (dict(key="ctrl+3"), False), (dict(key="ctrl+Page_Down"), False)):
            own.opened(7, PAGE)
            own.acted(self.window, **act)
            own.seen(7, "Sonraki sayfa - Brave")
            self.assertEqual(own.owns({"window_id": 7, "title": "Sonraki sayfa - Brave"}), kept, act)

    def test_a_title_that_changes_by_itself_later_may_be_the_users_tab(self):
        self.b.page_opened(7, PAGE)
        self.now += 60
        self.window["title"] = CHAT
        self.assertEqual(self.press()["error"], t.NOT_OURS_TR)
        self.b.record_observed_window_title(self.window)
        self.assertEqual(self.press()["error"], t.NOT_OURS_TR)

    def test_what_counts_as_asking(self):
        for q in ("Çok fazla sekme olmuş işinin bittiklerini kapat", "sayfayı oku sonra kapat", "Tarayıcıyı kapatır mısın"):
            self.assertTrue(t.asks_to_close(q), q)
        for q in ("Linux diye arat, üç konuyu yaz", "sekmeyi kapatma", "Bluetooth'u kapat", "sayfayı kapatmadan özetle"):
            self.assertFalse(t.asks_to_close(q), q)


if __name__ == "__main__":
    unittest.main()
