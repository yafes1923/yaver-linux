"""Focused Phase 6 regression tests for OCR CPU/cache bounds, short-lived process provenance, and Turkish ODP styles."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
import zipfile

from yaver_linux.agent import ocr_worker
from yaver_linux.agent.presentation import Slide, verify_odp, write_odp
from yaver_linux.agent.realtime_guardian import _sanitize_cmdline_tokens, capture_process_event_identity


class OcrWorkerBoundsTests(unittest.TestCase):
    def test_bounded_thread_env_and_isolated_worker_cache_and_cleanup(self) -> None:
        from yaver_linux.agent.ocr import close_ocr_worker, extract_text_from_png, ocr_worker_pid

        old_env = {k: os.environ.get(k) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_WAIT_POLICY")}
        try:
            for k in old_env:
                os.environ.pop(k, None)
            ocr_worker._configure_bounded_cpu_env()
            self.assertEqual(os.environ.get("OMP_NUM_THREADS"), "2")
            self.assertEqual(os.environ.get("OPENBLAS_NUM_THREADS"), "2")
            self.assertEqual(os.environ.get("MKL_NUM_THREADS"), "2")
            self.assertEqual(os.environ.get("OMP_WAIT_POLICY"), "PASSIVE")
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

        # Exercise isolated worker cache hit and deterministic process retirement
        import io
        from PIL import Image, ImageDraw

        img = Image.new("RGB", (320, 90), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.text((20, 30), "JARVIS LINUX 2026", fill=(0, 0, 0))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png_bytes = buf.getvalue()

        try:
            r1 = extract_text_from_png(png_bytes, return_details=True)
            pid = ocr_worker_pid()
            r2 = extract_text_from_png(png_bytes, return_details=True)
            self.assertTrue(r1["ok"])
            self.assertTrue(r2["ok"])
            self.assertGreater(pid, 0)
            self.assertLessEqual(r2["duration_ms"], max(80, r1["duration_ms"]))
        finally:
            close_ocr_worker()
        self.assertEqual(ocr_worker_pid(), 0)
        self.assertFalse(Path(f"/proc/{pid}").exists())


class ShortLivedProcessProvenanceTests(unittest.TestCase):
    def test_sanitize_cmdline_redacts_secrets(self) -> None:
        preview = _sanitize_cmdline_tokens(
            [
                "/usr/bin/python",
                "script.py",
                "--token",
                "super-secret-value",
                "--api-key=mykey123",
                "sk-1234567890abcdef",
                "--ok",
                "normal",
            ]
        )
        self.assertNotIn("super-secret-value", preview)
        self.assertNotIn("mykey123", preview)
        self.assertNotIn("sk-1234567890abcdef", preview)
        self.assertIn("[GİZLENDİ]", preview)
        self.assertIn("--ok normal", preview)

    def test_capture_process_event_identity_for_self(self) -> None:
        pid = os.getpid()
        exe = os.readlink(f"/proc/{pid}/exe")
        ident = capture_process_event_identity(pid, exe, "python")
        self.assertEqual(ident["pid"], pid)
        self.assertEqual(ident["uid"], os.getuid())
        self.assertIsNotNone(ident["ppid"])
        self.assertTrue(ident["parent_name"])
        self.assertTrue(ident["cwd"])
        self.assertTrue(ident["captured_at"])


class TurkishOdpDefaultLanguageTests(unittest.TestCase):
    def test_odp_styles_and_meta_declare_turkish(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "sunum.odp"
            slides = [
                Slide(
                    title="Linux Ekosistemi Özeti",
                    bullets=["Çekirdek performansı ve enerji verimliliği", "Masaüstü ortamı güncellemeleri"],
                    footer="Kaynak: Resmî duyurular",
                )
            ]
            write_odp(dst, "Linux Özeti", slides)
            self.assertEqual(verify_odp(dst, slides), [])
            with zipfile.ZipFile(dst) as zf:
                styles = zf.read("styles.xml").decode("utf-8")
                meta = zf.read("meta.xml").decode("utf-8")
                content = zf.read("content.xml").decode("utf-8")
            self.assertIn("<dc:language>tr-TR</dc:language>", meta)
            self.assertIn('style:default-style style:family="paragraph"', styles)
            self.assertIn('fo:language="tr" fo:country="TR"', styles)
            self.assertIn('fo:language="tr" fo:country="TR"', content)


class StartupBriefingPlaceResolutionTests(unittest.TestCase):
    def test_short_place_name_and_locative_deduplicate_identical_city_province(self) -> None:
        from yaver_linux.agent.startup_briefing import _short_place_name, _turkish_locative, resolve_unambiguous_place

        self.assertEqual(_short_place_name("Erzurum, Erzurum, Türkiye Cumhuriyeti"), "Erzurum")
        self.assertEqual(_turkish_locative("Erzurum, Erzurum"), "Erzurum'da")
        self.assertEqual(_turkish_locative("Palandöken, Erzurum"), "Erzurum Palandöken'de")
        self.assertEqual(_short_place_name("İstanbul, İstanbul, Türkiye Cumhuriyeti"), "İstanbul")
        self.assertEqual(_turkish_locative("İstanbul, İstanbul"), "İstanbul'da")

        # Unique exact district match beats nearby mountain/dam noise
        places = [
            {"name": "Palandöken, Erzurum, Türkiye Cumhuriyeti", "latitude": 39.889, "longitude": 41.281},
            {"name": "Palandöken Dağları, Erzurum, Türkiye Cumhuriyeti", "latitude": 39.783, "longitude": 41.250},
            {"name": "Palandöken Barajı, Erzurum, Türkiye Cumhuriyeti", "latitude": 39.662, "longitude": 41.016},
        ]
        resolved = resolve_unambiguous_place(places, query="Palandöken, Erzurum")
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["name"], "Palandöken, Erzurum, Türkiye Cumhuriyeti")

        # Genuinely ambiguous two settlements with same query must still return None
        ambiguous = [
            {"name": "Gölbaşı, Ankara, Türkiye Cumhuriyeti", "latitude": 39.79, "longitude": 32.81},
            {"name": "Gölbaşı, Adıyaman, Türkiye Cumhuriyeti", "latitude": 37.78, "longitude": 37.64},
        ]
        self.assertIsNone(resolve_unambiguous_place(ambiguous, query="Gölbaşı"))


if __name__ == "__main__":
    unittest.main()
