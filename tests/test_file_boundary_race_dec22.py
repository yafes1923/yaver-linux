"""A folder or file replaced by a link between the check and the action never leads outside (synthetic files)."""
from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

from yaver_linux.agent.contracts import ActionPlanStep, ExecutionPlan, RiskLevel
from yaver_linux.agent.files import FileOperationService, PolicyError


class SwapAfterCheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root, self.outside = base / "alan", base / "disari"
        (self.root / "k").mkdir(parents=True)
        self.outside.mkdir()
        (self.root / "k/a.txt").write_text("iceri")
        (self.outside / "a.txt").write_text("GIZLI-SENTETIK")
        self.files = FileOperationService(self.root, state_dir=base / "durum")

    def _swap_after(self, calls, what):
        """Run `what` right after the last path check of the operation."""
        real, left = self.files.resolve_safe_path, [calls]

        def checked(*a, **k):
            out = real(*a, **k)
            left[0] -= 1
            if left[0] == 0:
                what()
            return out
        self.files.resolve_safe_path = checked

    def _folder_becomes_link(self):
        (self.root / "k").rename(self.root / "eski")
        (self.root / "k").symlink_to(self.outside)

    def _file_becomes_link(self):
        (self.root / "k/a.txt").unlink()
        (self.root / "k/a.txt").symlink_to(self.outside / "a.txt")

    def _outside_untouched(self):
        self.assertEqual({p.name: p.read_text() for p in self.outside.iterdir()}, {"a.txt": "GIZLI-SENTETIK"})

    def test_copying_a_file_onto_its_other_name_does_not_empty_it(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "a.txt").write_text("sentetik")
            os.link(home / "a.txt", home / "b.txt")
            service = FileOperationService(home, allow_gio_trash=False, state_dir=home / ".durum")
            with self.assertRaises(PolicyError):
                service.copy_file("a.txt", "b.txt", overwrite=True)
            self.assertEqual((home / "a.txt").read_text(), "sentetik")
            (home / "c.txt").write_text("eski ve daha uzun bir metin")
            self.assertTrue(service.copy_file("a.txt", "c.txt", overwrite=True)["verified"])
            self.assertEqual((home / "c.txt").read_text(), "sentetik")

    def test_read(self):
        for swap in (self._folder_becomes_link, self._file_becomes_link):
            self.setUp()
            self._swap_after(1, swap)
            with self.assertRaises((PolicyError, OSError)):
                self.files.read_text_file("k/a.txt")

    def test_write(self):
        self._swap_after(2, self._folder_becomes_link)
        with self.assertRaises((PolicyError, OSError)):
            self.files.create_text_file("k/yeni.txt", "metin")
        self._outside_untouched()

    def test_patch(self):
        (self.outside / "a.txt").write_text("iceri")
        self._swap_after(2, self._folder_becomes_link)
        with self.assertRaises((PolicyError, OSError)):
            self.files.patch_text_file("k/a.txt", "iceri", "degisti")
        self.assertEqual((self.outside / "a.txt").read_text(), "iceri")

    def test_copy_does_not_bring_outside_content_in(self):
        self._swap_after(3, self._file_becomes_link)
        with self.assertRaises((PolicyError, OSError)):
            self.files.copy_file("k/a.txt", "kopya.txt")
        self.assertFalse((self.root / "kopya.txt").exists() and "GIZLI" in (self.root / "kopya.txt").read_text())

    def test_move_and_rename_stay_inside(self):
        (self.root / "b.txt").write_text("b")
        self._swap_after(3, self._folder_becomes_link)
        with self.assertRaises((PolicyError, OSError)):
            self.files.move_file("b.txt", "k/b.txt")
        self._outside_untouched()
        self.setUp()
        self._swap_after(2, self._folder_becomes_link)
        with self.assertRaises((PolicyError, OSError)):
            self.files.rename_file("k/a.txt", "c.txt")
        self._outside_untouched()

    def test_mkdir_and_trash_stay_inside(self):
        self._swap_after(1, self._folder_becomes_link)
        with self.assertRaises((PolicyError, OSError)):
            self.files.create_directory("k/yeni")
        self._outside_untouched()
        self.setUp()
        self._swap_after(1, self._folder_becomes_link)
        with self.assertRaises((PolicyError, OSError)):
            self.files.trash_item("k/a.txt")
        self._outside_untouched()

    def test_revise_and_restore_stay_inside(self):
        made = self.files.create_text_file("k/b.txt", "bir", conversation_id="s")
        (self.outside / "b.txt").hardlink_to(self.root / "k/b.txt")
        (self.root / "k/b.txt").unlink()  # the same file, now only outside
        self._swap_after(1, self._folder_becomes_link)
        with self.assertRaises((PolicyError, OSError)):
            self.files.revise_created_text("k/b.txt", "iki", made["content_sha256"], conversation_id="s")
        self.assertEqual((self.outside / "b.txt").read_text(), "bir")
        self.setUp()
        self.files.patch_text_file("k/a.txt", "iceri", "yeni")
        (self.outside / "a.txt").write_text("yeni")
        self._swap_after(1, self._folder_becomes_link)
        self.assertFalse(self.files.restore_trashed(["k/a.txt"])["ok"])
        self.assertEqual((self.outside / "a.txt").read_text(), "yeni")

    def test_search_does_not_read_through_a_swapped_folder(self):
        real = Path.is_symlink

        def swap(path):
            out = real(path)
            if path == self.root / "k/a.txt" and not real(self.root / "k"):
                self._folder_becomes_link()
            return out
        with mock.patch.object(Path, "is_symlink", swap):
            self.assertEqual(self.files.search_text("GIZLI")["matches"], [])

    def test_normal_operations_still_work(self):
        f = self.files
        self.assertTrue(f.create_text_file("k/yeni.txt", "bir")["verified"])
        os.chmod(self.root / "k/yeni.txt", 0o640)
        self.assertTrue(f.patch_text_file("k/yeni.txt", "bir", "iki")["verified"])
        self.assertTrue(f.create_text_file("k/yeni.txt", "üç", overwrite=True)["verified"])
        self.assertTrue(f.copy_file("k/yeni.txt", "kopya.txt")["verified"])
        self.assertEqual((self.root / "kopya.txt").stat().st_mode & 0o777, 0o640)
        self.assertEqual((self.root / "kopya.txt").stat().st_mtime_ns, (self.root / "k/yeni.txt").stat().st_mtime_ns)
        self.assertTrue(f.create_directory("d/e", parents=True)["verified"])
        self.assertTrue(f.move_file("kopya.txt", "d")["verified"])
        self.assertTrue(f.move_file("d", "k")["verified"])
        self.assertTrue(f.rename_file("k/d", "yeniad")["verified"])
        with self.assertRaises(PolicyError):
            f.move_file("k", "k/yeniad")
        self.assertTrue(f.trash_item("k/yeniad/kopya.txt")["verified"])
        self.assertTrue(f.restore_trashed(["k/yeniad/kopya.txt"])["verified"])
        self.assertEqual(f.read_text_file("k/yeniad/kopya.txt")["content"], "üç")


class BoundaryTests(unittest.TestCase):
    setUp, _outside_untouched = SwapAfterCheckTests.setUp, SwapAfterCheckTests._outside_untouched

    def test_organize_does_not_follow_a_category_link(self):
        (self.root / "foto.png").write_bytes(b"x")
        from yaver_linux.agent.files import ORGANIZE_CATEGORIES
        (self.root / ORGANIZE_CATEGORIES[".png"]).symlink_to(self.outside)
        res = self.files.organize_directory(".")
        self.assertEqual(res["skipped"], ["foto.png"])
        self.assertTrue((self.root / "foto.png").exists())
        self._outside_untouched()

    def test_text_search_does_not_open_hidden_files(self):
        for name in (".netrc", ".git-credentials", ".bash_history"):
            (self.root / name).write_text("aranan-sentetik")
        (self.root / "gorunur.txt").write_text("aranan-sentetik")
        found = self.files.search_text("aranan-sentetik")["matches"]
        self.assertEqual([Path(m["path"]).name for m in found], ["gorunur.txt"])


class PlanDigestTests(unittest.TestCase):
    def test_every_executed_field_changes_the_digest(self):
        step = ActionPlanStep("1", "files.read_text", "Oku", {"path": "a"}, fallback_capability="files.search_text",
                              fallback_params={"query": "a"}, timeout_s=5.0, max_retries=1)
        plan = ExecutionPlan("p", "Başlık", "amaç", "Root", (step,), RiskLevel.LOW, time.monotonic())
        self.assertEqual(plan.digest, replace(plan).digest)
        for change in ({"params": {"path": "b"}}, {"fallback_capability": "files.trash"}, {"fallback_params": {"query": "b"}},
                       {"timeout_s": 900.0}, {"max_retries": 9}):
            self.assertNotEqual(plan.digest, replace(plan, steps=(replace(step, **change),)).digest, change)
        for change in ({"objective": "başka"}, {"affected_paths": ("/etc",)}, {"affected_services": ("sshd",)}, {"ttl_seconds": 9e9}):
            self.assertNotEqual(plan.digest, replace(plan, **change).digest, change)


class GuardianNonceTests(unittest.TestCase):
    def test_a_nonce_works_once(self):
        from yaver_linux.actions.guardian_helper import GuardianHelperError, claim_nonce
        with tempfile.TemporaryDirectory() as tmp:
            claim_nonce("a" * 32, 1000, ledger=Path(tmp))
            claim_nonce("b" * 32, 1000, ledger=Path(tmp))
            with self.assertRaisesRegex(GuardianHelperError, "daha önce"):
                claim_nonce("a" * 32, 1000, ledger=Path(tmp))
            for bad in ("", "../../etc/x", "A" * 32):
                with self.assertRaises(GuardianHelperError):
                    claim_nonce(bad, 1000, ledger=Path(tmp))


if __name__ == "__main__":
    unittest.main()
