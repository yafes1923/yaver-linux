"""A live tour of an application that the user breaks into: the place is kept, whatever the application is."""
import types
import unittest

from test_motor_runner import FakeDesk, page
from yaver_linux.motor.brain import Call
from yaver_linux.motor.engine import Engine
from yaver_linux.motor.pilot import tour_for
from yaver_linux.motor.program import parse_line
from yaver_linux.motor.tour import Tour, asks_for_tour


class Brain:
    def __init__(self, *programs):
        self.programs, self.asked, self.last, self.hard = list(programs), [], Call(), False

    def write(self, prompt, picture=None):
        self.asked.append(prompt)
        yield self.programs.pop(0)

    def stop(self):
        pass


APP = page("Defter", (60, 20, "Dosya", 50), (160, 20, "Düzen", 50), (300, 300, "Notlar listesi", 200))


class WordsTest(unittest.TestCase):
    def test_who_asks_for_a_tour(self):
        for text in ("Hesap makinesini açıp bana tanıt", "Bana bu programı gezdirir misin", "Kate'i aç, ekran üzerinde anlat"):
            self.assertTrue(asks_for_tour(text), text)
        for text in ("Forumda Yaver'i tanıtan bir konu hazırla", "Saat kaç", "Bana bu hatayı açıkla"):
            self.assertFalse(asks_for_tour(text), text)

    def test_which_words_belong_to_it(self):
        tour = Tour("c", "tanıt", ["A", "B"], now=1, told={1: ["x"]})
        self.assertTrue(tour.open_for("c", "Şu yıldız ne işe yarıyor?"))
        self.assertFalse(tour.open_for("başka", "devam"))
        tour.told[2] = ["y"]
        self.assertTrue(tour.finished)
        self.assertTrue(tour.open_for("c", "Önceki bölüme dön"))
        self.assertFalse(tour.open_for("c", "Hava yarın yağmurlu olacak mı"))
        tour.at -= 5000
        self.assertFalse(tour.open_for("c", "Önceki bölüme dön"))
        self.assertTrue(Tour.enough("Tamam, yeter. Teşekkürler"))
        self.assertFalse(Tour.enough("Tamam, diğer bölüme geç"))

    def test_only_the_new_engine_has_tours(self):
        agent = types.SimpleNamespace(control_engine=lambda: "v1", motor_tour=None)
        self.assertIsNone(tour_for(agent, "c", "Hesap makinesini aç ve tanıt"))
        agent.control_engine = lambda: "v2"
        self.assertEqual(tour_for(agent, "c", "Hesap makinesini aç ve tanıt").request, "Hesap makinesini aç ve tanıt")

    def test_the_steps(self):
        self.assertEqual(str(parse_line('show "Dosya" "Burada açılır."')), 'show "Dosya" "Burada açılır."')
        self.assertEqual(parse_line('show @4,5 "Yıldız."').point, (4, 5))
        self.assertEqual(parse_line("part 2").target, 2)


class TourTest(unittest.TestCase):
    def go(self, desk, brain, tour, words):
        told = []
        return Engine(desk, brain, tour=tour, tell=told.append).run(words), "".join(told)

    def test_told_broken_into_answered_and_gone_on_with(self):
        desk, tour = FakeDesk(APP), Tour("c", "Defter'i tanıt")
        desk.breaks_in = ("Buradan geri alınır.",)
        result, told = self.go(desk, Brain('parts "Menüler | Notlar"\npart 1\nshow "Dosya" "Dosyalar buradan açılır."\n'
                                           'show "Düzen" "Buradan geri alınır."\npart 2\nshow "Notlar listesi" "Notların."\n'), tour, "Defter'i tanıt")
        self.assertEqual(result.status, "stopped")
        self.assertIn("**1. Menüler**", told)
        self.assertNotIn("Notların.", told)
        self.assertEqual((tour.now, tour.cut), (1, "Buradan geri alınır."))

        desk.stop, desk.breaks_in = "", ()
        brain = Brain('show "Dosya" "Bu, dosya menüsü."\ndone "İstersen sürdüreyim."\n')
        result, _told = self.go(desk, brain, tour, "Dosya ne işe yarıyor?")
        self.assertEqual((result.status, tour.now), ("done", 1))
        for part in ("1. Menüler [HERE NOW]", "2. Notlar [not shown yet]", "broke in while this was being said: Buradan geri alınır.", "Dosya ne işe yarıyor?"):
            self.assertIn(part, brain.asked[0])

        result, told = self.go(desk, Brain('part 2\nshow "Notlar listesi" "Notların burada durur."\ndone "Hepsi bu."\n'), tour, "Tamam, diğer bölüme geç")
        self.assertEqual((result.text, tour.now, tour.finished), ("Hepsi bu.", 2, True))
        self.go(desk, Brain('part 1\nshow "Dosya" "Yeniden: dosyalar."\ndone "Tamam."\n'), tour, "Önceki bölüme dön")
        self.assertEqual((tour.now, tour.told[1]), (1, ["Yeniden: dosyalar."]))
        self.assertFalse([s for s in desk.sent if s[0] == "desktop.click"])  # showing never presses anything

    def test_no_section_is_passed_over(self):
        desk, tour = FakeDesk(APP), Tour("c", "Defter'i tanıt")
        brain = Brain('parts "Menüler | Notlar"\npart 1\npart 2\n', 'done "Bitti."\n', 'show "Dosya" "Dosyalar."\npart 2\nshow "Düzen" "Notlar."\ndone "Bitti."\n')
        result, _told = self.go(desk, brain, tour, "Defter'i tanıt")
        self.assertEqual((result.status, len(brain.asked), tour.finished), ("done", 3, True))
        self.assertIn("anlatılmadı", brain.asked[1])

    def test_a_changed_screen_is_read_again(self):
        other = page("Defter — Ayarlar", (300, 300, "Yazı tipi", 100))
        desk, tour = FakeDesk(APP), Tour("c", "tanıt")
        show = desk.show

        def the_user_opens_something(at, text, seconds, app):
            desk.now, desk.version = other, desk.version + 1
            return show(at, text, seconds, app)
        desk.show = the_user_opens_something
        brain = Brain('parts "A | B"\npart 1\nshow "Dosya" "Dosyalar."\nshow "Düzen" "Düzen."\n', 'show "Yazı tipi" "Ayarlardasın."\ndone "Bitti."\n')
        result, told = self.go(desk, brain, tour, "tanıt")
        self.assertEqual(result.status, "done")
        self.assertIn("Yazı tipi", brain.asked[1])
        self.assertNotIn("\nDüzen.", told)

    def test_without_a_tour_its_steps_do_nothing(self):
        desk = FakeDesk(APP)
        result = Engine(desk, Brain('show "Dosya" "x"\n', 'done "Olmadı."\n')).run("Dosya menüsünü aç")
        self.assertEqual((result.status, desk.sent), ("done", []))


if __name__ == "__main__":
    unittest.main()
