"""Nothing the user can write is ever executed with root rights (synthetic files only; pkexec is never started)."""
from __future__ import annotations

import importlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from build_setup_helper import build  # noqa: E402
from yaver_linux import central_update_providers as cup  # noqa: E402
from yaver_linux.actions import setup_helper_client as client  # noqa: E402
from yaver_linux.agent import guardian_access_client as gac  # noqa: E402

FIXED = re.compile(r"/usr/(?:bin|lib/yaver-linux)/[A-Za-z0-9-]+")


def _completed(rc=0, out="tamam", err=""):
    return subprocess.CompletedProcess([], rc, out, err)


class NoUserWritableCodeAsRootTests(unittest.TestCase):
    def test_source_never_hands_an_interpreter_or_variable_path_to_pkexec(self):
        for f in [*(ROOT / "src/yaver_linux").rglob("*.py"), *(ROOT / "tools").glob("*.py")]:
            for m in re.finditer(r"""["']/usr/bin/pkexec["']\s*,\s*([^,\]]+)""", f.read_text(encoding="utf-8")):
                self.assertNotRegex(m.group(1), r"bash|/sh\b|python|installer|script", f"{f.name}: {m.group(0)}")
            self.assertNotIn('which("pkexec")', f.read_text(encoding="utf-8"), f.name)

    def _capture(self, call):
        seen = []

        def run(argv, **kw):
            seen.append((list(argv), kw.get("input")))
            return _completed()
        with mock.patch.object(client, "setup_helper_problem_tr", return_value=""), \
                mock.patch.object(client.subprocess, "run", side_effect=run):
            call()
        return [s for s in seen if s[0][0].endswith("pkexec")]

    def test_helper_update_uses_the_fixed_helper(self):
        ready = {"ready": True, "package_version": "0.4.0-1"}
        with mock.patch("yaver_linux.actions.native_alpm.helper_repository_status", return_value=ready), \
                mock.patch.object(cup, "check_gpg_key_health", return_value={"status": "valid"}):
            calls = self._capture(cup.update_yaver_helpers_signed)
        self.assertEqual([c[0] for c in calls], [["/usr/bin/pkexec", "/usr/lib/yaver-linux/setup-helper", "helpers-update"]])

    def test_access_monitor_install_sends_only_a_path_list(self):
        def call():
            with mock.patch.object(gac, "installed_monitor_outdated", return_value=False), \
                    mock.patch.object(gac, "build_access_config", return_value={"owner_uid": 1000, "targets": []}), \
                    mock.patch.object(gac, "monitor_status", return_value={}):
                with self.assertRaises(ValueError):  # the socket check after the privileged step
                    cup.update_muhafiz_erisim_service(ROOT, Path("/nonexistent"))
        argv, sent = self._capture(call)[0]
        self.assertEqual(argv, ["/usr/bin/pkexec", "/usr/lib/yaver-linux/setup-helper", "access-install"])
        self.assertEqual(sent, '{"owner_uid": 1000, "targets": []}')

    def test_missing_or_user_writable_helper_is_refused_in_turkish_without_pkexec(self):
        with tempfile.TemporaryDirectory() as tmp:
            planted = Path(tmp) / "setup-helper"
            with mock.patch.object(client, "SETUP_HELPER", planted), mock.patch.object(client.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "kurulu değil"):
                    client.run_setup_helper("helpers-update")
                planted.write_text("#!/bin/sh\n")
                planted.chmod(0o755)
                with self.assertRaisesRegex(ValueError, "yalnız root'un"):
                    client.run_setup_helper("helpers-update")
                run.assert_not_called()

    def test_declined_polkit_is_reported_as_no_change(self):
        with mock.patch.object(client, "setup_helper_problem_tr", return_value=""), \
                mock.patch.object(client.subprocess, "run", return_value=_completed(126)):
            with self.assertRaisesRegex(client.AuthorizationDeclined, "değişiklik yapılmadı"):
                client.run_setup_helper("access-uninstall")

    def test_setup_tool_refuses_to_run_the_user_writable_script(self):
        import setup_signed_helpers as tool
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "apply-signed-helpers.sh"
            script.write_text("echo sentetik\n")
            err = io.StringIO()
            with mock.patch.object(client, "SETUP_HELPER", Path(tmp) / "yok"), mock.patch.object(client.subprocess, "run") as run, \
                    mock.patch("sys.stderr", err):
                self.assertEqual(tool.apply_stage(Path(tmp)), 1)
            run.assert_not_called()
        self.assertIn("sha256sum -c", err.getvalue())
        self.assertIn("kurulu değil", err.getvalue())


class SetupHelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.artifact = build(Path(cls.tmp.name) / "setup-helper")
        sys.path.insert(0, str(cls.artifact))
        cls.addClassCleanup(sys.path.remove, str(cls.artifact))
        cls.mod = importlib.import_module("yaver_setup_helper.privileged_setup")

    def test_zipapp_protocol_and_refusal_without_root(self):
        def go(*args):
            return subprocess.run([sys.executable, "-I", str(self.artifact), *args], capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL, timeout=30)
        self.assertEqual(go("--check").stdout.strip(), "Yaver setup helper protocol 1")
        for args in ((), ("helpers-update",), ("sh",), ("helpers-update", "x")):
            self.assertEqual(go(*args).returncode, 1, args)

    def _stage(self):
        stage = Path(tempfile.mkdtemp(dir=self.tmp.name))
        for name in ("yaver-linux-helpers-0.5.0-1-any.pkg.tar.zst", "yaver-local.db.tar.gz", "yaver-local.files.tar.gz"):
            (stage / name).write_text("sentetik")
            (stage / f"{name}.sig").write_text("imza")
        self._database(stage, "yaver-linux-helpers-0.5.0-1")
        (stage / "apply-signed-helpers.sh").write_text("echo hayir")
        return stage, Path(tempfile.mkdtemp(dir=self.tmp.name))

    @staticmethod
    def _database(stage, *packages):
        for kind in ("db", "files"):
            with tarfile.open(stage / f"yaver-local.{kind}.tar.gz", "w:gz") as tar:
                for package in packages:
                    for name in (package, f"{package}/desc"):
                        entry = tarfile.TarInfo(name)
                        entry.type = tarfile.REGTYPE if name.endswith("desc") else tarfile.DIRTYPE
                        tar.addfile(entry, io.BytesIO(b""))

    OWNER, OTHER = "A" * 40, "B" * 40
    offered, package = "0.5.0-1", "yaver-linux-helpers"

    def _refused(self, stage, words):
        repo = Path(tempfile.mkdtemp(dir=self.tmp.name))
        with mock.patch.object(self.mod, "check_helper_repository"), self.assertRaisesRegex(Exception, words):
            self.mod.import_helpers(str(stage), os.getuid(), repo_dir=repo, run=self._gpg(lambda _f: self.OWNER))
        self.assertEqual(list(repo.iterdir()), [])

    def test_an_old_list_of_the_store_does_not_come_back_with_a_new_package(self):
        for packages in (("yaver-linux-helpers-0.3.0-1",), ("yaver-linux-helpers-0.5.0-1", "yaver-linux-helpers-0.3.0-1"),
                         ("yaver-linux-helpers-0.5.0-1", "baska-paket-1-1"), ()):
            stage, _ = self._stage()
            self._database(stage, *packages)
            self._refused(stage, "listesi")
        stage, _ = self._stage()
        (stage / "yaver-local.db.tar.gz").write_text("bozuk")
        self._refused(stage, "listesi")

    def test_another_signed_package_under_this_name_is_refused(self):
        stage, _ = self._stage()
        self.package = "baska-paket"
        self._refused(stage, "baska-paket")

    def test_a_flood_of_files_is_refused_before_it_is_copied(self):
        stage, _ = self._stage()
        for n in range(20):
            (stage / f"yaver-linux-helpers-0.5.{n}-1-any.pkg.tar.zst").write_text("x")
        target = Path(tempfile.mkdtemp(dir=self.tmp.name))
        with self.assertRaisesRegex(Exception, "çok fazla"):
            self.mod.collect_stage(str(stage), os.getuid(), target)
        self.assertEqual(list(target.iterdir()), [])

    def test_an_older_package_is_not_even_published(self):
        stage, repo = self._stage()
        self.offered = "0.3.0-1"
        with mock.patch.object(self.mod, "check_helper_repository"), self.assertRaisesRegex(Exception, "yeni değil"):
            self.mod.import_helpers(str(stage), os.getuid(), repo_dir=repo, run=self._gpg(lambda _f: self.OWNER))
        self.assertEqual(list(repo.iterdir()), [])

    def _gpg(self, keys, seen=None):
        """pacman-key accepts everything; gpg names the key of each file ("" = no good signature)."""
        def run(argv, **_):
            if seen is not None:
                seen.append(argv)
            if argv[:2] == ["/usr/bin/pacman", "-Q"]:
                return _completed(0, "yaver-linux-helpers 0.4.0-1")
            if argv[:2] == ["/usr/bin/pacman", "-Qp"]:
                return _completed(0, f"{self.package} {self.offered}")
            if argv[0] == "/usr/bin/vercmp":
                return _completed(0, "1" if argv[1] > argv[2] else "-1")
            if argv[0] != "/usr/bin/gpg":
                return _completed()
            key = keys(Path(argv[-1]))
            return _completed(0 if key else 1, f"[GNUPG:] GOODSIG X\n[GNUPG:] VALIDSIG {'C' * 40} 2026-12-22 0 0 4 0 22 8 00 {key}\n" if key else "")
        return run

    def test_import_publishes_only_verified_repo_files(self):
        stage, repo = self._stage()
        checked = []
        with mock.patch.object(self.mod, "check_helper_repository"):
            self.mod.import_helpers(str(stage), os.getuid(), repo_dir=repo,
                                    run=self._gpg(lambda _f: self.OWNER, checked))
        checked = [a for a in checked if a[0] == "/usr/bin/pacman-key"]
        self.assertEqual(len(checked), 3)
        self.assertTrue(all(a[:2] == ["/usr/bin/pacman-key", "--verify"] and str(stage) not in a[2] for a in checked))
        self.assertFalse((repo / "apply-signed-helpers.sh").exists())
        self.assertEqual(os.readlink(repo / "yaver-local.db"), "yaver-local.db.tar.gz")
        self.assertFalse([p for p in repo.iterdir() if p.name.startswith(".import-")])

    def test_import_with_a_bad_signature_changes_nothing(self):
        stage, repo = self._stage()
        run = self._gpg(lambda _f: self.OWNER)
        with mock.patch.object(self.mod, "check_helper_repository"), self.assertRaisesRegex(Exception, "İmza"):
            self.mod.import_helpers(str(stage), os.getuid(), repo_dir=repo,
                                    run=lambda argv, **_k: run(argv) if argv[0] == "/usr/bin/gpg" else _completed(1))
        self.assertEqual(list(repo.iterdir()), [])

    def test_a_trusted_key_that_is_not_the_owner_s_changes_nothing(self):
        for keys in (lambda f: self.OTHER if ".pkg.tar." in f.name else self.OWNER,   # another packager pacman trusts
                     lambda f: self.OWNER if f.parent == repo else self.OTHER,        # the whole stage by another key
                     lambda f: "" if f.parent == repo else self.OWNER,               # nothing published to compare with
                     lambda f: "" if f.name.startswith("yaver-local.files") else self.OWNER):
            stage, repo = self._stage()
            with mock.patch.object(self.mod, "check_helper_repository"), self.assertRaisesRegex(Exception, "imza"):
                self.mod.import_helpers(str(stage), os.getuid(), repo_dir=repo, run=self._gpg(keys))
            self.assertEqual(list(repo.iterdir()), [])

    def test_two_signatures_in_one_file_name_no_owner(self):
        two = "".join(f"[GNUPG:] VALIDSIG {k} d 0 0 4 0 22 8 00 {k}\n" for k in (self.OWNER, self.OTHER))
        self.assertEqual(self.mod.signed_by(Path("a.sig"), Path("a"), run=lambda *_a, **_k: _completed(0, two)), "")

    def test_each_operation_has_its_own_question(self):
        import xml.etree.ElementTree as ET
        actions = ET.parse(ROOT / "packaging/org.yaverlinux.kurulum.policy").getroot().findall("action")
        asked = {}
        for a in actions:
            notes = {n.get("key").rsplit(".", 1)[-1]: n.text for n in a.findall("annotate")}
            self.assertEqual(notes["path"], "/usr/lib/yaver-linux/setup-helper")
            self.assertEqual([d.text for d in a.find("defaults")], ["no", "no", "auth_admin"])
            asked[notes["argv1"]] = a.findall("message")[1].text
        self.assertEqual(set(asked), set(self.mod.OPERATIONS))
        self.assertEqual(len(set(asked.values())), 4)

    def test_import_refuses_links_and_foreign_directories(self):
        stage, repo = self._stage()
        secret = Path(self.tmp.name) / "gizli-sentetik"
        secret.write_text("x")
        (stage / "yaver-local.files.tar.gz").unlink()
        (stage / "yaver-local.files.tar.gz").symlink_to(secret)
        with self.assertRaises(OSError):
            self.mod.collect_stage(str(stage), os.getuid(), repo)
        with self.assertRaises(self.mod.SetupError):
            self.mod.collect_stage(str(stage), os.getuid() + 1, repo)

    def test_update_argv_is_constant_and_signature_level_is_enforced(self):
        calls = self.update("0.4.0-1", "0.5.0-1", "1")
        self.assertTrue(all(FIXED.fullmatch(a[0]) for a in calls), calls)
        self.assertEqual([a[-1] for a in calls if a[1] == "-S"], ["yaver-local/yaver-linux-helpers"])

    def update(self, installed, offered, order):
        import types
        calls = []
        said = {"-Q": f"yaver-linux-helpers {installed}\n", "-Sp": offered + "\n", offered: order + "\n"}

        def run(argv, **_):
            calls.append(argv)
            return types.SimpleNamespace(returncode=0, stdout=said.get(argv[1], ""), stderr="")
        with mock.patch.object(self.mod, "check_helper_repository") as chk, mock.patch.object(self.mod, "_snapshot", return_value=""):
            try:
                self.mod.update_helpers(run=run)
            finally:
                chk.assert_called_once()
                self.calls = calls
        return calls

    def test_an_older_signed_package_is_not_put_back(self):
        for offered, order in (("0.3.0-1", "-1"), ("", ""), ("0.3.0-1", "")):
            with self.assertRaises(self.mod.SetupError):
                self.update("0.4.0-1", offered, order)
            self.assertFalse([a for a in self.calls if a[1] == "-S"])

    def test_a_watch_list_that_does_not_work_leaves_the_monitor_as_it_was(self):
        access, uid = self.mod.access, os.getuid()
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "ayar.json"
            config.write_text("onceki")
            with mock.patch.multiple(access, CONFIG=config, UNIT=Path(folder) / "birim", MONITOR=Path("/bin/true")), \
                    mock.patch.object(access.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="Yaver guardian access monitor protocol 1")), \
                    mock.patch.object(access.os, "chown"), mock.patch.object(access, "_systemctl", return_value=True):
                with self.assertRaises(SystemExit):
                    access.install({"owner_uid": uid, "targets": []}, uid)
                self.assertEqual(config.read_text(), "onceki")
                good = {"owner_uid": uid, "targets": [{"path": str(Path.home() / ".ssh"), "category": "ssh_keys"}]}
                with mock.patch.object(access, "_stays_up", return_value=False), self.assertRaises(SystemExit):
                    access.install(good, uid)
                self.assertEqual(config.read_text(), "onceki")
                with mock.patch.object(access, "_stays_up", return_value=True):
                    self.assertIn("Kuruldu", access.install(good, uid))
                self.assertIn(".ssh", config.read_text())

    def test_package_ships_helper_and_policy(self):
        pkgbuild = (ROOT / "packaging/PKGBUILD").read_text(encoding="utf-8")
        self.assertIn("build_setup_helper.py", pkgbuild)
        self.assertIn("org.yaverlinux.kurulum.policy", pkgbuild)
        policy = (ROOT / "packaging/org.yaverlinux.kurulum.policy").read_text(encoding="utf-8")
        self.assertIn("/usr/lib/yaver-linux/setup-helper", policy)
        self.assertIn("<allow_active>auth_admin</allow_active>", policy)


if __name__ == "__main__":
    unittest.main()
