"""Kurulum ve bağımlılıklar: tek depolu yardımcı güncellemesi, özetli eklenti kurulumu, sihirbazın çıkmazları,
türev dağıtımlar ve kurulumun son sözü. Hiçbir sınama gerçek paket kurmaz ya da gerçek kullanıcı klasörüne yazmaz."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication

import test_first_setup_jan02 as first
import test_install_scripts_dec21 as scripts
from yaver_linux import install_check, setup_wizard as W, system_info, system_packages as sp
from yaver_linux.actions import privileged_setup as root_helper
from yaver_linux.preferences import Preferences

ROOT = Path(__file__).resolve().parents[1]


class HelperUpdateTests(unittest.TestCase):
    """Yalnız sahte çalıştırıcı: gerçek pacman bu sınamada hiç çalışmaz."""

    def update(self, settings=None, install=0):
        calls, confs = [], set()
        said = {"DBPath": "/var/lib/pacman/", "GPGDir": "/etc/pacman.d/gnupg/", "Architecture": "x86_64\nx86_64_v3", **(settings or {})}

        def run(argv, **_):
            calls.append(argv)
            if "--config" in argv:
                path = Path(argv[argv.index("--config") + 1])
                self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
                confs.add(path.read_text())
            out = {"-Q": "yaver-linux-helpers 0.4.0-1", "-Sp": "0.5.0-1", "0.5.0-1": "1"}.get(argv[1], "")
            if argv[0].endswith("pacman-conf"):
                out = said.get(argv[1], "")
            return types.SimpleNamespace(returncode=install if argv[1] == "-S" else 0, stdout=out, stderr="olmadı" if install else "")
        try:
            with mock.patch.object(root_helper, "check_helper_repository"), mock.patch.object(root_helper, "_snapshot", return_value=""):
                root_helper.update_helpers(run=run)
        finally:
            self.calls, self.confs = calls, confs

    def test_only_the_signed_yaver_repository_is_refreshed_and_used(self):
        self.update()
        work = [a for a in self.calls if a[0] == "/usr/bin/pacman" and a[1].startswith("-S")]
        self.assertEqual([a[1] for a in work], ["-Sy", "-Sp", "-S"])
        self.assertTrue(all("--config" in a for a in work))
        (conf,) = self.confs
        self.assertEqual([ln for ln in conf.splitlines() if ln.startswith("[")], ["[options]", "[yaver-local]"])
        self.assertEqual([ln for ln in conf.splitlines() if "SigLevel" in ln], ["SigLevel = Required TrustedOnly"] * 2)
        self.assertEqual([ln for ln in conf.splitlines() if "Server" in ln or "Include" in ln], ["Server = file:///var/lib/yaver-repo"])
        for line in ("DBPath = /var/lib/pacman/", "GPGDir = /etc/pacman.d/gnupg/", "Architecture = x86_64", "Architecture = x86_64_v3"):
            self.assertIn(line, conf.splitlines())  # kilit, veritabanı ve anahtarlık sisteminki

    def test_a_strange_setting_or_a_failed_install_stops_it(self):
        with self.assertRaises(root_helper.SetupError):
            self.update({"CacheDir": "/x;[core]"})
        self.assertFalse([a for a in self.calls if a[0] == "/usr/bin/pacman"])
        with self.assertRaisesRegex(root_helper.SetupError, "olmadı"):
            self.update(install=1)


class DerivativeTests(unittest.TestCase):
    RELEASES = (("linuxmint", "ubuntu debian", "apt"), ("pop", "ubuntu debian", "apt"), ("zorin", "ubuntu", "apt"), ("neon", "ubuntu", "apt"),
                ("ubuntu", "debian", "apt"), ("zorin", "", "apt"), ("endeavouros", "arch", "pacman"), ("manjaro", "", "pacman"),
                ("cachyos", "arch", "pacman"), ("nobara", "fedora", "dnf"), ("opensuse-leap", "suse opensuse", ""))

    def test_every_place_picks_the_same_package_manager(self):
        script = 'source "$1"; yaver_detect_platform; echo "$YAVER_OS_FAMILY"'
        families = {"apt": "debian", "pacman": "arch", "dnf": "fedora", "": "suse"}
        for name, like, manager in self.RELEASES:
            with self.subTest(name=name, like=like), tempfile.TemporaryDirectory() as tmp:
                release = {"ID": name, "ID_LIKE": like}
                self.assertEqual(sp.family_manager(release), manager)
                self.assertEqual(system_info.software_info(release, lambda cmd: f"/usr/bin/{cmd}")["packageManager"], manager or "Doğrulanamadı")
                (Path(tmp) / "os-release").write_text(f'ID={name}\nID_LIKE="{like}"\n')
                out = subprocess.run(["bash", "-c", script, "-", str(ROOT / "lib_yaver_paths.sh")], capture_output=True, text=True,
                                     env={**os.environ, "HOME": tmp, "YAVER_OS_RELEASE_FILE": f"{tmp}/os-release"}, check=True).stdout
                self.assertEqual(out.strip(), families[manager])


class LastWordTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    def test_minimal_and_single_part_installs_name_what_is_missing(self):
        iso = scripts._Isolated(self.home)
        for args in (("--minimal",), ("--bilesen", "ses")):
            out = iso.install(*args, YAVER_TEST_MISSING="Parola penceresi").stdout
            self.assertIn("şunlar eksik: Parola penceresi", out)
            self.assertNotIn("Kurulum tamamlandı!", out)
        # Sistemin Python'u yükselmiş gibi: ortam yeniden kurulur.
        lib = iso.venv / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}"
        lib.rename(lib.with_name("python3.1"))
        out = iso.install("--minimal")
        self.assertIn("bozuk sanal ortam", out.stdout, out.stderr)
        self.assertIn("Kurulum tamamlandı!", out.stdout)
        self.assertTrue((lib / "site-packages").is_dir())

    def test_installed_but_unusable_sandbox_is_missing(self):
        for works in (True, False):
            with mock.patch.object(sp, "missing", return_value=["pdf", "admin"]), mock.patch.object(sp, "sandbox_works", return_value=works), \
                    mock.patch("builtins.print") as said:
                sp.main(["eksik", "minimal"])
            self.assertEqual(said.call_args.args[0], "Parola penceresi" + ("" if works else ", Yalıtım araçları (kurulu, ama bu sistemde çalışmıyor)"))

    def test_missing_models_and_libraries_are_named(self):
        (self.home / ".models").mkdir()
        self.assertEqual(install_check.missing_files(["voice", "web"], self.home, full=False), ["Türkçe Piper sesi", "Whisper konuşma tanıma modeli"])
        with mock.patch.object(install_check.platform, "machine", return_value="x86_64"), mock.patch.dict(os.environ, PLAYWRIGHT_BROWSERS_PATH=""):
            self.assertEqual(install_check.missing_files(["browser"], self.home, full=True), ["Chromium", "Masaüstü kontrol motoru"])
        with mock.patch.object(install_check.importlib, "import_module", side_effect=ImportError("libEGL.so.1: cannot open shared object file")):
            self.assertEqual(install_check._problem("Pencere", ("x",)), "Pencere (x: libEGL.so.1)")


class WizardTests(unittest.TestCase):
    def setUp(self):
        self.qt = QCoreApplication.instance() or QCoreApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    def wizard(self, fresh=False, **more):
        return W.SetupWizardBridge(Preferences(self.home), fresh_profile=fresh, **{"isolated_profile": True, "models_dir": self.home / "models", **more})

    def state(self, **fields):
        (self.home / "setup-wizard-state.json").write_text(json.dumps({"version": 4, "status": "in_progress", "currentStep": 3, **fields}))

    def history(self):
        import sqlite3
        db = sqlite3.connect(self.home / "memory.sqlite3")
        db.execute("CREATE TABLE messages(id)")
        db.execute("INSERT INTO messages VALUES(1)")
        db.commit()
        db.close()

    def test_someone_who_paused_an_older_wizard_is_not_locked_in(self):
        self.state(completedSteps=[0, 1, 2])  # 0.4.1: "reopened" yoktu
        wiz = self.wizard()
        self.assertTrue(wiz.property("needed"))
        self.assertFalse(wiz.property("firstSetup"))
        wiz.pauseForLater()
        self.assertFalse(wiz.property("needed"))
        self.state(completedSteps=[], reopened=False)  # yeni kurulum yarıda: kısa kurulum sürer
        self.assertTrue(self.wizard().property("firstSetup"))
        self.history()
        self.assertFalse(self.wizard().property("firstSetup"))

    def test_skipping_closes_the_wizard_without_calling_it_completed(self):
        first_time = self.wizard(fresh=True)
        first_time.skip()
        self.assertTrue(first_time.property("firstSetup"))  # ilk kurulumda atlama yok
        first_time.finish()
        first_time.reopen()
        first_time.skip()
        for wiz in (first_time, self.wizard()):
            self.assertFalse(wiz.property("needed"))
            self.assertEqual(json.loads((self.home / "setup-wizard-state.json").read_text())["status"], "skipped")
            self.assertFalse(Preferences(self.home).values["setupCompleted"])
        wiz.reopen()
        self.assertTrue(wiz.property("needed"))
        qml = (ROOT / "src/yaver_linux/ui/SetupWizard.qml").read_text()
        self.assertNotIn("finish()", qml[qml.index('"wizardSkip"'):qml.index('"wizardPause"')])

    def missing(self, needs, manager="apt", can=True):
        for patch in (mock.patch.object(sp, "missing", return_value=needs), mock.patch.object(sp, "manager", return_value=manager),
                      mock.patch.object(sp, "can_install", return_value=can)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_part_that_will_not_install_is_explained(self):
        self.missing(["keys", "sandbox"])
        wiz = self.wizard(fresh=True)
        with mock.patch.object(wiz, "_start_install_thread"), mock.patch.object(wiz, "_build_catalog", return_value=[]):
            self.assertEqual(wiz.property("setupHelp"), "")  # önce "Kur" denenir
            wiz.installSetupParts()
            self.assertFalse(wiz.property("setupPartsReady"))  # anahtarlık olmadan sonraki adımlar bitmez
            self.assertIn("libsecret-tools, bubblewrap, xdg-dbus-proxy", wiz.property("setupHelp"))
            self.assertEqual(wiz.property("setupCommand"), "sudo apt install libsecret-tools bubblewrap xdg-dbus-proxy")
            sp.missing.return_value = ["sandbox"]
            self.assertTrue(wiz.property("setupPartsReady"))
            self.assertIn("bubblewrap", wiz.property("setupHelp"))

    def test_an_unknown_distribution_names_the_programs(self):
        self.missing(["keys", "sandbox"], manager="", can=False)
        wiz = self.wizard(fresh=True)
        self.assertFalse(wiz.property("setupPartsReady"))
        self.assertEqual(wiz.property("setupCommand"), "")
        self.assertIn("Eksik programlar: secret-tool, bwrap, xdg-dbus-proxy", wiz.property("setupHelp"))

    def screen(self, extra_wiz, body):
        code = first.CODE[:first.CODE.index("fits = []; log = []")] + body
        code = code.replace('property string setupCommand: "";', f'property string setupCommand: ""; {extra_wiz}')
        run = subprocess.run([sys.executable, "-c", code, str(ROOT), "-", "480", "560"], capture_output=True, text=True, timeout=90,
                             env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software", "PYTHONPATH": str(ROOT / "src")})
        line = next((x for x in run.stdout.splitlines() if x.startswith("SONUC")), "")
        self.assertTrue(line, run.stderr[-2000:])
        return json.loads(line.removeprefix("SONUC"))

    def test_last_screen_does_not_say_ready_when_a_check_failed(self):
        for status, title in (("fail", "Yaver açılabilir, ama eksik var"), ("pass", "Yaver hazır")):
            got = self.screen(f'property var verificationItems: [{{status: "{status}", title: "Yalıtım"}}];', """
w.setProperty("setupParts", []); setup.setProperty("step", 3); spin(80)
print("SONUC" + json.dumps({"title": find("firstSetupTitle").property("text"), "said": said}), flush=True); os._exit(0)
""")
            self.assertEqual(got, {"title": title, "said": []})

    def test_first_screen_offers_a_recheck_when_nothing_can_be_installed(self):
        got = self.screen('property string setupHelp: "Eksik programlar: secret-tool";', """
w.setProperty("setupParts", [{"name": "Temel program", "state": "manual", "missing": ["Anahtar"]}]); w.changed.emit(); spin(80)
print("SONUC" + json.dumps({"button": button(), "help": find("firstSetupHelp").property("text"), "command": find("firstSetupCommand").isVisible(),
    "recheck": find("firstSetupRecheck").isVisible(), "said": said}), flush=True); os._exit(0)
""")
        self.assertEqual(got, {"button": ["Yeniden denetle", True], "help": "Eksik programlar: secret-tool", "command": False, "recheck": True, "said": []})

    def test_the_ai_is_not_an_installation_part_and_a_free_key_counts(self):
        self.assertNotIn("chat", [cid for _, ids, _ in W.SETUP_PARTS for cid in ids])
        with mock.patch.object(W.cli_setup, "state", return_value={"usable": False}):
            for values, ok in (({}, False), ({"openrouterFreeConfigured": True}, True)):
                row = next(r for r in W.component_catalog(values, profile_dir=self.home, models_dir=self.home) if r["id"] == "chat")
                self.assertEqual(row["ok"], ok)

    def test_a_minimal_installation_names_its_missing_parts(self):
        self.missing(["keys", "pdf"])
        wiz = self.wizard(fresh=True)
        self.assertEqual(wiz.property("missingParts"), ["Güvenli anahtar deposu aracı", "PDF metni okuma"])
        wiz.setInstallProfile("minimal")
        self.assertEqual(wiz.property("missingParts"), ["Güvenli anahtar deposu aracı"])

    def pip_extra(self, problem="", picked="1"):
        """pip ve denetim sahtedir; kilit dosyasını okuyan araç gerçektir."""
        wiz = self.wizard(isolated_profile=False, project_root=ROOT)
        seen, real = {}, subprocess.run
        proc = mock.Mock(returncode=0, **{"poll.return_value": 0, "communicate.return_value": ("", "")})

        def popen(cmd, **_):
            seen["cmd"], seen["lines"] = cmd, Path(cmd[-1]).read_text() if "-r" in cmd else ""
            return proc

        def run(cmd, **more):
            if "yaver_linux.install_check" in cmd:
                return subprocess.CompletedProcess(cmd, 0, problem + "\n", "")
            done = real([sys.executable, "-c", "import importlib.metadata as m, runpy, sys\n"
                         "def none(_): raise m.PackageNotFoundError\nm.distribution = none\nsys.argv = sys.argv[1:]\nrunpy.run_path(sys.argv[0], run_name='__main__')",
                         *cmd[1:]], **more)
            return done
        fake = types.SimpleNamespace(Popen=popen, run=run, PIPE=subprocess.PIPE)
        with mock.patch.object(W, "subprocess", fake), mock.patch.object(W.sys, "base_prefix", "/usr-baska"), \
                mock.patch.dict(os.environ, XDG_STATE_HOME=str(self.home / "durum")):
            return wiz._install_pip_extra("web", "web", lambda *_: None), seen

    def test_an_added_feature_comes_from_the_hash_lock_and_is_recorded(self):
        record = self.home / "durum/yaver-linux/installed-extras"
        record.parent.mkdir(parents=True)
        record.write_text("voice\n")
        (ok, said), seen = self.pip_extra("Web sayfası okuma (trafilatura: ImportError)")
        self.assertFalse(ok)
        self.assertIn("çalışmıyor", said)
        self.assertEqual(record.read_text(), "voice\n")
        (ok, said), seen = self.pip_extra()
        self.assertTrue(ok, said)
        for flag in ("--require-hashes", "--no-deps", ":all:"):
            self.assertIn(flag, seen["cmd"])
        self.assertNotIn("-e", seen["cmd"])
        self.assertRegex(seen["lines"], r"trafilatura==[^\n]+\n(?:.*\n)*?\s+--hash=sha256:[0-9a-f]{64}")
        self.assertFalse(Path(seen["cmd"][-1]).exists())
        self.assertEqual(record.read_text(), "voice,web\n")


if __name__ == "__main__":
    unittest.main()
