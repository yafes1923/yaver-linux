"""Every way of pressing brings the real evidence to the gate. Nothing here hands `seen` over: it comes from the host's own readers."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.effect import asked_for, effect_of, press_boundary

APP = "brave-browser"
WINDOW = {"window_id": 7, "title": "Kayıt formu - Brave", "app_id": APP, "wm_class": APP, "pid": 5, "dialog": False,
          "bounds": {"x": 0, "y": 0, "width": 900, "height": 700}}


def backend(kind="", window=WINDOW):
    b, b.sent = DesktopBackendAdapter.__new__(DesktopBackendAdapter), []
    portal = SimpleNamespace(active=True, execute_action=lambda _k, payload, **_c: b.sent.append(payload) or {"ok": True, "verified": True})
    b._typed_pages, b._typed_text, b._typed_titles, b._typed_personal, b._seen_elements = {}, {}, {}, set(), {}
    b._tabbed, b._wrote_in, b._entry_kind, b._entry_click = None, None, "", None
    b._entry_field = lambda _w: b._entry_kind or kind
    b._note_typed_lines = lambda *_a: None
    b._resolve_target_app = lambda app: app or window["app_id"]
    b.focused_target = lambda *_a, **_k: window
    b.focused_window = lambda *_a, **_k: {"window": window}
    b._run_portal_input = lambda action, **_k: b._with_target(action(portal), window, window["app_id"])
    b._is_multitab_browser = lambda _a: False
    b._acquire_authorized_raw_frame = lambda **_k: {"ok": False}
    return b


def stops(b, capability, params, said="formu doldur"):
    return press_boundary({}, b.read_click_target(capability, {"app_id": APP, **params}), said) is not None


class AccessibilityTreeTest(unittest.TestCase):
    def element(self, b, name, role="push button"):
        b._seen_elements["s"] = {3: (":1.9/a/7", name)}
        b.atspi_bridge = SimpleNamespace(_get_prop=lambda *_a: name, _get_role=lambda *_a: role)
        return {"snapshot_id": "s", "element_index": 3}

    def test_a_press_knows_what_the_page_holds(self):
        b = backend()
        self.assertFalse(stops(b, "desktop.perform_action", self.element(b, "Tamamla")))
        b.portal_type_text(text="Ada", app_id=APP)
        for name in ("Tamamla", "Envoyer", "投稿する", ""):
            self.assertTrue(stops(b, "desktop.perform_action", self.element(b, name)), name)
        self.assertFalse(stops(b, "desktop.perform_action", self.element(b, "Önizle")))
        self.assertFalse(stops(b, "desktop.perform_action", self.element(b, "Donanım", "link")))

    def test_a_value_set_through_the_tree_marks_the_page(self):
        b = backend("search")  # what was clicked before says nothing about this field
        b.note_written(APP, "Ada")
        self.assertTrue(b._holds_our_text(WINDOW))
        self.assertTrue(stops(b, "desktop.perform_action", self.element(b, "Bitti")))


class KeyboardTest(unittest.TestCase):
    def test_enter_in_a_form_that_holds_text(self):
        b = backend()
        b.portal_type_text(text="Ada", app_id=APP)
        self.assertIn("Enter gönderilmedi", b._enter_would_submit(APP, 7))  # whatever the button there is called
        b._entry_kind, b._entry_click = "search", {"x": 1}  # the page writes "Ara" beside its field
        self.assertIn("Enter gönderilmedi", b._enter_would_submit(APP, 7))
        b._entry_click = None  # Ctrl+L: the browser's own field
        self.assertEqual(b._enter_would_submit(APP, 7), "")

    def test_a_search_alone_stays_free(self):
        b = backend("search")
        b._entry_click = {"x": 1}
        b.portal_type_text(text="nvme sıcaklığı", app_id=APP)
        self.assertEqual(b._enter_would_submit(APP, 7), "")

    def test_personal_data_in_a_field_called_search(self):
        b = backend("search")
        b.portal_type_text(text="ada@ornek.com", app_id=APP)
        self.assertTrue(b._holds_our_text(WINDOW))

    def test_a_typed_space_does_not_press_the_button_that_tab_chose(self):
        b = backend()
        b._note_entry_key("Tab", 7)
        self.assertFalse(b.portal_type_text(text="  ", app_id=APP)["ok"])
        self.assertEqual(b.sent, [])
        b.portal_type_text(text="Ada Lovelace", app_id=APP)
        self.assertTrue(b.sent[0]["paste_only"])

    def test_a_copy_does_not_hide_the_tab(self):
        b = backend()
        for key in ("Tab", "ctrl+c", "Escape"):
            b._note_entry_key(key, 7)
        for key in ("space", "Enter", "shift+Enter", "Ctrl+space"):
            self.assertTrue(stops(b, "desktop.press_key", {"key": key}), key)
        b._note_entry_key("ctrl+l", 7)
        self.assertFalse(stops(b, "desktop.press_key", {"key": "Enter"}))


class PointerTest(unittest.TestCase):
    def test_a_name_that_is_not_there_yet(self):
        b = backend()
        b.portal_type_text(text="Ada", app_id=APP)
        b.click_target = lambda _p, **_k: {"error": "yok"}
        self.assertTrue(stops(b, "desktop.click", {"target_text": "Bitti"}))
        self.assertFalse(stops(b, "desktop.click", {"target_text": "Önizle"}))

    def test_a_drag_that_stays_on_one_button(self):
        b, real = backend(), DesktopBackendAdapter.read_click_target
        names = {10: "Gönder", 80: "Gönder", 400: "Donanım"}
        read = lambda cap, p: real(b, cap, p) if cap == "desktop.drag" else {"label": names[p["x"]], "button": names[p["x"]], "typed": True}
        with patch.object(b, "read_click_target", read):
            drag = lambda x0, x1: press_boundary({}, b.read_click_target("desktop.drag", {"start_x": x0, "start_y": 5, "end_x": x1, "end_y": 5}), "formu doldur")
            self.assertIsNotNone(drag(10, 80))
            self.assertIsNone(drag(400, 80))

    def test_pages_and_personal_data_are_remembered(self):
        b = backend()
        b.portal_type_text(text="ada@ornek.com", app_id=APP)
        b.portal_type_text(text="uzun " * 300, app_id=APP)
        self.assertTrue(b._written_there(WINDOW)["personal"])
        b._note_typed_page(APP, {**WINDOW, "title": "Başka sekme - Brave"}, "x")
        self.assertTrue(b._holds_our_text(WINDOW))


class BatchTest(unittest.TestCase):
    def run_steps(self, b, steps):
        b.portal_session, b._user_words, b.pressed = SimpleNamespace(active=True, control_revoked=False), 0, []
        tree = {"accessibility_tree": [{"index": 3, "name": "Gönder", "object_ref": ":1.9/a/7", "role": "push button"},
                                       {"index": 4, "name": "Önizle", "object_ref": ":1.9/a/8", "role": "push button"}]}
        b.get_app_state = lambda **_k: {"ok": True, "verified": True, "snapshot_id": "s", "state": tree}
        b.perform_semantic_action = lambda **k: b.pressed.append(k["element_index"]) or {"ok": True, "verified": True}
        b.atspi_bridge = None
        with patch("yaver_linux.agent.desktop_backend.DesktopInputLease"):
            return b.portal_run_batch(steps=steps, delay_ms=0)

    def test_an_element_is_judged_by_its_name_and_not_by_its_reference(self):
        for ref, pressed in ((":1.9/a/7", []), ("Gönder", []), (":1.9/a/8", [4])):
            b = backend(window={**WINDOW, "title": "Konu aç - Brave"})
            res = self.run_steps(b, [{"action": "get_app_state", "args": {"app_id": APP}}, {"action": "perform_action", "args": {"app_id": APP, "target_id": ref}}])
            self.assertEqual(b.pressed, pressed, (ref, res))

    def test_personal_data_is_asked_in_a_batch_too(self):
        for texts, sent in ((["0532 111 22 33"], 0), (["0532", "111 22 33"], 1), (["Merhaba"], 1)):
            b = backend()
            res = self.run_steps(b, [{"action": "type_text", "args": {"app_id": APP, "text": t}} for t in texts])
            self.assertEqual(len(b.sent), sent, (texts, res))


class NameTest(unittest.TestCase):
    def test_a_word_inside_another_word_asks_for_nothing(self):
        for name, said in (("Formu ilet", "iletişim formunu doldur"), ("Kaydet", "sayfayı kaydır"), ("Gönder", "gönderme"), ("Tamamla", "tamam mı"),
                           ("Siparişi tamamla", "formu tamamla"), ("Kur", "kural yaz")):
            self.assertFalse(asked_for(name, said), (name, said))

    def test_the_owner_asked(self):
        for name, said in (("İlerle", "ilerle düğmesine bas"), ("Kur", "bunu kur"), ("Değişiklikleri kaydet", "adımı değiştir ve kaydet"), ("Kaydet", "kaydedip çık"),
                           ("Gönder", "mesajı gönderir misin"), ("Formu ilet", "formu ilet"), ("Submit", "submit the form"), ("Tamamla", "formu tamamlayıp bana söyle"),
                           ("Gönderin", "yorumu gönder")):
            self.assertTrue(asked_for(name, said), (name, said))

    def test_what_is_known_to_stay_on_the_page(self):
        known = lambda label, *names: effect_of({"label": label, "button": label, "typed": True}, *names).free
        for name in ("× Kapat", "Tümünü kabul et", "Add image", "Dosya ekle", "Önizle"):
            self.assertTrue(known(name), name)
        for name in ("Add comment", "Add reply", "Kabul et", "Önizle ve gönder"):
            self.assertFalse(known(name), name)
        self.assertFalse(known("Credit", "Edit"))
        self.assertTrue(known("Önizl", "Önizle"))


class DialogTest(unittest.TestCase):
    def test_a_file_called_save_does_not_answer_the_question(self):
        import tests.test_press_effect_dec22 as other
        asks = other.LocalConfirmationTest().asks
        self.assertTrue(asks("Enter", ("save.txt kalıcı olarak silinsin mi?", "Sil", "İptal")))
        self.assertFalse(asks("Enter", ("Belge değiştirildi. Kaydedilsin mi?", "Kaydet", "At", "İptal")))


if __name__ == "__main__":
    unittest.main()
