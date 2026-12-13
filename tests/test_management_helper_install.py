import contextlib
import hashlib
import importlib.util
import io
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from yaver_linux.actions.privileged_packages import _run_native_guard
from yaver_linux.actions.packages import PackageService
from yaver_linux.security import PolicyError

installer_path=Path(__file__).resolve().parents[1]/'tools'/'install_management_helper.py'
installer_spec=importlib.util.spec_from_file_location('jarvis_management_installer',installer_path)
installer=importlib.util.module_from_spec(installer_spec)
installer_spec.loader.exec_module(installer)


def sha(data):
    return hashlib.sha256(data).hexdigest()


class ManagementHelperUpgradeTests(unittest.TestCase):
    def setUp(self):
        workspace=self.enterContext(tempfile.TemporaryDirectory())
        root=Path(workspace)
        self.helper=root/'management-helper'
        self.policy=root/'packages.policy'
        self.lock=root/'db.lck'
        self.artifact=root/'candidate'
        self.original=b'protocol 1 fixture'
        self.policy_data=b'policy fixture'
        content=io.BytesIO(b'#!/usr/bin/python -I\n')
        content.seek(0,io.SEEK_END)
        with ZipFile(content,'w') as archive:
            archive.writestr('protocol-version',b'2')
            archive.writestr('exit-status',b'1')
        self.candidate=content.getvalue()
        self.helper.write_bytes(self.original)
        self.helper.chmod(0o755)
        self.policy.write_bytes(self.policy_data)
        self.policy.chmod(0o644)
        self.artifact.write_bytes(self.candidate)
        self.backup=root/('management-helper.previous-'+sha(self.original)[:16])
        self.enterContext(patch.multiple(installer,HELPER=self.helper,POLICY=self.policy,LOCK=self.lock))
        self.enterContext(patch.object(installer,'trusted_parents'))
        self.enterContext(patch.object(installer.os,'fchown'))
        checked=installer.checked_file

        # Preserve real mode, normal-file, link and checksum checks. Ownership
        # only is simulated in a private directory.
        def local_file(path,expected,*,mode=None,limit=1_000_000):
            if mode is not None and stat.S_IMODE(path.lstat().st_mode)!=mode:
                raise ValueError('Test dosyasının izinleri uyuşmuyor.')
            return checked(path,expected,limit=limit)
        self.enterContext(patch.object(installer,'checked_file',side_effect=local_file))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def upgrade(self):
        installer.upgrade_helper(self.artifact,sha(self.candidate),sha(self.original),sha(self.policy_data))

    def test_replacement_keeps_an_exact_non_executable_copy_and_retains_policy(self):
        self.upgrade()
        self.assertEqual(self.helper.read_bytes(),self.candidate)
        self.assertEqual(self.backup.read_bytes(),self.original)
        self.assertEqual(stat.S_IMODE(self.backup.stat().st_mode),0o600)
        self.assertEqual(stat.S_IMODE(self.helper.stat().st_mode),0o755)
        self.assertEqual(self.policy.read_bytes(),self.policy_data)
        with self.assertRaises(ValueError):
            self.upgrade()
        self.assertEqual(self.backup.read_bytes(),self.original)

    def test_changed_artifact_policy_or_active_package_lock_stops_before_backup(self):
        for path,bad in ((self.artifact,b'changed'),(self.policy,b'changed'),(self.lock,b'existing lock')):
            old=path.read_bytes() if path.exists() else None
            path.write_bytes(bad)
            with self.subTest(path=path.name), self.assertRaises(ValueError):
                self.upgrade()
            self.assertEqual(self.helper.read_bytes(),self.original)
            self.assertFalse(self.backup.exists())
            if old is None:
                path.unlink()
            else:
                path.write_bytes(old)

    def test_rejected_symbolic_link_and_interrupted_replace_leave_installed_copy(self):
        redirected=self.artifact.with_name('real-candidate')
        self.artifact.rename(redirected)
        self.artifact.symlink_to(redirected)
        with self.assertRaises(OSError):
            self.upgrade()
        self.assertFalse(self.backup.exists())
        self.artifact.unlink()
        redirected.rename(self.artifact)
        with patch.object(Path,'replace',side_effect=OSError('Kontrollü değiştirme hatası')),self.assertRaises(OSError):
            self.upgrade()
        self.assertEqual(self.helper.read_bytes(),self.original)
        self.assertEqual(self.backup.read_bytes(),self.original)
        self.assertFalse(list(self.helper.parent.glob('.management-helper-*')))
        self.upgrade()
        self.assertEqual(self.helper.read_bytes(),self.candidate)

    def test_private_native_guard_is_not_a_polkit_entry_point(self):
        with (patch('yaver_linux.actions.privileged_packages.os.geteuid',return_value=0),
              patch.dict('yaver_linux.actions.privileged_packages.os.environ',{'PKEXEC_UID':'1000'}),
              patch('yaver_linux.actions.privileged_packages.trusted_system_path') as trust):
            self.assertEqual(_run_native_guard('/run/yaver-linux/native-aaaaaaaa'),1)
        trust.assert_not_called()

    def test_jarvis_and_installer_reject_protocol_2_without_exit_status_support(self):
        content=io.BytesIO(b'#!/usr/bin/python -I\n')
        content.seek(0,io.SEEK_END)
        with ZipFile(content,'w') as archive:
            archive.writestr('protocol-version',b'2')
        self.artifact.write_bytes(content.getvalue())
        with self.assertRaises(PolicyError):
            PackageService._check_helper_protocol(SimpleNamespace(helper=self.artifact))
        with self.assertRaises(ValueError):
            installer.upgrade_helper(self.artifact,sha(content.getvalue()),sha(self.original),sha(self.policy_data))
        self.assertEqual(self.helper.read_bytes(),self.original)
        self.assertFalse(self.backup.exists())
