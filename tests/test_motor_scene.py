"""The memory of what happens on the desktop while a task runs."""
from __future__ import annotations

import threading
import time
import unittest

from yaver_linux.motor.scene import Scene
from yaver_linux.motor.world import Reading


class Desk:
    def __init__(self, *rows, front=1):
        self.rows, self.at, self.frames, self.drew = list(rows), front, 0, threading.Condition()
        self.asked = 0

    def windows(self):
        self.asked += 1
        return list(self.rows)

    def front(self):
        row = next(r for r in self.rows if r[0] == self.at)
        return Reading(row[0], row[1], row[2], ((0, 0, 10, 10),))

    def drawn(self, last, timeout_s):
        after = last[0] if last else 0
        with self.drew:
            self.drew.wait_for(lambda: self.frames > after, min(timeout_s, .3))
            return (self.frames, b""), self.frames > after

    def draw(self, *rows, front):
        with self.drew:
            self.rows, self.at, self.frames = list(rows), front, self.frames + 1
            self.drew.notify_all()


FILES, SAVE = (1, "org.kde.kate", "liste.md"), (2, "org.kde.kate", "Farklı Kaydet")


class SceneTest(unittest.TestCase):
    def test_a_window_is_noticed_when_it_is_drawn(self):
        desk = Desk(FILES)
        with Scene(desk) as scene:
            while not scene.looks:
                time.sleep(.005)
            mark, start = scene.mark(), time.monotonic()
            desk.draw(FILES, SAVE, front=2)
            self.assertTrue(scene.wait(mark, 1))
            self.assertLess(time.monotonic() - start, .15)
            self.assertEqual([e.kind for e in scene.since(mark)], ["opened", "front"])
            self.assertEqual(scene.front, 2)
        self.assertFalse(scene._thread.is_alive())

    def test_a_still_screen_costs_nothing(self):
        desk = Desk(FILES)
        with Scene(desk) as scene:
            time.sleep(.7)
        self.assertLess(desk.asked, 5)
        self.assertEqual(scene.since(0), [])

    def test_a_blinking_caret_is_waited_for_not_spun_on(self):
        desk = Desk(FILES)
        calls = []

        def drawn(last, timeout_s):  # every 50 ms a frame that differs a little
            calls.append(last)
            if last is not None and last[0] >= desk.frames:
                time.sleep(.05)
                desk.frames += 1
            return (desk.frames, b""), last is None
        desk.drawn = drawn
        with Scene(desk):
            time.sleep(1)
        self.assertLess(len(calls), 30)
        self.assertLess(desk.asked, 6)

    def test_only_what_the_shown_window_does_not_tell_is_told(self):
        desk = Desk(FILES)
        scene = Scene(desk)
        scene.look()
        desk.draw(FILES, SAVE, front=2)
        scene.look()
        self.assertEqual(scene.told(0, 2), "")
        desk.draw(FILES, front=1)
        scene.look()
        self.assertIn('"Farklı Kaydet" (org.kde.kate) closed', scene.told(0, 1))
        self.assertNotIn("liste.md", scene.told(0, 1))

    def test_a_loading_page_is_one_event(self):
        desk = Desk(FILES)
        scene = Scene(desk)
        scene.look()
        for name in ("Yükleniyor", "Haberler"):
            desk.draw((1, "brave", name), front=1)
            scene.look()
        (event,) = scene.since(0)
        self.assertEqual((event.before, event.title), ("liste.md", "Haberler"))

    def test_what_the_user_did_between_two_turns_is_told_without_watching(self):
        first = Scene(Desk(FILES, SAVE, front=2))
        first.look()
        later = Scene(Desk(FILES, front=1))
        later.goes_on_from((first.windows, first.front))
        later.look()
        self.assertIn('"Farklı Kaydet" (org.kde.kate) closed', later.told(0, 1))

    def test_an_error_ends_only_the_memory(self):
        desk = Desk(FILES)
        desk.windows = lambda: 1 / 0
        with self.assertLogs("yaver_linux.motor.scene", "WARNING"), Scene(desk) as scene:
            scene._thread.join(1)
        self.assertEqual(scene.since(0), [])


class PromptTest(unittest.TestCase):
    def test_the_model_hears_it_once(self):
        from test_motor_engine import FakeBrain
        from test_motor_runner import FakeDesk
        from yaver_linux.motor.engine import Engine
        desk = Desk(FILES)
        scene = Scene(desk)
        scene.look()
        brain = FakeBrain("look\n", "look\n", 'done "tamam"\n')
        screen = FakeDesk(Reading(1, "org.kde.kate", "liste.md", ((5, 5, "Merhaba", 40),)))
        engine = Engine(screen, brain, scene=scene)
        desk.draw(FILES, SAVE, front=1)
        scene.look()
        engine.run("bak")
        self.assertIn('WINDOWS SINCE YOUR LAST PROGRAM', brain.prompts[0])
        self.assertIn("Farklı Kaydet", brain.prompts[0])
        self.assertNotIn("WINDOWS SINCE", brain.prompts[1])


if __name__ == "__main__":
    unittest.main()
