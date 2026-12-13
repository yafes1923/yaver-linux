"""office.create_presentation: dependency-free ODF presentations (2026-12-13 live acceptance 2).

Yaver had no presentation capability: it opened ONLYOFFICE and asked for screen sharing, which timed out.
"""
from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from yaver_linux.agent.documents import ArchiveAndDocumentService
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.policy import PolicyError

NS = {"draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
      "xlink": "http://www.w3.org/1999/xlink",
      "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0"}


class PresentationTests(unittest.TestCase):
    def setUp(self):
        from PIL import Image
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        Image.new("RGB", (1024, 576), "blue").save(self.root / "wide.jpg")
        Image.new("RGB", (600, 900), "red").save(self.root / "tall.png")
        self.service = ArchiveAndDocumentService(FileOperationService(self.root))

    def tearDown(self):
        self.tmp.cleanup()

    def slides(self, count=3):
        return [{"title": f"Haber {k}", "bullets": [f"Madde {k}.1", f"Madde {k}.2"],
                 "image": "wide.jpg" if k % 2 else "tall.png", "footer": f"1{k} Aralık 2026 · Kaynak {k}"}
                for k in range(1, count + 1)]

    def test_writes_a_valid_odp_with_one_page_per_slide_and_embedded_images(self):
        result = self.service.create_presentation("sunum.odp", "Haftanın haberleri", self.slides(5))
        self.assertTrue(result["verified"], result)
        self.assertEqual(result["slides"], 5)
        self.assertEqual(result["embedded_images_count"], 5)
        path = self.root / "sunum.odp"
        with zipfile.ZipFile(path) as zf:
            first = zf.infolist()[0]
            self.assertEqual(first.filename, "mimetype")
            self.assertEqual(first.compress_type, zipfile.ZIP_STORED)
            self.assertEqual(zf.read("mimetype"), b"application/vnd.oasis.opendocument.presentation")
            content = ET.fromstring(zf.read("content.xml"))
            ET.fromstring(zf.read("styles.xml"))
            manifest = zf.read("META-INF/manifest.xml").decode()
            pages = content.findall(".//draw:page", NS)
            self.assertEqual(len(pages), 5)
            for page in pages:
                hrefs = [img.get(f"{{{NS['xlink']}}}href") for img in page.findall(".//draw:image", NS)]
                self.assertEqual(len(hrefs), 1)
                self.assertIn(hrefs[0], zf.namelist())
                self.assertIn(hrefs[0], manifest)
            texts = " ".join("".join(p.itertext()) for p in content.findall(".//text:p", NS))
            for k in range(1, 6):
                self.assertIn(f"Haber {k}", texts)
                self.assertIn(f"Kaynak {k}", texts)

    def test_images_are_fitted_without_cropping_inside_the_same_frame(self):
        result = self.service.create_presentation("s.odp", "", self.slides(2))
        frames = [row["image_box_cm"] for row in result["slide_layout"]]
        wide, tall = frames
        self.assertAlmostEqual(wide[0] / wide[1], 1024 / 576, places=2)
        self.assertAlmostEqual(tall[0] / tall[1], 600 / 900, places=2)
        self.assertLessEqual(max(wide[0], tall[0]), 11.2 + 1e-6)
        self.assertLessEqual(max(wide[1], tall[1]), 6.3 + 1e-6)

    def test_text_that_would_overflow_a_slide_is_refused_before_writing(self):
        slides = self.slides(1)
        slides[0]["bullets"] = ["Çok uzun bir madde " * 12] * 6
        with self.assertRaises(PolicyError) as ctx:
            self.service.create_presentation("tasma.odp", "", slides)
        self.assertIn("1. slayt", str(ctx.exception))
        self.assertFalse((self.root / "tasma.odp").exists())

    def test_rejects_paths_outside_the_workspace_and_wrong_extensions(self):
        slide = [{"title": "A", "bullets": ["b"], "image": "/etc/passwd"}]
        with self.assertRaises(PolicyError):
            self.service.create_presentation("a.odp", "", slide)
        with self.assertRaises(PolicyError):
            self.service.create_presentation("a.pptx", "", self.slides(1))

    def test_text_is_marked_turkish_for_spellcheck(self):
        self.service.create_presentation("dil.odp", "", self.slides(1))
        with zipfile.ZipFile(self.root / "dil.odp") as zf:
            content = zf.read("content.xml").decode()
        self.assertIn('fo:language="tr"', content)
        self.assertIn('fo:country="TR"', content)

    def test_markup_in_text_is_escaped(self):
        slides = [{"title": "<b>A & B</b>", "bullets": ["x < y"], "footer": "\"q\""}]
        result = self.service.create_presentation("e.odp", "", slides)
        self.assertTrue(result["verified"])
        with zipfile.ZipFile(self.root / "e.odp") as zf:
            texts = "".join(ET.fromstring(zf.read("content.xml")).itertext())
        self.assertIn("<b>A & B</b>", texts)

    def test_capability_is_registered_with_overwrite_protection(self):
        from yaver_linux.agent.policy import _OVERWRITE_SENSITIVE_CAPABILITIES
        from yaver_linux.agent.registry import CapabilityRegistry
        registry = CapabilityRegistry()
        self.service.register_capabilities(registry)
        spec = registry.get("office.create_presentation")
        self.assertFalse(spec.read_only)
        self.assertIn("office.create_presentation", _OVERWRITE_SENSITIVE_CAPABILITIES)


if __name__ == "__main__":
    unittest.main()
