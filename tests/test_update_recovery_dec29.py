"""Yarım kalan güncelleme, süreçler arası kilit, erteleme ve sürüm notları."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
from unittest import mock

import test_app_update_safety_dec21 as base
from yaver_linux import app_updates as au

ROOT = Path(__file__).resolve().parents[1]
MAIN = 'from yaver_linux import __version__\nfrom yaver_linux.parca import SURUM\nassert SURUM == __version__\nprint("acildi", __version__)\n'


Base = next(c for c in vars(base).values() if isinstance(c, type) and hasattr(c, "_release") and hasattr(c, "_mgr"))


class Fixture(Base):
    """Var olan sınamaların kurulumunu kullanır; sınamalarını yinelemez."""


for _name in [n for n in dir(Base) if n.startswith("test_")]:
    setattr(Fixture, _name, None)
del Base


class UpdateRecoveryTests(Fixture):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("PYTHONPYCACHEPREFIX", None)  # kullanıcıda derlenmiş dosyalar src ile birlikte değişir

    def tree(self, root: Path, version: str) -> Path:
        base._make_app_tree(root, version, extra_files={
            "src/yaver_linux/__main__.py": MAIN, "src/yaver_linux/parca.py": f'SURUM = "{version}"\n',
            "docs/a.md": version, "README.md": version, **({"assets/yeni.txt": "yeni"} if version == "0.2.0" else {})})
        for name in ("app_updates.py", "checked_fetch.py", "paths.py", "release_trust_root.py"):
            shutil.copy2(ROOT / "src/yaver_linux" / name, root / "src/yaver_linux" / name)
        shutil.copy2(ROOT / "yaver", root / "yaver")
        return root

    def prepare(self):
        shutil.rmtree(self.app)
        self.tree(self.app, "0.1.0")
        base._add_user_data(self.app)
        new = self.tree(self.base / "rel-0.2.0", "0.2.0")
        with base._Server(self.serve) as srv:
            bundle = self._release(srv.base, src_tree=new)
            info = self._mgr(srv.base).check_for_updates()
        archive = self.serve / Path(bundle["archive"]).name

        def download(url, dest, **kw):
            shutil.copyfile(archive, dest)
            return archive.stat().st_size

        return info, self._mgr("http://127.0.0.1:9", download_file_fn=download)

    def launch(self):
        return subprocess.run([str(self.app / "yaver")], env=self.launch_env(), capture_output=True, text=True, timeout=60)

    def launch_env(self):
        venv = self.base / "venv/bin"
        venv.mkdir(parents=True, exist_ok=True)
        if not (venv / "python").exists():
            (venv / "python").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
            (venv / "python").chmod(0o755)
        return dict(os.environ, YAVER_VENV=str(venv.parent), PYTHONDONTWRITEBYTECODE="1")

    def die_at(self, step: int, work) -> bool:
        """`work` süreci, dosya değiştiren `step`. çağrıda aniden ölür. Öldüyse True."""
        pid = os.fork()
        if pid == 0:
            try:
                left = [step]

                def wrap(real):
                    def call(*a, **k):
                        if (self.app / au.PENDING_MARKER).exists() or left[0] < step:
                            left[0] -= 1
                            if left[0] < 0:
                                os._exit(9)
                        return real(*a, **k)
                    return call

                for mod, name in ((os, "replace"), (os, "mkdir"), (os, "unlink"), (os, "rmdir"), (shutil, "copy2"),
                                  (shutil, "copyfile"), (os, "fsync")):
                    setattr(mod, name, wrap(getattr(mod, name)))
                work()
            finally:
                os._exit(0)
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 9

    def managed(self, root: Path):
        return {k: v for k, v in base._snapshot(root).items() if k.split("/")[0] in au.MANAGED_APP_ENTRIES}

    def check_every_step(self, work, reset, allowed):
        steps = died = 0
        while True:
            reset()
            if not self.die_at(steps, work):
                break
            died += 1
            result = self.launch()
            self.assertEqual(result.returncode, 0, f"adım {steps}: {result.stderr}")
            version = result.stdout.split()[-1]
            self.assertIn(version, allowed, steps)
            got, want = self.managed(self.app), self.managed(self.base / f"asil-{version}")
            for tree in (got, want):
                tree.pop("yaver")  # en son değişir; iki sürümün başlatıcısı da sağlam kodu açar
            self.assertEqual(got, want, f"adım {steps}: karışık dosya")
            self._assert_user_data_intact()
            self.assertFalse((self.app / au.PENDING_MARKER).exists())
            steps += 1
        return died

    def test_app_opens_whole_after_dying_at_any_step_of_an_update(self):
        info, mgr = self.prepare()
        shutil.copytree(self.app, self.base / "asil-0.1.0")
        shutil.copytree(self.base / "rel-0.2.0", self.base / "asil-0.2.0")

        def reset():
            shutil.rmtree(self.app)
            shutil.copytree(self.base / "asil-0.1.0", self.app)
            shutil.rmtree(self.base / "state/app-update-backups", ignore_errors=True)  # aynı saniyede aynı ad

        died = self.check_every_step(lambda: mgr.install_update(info), reset, {"0.1.0", "0.2.0"})
        self.assertGreater(died, 20)
        self.assertIn("0.2.0", self.launch().stdout)  # hiç ölmeyen son tur güncellemeyi bitirdi

    def test_app_opens_whole_after_dying_at_any_step_of_a_rollback(self):
        info, mgr = self.prepare()
        shutil.copytree(self.app, self.base / "asil-0.1.0")
        self.assertTrue(mgr.install_update(info).ok)
        shutil.copytree(self.app, self.base / "asil-0.2.0")

        def reset():
            shutil.rmtree(self.app)
            shutil.copytree(self.base / "asil-0.2.0", self.app)

        died = self.check_every_step(mgr.rollback_last_update, reset, {"0.1.0"})
        self.assertGreater(died, 15)

    def test_rollback_to_a_version_without_recovery_survives_any_death(self):
        """Yayımlanmış ilk sürüm kurtarmayı bilmez; kurtarma yedekteki o koda dayanamaz."""
        info, mgr = self.prepare()
        (self.app / "src/yaver_linux/app_updates.py").write_text("ESKI = True\n")
        (self.app / "yaver").write_text('#!/bin/sh\ncd "$(dirname "$0")"\nPYTHONPATH=src exec "$YAVER_VENV/bin/python" -m yaver_linux "$@"\n')
        shutil.copytree(self.app, self.base / "asil-0.1.0")
        self.assertTrue(mgr.install_update(info).ok)
        shutil.copytree(self.app, self.base / "asil-0.2.0")

        def reset():
            shutil.rmtree(self.app)
            shutil.copytree(self.base / "asil-0.2.0", self.app)

        self.assertGreater(self.check_every_step(mgr.rollback_last_update, reset, {"0.1.0"}), 15)
        self.assertIn("ESKI", (self.app / "src/yaver_linux/app_updates.py").read_text())

    def test_app_replaced_on_disk_while_running_is_not_taken_for_a_manual_repair(self):
        """Bellekte 0.1.0 dururken disk dışarıdan 0.2.0 olmuş; yarım geri dönüş yine kurtarılmalı."""
        info, mgr = self.prepare()
        shutil.copytree(self.app, self.base / "asil-0.1.0")
        self.assertTrue(mgr.install_update(info).ok)
        shutil.copytree(self.app, self.base / "asil-0.2.0")

        def reset():
            shutil.rmtree(self.app)
            shutil.copytree(self.base / "asil-0.2.0", self.app)
            mgr.current_version = "0.1.0"

        self.assertGreater(self.check_every_step(mgr.rollback_last_update, reset, {"0.1.0"}), 15)

    def test_labels_come_from_the_disk_not_from_memory(self):
        info, mgr = self.prepare()
        shutil.rmtree(self.app / "src")
        shutil.copytree(self.tree(self.base / "ara", "0.1.5") / "src", self.app / "src")
        result = mgr.install_update(info)
        self.assertEqual((result.ok, result.previous_version, mgr.last_backup_version()), (True, "0.1.5", "0.1.5"))

    def test_nothing_is_touched_when_the_marker_cannot_be_written(self):
        info, mgr = self.prepare()
        before = self.managed(self.app)
        for name in ("copyfile", "fsync"):
            shutil.rmtree(self.base / "state/app-update-backups", ignore_errors=True)
            with mock.patch.object(mgr, "_download_file", mgr._download_file), \
                    mock.patch.object(mgr, "_restore_from_backup", side_effect=AssertionError("dokunuldu")) as restore, \
                    mock.patch.object(mgr, "_sync_root" if name == "fsync" else "_write_pending", side_effect=OSError(28, "yer yok")):
                result = mgr.install_update(info)
            self.assertFalse(result.ok or result.rolled_back or restore.called)
            self.assertFalse((self.app / au.PENDING_MARKER).exists())
            self.assertEqual(self.managed(self.app), before)

    def test_half_done_app_refuses_updates_and_half_backups_are_removed(self):
        info, mgr = self.prepare()
        half = mgr.backups_dir / "20260101-000000-v0.0.9"
        half.mkdir(parents=True)
        marker = self.app / au.PENDING_MARKER
        marker.write_text("x\n")
        self.assertIn("yarım kaldı", mgr.install_update(info).error)
        marker.unlink()
        self.assertTrue(half.exists() and mgr.install_update(info).ok)
        self.assertFalse(half.exists())

    def test_launcher_stops_once_and_quietly_for_the_service(self):
        info, mgr = self.prepare()
        self.assertTrue(self.die_at(12, lambda: mgr.install_update(info)))
        backup = Path((self.app / au.PENDING_MARKER).read_text().splitlines()[0])
        (backup / "kurtarici/yaver_linux/app_updates.py").write_text("")  # 0 döner ama hiçbir şey kurtarmaz
        tools = self.base / "arac"
        tools.mkdir()
        (tools / "notify-send").write_text(f'#!/bin/sh\necho x >> "{self.base}/bildirim"\n')
        (tools / "notify-send").chmod(0o755)
        env = dict(self.launch_env(), DISPLAY=":9", WAYLAND_DISPLAY="", PATH=f"{tools}:{os.environ['PATH']}")
        for k in ("YAVER_NO_DESKTOP_SIDE_EFFECTS", "YAVER_DESKTOP_SIDE_EFFECTS", "QT_QPA_PLATFORM"):
            env.pop(k, None)
        for args, count in ((["--guardian-daemon"], 0), (["--run-due-jobs"], 0), ([], 1)):
            result = subprocess.run([str(self.app / "yaver"), *args], env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual((result.returncode, result.stdout), (1, ""), result.stderr)
            note = self.base / "bildirim"
            self.assertEqual(len(note.read_text().split()) if note.exists() else 0, count)

    def test_module_start_never_loops_with_an_old_launcher(self):
        _, mgr = self.prepare()
        head = (ROOT / "src/yaver_linux/__main__.py").read_text().split("from .app import main")[0]
        (self.app / "src/yaver_linux/__main__.py").write_text(head + MAIN)
        (self.app / "yaver").write_text('#!/bin/sh\ncd "$(dirname "$0")"\nexec "$YAVER_VENV/bin/python" -m yaver_linux\n')
        marker = self.app / au.PENDING_MARKER
        for make in (marker.mkdir, lambda: (marker.rmdir(), marker.write_text("x\n"))):
            make()
            result = subprocess.run([sys.executable, "-m", "yaver_linux"], env=dict(self.launch_env(), PYTHONPATH=str(self.app / "src")),
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.stdout.strip(), "acildi 0.1.0", result.stderr)
        marker.unlink()  # kurtarma bitmiş, başlatıcı uygulamayı açıyor
        self.assertNotIn("YAVER_KURTARMA", self.left_in_environment(head))

    def left_in_environment(self, head):
        (self.app / "src/yaver_linux/__main__.py").write_text(head + "print(*os.environ)\n")
        return subprocess.run([sys.executable, "-m", "yaver_linux"], env=dict(self.launch_env(), PYTHONPATH=str(self.app / "src"), YAVER_KURTARMA="1"),
                              capture_output=True, text=True, timeout=10).stdout

    def test_rollback_on_a_half_done_app_survives_any_death_and_a_full_disk(self):
        info, mgr = self.prepare()
        shutil.copytree(self.app, self.base / "asil-0.1.0")
        shutil.copytree(self.base / "rel-0.2.0", self.base / "asil-0.2.0")
        self.assertTrue(self.die_at(20, lambda: mgr.install_update(info)))
        mgr = self._mgr("http://127.0.0.1:9")
        half, backups = self.base / "yarim", mgr.backups_dir
        shutil.copytree(self.app, half)
        shutil.copytree(backups, self.base / "yedekler")

        def reset():
            for path, source in ((self.app, half), (backups, self.base / "yedekler")):
                shutil.rmtree(path)
                shutil.copytree(source, path)

        self.assertGreater(self.check_every_step(mgr.rollback_last_update, reset, {"0.1.0"}), 10)
        reset()
        with mock.patch.object(shutil, "copyfile", side_effect=OSError(28, "yer yok")), \
                mock.patch.object(shutil, "copy2", side_effect=OSError(28, "yer yok")):
            self.assertFalse(mgr.rollback_last_update().ok)
        self.assertTrue((self.app / au.PENDING_MARKER).is_file())
        self.assertEqual(self.launch().stdout.strip(), "acildi 0.1.0")

    def test_recovery_is_recorded_and_missing_backup_is_reported(self):
        info, mgr = self.prepare()
        self.assertTrue(self.die_at(12, lambda: mgr.install_update(info)))
        self.assertIn("geri alındı", self.launch().stderr)
        self.assertEqual(self._mgr("http://127.0.0.1:9").state["history"][0]["action"], "interrupted_restored")
        (self.app / au.PENDING_MARKER).write_text(str(self.base / "yok") + "\n")
        result = self.launch()
        self.assertEqual(result.returncode, 1)
        self.assertIn("yedeği bulunamadı", result.stderr)

    def test_two_processes_cannot_update_at_once(self):
        info, mgr = self.prepare()
        other = self._mgr("http://127.0.0.1:9")
        with other._exclusive():
            before = base._snapshot(self.app)
            result = mgr.install_update(info)
            self.assertFalse(result.ok)
            self.assertIn("güncelleniyor", result.error)
            self.assertFalse(mgr.rollback_last_update().ok)
            self.assertEqual(base._snapshot(self.app), before)
            backup = mgr._create_app_backup("0.1.0")
            mgr._mark_pending(backup, "0.2.0")
            with mock.patch.object(au, "RESCUE_WAIT_S", 0.2), self.assertRaises(au.UpdateInProgress):
                self._mgr("http://127.0.0.1:9").recover_interrupted_update()  # güncelleme sürerken kurtarma başlamaz
        self.assertIn("acildi 0.1.0", self.launch().stdout)

    def test_two_starts_after_an_interruption_both_open(self):
        info, mgr = self.prepare()
        self.assertTrue(self.die_at(12, lambda: mgr.install_update(info)))
        env = self.launch_env()
        with mgr._exclusive():  # öteki Yaver kurtarırken açılan bekler
            waiting = subprocess.Popen([str(self.app / "yaver")], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            time.sleep(1.5)
            self.assertIsNone(waiting.poll())
        out, err = waiting.communicate(timeout=60)
        self.assertEqual((waiting.returncode, out.strip()), (0, "acildi 0.1.0"), err)
        shutil.rmtree(self.base / "state/app-update-backups")  # aynı saniyede aynı ad
        self.assertTrue(self.die_at(12, lambda: mgr.install_update(info)))
        both = [subprocess.Popen([str(self.app / "yaver")], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for _ in range(3)]
        for proc in both:
            out, err = proc.communicate(timeout=60)
            self.assertEqual((proc.returncode, out.strip()), (0, "acildi 0.1.0"), err)

    def test_recovery_waits_for_an_orphaned_kur_sh(self):
        info, mgr = self.prepare()
        mgr.run_kur_sh = True
        script = '#!/bin/bash\ntouch basladi\nsleep 2\necho "SURUM = 9" > src/yaver_linux/parca.py\n'
        new = self.base / "rel-0.2.0"
        (new / "kur.sh").write_text(script)
        shutil.rmtree(self.serve)
        self.serve.mkdir()
        with base._Server(self.serve) as srv:
            bundle = self._release(srv.base, src_tree=new)
            info = self._mgr(srv.base).check_for_updates()
        archive = self.serve / Path(bundle["archive"]).name
        mgr = self._mgr("http://127.0.0.1:9", run_kur_sh=True,
                        download_file_fn=lambda u, dest, **k: shutil.copyfile(archive, dest) and archive.stat().st_size)
        pid = os.fork()
        if pid == 0:
            try:
                mgr.install_update(info)
            finally:
                os._exit(0)
        end = time.monotonic() + 20
        while not (self.app / "basladi").exists() and time.monotonic() < end:
            time.sleep(0.02)
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        result = self.launch()
        self.assertEqual(result.stdout.strip(), "acildi 0.1.0", result.stderr)
        time.sleep(2.5)  # yetim kur.sh yaşıyor olsaydı dosyayı şimdi bozardı
        self.assertEqual(self.launch().stdout.strip(), "acildi 0.1.0")

    def test_failing_or_slow_kur_sh_is_stopped_with_its_children(self):
        _, mgr = self.prepare()
        (self.app / "kur.sh").write_text("(sleep 1; touch gec) & sleep 30\n")
        with mgr._exclusive() as fd, self.assertRaises(subprocess.TimeoutExpired):
            mgr._run_kur_sh(dict(os.environ), fd, timeout=0.3)
        time.sleep(1.2)
        self.assertFalse((self.app / "gec").exists())
        (self.app / "kur.sh").write_text("echo neden >&2; exit 4\n")
        with mgr._exclusive() as fd, self.assertRaisesRegex(RuntimeError, "neden"):
            mgr._run_kur_sh(dict(os.environ), fd)

    def test_manually_installed_version_is_not_overwritten(self):
        info, mgr = self.prepare()
        self.assertTrue(self.die_at(12, lambda: mgr.install_update(info)))
        shutil.rmtree(self.app / "src")
        shutil.copytree(self.tree(self.base / "elle", "0.3.0") / "src", self.app / "src")
        self.assertEqual(self.launch().stdout.strip(), "acildi 0.3.0")
        self.assertFalse((self.app / au.PENDING_MARKER).exists())

    def test_version_on_disk_decides_what_is_newer(self):
        info, mgr = self.prepare()
        shutil.rmtree(self.app / "src")
        shutil.copytree(self.tree(self.base / "elle", "0.3.0") / "src", self.app / "src")
        result = mgr.install_update(info)  # bellekte hâlâ 0.1.0 var
        self.assertFalse(result.ok)
        self.assertIn("0.3.0", result.error)

    def test_every_way_of_starting_recovers_first(self):
        info, mgr = self.prepare()
        shutil.copy2(ROOT / "src/yaver_linux/__main__.py", self.base / "gercek_main.py")
        head = (self.base / "gercek_main.py").read_text().split("from .app import main")[0]
        env = self.launch_env()
        for start in ("modul", "bag"):
            shutil.rmtree(self.base / "state/app-update-backups", ignore_errors=True)
            self.assertTrue(self.die_at(200 if start == "modul" else 12, lambda: mgr.install_update(info)) or start == "modul")
            if start == "modul":
                if not (self.app / au.PENDING_MARKER).exists():
                    mgr2 = self._mgr("http://127.0.0.1:9")
                    mgr2._mark_pending(Path(mgr2.state["last_backup"]["backup_dir"]), "0.2.0")
                main = self.app / "src/yaver_linux/__main__.py"
                main.write_text(head + MAIN)
                cmd, env2 = [sys.executable, "-m", "yaver_linux"], dict(env, PYTHONPATH=str(self.app / "src"))
                fake = self.base / "venv"
                env2["YAVER_VENV"] = str(fake)
                with mock.patch.dict(os.environ):
                    result = subprocess.run([str(fake / "bin/python"), *cmd[1:]], env=env2, capture_output=True, text=True, timeout=60)
            else:
                link = self.base / "bag"
                link.symlink_to(self.app / "yaver")
                result = subprocess.run([str(link)], env=env, capture_output=True, text=True, timeout=60)
            self.assertIn("acildi 0.1.0", result.stdout, result.stderr)
            self.assertFalse((self.app / au.PENDING_MARKER).exists())

    def test_damaged_state_file_does_not_stop_the_app(self):
        _, mgr = self.prepare()
        for text in ("{", "[]", '{"history": 5, "last_backup": [], "last_check": "x", "dismissed_version": null}',
                     '{"history": [1, {"action": 3, "from_version": 4}]}'):
            mgr.state_path.write_text(text)
            fresh = self._mgr("http://127.0.0.1:9")
            fresh._append_history({"action": "update"})
            self.assertFalse(fresh.has_rollback_backup() or fresh.is_deferred(""))

    def test_later_defers_for_a_day_and_never_a_mandatory_update(self):
        info, mgr = self.prepare()
        mgr.state["last_check"] = info.to_dict()
        mgr.dismiss_version("0.2.0")
        self.assertTrue(mgr.is_deferred("0.2.0"))
        self.assertFalse(mgr.is_deferred("0.3.0"))
        for hours in (-1, 26, 24 * 400):  # süresi dolmuş; saat geri alınmış
            mgr.state["deferred_until"] = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
            self.assertFalse(mgr.is_deferred("0.2.0"))
        mgr.state["deferred_until"] = ""
        self.assertFalse(mgr.is_deferred("0.2.0"))
        mgr.dismiss_version("0.2.0")
        with mock.patch.object(au.AppUpdateManager, "is_mandatory_restriction_active", True):
            self.assertFalse(mgr.is_deferred("0.2.0"))

    def test_notes_are_grouped_with_security_first(self):
        notes = "# Yeni Özellikler\n- Sihirbaz\n\n## Düzeltmeler\n* Kayıt\n## GÜVENLİK\n- Onay\n## Diğer\nBelge"
        self.assertEqual(au.format_notes_tr(notes), "Güvenlik iyileştirmeleri\n• Onay\n\nHata düzeltmeleri\n• Kayıt\n\n"
                                                    "Yeni özellikler\n• Sihirbaz\n\nDiğer\nBelge")
        self.assertEqual(au.format_notes_tr("• Düz not"), "• Düz not")
        same = {"## Bilinen hatalar\n- a": "Bilinen hatalar\n• a", "## Kaldırılan özellikler\n- a": "Kaldırılan özellikler\n• a",
                "## FIXES\n- b\n## SECURITY\n- a": "Güvenlik iyileştirmeleri\n• a\n\nHata düzeltmeleri\n• b",
                "## Önce yedek alın!\n## Düzeltmeler\n- x": "Önce yedek alın!\n\nHata düzeltmeleri\n• x",
                "## Düzeltmeler\n### Ses\n- x\n## Güvenlik\n- z": "Güvenlik iyileştirmeleri\n• z\n\nHata düzeltmeleri\nSes\n• x",
                "# v0.2\nGiriş\n## Yenilikler\n- A": "v0.2\nGiriş\n\nYeni özellikler\n• A",
                "Kur:\n```\n# yorum\n```\n": "Kur:\n```\n# yorum\n```"}
        for given, wanted in same.items():
            self.assertEqual(au.format_notes_tr(given), wanted)
        start = time.monotonic()
        au.format_notes_tr("# a" + " " * 200000 + "b\n# a" + " #" * 100000 + "b")
        self.assertLess(time.monotonic() - start, 0.5)


del Fixture
