"""What appears under the target name between the check and the move is neither followed nor written over (synthetic files)."""
import errno
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from yaver_linux.agent import files as F
from yaver_linux.security import PolicyError


class TargetTakenMeanwhile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root, self.outside = base / "alan", base / "disari"
        (self.root / "k").mkdir(parents=True)
        (self.outside / "ic").mkdir(parents=True)
        (self.root / "a.txt").write_text("taşınan")
        self.files = F.FileOperationService(self.root, state_dir=base / "durum")

    def just_before(self, what):
        """Run `what` after every check, right before the folders are pinned for the action."""
        real, left = self.files._pinned, [1]

        def pinned(*paths):
            if left[0]:
                left[0] = 0
                what()
            return real(*paths)
        self.files._pinned = pinned

    def nothing_outside(self):
        self.assertEqual([p.name for p in self.outside.rglob("*")], ["ic"])

    def steps(self):
        return {"taşı": lambda: self.files.move_file("a.txt", "k/b.txt"), "adlandır": lambda: self.files.rename_file("a.txt", "b.txt")}

    def test_a_link_to_a_folder_does_not_take_the_file_out(self):
        self.just_before(lambda: (self.root / "k/b.txt").symlink_to(self.outside))
        with self.assertRaises(PolicyError):
            self.files.move_file("a.txt", "k/b.txt")
        self.nothing_outside()
        self.assertEqual((self.root / "a.txt").read_text(), "taşınan")

    def test_a_file_that_came_meanwhile_is_kept(self):
        for name, target in (("taşı", "k/b.txt"), ("adlandır", "b.txt")):
            with self.subTest(name):
                self.just_before(lambda: (self.root / target).write_text("sahibinin yeni dosyası"))
                with self.assertRaises(PolicyError):
                    self.steps()[name]()
                self.assertEqual(((self.root / target).read_text(), (self.root / "a.txt").read_text()), ("sahibinin yeni dosyası", "taşınan"))

    def test_overwriting_is_only_for_the_file_that_was_there(self):
        for name in ("move_file", "copy_file"):
            with self.subTest(name):
                (self.root / "k/b.txt").unlink(missing_ok=True)
                self.just_before(lambda: (self.root / "k/b.txt").write_text("sahibinin yeni dosyası"))
                with self.assertRaises((PolicyError, FileExistsError)):
                    getattr(self.files, name)("a.txt", "k/b.txt", overwrite=True)
                self.assertEqual((self.root / "k/b.txt").read_text(), "sahibinin yeni dosyası")
        self.assertTrue(self.files.move_file("a.txt", "k/b.txt", overwrite=True)["ok"])  # there from the start: asked for, and backed up
        self.assertEqual((self.root / "k/b.txt").read_text(), "taşınan")

    def test_new_folders_are_not_made_behind_a_link(self):
        real = Path.is_dir

        def is_dir(path, **k):  # the last look at the parent
            found = real(path, **k)
            if path == self.root / "k/yeni" and not (self.root / "k").is_symlink():
                (self.root / "k").rmdir()
                (self.root / "k").symlink_to(self.outside)
            return found
        with mock.patch.object(Path, "is_dir", is_dir), self.assertRaises(PolicyError):
            self.files.create_directory("k/yeni/alt", parents=True)
        self.nothing_outside()

    def test_new_folders_are_made(self):
        self.assertTrue(self.files.create_directory("k/bir/iki/üç", parents=True)["ok"])
        self.assertTrue((self.root / "k/bir/iki/üç").is_dir())


class OtherFileSystem(TargetTakenMeanwhile):
    """The same, where the two folders are on different file systems."""

    def setUp(self):
        super().setUp()
        real_new, real_replace, real_rename = getattr(F, "_rename_new", None), os.replace, os.rename

        def far(call):
            def guarded(a, b, *rest, **k):
                if Path(a).name == "a.txt":
                    raise OSError(errno.EXDEV, "x")
                return call(a, b, *rest, **k)
            return guarded
        for patch in ([mock.patch.object(F, "_rename_new", far(real_new))] if real_new else []) + [
                mock.patch.object(os, "replace", far(real_replace)), mock.patch.object(os, "rename", far(real_rename))]:
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_folder_moves_too_and_nothing_of_ours_is_left(self):
        self.assertTrue(self.files.move_file("a.txt", "k/b.txt")["ok"])
        self.assertEqual([p.name for p in (self.root / "k").iterdir()], ["b.txt"])

    def test_what_came_to_the_old_place_meanwhile_is_not_written_over_on_the_way_back(self):
        content, real = (self.root / "a.txt").read_text(), F.shutil.move

        def move(a, b, *rest, **k):
            done = real(a, b, *rest, **k)
            if Path(a).name == "a.txt":  # between the two halves both places are taken by somebody
                (self.root / "a.txt").write_text("sahibinin yenisi")
                (self.root / "k/b.txt").write_text("başkasının")
            return done
        with mock.patch.object(F.shutil, "move", move), self.assertRaises(PolicyError) as told:
            self.files.move_file("a.txt", "k/b.txt")
        self.assertEqual(((self.root / "a.txt").read_text(), (self.root / "k/b.txt").read_text()), ("sahibinin yenisi", "başkasının"))
        kept = next(p for p in (self.root / "k").iterdir() if p.name != "b.txt")
        self.assertEqual(kept.read_text(), content)  # nothing is lost, and the answer names the place
        self.assertIn(kept.name, str(told.exception))


class NoPromise(TargetTakenMeanwhile):
    """A file system that does not know the exclusive rename."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(F, "_rename_new", return_value=False, create=True)
        patch.start()
        self.addCleanup(patch.stop)


if __name__ == "__main__":
    unittest.main()
