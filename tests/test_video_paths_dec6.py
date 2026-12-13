"""Dec 6 owner report: "videoda görüntü yok". Root causes found in the owner's run:
a project_dir of "~/Videolar/..." became a literal "<workspace>/~/Videolar/..." folder, and
narration went to the default video_project/ folder regardless of project_dir, so the
artifacts were scattered and the final video could not be found in a later turn."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.video_studio import VideoStudioService
from yaver_linux.security import PolicyError


class VideoPathTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="jarvis-vidpath-")
        root = Path(self._td.name)
        self.ws = root / "ws"; self.ws.mkdir()
        self.videos = root / "home" / "Videolar"; self.videos.mkdir(parents=True)
        self.home = root / "home"
        self.vs = VideoStudioService(workspace_root_fn=lambda: str(self.ws))
        self.vs._home_dir = lambda: self.home
        self.vs._videos_dir = lambda: self.videos

    def tearDown(self):
        self._td.cleanup()

    def test_tilde_is_expanded_never_a_literal_folder(self):
        p = self.vs._project_root("~/Videolar/tanitim", self.ws)
        self.assertEqual(p, (self.videos / "tanitim").resolve())
        self.assertFalse((self.ws / "~").exists())

    def test_outside_workspace_and_videos_is_still_refused(self):
        for bad in ("~/Belgeler/x.mp4", "~/.ssh/id_rsa", "/etc/passwd", "../escape.mp4"):
            with self.assertRaises(PolicyError, msg=bad):
                self.vs._resolve_ws_path(bad, self.ws)

    def test_default_outputs_follow_the_project_dir(self):
        proj = self.vs._project_root("~/Videolar/tanitim", self.ws)
        out = self.vs._project_output("video_project/audio/narration.wav",
                                      "video_project/audio/narration.wav", proj, self.ws)
        self.assertEqual(out, proj / "audio" / "narration.wav")
        explicit = self.vs._project_output("klip/ses.wav", "video_project/audio/narration.wav", proj, self.ws)
        self.assertEqual(explicit, (self.ws / "klip" / "ses.wav").resolve())

    def test_symlink_inside_videos_root_is_refused(self):
        (self.videos / "link").symlink_to("/etc")
        with self.assertRaises(PolicyError):
            self.vs._resolve_ws_path(str(self.videos / "link" / "x.mp4"), self.ws)


    def test_find_projects_sees_finished_videos_in_the_videos_folder(self):
        import json
        proj = self.vs._project_root("~/Videolar/tanitim", self.ws)
        (proj / "final.mp4").write_bytes(b"x")
        (proj / "project.json").write_text(json.dumps({
            "schema": "jarvis-video-project-v1", "renders": [{"path": str(proj / "final.mp4")}]}), encoding="utf-8")
        found = self.vs.find_projects("tanitim")
        paths = json.dumps(found, ensure_ascii=False)
        self.assertIn(str(proj / "final.mp4"), paths)


class BlackRecordingTests(unittest.TestCase):
    """A screen recording that is (almost) entirely black must never be reported as verified."""

    def _make(self, td, src):
        import subprocess
        out = Path(td) / "v.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", src,
                        "-t", "3", "-pix_fmt", "yuv420p", str(out)], check=True, timeout=60)
        return out

    def test_black_fraction(self):
        vs = VideoStudioService(workspace_root_fn=lambda: "")
        with tempfile.TemporaryDirectory() as td:
            black = self._make(td, "color=c=black:s=320x240:r=10")
            self.assertGreater(vs._black_fraction(black, 3.0), 0.9)
            moving = self._make(td + "", "testsrc=s=320x240:r=10")
            self.assertLess(vs._black_fraction(moving, 3.0), 0.1)


class StreamReadyWaitTests(unittest.TestCase):
    """Dec 6 real GUI: record_screen right after share approval failed in 1 ms because the
    session's PipeWire fd/stream id were not populated yet; a retry 17 s later succeeded."""

    def test_waits_briefly_for_fd_and_stream_then_proceeds(self):
        import threading
        from types import SimpleNamespace
        ss = SimpleNamespace(active=True, pending=False, fd=-1, streams=())
        def ready():
            ss.fd = 99; ss.streams = ((42, {}),)
        threading.Timer(0.3, ready).start()
        with tempfile.TemporaryDirectory() as td:
            vs = VideoStudioService(workspace_root_fn=lambda: td, screen_share_getter=lambda: ss)
            vs._stream_ready_wait_s = 3.0
            import yaver_linux.agent.video_studio as m
            orig = m._GST_LAUNCH
            m._GST_LAUNCH = "/nonexistent-gst"   # stop right after the readiness gate
            try:
                out = vs.record_screen(duration_s=1, ctx={})
            finally:
                m._GST_LAUNCH = orig
        self.assertNotIn("PipeWire", out.get("error", ""))
        self.assertIn("gst-launch", out.get("error", ""))


if __name__ == "__main__":
    unittest.main()
