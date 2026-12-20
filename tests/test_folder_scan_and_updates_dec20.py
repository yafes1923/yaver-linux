"""A folder can be scanned on request, and the update answer says whether anything important waits."""
from pathlib import Path
import tempfile
import unittest

from yaver_linux.agent.service import AgentService
from yaver_linux.local_answers import chat_answer
from yaver_linux.security import PolicyError


ROUTERS = ("classify_local_capability",)


class FolderScan(unittest.TestCase):
    def test_a_disguised_script_is_found_and_nothing_is_touched(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "ws"
            root.mkdir()
            (root / "foto.jpg.sh").write_text("#!/bin/sh\necho deneme\n")
            (root / "not.txt").write_text("Elektrik 450 TL\n")
            service = AgentService(Path(td) / "rt", workspace_root=root)
            self.assertTrue(service.registry.get("files.scan_threats").read_only)
            result = service.files.scan_threats(str(root), root_override=root)
            self.assertTrue(result["ok"], result)
            self.assertEqual((result["scanned_files"], result["confirmed_count"], result["suspected_count"]), (2, 0, 1))
            self.assertTrue(result["findings"][0]["file"].endswith("foto.jpg.sh"))
            self.assertEqual(len(list(root.iterdir())), 2)
            with self.assertRaises(PolicyError):
                service.files.scan_threats(str(root / "yok"), root_override=root)


class UpdateAnswer(unittest.TestCase):
    def test_it_answers_whether_something_important_waits(self):
        sample = ["llvm 23.1-2 -> 23.1-3", "fzf 0.75 -> 0.76"]
        plain = chat_answer("system.check_updates", {"ok": True, "pending_count": 2, "pending_sample": sample, "critical_pending": []})
        self.assertIn("çekirdek", plain)
        self.assertIn("llvm ve fzf", plain)
        self.assertIn("kurmadım", plain)
        crit = chat_answer("system.check_updates", {"ok": True, "pending_count": 3, "pending_sample": ["linux-cachyos 1 -> 2", *sample], "critical_pending": ["linux-cachyos 1 -> 2"]})
        self.assertIn("Önemli olanlar: linux-cachyos.", crit)


class TrashIsNotAlwaysCleanup(unittest.TestCase):
    def test_sending_something_to_the_trash_is_left_to_the_conversation(self):
        from yaver_linux import local_router
        route = next(getattr(local_router, n) for n in ROUTERS if hasattr(local_router, n))
        cap = lambda q: getattr(route(q), "capability", "")
        for q in ("Birini çöpe at, hangisi kalsın sen seç.", "Hangisi eskiyse çöp kutusuna taşı"):
            self.assertNotEqual(cap(q), "packages.inspect_cleanup", q)
        self.assertEqual(cap("Gereksiz paket önbelleği ne kadar yer kaplıyor, bak"), "packages.inspect_cleanup")

    def test_files_called_notes_are_not_the_memory(self):
        from yaver_linux.local_router import classify_local_capability
        cap = lambda q: getattr(classify_local_capability(q), "capability", "")
        for q in ("notlar_b klasöründe birbirinin aynısı olan dosya var mı?", "Notlar klasöründe neler var?", "notlar.txt dosyasında ne yazıyor?"):
            self.assertNotEqual(cap(q), "memory.recall", q)
        for q in ("Notlarımda doktor randevusu var mı?", "Hafızanda dosya düzenimle ilgili ne var?"):
            self.assertEqual(cap(q), "memory.recall", q)


if __name__ == "__main__":
    unittest.main()
