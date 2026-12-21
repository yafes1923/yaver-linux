"""Geçici belgelerle gerçek Qt köprüsü ve SQLite indeksinin bütünleşik testi."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import unittest

from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest

from yaver_linux.feature_bridges import KnowledgeHubBridge


class KnowledgeHubRealTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="yaver-knowledge-test-")
        self.addCleanup(directory.cleanup)
        self.profile = Path(directory.name) / "profile"
        self.documents = Path(directory.name) / "Belge örnekleri"
        self.documents.mkdir()
        self.opened: list[str] = []
        self.bridge = KnowledgeHubBridge(
            self.profile,
            open_file_fn=self.opened.append,
            resource_gate_fn=lambda: (False, ""),
            enable_watcher=False,
        )
        self.addCleanup(self.bridge.close)

    def _wait_until_idle(self) -> None:
        for _ in range(500):
            if not self.bridge.busy:
                return
            QTest.qWait(10)
        self.fail("Bilgi Merkezi işlemi beş saniye içinde tamamlanmadı.")

    def _search(self, query: str) -> list[dict]:
        self.bridge.search(query, "document", "", "", "")
        self._wait_until_idle()
        return self.bridge.searchResults

    def _indexed_paths(self) -> list[str]:
        db = self.profile / "knowledge_hub.sqlite3"
        with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as connection:
            return [row[0] for row in connection.execute("SELECT file_path FROM indexed_documents")]

    def test_turkish_source_open_update_and_deleted_document(self) -> None:
        doc = self.documents / "güzergâh #1.md"
        doc.write_text(
            "# Gezi planı\n\n## Rota ayrıntıları\nŞırnak güzergâhı için kervansaray ziyareti.\n",
            encoding="utf-8",
        )
        self.bridge.addFolder(str(self.documents))
        self._wait_until_idle()
        self.assertEqual(self._indexed_paths(), [str(doc)])
        self.assertFalse(self.bridge.allowExternalCloudShare)

        matches = self._search("sirnak guzergahi")
        self.assertEqual(len(matches), 1)
        result = matches[0]
        self.assertEqual(result["display_path"], str(doc))
        self.assertEqual(result["location_label"], "Rota ayrıntıları")
        self.assertIn("Şırnak", result["snippet"])
        self.bridge.openSearchResult(result)
        self.assertEqual(self.opened, [str(doc)])

        doc.write_text("# Yeni gözlem\n\nFırtına öncesi deniz feneri gözlemleri.\n", encoding="utf-8")
        self.bridge.syncAll()
        self._wait_until_idle()
        self.assertEqual(self._search("kervansaray"), [])
        updated = self._search("firtina")
        self.assertEqual(len(updated), 1)
        self.assertIn("Fırtına", updated[0]["snippet"])

        doc.unlink()
        self.bridge.openSearchResult(updated[0])
        self.assertEqual(self.opened, [str(doc)])
        self.bridge.syncAll()
        self._wait_until_idle()
        self.assertEqual(self._indexed_paths(), [])
        self.assertEqual(self._search("firtina"), [])

    def test_remove_document_keeps_file_out_of_future_scans(self) -> None:
        doc = self.documents / "bitkiler.txt"
        source = "Güvercinotu, değişken koşullarda çiçeklenir."
        doc.write_text(source, encoding="utf-8")
        self.bridge.addFolder(str(self.documents))
        self._wait_until_idle()

        matches = self._search("guvercinotu")
        self.assertEqual(len(matches), 1)
        self.bridge.removeDocument(matches[0]["doc_id"])
        self._wait_until_idle()
        self.assertEqual(self.bridge.searchResults, [])
        self.bridge.syncAll()
        self._wait_until_idle()
        self.assertEqual(self._indexed_paths(), [])
        self.assertEqual(self._search("guvercinotu"), [])
        self.assertEqual(doc.read_text(encoding="utf-8"), source)
