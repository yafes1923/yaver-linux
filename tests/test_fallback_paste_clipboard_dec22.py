"""The fallback pastes cannot see when the window reads the text, so the owner's old clipboard must not return soon after
(synthetic values; the real clipboard is never touched)."""
from __future__ import annotations

import os
import subprocess
import threading
import time
import unittest
from unittest import mock

from yaver_linux.agent import portal_input as pi

OWNER = "YAVER-SENTETIK-PANO-ESKI"
NEWER = "YAVER-SENTETIK-PANO-YENI"


class FallbackPasteTests(unittest.TestCase):
    def setUp(self):
        self.clip = OWNER
        self.portal = pi.WaylandPortalInputController.__new__(pi.WaylandPortalInputController)
        self.portal._late_paste = None
        self.sent = []
        self.portal.send_shortcut = lambda *a, **k: self.sent.append(self.clip)
        self.addCleanup(self._finish)

    def _finish(self):
        late = self.portal._late_paste
        if late:
            late["taken_over"].set()
            late["thread"].join(2)

    def _run(self, argv, **kw):
        if "--clear" in argv:
            self.clip = ""
        elif argv[0] == "wl-copy":
            self.clip = kw["input"].decode()
        elif "--list-types" in argv:
            return subprocess.CompletedProcess(argv, 0, b"text/plain;charset=utf-8\n")
        elif argv[0] == "wl-paste":
            return subprocess.CompletedProcess(argv, 0, self.clip.encode())
        return subprocess.CompletedProcess(argv, 0, b"")

    def _klipper(self, method, *args):
        if method == "setClipboardContents":
            self.clip = args[0]
            return None
        return self.clip

    def _both(self, late_s, body):
        """Each fallback in turn: wl-copy without read tracking, and Klipper."""
        for name in ("wl-copy", "klipper"):
            self._finish()
            pi._OWN_PAYLOADS.clear()  # what one way knew about its own text must not help the other
            self.portal._late_paste, self.clip, self.sent = None, OWNER, []
            self.portal._klipper = self._klipper
            which = (lambda n: n) if name == "wl-copy" else (lambda n: None)
            with self.subTest(name), mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "sentetik"}), \
                    mock.patch("shutil.which", side_effect=which), mock.patch("subprocess.run", side_effect=self._run), \
                    mock.patch.object(pi._PasteOffer, "put", return_value=None), mock.patch.object(pi, "PASTE_LATE_READ_S", late_s):
                body(name)
                self._finish()  # while the fakes are still in place

    def _paste(self, text):
        return self.portal._try_clipboard_paste(text)

    def test_a_slow_window_never_finds_the_old_clipboard(self):
        def body(name):
            self.assertTrue(self._paste("yeni metin"))
            self.assertEqual(self.sent, ["yeni metin"])
            time.sleep(0.5)  # a busy window reads now
            self.assertEqual(self.clip, "yeni metin")
        self._both(5.0, body)

    def test_the_owner_gets_the_clipboard_back_later(self):
        def body(name):
            self._paste("yeni metin")
            self.portal._late_paste["thread"].join(3)
            self.assertEqual(self.clip, OWNER)
        self._both(0.1, body)

    def test_a_newer_copy_of_the_owner_is_never_overwritten(self):
        def body(name):
            self._paste("yeni metin")
            self.clip = NEWER
            self.portal._late_paste["thread"].join(3)
            self.assertEqual(self.clip, NEWER)
        self._both(0.2, body)

    def test_two_pastes_in_a_row_still_return_the_first_content(self):
        def body(name):
            self._paste("birinci")
            self._paste("ikinci")
            self.assertEqual(self.sent, ["birinci", "ikinci"])
            self.portal._late_paste["thread"].join(3)
            self.assertEqual(self.clip, OWNER)
        self._both(0.6, body)

    def test_a_copy_between_two_pastes_is_the_one_that_returns(self):
        """Nothing tells Yaver that the owner copied something new; what lies there does."""
        def body(name):
            self.assertTrue(self._paste("ilk"))
            self.clip = NEWER
            self.assertTrue(self._paste("ikinci"))
            time.sleep(0.6)
            self.assertEqual(self.clip, NEWER)
        self._both(0.3, body)

    def test_a_picture_right_after_a_text_still_gives_the_clipboard_back(self):
        """The mark on the clipboard is Yaver's own and not a password manager's."""
        plain = self._run
        for between, returns in (("", OWNER), (NEWER, NEWER)):
            self._finish()
            self.portal._late_paste, self.clip = None, OWNER

            def run(argv, **kw):
                if "--list-types" in argv:
                    ours = self.clip in ("metin", "png")
                    return subprocess.CompletedProcess(argv, 0, b"text/plain;charset=utf-8\n" + (b"x-kde-passwordManagerHint\n" if ours else b""))
                return plain(argv, **kw)
            self.portal.focused_target = lambda *_a, **_k: {"window_id": 1}
            with self.subTest(returns), mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "sentetik"}), mock.patch("shutil.which", side_effect=lambda n: n), \
                    mock.patch("subprocess.run", side_effect=run), mock.patch.object(pi._PasteOffer, "put", return_value=None), \
                    mock.patch.object(pi, "PASTE_LATE_READ_S", .3):
                self.assertTrue(self._paste("metin"))
                self.clip = between or self.clip
                self.assertTrue(self.portal.paste_png(b"png", target_app="x", window_id=1)["ok"])
                time.sleep(0.6)
                self.assertEqual(self.clip, returns)
                self._finish()

    def test_the_two_ways_understand_each_other_s_memory(self):
        """Klipper remembers plain text, the picture way a full snapshot; the next paste may take the other way."""
        self.portal._klipper, self.portal.focused_target = self._klipper, lambda *_a, **_k: {"window_id": 1}
        picture = lambda: self.assertTrue(self.portal.paste_png(b"png", target_app="x", window_id=1)["ok"])
        for order in (("klipper", picture), (picture, "klipper")):
            self._finish()
            pi._OWN_PAYLOADS.clear()
            self.portal._late_paste, self.clip = None, OWNER
            tools = {"wl-copy": True}
            with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "sentetik"}), mock.patch("shutil.which", side_effect=lambda n: n if tools["wl-copy"] else None), \
                    mock.patch("subprocess.run", side_effect=self._run), mock.patch.object(pi._PasteOffer, "put", return_value=None), \
                    mock.patch.object(pi, "PASTE_LATE_READ_S", .3):
                for step in order:
                    tools["wl-copy"] = step != "klipper"
                    self.assertTrue(self._paste("metin")) if step == "klipper" else step()
                time.sleep(.6)
                self.assertEqual(self.clip, OWNER)
                self._finish()

    def test_long_after_a_paste_a_password_is_refused_before_it_is_read(self):
        read, plain = [], self._run

        def run(argv, **kw):
            if "--list-types" in argv:
                return subprocess.CompletedProcess(
                    argv, 0, b"text/plain;charset=utf-8\n" + (b"x-kde-passwordManagerHint\n" if self.clip == "PAROLA-SENTETIK" else b""))
            if argv[0] == "wl-paste" and self.clip == "PAROLA-SENTETIK":
                read.append(argv)
            return plain(argv, **kw)
        self.portal.focused_target = lambda *_a, **_k: {"window_id": 1}
        with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "sentetik"}), mock.patch("shutil.which", side_effect=lambda n: n), \
                mock.patch("subprocess.run", side_effect=run), mock.patch.object(pi._PasteOffer, "put", return_value=None), \
                mock.patch.object(pi, "PASTE_LATE_READ_S", .1):
            self.assertTrue(self._paste("metin"))
            time.sleep(.4)  # the owner's clipboard is back
            self.clip = "PAROLA-SENTETIK"
            self.assertTrue(self.portal.paste_png(b"png", target_app="x", window_id=1).get("blocked_by_policy"))
            self.assertEqual(read, [])
            self._finish()

    def test_a_password_copied_between_two_pastes_is_not_touched(self):
        def run(argv, **kw):
            if "--list-types" in argv:
                return subprocess.CompletedProcess(
                    argv, 0, b"text/plain;charset=utf-8\n" + (b"x-kde-passwordManagerHint\n" if self.clip == "PAROLA-SENTETIK" else b""))
            return plain(argv, **kw)
        plain = self._run
        self.portal.focused_target = lambda *_a, **_k: {"window_id": 1}
        with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "sentetik"}), mock.patch("shutil.which", side_effect=lambda n: n), \
                mock.patch("subprocess.run", side_effect=run), mock.patch.object(pi._PasteOffer, "put", return_value=None), \
                mock.patch.object(pi, "PASTE_LATE_READ_S", 5):
            self.assertTrue(self._paste("metin"))
            self.clip = "PAROLA-SENTETIK"
            self.assertTrue(self.portal.paste_png(b"png", target_app="x", window_id=1).get("blocked_by_policy"))
            self.assertEqual(self.clip, "PAROLA-SENTETIK")
            self._finish()

    def test_a_refused_shortcut_returns_the_clipboard_at_once(self):
        def refuse(*_a, **_k):
            raise pi.PolicyError("odak değişti")
        def body(name):
            self.portal.send_shortcut = refuse
            if name == "wl-copy":
                with self.assertRaises(pi.PolicyError):
                    self._paste("yeni metin")
            else:
                self._paste("yeni metin")
            self.assertEqual(self.clip, OWNER)
        self._both(5.0, body)


if __name__ == "__main__":
    unittest.main()
