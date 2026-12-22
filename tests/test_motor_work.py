"""A task the user breaks into: the words reach it together with what is done, and nothing of the old screen is used again."""
import types
import unittest

from test_motor_engine import FakeBrain
from test_motor_runner import FakeDesk
from yaver_linux.motor.engine import Engine
from yaver_linux.motor.pilot import work_for
from yaver_linux.motor.work import Work
from yaver_linux.motor.world import Reading


def work(state="cut", **more):
    return Work("c1", "Ayarlarda yazı boyutunu büyüt", steps=['open "Ayarlar" -> açıldı'], state=state, **more)


class WorkTest(unittest.TestCase):
    def test_right_after_an_interruption_every_word_belongs_to_it(self):
        self.assertTrue(work().open_for("c1", "bu arada saat kaç?"))
        self.assertFalse(work().open_for("c2", "bu arada saat kaç?"))

    def test_a_stopped_task_waits_for_words_that_go_on(self):
        for words, belongs in (("devam et", True), ("kaldığın yerden sürdür", True), ("önceki adıma dön", True), ("hava nasıl?", False)):
            self.assertEqual(work("stopped").open_for("c1", words), belongs, words)

    def test_a_finished_task_can_only_be_taken_back(self):
        self.assertTrue(work("done").open_for("c1", "geri al"))
        self.assertFalse(work("done").open_for("c1", "devam et"))

    def test_nothing_done_yet_means_nothing_to_go_on_with(self):
        self.assertFalse(Work("c1", "x", state="cut").open_for("c1", "devam et"))

    def test_only_the_new_engine_has_one(self):
        agent = types.SimpleNamespace(motor_work=work(), control_engine=lambda: "v1")
        self.assertIsNone(work_for(agent, "c1", "devam et"))
        agent.control_engine = lambda: "v2"
        self.assertIsNotNone(work_for(agent, "c1", "devam et"))

    def test_the_cut_survives_the_end_of_the_old_turn(self):
        now = work("runs")
        now.cut()
        now.ended("stopped")
        self.assertEqual(now.state, "cut")

    def test_the_way_to_the_chat_box_is_no_end_of_the_task(self):
        now = work("runs")
        now.ended("stopped", taken=True)
        self.assertTrue(now.open_for("c1", "bu arada saat kaç?"))
        now.at -= 100
        self.assertFalse(now.open_for("c1", "bu arada saat kaç?"))
        self.assertTrue(now.open_for("c1", "kaldığın yerden devam et"))

    def test_the_words_arrive_with_the_task_and_what_was_done(self):
        desk = FakeDesk(Reading(5, "org.kde.systemsettings", "Yazı tipleri", ((100, 200, "Boyut", 40),)))
        brain = FakeBrain('done "tamam"\n')
        now = work(window=5).goes_on("vazgeçtim, küçült")
        now.said.insert(0, "yalnız menüler")
        result = Engine(desk, brain, done=tuple(now.steps), work=now).run("vazgeçtim, küçült")
        prompt = brain.prompts[0]
        self.assertEqual(result.status, "done")
        for part in ("yazı boyutunu büyüt", "yalnız menüler", "THE USER SAYS NOW\nvazgeçtim, küçült", 'open "Ayarlar"', "Boyut"):
            self.assertIn(part, prompt)

    def test_what_ran_after_the_words_is_told_apart(self):
        desk = FakeDesk(Reading(5, "app", "Pencere", ((100, 200, "Mart", 40),)))
        brain, now = FakeBrain("key ctrl+z\nlook\n", 'done "geri alındı"\n'), work("done").goes_on("geri al")
        Engine(desk, brain, done=tuple(now.steps), work=now).run("geri al")
        before, since = brain.prompts[1].split("DONE SINCE THE USER SPOKE")
        self.assertIn('open "Ayarlar"', before)
        self.assertNotIn("ctrl+z ->", before)
        self.assertIn("key ctrl+z ->", since)

    def test_steps_are_kept_while_it_runs(self):
        desk = FakeDesk(Reading(5, "app", "Pencere", ((100, 200, "Boyut", 40),)))
        engine, kept = Engine(desk, FakeBrain('click "Boyut"\ndone "oldu"\n')), []
        engine.runner.steps = kept
        engine.run("Boyut'a bas")
        self.assertEqual(len(kept), 1)


if __name__ == "__main__":
    unittest.main()
