import unittest

from yaver_linux.motor.program import LineFeed, parse, parse_line
from yaver_linux.motor.runner import Runner
from yaver_linux.motor.world import Ambiguous, Reading, World


def page(title, *lines, window=1):
    return Reading(window, "brave-browser", title, tuple(lines))


HOME = page("Forum", (100, 200, "Donanım"), (100, 240, "Yazılım"), (400, 20, "Ara"))
HARDWARE = page("Donanım | Forum", (100, 200, "Ekran kartı önerisi"), (100, 240, "NVMe sıcaklığı"), (400, 20, "Ara"))


class FakeDesk:
    """A screen that goes to the next page when the right place is clicked."""

    def __init__(self, start, links=None, refuse=()):
        self.now, self.links, self.refuse = start, links or {}, set(refuse)
        self.sent, self.version, self.stop, self.reads = [], 0, "", 0
        self.no_field = False
        self.refusal = ""  # who says no: user | policy
        self.later = None  # a page that appears only while somebody waits

    def read(self):
        self.reads += 1
        return self.now

    def front(self):
        return Reading(self.now.window, self.now.app, self.now.title, ((0, 0, 1000, 800),))

    def glance(self, front, x, y, width):
        self.glances = getattr(self, "glances", 0) + 1
        return [(a, b, text, rest[0] if rest else 8 * len(text)) for a, b, text, *rest in self.now.lines if abs(a - x) < 80 and abs(b - y) < 24]

    def act(self, capability, params):
        self.sent.append((capability, params))
        if capability in self.refuse:
            return False, "Yaver politikası: izin yok"
        goal = self.links.get((params.get("x"), params.get("y"))) or self.links.get(params.get("key")) or self.links.get(params.get("url"))
        if capability == "desktop.type_text" and not self.no_field:
            self.version += 1
        if goal:
            self.now, self.version = goal, self.version + 1
        return True, ""

    def windows(self):
        return [(1, "brave-browser", "Forum - Brave"), (2, "org.kde.kate", "notlar.md — Kate"), (3, "org.kde.kate", "liste.md — Kate")]

    def refused(self):
        return self.refusal

    def spot(self, x, y):
        return x, y

    def settled(self):
        pass

    def mark(self):
        return self.version

    def changed(self, mark, timeout_s):
        if self.version == mark and self.later:
            self.now, self.later, self.version = self.later, None, self.version + 1
        return self.version != mark

    def differs(self, mark):
        return self.version != mark

    def stirred(self, mark):
        return self.version != mark or getattr(self, "small", False)

    def spread(self, mark):
        return getattr(self, "selected", 0)

    def written(self, front, mark):
        return getattr(self, "field", [])

    def named(self, front, words):
        return getattr(self, "controls", {}).get(words)

    def picture(self):
        return None

    def stopped(self):
        return self.stop

    def label_at(self, now, x, y):
        return getattr(self, "labels", {}).get((x, y), "")

    def hint_at(self, now, x, y):
        self.sent.append(("hover", (x, y)))
        return getattr(self, "hints", {}).get((x, y), "")

    def show(self, at, text, seconds, app):
        self.sent.append(("show", at, text))
        if text in getattr(self, "breaks_in", ()):
            self.stop = "Kullanıcı yeni bir şey yazdı."
        return True, ""

    def only_the_user(self):
        return getattr(self, "waits", "")

    def while_writing(self):
        pass

    def rest(self, seconds):
        self.sent.append(("rest", seconds))


class WorldTest(unittest.TestCase):
    def test_numbers_stay_with_their_element(self):
        world = World()
        world.update(HOME)
        number = world.find("Yazılım").number
        world.update(page("Forum", (103, 98, "Yazılım"), (100, 60, "Donanım"), (100, 300, "Yeni")))
        self.assertEqual(world.get(number).text, "Yazılım")
        self.assertEqual(world.get(number).y, 98)
        self.assertTrue(world.find("Yeni").new)

    def test_the_same_word_elsewhere_on_a_new_page_is_another_element(self):
        world = World()
        world.update(HOME)
        section, search = world.find("Donanım").number, world.find("Ara").number
        world.update(page("Donanım | Forum", (300, 90, "Donanım"), (400, 20, "Ara")))
        self.assertIsNone(world.get(section))
        self.assertEqual(world.get(search).text, "Ara")

    def test_a_page_that_only_renames_itself_keeps_its_numbers(self):
        form = [(100, 40, "Etkinlik kaydı"), (100, 80, "Ad"), (100, 120, "Şehir"), (100, 160, "Kayıt ol"), (300, 20, "Yardım"), (400, 20, "Ana sayfa")]
        world = World()
        world.update(page("Etkinlik kaydı", *form))
        button = world.find("Kayıt ol").number
        world.update(page("Hoş geldin", *[(x, y + 60, text) for x, y, text in form]))
        self.assertEqual(world.get(button).y, 220)
        # Another page that shares only its menu is another page.
        world.update(page("Hesap", (300, 20, "Yardım"), (400, 20, "Ana sayfa"), (100, 500, "Kayıt ol"), (100, 90, "Parola"), (100, 130, "Silinecekler")))
        self.assertIsNone(world.get(button))

    def test_filling_in_a_form_leaves_it_the_same_page(self):
        world, before = World(), page("Kayıt", (100, 40, "Etkinlik"), (300, 20, "Çerez uyarısı"), (100, 80, "Ad"), (100, 100, "▭ boş alan"),
                                      (100, 120, "Şehir"), (100, 160, "Kayıt ol"))
        after = page("Hoş geldin", (100, 10, "Etkinlik"), (100, 50, "Ad"), (100, 70, "Deneme"), (100, 90, "Şehir"), (100, 130, "Kayıt ol"))
        for filled in (True, False):
            world.update(before)
            button = world.find("Kayıt ol").number
            world.update(after, filled=filled)
            self.assertEqual(world.get(button) is not None, filled)
            world = World()

    def test_empty_fields_are_told_apart_by_their_label(self):
        def form(down):
            return page("Kayıt", (100, 80 + down, "Ad"), (200, 100 + down, "▭ boş alan", 180, "", "Ad"),
                        (100, 140 + down, "Şehir"), (200, 160 + down, "▭ boş alan", 180, "", "Şehir"))
        world = World()
        world.update(form(50))
        city = next(n for n, e in world.elements.items() if e.own == "Şehir" and e.text != "Şehir")
        world.update(form(0))  # a bar above closed
        self.assertEqual((world.get(city).y, world.get(city).own), (160, "Şehir"))

    def test_marks_the_reader_misses_do_not_hide_a_name(self):
        world = World()
        world.update(page("L", (10, 10, "Kiși ekle"), (10, 50, "Dūşünüyor"), (10, 90, "Kayit ol")))
        number = world.find("Kişi ekle").number
        self.assertEqual(world.find("Kayıt ol").text, "Kayit ol")
        world.update(page("L", (10, 200, "Kişi ekle"), (10, 50, "Duşünüyor"), (10, 90, "Kayıt ol")))
        self.assertEqual(world.get(number).y, 200)
        world.update(page("L", (10, 10, "Açı"), (10, 50, "Acı")))
        self.assertEqual(world.find("Acı").y, 50)  # the exact spelling comes first
        with self.assertRaises(Ambiguous):
            world.find("Āci")  # fits neither exactly, both without marks

    def test_a_number_is_never_reused(self):
        world = World()
        world.update(HOME)
        old = set(world.elements)
        world.update(page("Başka", (100, 200, "Sil"), window=2))
        self.assertFalse(old & set(world.elements))

    def test_repeated_words_do_not_take_each_others_number(self):
        world = World()
        world.update(page("L", (10, 10, "Sil"), (10, 50, "Sil")))
        first = {e.number: e.y for e in world.elements.values()}
        world.update(page("L", (10, 90, "Sil"), (10, 130, "Sil")))
        self.assertFalse(set(first) & set(world.elements))

    def test_find_prefers_the_exact_name_and_refuses_a_choice(self):
        world = World()
        world.update(page("L", (1, 1, "Ara"), (1, 40, "Konularda ara"), (1, 80, "Yeni konu"), (1, 120, "Son konu")))
        self.assertEqual(world.find("ARA").text, "Ara")
        self.assertIsNone(world.find("Aralık"))
        with self.assertRaises(Ambiguous):
            world.find("konu")

    def test_words_inside_a_longer_line(self):
        world = World()
        world.update(page("L", (200, 10, "Forumlar > Linux Dağıtımları", 280)))
        element = world.find("Linux Dağıtımları")
        self.assertAlmostEqual(element.middle_of("Linux Dağıtımları"), 255, delta=3)
        self.assertAlmostEqual(element.middle_of("Forumlar"), 100, delta=3)

    def test_a_long_screen_keeps_its_end(self):
        world = World()
        world.update(page("L", *[(10, 20 * i, f"satır numarası {i}") for i in range(200)], (10, 9000, "Kaydet")))
        text = world.render(1000)
        self.assertLessEqual(len(text), 1060)
        self.assertIn("Kaydet", text)
        self.assertIn("gösterilmedi", text)


class RunnerTest(unittest.TestCase):
    def test_a_chain_follows_the_screen(self):
        desk = FakeDesk(HOME, {(100, 200): HARDWARE})
        out = Runner(desk).run(parse('click "Donanım"\nclick "NVMe sıcaklığı"\ndone "Açtım."'))
        self.assertEqual((out.status, out.text), ("done", "Açtım."))
        self.assertEqual([(p["x"], p["y"]) for _c, p in desk.sent], [(100, 200), (100, 240)])

    def test_an_old_number_does_not_hit_the_new_page(self):
        desk = FakeDesk(HOME, {(100, 200): HARDWARE})
        runner = Runner(desk)
        world = runner.look()
        a, b = world.find("Donanım").number, world.find("Yazılım").number
        out = runner.run(parse(f'click {a}\nclick {b}\ndone "Bitti."'))
        self.assertEqual(out.status, "failed")
        self.assertEqual(len(desk.sent), 1)

    def test_the_rest_is_dropped_after_a_refusal(self):
        desk = FakeDesk(HOME, refuse={"desktop.type_text"})
        out = Runner(desk).run(parse('type "Ara" "x"\nkey Enter\ndone "Aradım."'))
        self.assertEqual(out.status, "failed")
        self.assertIn("izin yok", out.text)
        self.assertNotIn("desktop.press_key", [c for c, _ in desk.sent])

    def test_it_waits_for_a_late_page(self):
        desk = FakeDesk(HOME)
        desk.later = HARDWARE
        out = Runner(desk).run(parse('wait "NVMe sıcaklığı" 2'))
        self.assertEqual(out.status, "ran")

    def test_the_user_stops_it_between_steps(self):
        desk = FakeDesk(HOME, {(100, 200): HARDWARE})

        def steps():
            yield from parse('click "Donanım"')
            desk.stop = "Kullanıcı devraldı"
            yield from parse('click "NVMe sıcaklığı"')
        out = Runner(desk).run(steps())
        self.assertEqual((out.status, len(desk.sent)), ("stopped", 1))

    def test_a_point_needs_the_picture_of_this_screen(self):
        desk = FakeDesk(HOME, {(100, 200): HARDWARE})
        runner = Runner(desk)
        runner.look()
        self.assertEqual(runner.run(parse('click @5,5 "boş alan"')).status, "failed")
        runner.look()
        runner.picture = True
        self.assertEqual(runner.run(parse('click @5,5 "boş alan"\ntype "x"\nclick "Donanım"\nclick @5,5 "boş alan"')).status, "failed")
        self.assertEqual([c for c, _ in desk.sent], ["desktop.click", "desktop.type_text", "desktop.click"])

    def test_typing_into_the_field_just_clicked(self):
        desk = FakeDesk(HOME, {(400, 20): HARDWARE})
        runner = Runner(desk)
        number = runner.look().find("Yazılım").number
        desk.links = {(100, 240): page("Forum", (100, 200, "Donanım"))}  # the hint inside the field disappears
        out = runner.run(parse(f'click {number}\ntype {number} "abc"'))
        self.assertEqual((out.status, [c for c, _ in desk.sent]), ("ran", ["desktop.click", "desktop.type_text"]))

    def test_a_window_is_chosen_only_when_one_fits(self):
        desk = FakeDesk(HOME)
        self.assertEqual(Runner(desk).run(parse('window "NOTLAR"')).status, "ran")
        self.assertEqual(desk.sent, [("desktop.activate_window", {"window_id": 2})])
        self.assertEqual(Runner(desk).run(parse('window "kate"')).status, "failed")

    def test_text_that_went_nowhere_ends_it(self):
        desk = FakeDesk(HOME)
        desk.no_field = True
        out = Runner(desk).run(parse('type "abc"\nkey Enter'))
        self.assertEqual((out.status, len(desk.sent)), ("failed", 1))

    def test_clicks_without_effect_end_it(self):
        desk = FakeDesk(HOME)
        out = Runner(desk).run(parse('click "Donanım"\nclick "Donanım"\nclick "Donanım"'))
        self.assertEqual((out.status, len(desk.sent)), ("failed", 2))

    def test_words_that_do_nothing_are_not_pressed_again(self):
        desk = FakeDesk(HOME, {(400, 20): HARDWARE, "alt+Left": HOME})
        runner = Runner(desk)
        press = lambda text: runner.run(parse(text))
        press('click "Donanım"\nclick "Donanım"')
        desk.now, desk.version = HARDWARE, desk.version + 1  # elsewhere and back: the same page with the same heading
        press('look')
        desk.now, desk.version = HOME, desk.version + 1
        sent = len(desk.sent)
        out = press('click "Donanım"')
        self.assertEqual((out.status, len(desk.sent)), ("failed", sent))
        self.assertIn("başlık", out.text)
        press('type "abc"')  # a form was filled in: the button may work now
        desk.links = {(100, 200): HARDWARE}
        self.assertEqual(press('click "Donanım"').status, "ran")

    def test_a_list_that_was_still_opening(self):
        from yaver_linux.agent import desktop_backend
        from pathlib import Path
        said = "Tıklanacak yer, okunduğundan beri değişti; tıklanmadı. Önce ekrana yeniden bak."
        self.assertIn(said, Path(desktop_backend.__file__).read_text())
        for times, moves_to, status in ((1, 230, "ran"), (2, 230, "failed"), (1, None, "failed")):
            desk = FakeDesk(HOME, {(100, 230): HARDWARE})
            real, left = desk.act, [times]

            def act(capability, params):
                if left[0]:
                    left[0] -= 1
                    desk.now = page("Forum", *([(100, moves_to, "Donanım")] if moves_to else []), (100, 300, "Yazılım"))
                    return False, said
                return real(capability, params)
            desk.act = act
            self.assertEqual(Runner(desk).run(parse('click "Donanım"')).status, status, (times, moves_to))
            self.assertEqual([p["y"] for _c, p in desk.sent], [230] if status == "ran" else [])

    def test_a_bad_line_never_reaches_the_desktop(self):
        desk = FakeDesk(HOME, {(100, 200): HARDWARE})
        feed = LineFeed()

        def steps():
            yield from feed.feed('click "Donanım"\nsil hepsini\nclick "Ara"\n')
        self.assertEqual(Runner(desk).run(steps()).status, "failed")
        self.assertEqual(desk.sent, [])


FOLDER = Reading(5, "org.kde.dolphin", "deneme — Dolphin", ((100, 200, "rapor.txt", 60), (100, 240, "nisan.txt", 60)))


class SpareTheDocumentTest(unittest.TestCase):
    def outcome(self, program, request="yeni bir belgeye yaz", selected=300, wrote=()):
        desk = FakeDesk(FOLDER, links={"ctrl+a": FOLDER})
        desk.selected = selected
        runner = Runner(desk)
        runner.request = request
        runner.wrote.update(wrote)
        out = runner.run(parse(program))
        return out, [c for c, _p in desk.sent]

    def test_a_whole_text_of_the_user_is_not_typed_over(self):
        for last in ('type "x"', "key Delete", "key BackSpace", "key ctrl+v"):
            out, sent = self.outcome(f"key ctrl+a\n{last}\n")
            self.assertEqual((out.status, sent), ("failed", ["desktop.press_key"]), last)
            self.assertIn("ctrl+n", out.text)

    def test_a_field_ones_own_text_and_a_clear_order_are_free(self):
        for more in ({"selected": 30}, {"wrote": (FOLDER.window,)}, {"request": "belgedeki metnin tamamını sil"}):
            self.assertEqual(self.outcome('key ctrl+a\ntype "x"\n', **more)[0].status, "ran", more)


class OpenPathTest(unittest.TestCase):
    def sent(self, line):
        desk = FakeDesk(page("Boş"))
        out = Runner(desk).run([parse_line(line)])
        return desk.sent, out

    def test_a_path_goes_through_the_checked_file_opener(self):
        import os
        home = os.path.expanduser("~")
        self.assertEqual(self.sent('open "~/a.png" "Gwenview"')[0], [("desktop.open_path", {"path": f"{home}/a.png", "app": "Gwenview"})])
        for outside in ("/etc/passwd", "~/../../etc/passwd"):
            sent, out = self.sent(f'open "{outside}"')
            self.assertEqual((sent, out.status, out.missing), ([], "failed", True))


class CheapLooksTest(unittest.TestCase):
    """The whole window is read when its words are needed, and not before every key."""

    def test_keys_and_text_need_only_the_window(self):
        desk = FakeDesk(FOLDER, {"Return": FOLDER})
        out = Runner(desk).run(parse('key ctrl+shift+n\ntype "Raporlar"\nkey Return\nwait "deneme"\n'))
        self.assertEqual((out.status, desk.reads), ("ran", 0))
        self.assertEqual(desk.sent[0][1]["window_id"], 5)

    def test_in_a_browser_the_page_is_still_read_first(self):
        desk = FakeDesk(HOME)
        Runner(desk).run(parse("key Tab\n"))
        self.assertEqual(desk.reads, 1)

    def test_a_short_word_that_moves_little_was_written(self):
        desk = FakeDesk(FOLDER)
        desk.no_field, desk.small = True, True
        self.assertEqual(Runner(desk).run(parse('type "a.txt"\n')).status, "ran")

    def test_what_the_field_really_holds_is_checked_before_enter(self):
        desk = FakeDesk(FOLDER)
        desk.field = ["ozet.txt.txt"]  # the old ending was not selected
        out = Runner(desk).run(parse('type "ozet.txt"\nkey Return\n'))
        self.assertEqual((out.status, [c for c, _p in desk.sent]), ("failed", ["desktop.type_text"]))
        self.assertIn("ozet.txt.txt", out.text)

    def test_a_number_that_lost_a_key_is_no_success(self):
        for held, status in ((["1964,35+9,0", "1.973,35"], "failed"), (["1.964,35+499,90", "2.464,25"], "ran"), (["Gider"], "ran"), ([], "ran")):
            desk = FakeDesk(FOLDER)
            desk.field = held
            out = Runner(desk).run(parse('type "1964.35+499.90"\nkey Return\n'))
            self.assertEqual(out.status, status, held)

    def test_a_list_of_suggestions_below_the_field_is_no_mistake(self):
        desk = FakeDesk(FOLDER)
        desk.field = ["Ara: ozet", "ozet.txt", "ozetler"]
        self.assertEqual(Runner(desk).run(parse('type "ozet"\n')).status, "ran")

    def test_a_control_is_found_by_the_program_and_seen_on_the_screen(self):
        desk = FakeDesk(FOLDER)
        desk.controls = {"rapor.txt": (102, 196, "rapor.txt", 70, "", "rapor.txt")}
        out = Runner(desk).run(parse('click "rapor.txt"\n'))
        self.assertEqual((out.status, desk.reads, desk.sent[0][1]["x"]), ("ran", 0, 100))

    def test_a_name_that_is_not_seen_there_is_looked_for_on_the_page(self):
        desk = FakeDesk(FOLDER)
        desk.controls = {"rapor.txt": (500, 600, "rapor.txt", 70, "", "rapor.txt")}  # says another place than the screen
        Runner(desk).run(parse('click "rapor.txt"\n'))
        self.assertEqual((desk.reads, desk.sent[0][1]["x"], desk.sent[0][1]["y"]), (1, 100, 200))

    def test_what_moved_while_the_model_wrote_is_pressed_where_it_is_now(self):
        desk = FakeDesk(FOLDER)
        runner = Runner(desk)
        number = runner.look().find("nisan.txt").number
        desk.now, desk.version = Reading(5, FOLDER.app, FOLDER.title, ((100, 200, "yeni.txt", 60), (100, 240, "rapor.txt", 60), (100, 280, "nisan.txt", 60))), 9
        runner.run(parse(f"click {number}\n"))
        self.assertEqual(desk.sent[0][1]["y"], 280)

    def test_the_stricter_of_two_names_counts(self):
        desk = FakeDesk(Reading(5, "app", "Pencere", ((100, 200, "Tamam", 40, "", "Dosyayı sil"),)))
        runner = Runner(desk)
        runner.run(parse('click "Tamam"\n'))
        self.assertEqual(desk.sent[0][1]["purpose"], "Dosyayı sil")


if __name__ == "__main__":
    unittest.main()
