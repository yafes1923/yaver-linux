"""2026-12-24: a folder can be picked, the latest lessons are the latest ones, and a provider without its program is not connected."""
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux import privacy_center
from yaver_linux.feature_bridges import KnowledgeHubBridge
from yaver_linux.learning.presenter import build_learning_trend_summary

UI = Path(__file__).resolve().parents[1] / "src/yaver_linux/ui"


def lesson(name, created, updated):
    return {"id": name, "title_tr": name, "what_learned_tr": f"{name} içeriği", "status": "active", "pinned": True, "created_at": created, "updated_at": updated}


class LatestLessonsTest(unittest.TestCase):
    def test_use_does_not_make_an_old_lesson_new(self):
        now = time.time()
        got = build_learning_trend_summary([], [lesson("eski", now - 9e5, now), lesson("yeni", now - 60, now - 60)])["recentHighlights"]
        self.assertEqual([h["title_tr"] for h in got], ["yeni", "eski"])
        self.assertEqual(got[0]["plain_what_learned_tr"], "yeni içeriği")
        self.assertTrue(got[0]["learned_at_tr"])

    def test_the_card_reads_the_fields_it_is_given(self):
        card = (UI / "LearnOverviewTab.qml").read_text(encoding="utf-8").split('objectName: "recentHighlightsCard"')[1].split("// 6.")[0]
        for field in ("title_tr", "plain_what_learned_tr", "learned_at_tr"):
            self.assertIn(f"modelData.{field}", card)


class KnowledgeFolderTest(unittest.TestCase):
    def setUp(self):
        from PySide6.QtCore import QCoreApplication
        self.app = QCoreApplication.instance() or QCoreApplication([])
        folder = tempfile.TemporaryDirectory(prefix="yaver-deneme-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.bridge = KnowledgeHubBridge(self.root / "profil", memory_dir=self.root / "kisisel")
        self.addCleanup(self.bridge.close)
        self.added = []
        self.bridge.folderAdded.connect(self.added.append)

    def run_and_wait(self, call):
        call()
        end = time.monotonic() + 15
        while self.bridge.property("busy") and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.01)
        return self.bridge.property("status")

    def test_a_picked_folder_is_added_and_a_refusal_is_plain(self):
        notes = self.root / "Notlar ş"
        notes.mkdir()
        (notes / "a.txt").write_text("elma")
        self.assertIn("indekslendi", self.run_and_wait(lambda: self.bridge.addFolderUrl(notes.as_uri())))
        self.assertEqual(self.added, [str(notes)])
        refusal = self.run_and_wait(lambda: self.bridge.addFolder(str(self.root / "yok")))
        self.assertTrue(refusal.startswith("Klasör bulunamadı"), refusal)
        self.assertEqual(len(self.added), 1)

    def test_no_page_uses_the_dialog_that_picks_a_folder_by_itself(self):
        for page in UI.glob("*.qml"):
            self.assertIsNone(re.search(r"\bFolderDialog\s*\{", page.read_text(encoding="utf-8")), page.name)


class PrivacyTest(unittest.TestCase):
    def test_a_provider_without_its_program_is_not_connected(self):
        for here in (False, True):
            with tempfile.TemporaryDirectory() as folder, patch.object(privacy_center, "_client_installed", return_value=here):
                rows = {p["id"]: p for p in privacy_center.PrivacyCenterService(Path(folder)).summary()["connected_providers"]}
            for name in ("codex", "antigravity_acp"):
                self.assertEqual(rows[name]["connected"], here)
                self.assertEqual(rows[name]["status_tr"] == "Programı kurulu değil", not here)


if __name__ == "__main__":
    unittest.main()
