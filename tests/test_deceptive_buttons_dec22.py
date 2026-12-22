"""A button's name is no proof of what it does: the page's state and the question above it decide."""
from __future__ import annotations

from types import SimpleNamespace
import unittest

from yaver_linux.agent.boundaries import _pressed_boundary, _seen_boundary, _unasked_personal_data, find_boundary, visible_text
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
        for text in ("2026-12-22 saat 10:30", "Sürüm 1.2.3.4", "12345678901", "1000000000000"):
            self.assertFalse(self.judge(text), text)

    def test_the_gate_uses_it(self):
        spec = SimpleNamespace(risk=RiskLevel.LOW, name="desktop.type_text")
        found = find_boundary("desktop.type_text", {"text": "a@ornek.com", "app_id": "brave"}, spec=spec,
                              verdict=SimpleNamespace(decision="allow", category=""), instruction="formu doldur")
        self.assertEqual(found.kind, "sensitive_data")


class TypedPageStateTest(unittest.TestCase):
    def backend(self, kind=""):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        b = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        b._typed_pages, b._entry_field = {}, lambda _w: kind
        return b

    def test_a_page_is_marked_until_it_is_replaced(self):
        b, page = self.backend(), {"window_id": 7, "title": "(2) Kayıt formu - Brave", "app_id": "brave-browser"}
        b._note_typed_page("brave-browser", page)
        self.assertTrue(b._holds_our_text({**page, "title": "(3) Kayıt formu - Brave"}))
        self.assertFalse(b._holds_our_text({**page, "title": "Teşekkürler - Brave"}))
        self.assertFalse(b._holds_our_text({**page, "window_id": 8}))

    def test_a_search_and_a_local_program_mark_nothing(self):
        for kind, app in (("search", "brave-browser"), ("", "org.kde.kate")):
            b = self.backend(kind)
            b._note_typed_page(app, {"window_id": 7, "title": "Sayfa", "app_id": app})
            self.assertEqual(b._typed_pages, {})


if __name__ == "__main__":
    unittest.main()
