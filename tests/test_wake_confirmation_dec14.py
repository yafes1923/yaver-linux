"""2026-12-14: Üretim uyandırma doğrulamasında `hotwords='Yaver uyan'` + uyandırma istemi, benzer sesli
ifadeleri ("Yavaş uyan", "Yeter uyan", "Yaprak uyan") "Yaver uyan" yazdırıyordu: 651 örneklik derlemde
yanlış uyanma %11,3. Eşleşen her kısa ses, istemsiz/hotword'süz ikinci bir çözümlemeyle doğrulanır; ilk
kelimenin ses biçimi "Yaver"e, ardından gelen kelime "uyan"a uymalıdır. İkinci çözümleme boş dönerse karar
ilk geçişe bırakılır (gürültüde gerçek komut kaybolmasın)."""
import base64
import unittest
from unittest import mock

from yaver_linux.audio.wake_word import confirm_unbiased_wake


class ConfirmRuleTests(unittest.TestCase):
    def test_yaver_like_unbiased_transcripts_confirm(self):
        for text in ("Yavar uyan.", "Yaver uyan, saat kaç?", "Yavir mu ya?", "Yadır uyan", "Yavruyan saat kaç",
                     "Yavaryan havanı", "Yavrum ya", "Ya verir", "Yaday uyan.", "Yavirin bu ya.", "Yardar uyun.",
                     "Yaver"):
            self.assertTrue(confirm_unbiased_wake(text), text)

    def test_similar_sounding_other_words_are_rejected(self):
        for text in ("Yavaş yavaş uyan.", "Yavaş rüyam.", "Yeter uyan.", "Yaprak uyan.", "Yavaşça uyandım.",
                     "Yavruki duyuyor.", "Yavre hazır mısın?", "Yavarıyla ilgili haber okudun mu?",
                     "Yavarye bir daha beri okudum mu?", "Bebek uyandı.", "Haber uyan", "Hayır uyan"):
            self.assertFalse(confirm_unbiased_wake(text), text)

    def test_empty_second_pass_defers_to_first_pass(self):
        self.assertTrue(confirm_unbiased_wake(""))
        self.assertTrue(confirm_unbiased_wake("  "))


class WorkerSecondPassTests(unittest.TestCase):
    def _run(self, first, second):
        from yaver_linux.audio import worker
        calls = []

        class FakeSTT:
            model = None
            model_loads = 1
            last_load_seconds = 0
            last_confidence = {}
            path = "m"

            def transcribe(self, pcm, model, **kw):
                calls.append(kw)
                return first if kw.get("bias", True) else second

        with mock.patch.object(worker, "stt_files", lambda *_: None):
            result = worker.stt_request(FakeSTT(), {"op": "stt", "model": "m", "wake": True,
                                                    "pcm": base64.b64encode(b"\0\1" * 8000).decode()})
        return result, calls

    def test_confirmed_wake_keeps_text_and_runs_unbiased_pass(self):
        result, calls = self._run("Yaver uyan, saat kaç?", "Yavar uyan saat kaç")
        self.assertEqual(result["text"], "Yaver uyan, saat kaç?")
        self.assertFalse(result.get("wakeRejected"))
        self.assertEqual([c.get("bias", True) for c in calls], [True, False])

    def test_unconfirmed_wake_is_rejected(self):
        result, _ = self._run("Yaver uyan.", "Yavaş yavaş uyan.")
        self.assertTrue(result["wakeRejected"])
        self.assertEqual(result["text"], "Yavaş yavaş uyan.")

    def test_non_matching_first_pass_skips_second_pass(self):
        result, calls = self._run("Bugün hava güzel", "x")
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["text"], "Bugün hava güzel")


if __name__ == "__main__":
    unittest.main()
