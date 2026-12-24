"""2026-12-24: a value the computer cannot give is shown with its reason, and no answer is never shown as "fine"."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux import system_info, telemetry
from yaver_linux.actions import native_alpm
from yaver_linux.agent import guardian as g

DONE = subprocess.CompletedProcess


class SystemDiskTest(unittest.TestCase):
    def test_the_disk_is_measured_where_the_system_lies(self):
        with tempfile.TemporaryDirectory() as folder:
            mounts = Path(folder) / "mounts"
            for text, expected in (("/dev/sda1 / ext4 rw 0 0\n", "/"), ("tmpfs / tmpfs rw 0 0\n/dev/sda1 /usr ext4 ro 0 0\n", "/usr"),
                                   ("tmpfs / tmpfs rw 0 0\n", "/"), ("/dev/a / btrfs rw 0 0\n/dev/b /usr ext4 rw 0 0\n", "/")):
                mounts.write_text(text)
                self.assertEqual(telemetry.system_root(mounts), expected, text)
        self.assertEqual(telemetry.system_root(Path("/yok")), "/")

    def test_emmc_service_areas_are_not_disks(self):
        for name, service in (("mmcblk0", False), ("mmcblk0boot0", True), ("mmcblk1rpmb", True), ("sda", False)):
            self.assertEqual(bool(system_info._EMMC_SERVICE_AREA.fullmatch(name)), service, name)

    def test_debian_grub_is_found(self):
        there = {"/etc/default/grub", "/usr/sbin/grub-mkconfig"}
        self.assertEqual(system_info.detect_environment(partitions=[], exists=lambda p: str(p) in there)["bootloader"], "GRUB")

    def test_the_gpu_power_gap_has_a_reason(self):
        with tempfile.TemporaryDirectory() as folder:
            zone = Path(folder) / "class/powercap/intel-rapl:0:1"
            zone.mkdir(parents=True)
            self.assertIn("Sürücü", telemetry.shared_gpu_power_gap(Path(folder)))
            (zone / "name").write_text("uncore\n")
            (zone / "energy_uj").write_text("1")
            (zone / "energy_uj").chmod(0)
            if os.getuid():
                self.assertIn("yöneticiye", telemetry.shared_gpu_power_gap(Path(folder)))


class FailedServicesTest(unittest.TestCase):
    def read(self, *answers):
        with patch.object(g.subprocess, "run", side_effect=answers):
            return g.read_failed_services()

    def test_the_bullet_is_not_the_name(self):
        got = self.read(DONE([], 0, "● smartmontools.service loaded failed failed SMART\n  a.service loaded failed failed A\n", ""), DONE([], 0, "", ""))
        self.assertEqual(got, {"system": ["smartmontools.service", "a.service"], "user": [], "unread": []})

    def test_no_answer_is_not_none_failed(self):
        got = self.read(DONE([], 1, "", "Failed to connect to bus"), FileNotFoundError())
        self.assertEqual(got["unread"], ["system", "user"])
        with tempfile.TemporaryDirectory() as folder:
            guardian = g.GuardianService(Path(folder), on_alert=lambda *_: None, dnd_getter=lambda: False)

            def card(services):
                health, _ = guardian.build_ui_cards({"journal": {}, "failed_services": services}, [], dict(g.DEFAULT_GUARDIAN_THRESHOLDS))
                return next(c for c in health if c["id"] == "services")
            self.assertEqual((card(got)["headline"], card(got)["measured"]), ("Ölçülemedi", False))
            fine = card({"system": [], "user": [], "unread": []})
            self.assertEqual((fine["headline"], fine["status"]), ("Tümü çalışıyor", "ok"))
            half = card({"system": [], "user": [], "unread": ["user"]})
            self.assertEqual((half["headline"], half["status"]), ("Kısmen ölçüldü", "partial"))
            bad = card({"system": ["a.service"], "user": [], "unread": []})
            self.assertEqual((bad["headline"], bad["status"]), ("1 hatalı", "attention"))


class DebianTest(unittest.TestCase):
    APT = "Listing...\nsudo/stable-security 1.2-3+u9 amd64 [upgradable from: 1.2-3+u8]\nvim/stable 2:9 amd64 [upgradable from: 2:8]\n"

    def query(self, which, answer=None, lists=True):
        with tempfile.TemporaryDirectory() as folder, patch.object(g, "_APT_LISTS", Path(folder)), \
                patch.object(g.shutil, "which", side_effect=lambda name: which.get(name)), patch.object(g.subprocess, "run", return_value=answer):
            if lists:
                (Path(folder) / "x_Packages").touch()
            return g._query_pending_updates()

    def test_apt_says_which_updates_are_security_fixes(self):
        rows = self.query({"apt": "/usr/bin/apt"}, DONE([], 0, self.APT, ""))
        self.assertEqual([r["name"] for r in rows], ["sudo", "vim"])
        with tempfile.TemporaryDirectory() as folder:
            got = g.classify_pending_security_updates(Path(folder), rows, running_kernel_pkg="")
        self.assertEqual([x["name"] for x in got["confirmed_security_fixes"]], ["sudo"])
        self.assertEqual([x["name"] for x in got["regular_updates"]], ["vim"])

    def test_no_lists_or_no_manager_is_no_answer(self):
        self.assertIsNone(self.query({"apt": "/usr/bin/apt"}, DONE([], 0, "Listing...\n", ""), lists=False))
        self.assertIsNone(self.query({}))
        self.assertIsNone(self.query({"apt": "/usr/bin/apt"}, DONE([], 100, "", "E:")))
        self.assertEqual(self.query({"apt": "/usr/bin/apt"}, DONE([], 0, "Listing...\n", "")), [])
        self.assertEqual(self.query({"pacman": "/usr/bin/pacman"}, DONE([], 0, "a 1-1 -> 2-1\n", "")), [{"name": "a", "old_version": "1-1", "new_version": "2-1"}])

    def test_a_missing_arch_check_is_named_as_such(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(g.shutil, "which", return_value=None):
            guardian = g.GuardianService(Path(folder), on_alert=lambda *_: None, dnd_getter=lambda: False)
            vulnerabilities = g.check_arch_package_vulnerabilities(Path(folder) / "a.json", allow_network=False)
            self.assertTrue(vulnerabilities["unsupported"])
            blocks = guardian.build_dashboard_summary(snap={"vulnerabilities": vulnerabilities}, active_issues=[], pending_rows=[])["by_id"]
        self.assertIn("bu dağıtımda", blocks["verified_vulnerabilities"]["headline_tr"])
        self.assertNotIn("0 paket", blocks["unverified_packages"]["headline_tr"])

    def test_the_arch_only_protection_is_not_offered(self):
        from yaver_linux.actions import helper_status
        for pacman, reason in ((None, helper_status.HELPERS_ARCH_ONLY_TR), ("/usr/bin/pacman", "")):
            with patch.object(helper_status.shutil, "which", return_value=pacman):
                self.assertEqual(helper_status.helpers_unavailable_tr(), reason)

    def test_a_condition_is_written_in_words(self):
        from yaver_linux.agent.automation import describe_schedule_tr
        for op, value, words in ((">=", 90.0, "en az 90"), ("<", 12.5, "12,5 altında")):
            self.assertTrue(describe_schedule_tr({}, {"metric": "disk_percent", "op": op, "threshold": value}).endswith(words))

    def test_components_survive_without_pacman(self):
        with patch.object(native_alpm.subprocess, "run", side_effect=FileNotFoundError()):
            with self.assertRaises(native_alpm.PackageError):
                native_alpm.config("--repo-list")


if __name__ == "__main__":
    unittest.main()
