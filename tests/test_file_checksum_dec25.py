"""files.checksum reads a file and compares two numbers; it changes, runs and vouches for nothing."""
from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication

from yaver_linux.agent import files as F
from yaver_linux.agent.service import AgentService
from yaver_linux.agent.contracts import RiskLevel
from yaver_linux.security import Mode, PolicyError

APP = QCoreApplication.instance() or QCoreApplication([])


class Checksum(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "ws"
        self.root.mkdir()
        self.agent = AgentService(runtime_dir=Path(folder.name) / "rt", workspace_root=self.root)
        self.addCleanup(self.agent.close)
        self.file = self.root / "sistem.iso"
        self.file.write_bytes(b"yaver" * 700_000)  # more than one block
        self.right = hashlib.sha256(self.file.read_bytes()).hexdigest()

    def run_it(self, path="sistem.iso", expected="", **kw):
        return self.agent.files.checksum(path, expected, root_override=self.root, **kw)

    def test_same_value_as_the_system_tool(self):
        told = subprocess.run(["sha256sum", str(self.file)], capture_output=True, text=True, check=True).stdout.split()[0]
        out = self.run_it()
        self.assertEqual((out["sha256"], out["matches"], out["size"]), (told, None, self.file.stat().st_size))
        (self.root / "bos.txt").touch()
        self.assertEqual(self.run_it("bos.txt")["sha256"], hashlib.sha256(b"").hexdigest())

    def test_the_ways_an_official_digest_is_written(self):
        r = self.right
        spaced = " ".join(r[i:i + 4] for i in range(0, 64, 4)).upper()
        listed = f"{'0' * 64}  baska.iso\n{r} *sistem.iso\n"
        bsd = f"SHA256 (sistem.iso) = {r}\nSHA256 (baska.iso) = {'1' * 64}"
        for given in (r, r.upper(), f"  sha256:{r}\n", spaced, ":".join(r[i:i + 2] for i in range(0, 64, 2)), f"{r}  sistem.iso", listed, bsd):
            self.assertIs(self.run_it(expected=given)["matches"], True, given[:80])

    def test_a_different_digest_is_said_plainly(self):
        wrong = ("0" if self.right[0] != "0" else "1") + self.right[1:]
        out = self.run_it(expected=wrong)
        self.assertIs(out["matches"], False)
        self.assertIn("EŞLEŞMİYOR", out["summary"])

    def test_what_cannot_be_compared_is_no_match(self):
        for given, word in (("abc", "geçerli bir SHA-256"), ("a" * 40, "SHA-1"), ("a" * 32, "MD5"), (self.right[:-1], "geçerli bir SHA-256"),
                            (f"{self.right}  baska.iso", "başka bir dosyanın"), (f"{'0' * 64} a.iso\n{'1' * 64} b.iso", "birden çok")):
            out = self.run_it(expected=given)
            self.assertIsNone(out["matches"], given)
            self.assertIn(word, out["comparison_error"])
            self.assertNotIn("EŞLEŞİYOR", out["summary"])

    def test_it_never_calls_the_file_trustworthy(self):
        for given in ("", self.right, "0" * 64):
            text = self.run_it(expected=given)["summary"].casefold()
            self.assertNotRegex(text, r"\b(?:güvenilirdir|güvenlidir|güvenle|temiz)\b")
        self.assertIn("göstermez", self.run_it(expected=self.right)["summary"])

    def test_the_file_and_its_times_stay_and_nothing_is_started(self):
        script = self.root / "kur.sh"
        script.write_text(f"#!/bin/sh\ntouch {self.root}/calisti\n")
        script.chmod(0o755)
        os.utime(script, ns=(10 ** 18, 10 ** 18))
        before, names = script.stat(), sorted(os.listdir(self.root))
        with patch("subprocess.Popen", side_effect=AssertionError("süreç")), patch("os.system", side_effect=AssertionError("süreç")):
            self.run_it("kur.sh", "0" * 64)
        after = script.stat()
        for field in ("st_size", "st_mode", "st_mtime_ns", "st_ctime_ns", "st_atime_ns", "st_ino"):
            self.assertEqual(getattr(before, field), getattr(after, field), field)
        self.assertEqual(sorted(os.listdir(self.root)), names)

    def test_a_read_only_file_and_folder(self):
        self.file.chmod(0o400)
        self.root.chmod(0o500)
        self.addCleanup(self.root.chmod, 0o700)
        self.assertEqual(self.run_it()["sha256"], self.right)

    def test_forbidden_places_and_kinds(self):
        (self.root / ".gizli").write_text("x")
        (self.root / "klasor").mkdir()
        (self.root / "bag.iso").symlink_to(self.file)
        os.mkfifo(self.root / "boru")
        for path in (".gizli", ".ssh/id_rsa", "klasor", "bag.iso", "boru", "yok.iso", "../rt", "/etc/passwd", "/dev/zero"):
            with self.subTest(path=path), self.assertRaises(PolicyError):
                self.run_it(path)

    def test_the_safety_rules_cover_it(self):
        from yaver_linux.safety_constitution import assess_step_constitution
        self.assertEqual(assess_step_constitution("files.checksum", {"path": "~/.ssh/id_rsa"}, mode=Mode.ROOT).decision, "deny")

    def test_a_file_still_being_written_gives_no_digest(self):
        real, grown = os.readv, []

        def readv(fd, buffers):
            if not grown:
                grown.append(1)
                with self.file.open("ab") as f:
                    f.write(b"devam")
            return real(fd, buffers)
        with patch.object(F.os, "readv", readv):
            out = self.run_it(expected=self.right)
        self.assertFalse(out["ok"])
        self.assertNotIn("sha256", out)

    def test_stopping(self):
        stop = threading.Event()
        stop.set()
        out = self.run_it(cancel_event=stop)
        self.assertEqual((out["ok"], out["cancelled"]), (False, True))
        self.assertNotIn("sha256", out)

    def test_it_is_a_reading_tool_in_both_modes(self):
        from yaver_linux.agent.authorization import AuthorizationRequest
        spec = self.agent.registry.get("files.checksum")
        self.assertTrue(spec.read_only)
        self.assertEqual(spec.risk, RiskLevel.READ_ONLY)
        for mode in (Mode.ADVICE, Mode.ROOT):
            d = self.agent.auth_engine.authorize(AuthorizationRequest(capability="files.checksum", params={"path": "sistem.iso"}, mode=mode, spec=spec,
                                                                      user_query="özetini hesapla", conversation_id="k"))
            self.assertEqual((d.allowed, d.requires_approval), (True, False))


if __name__ == "__main__":
    unittest.main()
