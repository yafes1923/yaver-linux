"""Text clipboard paste and paste_png must fail closed with 0 secret bytes read on hints or list-types failure."""
from __future__ import annotations

import os
import subprocess
import unittest
from unittest import mock

from yaver_linux.agent import portal_input as pi


class ClipboardFailClosedB04Tests(unittest.TestCase):
    def setUp(self):
        self.portal = pi.WaylandPortalInputController()
        self.portal.send_shortcut = lambda *a, **k: None
        self.portal.focused_target = lambda *a, **k: {"window_id": 1}
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        late = self.portal._late_paste
        if late:
            late["taken_over"].set()
            late["thread"].join(2.0)

    def test_try_clipboard_paste_reads_zero_bytes_on_password_hint(self):
        board = {
            "text/plain;charset=utf-8": b"PAROLA-SENTETIK",
            "x-kde-passwordManagerHint": b"secret",
        }
        secret_reads = []
        writes = []

        def fake_run(cmd, **kw):
            if "--list-types" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "\n".join(board).encode(), b"")
            if cmd[0].endswith("wl-copy"):
                writes.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, b"", b"")
            if cmd[0].endswith("wl-paste") and "--type" in cmd:
                secret_reads.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 0, board[cmd[cmd.index("--type") + 1]], b"")
            return subprocess.CompletedProcess(cmd, 1, b"", b"")

        with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-test"}), \
                mock.patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch("subprocess.run", side_effect=fake_run), \
                mock.patch.object(pi._PasteOffer, "put", return_value=None):
            res = self.portal._try_clipboard_paste("yaver metni")

        self.assertEqual(res, "")
        self.assertEqual(secret_reads, [])
        self.assertEqual(writes, [])
        self.assertEqual(board["text/plain;charset=utf-8"], b"PAROLA-SENTETIK")

    def test_try_clipboard_paste_fails_closed_when_list_types_fails(self):
        writes = []

        def fake_run(cmd, **kw):
            if "--list-types" in cmd:
                return subprocess.CompletedProcess(cmd, 1, b"", b"seat error")
            if cmd[0].endswith("wl-copy"):
                writes.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, b"", b"")

        with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-test"}), \
                mock.patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch("subprocess.run", side_effect=fake_run):
            res = self.portal._try_clipboard_paste("yaver metni")

        self.assertEqual(res, "")
        self.assertEqual(writes, [])

    def test_paste_png_fails_closed_when_list_types_returns_nonzero(self):
        board = {"text/plain;charset=utf-8": b"KEEP-ME"}

        def fake_run(cmd, **kw):
            if "--list-types" in cmd:
                return subprocess.CompletedProcess(cmd, 1, b"", b"transient error")
            if cmd[0].endswith("wl-copy"):
                board["image/png"] = kw.get("input", b"")
                return subprocess.CompletedProcess(cmd, 0, b"", b"")
            return subprocess.CompletedProcess(cmd, 1, b"", b"")

        with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-test"}), \
                mock.patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch("subprocess.run", side_effect=fake_run), \
                mock.patch.object(pi._PasteOffer, "put", return_value=None):
            res = self.portal.paste_png(b"\x89PNG", target_app="x", window_id=1)

        self.assertFalse(res.get("ok"))
        self.assertTrue(res.get("blocked_by_policy"))
        self.assertNotIn("image/png", board)
        self.assertEqual(board["text/plain;charset=utf-8"], b"KEEP-ME")

    def test_try_clipboard_paste_fails_closed_on_unreadable_nonempty_clipboard(self):
        board = {"text/plain;charset=utf-8": b"x" * (17 * 1024 * 1024)}
        writes = []

        def fake_run(cmd, **kw):
            if "--list-types" in cmd:
                return subprocess.CompletedProcess(cmd, 0, b"text/plain;charset=utf-8\n", b"")
            if cmd[0].endswith("wl-copy"):
                writes.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, b"", b"")
            if cmd[0].endswith("wl-paste") and "--type" in cmd:
                return subprocess.CompletedProcess(cmd, 0, board["text/plain;charset=utf-8"], b"")
            return subprocess.CompletedProcess(cmd, 1, b"", b"")

        with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-test"}), \
                mock.patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch("subprocess.run", side_effect=fake_run):
            res = self.portal._try_clipboard_paste("yaver metni")

        self.assertEqual(res, "")
        self.assertEqual(writes, [])


if __name__ == "__main__":
    unittest.main()
