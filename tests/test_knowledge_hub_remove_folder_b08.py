from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from yaver_linux.knowledge_hub import KnowledgeHub


class TestKnowledgeHubRemoveFolderB08(unittest.TestCase):
    def test_remove_folder_does_not_delete_underscore_or_percent_sibling_exclusions(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            hub = KnowledgeHub(root / "hub.db")
            try:
                folder_a = root / "proj_1"
                folder_b = root / "projX1"
                folder_pct = root / "a%b"
                folder_pct_other = root / "aZZZb"
                for d in (folder_a, folder_b, folder_pct, folder_pct_other):
                    d.mkdir()

                f_a = folder_a / "notes.txt"
                f_b = folder_b / "keep.txt"
                f_pct = folder_pct / "own.txt"
                f_pct_other = folder_pct_other / "keep_pct.txt"
                for f in (f_a, f_b, f_pct, f_pct_other):
                    f.write_text("hello world example content for indexing", encoding="utf-8")

                hub.index_folder(folder_a)
                hub.index_folder(folder_b)
                hub.index_folder(folder_pct)
                hub.index_folder(folder_pct_other)

                self.assertTrue(hub.remove_document_by_path(f_a, suppress_future_index=True))
                self.assertTrue(hub.remove_document_by_path(f_b, suppress_future_index=True))
                self.assertTrue(hub.remove_document_by_path(f_pct, suppress_future_index=True))
                self.assertTrue(hub.remove_document_by_path(f_pct_other, suppress_future_index=True))

                hub.remove_folder(folder_a)
                hub.remove_folder(folder_pct)

                excluded = {
                    row[0]
                    for row in hub._conn.execute("SELECT file_path FROM excluded_documents").fetchall()
                }
                self.assertNotIn(str(f_a.resolve()), excluded)
                self.assertNotIn(str(f_pct.resolve()), excluded)
                self.assertIn(str(f_b.resolve()), excluded)
                self.assertIn(str(f_pct_other.resolve()), excluded)
            finally:
                hub.close()
