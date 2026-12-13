"""office.create_document writes real Word (.docx) and OpenDocument (.odt) files.

Real Gemini GUI turn (2026-12-05): "Word belgesi oluştur, PDF olarak da kaydet" could only
produce the PDF because .docx was unsupported."""
from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from PySide6.QtGui import QGuiApplication

from yaver_linux.agent.documents import ArchiveAndDocumentService
from yaver_linux.agent.files import FileOperationService

BODY = ("## Temel malzemeler\n\n- Steril gazlı bez\n- **Elastik** bandaj\n\n"
        "## Kontrol\n\n1. Son kullanma tarihlerine bak\n2. Eksikleri tamamla\n\nAcil durumda 112'yi arayın.")


class WordDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_docx_is_a_valid_word_package_with_the_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = ArchiveAndDocumentService(FileOperationService(Path(tmp)))
            out = service.create_document("ilk-yardim.docx", "İlk Yardım Çantası", BODY, export_pdf=True)
            self.assertTrue(out["ok"] and out["verified"], out)
            path = Path(tmp) / "ilk-yardim.docx"
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
                self.assertTrue({"[Content_Types].xml", "_rels/.rels", "word/document.xml"} <= names)
                xml = z.read("word/document.xml").decode("utf-8")
            for text in ("İlk Yardım Çantası", "Steril gazlı bez", "Elastik", "112"):
                self.assertIn(text, xml)
            self.assertNotIn("**", xml)
            self.assertTrue((Path(tmp) / "ilk-yardim.pdf").is_file())
            self.assertGreaterEqual(out["pages"], 1)

    def test_markdown_table_becomes_a_real_word_table(self):
        body = "| Bilgi | Ayrıntı |\n| --- | --- |\n| Tarih | 12 Aralık |\n| Yer | Giriş katı |\n\nSon paragraf."
        with tempfile.TemporaryDirectory() as tmp:
            ArchiveAndDocumentService(FileOperationService(Path(tmp))).create_document("t.docx", "Duyuru", body)
            with zipfile.ZipFile(Path(tmp) / "t.docx") as z:
                xml = z.read("word/document.xml").decode("utf-8")
            self.assertEqual(xml.count("<w:tbl>"), 1)
            self.assertEqual(xml.count("<w:tr>"), 3)
            self.assertEqual(xml.count("<w:tc>"), 6)
            self.assertNotIn("---", xml)
            self.assertIn("Son paragraf.", xml)

    def test_odt_is_written_by_qt_and_reads_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = ArchiveAndDocumentService(FileOperationService(Path(tmp)))
            out = service.create_document("ilk-yardim.odt", "İlk Yardım Çantası", BODY)
            self.assertTrue(out["ok"], out)
            with zipfile.ZipFile(Path(tmp) / "ilk-yardim.odt") as z:
                self.assertIn("Steril gazlı bez", z.read("content.xml").decode("utf-8"))

    def test_existing_word_file_is_not_replaced_without_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "eski.docx").write_bytes(b"old")
            service = ArchiveAndDocumentService(FileOperationService(Path(tmp)))
            with self.assertRaises(Exception):
                service.create_document("eski.docx", "Yeni", BODY)
            self.assertEqual((Path(tmp) / "eski.docx").read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
