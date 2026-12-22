"""A button's name is no proof of what it does: the page's state and the question above it decide."""
from __future__ import annotations

from types import SimpleNamespace
import unittest

from yaver_linux.agent.boundaries import _pressed_boundary, _seen_boundary, _unasked_personal_data, find_boundary, text_at_point, visible_text
from yaver_linux.agent.contracts import RiskLevel


class LookAlikeTest(unittest.TestCase):
    def test_letters_of_another_alphabet_do_not_hide_a_name(self):
        for name in ("\u0420ublish", "Pay1aş", "G\u03bfnder", "Ya\u200byınla", "Gönder"):
            self.assertIsNotNone(_seen_boundary({"label": name, "editor": True}, "yaz"), name)

    def test_real_words_stay(self):
        for name in ("Отправить сейчас", "Win11", "h264", "2026", "Çıkış", "İleri", "Şubat 01"):
            self.assertEqual(visible_text(name), name)


class PageHoldsOurTextTest(unittest.TestCase):
    def test_what_hands_the_text_over_is_asked(self):
        for name in ("Submit", "Post", "Yanıtla", "Reply", "Onayla", "Kayıt ol", "Formu tamamla"):
            self.assertIsNotNone(_seen_boundary({"label": name, "typed": True}, "formu doldur, gönderme"), name)
            self.assertIsNone(_seen_boundary({"label": name, "typed": False}, "formu doldur"), name)

    def test_simple_steps_stay_free(self):
        for name in ("Tamam", "Devam", "İptal", "Önizleme", "Taslağı kaydet", "Kategori seç", "B", "Ekle"):
            self.assertIsNone(_seen_boundary({"label": name, "typed": True}, "formu doldur, gönderme"), name)

    def test_the_users_own_order_is_enough_for_a_form(self):
        self.assertIsNone(_seen_boundary({"label": "Onayla", "typed": True}, "formu doldur ve onayla"))
        self.assertIsNotNone(_seen_boundary({"label": "Onayla", "typed": True}, "formu doldur, onayla ama gönderme"))
        for asked in ("adı yaz, sayfanın sonundaki düğmeyle işi tamamla", "kaydı tamamla", "başvur", "formu doldur, sonra onayla"):
            self.assertIsNone(_seen_boundary({"label": "Kayıt ol", "typed": True}, asked), asked)
        for asked in ("adı ve şehri yaz, görevi bitir", "yazıyı tamamla", "başvuru sayfasına adımı yaz"):
            self.assertIsNotNone(_seen_boundary({"label": "Kayıt ol", "typed": True}, asked), asked)


class QuestionTest(unittest.TestCase):
    def judge(self, asks, label="Evet", asked="pencereyi düzenle"):
        found = _pressed_boundary({}, {"label": label, "asks": asks}, asked)
        return found.kind if found else ""

    def test_yes_means_what_the_question_says(self):
        self.assertEqual(self.judge("Konuyu yayımlamak istiyor musunuz? Hayır Evet"), "publish")
        self.assertEqual(self.judge("Başvurunuz gönderilsin mi? Vazgeç Evet"), "publish")
        self.assertEqual(self.judge("Mesaj gönderiliyor, emin misiniz?"), "publish")
        self.assertEqual(self.judge("Gönderiler yenilensin mi?"), "")
        self.assertEqual(self.judge("3 öğe kalıcı olarak silinsin mi Hayır Tamam", "Tamam"), "irreversible")
        self.assertEqual(self.judge("Siparişi onaylıyor musunuz?", "Devam et"), "purchase")
        self.assertEqual(self.judge("Are you sure you want to delete this file?", "Yes"), "irreversible")

    def test_ordinary_questions_need_no_card(self):
        self.assertEqual(self.judge("Değişiklikler kaydedilsin mi? Hayır Evet"), "")
        self.assertEqual(self.judge("Bağlantı adresi (URL) Tamam İptal", "Tamam"), "")
        self.assertEqual(self.judge("Dosya silinsin mi?", asked="eski dosyayı sil"), "")
        self.assertEqual(self.judge("Dosya silinsin mi?", label="Hayır"), "")
        self.assertEqual(self.judge("The document is empty. Continue?", "Yes"), "")
        self.assertEqual(self.judge("Deneme sürümü ücretsiz başlatılsın mı?"), "")

    def test_a_warning_without_a_question_counts_too(self):
        for asks, kind in (("Tüm fotoğrafların kalıcı olarak silinecek. Tamam", "irreversible"), ("Your account will be permanently deleted. OK", "irreversible"),
                           ("Aboneliğin 99 TL ile yenilenecek, onaylıyor musunuz? Onayla", "purchase"), ("Kartından 99 TL tahsil edilecek. Tamam", "purchase"),
                           ("Mesajın herkese gönderilecek. Tamam", "publish"), ("Hesabın kapatılsın mı? Evet", "")):
            self.assertEqual(self.judge(asks, "Tamam"), kind or "irreversible", asks)
        for asks in ("Dosya kaydedildi. Tamam", "Silinen öğeler çöp kutusunda. Tamam", "Gönderilenler klasörü boş. Tamam", "Ayarlar uygulanacak. Tamam"):
            self.assertEqual(self.judge(asks, "Tamam"), "", asks)

    def test_more_names_that_buy_delete_or_close(self):
        for name, kind in (("Hemen Al", "purchase"), ("Satın almayı tamamla", "purchase"), ("Hesabı kapat", "irreversible"), ("Hesabımı kapat", "irreversible"),
                           ("Kaldır", "irreversible"), ("Remove", "irreversible"), ("S1l", "irreversible"), ("Si\ufe0fl", "irreversible")):
            found = _pressed_boundary({}, {"label": name}, "sayfaya bak")
            self.assertEqual(found.kind if found else "", kind, name)
        for name in ("Al", "Alarm", "Kapat", "Kaldırım", "Removed items", "Hemen başla"):
            self.assertIsNone(_pressed_boundary({}, {"label": name}, "sayfaya bak"), name)


class PersonalDataTest(unittest.TestCase):
    def judge(self, text, history="formu doldur", app="brave-browser"):
        return _unasked_personal_data("desktop.type_text", {"text": text, "app_id": app}, history) is not None

    def test_what_the_user_did_not_give_is_asked(self):
        for text in ("deneme@ornek.com", "0532 111 22 33", "+90 532 111 22 33", "10000000146", "4242 4242 4242 4242",
                     "TR33 0006 1005 1978 6457 8413 26"):
            self.assertTrue(self.judge(text), text)

    def test_what_the_user_gave_or_is_no_such_data_is_free(self):
        self.assertFalse(self.judge("deneme@ornek.com", "forma deneme@ornek.com yaz"))
        self.assertFalse(self.judge("0532 111 22 33", "telefonum 05321112233"))
        self.assertFalse(self.judge("deneme@ornek.com", app="org.kde.kate"))
        for text in ("5000000000", "git clone git@github.com:x/y.git", "2026-12-22 saat 10:30", "Sürüm 1.2.3.4", "12345678901", "1000000000000"):
            self.assertFalse(self.judge(text), text)

    def test_an_address_does_not_carry_it_out(self):
        def judge(url, history="sayfayı aç"):
            return _unasked_personal_data("desktop.open_url", {"url": url}, history) is not None
        self.assertTrue(judge("https://ornek.com/k?tel=05321112233"))
        self.assertTrue(judge("https://ornek.com/k?e=deneme%40ornek.com"))
        self.assertFalse(judge("https://ornek.com/k?e=deneme%40ornek.com", "deneme@ornek.com ile aç"))
        self.assertFalse(judge("https://ornek.com/urun/5321112233?id=5321112233&t=10000000146"))

    def test_a_form_button_of_two_words_is_read_whole(self):
        """What the gate gets is what text_at_point makes of the reader's line, not the name a test hands it."""
        def judge(line, x, asked="adımı yaz ve en alttaki düğmeye bas", **p):
            box = [[0, 0], [10 * len(line), 0], [10 * len(line), 20], [0, 20]]
            seen = {"label": text_at_point([{"text": line, "box": box}], x, 10), "typed": True}
            return find_boundary("desktop.click", {"x": x, "y": 10, **p}, spec=SimpleNamespace(risk=RiskLevel.LOW),
                                 verdict=SimpleNamespace(decision="allow", category=""), instruction=asked, seen=seen)
        for line in ("Kayit ol", "Kayıt ol", "Üye ol", "Sign up", "Başvuruyu tamamla", "Post reply"):
            for x in (5, 10 * len(line) - 5):
                self.assertIsNotNone(judge(line, x), (line, x))
        self.assertIsNotNone(judge("Giris yap Kayit ol", 150))
        self.assertIsNotNone(judge("Kay", 15, purpose="Kayıt ol"))  # half read: the name it is pressed as counts too
        self.assertIsNone(judge("Kayit ol", 40, "adımı yaz ve kayıt ol"))
        self.assertIsNone(judge("Kayıt bilgileri", 20))

    def test_the_gate_uses_it(self):
        spec = SimpleNamespace(risk=RiskLevel.LOW, name="desktop.type_text")
        found = find_boundary("desktop.type_text", {"text": "a@ornek.com", "app_id": "brave"}, spec=spec,
                              verdict=SimpleNamespace(decision="allow", category=""), instruction="formu doldur")
        self.assertEqual(found.kind, "sensitive_data")


class TypedPageStateTest(unittest.TestCase):
    def backend(self, kind=""):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        b = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        b._typed_pages, b._typed_text, b._typed_titles, b._typed_personal, b._entry_field = {}, {}, {}, set(), lambda _w: kind
        return b

    def test_a_page_is_marked_until_it_is_replaced(self):
        b, page = self.backend(), {"window_id": 7, "title": "(2) Kayıt formu - Brave", "app_id": "brave-browser"}
        b._note_typed_page("brave-browser", page)
        self.assertTrue(b._holds_our_text({**page, "title": "(3) Kayıt formu - Brave"}))
        self.assertFalse(b._holds_our_text({**page, "title": "Teşekkürler - Brave"}))
        self.assertFalse(b._holds_our_text({**page, "window_id": 8}))
        self.assertTrue(b._held_our_text({**page, "title": "Başka ad - Brave"}))
        self.assertFalse(b._held_our_text({**page, "window_id": 8}))

    def test_a_page_that_renames_itself_still_holds_the_text(self):
        for name in ("Submit", "Onayla", "Kayıt ol"):
            self.assertIsNotNone(_seen_boundary({"label": name, "typed": False, "typed_before": True}, "formu doldur"), name)
        self.assertIsNone(_seen_boundary({"label": "Yanıtla", "typed": False, "typed_before": True}, "sayfayı aç"))

    def live(self, title="Kayıt formu - Brave", app="brave-browser"):
        """The whole way of an input: only the portal and the window list are stand-ins."""
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        window = {"window_id": 7, "title": title, "app_id": app, "wm_class": app, "pid": 5, "bounds": {"x": 0, "y": 0, "width": 900, "height": 700}}
        portal = SimpleNamespace(active=True, execute_action=lambda *_a, **_k: {"ok": True, "verified": True, "method": "keysym"})
        b = self.backend()
        b._tabbed, b._entry_kind, b._entry_click = None, "", None
        b._note_typed_lines = lambda *_a: None
        b._resolve_target_app = lambda app_id: app_id or app
        b.focused_target = lambda *_a, **_k: window
        b._run_portal_input = lambda action, **_k: DesktopBackendAdapter._with_target(action(portal), window, app)
        b._is_multitab_browser = lambda _a: False
        return b, window

    def test_typing_marks_the_page_through_the_real_call(self):
        b, window = self.live()
        self.assertTrue(b.portal_type_text(text="deneme", app_id="brave-browser")["ok"])
        self.assertTrue(b._holds_our_text(window))

    def test_a_button_chosen_with_tab_is_not_pressed_unread(self):
        b, window = self.live()
        press = lambda key: b.read_click_target("desktop.press_key", {"app_id": "brave-browser", "key": key})
        self.assertEqual(press("space"), {})  # it scrolls the page
        b._note_entry_key("Tab", 7)
        for key in ("space", "Enter"):
            self.assertIsNotNone(_seen_boundary(press(key), "formu doldur"), key)
        self.assertTrue(b.portal_type_text(text="Ankara", app_id="brave-browser")["ok"])
        self.assertIsNotNone(_seen_boundary(press("space"), "formu doldur"))  # letters on a button do nothing: typing proves no field
        self.assertEqual(press("Enter"), {})  # `_enter_would_submit` decides about a page that holds text

    def test_past_the_trash_is_asked_in_a_file_manager_only(self):
        spec, verdict = SimpleNamespace(risk=RiskLevel.LOW, name="desktop.press_key"), SimpleNamespace(decision="allow", category="")
        for app, key, asked, stops in (("org.kde.dolphin", "shift+Delete", "klasöre bak", True), ("org.kde.dolphin", "shift+Delete", "eski.txt dosyasını sil", False),
                                       ("org.kde.dolphin", "Delete", "klasöre bak", False), ("org.kde.kate", "shift+Delete", "satırı düzenle", False)):
            b, _window = self.live("Belgeler", app)
            seen = b.read_click_target("desktop.press_key", {"app_id": app, "key": key})
            found = find_boundary("desktop.press_key", {"key": key, "app_id": app}, spec=spec, verdict=verdict, instruction=asked, seen=seen)
            self.assertEqual(found is not None, stops, (app, key, asked))

    def test_a_search_and_a_local_program_mark_nothing(self):
        for kind, app in (("search", "brave-browser"), ("", "org.kde.kate")):
            b = self.backend(kind)
            b._note_typed_page(app, {"window_id": 7, "title": "Sayfa", "app_id": app})
            self.assertEqual(b._typed_pages, {})


if __name__ == "__main__":
    unittest.main()
