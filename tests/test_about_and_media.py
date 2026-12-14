"""Yaver Linux — Hakkında bölümü, arındırılmış hata raporu ve Üretken Medya testleri."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from yaver_linux.about_info import (
    DEVELOPER_NAME,
    GITHUB_DISCUSSIONS_ENABLED,
    GITHUB_ISSUES_ENABLED,
    LICENSE_SPDX,
    ORIGIN_TR,
    AboutBridge,
    build_sanitized_system_report,
    scrub_personal_data,
)
from yaver_linux.agent.authorization import AuthorizationEngine, AuthorizationRequest
from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel, TrustBoundary
from yaver_linux.agent.media_generation import (
    MediaGenerationService,
    probe_subscription_media_capabilities,
)
from yaver_linux.security import Mode


def _create_tiny_png(path: Path) -> Path:
    from PIL import Image
    img = Image.new("RGBA", (256, 256), (20, 120, 220, 255))
    img.save(path, format="PNG")
    return path


class AboutAndMediaTests(unittest.TestCase):
    def test_about_metadata_and_sanitized_bug_report_scrubs_all_pii(self) -> None:
        self.assertEqual(DEVELOPER_NAME, "Enes Yücel")
        self.assertEqual(LICENSE_SPDX, "GPL-3.0-or-later")
        self.assertIn("Türkiye'de geliştirilen", ORIGIN_TR)
        self.assertTrue(GITHUB_ISSUES_ENABLED)
        self.assertFalse(GITHUB_DISCUSSIONS_ENABLED)

        dirty = (
            "Hata /home/alice/gizli/dosya.txt içinde oldu. "
            "E-posta: alice@example.com IP: 192.168.1.44 "
            "Anahtar: sk-1234567890abcdef1234567890"
        )
        rep = build_sanitized_system_report(
            app_version="0.1.0",
            user_description=dirty,
            include_system_info=True,
            active_provider="codex",
            active_tts_engine="chirp3",
        )
        self.assertNotIn("/home/alice", rep)
        self.assertNotIn("alice@example.com", rep)
        self.assertNotIn("192.168.1.44", rep)
        self.assertNotIn("sk-1234567890", rep)
        self.assertIn("/home/<kullanıcı>", rep)
        self.assertIn("<e-posta-gizlendi>", rep)
        self.assertIn("<ip-gizlendi>", rep)
        self.assertIn("<anahtar-gizlendi>", rep)

        # AboutBridge must NOT open any URL during prepareBugReport; only on explicit openApprovedBugReport
        opened_urls: list[str] = []
        bridge = AboutBridge(app_root=REPO_ROOT, open_url_fn=opened_urls.append)
        preview = bridge.prepareBugReport("Kısa test açıklaması", True)
        self.assertEqual(opened_urls, [])
        self.assertIn("Kısa test açıklaması", preview)
        bridge.openApprovedBugReport("Test başlık", preview)
        self.assertEqual(len(opened_urls), 1)
        self.assertTrue(opened_urls[0].startswith("https://github.com/yafes1923/yaver-linux/issues/new"))
        self.assertIn("GPL-3.0-or-later", bridge.thirdPartyNotices or bridge.licenseSpdx)

    def test_media_generation_service_generate_edit_and_honest_video_report(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "workspace"
            ws.mkdir()

            def _fake_codex(prompt, *, work_dir, input_image=None, transparent_background=False, **_kw):
                out = work_dir / "gen_out.png"
                _create_tiny_png(out)
                return out, f"Revised: {prompt[:40]}"

            svc = MediaGenerationService(
                workspace_root_getter=lambda: ws,
                preferences_getter=lambda: {"chatProvider": "codex", "mediaAllowPaidApi": False},
                codex_generator=_fake_codex,
            )

            # Generate YouTube thumbnail as JPEG
            gen = svc.generate_image(
                prompt="Linux masaüstü yapay zekâ rehberi kapağı",
                preset="youtube_thumbnail",
                output_format="jpeg",
            )
            self.assertTrue(gen["ok"], gen)
            out_file = Path(gen["path"])
            self.assertTrue(out_file.is_file())
            self.assertEqual(out_file.suffix, ".jpg")
            self.assertEqual(len(gen["images"]), 1)
            self.assertTrue(gen["images"][0]["generated"])
            self.assertTrue(gen["images"][0]["image_url"].startswith("file://"))

            # Edit existing image and preserve original
            orig_bytes = out_file.read_bytes()
            edited = svc.edit_image(
                source_path=str(out_file),
                instruction="Arka planı koyu gece gökyüzü yap",
                output_format="png",
                transparent_background=True,
            )
            self.assertTrue(edited["ok"], edited)
            edited_file = Path(edited["path"])
            self.assertTrue(edited_file.is_file())
            self.assertNotEqual(edited_file, out_file)
            self.assertEqual(out_file.read_bytes(), orig_bytes)  # Original untouched!

            # Honest video capabilities report
            vid = svc.video_capabilities()
            self.assertTrue(vid["ok"])
            self.assertFalse(vid["direct_generative_video"])
            self.assertIn("Video Stüdyosu", vid["summary"])

    def test_mandatory_update_restricts_root_mutations_only_when_verified(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng = AuthorizationEngine(db_path=Path(td) / "auth.sqlite3")
            spec_mut = CapabilitySpec(
                name="files.write_text",
                title_tr="Dosya yaz",
                description_tr="Dosya yaz",
                category="files",
                risk=RiskLevel.LOW,
                read_only=False,
                input_schema={},
                handler=lambda *a, **kw: {},
            )
            spec_ro = CapabilitySpec(
                name="files.list",
                title_tr="Listele",
                description_tr="Listele",
                category="files",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={},
                handler=lambda *a, **kw: {},
            )
            eng.mandatory_update_active_fn = lambda: True

            # Read-only remains 100% accessible (never locks user out!)
            dec_ro = eng.authorize(
                AuthorizationRequest(capability="files.list", params={}, mode=Mode.ROOT, spec=spec_ro)
            )
            self.assertEqual(dec_ro.outcome, "allow")

            # Mutating Root action restricted until mandatory verified update is applied
            dec_mut = eng.authorize(
                AuthorizationRequest(
                    capability="files.write_text",
                    params={"path": "a.txt", "content": "hi"},
                    mode=Mode.ROOT,
                    spec=spec_mut,
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(dec_mut.outcome, "require_approval")
            self.assertEqual(dec_mut.rule_id, "mandatory_update_restriction")


if __name__ == "__main__":
    unittest.main()
