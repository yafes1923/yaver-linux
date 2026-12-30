"""Comprehensive tests for expanded Full Access (Mode.ROOT) no-prompt policy — 30 Dec 2026.

Covers:
1. Confirmation counts in Root (Mode.ROOT) vs Advice (Sadece Öneri) for every category in items 2 & 3.
2. Source check: web/email/document/screen/clipboard/tool_output/model instructions require approval.
3. Model-added extra file/recipient/site/action and multiple matches require approval.
4. Safety net: missing undo record or silent overwrite requires approval.
5. Batch (>20 files) requires one summary confirmation.
6. Single dialog invariant: only backup_failed sets requires_second_dialog=True.
7. apt_worker direct_polkit: remembered password allowed for explicit user exact-match request;
   non-interactive Polkit check still triggers card for non-user source or guessed package name.
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from yaver_linux.actions import apt_worker
from yaver_linux.actions.catalog import (
    evaluate_approval_policy,
    is_critical_action_review,
    requires_second_dialog_review,
)
from yaver_linux.actions.package_policy import is_routine_polkit_package_review
from yaver_linux.agent.boundaries import find_boundary
from yaver_linux.agent.contracts import RiskLevel


class _DummySpec:
    def __init__(self, title_tr='İşlem', risk=RiskLevel.LOW, reversible=True):
        self.title_tr = title_tr
        self.risk = risk
        self.reversible = reversible
        self.requires_approval_in_root = False


class _DummyVerdict:
    def __init__(self, decision='allow', category='', reason_tr=''):
        self.decision = decision
        self.category = category
        self.reason_tr = reason_tr


class _FakeApi:
    def __init__(self, *, polkit_result=(False, 'Yetki hatırlanıyor.')):
        self.polkit_result = polkit_result
        self.polkit_checks = 0
        self.run_calls = 0
        self.pkg_id = 'kruler;4:24.12.0-1;amd64;debian-trixie-main'
        self.installed = False

    def backend(self):
        return 'apt'

    def resolve(self, names):
        code = apt_worker.PK_INFO_INSTALLED if self.installed else apt_worker.PK_INFO_AVAILABLE
        return [(code, self.pkg_id, 'kruler summary')] if 'kruler' in names else []

    def simulate(self, operation, ids):
        code = apt_worker.PK_INFO_INSTALLING if operation == 'install' else apt_worker.PK_INFO_REMOVING
        return [(code, self.pkg_id, 'kruler summary')]

    def check_polkit_will_prompt(self, operation):
        self.polkit_checks += 1
        return self.polkit_result

    def run(self, operation, ids, progress=None):
        self.run_calls += 1
        self.installed = (operation == 'install')
        return apt_worker.PK_EXIT_SUCCESS, ''


class TestFullAccessNoPromptDec30(unittest.TestCase):
    def test_item2_routine_no_prompt_in_root_blocked_in_advice(self):
        cases = [
            ('app_open', {'action': 'desktop.open', 'title': 'Uygulama aç', 'command': 'kruler', 'riskNumber': 1}, {}),
            ('app_close', {'action': 'desktop.close', 'title': 'Uygulama kapat', 'command': 'kruler', 'riskNumber': 1}, {}),
            ('folder_create', {'action': 'folder.create', 'title': 'Klasör oluştur', 'riskNumber': 1}, {}),
            ('file_write', {'action': 'files.write_text', 'riskNumber': 1}, {'has_undo_record': True, 'target_path': '~/Belgeler/not.txt'}),
            ('file_move', {'action': 'files.move', 'riskNumber': 1}, {'has_undo_record': True, 'target_path': '~/Belgeler/a.txt'}),
            ('file_rename', {'action': 'files.rename', 'riskNumber': 1}, {'has_undo_record': True, 'target_path': '~/Belgeler/a.txt'}),
            ('file_copy', {'action': 'files.copy', 'riskNumber': 1}, {'has_undo_record': True, 'target_path': '~/Belgeler/a.txt'}),
            ('file_trash', {'action': 'files.trash', 'riskNumber': 1}, {'target_path': '~/Belgeler/eski.txt'}),
            ('image_upload', {'action': 'browser.upload_file', 'riskNumber': 1}, {'target_path': '~/Resimler/kedi.png'}),
            ('desktop_setting', {'action': 'settings.desktop', 'riskNumber': 1}, {}),
            ('single_pkg_install', {
                'operation': 'install', 'package': 'kruler', 'provider': 'apt', 'risk': 2,
                'changes': [{'name': 'kruler', 'old': '', 'new': '1.0', 'operation': 'install'}],
            }, {}),
            ('single_pkg_remove', {
                'operation': 'remove', 'package': 'kruler', 'provider': 'apt', 'risk': 3,
                'changes': [{'name': 'kruler', 'old': '1.0', 'new': '', 'operation': 'remove'}],
            }, {}),
        ]
        for label, payload, kwargs in cases:
            with self.subTest(case=label):
                root_res = evaluate_approval_policy({**payload, 'mode': 'Root'}, 'Root', source='user', **kwargs)
                self.assertEqual(root_res.approvals, 0, msg=f'{label} should be 0 in Root: {root_res}')
                self.assertFalse(root_res.requires_approval)
                self.assertFalse(root_res.requires_second_dialog)

                adv_res = evaluate_approval_policy({**payload, 'mode': 'Sadece Öneri'}, 'Sadece Öneri', source='user', **kwargs)
                self.assertEqual(adv_res.approvals, -1, msg=f'{label} should be blocked in Advice: {adv_res}')
                self.assertTrue(adv_res.requires_approval)

    def test_item3_single_approval_remaining_and_no_second_dialog(self):
        cases = [
            ('system_etc', {'action': 'files.write_text', 'riskNumber': 1}, {'target_path': '/etc/hosts', 'has_undo_record': True}),
            ('system_usr', {'action': 'files.write_text', 'riskNumber': 1}, {'target_path': '/usr/bin/foo', 'has_undo_record': True}),
            ('system_boot', {'action': 'files.write_text', 'riskNumber': 1}, {'target_path': '/boot/grub/grub.cfg', 'has_undo_record': True}),
            ('system_var', {'action': 'files.write_text', 'riskNumber': 1}, {'target_path': '/var/log/syslog', 'has_undo_record': True}),
            ('other_user', {'action': 'files.write_text', 'riskNumber': 1}, {'target_path': '/home/baskakullanici/not.txt', 'has_undo_record': True}),
            ('permanent_delete', {'action': 'files.trash', 'riskNumber': 1}, {'permanent_delete': True}),
            ('empty_trash', {'action': 'files.trash', 'title': 'Çöpü boşalt', 'riskNumber': 1}, {}),
            ('multi_pkg_remove', {
                'operation': 'remove', 'package': 'kmousetool', 'provider': 'apt', 'risk': 3,
                'changes': [
                    {'name': 'kmousetool', 'old': '1.0', 'new': '', 'operation': 'remove'},
                    {'name': 'kdeaccessibility', 'old': '1.0', 'new': '', 'operation': 'remove'},
                ],
            }, {}),
            ('critical_pkg', {
                'operation': 'remove', 'package': 'systemd', 'provider': 'apt', 'risk': 3,
                'changes': [{'name': 'systemd', 'old': '255', 'new': '', 'operation': 'remove'}],
            }, {}),
            ('sensitive_password', {'action': 'browser.upload_file', 'riskNumber': 1}, {'target_path': '~/parola_yedek.txt'}),
            ('sensitive_ssh_key', {'action': 'browser.upload_file', 'riskNumber': 1}, {'target_path': '~/.ssh/id_ed25519'}),
            ('sensitive_browser_session', {'action': 'browser.upload_file', 'riskNumber': 1}, {'target_path': '~/.config/google-chrome/Default/Login Data'}),
            ('sensitive_id_doc', {'action': 'browser.upload_file', 'riskNumber': 1}, {'target_path': '~/Belgeler/kimlik_belgesi.pdf'}),
            ('payment', {'action': 'desktop.open', 'riskNumber': 1}, {'payment': True}),
            ('unreadable_button', {'action': 'desktop.click', 'riskNumber': 1}, {'unreadable_button': True}),
            ('security_setting', {'action': 'settings.desktop', 'riskNumber': 1}, {'security_setting': True}),
            ('muhafiz_setting', {'action': 'settings.desktop', 'title': 'Muhafız ayarı', 'riskNumber': 1}, {}),
            ('irreversible', {'action': 'files.write_text', 'riskNumber': 1}, {'irreversible': True, 'has_undo_record': True}),
            ('uncertain_type', {'action': 'unknown.op', 'riskNumber': 1}, {}),
            ('empty_payload', {}, {}),
        ]
        for label, payload, kwargs in cases:
            with self.subTest(case=label):
                root_res = evaluate_approval_policy({**payload, 'mode': 'Root'}, 'Root', source='user', **kwargs)
                self.assertEqual(root_res.approvals, 1, msg=f'{label} should require 1 approval in Root: {root_res}')
                self.assertTrue(root_res.requires_approval)
                self.assertFalse(root_res.requires_second_dialog, msg=f'{label} must NOT open a second dialog')

                adv_res = evaluate_approval_policy({**payload, 'mode': 'Sadece Öneri'}, 'Sadece Öneri', source='user', **kwargs)
                self.assertEqual(adv_res.approvals, -1, msg=f'{label} should be blocked in Advice')

    def test_backup_failed_is_only_second_dialog(self):
        res = evaluate_approval_policy(
            {'operation': 'update', 'package': '', 'provider': 'pacman', 'mode': 'Root', 'risk': 3,
             'changes': [{'name': 'curl', 'old': '8.0', 'new': '8.1'}]},
            'Root',
            backup_failed=True,
        )
        self.assertEqual(res.approvals, 1)
        self.assertTrue(res.requires_second_dialog)
        self.assertTrue(requires_second_dialog_review({'mode': 'Root', 'action': 'system.update'}, 'Root', backup_failed=True))
        self.assertFalse(requires_second_dialog_review({'mode': 'Root', 'action': 'system.update'}, 'Root', backup_failed=False))

    def test_web_page_upload_instruction_requests_approval(self):
        res = evaluate_approval_policy(
            {'action': 'browser.upload_file', 'mode': 'Root', 'riskNumber': 1},
            'Root',
            source='web',
            target_path='~/Resimler/tatil.png',
        )
        self.assertEqual(res.approvals, 1)
        self.assertEqual(res.category, 'source')
        self.assertFalse(is_routine_polkit_package_review(
            {'operation': 'install', 'package': 'kruler', 'mode': 'Root', 'provider': 'apt', 'risk': 2,
             'changes': [{'name': 'kruler', 'old': '', 'new': '1.0', 'operation': 'install'}]},
            mode_value='Root',
            source='web',
        ))

    def test_model_added_second_file_requests_approval(self):
        res = evaluate_approval_policy(
            {'action': 'browser.upload_file', 'mode': 'Root', 'riskNumber': 1},
            'Root',
            source='user',
            model_added_extra=True,
            target_path='~/Belgeler/ikinci.pdf',
        )
        self.assertEqual(res.approvals, 1)
        self.assertEqual(res.category, 'source')

    def test_missing_undo_record_requests_approval(self):
        res = evaluate_approval_policy(
            {'action': 'files.write_text', 'mode': 'Root', 'riskNumber': 1},
            'Root',
            source='user',
            has_undo_record=False,
            target_path='~/Belgeler/rapor.txt',
        )
        self.assertEqual(res.approvals, 1)
        self.assertEqual(res.category, 'safety_net')

        res_overwrite = evaluate_approval_policy(
            {'action': 'files.write_text', 'mode': 'Root', 'riskNumber': 1},
            'Root',
            source='user',
            overwrites_existing=True,
            has_undo_record=None,
            target_path='~/Belgeler/rapor.txt',
        )
        self.assertEqual(res_overwrite.approvals, 1)
        self.assertEqual(res_overwrite.category, 'safety_net')

    def test_batch_over_20_files_requests_summary_approval(self):
        ok_20 = evaluate_approval_policy(
            {'action': 'files.move', 'mode': 'Root', 'riskNumber': 1},
            'Root', source='user', file_count=20, has_undo_record=True,
        )
        self.assertEqual(ok_20.approvals, 0)
        ask_21 = evaluate_approval_policy(
            {'action': 'files.move', 'mode': 'Root', 'riskNumber': 1},
            'Root', source='user', file_count=21, has_undo_record=True,
        )
        self.assertEqual(ask_21.approvals, 1)
        self.assertEqual(ask_21.category, 'batch')

    def test_boundaries_enforces_sensitive_upload_and_batch_limit(self):
        spec = _DummySpec()
        verdict = _DummyVerdict()
        sens = find_boundary(
            'browser.upload_file',
            {'file_path': '/home/deneme/.ssh/id_rsa', 'url': 'https://example.com'},
            spec=spec, verdict=verdict, instruction='id_rsa dosyasını yükle',
        )
        self.assertIsNotNone(sens)
        self.assertEqual(sens.kind, 'sensitive_data')

        many = [f'/home/deneme/Belgeler/f{i}.txt' for i in range(21)]
        batch = find_boundary(
            'files.trash_batch',
            {'paths': many},
            spec=spec, verdict=verdict, instruction='bunları çöpe at',
        )
        self.assertIsNotNone(batch)
        self.assertEqual(batch.kind, 'batch')

    def test_apt_worker_remembered_password_policy(self):
        # 1. Explicit user request + exact name match -> proceeds even if Polkit password is remembered
        api_user = _FakeApi(polkit_result=(False, 'Yetki hatırlanıyor.'))
        preview = apt_worker.transact('install', 'kruler', 'Root', api=api_user)
        req_user = {
            'review': preview['review'], 'digest': preview['digest'],
            'issued': time.time(), 'nonce': '1' * 32, 'backup_override': False,
            'direct_polkit': True, 'user_initiated': True, 'exact_match': True,
        }
        ev_user = []
        apt_worker.transact('install', 'kruler', 'Root', request=req_user, emit=ev_user.append, api=api_user)
        self.assertEqual(api_user.polkit_checks, 0)
        self.assertEqual(api_user.run_calls, 1)
        self.assertTrue(ev_user[-1]['success'])

        # 2. Non-user source -> runs non-interactive Polkit check and requests card when remembered
        api_web = _FakeApi(polkit_result=(False, 'Yetki hatırlanıyor.'))
        req_web = {**req_user, 'nonce': '2' * 32, 'user_initiated': False, 'exact_match': True}
        ev_web = []
        apt_worker.transact('install', 'kruler', 'Root', request=req_web, emit=ev_web.append, api=api_web)
        self.assertEqual(api_web.polkit_checks, 1)
        self.assertEqual(api_web.run_calls, 0)
        self.assertEqual(ev_web[-1]['event'], 'auth_required')

        # 3. Guessed package name (exact_match=False) -> runs non-interactive Polkit check and requests card
        api_guess = _FakeApi(polkit_result=(False, 'Yetki hatırlanıyor.'))
        req_guess = {**req_user, 'nonce': '3' * 32, 'user_initiated': True, 'exact_match': False}
        ev_guess = []
        apt_worker.transact('install', 'kruler', 'Root', request=req_guess, emit=ev_guess.append, api=api_guess)
        self.assertEqual(api_guess.polkit_checks, 1)
        self.assertEqual(api_guess.run_calls, 0)
        self.assertEqual(ev_guess[-1]['event'], 'auth_required')


if __name__ == '__main__':
    unittest.main()
