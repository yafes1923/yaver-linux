"""Every wizard title opens its own page (the search page was nested in the one before it and the last page was empty),
and the installer and the wizard share one table of system packages."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from test_install_scripts_dec21 import _Isolated
from test_lab_command_palette_dec23 import CODE as PALETTE, ROOT
from yaver_linux import install_check, setup_info, system_packages as sp

CODE = PALETTE[:PALETTE.index("def press(")].replace("fresh_profile=False", "fresh_profile=True") + r'''
import json
from PySide6.QtCore import QMetaObject, Q_ARG
from PySide6.QtQuick import QQuickItem
wizard.reopen()  # the full wizard is the one opened from Settings
spin(1)
wiz = next(o for o in window.findChildren(QObject) if o.metaObject().indexOfMethod("goToStep(QVariant)") >= 0)
def texts(item):
    if not item.isVisible(): return
    value = item.property("text")
    if isinstance(value, str): yield value
    for child in item.childItems(): yield from texts(child)
pages = []
for step in range(len(wizard.stepTitles)):
    QMetaObject.invokeMethod(wiz, "goToStep", Q_ARG("QVariant", step)); spin(.4)
    pages.append(" | ".join(texts(wiz.property("contentItem"))))
print("SAYFALAR" + json.dumps(pages), flush=True); backend.close(); os._exit(0)
'''


class WizardPageTests(unittest.TestCase):
    def test_each_title_opens_its_own_page(self):
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software", "PYTHONPATH": str(ROOT / "src"),
               "YAVER_NO_DESKTOP_SIDE_EFFECTS": "1"}
        with tempfile.TemporaryDirectory() as home:
            run = subprocess.run([sys.executable, "-c", CODE, home], env=env, capture_output=True, text=True, timeout=100)
        line = next((x for x in run.stdout.splitlines() if x.startswith("SAYFALAR")), "")
        self.assertTrue(line, run.stderr[-2000:])
        pages = json.loads(line.removeprefix("SAYFALAR"))
        for page, heading in zip(pages, ("Kurulumu Başlat", "Bileşenler ve güvenli kurulum", "Yapay zekâ sağlayıcısını seçin", "Hesabı bağlayın",
                                         "Arama anahtarı", "Sesli iletişim", "Ekran paylaşımı ve bilgisayar kontrolü", "Muhafız güvenlik tercihleri",
                                         "Yerel çalışma doğrulaması"), strict=True):
            self.assertIn(heading, page)
        self.assertEqual(sum("Hitap tercihi" in page for page in pages), 1)  # asked once
        self.assertNotIn("SetupWizard.qml", run.stderr, run.stderr[-2000:])


class SystemPackageTests(unittest.TestCase):
    def test_every_required_part_has_a_name_everywhere_and_a_check(self):
        for need in sp.REQUIRED:
            self.assertIn(sp.present(need), (True, False))
            for manager in ("pacman", "apt", "dnf"):
                self.assertTrue(sp.packages(need, manager), need)

    def test_runs_before_yavers_own_packages_exist(self):
        run = subprocess.run(["/usr/bin/python3", "-S", "-m", "yaver_linux.system_packages", "durum"], capture_output=True, text=True,
                             env={**os.environ, "PYTHONPATH": str(ROOT / "src")}, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertGreaterEqual(len(run.stdout.splitlines()), len(sp.REQUIRED) - 1)

    def test_the_manager_follows_derivatives(self):
        for release, name in (({"ID": "linuxmint", "ID_LIKE": "ubuntu"}, "apt"), ({"ID": "garuda", "ID_LIKE": "arch"}, "pacman"),
                              ({"ID": "opensuse-tumbleweed", "ID_LIKE": "suse"}, "")):
            with mock.patch("platform.freedesktop_os_release", return_value=release), mock.patch("os.access", return_value=True):
                self.assertEqual(sp.manager(), name)

    def test_all_missing_parts_are_one_password_and_a_part_that_stays_away_is_named(self):
        calls, there = [], {"clipboard"}

        def run(argv, **_):
            calls.append(argv)
            return mock.Mock(stdout=iter(["Setting up\n"]), wait=lambda: 0)
        with mock.patch.object(sp, "manager", return_value="apt"), mock.patch.object(sp, "can_install", return_value=True), mock.patch.object(sp, "_as_root", side_effect=lambda c, _t: [sp.PKEXEC, *c]), \
                mock.patch.object(sp, "present", side_effect=lambda need: need in there):
            ok, said = sp.install_all(["clipboard", "pdf"], lambda *_: None, run=run)
            self.assertFalse(ok)
            self.assertIn("PDF metni okuma", said)
            self.assertNotIn("Pano", said)
        self.assertEqual(calls, [["/usr/bin/pkexec", "/usr/bin/apt-get", "install", "-y", "--", "wl-clipboard", "poppler-utils"]])

    def test_a_feature_that_does_not_load_is_named(self):
        with mock.patch.dict(install_check.FEATURES, {"ses": ("Ses", ("yok_boyle_modul",)), "iyi": ("İyi", ("json",))}):
            self.assertEqual(install_check.broken(["ses", "iyi"]), ["Ses (yok_boyle_modul: ModuleNotFoundError)"])


class InstallerLastWordTests(unittest.TestCase):
    def test_done_is_not_said_while_something_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            iso = _Isolated(Path(tmp))
            out = iso.install("--normal", YAVER_TEST_MISSING="Pano").stdout
            self.assertIn("şunlar eksik: Pano", out)
            self.assertNotIn("Kurulum tamamlandı!", out)
            self.assertIn("Kurulum tamamlandı!", iso.install("--normal").stdout)

    def test_search_without_a_key_is_not_called_general_search(self):
        self.assertIn("Genel web araması değildir", setup_info.SEARCH_GUIDES[0]["purpose"])


if __name__ == "__main__":
    unittest.main()
