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
        self.b.task_request("Bu sekmeyi kapat")
        self.assertTrue(self.press()["ok"])
        self.b.task_request("Linux ara")
        self.assertFalse(self.press()["ok"])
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


class Scope(unittest.TestCase):
    """What is not shown to belong to the request is neither read nor typed into."""

    def setUp(self):
        self.now, self.address = 100.0, []
        p = mock.patch.object(t.time, "monotonic", side_effect=lambda: self.now)
        p.start(); self.addCleanup(p.stop)
        self.tabs = t.TaskTabs()
        self.tabs.begin("Techolay'da Linux diye arat")

    def outside(self, title, *address, wid=7, app="brave-browser"):
        self.tabs.seen(wid, title)
        self.read = mock.Mock(return_value=list(address))
        return self.tabs.outside({"window_id": wid, "title": title, "app_id": app}, self.read)

    def test_nothing_is_withheld_before_yaver_opened_a_page_or_outside_browsers(self):
        self.assertFalse(self.outside(CHAT))
        self.tabs.page_opened(7, PAGE, "techolay.net")
        self.assertFalse(self.outside("not.txt - Kate", app="org.kde.kate"))

    def test_the_tab_behind_is_withheld_and_the_own_one_costs_no_reading(self):
        self.tabs.page_opened(7, PAGE, "www.techolay.net")
        self.assertFalse(self.outside(PAGE))
        self.read.assert_not_called()
        self.tabs.acted({"window_id": 7, "bounds": {"y": 0}}, key="ctrl+w")
        self.assertTrue(self.outside(CHAT, "chatgpt.com/c/123"))
        self.assertTrue(self.outside(CHAT))  # an address that cannot be read proves nothing
        self.assertFalse(self.outside("(3) " + PAGE))

    def test_a_late_title_of_the_same_site_belongs_and_another_site_does_not(self):
        self.tabs.page_opened(7, PAGE, "techolay.net")
        self.now += 60
        self.assertFalse(self.outside("Konu 5 - Brave", "techolay.net/sosyal/konu/5"))
        self.assertTrue(self.outside("Konu 6 - Brave", "techolay.net.kotu.org/sosyal"))

    def test_the_users_words_about_open_tabs_and_a_new_request_lift_it(self):
        self.tabs.begin("Açık olan sekmelerimi özetle")
        self.tabs.page_opened(7, PAGE, "techolay.net")
        self.assertFalse(self.outside(CHAT))
        self.tabs.begin("Linux ara")
        self.tabs.page_opened(7, PAGE, "techolay.net")
        self.now += 60
        self.assertTrue(self.outside(CHAT))
        self.tabs.begin("Ne görüyorsun?")
        self.assertFalse(self.outside(CHAT))


class Withheld(unittest.TestCase):
    """The same answer from every way of looking and typing."""

    def test_capture_state_and_input(self):
        cls = next(c for c in vars(backend_module).values() if isinstance(c, type) and hasattr(c, "_outside_task"))
        b = cls.__new__(cls)
        window = {"window_id": 7, "title": CHAT, "app_id": "brave-browser", "bounds": {}}
        b._last_observed_window_title = {}
        b._screen_allowed = b._input_allowed = None
        b.portal_session, b.portal_input = mock.Mock(active=True), None
        b.clear_raw_frame_cache = mock.Mock()
        b.focused_window = lambda **k: {"ok": True, "window": dict(window)}
        b._address_words = lambda w: ["chatgpt.com/c/1"]
        b._call_mcp_json = lambda *a, **k: (True, {"window_context": dict(window), "accessibility_tree": [{"name": "gizli"}]})
        b.task_request("Linux ara")
        b.page_opened(None, "", "techolay.net")
        for got in (b._acquire_authorized_raw_frame(fresh=True), b.get_app_state(app_name="brave-browser", window_id=7),
                    b.wait_for_screen_change()):
            self.assertEqual((got["ok"], got.get("error")), (False, t.OUTSIDE_TR))
            self.assertNotIn("gizli", str(got))
        with mock.patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value=""):
            self.assertEqual(b._guard_input_target(app_id="brave-browser"), t.OUTSIDE_TR)
            b._switching_tab = True
            self.assertIsNone(b._guard_input_target(app_id="brave-browser"))


class Review(unittest.TestCase):
    """Bağımsız incelemenin bulguları. Tıklama ve adres okuma taklit edilmez: eski testler tam orada kör kalmıştı."""

    def setUp(self):
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QColor, QImage
        self.b = b = backend_module.DesktopBackendAdapter.__new__(backend_module.DesktopBackendAdapter)
        self.front = {"window_id": 7, "title": PAGE, "app_id": "brave-browser", "focused": True, "stacking": 2,
                      "bounds": {"x": 1920, "y": 500, "width": 800, "height": 500}}
        self.windows = [self.front]
        b._last_observed_window_title, b._copy_mark, b._last_raw_frame, b._entry_kind, b._entry_click = {}, None, None, "", None
        b._screen_allowed = b._input_allowed = b._task_context_store = None
        b._last_mutation_mono = 0.0
        b._lock = backend_module.threading.RLock()
        image = QImage(1920, 1080, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        out = QBuffer(); out.open(QIODevice.OpenModeFlag.WriteOnly); image.save(out, "PNG")
        self.png = bytes(out.data())
        b.portal_session = mock.Mock(active=True, generation=1, streams=(), locked=False)
        b.portal_session.live_frame_seq.return_value = 0
        b.portal_session.settled_frame.side_effect = lambda **k: (1, backend_module.time.monotonic(), self.png)
        b.portal_session.latest_frame.side_effect = lambda **k: (1, backend_module.time.monotonic(), self.png)
        b.portal_input = mock.Mock(active=True, _stream_size=(1920, 1080), _stream_position=(1920, 0))
        b.portal_input.presence_marker = None
        b.clear_raw_frame_cache = mock.Mock()
        b.focused_window = lambda **k: {"ok": True, "window": dict(self.front)}
        b._list_windows_raw = lambda **k: (True, [dict(w) for w in self.windows])
        self.boxes, self.words = [], ["techolay.net/ara"]

        def read(data, crop_box=None, **_):
            self.boxes.append(crop_box)
            return {"items": [{"text": w} for w in self.words]}
        p = mock.patch("yaver_linux.agent.ocr.extract_text_from_png", side_effect=read)
        p.start(); self.addCleanup(p.stop)
        b.task_request("Techolay'da Linux ara", "s1")

    def capture(self):
        return self.b._acquire_authorized_raw_frame(fresh=True)

    def pixel(self, got, x, y):
        from PySide6.QtGui import QImage
        return QImage.fromData(got["raw_bytes"]).pixelColor(x, y).lightness()

    def click(self, x, y):
        b, portal = self.b, self.b.portal_input
        b.focused_target = lambda *a, **k: dict(self.front)
        b._resolve_target_app = lambda app="": app or "brave-browser"
        b._to_logical_xy = lambda x, y, space: (x, y)
        b._with_after_image = lambda res, *a, **k: res
        b._stale_target = lambda *a: ""

        def dispatch(action, **_):
            try:
                return action(portal)
            except backend_module.PolicyError as exc:
                return {"ok": False, "error": str(exc)}
        b._run_portal_input = dispatch
        return b.portal_click(x=x, y=y, app_id="brave-browser")

    def test_a_click_in_the_tab_strip_is_not_sent_and_one_in_the_page_is_known(self):
        self.b.page_opened(7, PAGE, "techolay.net")
        self.assertEqual(self.click(300, 520)["error"], t.STRIP_TR)
        self.b.portal_input.click_pointer.assert_not_called()
        self.assertTrue(self.click(300, 700)["ok"])
        self.front["title"] = "Konu 5 - Brave"
        self.assertTrue(self.capture()["ok"])  # followed by Yaver's own click
        self.assertEqual(self.boxes, [])
        self.b.task_request("Açık sekmelerimden ikincisine geç", "s1")
        self.assertTrue(self.click(300, 520)["ok"])

    def test_the_address_is_read_from_the_address_bar_alone(self):
        self.b.page_opened(7, PAGE, "techolay.net")
        self.front["title"] = "Sonradan gelen başlık - Brave"
        self.assertTrue(self.capture()["ok"])
        self.assertEqual(self.boxes, [(0, 540, 800, 72)] * 2)  # x, y, width, height on the second monitor; looked at twice (see LateAddressTests)
        self.assertTrue(self.b._own_tab.owns(self.front))
        self.front.update(title=CHAT, bounds={"x": 0, "y": 500, "width": 800, "height": 500})  # on the other monitor
        self.assertEqual(self.capture()["error"], t.OUTSIDE_TR)
        self.assertEqual(len(self.boxes), 2)  # nothing was read instead of it
        self.front.update(bounds={"x": 1920, "y": 0, "width": 800, "height": 500})
        self.words = ["chatgpt.com/c/1", "techolay.net/konu"]
        self.assertEqual(self.capture()["error"], t.OUTSIDE_TR)

    def test_a_window_behind_is_not_vouched_for_by_the_address_in_front(self):
        self.b.page_opened(7, PAGE, "techolay.net")
        behind = {**self.front, "window_id": 9, "title": CHAT, "focused": False}
        self.b._call_mcp_json = lambda *a, **k: (True, {"window_context": dict(behind), "accessibility_tree": [{"name": "gizli"}]})
        got = self.b.get_app_state(app_name="brave-browser", window_id=9)
        self.assertEqual((got["error"], self.boxes), (t.OUTSIDE_TR, []))

    def test_the_users_window_beside_the_task_is_painted_over(self):
        self.b.page_opened(7, PAGE, "techolay.net")
        self.windows.append({"window_id": 9, "title": CHAT, "app_id": "firefox", "stacking": 1,
                             "bounds": {"x": 2500, "y": 500, "width": 800, "height": 500}})
        got = self.capture()
        self.assertEqual([self.pixel(got, x, 700) > 200 for x in (400, 700, 1000, 1500)], [True, True, False, True])
        self.windows[1]["minimized"] = True
        self.assertGreater(self.pixel(self.capture(), 1000, 700), 200)
        self.assertNotIn(CHAT, str(self.b._veil_titles({"windows": self.windows, "summary": "• " + CHAT})))
        self.assertIn(PAGE, str(self.b._veil_titles({"windows": self.windows, "summary": "• " + PAGE})))

    def test_a_tab_that_comes_up_while_the_picture_is_taken_is_not_delivered(self):
        self.b.page_opened(7, PAGE, "techolay.net")

        def late(**k):
            self.front["title"], self.words = CHAT, ["chatgpt.com"]
            return 1, backend_module.time.monotonic(), self.png
        self.b.portal_session.settled_frame.side_effect = late
        self.assertEqual(self.capture()["error"], t.OUTSIDE_TR)

    def test_the_limit_survives_other_tasks_and_a_go_on(self):
        import threading
        self.b.page_opened(7, PAGE, "techolay.net")
        self.front["title"], self.words = CHAT, ["chatgpt.com"]
        other = threading.Thread(target=lambda: self.b.task_request("Ekranda ne var, her saat bak", chat=False))
        other.start(); other.join()
        self.assertFalse(self.capture()["ok"])
        self.b.task_request("Techolay'da  Linux ara\n[Takip]: Ekranda görünen konuya devam edeyim mi?", "s1")
        self.assertFalse(self.capture()["ok"])
        self.b.task_request("Ekranda ne var?", "s1")
        self.assertTrue(self.capture()["ok"])

    def test_reading_an_address_on_one_thread_opens_nothing_on_another(self):
        import threading
        self.b.page_opened(7, PAGE, "techolay.net")
        self.b._reading_address = self.b._switching_tab = True
        self.addCleanup(setattr, self.b, "_reading_address", False)
        self.addCleanup(setattr, self.b, "_switching_tab", False)
        seen = []
        other = threading.Thread(target=lambda: seen.extend((self.b._reading_address, self.b._switching_tab, self.b._tabs_limited())))
        other.start(); other.join()
        self.assertEqual(seen, [False, False, True])

    def test_the_accessibility_tree_of_a_browser_is_closed_and_others_are_not(self):
        from yaver_linux.agent.interaction import AtSpiBridge
        from yaver_linux.security import PolicyError
        bridge = AtSpiBridge()
        bridge.refuse_app, bridge.list_applications = self.b.browser_tree_refusal, lambda **k: [{"name": "Brave", "bus_name": ":1", "path": "/"}]
        self.assertEqual(bridge.find_application("brave")["name"], "Brave")
        self.b.page_opened(7, PAGE, "techolay.net")
        with self.assertRaisesRegex(PolicyError, "Erişilebilirlik ağacı"):
            bridge.find_application("brave")
        self.assertIsNone(bridge.find_application("kate"))

    def test_a_title_that_was_not_proven_to_be_the_page_waits_for_its_address(self):
        self.front["title"], self.words = CHAT, ["chatgpt.com"]
        self.b.page_opened(7, CHAT, "techolay.net", proven=False)
        self.assertFalse(self.capture()["ok"])
        self.assertFalse(self.b._own_tab.owns(self.front))

    def test_only_looking_at_what_is_open_lifts_the_limit(self):
        for q in ("Yeni sekmede YouTube aç", "Videoyu tam ekran yap", "Ekran parlaklığını kıs", "Techolay'ı aç, ekran görüntüsünü al"):
            self.assertFalse(t.names_open_tabs(q), q)
        for q in ("Ekranda ne var?", "Sekmelerimi özetle", "Öndeki sayfayı oku", "Bu sayfa ne anlatıyor", "Ekranı oku"):
            self.assertTrue(t.names_open_tabs(q), q)

    def test_sites_with_turkish_letters(self):
        self.assertEqual(t.host_in(["örnek.com.tr/konu"]), t._site("xn--rnek-4qa.com.tr"))


class LateAddressTests(unittest.TestCase):
    """The title of the user's tab is there before its address is painted (2026-12-28)."""

    def words(self, *looks):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        b, left = DesktopBackendAdapter.__new__(DesktopBackendAdapter), list(looks)
        b.ADDRESS_WAIT_S = 0.01
        b._address_look = lambda _w: [left.pop(0)] if left else []
        return b._address_words({"window_id": 1, "title": "Özel"}), len(left)

    def test_the_address_of_the_page_before_does_not_count(self):
        self.assertEqual(self.words("gorev.org/a", "ozel.org/b", "ozel.org/b"), (["ozel.org/b"], 0))
        self.assertEqual(self.words("gorev.org/a", "", "gorev.org/a"), ([], 1))
        self.assertEqual(self.words("a.org", "b.org", "c.org"), ([], 0))

    def test_an_address_that_stays_counts(self):
        self.assertEqual(self.words("gorev.org/a", "gorev.org/a", "x.org"), (["gorev.org/a"], 1))
        self.assertEqual(self.words(""), ([], 0))


if __name__ == "__main__":
    unittest.main()
