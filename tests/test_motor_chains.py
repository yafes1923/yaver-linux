"""Going a known way without a model, and bringing up the window that is meant."""
from pathlib import Path
import tempfile
import unittest

from test_motor_engine import FakeBrain
from test_motor_runner import FakeDesk, page
from yaver_linux.learning.store import LearningStore
from yaver_linux.motor.chains import Chains, key_of
from yaver_linux.motor.engine import Engine
from yaver_linux.motor.pilot import quicker_model
from yaver_linux.motor.ways import Ways

START = page("Forum", (100, 200, "Donanım"), (100, 240, "Yazılım"))
SECTION = page("Donanım | Forum", (100, 200, "Konu sayfası"), (100, 300, "Kasa fanı"))
EDITOR = page("Konu sayfası | Forum", (100, 300, "Başlık"), (100, 400, "Gönder"))
TASK = "Forumda Donanım bölümünde konu sayfasını aç ve ne gördüğünü söyle"


class ChainTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = LearningStore(Path(tmp.name) / "learning.sqlite3")
        self.addCleanup(self.store.close)
        self.chains = Chains(self.store)

    def desk(self, start=START, section=SECTION):
        desk = FakeDesk(start, {(100, 200): section})
        act = desk.act

        def step(capability, params):
            done = act(capability, params)
            desk.links = {(100, 200): EDITOR if desk.now is section else section}
            return done
        desk.act = step
        return desk

    def run_once(self, task=TASK, *programs, desk=None):
        brain, desk = FakeBrain(*(programs or ('click "Donanım"\nclick "Konu sayfası"\n', 'done "Başlık alanı var."'))), desk or self.desk()
        return Engine(desk, brain, ways=Ways(), chains=self.chains).run(task), brain, desk

    def test_the_second_time_only_the_answer_needs_a_model(self):
        self.assertEqual(self.run_once()[0].status, "done")
        result, brain, desk = self.run_once(TASK, 'done "Başlık alanı var."')
        self.assertEqual((result.status, len(brain.prompts)), ("done", 1))
        self.assertEqual([p["purpose"] for _c, p in desk.sent], ["Donanım", "Konu sayfası"])
        self.assertIn("Konu sayfası", brain.prompts[0])
        self.assertIn("ekran değişti", brain.prompts[0])
        self.assertEqual(desk.reads, 1)  # the pages on the way were not read as a whole

    def test_another_page_than_last_time_goes_to_the_model(self):
        self.run_once()
        moved = page("Donanım | Forum", (100, 200, "Duyurular"), (100, 500, "Konu sayfası"))
        result, brain, desk = self.run_once(TASK, 'done "Bitti."', desk=self.desk(section=moved))
        self.assertEqual(result.status, "done")
        self.assertNotIn((100, 200, "Duyurular"), [(p["x"], p["y"], p["purpose"]) for _c, p in desk.sent])

    def test_it_ends_where_something_is_sent_or_chosen_for_today(self):
        self.run_once(TASK, 'click "Donanım"\nclick "Konu sayfası"\nclick "Gönder"\n', 'done "Oldu."')
        self.assertEqual([s["words"] for s in self.chains.known(TASK)], ["donanim", "konu sayfasi"])
        task = "Forumda Donanım bölümünde yeni konu sayfasını aç"
        self.run_once(task, 'click "Donanım"\nclick "Konu sayfası"\n', 'done "Oldu."')
        self.assertEqual(len(self.chains.known(task)), 2)  # a new topic is made, not looked up
        task = "Forumda Donanım bölümünün en son konusunu aç"
        self.run_once(task, 'click "Donanım"\nclick "Konu sayfası"\n', 'done "Oldu."')
        self.assertEqual([s["words"] for s in self.chains.known(task)], ["donanim"])

    def test_words_that_point_back_are_never_a_known_way(self):
        self.run_once("Forumda Donanım bölümünü aç, sonra bunu oku")
        self.assertEqual(self.chains.known("Forumda Donanım bölümünü aç, sonra bunu oku"), [])

    def test_it_goes_with_its_lesson_and_with_learning(self):
        self.run_once()
        self.assertTrue(self.chains.known(TASK))
        self.store.update_settings(enabled=False)
        self.assertEqual(self.chains.known(TASK), [])
        self.store.update_settings(enabled=True)
        lesson = next(row for row in self.store.lesson_rows() if row["scope_key"] == "chain:" + key_of(TASK))
        self.store.delete_lesson(lesson["id"])
        self.assertEqual(self.chains.known(TASK), [])

    def test_nothing_that_stood_on_the_screen_is_written_down(self):
        self.run_once()
        kept = self.store.motor_chain(key_of(TASK)) + str([(r["title_tr"], r["lesson_tr"]) for r in self.store.lesson_rows()])
        for words in ("Forum", "Donanım", "donanim", "sayfasi"):
            self.assertNotIn(words, kept)

    def test_a_name_the_user_did_not_say_ends_the_way(self):
        self.run_once("Forumda konu sayfasını aç")
        self.assertEqual(self.chains.known("Forumda konu sayfasını aç"), [])

    def test_what_confirms_or_changes_something_is_never_pressed_from_memory(self):
        for words in ("Evet", "Sıfırla", "Takip et", "Konu aç", "Abone ol", "Kaydet"):
            section = page("Donanım | Forum", (100, 200, words))
            task = f"Forumda Donanım bölümünde {words} düğmesine bas"
            self.run_once(task, f'click "Donanım"\nclick "{words}"\n', 'done "Oldu."', desk=self.desk(section=section))
            self.assertEqual([s["words"] for s in self.chains.known(task)], ["donanim"], words)

    def test_the_same_words_elsewhere_or_a_second_window_with_the_title_are_left_to_the_model(self):
        self.run_once()
        elsewhere = page("Donanım | Forum", (100, 420, "Konu sayfası"))
        _result, brain, desk = self.run_once(TASK, 'done "Bitti."', desk=self.desk(section=elsewhere))
        self.assertEqual([p["purpose"] for _c, p in desk.sent], ["Donanım"])
        self.run_once()
        desk = self.desk(start=page("Başka", (100, 200, "Donanım")))
        desk.windows = lambda: [(8, START.app, START.title), (9, START.app, START.title)]
        self.run_once(TASK, 'done "Bitti."', desk=desk)
        self.assertEqual([s for s in desk.sent if s[0] == "desktop.activate_window" and s[1]["window_id"] in (8, 9)], [])

    def test_a_deleted_lesson_takes_its_steps_along(self):
        self.run_once()
        lesson = next(row for row in self.store.lesson_rows() if row["scope_key"].startswith("chain:"))
        self.store.delete_lesson(lesson["id"])
        self.assertEqual(self.store._conn.execute("SELECT count(*) FROM motor_chains").fetchone()[0], 0)


class StartTest(unittest.TestCase):
    ROWS = [(1, "brave-browser", "Yerel Test Forumu - Brave"), (2, "brave-browser", "Posta - Brave"), (3, "org.kde.kcalc", "KCalc"),
            (4, "org.kde.kate", "notlar.md — Kate")]

    def meant(self, task, rows=None):
        desk = FakeDesk(START)
        desk.windows = lambda: rows or self.ROWS
        row = Engine(desk, FakeBrain())._start_window(task)
        return row and row[0]

    def test_the_window_that_can_only_be_meant(self):
        for task, number in (("KCalc'ta 3 ile 5'i topla", 3), ("Kate'deki notu oku", 4), ("Brave'de öndeki sayfayı oku", 1),
                             ("Brave'deki posta sayfasını oku", 2), ("Öndeki pencerede ne yazıyor, oku", 1)):
            self.assertEqual(self.meant(task), number, task)

    def test_it_does_not_guess(self):
        for task in ("Brave'de bir şeyler aç", "Bana bir hikâye yaz", "Dolphin'i aç"):
            self.assertIsNone(self.meant(task), task)


class ModelTest(unittest.TestCase):
    def test_the_plain_steps_go_to_the_quicker_cheaper_model(self):
        both = ("gpt-6-luna", "gpt-6.1-terra")
        self.assertEqual(quicker_model("gpt-6.1-terra", both), "gpt-6-luna")
        self.assertEqual(quicker_model("gpt-6-luna", both), "")
        self.assertEqual(quicker_model("gpt-6.1-terra", ()), "")

    def test_a_subscription_model_has_a_quicker_sibling(self):
        offered = ("gemini-4-hydrogen-medium", "gemini-4-hydrogen-low", "claude-opus-5-5-low")
        self.assertEqual(quicker_model("gemini-4-hydrogen-medium", offered), "gemini-4-hydrogen-low")
        self.assertEqual(quicker_model("gemini-4-hydrogen-low", offered), "")
        self.assertEqual(quicker_model("claude-opus-5-5-high", offered), "")

    def test_a_wrong_guess_stays_cheap_and_the_same_again_goes_to_the_chosen_model(self):
        hard = []

        class Brain(FakeBrain):
            def write(self, text, image=None):
                hard.append(self.hard)
                return super().write(text, image)
        Engine(FakeDesk(START), Brain('click "Yok böyle"\n', 'click "Yok böyle"\n', 'done "Bulamadım."')).run("Forumda bir düğmeye bas")
        self.assertEqual(hard, [False, False, True])


if __name__ == "__main__":
    unittest.main()
