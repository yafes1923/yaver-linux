"""Focused unit and integration tests for Yaver Linux 5-tool Video Studio."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES, build_base_instructions, build_developer_instructions
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.agent.runtime import RuntimeTurnRequest
from yaver_linux.agent.service import AgentService
from yaver_linux.security import Mode, PolicyError

_APP = QApplication.instance() or QApplication([])


class VideoStudioTests(unittest.TestCase):
    def test_1_deferred_discovery_mode_boundaries_and_zero_top_level_bloat(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-vid-disc-") as td:
            ws = Path(td)
            svc = AgentService(ws / "runtime", workspace_root=ws)
            mcp = YaverCoreMcpServer(svc)

            # Zero top-level bloat: video.* stays strictly deferred!
            for cap in (
                "video.record_screen", "video.tts_export", "video.render_motion_graphic",
                "video.render_timeline", "video.verify_output",
            ):
                self.assertNotIn(cap, CORE_TOP_LEVEL_CAPABILITIES)
                self.assertIsNotNone(svc.registry.get(cap))

            # Root mode exposes all 5 via deferred 'video' namespace
            mcp._mode = Mode.ROOT
            tools_root, _ = mcp._build_mcp_tools()
            req = RuntimeTurnRequest(conversation_id="c1", turn_id="t1", user_text="test", mode=Mode.ROOT, workspace_root=str(ws))
            total_chars = len(json.dumps(tools_root, ensure_ascii=False)) + len(build_base_instructions()) + len(build_developer_instructions(req))
            self.assertLess(total_chars, 36000)

            disc_root = mcp._discover_deferred({"category": "video"}).get("structuredContent", {})
            names_root = {t["capability"] for t in disc_root.get("tools", [])}
            self.assertEqual(
                names_root,
                {"video.find_projects", "video.record_screen", "video.tts_export", "video.render_motion_graphic", "video.render_timeline", "video.verify_output"},
            )

            # Advice mode exposes ONLY read-only video.verify_output
            mcp._mode = Mode.ADVICE
            disc_adv = mcp._discover_deferred({"category": "video"}).get("structuredContent", {})
            names_adv = {t["capability"] for t in disc_adv.get("tools", [])}
            self.assertEqual(names_adv, {"video.find_projects", "video.verify_output"})

    def test_2_workspace_sandboxing_and_record_screen_portal_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-vid-sec-") as td:
            ws = Path(td) / "ws"
            ws.mkdir()
            svc = AgentService(Path(td) / "rt", workspace_root=ws)
            vs = svc.video_studio

            # Traversal and credential paths are strictly rejected
            with self.assertRaises(PolicyError):
                vs._resolve_ws_path("../escape.mp4", ws)
            with self.assertRaises(PolicyError):
                vs._resolve_ws_path("/etc/shadow", ws)

            # record_screen fails closed without active KDE ScreenCast portal consent
            rec = vs.record_screen(output_path="seg1.mp4", duration_s=2.0, ctx={"workspace_root": str(ws)})
            self.assertFalse(rec["ok"])
            self.assertTrue(rec.get("requires_screen_share"))

    def test_3_end_to_end_tts_motion_graphic_timeline_and_verify_output(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-vid-e2e-") as td:
            ws = Path(td)
            svc = AgentService(ws / "rt", workspace_root=ws)
            vs = svc.video_studio
            ctx = {"workspace_root": str(ws)}

            # 1. Multi-segment Turkish TTS export + SRT/ASS subtitles + editable script.md
            tts_res = vs.tts_export(
                segments=[
                    {"id": "intro", "text": "Merhaba, ben Yaver Linux.", "pause_after_s": 0.25},
                    {"id": "outro", "text": "Yerel ve güvenli asistanınız tüm görevleri onay, politika ve gizlilik sınırları içinde şeffaf biçimde yürütür.", "pause_after_s": 0.2},
                ],
                output_wav="proj/audio/narration.wav",
                project_dir="proj",
                subtitle_style="youtube_clean",
                ctx=ctx,
            )
            self.assertTrue(tts_res["ok"] and tts_res["verified"])
            self.assertGreater(tts_res["duration_s"], 2.0)
            ass_text = (ws / tts_res["ass_path"]).read_text(encoding="utf-8")
            srt_text = (ws / tts_res["srt_path"]).read_text(encoding="utf-8")
            self.assertIn("yürütür", ass_text)
            self.assertIn("yürütür", srt_text)
            self.assertTrue((ws / tts_res["script_path"]).is_file())

            # 2. Offline Playwright motion graphic: static thumbnail PNG + animated MP4 intro
            html_thumb = (
                "<!doctype html><html><body style='margin:0;width:1280px;height:720px;background:linear-gradient(135deg,#0B0E14,#132A3E);"
                "display:flex;align-items:center;justify-content:center;font-family:Noto Sans,sans-serif;color:#67E8F9;'>"
                "<div style='text-align:center'><h1 style='font-size:72px;margin:0'>JARVIS LINUX</h1>"
                "<p style='font-size:28px;color:#E2E8F0'>Yerel Türkçe Asistan</p></div></body></html>"
            )
            thumb_res = vs.render_motion_graphic(
                html=html_thumb,
                output_path="proj/assets/thumbnail.png",
                width=1280,
                height=720,
                project_dir="proj",
                ctx=ctx,
            )
            self.assertTrue(thumb_res["ok"] and thumb_res["verified"])
            self.assertTrue((ws / thumb_res["editable_source"]).is_file())

            intro_res = vs.render_motion_graphic(
                html=html_thumb.replace("1280px", "1920px").replace("720px", "1080px"),
                output_path="proj/assets/intro.mp4",
                width=1280,
                height=720,
                duration_s=2.0,
                fps=30,
                project_dir="proj",
                ctx=ctx,
            )
            self.assertTrue(intro_res["ok"] and intro_res["verified"])

            # 3. Render timeline with xfade transition, zoompan, ASS subtitles, ambient music + ducking, attribution
            render_res = vs.render_timeline(
                scenes=[
                    {"type": "video", "path": "proj/assets/intro.mp4", "duration_s": 2.0},
                    {"type": "image", "path": "proj/assets/thumbnail.png", "duration_s": 3.5, "zoom": "in", "transition": "smoothleft", "transition_s": 0.5},
                ],
                output_path="proj/output/test_final.mp4",
                project_dir="proj",
                narration_path=tts_res["relative_path"],
                music_path="ambient_synth",
                music_volume=0.15,
                ducking=True,
                subtitle_path=tts_res["ass_path"],
                width=1280,
                height=720,
                fps=30,
                attributions=[{"asset": "proj/assets/thumbnail.png", "source": "Local", "license": "CC0"}],
                ctx=ctx,
            )
            self.assertTrue(render_res["ok"] and render_res["verified"])
            self.assertTrue((ws / "proj/project.json").is_file())
            self.assertTrue((ws / "proj/timeline.json").is_file())
            self.assertTrue((ws / "proj/attribution.json").is_file())
            self.assertTrue((ws / "proj/CREDITS.md").is_file())

            # 4. Automated audiovisual verification (ffprobe + blackdetect + volumedetect + 6-frame storyboard)
            ver_res = vs.verify_output(video_path="proj/output/test_final.mp4", ctx=ctx)
            self.assertTrue(ver_res["ok"] and ver_res["verified"])
            self.assertTrue(ver_res["probe"]["has_video"])
            self.assertTrue(ver_res["probe"]["has_audio"])
            self.assertEqual(ver_res["black_intervals"], 0)
            self.assertTrue(str(ver_res.get("image_data_url", "")).startswith("data:image/png;base64,"))
            self.assertTrue((ws / ver_res["storyboard_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
