"""Görsel üretim varsayılanı (SVG kaçış engeli + görsel QA önizleme) ve Bileşen Güncellemeleri 'Tümünü güncelle ve doğrula' testleri."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

from yaver_linux.agent.media_generation import (
    MediaGenerationService,
    should_block_silent_svg_fallback,
)
from yaver_linux.component_update_bridge import (
    ComponentUpdateBridge,
    detect_codex_install_method,
)


class VisualQaAndComponentBulkUpdateTests(unittest.TestCase):
    def test_silent_svg_fallback_blocked_for_visual_requests_and_allowed_for_explicit_svg(self):
        for prompt in (
            "Wayland ve X11 arasındaki farkları anlatan, tamamen Türkçe yazılı bir infografik oluştur.",
            "Linux hakkında sinematik bir poster yap",
            "YouTube kapak görseli hazırla",
            "Sistem mimarisi şeması çiz",
        ):
            msg = should_block_silent_svg_fallback(
                "files.write_text",
                {"path": "out.svg", "content": "<svg xmlns='http://www.w3.org/2000/svg'></svg>"},
                prompt,
            )
            self.assertIn("media.generate_image", msg, f"Expected block for: {prompt}")

        # Explicit SVG/vector request MUST remain allowed
        ok_msg = should_block_silent_svg_fallback(
            "files.write_text",
            {"path": "logo.svg", "content": "<svg></svg>"},
            "Bana basit bir SVG vektör ikonu kodu yaz",
        )
        self.assertEqual(ok_msg, "")

        # Non-SVG file write MUST remain allowed
        ok_md = should_block_silent_svg_fallback(
            "files.write_text",
            {"path": "notlar.md", "content": "# İnfografik notları"},
            "Wayland ve X11 infografik notlarını kaydet",
        )
        self.assertEqual(ok_md, "")

    def test_media_generate_image_returns_vision_preview_data_url_and_in_chat_images(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sample = root / "raw.png"
            Image.new("RGB", (640, 360), color=(20, 40, 80)).save(sample, format="PNG")

            svc = MediaGenerationService(
                workspace_root_getter=lambda: root,
                preferences_getter=lambda: {"mediaAllowPaidApi": False, "chatProvider": "codex"},
                codex_generator=lambda prompt, **kw: (sample, prompt),
            )
            res = svc.generate_image(
                prompt="Wayland ve X11 farkları Türkçe infografik",
                preset="infographic",
                output_format="png",
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["qa_required"])
            self.assertEqual(res["dimensions"], [640, 360])
            self.assertTrue(str(res.get("image_data_url", "")).startswith("data:image/jpeg;base64,"))
            self.assertTrue(res["images"][0]["generated"])
            self.assertIn("media.edit_image", res["summary"])

    def test_detect_codex_standalone_and_bulk_update_active_task_guard(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rel_old = root / ".codex" / "packages" / "standalone" / "releases" / "0.177.3-linux"
            (rel_old / "bin").mkdir(parents=True)
            (rel_old / "bin" / "codex").write_text("#!/bin/sh\necho codex-cli 0.177.3\n", encoding="utf-8")
            os.chmod(rel_old / "bin" / "codex", 0o755)
            cur_link = root / ".codex" / "packages" / "standalone" / "current"
            os.symlink(str(rel_old), cur_link)
            bin_link = root / "codex"
            os.symlink(str(cur_link / "bin" / "codex"), bin_link)

            info = detect_codex_install_method(bin_link)
            self.assertEqual(info["method"], "standalone_codex")
            self.assertEqual(info["current_link"], str(cur_link))
            self.assertEqual(info["prev_target"], str(rel_old))

            # Active task guard MUST block updateAllAndVerify when idle() is False
            bridge = ComponentUpdateBridge.__new__(ComponentUpdateBridge)
            bridge._allowed = True
            bridge._idle = lambda: False
            bridge._message = ""
            bridge.changed = MagicMock()
            bridge._run = MagicMock()
            bridge.updateAllAndVerify()
            bridge._run.assert_not_called()
            self.assertIn("Aktif bir görev", bridge._message)


if __name__ == "__main__":
    unittest.main()
