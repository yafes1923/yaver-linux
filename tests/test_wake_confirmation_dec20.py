"""The second, unbiased decode of a wake call: what Whisper writes for a real call and for a look-alike sentence."""
import unittest

from yaver_linux.audio.wake_word import confirm_unbiased_wake


class WakeConfirmation(unittest.TestCase):
    def test_real_calls_written_with_v_are_accepted(self):
        for text in ("Yavar viyan.", "Yalvar Wiyan.", "Yavar vüyan.", "Yardar vayan.", "Yavar uyan.", "Yavrar vuyan.", "Yavruya."):
            self.assertTrue(confirm_unbiased_wake(text), text)

    def test_ordinary_sentences_are_not(self):
        for text in ("Yavrular uyan.", "Yavrular bu ya.", "Yavruları uyandır", "Yaver vay be", "Yaver güya geldi", "Yavaş uyan", "Yaver hazır mısın"):
            self.assertFalse(confirm_unbiased_wake(text), text)


if __name__ == "__main__":
    unittest.main()
