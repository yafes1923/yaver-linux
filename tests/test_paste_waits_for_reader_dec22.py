"""Eski pano, hedef pencere yapıştırılanı okumadan geri konmaz (2026-12-22: donuk pencereye özel metin gitmişti)."""
import os
import threading
import unittest
from unittest import mock

from yaver_linux.agent import portal_input as P
from yaver_linux.security import PolicyError


class PasteWaitsForReaderTests(unittest.TestCase):
    def setUp(self):
        self.board = {"text/plain;charset=utf-8": b"sahibin eski panosu"}
        self.seen_at_read = None
        self.portal = P.WaylandPortalInputController()
        for p in (mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-test"}),
                  mock.patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"),
                  mock.patch("subprocess.run", side_effect=self._run),
                  mock.patch.object(P, "PASTE_READ_S", 0.3)):
            p.start()
            self.addCleanup(p.stop)
        self.write_fd = -1
        self.addCleanup(lambda: self.write_fd >= 0 and os.close(self.write_fd))

    def _run(self, cmd, **kw):
        out = b""
        if any(str(c).endswith("clipboard_owner.py") for c in cmd):
            from yaver_linux.agent.clipboard_owner import decode_payload
            self.board = dict(decode_payload(kw["input"]))
            if "--reads-fd" in cmd:
                if self.write_fd >= 0:
                    os.close(self.write_fd)
                self.write_fd = os.dup(int(cmd[-1]))
        elif cmd[0].endswith("wl-copy"):
            self.board = {} if "--clear" in cmd else {cmd[cmd.index("--type") + 1]: kw["input"]}
        elif "--list-types" in cmd:
            out = "\n".join(self.board).encode()
        else:
            out = self.board.get(cmd[cmd.index("--type") + 1], b"")
        return mock.MagicMock(returncode=0, stdout=out)

    def _window_reads_after(self, seconds):
        def read():
            self.seen_at_read = self.board.get("text/plain;charset=utf-8")
            os.write(self.write_fd, b".")
        self.portal.send_shortcut = lambda *a, **k: threading.Timer(seconds, read).start()

    def test_busy_window_gets_the_new_text_and_the_owner_gets_the_clipboard_back(self):
        self._window_reads_after(0.2)
        self.assertEqual(self.portal._try_clipboard_paste("yeni metin"), "clipboard_paste")
        self.assertEqual(self.seen_at_read, b"yeni metin")
        self.assertEqual(self.board["text/plain;charset=utf-8"], b"sahibin eski panosu")

    def test_unread_paste_is_not_reported_as_typed_and_never_exposes_the_old_clipboard(self):
        self._window_reads_after(0.6)
        with self.assertRaisesRegex(PolicyError, "almadı"):
            self.portal._try_clipboard_paste("yeni metin")
        self.portal._late_paste["thread"].join(3)
        self.assertEqual(self.seen_at_read, b"yeni metin")
        self.assertEqual(self.board["text/plain;charset=utf-8"], b"sahibin eski panosu")

    def test_second_try_still_returns_the_owners_clipboard(self):
        self.portal.send_shortcut = lambda *a, **k: None  # the field was not focused
        with self.assertRaises(PolicyError):
            self.portal._try_clipboard_paste("yeni metin")
        self._window_reads_after(0.05)
        self.assertEqual(self.portal._try_clipboard_paste("yeni metin"), "clipboard_paste")
        self.assertEqual(self.board["text/plain;charset=utf-8"], b"sahibin eski panosu")


if __name__ == "__main__":
    unittest.main()
