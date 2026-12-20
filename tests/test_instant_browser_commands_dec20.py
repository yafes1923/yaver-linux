"""Short browser commands run without a model, and only in the browser the user is looking at."""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from yaver_linux.agent import local_fast_path as f

BROWSER = {"window_id": 7, "app_id": "brave-browser", "pid": 1, "stacking": 5}
YAVER = {"window_id": 1, "app_id": "yaver-linux", "pid": 2, "stacking": 9, "focused": True}


class Backend:
    def __init__(self, windows, result=None):
        self.windows, self.result, self.keys, self.scrolls = windows, result or {"ok": True}, [], []
        self.reacts = True

    def _quick_screen_sig(self, **_):
        return bytes([200 if self.keys and self.reacts else 0]) * 400, None

    def list_windows(self, **_):
        return {"ok": True, "windows": self.windows}

    def portal_press_key(self, **call):
        self.keys.append(call)
        return self.result

    def portal_scroll(self, **call):
        self.scrolls.append(call["direction"])
        return {"ok": True, "verified": True, "summary": "teknik döküm"}


def route(text, root=True, control=True):
    return f.classify_desktop_fast_path(text, mode_is_root=root, desktop_control_active=control)


def run(text, backend):
    return f.execute_desktop_fast_path(route(text), SimpleNamespace(desktop=SimpleNamespace(desktop_backend=backend), kde_personalize=None))


class InstantCommands(unittest.TestCase):
    def test_everyday_phrases_press_one_key_in_the_browser_behind_yaver(self):
        for text, key in (("Sonraki sekme", "ctrl+tab"), ("önceki sekmeye geç", "ctrl+shift+tab"), ("yeni sekme aç", "ctrl+t"),
                          ("Yakınlaştır.", "ctrl+plus"), ("biraz uzaklaştır", "ctrl+minus"), ("geri git", "alt+left"),
                          ("sayfayı yenile", "f5"), ("bir sayfa aşağı in", "page_down"), ("bir sayfa yukarı çık", "page_up")):
            with self.subTest(text):
                backend = Backend([YAVER, BROWSER])
                self.assertIsNotNone(run(text, backend))
                self.assertEqual([(c["key"], c["window_id"]) for c in backend.keys], [(key, 7)])

    def test_longer_or_ambiguous_requests_still_go_to_the_model(self):
        for text in ("sonraki sekmedeki yazıyı oku", "yeni sekme aç ve hava durumuna bak", "geri al", "sayfayı yenile sonra özetle",
                     "sekmeyi kapat", "geri git ve dosyayı sil", "tıkla", "enter'a bas"):
            with self.subTest(text):
                self.assertNotIn(getattr(route(text), "kind", ""), ("browser_key", "scroll_again"))

    def test_needs_full_access_and_the_owners_desktop_permission(self):
        self.assertIsNone(route("sonraki sekme", root=False))
        self.assertIsNone(route("sonraki sekme", control=False))

    def test_another_app_in_front_is_left_alone(self):
        editor = {"window_id": 8, "app_id": "org.kde.kate", "pid": 3, "stacking": 8}
        for windows in ([YAVER, editor, BROWSER], [YAVER], [dict(BROWSER, minimized=True)]):
            backend = Backend(windows)
            self.assertIsNone(run("sonraki sekme", backend))
            self.assertEqual(backend.keys, [])

    def test_model_never_repeats_a_key_that_was_sent(self):
        self.assertIsNone(run("sonraki sekme", Backend([BROWSER], {"ok": False, "input_sent": False})))
        said = run("sonraki sekme", Backend([BROWSER], {"ok": False, "input_sent": True}))
        self.assertIn("doğrulayamadım", said[0])

    def test_no_success_is_claimed_when_the_screen_did_not_react(self):
        backend = Backend([BROWSER])
        self.assertEqual(run("yakınlaştır", backend)[0], "Sayfayı yakınlaştırdım.")
        backend = Backend([BROWSER])
        backend.reacts = False
        self.assertEqual(run("yakınlaştır", backend)[0], "Ekranda bir değişiklik görmedim.")
        self.assertEqual(run("aşağı kaydır", Backend([BROWSER]))[0], "Aşağı kaydırdım.")

    def test_ctrl_plus_uses_the_keypad_key_on_every_layout(self):
        from yaver_linux.agent import portal_input
        sent = []
        portal = SimpleNamespace(
            SERVICE="a.b", PATH="/a", REMOTE="a.b", _session_handle="/a", _guard_target=lambda *_: None, _claim=lambda *_: None,
            _send=lambda m: sent.append(m.arguments()[2]) or SimpleNamespace(type=lambda: None))
        with patch.object(portal_input, "_dbus_uint32", lambda v: v):
            portal_input.WaylandPortalInputController.send_shortcut(portal, "ctrl++")
        self.assertEqual(sent[:2], [0xFFE3, 0xFFAB])

    def test_a_little_more_repeats_only_a_recent_scroll(self):
        backend = Backend([BROWSER])
        self.assertIsNone(run("biraz daha", backend))
        run("yukarı kaydır", backend)
        run("biraz daha", backend)
        self.assertEqual(backend.scrolls, ["up", "up"])
        backend._fast_scroll = (time.monotonic() - 20, "up")
        self.assertIsNone(run("biraz daha kaydır", backend))


if __name__ == "__main__":
    unittest.main()
