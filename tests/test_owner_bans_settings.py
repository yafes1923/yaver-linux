"""The list of lasting bans in the settings: exactly the pressed one goes, everywhere it was said, and only by the owner's press (2026-12-25)."""
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.agent.authorization import AuthorizationEngine

ROOT = Path(__file__).resolve().parents[1]
FOREVER, PRINTER = "Bluetooth servisine asla dokunma.", "Yazıcı servisine asla dokunma."
BLUETOOTH = ("admin.manage_service", {"unit": "bluetooth.service", "action": "stop"})
CUPS = ("admin.manage_service", {"unit": "cups.service", "action": "stop"})


class BanSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="yaver-yasak-ayar-")
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "tasks.sqlite3"
        self.engine = AuthorizationEngine(db_path=self.path)

    def say(self, chat, text, engine=None):
        engine = engine or self.engine
        engine.owner_said(chat, text)
        engine.owner.hear(chat, text)

    def state(self, tool, chat, engine=None):
        return (engine or self.engine).owner_ban(*tool, conversation_id=chat)[0]

    def id_of(self, text):
        return next(b.id for b in self.engine.owner.standing() if b.text == text)

    def test_the_pressed_ban_goes_in_every_chat_and_after_a_restart(self):
        self.say("a", f"Sesi düzelt. {FOREVER} Panoya bak.")
        self.say("b", FOREVER)
        self.say("a", PRINTER)
        self.assertEqual({self.state(BLUETOOTH, c) for c in "abc"}, {"hard"})
        self.assertTrue(self.engine.take_back_ban(self.id_of(FOREVER), FOREVER))
        for engine in (self.engine, AuthorizationEngine(db_path=self.path)):
            for chat in "abc":
                self.assertNotEqual(self.state(BLUETOOTH, chat, engine), "hard", chat)
                self.assertNotIn(FOREVER, " ".join(engine.owner.bans(chat)))
            self.assertEqual({self.state(CUPS, c, engine) for c in "abc"}, {"hard"})
            self.assertEqual([b.text for b in engine.owner.standing()], [PRINTER])
        self.assertIn("Sesi düzelt.", self.engine.owner._chats["a"]["now"][0])

    def test_only_the_ban_that_was_shown(self):
        """The list may be old: a number that now means another sentence takes nothing back."""
        self.say("a", FOREVER)
        self.say("a", PRINTER)
        for ban_id, text in ((self.id_of(FOREVER), PRINTER), (999, FOREVER), (self.id_of(FOREVER), ""), (self.id_of(FOREVER), "Bluetooth")):
            self.assertFalse(self.engine.take_back_ban(ban_id, text))
        self.assertEqual(len(self.engine.owner.standing()), 2)

    def test_a_ban_that_points_to_the_sentence_before(self):
        self.say("a", "Bluetooth servisini yeniden başlattın. Bunu bir daha yapma.")
        text = self.engine.owner.standing()[0].text
        self.assertTrue(self.engine.take_back_ban(self.id_of(text), text))
        self.assertEqual(self.engine.owner.standing(), [])
        self.assertEqual(self.engine.owner.bans("a"), [])

    def test_when_the_disk_refuses_the_ban_stays(self):
        self.say("a", FOREVER)
        with patch.object(self.engine.store, "lift_ban", side_effect=OSError("dolu")), self.assertRaises(OSError):
            self.engine.take_back_ban(self.id_of(FOREVER), FOREVER)
        for engine in (self.engine, AuthorizationEngine(db_path=self.path)):
            for chat in "ab":
                self.assertEqual(self.state(BLUETOOTH, chat, engine), "hard")
            self.assertIn(FOREVER, " ".join(engine.owner.bans("a")))  # not half: the chat still says it

    # --- found by the independent look of 25 December
    def test_when_one_chat_cannot_be_written_nothing_changes(self):
        self.say("a", FOREVER)
        self.say("b", f"Sesi aç. {FOREVER}")
        real = self.engine.store._connect

        class Refusing:
            def __init__(self, conn): self.conn = conn
            def __getattr__(self, name): return getattr(self.conn, name)
            def executemany(self, *a): raise sqlite3.OperationalError("disk I/O error")
        with patch.object(self.engine.store, "_connect", lambda: Refusing(real())), self.assertRaises(sqlite3.Error):
            self.engine.take_back_ban(self.id_of(FOREVER), FOREVER)
        for engine in (self.engine, AuthorizationEngine(db_path=self.path)):
            self.assertEqual([b.text for b in engine.owner.standing()], [FOREVER])
            self.assertTrue(all(engine.owner.bans(c) for c in "ab"))

    def test_when_one_chat_cannot_be_read_nothing_changes(self):
        self.say("a", FOREVER)
        engine = AuthorizationEngine(db_path=self.path)
        with patch.object(engine.store, "load_words", side_effect=sqlite3.OperationalError("locked")), self.assertRaises(OSError):
            engine.take_back_ban(self.id_of(FOREVER), FOREVER)
        self.assertEqual(self.state(BLUETOOTH, "z", engine), "hard")
        self.assertTrue(engine.take_back_ban(self.id_of(FOREVER), FOREVER))  # the disk is back
        self.assertNotEqual(self.state(BLUETOOTH, "a", engine), "hard")
        self.assertNotEqual(self.state(BLUETOOTH, "a", AuthorizationEngine(db_path=self.path)), "hard")

    def test_the_same_pointing_sentence_in_another_chat_is_another_ban(self):
        self.say("a", "Bluetooth servisini yeniden başlattın. Bunu asla yapma.")
        self.say("b", "Yazıcı servisini yeniden başlattın. Bunu asla yapma.")
        first, second = (b.text for b in self.engine.owner.standing())
        self.assertTrue(self.engine.take_back_ban(self.id_of(first), first))
        self.assertEqual(self.engine.owner.bans("a"), [])
        self.assertTrue(self.engine.owner.bans("b"))
        self.assertEqual([b.text for b in self.engine.owner.standing()], [second])

    def test_a_long_ban_goes_whole(self):
        for long in ("Bluetooth servisine asla dokunma, " + "çünkü kulaklığım kopuyor ve " * 30 + "bunu istemiyorum.",
                     "Bluetooth servisini " + "yine " * 60 + "yeniden başlattın. Bunu bir daha " + "ne olursa olsun " * 25 + "asla yapma."):
            self.say("a", long)
            for ban in self.engine.owner.standing():
                self.assertTrue(self.engine.take_back_ban(ban.id, ban.text))
            self.assertEqual((self.engine.owner.standing(), self.engine.owner.bans("a")), ([], []), long[:40])

    def test_the_same_words_later_forbid_again(self):
        self.say("a", FOREVER)
        self.engine.take_back_ban(self.id_of(FOREVER), FOREVER)
        self.say("b", FOREVER)
        self.assertEqual({self.state(BLUETOOTH, c) for c in "abc"}, {"hard"})

    def test_no_other_code_leads_to_it(self):
        """A tool, a page or the model must not find a way: only the settings bridge calls it."""
        found = {str(p.relative_to(ROOT / "src")) for p in (ROOT / "src").rglob("*") if p.suffix in (".py", ".qml")
                 and re.search(r"take_back|takeBack", p.read_text(encoding="utf-8"))}
        self.assertEqual(found, {"yaver_linux/agent/authorization.py", "yaver_linux/agent/owner_bans.py", "yaver_linux/feature_bridges.py", "yaver_linux/ui/StandingBansCard.qml"})

    def test_the_card_with_a_real_press_in_both_themes(self):
        for theme in ("obsidian", "sandstone"):
            run = subprocess.run([sys.executable, str(ROOT / "tests/fixtures/standing_bans_ui.py"), theme], capture_output=True, text=True, timeout=60)
            self.assertIn("YASAK_LISTESI_OK", run.stdout, run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
