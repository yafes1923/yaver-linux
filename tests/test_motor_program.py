import unittest

from yaver_linux.motor.program import MAX_STEPS, LineFeed, ProgramError, Step, parse, parse_line


class ProgramTest(unittest.TestCase):
    def test_every_verb(self):
        steps = parse('click 12\nclick "Donanım"\ntype 14 "Linux"\ntype "Ara" "KDE"\nkey ctrl+L\nscroll down 2\n'
                      'open https://ornek.org\nwait "Sonuç" 3\nneed "Arama"\nlook\nsay "Buldum."\ndone "Bitti."')
        self.assertEqual(steps[:4], [Step("click", 12), Step("click", "Donanım"), Step("type", 14, "Linux"),
                                     Step("type", "Ara", "KDE")])
        self.assertEqual([s.verb for s in steps[4:]], ["key", "scroll", "open", "wait", "need", "look", "say", "done"])
        self.assertEqual(steps[7].amount, 3)

    def test_a_step_runs_only_when_its_line_is_complete(self):
        feed = LineFeed()
        self.assertEqual(feed.feed("click 1"), [])
        self.assertEqual(feed.feed("2\nkey En"), [Step("click", 12)])
        self.assertEqual(feed.feed("ter"), [])
        self.assertEqual(feed.close(), [Step("key", "Enter")])

    def test_a_file_is_opened_by_its_path_and_in_a_named_program(self):
        step = parse_line('open "~/resim/a b.png" "Gwenview"')
        self.assertEqual((step.verb, step.target, step.text), ("open", "~/resim/a b.png", "Gwenview"))
        self.assertEqual(parse_line('open "KCalc"').target, "KCalc")
        with self.assertRaises(ProgramError):
            parse_line('open "KCalc" "Gwenview"')

    def test_line_break_inside_a_text(self):
        feed = LineFeed()
        self.assertEqual(feed.feed('type "bir\n'), [])
        self.assertEqual(feed.feed('iki"\n'), [Step("type", "", "bir\niki")])

    def test_quotation_marks_inside_a_text(self):
        self.assertEqual(parse_line('done "O "tamam" dedi"').text, 'O "tamam" dedi')

    def test_a_full_stop_behind_the_quotes(self):
        self.assertEqual([parse_line(line).text for line in ('done "Bitti".', 'say "Konu: "Sanal ortam"".')], ["Bitti", 'Konu: "Sanal ortam"'])
        for line in ('click "Gönder".', 'type "abc".', 'done "Bitti" 3'):
            with self.subTest(line), self.assertRaises(ProgramError):
                parse_line(line)

    def test_refusals(self):
        for line in ('rm -rf /', 'click', 'click 1 2', 'type 3 Linux', 'key ctrl+alt+rm', 'open', 'type 3 "yarım',
                     'wait "x" çok', 'scroll sideways', 'look 3'):
            with self.subTest(line), self.assertRaises(ProgramError):
                parse_line(line)

    def test_a_remark_is_told_and_not_run(self):
        self.assertEqual(parse_line("Donanım bölümünü açıyorum."), Step("say", text="Donanım bölümünü açıyorum."))
        for line in ("Click 12", "donanım bölümünü açıyorum.", "Donanım bölümü"):
            with self.subTest(line), self.assertRaises(ProgramError):
                parse_line(line)

    def test_nothing_runs_after_the_end(self):
        self.assertEqual([s.verb for s in parse('ask "Hangisi?"\nclick 3')], ["ask"])

    def test_a_message_that_starts_by_repeating_the_last_step(self):
        feed = LineFeed()
        steps = feed.feed("key Tab\nkey Tab\n\f") + feed.feed("key Tab\n\fkey Tab\nkey Enter\f") + feed.close()
        self.assertEqual([s.target for s in steps], ["Tab", "Tab", "Enter"])

    def test_step_limit(self):
        with self.assertRaises(ProgramError):
            parse("key Tab\n" * (MAX_STEPS + 1))

    def test_written_form_reads_back(self):
        for step in parse('click 12\nclick "A b"\ntype 14 "Li\\"nux"\nkey Enter\nscroll down 2\nwait "S" 3\ndone "ok"'):
            self.assertEqual(parse_line(str(step)), step)

    def test_a_key_that_writes_a_character_is_typed(self):
        for name, sign in (("slash", "/"), ("Asterisk", "*"), ("equal", "=")):
            step = parse(f"key {name}")[0]
            self.assertEqual((step.verb, step.text), ("type", sign))
        self.assertEqual(parse("key ctrl+l")[0].verb, "key")

    def test_a_point_says_what_is_there(self):
        step = parse('click @640,410 "gönder simgesi"')[0]
        self.assertEqual((step.point, step.text), ((640, 410), "gönder simgesi"))
        for line in ("click @640,410", 'click @640,410 " "', 'type @640,410 "x"'):
            with self.assertRaises(ProgramError, msg=line):
                parse(line)


if __name__ == "__main__":
    unittest.main()
