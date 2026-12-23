"""The Stop button of the Yaver page says why it stops; Qt must hand that over instead of dropping it."""
import unittest

from yaver_linux.audio.conversation import VoiceConversation


class StopSlotTest(unittest.TestCase):
    def test_stop_accepts_no_words_and_two_words(self):
        meta = VoiceConversation.staticMetaObject
        slots = {bytes(meta.method(i).methodSignature()).decode() for i in range(meta.methodCount())}
        self.assertLessEqual({"stop()", "stop(QString,QString)"}, slots)


if __name__ == "__main__":
    unittest.main()
