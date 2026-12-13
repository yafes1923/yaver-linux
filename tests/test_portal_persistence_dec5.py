"""KDE "bir daha sorma": restore tokens are kept per client and Yaver input reuses the
restorable unified session instead of an ephemeral prompt-every-time session."""
from __future__ import annotations

import os
import stat
import tempfile
import threading
import unittest
from pathlib import Path

from yaver_linux.computer_use_mcp import client_token_store, detect_client


def _fake_proc(root: Path, chain):
    """chain: list of (pid, comm, argv0, ppid)."""
    for pid, comm, argv0, ppid in chain:
        d = root / str(pid)
        d.mkdir()
        (d / "comm").write_text(comm + "\n")
        (d / "cmdline").write_bytes(argv0.encode() + b"\0--flag\0")
        (d / "stat").write_text(f"{pid} ({comm}) S {ppid} 1 1 0")


class ClientDetectionTests(unittest.TestCase):
    def test_each_cli_client_is_identified_from_its_ancestry(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _fake_proc(root, [(40, "python", "/x/python", 30), (30, "claude", "claude", 20), (20, "konsole", "konsole", 1),
                              (41, "python", "/x/python", 31), (31, "node", "/home/u/.local/bin/codex", 21), (21, "fish", "fish", 1),
                              (42, "python", "/x/python", 32), (32, "agy", "/home/u/.local/bin/agy", 1),
                              (43, "python", "/x/python", 33), (33, "bash", "bash", 1)])
            self.assertEqual(detect_client(40, proc=root), "claude")
            self.assertEqual(detect_client(41, proc=root), "codex")
            self.assertEqual(detect_client(42, proc=root), "agy")
            self.assertEqual(detect_client(43, proc=root), "")

    def test_token_stores_are_private_and_separate(self):
        with tempfile.TemporaryDirectory() as td:
            env = {"XDG_STATE_HOME": td, "HOME": td}
            a, b = client_token_store("claude", environ=env), client_token_store("codex", environ=env)
            self.assertNotEqual(a, b)
            for d in (a, b, a.parent):
                self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700)
            self.assertIsNone(client_token_store("", environ=env))
            self.assertIsNone(client_token_store("unknown", environ=env))
            # A symlinked store is refused (no redirecting another client's tokens).
            link = Path(td) / "yaver-bilgisayar-denetimi" / "agy"
            link.symlink_to(a)
            self.assertIsNone(client_token_store("agy", environ=env))


class _Portal:
    def __init__(self):
        self.active = False
        self.pending = False
        self._shared_session = False
        self.status = ""


class _Session:
    control_revoked = False
    active = False
    pending = False
    status = ""


class YaverInputReusesRestorableSessionTests(unittest.TestCase):
    def test_keyboard_input_starts_the_unified_session_not_an_ephemeral_prompt(self):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        portal = _Portal()
        session = _Session()
        ephemeral = []

        def screen_start(_automatic):
            session.active = True
            portal.active = True
            portal._shared_session = True

        backend = DesktopBackendAdapter(
            enable_mcp=False, portal_session=session, portal_input=portal,
            gui_invoke=lambda fn: fn(), screen_start=screen_start, screen_stop=lambda: None,
            screen_allowed=lambda: True, input_start=lambda: ephemeral.append(True), input_allowed=lambda: True,
        )
        backend._guard_input_target = lambda **_: ""
        backend._ensure_target_focused = lambda *a, **k: {"app_id": "org.kde.kwrite"}
        backend.focused_target = lambda *a, **k: {"app_id": "org.kde.kwrite"}
        out = backend._dispatch_portal_input(lambda p: {"ok": True, "verified": False}, app_id="org.kde.kwrite")
        self.assertTrue(out["ok"], out)
        self.assertEqual(ephemeral, [])


if __name__ == "__main__":
    unittest.main()
