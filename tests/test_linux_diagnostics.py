"""Regression tests for Work Packages B & M:
- Multi-distro dynamic detection (CachyOS/Limine/Btrfs/Snapper, Ubuntu/GRUB/ext4, Fedora/systemd-boot/Btrfs)
- Physical disk vs partition naming (no fake 'Depolama 2' for /boot on the same SSD)
- Safe R0 read-only diagnostic recognition reducing unnecessary user friction
"""
import sys
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from yaver_linux.actions.catalog import recognize
from yaver_linux.actions.disks import disk_report
from yaver_linux.system_info import detect_environment, software_info, update_suggestion


class MultiDistroDiagnosticsTests(unittest.TestCase):
    def test_detects_cachyos_limine_btrfs_snapper_without_hardcoding(self):
        parts = [
            SimpleNamespace(mountpoint='/', fstype='btrfs'),
            SimpleNamespace(mountpoint='/boot', fstype='vfat'),
        ]
        files = {'/boot/limine.conf', '/usr/bin/snapper', '/etc/snapper/configs'}
        info = software_info(
            release={'ID': 'cachyos', 'ID_LIKE': 'arch', 'PRETTY_NAME': 'CachyOS Linux'},
            which=lambda name: '/usr/bin/pacman' if name == 'pacman' else None,
            partitions=parts,
            exists=lambda p: p in files,
        )
        self.assertEqual(info['packageManager'], 'pacman')
        self.assertEqual(info['bootloader'], 'Limine')
        self.assertEqual(info['rootFilesystem'], 'btrfs')
        self.assertEqual(info['bootFilesystem'], 'vfat')
        self.assertEqual(info['snapshotTool'], 'Snapper')
        self.assertIn('pacman -Syu', update_suggestion(info))

    def test_detects_ubuntu_grub_ext4_without_assuming_limine_or_pacman(self):
        parts = [
            SimpleNamespace(mountpoint='/', fstype='ext4'),
            SimpleNamespace(mountpoint='/boot/efi', fstype='vfat'),
        ]
        files = {'/boot/grub/grub.cfg', '/usr/bin/timeshift'}
        info = software_info(
            release={'ID': 'ubuntu', 'ID_LIKE': 'debian', 'PRETTY_NAME': 'Ubuntu 26.04'},
            which=lambda name: '/usr/bin/apt' if name == 'apt' else None,
            partitions=parts,
            exists=lambda p: p in files,
        )
        self.assertEqual(info['packageManager'], 'apt')
        self.assertEqual(info['bootloader'], 'GRUB')
        self.assertEqual(info['rootFilesystem'], 'ext4')
        self.assertEqual(info['bootFilesystem'], 'vfat')
        self.assertEqual(info['snapshotTool'], 'Timeshift')
        self.assertIn('apt update', update_suggestion(info))
        self.assertNotIn('pacman', update_suggestion(info))

    def test_detects_fedora_systemd_boot_and_unknown_fallback(self):
        env_fed = detect_environment(
            partitions=[SimpleNamespace(mountpoint='/', fstype='btrfs'), SimpleNamespace(mountpoint='/boot', fstype='ext4')],
            exists=lambda p: p == '/boot/loader/loader.conf',
        )
        self.assertEqual(env_fed['bootloader'], 'systemd-boot')
        self.assertEqual(env_fed['snapshotTool'], 'Doğrulanamadı')

        env_unknown = detect_environment(partitions=[], exists=lambda p: False)
        self.assertEqual(env_unknown['bootloader'], 'Doğrulanamadı')
        self.assertEqual(env_unknown['rootFilesystem'], 'Doğrulanamadı')

    def test_disk_report_separates_root_and_boot_partitions_with_same_physical_disk(self):
        parts = [
            SimpleNamespace(mountpoint='/', fstype='btrfs', device='/dev/nvme0n1p2'),
            SimpleNamespace(mountpoint='/home', fstype='btrfs', device='/dev/nvme0n1p2'),
            SimpleNamespace(mountpoint='/boot', fstype='vfat', device='/dev/nvme0n1p1'),
        ]
        usages = {
            '/': SimpleNamespace(total=927 * 2**30, used=292 * 2**30, free=635 * 2**30, percent=31.5),
            '/boot': SimpleNamespace(total=4 * 2**30, used=1 * 2**30, free=3 * 2**30, percent=25.0),
        }
        st_map = {'/': SimpleNamespace(st_dev=10), '/home': SimpleNamespace(st_dev=11), '/boot': SimpleNamespace(st_dev=20)}
        with patch('yaver_linux.system_info.disk_type', return_value='NVMe SSD'), \
             patch('yaver_linux.system_info.disk_model', return_value='KINGSTON SNV3S1000G'):
            rep = disk_report(
                partitions=parts,
                usage=lambda p: usages[p],
                statvfs=lambda p: None,
                stat=lambda p: st_map[p],
                btrfs_ids={'/dev/nvme0n1p2': 'uuid-root'},
            )
        self.assertEqual(len(rep['disks']), 2)
        self.assertEqual(rep['disks'][0]['title'], 'Sistem bölümü (/)')
        self.assertEqual(rep['disks'][1]['title'], 'Önyükleme bölümü (/boot)')
        self.assertEqual(rep['disks'][0]['physicalDisk'], 'nvme0n1')
        self.assertEqual(rep['disks'][1]['physicalDisk'], 'nvme0n1')
        self.assertNotIn('Depolama 2', rep['text'])

    def test_safe_readonly_troubleshooting_phrases_recognize_r0_diagnostics(self):
        self.assertEqual(recognize('internetim neden çalışmıyor'), ('network.check', {}))
        self.assertEqual(recognize('çöken servis var mı'), ('services.failed', {}))
        self.assertEqual(recognize('dns çalışıyor mu'), ('network.check', {}))


if __name__ == '__main__':
    unittest.main()
