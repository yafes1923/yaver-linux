"""Conversation history is written when a turn starts, not only when it ends (2026-12-13).

Real failure: a message sent while the provider was waking/reconnecting was never shown and never stored; turns
that ended before `_completed` (provider error, app closed, quota cut) disappeared from history.
"""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.memory_store import MemoryStore


def pair(turn, user="soru", answer="", status="Yanıt bekleniyor"):
    return [
        {"role": "user", "text": user, "time": "2026-12-13T10:00:00+00:00", "status": "", "source": "typed"},
        {"role": "assistant", "text": answer, "time": "2026-12-13T10:00:00+00:00", "status": status,
         "source": "typed", "sources": [], "operation_turn": True, "turn_id": turn},
    ]


class WriteAheadHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = MemoryStore(Path(self.tmp.name))
        self.store.configure(True, True, True)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def rows(self, conv):
        return self.store.open_conversation(conv)

    def test_turn_is_visible_in_history_from_the_start_and_completed_in_place(self):
        self.assertTrue(self.store.begin_turn("c1", pair("t1", user="modem durumunu oku")))
        msgs = self.rows("c1")
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant"])
        self.assertEqual(msgs[0]["text"], "modem durumunu oku")
        self.assertTrue(self.store.finish_turn("c1", "t1", pair("t1", user="modem durumunu oku",
                                                                answer="WAN bağlı.", status="")))
        msgs = self.rows("c1")
        self.assertEqual(len(msgs), 2, "no duplicate rows")
        self.assertEqual(msgs[1]["text"], "WAN bağlı.")

    def test_failed_and_partial_turns_keep_their_final_text_and_status(self):
        self.store.begin_turn("c1", pair("t2"))
        self.store.finish_turn("c1", "t2", pair("t2", answer="Kota doldu; iş yarım kaldı.", status="Tamamlanamadı"))
        self.assertEqual(self.rows("c1")[1]["status"], "Tamamlanamadı")

    def test_finish_without_begin_falls_back_to_append(self):
        self.assertTrue(self.store.finish_turn("c2", "t3", pair("t3", answer="cevap", status="")))
        self.assertEqual(len(self.rows("c2")), 2)

    def test_turn_left_open_by_a_closed_app_is_shown_as_interrupted(self):
        self.store.begin_turn("c3", pair("t4", user="uzun görev"))
        msgs = self.rows("c3")
        self.assertIn("Yarım kaldı", msgs[1]["status"])
        self.assertTrue(msgs[1]["text"])

    def test_replaced_placeholder_is_discarded_not_duplicated(self):
        self.store.begin_turn("c4", pair("t5", user="aynı soru"))
        self.assertTrue(self.store.discard_turn("c4", "t5"))
        self.assertEqual(self.rows("c4"), [])
        # A finished turn is never discarded by the placeholder cleanup.
        self.store.begin_turn("c4", pair("t6"))
        self.store.finish_turn("c4", "t6", pair("t6", answer="tamam", status=""))
        self.assertFalse(self.store.discard_turn("c4", "t6"))
        self.assertEqual(len(self.rows("c4")), 2)

    def test_screen_turn_keeps_question_and_status_but_not_screen_derived_answer(self):
        """2026-12-13 live: a turn that used desktop.inspect_region was discarded whole (question included)."""
        from yaver_linux.controller import SENSITIVE_TURN_HISTORY_NOTE, _redact_sensitive_turn_pair
        self.store.begin_turn("c6", pair("t8", user="internet hızımı ölç"))
        live = pair("t8", user="internet hızımı ölç", answer="Ekranda: hesap no 1234, yükleme 23,6 Mbit/sn",
                    status="Kısmen tamamlandı")
        live[1]["sources"] = [{"url": "https://speed.cloudflare.com"}]
        live[0]["attachments"] = [{"name": "ekran.png"}]
        self.assertTrue(self.store.finish_turn("c6", "t8", _redact_sensitive_turn_pair(live)))
        msgs = self.rows("c6")
        self.assertEqual([m["text"] for m in msgs], ["internet hızımı ölç", SENSITIVE_TURN_HISTORY_NOTE])
        self.assertEqual(msgs[1]["status"], "Kısmen tamamlandı")
        self.assertNotIn("1234", str(msgs))
        self.assertEqual(live[1]["text"], "Ekranda: hesap no 1234, yükleme 23,6 Mbit/sn", "live copy untouched")

    def test_secrets_are_still_refused(self):
        from yaver_linux.memory_store import MemoryError as StoreError
        with self.assertRaises(StoreError):
            self.store.begin_turn("c5", pair("t7", user="parolam: hunter2 sk-abcdefghijklmnopqrstuvwxyz123456"))


if __name__ == "__main__":
    unittest.main()
