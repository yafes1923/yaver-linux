"""The user's clipboard is read or pasted only when they speak of it, or when Yaver itself filled it in this task."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from yaver_linux.agent.authorization import AuthorizationRequest, AuthorizationEngine
from yaver_linux.agent.clipboard import clipboard_refusal
from yaver_linux.agent.contracts import RiskLevel
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.security import Mode

SUM = "Hesap makinesini açıp 1284,5 ile 846,2'yi topla, sonucu KWrite'ta yeni bir belgeye yaz"


class Clipboard:
    def __init__(self, text):
        self.text = text

    def _klipper(self, _method):
        return self.text


class ClipboardPrivacy(unittest.TestCase):
    def refused(self, capability, query, params=None, own=False):
        return bool(clipboard_refusal(capability, params or {}, query, lambda: own))

    def test_reading_needs_the_users_word(self):
        for query in (SUM, "Sonucu kopyala ve belgeye yapıştır", "Sonucu panoya kopyala", "Panoma bakma, dosyayı özetle", "Gösterge panosunu aç", "tht de bir konu açalım basit olmasın"):
            self.assertTrue(self.refused("clipboard.read", query), query)
        for query in ("Panodaki hatayı açıkla", "Az önce kopyaladığım metni özetle", "panomda ne var", "Kopyaladım, çevirir misin"):
            self.assertFalse(self.refused("clipboard.read", query), query)
        self.assertFalse(self.refused("clipboard.read", SUM, own=True))

    def test_pasting_too_also_inside_a_batch(self):
        paste = {"action": "press_key", "args": {"key": "Ctrl+V"}}
        copy = {"action": "press_key", "args": {"key": "ctrl+c"}}
        self.assertTrue(self.refused("desktop.press_key", SUM, {"key": "ctrl+v"}))
        self.assertFalse(self.refused("desktop.press_key", "Bunu belgeye yapıştır", {"key": "ctrl+v"}))
        self.assertFalse(self.refused("desktop.press_key", SUM, {"key": "ctrl+s"}))
        self.assertTrue(self.refused("desktop.run_batch", SUM, {"steps": [paste]}))
        self.assertFalse(self.refused("desktop.run_batch", SUM, {"steps": [copy, paste]}))

    def test_only_a_copy_that_really_happened_counts(self):
        backend, clip = DesktopBackendAdapter(), Clipboard("kişisel")
        self.assertFalse(backend.own_copy_ready())
        backend._mark_own_copy(clip, lambda: None)
        self.assertFalse(backend.own_copy_ready())
        result = backend.portal_press_key(key="ctrl+v")
        self.assertFalse(result["ok"])
        self.assertNotIn("kişisel", str(result) + str(backend._copy_mark))
        backend._mark_own_copy(clip, lambda: setattr(clip, "text", "2130,7"))
        self.assertTrue(backend.own_copy_ready())
        backend._mark_own_copy(clip, lambda: None)  # the same result copied twice is still Yaver's own
        self.assertTrue(backend.own_copy_ready())

    def test_what_the_user_copies_afterwards_is_theirs_again(self):
        backend, clip = DesktopBackendAdapter(), Clipboard("eski")
        backend._mark_own_copy(clip, lambda: setattr(clip, "text", "2130,7"))
        clip.text = "kullanıcının yeni kopyası"
        self.assertFalse(backend.own_copy_ready())

    def test_the_central_engine_refuses_for_every_provider(self):
        spec = SimpleNamespace(read_only=True, risk=RiskLevel.READ_ONLY, title_tr="Pano")
        for provider in ("codex", "antigravity_acp", "openai_api", "plan"):
            for query, allowed in ((SUM, False), ("Panodaki metni özetle", True)):
                engine = AuthorizationEngine()
                decision = engine.authorize(AuthorizationRequest(
                    capability="clipboard.read", params={}, mode=Mode.ROOT, spec=spec, user_query=query, provider=provider))
                self.assertEqual(decision.outcome == "allow", allowed, (provider, query))


class RoundAnswers(unittest.TestCase):
    def test_a_round_that_got_it_done_does_not_contradict_the_old_answer(self):
        from yaver_linux.controller import integrate_round_answer
        old = "Belgeyi yedekleyemediğim için satırı ekleyemedim; mevcut belgeyi değiştirmedim. " * 2
        done = "Belgenin en altına “Kontrol edildi” satırını ekledim."
        self.assertEqual(integrate_round_answer(old, done), done)
        self.assertIn(old.strip(), integrate_round_answer(old, "Bunu da yapamadım."))


    def test_hidden_spaces_do_not_stay_in_file_names(self):
        from yaver_linux.plain_turkish import without_invisible
        self.assertEqual(without_invisible("[st\u200b\u200bok2/a.csv](stok2/a.csv) 👩\u200d💻"), "[stok2/a.csv](stok2/a.csv) 👩\u200d💻")


class ScreenSignature(unittest.TestCase):
    def test_the_running_stream_is_used_and_no_reader_is_started(self):
        class Portal:
            active, locked, generation = True, False, 1
            frames = Mock()
            def settled_frame(self, cancel=None): return None
            def latest_frame(self, **_): return None
        backend = DesktopBackendAdapter()
        backend.portal_session = Portal()
        self.assertEqual(backend._quick_screen_sig(), (None, None))
        Portal.frames.read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
