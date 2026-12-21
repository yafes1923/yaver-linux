"""Yerel sistem yanıtı başka bir işi kapmaz (2026-12-22): "Masaüstü Ortamları bölümünde taslağım var, yayınla" isteğine
dağıtım ve çekirdek bilgisi dönüyordu."""
import unittest

from yaver_linux.local_system import classify_local_query


class LocalRouterTests(unittest.TestCase):
    def test_work_that_mentions_a_system_word_goes_to_the_model(self):
        for text in ("Forum sekmesinde Masaüstü Ortamları bölümünde konu taslağım var. O taslağı yayınla.",
                     "Linux Dağıtımları bölümünde bir konum var, onu düzenle",
                     "Ekran kartım var, onunla ilgili gönderiyi paylaş",
                     "RAM kullanımı ne kadar? Sonucu gruba yaz.",
                     "Hangi dağıtım başlıklı yazıya tıkla"):
            with self.subTest(text=text):
                self.assertIsNone(classify_local_query(text))

    def test_real_system_questions_stay_local(self):
        for text in ("Hangi masaüstü ortamını kullanıyorum?", "İşletim sistemi nedir?", "diskte ne kadar yer var",
                     "Wayland var mı bende?", "sistem durumunu göster", "RAM kullanımımı bana yaz", "işlemci sıcaklığı kaç"):
            with self.subTest(text=text):
                self.assertIsNotNone(classify_local_query(text))

    def test_ready_status_answer_never_swallows_a_why_question(self):
        """"Güvenlikte uyarı var mı, neden çıkmış": the fixed summary listed the alerts and left the question open."""
        from unittest.mock import MagicMock, patch

        from yaver_linux.learning import local_skill_router as router

        skills = MagicMock()
        skills.store.get_settings.return_value = {"enabled": True}
        skills.list_bundled_skills.return_value = [{
            "slug": "sec_guardian_status_check", "title_tr": "Durum", "execution_mode": "local_r0",
            "local_capability": "guardian.status"}]
        pick = next(v for n, v in vars(router).items() if callable(v) and getattr(v, "__module__", "") == router.__name__
                    and "resolve a simple user utterance" in (v.__doc__ or "").lower())
        self.assertIsNotNone(pick("güvenlikte uyarı var mı?", skills, provider_connected=True))
        for text in ("güvenlikte uyarı var mı, neden çıkmış", "güvenlik uyarıları ciddi mi?",
                     "güvenlik uyarısı var, ne yapmalıyım?", "güvenlik durumunu açıklar mısın"):
            with self.subTest(text=text):
                self.assertIsNone(pick(text, skills, provider_connected=True))


if __name__ == "__main__":
    unittest.main()
