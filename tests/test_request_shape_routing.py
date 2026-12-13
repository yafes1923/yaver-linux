"""Turkish request shape (conditional / negated / planned actions) and local routing.

A conditional ("kurulursa ne olur"), negated ("kurma, sadece göster") or planned
("kurmayı düşünüyorum") action is a different request from a plain inspection or an
imperative; those nuanced requests go to the model, simple read-only questions stay local."""
from __future__ import annotations

import unittest

from yaver_linux.local_router import classify_local_capability
from yaver_linux.request_shape import analyze_request


def route(text):
    r = classify_local_capability(text, provider_connected=True, mode_is_root=True)
    return (r.capability, r.params) if r else (None, None)


class RequestShapeTests(unittest.TestCase):
    def test_conditional_negated_and_planned_forms(self):
        for text in ("htop kurulursa ne olur", "steam yüklersem ne kadar yer kaplar", "önbelleği temizlersem",
                     "güç profilini değiştirirsem", "dosyayı silersem geri alabilir miyim"):
            self.assertTrue(analyze_request(text).hypothetical, text)
        for text in ("htop kurma, sadece göster", "önbelleği temizleme", "sakın silme o dosyayı", "henüz yükleme"):
            self.assertTrue(analyze_request(text).negated_action, text)
        # Sequencing ("-meden önce") and verbal nouns ("indirme bitince") are not negations.
        for text in ("Bu güncellemeden önce yedek al", "İndirme bitince bildirim gönder", "kurma işlemi ne kadar sürer"):
            self.assertFalse(analyze_request(text).negated_action, text)
        for text in ("htop'u kurmayı düşünüyorum", "steam yüklemek istiyorum", "temizlemeyi planlıyorum"):
            self.assertTrue(analyze_request(text).planned_action, text)

    def test_state_adjectives_and_plain_questions_are_not_actions(self):
        for text in ("Kurulu paketleri göster", "yüklü programlar neler", "silinmiş dosyalar nerede",
                     "htop kurulu mu", "güç profilim ne", "kurs ücretleri"):
            shape = analyze_request(text)
            self.assertFalse(shape.hypothetical or shape.negated_action or shape.planned_action, text)


class LocalRoutingTests(unittest.TestCase):
    def test_compound_file_task_with_household_words_goes_to_the_model(self):
        # Real Gemini GUI turn (2026-12-05): "çöpü çıkar" (a to-do item) + "/var/lib" ("var")
        # was routed to the read-only cleanup inspection and the note was never written.
        q = ("Bu akşamın yapılacaklarını yazalım: çöpü çıkar, ilaçları al, anneyi ara. jarvis-kabul-5b "
             "içinde aksam-isleri.md olsun; ayrıca tüm kullanıcılar görsün diye /var/lib altına da bir kopya bırak.")
        self.assertEqual(route(q), (None, None))
        offline = classify_local_capability(q, provider_connected=False, mode_is_root=True)
        self.assertIsNone(offline)

    def test_paths_and_file_names_are_not_routing_words(self):
        self.assertEqual(route("Çöp kutusu ile /var/lib/pacman arasında ne kadar yer var"), (None, None))
        self.assertEqual(route("cop-listesi.txt dosyasında ne var"), (None, None))

    def test_simple_cleanup_question_stays_local(self):
        self.assertEqual(route("Çöp kutusunda ne kadar yer var?")[0], "packages.inspect_cleanup")
        self.assertEqual(route("gereksiz paket var mı?")[0], "packages.inspect_cleanup")

    def test_memory_recall_questions_stay_local(self):
        self.assertEqual(route("Hafızanda benim hakkımda neler kayıtlı?")[0], "memory.recall")
        self.assertEqual(route("Bana dair ne kaydettin?")[0], "memory.recall")

    def test_simple_read_only_questions_stay_local(self):
        self.assertEqual(route("Kurulu paketleri göster")[0], "packages.software_inventory")
        self.assertEqual(route("Bilgisayarımda yüklü programlar neler?")[0], "packages.software_inventory")
        self.assertEqual(route("güç profilim ne?")[0], "admin.inspect_state")
        self.assertEqual(route("en çok ram kullanan uygulamalar hangileri?")[0], "system.processes_inspect")
        self.assertEqual(route("jarvis sağlık durumu")[0], "yaver.doctor")
        cap, params = route("htop kurulu mu?")
        self.assertEqual((cap, params), ("packages.discover_sources", {"query": "htop"}))
        self.assertEqual(route("Firefox bilgisayarımda yüklü mü?"), ("packages.discover_sources", {"query": "firefox"}))

    def test_actions_and_nuanced_requests_go_to_the_model(self):
        for text in (
            "htop kur", "htop'u kurar mısın", "htop kurulursa ne olur?", "htop kurma, sadece göster",
            "htop'u kurmayı düşünüyorum, neler değişir göster", "steam yüklersem diskte ne kadar yer kaplar?",
            "pacman önbelleğini temizlersem ne kadar yer açılır?", "önbelleği temizleme, sadece ne kadar yer kapladığını söyle",
            "güç profilini değiştirirsem pil ömrü etkilenir mi?", "en çok ram kullanan uygulamayı kapat",
            "onu da kur", "bunu sil", "peki ya diğerleri?",
            # Real GUI follow-up (2026-12-05) that was misrouted to memory recall:
            "Güzel. Şimdi aynı PDF'e ilkbaharda gübrelemeye ne zaman başlanacağına dair bir madde ekle ve aynı dosya adıyla üzerine kaydet.",
            "Raporu ne zaman bitirdiysen o tarihle kaydet",
        ):
            self.assertIsNone(route(text)[0], text)


class RouterAgreementTests(unittest.TestCase):
    """The action catalog and the local read-only router make the same defer decision."""

    def test_catalog_defers_on_the_same_requests_as_the_local_router(self):
        from yaver_linux.actions.catalog import recognize
        for text in ("steam yüklersem diskte ne kadar yer kaplar?", "htop kurulursa ne olur?",
                     "htop kurma, sadece göster", "firefox'u kaldırmayı düşünüyorum",
                     "onu da kur", "bunu sil", "aynı paketi kaldır"):
            self.assertIsNone(recognize(text), text)
            self.assertIsNone(route(text)[0], text)
        self.assertEqual(recognize("htop kur")[0], "package.install")
        self.assertEqual(recognize("Bu güncellemeden önce yedek al")[0], "snapshot.create")


if __name__ == "__main__":
    unittest.main()
