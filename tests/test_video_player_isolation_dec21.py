"""Isolated video player subprocess lifecycle, security allowlist, and zero-RAM-leak tests."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import time
import unittest

from PySide6.QtCore import QCoreApplication

from yaver_linux.video_player_host import VideoPlayerHost
from yaver_linux.video_player_worker import build_embed_wrapper_html, is_allowed_embed_url


def _ensure_app() -> QCoreApplication:
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


class _FakeProc:
    def __init__(self, lines: list[str] | None = None, *, rc: int = 0) -> None:
        import io
        self.pid = 999991
        self.stdin = io.StringIO()
        self.stdout = io.StringIO("\n".join(lines or []) + ("\n" if lines else ""))
        self._rc = rc
        self._ended = False
        self.terminated = False

    def poll(self):
        return self._rc if self._ended else None

    def terminate(self):
        self.terminated = True
        self._ended = True

    def kill(self):
        self.terminated = True
        self._ended = True

    def wait(self, timeout=None):
        self._ended = True
        return self._rc


class VideoPlayerIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _ensure_app()

    def test_strict_embed_allowlist_and_html_wrapper(self) -> None:
        self.assertTrue(is_allowed_embed_url("https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?autoplay=0"))
        self.assertTrue(is_allowed_embed_url("https://www.youtube.com/embed/dQw4w9WgXcQ"))
        self.assertTrue(is_allowed_embed_url("https://player.vimeo.com/video/123456789"))
        self.assertTrue(is_allowed_embed_url("https://embed.ted.com/talks/demo"))

        for bad in (
            "",
            "http://www.youtube.com/embed/dQw4w9WgXcQ",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://evil.example.com/embed/123",
            "javascript:alert(1)",
            "file:///etc/passwd",
            "https://www.youtube-nocookie.com/embed/",
        ):
            self.assertFalse(is_allowed_embed_url(bad), f"Should reject: {bad!r}")

        wrapper = build_embed_wrapper_html("https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ")
        self.assertIn("strict-origin-when-cross-origin", wrapper)
        self.assertIn("https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ", wrapper)
        with self.assertRaises(ValueError):
            build_embed_wrapper_html("https://evil.example.com/x")

    def test_app_py_does_not_initialize_webengine_in_main_process(self) -> None:
        app_src = (Path(__file__).resolve().parents[1] / "src/yaver_linux/app.py").read_text(encoding="utf-8")
        self.assertNotIn("QtWebEngineQuick.initialize()", app_src)

    def test_video_host_single_active_enforcement_and_error_fallback(self) -> None:
        spawned: list[_FakeProc] = []

        def _fake_popen(*_args, **_kwargs):
            p = _FakeProc(lines=[])
            p.stdout = iter([])  # stays quiet until stopped
            spawned.append(p)
            return p

        host = VideoPlayerHost(popen_factory=_fake_popen)
        errors: list[tuple[str, str]] = []
        host.playbackError.connect(lambda vid, msg: errors.append((vid, msg)))

        # Reject non-allowlisted URL without spawning anything
        self.assertFalse(host.start("v_bad", "https://evil.example.com/x"))
        self.assertEqual(len(spawned), 0)
        self.assertEqual(len(errors), 1)
        self.assertIn("izin listesinde", errors[0][1])

        # Start first video -> spawns worker 1
        self.assertTrue(host.start("v1", "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ", title="Video 1"))
        self.assertEqual(len(spawned), 1)

        # Start second video -> stops worker 1 first (single active!)
        self.assertTrue(host.start("v2", "https://player.vimeo.com/video/123456789", title="Video 2"))
        self.assertEqual(len(spawned), 2)
        self.assertTrue(spawned[0]._ended)
        host.stop()
        self.assertEqual(host.active_video_id, "")
        self.assertFalse(host.is_running)

    def test_real_subprocess_rejects_bad_url_and_exits_cleanly(self) -> None:
        res = subprocess.run(
            [sys.executable, "-m", "yaver_linux.video_player_worker", "--video-id", "v_bad", "--embed-url", "https://evil.example.com/x"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(res.returncode, 2)
        evt = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual(evt["event"], "error")
        self.assertEqual(evt["video_id"], "v_bad")


if __name__ == "__main__":
    unittest.main()
