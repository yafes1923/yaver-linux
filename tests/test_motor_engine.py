import itertools
import unittest

from test_motor_runner import page, HARDWARE, HOME, FakeDesk
from yaver_linux.motor.brain import BrainError, Call
from yaver_linux.motor.desk import cells_of, moved_cells
from yaver_linux.motor.engine import Engine


class FakeBrain:
    def __init__(self, *programs):
        self.programs, self.prompts, self.last = list(programs), [], Call()

    def write(self, text, image=None):
        self.prompts.append(text)
        program = self.programs.pop(0)
        if isinstance(program, Exception):
            raise program
        for i in range(0, len(program), 5):
            yield program[i:i + 5]

    def stop(self):
        pass


class EngineTest(unittest.TestCase):
    def test_a_known_way_takes_one_round(self):
        brain = FakeBrain('click "Donanım"\nwait "NVMe sıcaklığı"\ndone "Bölüm açık."')
        result = Engine(FakeDesk(HOME, {(100, 200): HARDWARE}), brain).run("Donanım bölümünü aç")
        self.assertEqual((result.status, result.text, result.rounds), ("done", "Bölüm açık.", 1))

    def test_a_heading_that_was_pressed_is_named_when_its_page_comes_back(self):
        home = page("Forumlar", (100, 100, "Yazılım ve Programlama"), (100, 200, "Python"))
        python = page("Python | Forum", (100, 50, "Forumlar"), (100, 300, "Sanal ortam"))
        desk = FakeDesk(home, {(100, 200): python, (100, 50): home})
        brain = FakeBrain('click "Yazılım ve Programlama"\n', 'click "Python"\n', 'click "Forumlar"\n', 'done "Sanal ortam"')
        self.assertEqual(Engine(desk, brain).run("Yazılım bölümündeki ilk konu ne").status, "done")
        told = ["NO LINKS HERE" in p and "Yazılım ve Programlama" in p.split("NO LINKS HERE")[1].split("SCREEN")[0] for p in brain.prompts]
        self.assertEqual(told, [False, True, False, True])

    def test_steps_done_before_an_answer_broke_off_are_kept(self):
        class Broken(FakeBrain):
            def write(self, text, image=None):
                yield 'click "Donanım"\n'
                raise BrainError("network", "bağlantı koptu")
        result = Engine(FakeDesk(HOME, {(100, 200): HARDWARE}), Broken()).run("Donanım bölümünü aç")
        self.assertEqual(result.status, "failed")
        self.assertEqual(len(result.steps), 1)
        self.assertIn("Donanım", result.steps[0])

    def test_a_step_that_broke_may_have_been_done(self):
        desk = FakeDesk(HOME)
        desk.changed = lambda mark, timeout: 1 / 0
        engine = Engine(desk, FakeBrain('click "Donanım"\n'))
        with self.assertRaises(ZeroDivisionError):
            engine.run("Donanım bölümünü aç")
        self.assertIn("yapılmış olabilir", engine.result.steps[0])

    def test_a_look_asked_before_any_screen_was_shown_gets_the_words_first(self):
        full = page("Forum", *((100, 100 + 40 * i, f"Bölüm {i}") for i in range(9)))
        for start, came_up, task, wanted in ((page(""), full, "Kaç bölüm var", 0), (page(""), HOME, "Kaç bölüm var", 1),
                                             (page(""), full, "Ekran görüntüsünde ne görüyorsun", 1), (full, full, "Kaç bölüm var", 1)):
            desk, taken = FakeDesk(start, {"alt+Tab": came_up}), []
            desk.picture = lambda: taken.append(1)
            brain = FakeBrain("key alt+Tab\nlook\n", 'done "Dokuz."')
            Engine(desk, brain).run(task)
            self.assertEqual(len(taken), wanted, (start.title, len(came_up.lines), task))

    def test_the_last_pages_read_stay_with_the_model(self):
        pages = [page(f"Sayfa {i} | Forum", (100, 200, "İleri"), (100, 300, f"içerik {i}")) for i in range(6)]
        desk = FakeDesk(pages[0])
        desk.links = {(100, 200): pages[1]}
        act = desk.act

        def step(capability, params):
            done = act(capability, params)
            desk.links = {(100, 200): pages[min(5, pages.index(desk.now) + 1)]}
            return done
        desk.act = step
        brain = FakeBrain(*['click "İleri"\n'] * 5, 'done "Bitti."')
        Engine(desk, brain).run("Sayfaları oku")
        self.assertEqual([f"içerik {i}" in brain.prompts[-1] for i in range(6)], [False, True, True, True, True, True])

    def test_a_page_passed_on_the_way_does_not_push_out_the_one_read(self):
        listing = page("Bölüm | Forum", (100, 200, "Birinci konu"), (100, 240, "İkinci konu"))
        first = page("Birinci konu | Forum", (100, 300, "ses gelmiyor"))
        second = page("İkinci konu | Forum", (100, 300, "hangi dağıtım"))
        desk = FakeDesk(listing, {(100, 200): first, (100, 240): second, "alt+Left": listing})
        brain = FakeBrain('click "Birinci konu"\n', 'key alt+Left\nclick "İkinci konu"\n', 'done "Bitti."')
        Engine(desk, brain).run("İki konuyu özetle")
        self.assertIn("ses gelmiyor", brain.prompts[-1])
        self.assertIn("hangi dağıtım", brain.prompts[-1])

    def test_the_earlier_words_of_the_chat_come_before_the_task(self):
        brain = FakeBrain('done "Tamam."')
        Engine(FakeDesk(HOME), brain, earlier=(("user", "Donanım bölümünü aç"), ("assistant", "Açtım."))).run("Şimdi ilkine gir")
        self.assertLess(brain.prompts[0].index("user: Donanım"), brain.prompts[0].index("TASK\nŞimdi ilkine gir"))

    def test_after_a_failure_the_model_sees_the_new_screen_and_what_was_done(self):
        brain = FakeBrain('click "Donanım"\nclick "Yok böyle"\ndone "Bitti."', 'done "Bir konu var."')
        desk = FakeDesk(HOME, {(100, 200): HARDWARE})
        result = Engine(desk, brain).run("Donanım")
        self.assertEqual((result.status, result.rounds, len(desk.sent)), ("done", 2, 1))
        self.assertIn("NVMe sıcaklığı", brain.prompts[1])
        self.assertIn('click "Donanım" -> ekran değişti', brain.prompts[1])
        self.assertIn("Yok böyle", brain.prompts[1])

    def test_the_same_failure_ends_the_task(self):
        brain = FakeBrain(*['need "Yok"\ndone "x"'] * 9)
        engine, ticks = Engine(FakeDesk(HOME), brain), itertools.count()
        engine.runner.clock = lambda: next(ticks) * .1
        result = engine.run("x")
        self.assertEqual((result.status, result.rounds), ("failed", 3))

    def test_notes_survive_the_next_screen(self):
        brain = FakeBrain('note "Ana sayfada iki bölüm var."\nclick "Donanım"', 'done "Tamam."')
        Engine(FakeDesk(HOME, {(100, 200): HARDWARE}), brain).run("x")
        self.assertIn("Ana sayfada iki bölüm var.", brain.prompts[1])

    def test_a_plain_sentence_is_the_answer(self):
        result = Engine(FakeDesk(HOME), FakeBrain("Bu bölümde konu yok.")).run("x")
        self.assertEqual((result.status, result.text, result.rounds), ("done", "Bu bölümde konu yok.", 1))

    def test_a_model_error_is_reported(self):
        result = Engine(FakeDesk(HOME), FakeBrain(BrainError("model_quota", "Kota doldu."))).run("x")
        self.assertEqual((result.status, result.text), ("failed", "Kota doldu."))

    def test_change_ignores_a_caret(self):
        size = (480, 270)
        blank = bytes(480 * 270)
        caret, menu = bytearray(blank), bytearray(blank)
        for y in range(100, 112):
            caret[y * 480 + 40] = 255
        for y in range(50, 90):
            menu[y * 480 + 100:y * 480 + 160] = b"\xc8" * 60
        self.assertLess(moved_cells(blank, bytes(caret), size), 3)
        self.assertGreater(moved_cells(blank, bytes(menu), size), 20)

    def test_what_yaver_shows_above_the_window_is_not_a_change(self):
        size, screen = (480, 270), (0, 0, 1920, 1080)
        cells = cells_of({"bounds": {"x": 500, "y": 0, "width": 900, "height": 1000}},
                         [{"bounds": {"x": 880, "y": 10, "width": 120, "height": 106}}], screen, size)
        blank = bytes(480 * 270)

        def with_box(x, y, w, h):
            picture = bytearray(blank)
            for row in range(y // 4, (y + h) // 4):
                picture[row * 480 + x // 4:row * 480 + (x + w) // 4] = b"\xc8" * (w // 4)
            return bytes(picture)
        self.assertEqual(moved_cells(blank, with_box(880, 10, 120, 106), size, cells), 0)
        self.assertEqual(moved_cells(blank, with_box(100, 300, 200, 200), size, cells), 0)
        self.assertGreater(moved_cells(blank, with_box(600, 300, 200, 200), size, cells), 10)


if __name__ == "__main__":
    unittest.main()
