"""Second look at the administrator helper: what a harmless looking card must never be able to do. Real code, a temporary root."""
from __future__ import annotations

import json
import os
from pathlib import Path
import pwd
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from yaver_linux.actions import admin_policy as policy

ME = pwd.getpwuid(os.getuid()).pw_name


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def refused(self, call, *args, **kwargs) -> str:
        with self.assertRaises(policy.AdminError) as caught:
            call(*args, **kwargs)
        return str(caught.exception)

    def run_op(self, **op):
        return policy.apply_admin_operation(op, root_prefix=self.root)


class Rights(Case):
    def test_system_files_are_never_handed_over(self) -> None:
        for path in ("/var/lib/yaver-linux/backups", "/run/systemd/system", "/run/udev/rules.d", "/etc/dbus-1/system.d", "/etc/sddm.conf", "/etc/hosts",
                     "/etc/apt/apt.conf.d", "/etc/init.d", "/var/lib/dpkg/info", "/usr/local/bin/x"):
            with self.subTest(path=path):
                self.refused(policy.validate_permission_target, path, owner=ME)
                self.refused(policy.validate_permission_target, path, mode_octal="0777")
                self.refused(policy.validate_permission_target, path, mode_octal="0664")
        self.assertIn("devredilemez", self.refused(policy.validate_permission_target, "/etc/hosts", owner=ME))

    def test_ordinary_requests_still_work(self) -> None:
        for path, change in (("/etc/uygulama.conf", {"mode_octal": "0600"}), ("/etc/hosts", {"mode_octal": "0644", "owner": "root", "group": "root"}),
                             ("/opt/uygulama", {"owner": ME}), ("/srv/web", {"owner": ME, "mode_octal": "0775"}), ("/run/media/x/disk", {"owner": ME}),
                             ("/home/biri/betik.sh", {"mode_octal": "0755"})):
            with self.subTest(path=path):
                self.assertEqual(policy.validate_permission_target(path, **change)["path"], path)

    def test_a_folder_swapped_after_the_check_leads_nowhere(self) -> None:
        for name, mode in (("a", 0o644), ("gizli", 0o600)):
            (self.root / "home/k" / name).mkdir(parents=True)
            (self.root / "home/k" / name / "x").write_text("1")
            os.chmod(self.root / "home/k" / name / "x", mode)
        real = policy._check_no_symlink_components

        def swap(target, stop):
            real(target, stop)
            os.rename(self.root / "home/k/a", self.root / "home/k/b")
            os.symlink(self.root / "home/k/gizli", self.root / "home/k/a")
        with mock.patch.object(policy, "_check_no_symlink_components", swap):
            self.refused(self.run_op, op="set_permissions", op_id="yaris-1", path="/home/k/a/x", mode_octal="0666")
        self.assertEqual((self.root / "home/k/gizli/x").stat().st_mode & 0o777, 0o600)

    def test_a_second_name_and_a_pipe_are_refused_without_waiting(self) -> None:
        home = self.root / "home/k"
        home.mkdir(parents=True)
        (home / "x").write_text("1")
        os.link(home / "x", home / "y")
        os.mkfifo(home / "boru")
        self.assertIn("sabit bağlantı", self.refused(self.run_op, op="set_permissions", op_id="ad-1234", path="/home/k/y", mode_octal="0666"))
        self.refused(self.run_op, op="set_permissions", op_id="boru-12", path="/home/k/boru", mode_octal="0666")

    def test_change_and_take_back(self) -> None:
        home = self.root / "home/k"
        home.mkdir(parents=True)
        (home / "x").write_text("1")
        os.chmod(home / "x", 0o640)
        self.assertTrue(self.run_op(op="set_permissions", op_id="izin-1", path="/home/k/x", mode_octal="0600")["verified"])
        self.assertTrue(self.run_op(op="rollback", op_id="geri-1", target_op_id="izin-1")["verified"])
        self.assertEqual((home / "x").stat().st_mode & 0o7777, 0o640)

    def test_a_program_that_runs_as_its_owner_is_left_alone(self) -> None:
        tool = self.root / "opt/x/sandbox"
        tool.parent.mkdir(parents=True)
        tool.write_text("1")
        os.chmod(tool, 0o4755)
        self.assertIn("SUID", self.refused(self.run_op, op="set_permissions", op_id="izin-2", path="/opt/x/sandbox", mode_octal="0755"))
        self.assertEqual(tool.stat().st_mode & 0o7777, 0o4755)

    def test_a_file_filled_anew_does_not_get_its_old_owner_back(self) -> None:
        tool = self.root / "opt/x/arac"
        tool.parent.mkdir(parents=True)
        tool.write_text("1")
        self.run_op(op="set_permissions", op_id="izin-3", path="/opt/x/arac", mode_octal="0700")
        record = self.root / "var/lib/yaver-linux/backups/izin-3/manifest.json"
        kept = json.loads(record.read_text())
        kept["old_uid"], kept["old_mode"] = 0, 0o4755
        record.write_text(json.dumps(kept))
        tool.write_text("başka program")  # in place: the same file for the disk
        self.assertIn("değişmiş", self.refused(self.run_op, op="rollback", op_id="geri-4", target_op_id="izin-3"))
        self.assertEqual(tool.stat().st_mode & 0o7777, 0o700)

    def test_two_slashes_are_one(self) -> None:
        for path in ("//etc/shadow", "//etc/sudoers", "//var/lib/yaver-linux/backups", "//run/yaver-linux/x", "//usr/bin/x"):
            with self.subTest(path=path):
                self.refused(policy.validate_permission_target, path, mode_octal="0600")

    def test_a_secret_of_the_system_is_not_opened_for_reading(self) -> None:
        secret = self.root / "etc/baglanti.conf"
        secret.parent.mkdir(parents=True)
        secret.write_text("x")
        os.chmod(secret, 0o600)
        self.assertIn("Gizli", self.refused(self.run_op, op="set_permissions", op_id="izin-4", path="/etc/baglanti.conf", mode_octal="0644"))
        mine = SimpleNamespace(pw_name="biri", pw_uid=1000, pw_gid=1000)
        with mock.patch.object(policy.pwd, "getpwall", return_value=[mine]), \
                mock.patch.object(policy.grp, "getgrnam", return_value=SimpleNamespace(gr_gid=27, gr_mem=["biri"])):
            self.assertIn("devredilemez", self.refused(policy.validate_permission_target, "/etc/baglanti.conf", group="wheel"))

    def test_an_old_record_is_never_written_over(self) -> None:
        home = self.root / "home/k"
        home.mkdir(parents=True)
        (home / "x").write_text("1")
        self.run_op(op="set_permissions", op_id="izin-5", path="/home/k/x", mode_octal="0600")
        self.assertIn("daha önce", self.refused(self.run_op, op="set_permissions", op_id="izin-5", path="/home/k/x", mode_octal="0640"))

    def test_root_does_not_believe_a_record_others_could_write(self) -> None:
        with mock.patch.object(policy.os, "geteuid", return_value=0):  # the files here belong to an ordinary user
            self.assertIn("güvenilir değil", self.refused(policy._check_own_records, self.root))


class Rules(Case):
    def test_no_disk_and_no_memory_for_everyone(self) -> None:
        for rule in ('KERNEL=="sda", OWNER="k"', 'SUBSYSTEM=="block", GROUP="users", MODE="0660"', 'SUBSYSTEM=="block", TAG+="uaccess"',
                     'KERNEL=="mem", GROUP="users", MODE="0660"', 'SUBSYSTEM=="usb|block", TAG+="uaccess"', 'SUBSYSTEMS=="usb", KERNEL=="sd*", MODE="0660"',
                     'SUBSYSTEM=="i2c-dev", KERNEL=="nvme*", OWNER="k"', 'TAG+="uaccess"', 'SUBSYSTEM!="usb", MODE="0660"', 'SUBSYSTEM=="input", TAG+="uaccess"', 'SUBSYSTEMS=="usb", ATTRS{idVendor}=="1234", OWNER="k", MODE="0660"',
                     'SUBSYSTEM=="input", KERNEL=="event*", ATTRS{uevent}=="*", OWNER="k"', 'SUBSYSTEM=="tty", OWNER="k"', r'KERNEL=="nvme0n1", TAG+=e"u\x61ccess"',
                     'SUBSYSTEM=="usb", ATTR{idVendor}=="*", MODE="0660"', 'SUBSYSTEM=="usb", MODE="0660"',
                     'KERNEL=="*", GROUP="users"', 'SUBSYSTEM==i"BLOCK", OWNER="k"', 'KERNEL=="dm-*", OWNER:="k"'):
            with self.subTest(rule=rule):
                self.refused(policy.validate_dropin_content, "udev", rule)

    def test_devices_one_plugs_in_may_be_opened(self) -> None:
        for rule in ('SUBSYSTEM=="usb", ATTR{idVendor}=="1234", MODE="0660", TAG+="uaccess"', 'KERNEL=="hidraw*", ATTRS{idVendor}=="1234", TAG+="uaccess"',
                     'KERNEL=="uinput", GROUP="input", MODE="0660"', 'KERNEL=="ttyUSB[0-9]*", GROUP="dialout"', 'SUBSYSTEM=="input", ENV{ID_INPUT_JOYSTICK}=="1", TAG+="uaccess"', 'SUBSYSTEM=="tty", KERNEL=="ttyACM*", MODE="0660"',
                     'SUBSYSTEMS=="usb", KERNEL=="hidraw*", ATTRS{idVendor}=="054c", MODE="0660"',
                     'ACTION=="add|change", KERNEL=="nvme*", ATTR{queue/scheduler}="none"', 'SUBSYSTEM=="block", TAG+="systemd"'):
            with self.subTest(rule=rule):
                self.assertTrue(policy.validate_dropin_content("udev", rule))

    def test_a_limit_cannot_switch_the_computer_off(self) -> None:
        self.refused(policy.validate_dropin_content, "systemd", "[Unit]\nStartLimitAction=poweroff-force\n")
        for line in ("[Unit]\nWants=debug-shell.service", "[Service]\nProtectSystem=no", "[Service]\nNoNewPrivileges=false", "[Service]\nUMask=0000", "[Install]\nWantedBy=../x"):
            with self.subTest(line=line):
                self.refused(policy.validate_dropin_content, "systemd", line + "\n")
        self.assertTrue(policy.validate_dropin_content("systemd", "[Unit]\nWants=network-online.target\n[Service]\nProtectSystem=strict\nUMask=0077\n"))
        self.refused(policy.validate_dropin_content, "modprobe", "blacklist nf_tables\n")
        self.assertTrue(policy.validate_dropin_content("modprobe", "blacklist pcspkr\noptions snd_hda_intel power_save=1\n"))
        self.assertTrue(policy.validate_dropin_content("systemd", "[Unit]\nStartLimitBurst=5\n[Service]\nRestartSec=2\n"))


class Services(Case):
    def test_guards_and_second_names_are_critical(self) -> None:
        for unit in ("ssh.service", "apparmor.service", "auditd.service", "dbus-org.freedesktop.login1.service", "dbus-org.fedoraproject.FirewallD1.service", "ip6tables.service", "systemd-poweroff.service", "emergency.service"):
            self.assertTrue(policy.is_critical_unit(unit), unit)
        for unit in ("bluetooth.service", "cups.service", "yedek.timer"):
            self.assertFalse(policy.is_critical_unit(unit), unit)

    def test_the_open_root_shell_is_never_started_but_may_be_stopped(self) -> None:
        ran = []

        def runner(argv, **_):
            ran.append(argv)
            return SimpleNamespace(returncode=0, stdout="inactive\n", stderr="")
        for action in ("start", "enable", "restart"):
            self.refused(policy.apply_admin_operation, {"op": "manage_service", "op_id": "kabuk-1", "unit": "debug-shell.service", "action": action},
                         root_prefix=self.root, runner=runner)
        self.assertEqual(ran, [])
        self.assertTrue(policy.apply_admin_operation({"op": "manage_service", "op_id": "kabuk-2", "unit": "debug-shell.service", "action": "stop"},
                                                     root_prefix=self.root, runner=runner)["ok"])

    def test_taking_back_says_whether_it_worked(self) -> None:
        state = {"now": "active"}

        def runner(argv, **_):
            if "stop" in argv:
                state["now"] = "inactive"
            return SimpleNamespace(returncode=0, stdout=(state["now"] if "is-active" in argv else "enabled") + "\n", stderr="")
        policy.apply_admin_operation({"op": "manage_service", "op_id": "servis-1", "unit": "cups.service", "action": "stop"}, root_prefix=self.root, runner=runner)
        back = policy.apply_admin_operation({"op": "rollback", "op_id": "geri-3", "target_op_id": "servis-1"}, root_prefix=self.root, runner=runner)
        self.assertEqual((back["reverse_action"], back["verified"]), ("start", False))


class KernelValues(Case):
    def test_running_values_are_kept_and_given_back(self) -> None:
        node = self.root / "proc/sys/vm/swappiness"
        node.parent.mkdir(parents=True)
        node.write_text("60\n")
        self.run_op(op="apply_dropin", op_id="cekirdek-1", kind="sysctl", name="deneme", content="vm.swappiness = 10\n")
        kept = json.loads((self.root / "var/lib/yaver-linux/backups/cekirdek-1/manifest.json").read_text())
        self.assertEqual(kept["running"], {"vm.swappiness": "60"})
        ran = []

        def runner(argv, **_):
            ran.append(argv[1:])
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        self.assertTrue(policy._sysctl_back(kept["running"], runner))
        self.assertEqual(ran, [["-w", "vm.swappiness=60"]])
        self.assertFalse(policy._sysctl_back({"kernel.core_pattern": "|/x"}, runner))
        self.assertEqual(len(ran), 1)


if __name__ == "__main__":
    unittest.main()
