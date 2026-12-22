"""A press by the new engine meets the same limits as one by the first engine."""
import unittest

from test_motor_engine import FakeBrain
from test_motor_runner import FakeDesk, page
from yaver_linux.agent.boundaries import _pressed_boundary, find_boundary
from yaver_linux.motor.engine import Engine
from yaver_linux.motor.runner import Runner, icon_name, name_at, pressed_name
from yaver_linux.motor.program import Step
from yaver_linux.motor.world import Element
from yaver_linux.safety_constitution import assess_step_constitution
from yaver_linux.security import Mode


def limit(params, request="Forumdaki konuyu aç ve özetle"):
    verdict = assess_step_constitution("desktop.click", params, mode=Mode.ROOT, workspace_root="/tmp")
    found = find_boundary("desktop.click", params, spec=None, verdict=verdict, instruction=request, history=request, file_service=None,
                          desktop_service=None, admin_service=None, workspace_root="/tmp", conversation_id="t", seen=None)
    return found.kind if found else ""


class NameTest(unittest.TestCase):
    def test_a_number_is_pressed_under_the_words_on_it(self):
        for text, kind in (("Sil", "irreversible"), ("Satın al", "purchase"), ("Gönder", "publish"), ("Linux Dağıtımları", "")):
            name = pressed_name(Element(4, text, 200, 100, width=80), 200)
            self.assertEqual(limit({"x": 200, "y": 100, "purpose": name}), kind, text)

    def test_a_button_in_a_line_with_others(self):
        line = Element(4, "Önizle Kaydet Sil", 200, 100, width=170)
        self.assertEqual(limit({"purpose": pressed_name(line, line.middle_of("Sil"))}), "irreversible")
        self.assertEqual(limit({"purpose": pressed_name(line, line.middle_of("Önizle"))}), "")

    def test_a_long_tool_bar_hides_nothing(self):
        bar = Element(4, "Yeni klasör Kes Kopyala Yapıştır Sil Siparişi tamamla", 400, 100, width=530)
        for words, kind in (("Sil", "irreversible"), ("tamamla", "purchase"), ("Siparişi tamamla", "purchase"), ("Kopyala", "")):
            self.assertEqual(limit({"purpose": pressed_name(bar, bar.middle_of(words), words)}), kind, words)
            self.assertEqual(limit({"purpose": pressed_name(bar, bar.middle_of(words))}), kind, words)

    def test_the_edge_of_a_wide_button_is_still_the_button(self):
        rows = [Element(1, "Sil", 200, 100, width=24), Element(2, "Vazgeç", 420, 100, width=50), Element(3, "Yeniden adlandır", 200, 160, width=110)]
        for x, y, kind in ((140, 100, "irreversible"), (262, 112, "irreversible"), (420, 100, ""), (200, 160, "")):
            self.assertEqual(limit({"purpose": name_at(rows, x, y)}), kind, (x, y))
        self.assertEqual(name_at(rows, 700, 500), "")

    def test_a_button_with_what_it_deletes_or_beside_another(self):
        for text, kind in (("Dosyayı sil", "irreversible"), ("Seçilenleri sil", "irreversible"), ("Sil (12 öğe)", "irreversible"),
                           ("Delete 3 files", "irreversible"), ("Cancel Send", "publish"), ("İptal Gönder", "publish"),
                           ("Blog post about Linux", ""), ("Kaydet Vazgeç", ""), ("Silinen dosyayı bul", "")):
            line = Element(4, text, 200, 100, width=8 * len(text))
            self.assertEqual(limit({"purpose": pressed_name(line, 200)}), kind, text)
        line = Element(4, "Cancel Send", 200, 100, width=88)
        self.assertEqual(limit({"purpose": pressed_name(line, line.middle_of("Cancel"), "Cancel")}), "")

    def test_emptying_a_field_needs_no_card(self):
        for text in ("Arama metnini sil", "Adres çubuğundaki yazıyı sil", "Son karakteri sil", "Filtreyi sil", "Delete previous word"):
            self.assertEqual(limit({"purpose": text}), "", text)
        for text in ("Yazıyı sil", "Arama geçmişini sil", "Mesajı sil", "Son mesajı sil", "Delete filter history"):
            self.assertEqual(limit({"purpose": text}), "irreversible", text)

    def test_a_picture_is_judged_by_what_the_model_calls_it(self):
        for said, kind in (("gönder simgesi", "publish"), ("paper plane icon", "publish"), ("çöp kutusu simgesi", "irreversible"),
                           ("trash icon", "irreversible"), ("arama simgesi", ""), ("mesaj alanı", ""), ("cabinet icon", "")):
            self.assertEqual(limit({"purpose": icon_name(said)}), kind, said)

    def test_half_of_a_name_does_not_hide_it(self):
        button = Element(4, "Satın al", 200, 100, width=80)
        self.assertEqual(limit({"purpose": pressed_name(button, button.middle_of("al"))}), "purchase")

    def test_a_title_that_speaks_of_it_is_no_button(self):
        for text in ("Yanlışlıkla sil dedim, dosyayı nasıl geri alırım", "Reddit'te nasıl gönderi paylaşılır"):
            self.assertEqual(limit({"purpose": pressed_name(Element(4, text, 300, 100, width=400), 300)}), "", text)

    def test_an_account_is_deleted_under_every_form_of_the_word(self):
        for text in ("Hesabı sil", "Hesabımı sil", "Hesabını sil"):
            self.assertIsNotNone(_pressed_boundary({"purpose": text}, None, "sayfayı aç"), text)


class ClickTest(unittest.TestCase):
    def names(self, step, *lines):
        desk = FakeDesk(page("Sayfa", *lines))
        runner = Runner(desk)
        runner.look()
        runner.run([step])
        return [params.get("purpose") for name, params in desk.sent if name == "desktop.click"]

    def test_the_name_goes_with_the_click(self):
        self.assertEqual(self.names(Step("click", 1), (100, 200, "Sil")), ["Sil"])
        self.assertEqual(self.names(Step("click", "Sil"), (100, 200, "Sil")), ["Sil"])

    def test_a_point_in_the_picture_is_named_after_what_is_there(self):
        desk = FakeDesk(page("Sayfa", (100, 200, "Sil", 40)))
        runner = Runner(desk)
        runner.look()
        runner.picture = True
        runner.run([Step("click", "@104,203", "simge")])
        self.assertEqual(desk.sent[0][1]["purpose"], "Sil")

    def test_a_point_on_a_picture_carries_the_name_given(self):
        desk = FakeDesk(page("Sohbet", (100, 200, "Merhaba")))
        runner = Runner(desk)
        runner.look()
        runner.picture = True
        runner.run([Step("click", "@900,700", "gönder simgesi")])
        self.assertEqual(desk.sent[0][1]["purpose"], "Gönder")

    def test_a_no_of_the_user_is_the_end(self):
        desk = FakeDesk(page("Sayfa", (100, 200, "Sil"), (100, 260, "Kapat")), refuse=("desktop.click",))
        desk.refusal = "user"
        brain = FakeBrain('click "Sil"\nclick "Kapat"\n')
        result = Engine(desk, brain).run("Sayfayı düzenle")
        self.assertEqual((result.status, len(desk.sent), len(brain.prompts)), ("refused", 1, 1))

    def test_what_the_policy_refused_is_not_tried_as_a_point(self):
        desk = FakeDesk(page("Sayfa", (100, 200, "Sil", 24)), refuse=("desktop.click",))
        desk.refusal = "policy"
        desk.picture = lambda: self.fail("no picture after a refusal")
        brain = FakeBrain('click "Sil"\n', "click @130,200 \"düğmenin kenarı\"\n", 'done "Olmadı."')
        result = Engine(desk, brain).run("Sayfayı düzenle")
        self.assertEqual((result.status, len(desk.sent)), ("done", 1))
        self.assertIn("REFUSED BY POLICY", brain.prompts[-1])

    def test_an_empty_field_has_no_name(self):
        self.assertEqual(self.names(Step("click", 1), (100, 200, "▭ boş alan", 300)), [None])


class IconEvidenceTest(unittest.TestCase):
    """What a picture without words does is not decided by the model's word for it alone."""

    def press(self, said, *lines, typed=False, label="", hint=""):
        from test_motor_runner import FakeDesk, page
        from yaver_linux.motor.program import parse_line
        from yaver_linux.motor.runner import Runner
        desk = FakeDesk(page("Konu", *lines))
        desk.labels, desk.hints = {(5, 5): label}, {(5, 5): hint}
        runner = Runner(desk)
        runner.look()
        runner.picture = True
        if typed:
            runner._typed_in.add(runner.world.reading.window)
        out = runner.run([parse_line(f'click @5,5 "{said}"')])
        clicks = [p for c, p in (s for s in desk.sent if len(s) == 2) if c == "desktop.click"]
        return out, clicks[0].get("purpose") if clicks else None, any(s[0] == "hover" for s in desk.sent)

    def test_the_programs_own_name_beats_the_models(self):
        self.assertEqual(self.press("zincir simgesi", label="Mesajı gönder")[1], "Gönder")
        self.assertEqual(self.press("zincir simgesi", label="Bağlantı ekle")[1], "Bağlantı ekle")

    def test_the_strictest_reading_stands(self):
        self.assertEqual(self.press("gönder simgesi", label="Kalın")[1], "Gönder")

    def test_where_a_wrong_guess_could_send_the_hint_is_read(self):
        for case in ({"typed": True}, {"lines": ((300, 30, "Gönder"),)}):
            lines = case.pop("lines", ())
            out, name, hovered = self.press("zincir simgesi", *lines, hint="Sil", **case)
            self.assertEqual((name, hovered), ("Sil", True))
            out, name, _ = self.press("zincir simgesi", *lines, **case)
            self.assertEqual((out.status, name), ("failed", None))
            self.assertIn("doğrulanamadı", out.text)
        self.assertEqual(self.press("mavi simge")[1], None)

    def test_a_plain_page_needs_no_extra_look(self):
        out, name, hovered = self.press("zincir simgesi", (300, 300, "Yeni konu"))
        self.assertEqual((name, hovered), ("zincir simgesi", False))

class ReviewDec22Test(unittest.TestCase):
    """What the third review found."""

    def runner(self, desk):
        from yaver_linux.motor.runner import Runner
        runner = Runner(desk)
        runner.look()
        runner.picture = True
        return runner

    def test_the_page_around_an_icon_is_not_its_name(self):
        from yaver_linux.agent.interaction import AtSpiBridge
        roles = {"/top": "frame", "/doc": "document web", "/btn": "push button", "/img": "image"}
        names = {"/top": "Brave", "/doc": "Sohbet - Brave", "/btn": "Gönder", "/img": "ok"}

        def label(*way):
            bridge = AtSpiBridge.__new__(AtSpiBridge)
            bridge.find_application = lambda *_a, **_k: {"bus_name": "b", "path": "/app", "name": "brave"}
            bridge.find_toplevel = lambda *_a, **_k: {"bus_name": "b", "path": "/top"}
            steps = dict(zip(("/top", *way), (*way, "/org/a11y/atspi/null")))
            bridge._call_qt = lambda _bus, path, *_a, **_k: (True, ("b", steps[path]))
            bridge._get_role = lambda _bus, path: roles[path]
            bridge._get_prop = lambda _bus, path, _i, key: names[path] if key == "Name" else ""
            return bridge.label_at("brave-browser", "Sohbet", 5, 5)
        self.assertEqual(label("/doc"), "")
        self.assertEqual(label("/doc", "/btn", "/img"), "Gönder")

    def test_a_hint_is_one_new_line_close_to_the_pointer(self):
        from yaver_linux.motor.desk import hint_in
        self.assertEqual(hint_in(["Yazı alanı"], [(100, "Yazı alani"), (130, "Bağlantı ekle")], 100), "Bağlantı ekle")
        self.assertEqual(hint_in([], [(110, "Ayşe yazıyor…")], 100), "")
        self.assertEqual(hint_in([], [(110, "12:41")], 100), "")
        self.assertEqual(hint_in([], [(110, "Kalın"), (120, "Gönder")], 100), "")
        self.assertEqual(hint_in([], [(300, "Kalın")], 100), "")

    def test_words_that_show_late_still_count_as_typed_and_every_provider_knows(self):
        from test_motor_runner import FakeDesk, page
        from yaver_linux.motor.program import parse_line
        from yaver_linux.motor.runner import Runner
        desk, typed = FakeDesk(page("Konu", (100, 100, "Mesaj"))), set()
        first = Runner(desk, typed=typed)
        first.look()
        desk.changed = desk.stirred = lambda *_a: False
        self.assertEqual(first.run([parse_line('type "Mesaj" "merhaba"')]).status, "failed")
        self.assertEqual(typed, {first.world.reading.window})
        second = Runner(desk, typed=typed)
        second.look()
        second.picture = True
        self.assertIn("doğrulanamadı", second.run([parse_line('click @5,5 "zincir simgesi"')]).text)

    def test_in_a_messenger_no_picture_is_pressed_on_the_models_word(self):
        from test_motor_runner import FakeDesk
        from yaver_linux.motor.program import parse_line
        from yaver_linux.motor.world import Reading
        desk = FakeDesk(Reading(7, "org.telegram.desktop", "Ayşe", ((100, 100, "Merhaba", 60),)))
        self.assertIn("doğrulanamadı", self.runner(desk).run([parse_line('click @5,5 "zincir simgesi"')]).text)

    def test_a_permission_window_is_left_to_the_user_without_asking_a_model(self):
        import types
        from test_motor_engine import FakeBrain
        from test_motor_runner import FakeDesk, page
        from yaver_linux.motor.desk import GateDesk
        from yaver_linux.motor.engine import Engine
        desk, brain = FakeDesk(page("Uzaktan Denetim İstendi", (5, 5, "Reddet"))), FakeBrain('click "Reddet"')
        desk.waits = "yalnız sen"
        self.assertEqual(Engine(desk, brain).run("Sayfayı aç").status, "ask")
        self.assertEqual((brain.prompts, desk.sent), ([], []))
        real = GateDesk.__new__(GateDesk)
        for app, title, waits in (("xdg-desktop-portal-kde", "Uzaktan Denetim İstendi", True), ("org.kde.kate", "Uzaktan", False)):
            real.backend = types.SimpleNamespace(focused_window=lambda fresh: {"window": {"app_id": app, "title": title}})
            self.assertEqual(bool(real.only_the_user()), waits)

    def test_a_name_that_is_not_installed_is_no_prohibition(self):
        import json
        from yaver_linux.agent.policy import classify_error_denial_source
        from yaver_linux.motor.desk import GateDesk
        error = "PolicyError: Bu adla kurulu uygulama bulamadım. Yakın adlar: Sistem Monitörü."
        self.assertEqual(classify_error_denial_source(error), "tool_limitation")
        self.assertEqual(classify_error_denial_source("PolicyError: Bu işlem yasak."), "yaver_policy")
        said = GateDesk._said({"isError": True, "content": [{"type": "text", "text": json.dumps({"ok": False, "message": error})}]})
        self.assertEqual(said, (False, "Bu adla kurulu uygulama bulamadım. Yakın adlar: Sistem Monitörü."))

    def test_no_to_a_window_ends_the_task(self):
        from test_motor_engine import FakeBrain
        from test_motor_runner import FakeDesk, page
        from yaver_linux.motor.engine import Engine
        desk = FakeDesk(page("", ))
        desk.windows = lambda: [(3, "org.kde.kcalc", "KCalc")]
        desk.act = lambda *_a: (False, "Kullanıcı reddetti.")
        desk.refused = lambda: "user"
        from yaver_linux.motor.world import Reading
        desk.front = lambda: Reading()
        brain = FakeBrain('done "x"')
        self.assertEqual(Engine(desk, brain).run("KCalc'ta 3 ile 5'i topla").status, "refused")
        self.assertEqual(brain.prompts, [])

    def test_another_provider_hears_what_was_done_and_refused(self):
        import types
        from yaver_linux.motor.pilot import Left, left_note, same_task
        agent = types.SimpleNamespace(motor_left=Left("eski", "yapılanlar", ("a",), ("b",), True))
        same_task(agent, "eski", "yeni")
        self.assertEqual(left_note(agent, types.SimpleNamespace(turn_id="yeni")), "yapılanlar")
        same_task(agent, "başka", "daha yeni")
        self.assertEqual(agent.motor_left.turn, "yeni")


class LabelTest(unittest.TestCase):
    def test_a_page_about_the_wallet_may_be_opened_but_no_secret_file(self):
        from yaver_linux.safety_constitution import assess_step_constitution
        from yaver_linux.security import Mode

        def verdict(cap, **params):
            return assess_step_constitution(cap, params, mode=Mode.ROOT).decision
        self.assertNotEqual(verdict("desktop.click", x=1, y=1, purpose="KWallet nasıl kapatılır?"), "deny")
        self.assertEqual(verdict("desktop.click", x=1, y=1, purpose="~/.ssh/id_rsa"), "deny")
        self.assertEqual(verdict("desktop.click", x=1, y=1, app_id="org.kde.kwalletmanager5"), "deny")
        self.assertEqual(verdict("desktop.click", x=1, y=1, app_id="org.kde.kwalletmanager5", purpose="org.kde.kwalletmanager5"), "deny")
        self.assertEqual(verdict("desktop.launch_app", app="kwalletmanager"), "deny")
        self.assertEqual(verdict("files.read_text", path="/home/x/.local/share/kwalletd/kdewallet.kwl"), "deny")

if __name__ == "__main__":
    unittest.main()
