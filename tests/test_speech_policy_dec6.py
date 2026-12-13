"""P2D: exactly one spoken completion notification per finished turn; four independent speech preferences."""
from __future__ import annotations

import unittest

from yaver_linux.audio.speech_policy import background_speech_allowed, turn_speech

ALL_ON = {"spokenReplies": True, "spokenTaskCompletions": True, "spokenAutomationNotifications": True,
          "spokenSecurityAlerts": True}


class TurnSpeechTests(unittest.TestCase):
    def test_each_outcome_produces_exactly_one_utterance(self):
        for voice in (True, False):
            for status in ("completed", "partial", "failed"):
                kind, text = turn_speech(status, voice_turn=voice, task_turn=True, cancelled=False, prefs=ALL_ON)
                self.assertIn(kind, ("answer", "notice"), (voice, status))
                self.assertEqual(bool(text), kind == "notice")

    def test_partial_voice_turn_is_not_silent(self):
        self.assertEqual(turn_speech("partial", voice_turn=True, task_turn=True, cancelled=False, prefs=ALL_ON)[0], "notice")

    def test_cancellation_never_speaks_completion(self):
        for status in ("completed", "partial", "failed", "interrupted"):
            self.assertEqual(turn_speech(status, voice_turn=False, task_turn=True, cancelled=True, prefs=ALL_ON)[0], "none")

    def test_typed_task_with_replies_off_gets_a_notice_only(self):
        prefs = {**ALL_ON, "spokenReplies": False}
        kind, text = turn_speech("completed", voice_turn=False, task_turn=True, cancelled=False, prefs=prefs)
        self.assertEqual(kind, "notice"); self.assertIn("tamamlandı", text)

    def test_plain_chat_without_tools_is_not_announced(self):
        prefs = {**ALL_ON, "spokenReplies": False}
        self.assertEqual(turn_speech("completed", voice_turn=False, task_turn=False, cancelled=False, prefs=prefs)[0], "none")

    def test_preferences_are_independent(self):
        off = {k: False for k in ALL_ON}
        self.assertEqual(turn_speech("failed", voice_turn=False, task_turn=True, cancelled=False, prefs=off)[0], "none")
        self.assertFalse(background_speech_allowed("automation", {**ALL_ON, "spokenAutomationNotifications": False}))
        self.assertTrue(background_speech_allowed("security", {**ALL_ON, "spokenAutomationNotifications": False}))
        self.assertFalse(background_speech_allowed("security", {**ALL_ON, "spokenSecurityAlerts": False}))


if __name__ == "__main__":
    unittest.main()
