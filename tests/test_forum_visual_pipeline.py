"""Focused regression tests for visual QA auto-retry, edge clipping, and general media transfer."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw, PngImagePlugin

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from yaver_linux.agent.media_generation import MediaGenerationService, evaluate_generated_image_qa
from yaver_linux.agent.preference_contract import resolve_active_preferences
from yaver_linux.agent.visual_transfer import is_direct_https_image_url, strip_image_metadata_for_upload


class ForumVisualPipelineTests(unittest.TestCase):
    def test_generate_image_auto_retries_when_first_attempt_is_too_similar(self) -> None:
        with tempfile.TemporaryDirectory(prefix="yaver-qa-retry-") as td:
            out = Path(td)
            calls: list[str] = []

            def _make_img(path: Path, variant: int) -> None:
                img = Image.new("RGB", (640, 360), color=(248, 245, 238) if variant == 1 else (24, 34, 48))
                d = ImageDraw.Draw(img)
                if variant == 1:
                    d.rectangle([40, 40, 280, 310], fill=(180, 70, 45))
                    d.ellipse([360, 70, 580, 290], fill=(40, 120, 95))
                else:
                    d.polygon([(320, 30), (590, 320), (50, 320)], fill=(230, 175, 50))
                    d.rectangle([180, 140, 460, 260], fill=(95, 60, 150))
                img.save(path, format="PNG")

            def _fake_codex(prompt: str, *, work_dir: Path, transparent_background: bool, cancel_event=None):
                calls.append(prompt)
                p = work_dir / f"gen_{len(calls)}.png"
                # Call 1: cover (variant 1); Call 2: section first try (variant 1 -> too similar!);
                # Call 3: automatic QA retry (variant 2 -> distinct!)
                _make_img(p, 1 if len(calls) <= 2 else 2)
                return p, prompt

            svc = MediaGenerationService(
                workspace_root_getter=lambda: out,
                codex_generator=_fake_codex,
                agy_generator=_fake_codex,
            )
            svc._preferred_provider_order = lambda req="auto": ["codex"]  # type: ignore[assignment]

            r1 = svc.generate_image(prompt="Btrfs ve Snapper Kapak", preset="forum_banner", role="cover")
            self.assertTrue(r1["ok"])
            self.assertTrue(r1["qa_passed"])
            self.assertFalse(r1["retried"])

            r2 = svc.generate_image(
                prompt="Btrfs Alt Birim Mimarisi",
                preset="infographic",
                role="section",
                section_title="Alt Birimler",
            )
            self.assertTrue(r2["ok"])
            self.assertTrue(r2["retried"])
            self.assertEqual(r2["attempts"], 2)
            self.assertTrue(r2["qa_passed"])
            self.assertEqual(len(calls), 3)
            self.assertIn("Mandatory QA retry correction", calls[2])

    def test_evaluate_generated_image_qa_flags_edge_clipped_text(self) -> None:
        with tempfile.TemporaryDirectory(prefix="yaver-clip-") as td:
            p = Path(td) / "clipped.png"
            img = Image.new("RGB", (640, 360), color=(240, 240, 240))
            d = ImageDraw.Draw(img)
            d.rectangle([20, 20, 620, 340], fill=(30, 50, 80))
            img.save(p, format="PNG")

            fake_res = MagicMock()
            fake_res.txts = ["Btrfs Snapper"]
            # Box right on the top/left edge (x=1, y=1 -> clipped!)
            fake_res.boxes = [[[1.0, 1.0], [180.0, 1.0], [180.0, 30.0], [1.0, 30.0]]]
            fake_ocr = MagicMock(return_value=fake_res)
            with patch("yaver_linux.agent.media_generation._RAPIDOCR_ENGINE", fake_ocr):
                qa = evaluate_generated_image_qa(p, prompt="Btrfs Snapper", run_ocr=True)
                self.assertFalse(qa["passed"])
                self.assertEqual(qa["clipped_text_count"], 1)
                self.assertTrue(any("taşan/kesilen" in w for w in qa["warnings_tr"]))

    def test_transfer_image_prepare_local_and_verify_url(self) -> None:
        with tempfile.TemporaryDirectory(prefix="yaver-xfer-") as td:
            root = Path(td)
            src = root / "sample.png"
            img = Image.new("RGB", (320, 180), color=(50, 90, 120))
            meta = PngImagePlugin.PngInfo()
            meta.add_text("Comment", "local-secret-metadata")
            img.save(src, format="PNG", pnginfo=meta)

            svc = MediaGenerationService(workspace_root_getter=lambda: root / "out")
            res_local = svc.transfer_image(path=str(src), mode="prepare_local")
            self.assertTrue(res_local["ok"])
            self.assertTrue(res_local["exif_stripped"])
            with Image.open(res_local["local_clean_path"]) as clean_img:
                self.assertNotIn("Comment", clean_img.info)

            res_bad = svc.transfer_image(url="file:///etc/passwd", mode="verify_url")
            self.assertFalse(res_bad["ok"])
            self.assertFalse(is_direct_https_image_url("https://127.0.0.1/a.png"))

    def test_explicit_draft_clear_and_learned_preferences_resolved(self) -> None:
        memories = [
            {
                "id": "e215acb7",
                "text": (
                    "Forum rehberleri görsel tercihi: İlk görsel konuya kapsamlı bir genel bakış ve kısa açıklayıcı bilgi sunsun; "
                    "sonraki görseller ilgili bölümleri daha ayrıntılı açıklasın ve birbirine benzer tek tip tasarımlar olmasın. "
                    "Yazılı şema ve görseller mümkün olduğunca Türkçe olsun"
                ),
                "trustTier": "user_confirmed",
                "scopeType": "global",
            }
        ]
        query = (
            "TurkHackTeam ve Techolay'da Linux'ta Btrfs, Snapper ve sistem kurtarma teknolojileri hakkında "
            "kapsamlı ve profesyonel bir rehber hazırla. Güncel kaynakları araştır, daha önce öğrendiğin tercihlerimi uygula. "
            "Eski taslakları temizle. Karşılaştığın teknik sorunları bağımsız çöz. Gerçek forum önizlemelerini doğrula ancak yayınlama."
        )
        contract = resolve_active_preferences(conversation_id="conv-btrfs", user_query=query, memory_notes=memories)
        kinds = {c.kind for c in contract.criteria}
        self.assertIn("visual_diversity", kinds)
        self.assertIn("visual_language", kinds)
        self.assertIn("explicit_replace_draft", kinds)
        self.assertIn("target_preview", kinds)


if __name__ == "__main__":
    unittest.main()
