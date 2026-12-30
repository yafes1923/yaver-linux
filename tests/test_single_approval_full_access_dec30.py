"""Tests for single-approval rule in Full Access (Mode.ROOT) — 30 Dec 2026.

Covers:
1. apt direct_polkit policy (kruler install risk 2; kruler remove risk 3 single item;
   kmousetool+kdeaccessibility remove risk 3 two items; critical packages) in Root vs Advice mode.
2. Zero-approval trap in apt_worker: when Polkit says password would NOT be asked
   (auth_admin_keep cache / permissive rule) or when the check fails, api.run MUST NOT run
   and PackageService MUST return to 'Onay bekliyor' (single-button approval). Card-button
   approval omits direct_polkit and proceeds without the check.
3. AppInstallService apt install/remove paths pass direct_polkit=True in Root mode.
4. TaskActionCard / is_critical_action_review separation for routine vs critical/ambiguous actions.
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from yaver_linux.actions import apt_worker
from yaver_linux.actions.catalog import is_critical_action_review
from yaver_linux.actions.native_alpm import digest
from yaver_linux.actions.package_policy import is_routine_polkit_package_review
from yaver_linux.actions.packages import PackageService
from yaver_linux.agent.app_install import AppInstallService
from yaver_linux.security import Mode


_APP = QApplication.instance() or QApplication([])


def _kruler_install_review(mode: str = 'Root') -> dict:
    return {
        'operation': 'install',
        'package': 'kruler',
        'mode': mode,
        'provider': 'apt',
        'scope': 'system',
        'risk': 2,
        'backup_note': 'PackageKit (apt) güvenli işlem; otomatik sistem snapshot alınmaz.',
        'changes': [
            {
                'name': 'kruler',
                'id': 'kruler;4:24.12.0-1;amd64;debian-trixie-main',
                'old': '',
                'new': '4:24.12.0-1',
                'source': 'debian-trixie-main',
                'operation': 'install',
                'download': 0,
                'installed_size': 0,
            }
        ],
    }


def _kruler_remove_review(mode: str = 'Root') -> dict:
    return {
        'operation': 'remove',
        'package': 'kruler',
        'mode': mode,
        'provider': 'apt',
        'scope': 'system',
        'risk': 3,
        'backup_note': 'PackageKit (apt) güvenli işlem; otomatik sistem snapshot alınmaz.',
        'changes': [
            {
                'name': 'kruler',
                'id': 'kruler;4:24.12.0-1;amd64;debian-trixie-main',
                'old': '4:24.12.0-1',
                'new': '',
                'source': 'debian-trixie-main',
                'operation': 'remove',
                'download': 0,
                'installed_size': 0,
            }
        ],
    }


def _multi_remove_review(mode: str = 'Root') -> dict:
    return {
        'operation': 'remove',
        'package': 'kmousetool',
        'mode': mode,
        'provider': 'apt',
        'scope': 'system',
        'risk': 3,
        'backup_note': 'PackageKit (apt) güvenli işlem; otomatik sistem snapshot alınmaz.',
        'changes': [
            {
                'name': 'kdeaccessibility',
                'id': 'kdeaccessibility;4:24.12.0-1;all;debian-trixie-main',
                'old': '4:24.12.0-1',
                'new': '',
                'source': 'debian-trixie-main',
                'operation': 'remove',
                'download': 0,
                'installed_size': 0,
            },
            {
                'name': 'kmousetool',
                'id': 'kmousetool;4:24.12.0-1;amd64;debian-trixie-main',
                'old': '4:24.12.0-1',
                'new': '',
                'source': 'debian-trixie-main',
                'operation': 'remove',
                'download': 0,
                'installed_size': 0,
            },
        ],
    }


def _critical_review(pkg: str, operation: str = 'remove', mode: str = 'Root') -> dict:
    return {
        'operation': operation,
        'package': pkg,
        'mode': mode,
        'provider': 'apt',
        'scope': 'system',
        'risk': 3,
        'backup_note': 'PackageKit (apt) güvenli işlem; otomatik sistem snapshot alınmaz.',
        'changes': [
            {
                'name': pkg,
                'id': f'{pkg};1.0;amd64;debian-trixie-main',
                'old': '1.0' if operation == 'remove' else '',
                'new': '' if operation == 'remove' else '1.0',
                'source': 'debian-trixie-main',
                'operation': operation,
                'download': 0,
                'installed_size': 0,
            }
        ],
    }


def _approval_count(review: dict, mode_value: str) -> int:
    """Count total approvals required: 1 = direct Polkit password only, 2 = card button + Polkit, 0 = blocked in Advice."""
    if mode_value != 'Root':
        return 0
    if is_routine_polkit_package_review(review, mode_value=mode_value, source='user'):
        return 1
    return 2


class _FakeWorker(QObject):
    result = Signal(dict)
    failed = Signal(str)

    def submit(self, data, timeout=30000):
        return True

    def cancel(self):
        pass

    def close(self):
        pass


class _FakePackageKitApi:
    def __init__(self, operation: str, pkg: str, version: str = '4:24.12.0-1', *, polkit_result=(True, ''), polkit_exc=None):
        self.operation = operation
        self.pkg = pkg
        self.version = version
        self.pkg_id = f'{pkg};{version};amd64;debian-trixie-main'
        self.polkit_result = polkit_result
        self.polkit_exc = polkit_exc
        self.polkit_checks = 0
        self.run_calls = 0
        self.installed = (operation == 'remove')

    def backend(self):
        return 'apt'

    def resolve(self, names):
        rows = []
        for n in names:
            if n == self.pkg:
                code = apt_worker.PK_INFO_INSTALLED if self.installed else apt_worker.PK_INFO_AVAILABLE
                rows.append((code, self.pkg_id, f'{n} summary'))
        return rows

    def simulate(self, operation, ids):
        code = apt_worker.PK_INFO_INSTALLING if operation == 'install' else apt_worker.PK_INFO_REMOVING
        return [(code, self.pkg_id, f'{self.pkg} summary')]

    def check_polkit_will_prompt(self, operation):
        self.polkit_checks += 1
        if self.polkit_exc is not None:
            raise self.polkit_exc
        return self.polkit_result

    def run(self, operation, ids, progress=None):
        self.run_calls += 1
        self.installed = (operation == 'install')
        return apt_worker.PK_EXIT_SUCCESS, ''


class TestSingleApprovalFullAccessDec30(unittest.TestCase):
    def test_approval_counts_root_vs_advice(self):
        kruler_inst_root = _kruler_install_review('Root')
        kruler_rem_root = _kruler_remove_review('Root')
        multi_rem_root = _multi_remove_review('Root')
        systemd_rem_root = _critical_review('systemd', 'remove', 'Root')
        sudo_inst_root = _critical_review('sudo', 'install', 'Root')

        # Root mode counts
        self.assertEqual(_approval_count(kruler_inst_root, 'Root'), 1)
        self.assertEqual(kruler_rem_root['risk'], 3)  # risk number MUST stay 3
        self.assertEqual(_approval_count(kruler_rem_root, 'Root'), 1)
        self.assertEqual(_approval_count(multi_rem_root, 'Root'), 2)
        self.assertEqual(_approval_count(systemd_rem_root, 'Root'), 2)
        self.assertEqual(_approval_count(sudo_inst_root, 'Root'), 2)

        # Advice mode never proceeds directly
        for rev in (
            _kruler_install_review('Sadece Öneri'),
            _kruler_remove_review('Sadece Öneri'),
            _multi_remove_review('Sadece Öneri'),
            _critical_review('systemd', 'remove', 'Sadece Öneri'),
        ):
            self.assertFalse(is_routine_polkit_package_review(rev, mode_value='Sadece Öneri'))

        # Install that removes another package MUST stay 2 approvals
        inst_removes_other = _kruler_install_review('Root')
        inst_removes_other['changes'].append({
            'name': 'other-pkg',
            'id': 'other-pkg;1.0;amd64;debian-trixie-main',
            'old': '1.0',
            'new': '',
            'source': 'debian-trixie-main',
            'operation': 'remove',
            'download': 0,
            'installed_size': 0,
        })
        self.assertEqual(_approval_count(inst_removes_other, 'Root'), 2)

    def test_zero_approval_trap_blocks_when_cached_or_check_fails(self):
        # 1. Explicit user request + exact name match -> proceeds even if password is cached
        api_cached = _FakePackageKitApi(
            'install', 'kruler',
            polkit_result=(False, 'Yetki zaten hatırlanıyor veya parolasız geçiyor.'),
        )
        preview = apt_worker.transact('install', 'kruler', 'Root', api=api_cached)
        req_direct = {
            'review': preview['review'],
            'digest': preview['digest'],
            'issued': time.time(),
            'nonce': 'a' * 32,
            'backup_override': False,
            'direct_polkit': True,
            'user_initiated': True,
            'exact_match': True,
        }
        events_cached = []
        apt_worker.transact('install', 'kruler', 'Root', request=req_direct, emit=events_cached.append, api=api_cached)
        self.assertEqual(api_cached.polkit_checks, 0)
        self.assertEqual(api_cached.run_calls, 1)
        self.assertTrue(events_cached[-1]['success'])

        # 2. Non-user source or guessed name -> non-interactive Polkit check MUST run and block when cached/failing
        req_non_user = {**req_direct, 'user_initiated': False}
        api_non_user = _FakePackageKitApi(
            'install', 'kruler',
            polkit_result=(False, 'Yetki zaten hatırlanıyor veya parolasız geçiyor.'),
        )
        events = []
        apt_worker.transact('install', 'kruler', 'Root', request=req_non_user, emit=events.append, api=api_non_user)
        self.assertEqual(api_non_user.polkit_checks, 1)
        self.assertEqual(api_non_user.run_calls, 0)
        self.assertEqual(events[-1]['event'], 'auth_required')

        # 3. Polkit check fails (raises exception) on non-user request -> MUST NOT start
        api_fail = _FakePackageKitApi('install', 'kruler', polkit_exc=RuntimeError('dbus error'))
        events_fail = []
        apt_worker.transact('install', 'kruler', 'Root', request=req_non_user, emit=events_fail.append, api=api_fail)
        self.assertEqual(api_fail.polkit_checks, 1)
        self.assertEqual(api_fail.run_calls, 0)
        self.assertEqual(events_fail[-1]['event'], 'auth_required')

        # 4. Missing checker on API for non-user request -> fail closed
        class _NoCheckApi(_FakePackageKitApi):
            check_polkit_will_prompt = None

        api_nocheck = _NoCheckApi('install', 'kruler')
        events_nocheck = []
        apt_worker.transact('install', 'kruler', 'Root', request=req_non_user, emit=events_nocheck.append, api=api_nocheck)
        self.assertEqual(api_nocheck.run_calls, 0)
        self.assertEqual(events_nocheck[-1]['event'], 'auth_required')

        # 5. Non-user path when Polkit WILL prompt -> runs
        api_prompt = _FakePackageKitApi('install', 'kruler', polkit_result=(True, ''))
        events_ok = []
        apt_worker.transact('install', 'kruler', 'Root', request=req_non_user, emit=events_ok.append, api=api_prompt)
        self.assertEqual(api_prompt.polkit_checks, 1)
        self.assertEqual(api_prompt.run_calls, 1)
        self.assertEqual(events_ok[-1]['event'], 'result')
        self.assertTrue(events_ok[-1]['success'])

        # 5. Card-button approval (no direct_polkit key) -> does NOT require check
        api_card = _FakePackageKitApi(
            'install', 'kruler',
            polkit_result=(False, 'Yetki hatırlanıyor'),
        )
        req_card = {
            'review': preview['review'],
            'digest': preview['digest'],
            'issued': time.time(),
            'nonce': 'b' * 32,
            'backup_override': False,
        }
        events_card = []
        apt_worker.transact('install', 'kruler', 'Root', request=req_card, emit=events_card.append, api=api_card)
        self.assertEqual(api_card.polkit_checks, 0)
        self.assertEqual(api_card.run_calls, 1)
        self.assertEqual(events_card[-1]['event'], 'result')
        self.assertTrue(events_card[-1]['success'])

    def test_package_service_direct_polkit_and_auth_required_fallback(self):
        worker = _FakeWorker()
        svc = PackageService(worker=worker, presence=lambda: True)
        svc.set_mode(Mode.ROOT)
        captured_requests = []

        def fake_start(prog, args):
            captured_requests.append(dict(svc._request))

        with patch.object(svc.process, 'start', side_effect=fake_start):
            self.assertTrue(svc.prepare(
                'install', 'kruler', 'apt', 'system',
                direct_polkit=True, user_initiated=True, exact_match=True, source='user',
            ))
            review = _kruler_install_review('Root')
            worker.result.emit({'review': review, 'digest': digest(review), 'meta': {'manager': 'apt (PackageKit)'}})

        self.assertEqual(len(captured_requests), 1)
        self.assertTrue(captured_requests[0].get('direct_polkit'))
        self.assertEqual(svc.state, 'Sistem yetkilendirmesi bekleniyor')
        self.assertTrue(svc.busy)

        # Simulate apt_worker emitting auth_required and exiting 0
        svc._event({'event': 'auth_required', 'text': 'Karttan onayla.'})
        svc._ended(0)
        self.assertFalse(svc.busy)
        self.assertEqual(svc.state, 'Onay bekliyor')
        self.assertTrue(svc.canApprove)
        self.assertEqual(svc.review['package'], 'kruler')

        # Card-button approval MUST omit direct_polkit
        with patch.object(svc.process, 'start', side_effect=fake_start):
            svc.approve(False, '', svc.reviewDigest)
        self.assertEqual(len(captured_requests), 2)
        self.assertNotIn('direct_polkit', captured_requests[1])
        svc.close()

    def test_app_install_apt_remove_passes_direct_polkit_in_root(self):
        pkg_svc = Mock()
        svc = AppInstallService(package_service=pkg_svc, gui_invoke=lambda fn: fn())

        def fake_run(argv, **kwargs):
            if argv[:2] == ['/usr/bin/dpkg-query', '-W']:
                return {'exit_code': 0, 'output': 'install ok installed\t4:24.12.0-1\n'}
            if argv[:2] == ['/usr/bin/apt-cache', 'rdepends']:
                return {'exit_code': 0, 'output': ''}
            return {'exit_code': 1, 'output': ''}

        with patch('yaver_linux.agent.app_install._package_family', return_value=('debian', 'Debian 13')), \
             patch('yaver_linux.agent.app_install.run_safe_argv', side_effect=fake_run):
            res = svc._prepare_debian_uninstall('kruler', 'kruler', 'Debian 13', 'Root')
        self.assertTrue(res['ok'])
        pkg_svc.prepare.assert_called_once_with('remove', 'kruler', 'apt', 'system', direct_polkit=True)

    def test_task_action_card_routine_vs_critical_classification(self):
        routine_open = {
            'id': 'p1',
            'action': 'desktop.open',
            'title': 'Uygulama aç',
            'mode': 'Root',
            'riskNumber': 1,
            'command': '/usr/bin/kruler',  # Wait: /usr/bin/ must be checked!
        }
        # Note: /usr path is explicitly treated as critical by spec ("/etc, /usr, /boot değişikliği")
        self.assertTrue(is_critical_action_review(routine_open, 'Root', source='user'))

        routine_safe = {
            'id': 'p2',
            'action': 'desktop.open',
            'title': 'Uygulama aç',
            'mode': 'Root',
            'riskNumber': 1,
            'command': 'kruler',
            'files': 'Kullanıcı uygulaması',
            'services': 'Servis değişikliği yok',
        }
        self.assertFalse(is_critical_action_review(routine_safe, 'Root', source='user'))
        self.assertTrue(is_critical_action_review(routine_safe, 'Sadece Öneri', source='user'))

        critical_cases = [
            {**routine_safe, 'riskNumber': 3},
            {**routine_safe, 'files': '/etc/fstab'},
            {**routine_safe, 'files': '/boot/grub/grub.cfg'},
            {**routine_safe, 'command': 'rm -rf ~/test'},
            {**routine_safe, 'command': 'sudo visudo'},
            {**routine_safe, 'title': 'Muhafız ayarı'},
            {**routine_safe, 'note': 'ekran görüntüsü dışarı gönder'},
            {**routine_safe, 'note': 'parola ve api key'},
            {**routine_safe, 'title': 'Ödeme sayfası'},
            {**routine_safe, 'title': 'Okunamayan düğme'},
            {**routine_safe, 'note': 'Geri alınamaz işlem'},
            {**routine_safe, 'action': 'unknown.action'},
            {'id': 'w1', 'action': 'workflow', 'mode': 'Root', 'riskNumber': 1, 'review': {'recipient': 'Ahmet', 'text': 'selam'}},
            {},
        ]
        for case in critical_cases:
            self.assertTrue(is_critical_action_review(case, 'Root', source='user'), msg=f'Should be critical: {case}')

        qml = (ROOT / 'src/yaver_linux/ui/TaskActionCard.qml').read_text(encoding='utf-8')
        self.assertIn('backend.actions.requiresSecondDialog', qml)
        self.assertIn('backend.desktopTasks.requiresSecondDialog', qml)
        self.assertIn('actionConsent.planId === backend.actions.preview.id', qml)
        self.assertIn('workflowConsent.planId === backend.desktopTasks.plan.id', qml)


if __name__ == '__main__':
    unittest.main()
