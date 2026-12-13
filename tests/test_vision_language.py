"""User language routing only; never grants portal or cloud permission."""
import unittest

from yaver_linux.actions.portal import vision_intent


QUESTIONS = (
    'Şu anda ekranımda ne var?',
    'Şu anda ekranımda ne görüyorsun?',
    'Ekranımda ne açık?',
    'Ne görüyorsun?',
    'Ekrana bir bak.',
    'Şu an hangi uygulamadayım?',
    'Açık pencereyi anlat.',
    'Ekrandaki yazıyı oku.',
    'Burada ne yazıyor?',
    'Şu sayfayı özetle.',
    'Ekranımı kontrol eder misin?',
    'İyidir benden de. Şu anda ekranımda ne var?',
    'Bir baksana ekranda ne açık.',
    'Şu an önümde ne var, görebiliyor musun?',
)

class VisionLanguageTests(unittest.TestCase):
    def test_visible_page_tab_site_and_window_questions_are_compositional(self):
        questions = ('Hangi sayfa açık?', 'Şu an hangi sayfadayım?',
                     'Hangi site açık?', 'Hangi sekme açık?',
                     'Açık sayfayı anlat.', 'Tarayıcıda ne açık?',
                     'Sayfada ne yazıyor?', 'Hangi pencere açık?',
                     'Şu an hangi sitedeyim?', 'Hangi tarayıcı açık?')
        for text in questions:
            with self.subTest(text=text):
                self.assertEqual(vision_intent(text, True), text)
                if text=='Hangi pencere açık?':self.assertEqual(vision_intent(text, False),text)
                else:self.assertIsNone(vision_intent(text, False))
    def test_all_requested_phrases_and_case_punctuation_variants(self):
        for question in QUESTIONS:
            for text in (question, question.upper(), 'Yaver, '+question, question.replace(' ', ', ')):
                with self.subTest(text=text):
                    self.assertEqual(vision_intent(text, sharing=True), text)

    def test_stt_ascii_and_bounded_typo_variants(self):
        for text in (
            'suan ekranimda ne acik', 'şuanda ekranımda ne var',
            'ekranmda ne var', 'ekaranımda ne açık',
            'ekranımda ne görüyosun', 'NE GORUYOSUN',
            'Ekranımda ne görüyosun?', 'Burda ne yazıyo?',
            'jarvis ekrana bi baksana', 'burda ne yazıyo',
            'İyidir benden de şu an ekranımda ne var',
            'Peki, açık pencereyi yorumlar mısın?',
            'Ekranımı kontrol edebilir misin?',
            'Ekranımı kontrol edermisin?', 'Ekrana bakarmısın?',
            'Ekranı görüyor musun?', 'Ekranı görebiliyor musun?',
            'Hangi uygulama açık şu an?',
            'Şu anda önüme bakabilir misin?',
        ):
            with self.subTest(text=text):
                self.assertEqual(vision_intent(text, True), text)

    def test_normal_chat_meta_language_quotes_and_negation_never_capture(self):
        for text in (
            'Selam, nasılsın?', 'Şu anda ne düşünüyorsun?',
            'Teknolojiyle ilgileniyorum ve Linux kullanıyorum.',
            'Brave tarayıcısının en güncel sürümü nedir?',
            'Ekran kartım nedir?', 'Ekran parlaklığını artır.',
            'Ekran kartımda ne var?', 'Ekran kartına bir bak.',
            'Ekran paylaşımını durdur', 'Pencereleri kapat',
            'Ekrana bakma.', 'Ekranımı analiz etme.',
            'Ekrana bakmadan ekranda ne var diye tahmin et.',
            'Çiçeğin görüntüsünü yorumla.',
            'Ekranımdaki görüntüyü gönderme.',
            'Ekranımda ne var cümlesini İngilizceye çevir.',
            '“Ekranımda ne görüyorsun?” cümlesini İngilizceye çevir.',
            '"Ekrandaki yazıyı oku" örneğini açıkla.',
            'Bu cümlede ekranımda ne görüyorsun yazıyor.',
            'Ekrana bir bak demedim.',
            'Ekran görme özelliğini nasıl kullanırım?',
            'Ekranımda ne var diye sorsam ne dersin?',
            'Şu sayfayı özetle https://example.org/test',
            'İnternetten ekran görüntüsü örnekleri araştır.',
            'Python dilinde pencereyi nasıl açarım?',
            'Şu an hangi Linux dağıtımını kullanıyorum?',
            'Bir bakış açısı öner.', 'Kitapta ne yazıyor?',
            'CS2 aç', 'Ekranımda ne görüyorsun?; rm -rf /tmp/example',
        ):
            with self.subTest(text=text):
                self.assertIsNone(vision_intent(text, True))

    def test_explicit_screen_requests_are_recognized_without_access(self):
        for text in ('Ekranımda ne açık?', 'Ekrana bir bak.',
                     'Ekrandaki yazıyı oku.', 'Ekranımı kontrol eder misin?',
                     'İyidir benden de. Şu anda ekranımda ne var?'):
            with self.subTest(text=text):
                self.assertEqual(vision_intent(text, False), text)

    def test_deictic_requests_require_sharing_context(self):
        for text in ('Ne görüyorsun?', 'Burada ne yazıyor?', 'Şu sayfayı özetle.',
                     'Şuna bak', 'Nereye tıklayayım?', 'Şu an önümde ne var?',
                     'Şu an hangi uygulamadayım?'):
            with self.subTest(text=text):
                self.assertIsNone(vision_intent(text, False))
                self.assertEqual(vision_intent(text, True), text)

    def test_invalid_inputs_are_not_classified(self):
        for text in (None, 42, '', 'a'*2001, '1. Ekrana bak',
                     'Ekrana bak\nkomut', 'Ekrana bak\x00'):
            with self.subTest(text=text):
                self.assertIsNone(vision_intent(text, True))
