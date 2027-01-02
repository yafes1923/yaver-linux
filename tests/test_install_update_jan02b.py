"""Kurulum, bağımlılık ve güncelleme: paketlerle birlikte geri dönüş, tek depolu yardımcı güncellemesi, özetli eklenti kurulumu,
türev dağıtımlar ve kurulumun son sözü. Hiçbir sınama gerçek paket kurmaz ya da gerçek kullanıcı klasörüne yazmaz."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest import mock
import venv

import test_update_recovery_dec29 as recovery
from yaver_linux import app_updates as au

ROOT = Path(__file__).resolve().parents[1]
DIGEST = "--hash=sha256:" + "a" * 64
MAIN = ('from yaver_linux import __version__\nfrom yaver_linux.parca import SURUM\nimport paket\n'
        'assert paket.SURUM == SURUM == __version__, paket.SURUM\nprint("acildi", __version__)\n')
# pip gibi: eskisini siler, yenisini yazar.
KUR = '''cd .venv/lib/python3*/site-packages && rm -r paket && {between} mkdir paket && echo 'SURUM = "0.2.0"' > paket/__init__.py && touch yeni.py
mkdir -p "$XDG_STATE_HOME/yaver-linux/kilit" && echo yeni > "$XDG_STATE_HOME/yaver-linux/install-fingerprint"
'''


class Fixture(recovery.UpdateRecoveryTests):
    """Kurulumu kullanılır, sınamaları yinelenmez."""


for _name in [n for n in dir(Fixture) if n.startswith("test_")]:
    setattr(Fixture, _name, None)


class PackageRollbackTests(Fixture):
    between = ""

    def setUp(self):
        super().setUp()
        self.records = self.base / "durum/yaver-linux"
        os.environ.update(XDG_STATE_HOME=str(self.base / "durum"), HOME=str(self.base / "ev"))

    def tree(self, root, version):
        super().tree(root, version)
        (root / "src/yaver_linux/__main__.py").write_text(MAIN)
        lock = root / "packaging/kilit/cekirdek.txt"
        lock.parent.mkdir(parents=True)
        lock.write_text(f"paket=={version} \\\n    {DIGEST}\n")
        if version == "0.2.0":
            (root / "kur.sh").write_text(KUR.format(between=self.between))
        return root

    def prepare(self):
        info, mgr = super().prepare()
        venv.create(self.app / ".venv", symlinks=True)
        self.site = au._site_packages(self.app / ".venv")
        (self.site / "paket").mkdir()
        (self.site / "paket/__init__.py").write_text('SURUM = "0.1.0"\n')
        mgr.run_kur_sh = True
        return info, mgr

    def launch_env(self):
        return dict(os.environ, YAVER_VENV=str(self.app / ".venv"), PYTHONDONTWRITEBYTECODE="1")

    def keep(self, version):
        shutil.copytree(self.app, self.base / f"asil-{version}", symlinks=True)

    def put(self, version):
        shutil.rmtree(self.app)
        shutil.copytree(self.base / f"asil-{version}", self.app, symlinks=True)

    def test_rollback_brings_the_old_packages_back(self):
        info, mgr = self.prepare()
        self.assertTrue(mgr.install_update(info).ok)
        self.assertEqual(self.launch().stdout.strip(), "acildi 0.2.0")
        result = mgr.rollback_last_update()
        self.assertTrue(result.ok, result.error)
        self.assertNotIn("geri-al", result.message_tr)
        opened = self.launch()
        self.assertEqual(opened.stdout.strip(), "acildi 0.1.0", opened.stderr)
        self.assertFalse((self.site / "yeni.py").exists())
        self.assertFalse((self.records / "install-fingerprint").exists())  # kur.sh "paketler güncel" diyemez
        self.assertIn("paket==0.1.0", (self.records / "kilit/cekirdek.txt").read_text())
        self._assert_user_data_intact()

    def test_app_and_packages_agree_after_dying_at_any_step_of_an_update(self):
        info, mgr = self.prepare()
        self.keep("0.1.0")
        shutil.copytree(self.base / "rel-0.2.0", self.base / "asil-0.2.0")

        def reset():
            self.put("0.1.0")
            shutil.rmtree(self.base / "state/app-update-backups", ignore_errors=True)  # aynı saniyede aynı ad

        self.assertGreater(self.check_every_step(lambda: mgr.install_update(info), reset, {"0.1.0", "0.2.0"}), 20)
        self.assertIn("0.2.0", self.launch().stdout)

    def test_app_and_packages_agree_after_dying_at_any_step_of_a_rollback(self):
        info, mgr = self.prepare()
        self.keep("0.1.0")
        self.assertTrue(mgr.install_update(info).ok)
        self.keep("0.2.0")
        self.assertGreater(self.check_every_step(mgr.rollback_last_update, lambda: self.put("0.2.0"), {"0.1.0"}), 20)

    def test_killed_or_failed_while_packages_change(self):
        for between, alive in (("kill -9 $PPID; exit 1;", False), ("exit 3;", True)):
            with self.subTest(between=between):
                self.between = between
                shutil.rmtree(self.base / "rel-0.2.0", ignore_errors=True)
                shutil.rmtree(self.base / "state", ignore_errors=True)
                info, mgr = self.prepare()
                pid = os.fork()
                if pid == 0:
                    try:
                        mgr.install_update(info)
                    finally:
                        os._exit(0)
                self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0, alive)
                self.assertEqual((self.app / au.PENDING_MARKER).exists(), not alive)
                opened = self.launch()
                self.assertEqual(opened.stdout.strip(), "acildi 0.1.0", opened.stderr)

    def test_says_so_when_the_packages_cannot_come_back(self):
        info, mgr = self.prepare()
        self.assertTrue(mgr.install_update(info).ok)
        shutil.rmtree(self.app / ".venv" / au.PACKAGE_BACKUPS)  # ortam yeniden kurulmuş
        result = mgr.rollback_last_update()
        self.assertTrue(result.ok)
        self.assertIn(f"{self.app}/kur.sh --geri-al", result.message_tr)

    def test_only_the_last_package_backup_stays_and_it_shares_the_disk(self):
        info, mgr = self.prepare()
        old = self.app / ".venv" / au.PACKAGE_BACKUPS / "eski"
        old.mkdir(parents=True)
        before = (self.site / "paket/__init__.py").stat().st_ino
        result = mgr.install_update(info)
        kept = list(old.parent.iterdir())
        self.assertEqual([p.name for p in kept], [Path(result.backup_dir).name])
        self.assertEqual((kept[0] / self.site.parent.name / "paket/__init__.py").stat().st_ino, before)

    def test_kur_sh_updates_the_environment_yaver_runs_in(self):
        _, mgr = self.prepare()
        (self.app / "kur.sh").write_text('printf "%s " "$@" > "$XDG_STATE_HOME/../secenekler"\n')
        for env, said in ((self.app / ".venv", False), (self.base / "baska", True)):
            mgr.venv = env
            with mgr._exclusive() as fd:
                mgr._run_kur_sh(dict(os.environ, XDG_STATE_HOME=str(self.base / "state")), fd)
            self.assertEqual(f"--venv {env}" in (self.base / "secenekler").read_text(), said)


del Fixture


if __name__ == "__main__":
    unittest.main()
