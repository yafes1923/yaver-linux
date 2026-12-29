"""Offline unit tests for Debian/Ubuntu PackageKit (apt) package flow."""
from __future__ import annotations

import copy
import time
import unittest
from unittest.mock import Mock, patch

from yaver_linux.actions.apt_worker import (
    PK_EXIT_SUCCESS,
    PK_INFO_AVAILABLE,
    PK_INFO_DOWNGRADING,
    PK_INFO_INSTALLED,
    PK_INFO_INSTALLING,
    PK_INFO_OBSOLETING,
    PK_INFO_REMOVING,
    _PackageKitTimeout,
    _format_pk_error,
    _strip_repo_prefix,
    transact,
    validate,
)
from yaver_linux.actions.native_alpm import PackageError, digest
from yaver_linux.agent.app_install import AppInstallService, _package_family, _parse_appstream_output


class FakePackageKitApi:
    def __init__(self, *, backend_name='apt'):
        self._backend = backend_name
        self.installed: dict[str, tuple[str, str, str]] = {}
        self.available: dict[str, tuple[str, str, str]] = {}
        self.sim_rows: list[tuple[int, str, str]] = []
        self.resolve_calls: list[list[str]] = []
        self.sim_calls: list[tuple[str, list[str]]] = []
        self.run_calls: list[tuple[str, list[str]]] = []
        self.resolve_error: Exception | None = None
        self.resolve_behavior = None  # optional callable(names) -> list
        self.run_behavior = None  # callable(op, ids, progress) -> (exit_code, err)

    def backend(self) -> str:
        return self._backend

    def resolve(self, names) -> list[tuple[int, str, str]]:
        name_list = [names] if isinstance(names, str) else list(names)
        self.resolve_calls.append(name_list)
        if self.resolve_behavior is not None:
            return self.resolve_behavior(name_list)
        if self.resolve_error is not None:
            raise self.resolve_error
        rows: list[tuple[int, str, str]] = []
        for name in name_list:
            if name in self.installed:
                ver, arch, repo = self.installed[name]
                rows.append((PK_INFO_INSTALLED, f'{name};{ver};{arch};{repo}', f'{name} installed'))
            if name in self.available:
                ver, arch, repo = self.available[name]
                rows.append((PK_INFO_AVAILABLE, f'{name};{ver};{arch};{repo}', f'{name} available'))
        return rows

    def simulate(self, operation: str, ids: list[str]) -> list[tuple[int, str, str]]:
        self.sim_calls.append((operation, list(ids)))
        return list(self.sim_rows)

    def run(self, operation: str, ids: list[str], progress=None) -> tuple[int, str]:
        self.run_calls.append((operation, list(ids)))
        if self.run_behavior is not None:
            return self.run_behavior(operation, ids, progress)
        return PK_EXIT_SUCCESS, ''


def _make_request(preview: dict, *, issued: float | None = None, review_override: dict | None = None) -> dict:
    review = copy.deepcopy(review_override if review_override is not None else preview['review'])
    return {
        'review': review,
        'digest': digest(review),
        'issued': time.time() if issued is None else issued,
        'nonce': 'a' * 32,
        'backup_override': False,
    }


class AptWorkerValidationTests(unittest.TestCase):
    def test_invalid_names_and_command_injection_rejected(self):
        bad_names = [
            '',
            'a',
            'Kcalc',
            'kcalc;rm -rf /',
            'kcalc --force-yes',
            'kcalc extra',
            '-y',
            '../etc/passwd',
            'x' * 101,
        ]
        for name in bad_names:
            with self.subTest(name=name):
                with self.assertRaises(PackageError):
                    validate('install', name, 'Root', 'system')

    def test_update_operation_and_wrong_scope_rejected(self):
        with self.assertRaises(PackageError) as ctx:
            validate('update', '', 'Root', 'system')
        self.assertIn('desteklenmiyor', str(ctx.exception))
        with self.assertRaises(PackageError):
            validate('install', 'kcalc', 'Root', 'user')
        with self.assertRaises(PackageError):
            validate('install', 'kcalc', 'Bilinmeyen', 'system')

    def test_repo_prefixes_stripped(self):
        self.assertEqual(_strip_repo_prefix('+auto:debian-stable-main'), 'debian-stable-main')
        self.assertEqual(_strip_repo_prefix('+manual:debian-stable-main'), 'debian-stable-main')
        self.assertEqual(_strip_repo_prefix('auto:debian-stable-main'), 'debian-stable-main')
        self.assertEqual(_strip_repo_prefix('manual:debian-stable-main'), 'debian-stable-main')


class AptWorkerErrorFormattingTests(unittest.TestCase):
    def test_error_code_priority_and_detail_truncation(self):
        self.assertIn('Ağ bağlantısı yok', _format_pk_error([(2, 'offline')]))
        self.assertIn('imzasız', _format_pk_error([(5, 'unsigned')]))
        self.assertIn('imzasız', _format_pk_error([(30, 'bad sig')]))
        self.assertIn('imzasız', _format_pk_error([(31, 'untrusted')]))
        self.assertIn('bulunamadı', _format_pk_error([(8, 'missing')]))
        self.assertIn('indirilemedi', _format_pk_error([(10, 'download failed')]))
        self.assertIn('bağımlılıkları çözülemedi', _format_pk_error([(13, 'could not resolve dependencies')]))
        self.assertIn('işlem hatası', _format_pk_error([(16, 'dpkg returned an error code')]))
        self.assertNotIn('kilitli', _format_pk_error([(16, 'dpkg returned an error code')]))
        self.assertIn('iptal edildi', _format_pk_error([(17, 'cancelled')]))
        self.assertIn('Koruma altındaki', _format_pk_error([(20, 'cannot remove system pkg')]))
        self.assertIn('kilitli', _format_pk_error([(26, 'locked')]))

        polkit_msg = _format_pk_error(raw_message='org.freedesktop.PackageKit.Transaction.RefusedByPolicy: not authorized')
        self.assertIn('Polkit', polkit_msg)

        long_detail = _format_pk_error([(16, 'x' * 300)])
        detail_part = long_detail.split('Ayrıntı: ', 1)[1]
        self.assertLessEqual(len(detail_part), 160)


class AptWorkerTransactionTests(unittest.TestCase):
    def _kcalc_api(self) -> FakePackageKitApi:
        api = FakePackageKitApi()
        api.available['kcalc'] = ('4:24.12.0-1', 'amd64', 'debian-stable-main')
        api.sim_rows = [
            (PK_INFO_INSTALLING, 'kcalc;4:24.12.0-1;amd64;manual:debian-stable-main', 'scientific calculator'),
            (PK_INFO_INSTALLING, 'libkcalc-common;4:24.12.0-1;all;auto:debian-stable-main', 'common files'),
        ]
        return api

    def test_preview_batches_resolve_in_single_call_and_never_runs(self):
        api = self._kcalc_api()
        preview = transact('install', 'kcalc', 'Root', api=api)
        self.assertEqual(preview['review']['provider'], 'apt')
        self.assertEqual(preview['review']['changes'][0]['source'], 'debian-stable-main')
        self.assertEqual(preview['review']['changes'][1]['source'], 'debian-stable-main')
        # First resolve asks target, second resolve batches all simulation names in ONE call
        self.assertEqual(len(api.resolve_calls), 2)
        self.assertEqual(set(api.resolve_calls[1]), {'kcalc', 'libkcalc-common'})
        self.assertEqual(api.run_calls, [])

    def test_preview_rejects_on_resolve_failure(self):
        api = self._kcalc_api()
        call_count = {'n': 0}

        def flaky_resolve(names):
            call_count['n'] += 1
            if call_count['n'] == 1:
                return [(PK_INFO_AVAILABLE, 'kcalc;4:24.12.0-1;amd64;debian-stable-main', 'ok')]
            raise PackageError('Resolve başarısız')

        api.resolve_behavior = flaky_resolve
        with self.assertRaises(PackageError):
            transact('install', 'kcalc', 'Root', api=api)
        self.assertEqual(api.run_calls, [])

    def test_remove_with_verify_resolve_error_never_reports_success(self):
        api = FakePackageKitApi()
        api.installed['kcalc'] = ('4:24.12.0-1', 'amd64', 'installed:debian-stable-main')
        api.sim_rows = [(PK_INFO_REMOVING, 'kcalc;4:24.12.0-1;amd64;installed:debian-stable-main', 'calc')]

        preview = transact('remove', 'kcalc', 'Root', api=api)
        self.assertEqual(preview['review']['risk'], 3)

        call_count = {'n': 0}

        def fail_on_verify(names):
            call_count['n'] += 1
            if call_count['n'] <= 2:
                return [(PK_INFO_INSTALLED, 'kcalc;4:24.12.0-1;amd64;installed:debian-stable-main', 'calc')]
            raise PackageError('D-Bus koptu')

        api.resolve_behavior = fail_on_verify
        events = []
        transact('remove', 'kcalc', 'Root', request=_make_request(preview), emit=events.append, api=api)
        result = events[-1]
        self.assertFalse(result['success'])
        self.assertIn('doğrulanamadı', result['text'].lower())

    def test_empty_or_missing_target_install_plan_rejected(self):
        api = self._kcalc_api()
        api.sim_rows = []
        with self.assertRaises(PackageError):
            transact('install', 'kcalc', 'Root', api=api)

        api.sim_rows = [(PK_INFO_INSTALLING, 'other-pkg;1.0;amd64;debian-stable-main', 'other')]
        with self.assertRaises(PackageError):
            transact('install', 'kcalc', 'Root', api=api)

    def test_timeout_queries_real_versions_and_never_claims_no_change(self):
        api = self._kcalc_api()

        def raise_timeout(_op, _ids, _p):
            raise _PackageKitTimeout('İşlem sonucu doğrulanamadı; PackageKit hâlâ çalışıyor olabilir.')

        api.run_behavior = raise_timeout
        preview = transact('install', 'kcalc', 'Root', api=api)
        events = []
        transact('install', 'kcalc', 'Root', request=_make_request(preview), emit=events.append, api=api)
        result = events[-1]
        self.assertFalse(result['success'])
        self.assertIn('PackageKit hâlâ çalışıyor olabilir', result['text'])
        self.assertNotIn('değişiklik görülmedi', result['text'])

    def test_approved_install_verifies_versions(self):
        api = self._kcalc_api()

        def apply_install(_op, _ids, progress):
            if progress:
                progress('kcalc;4:24.12.0-1;amd64;manual:debian-stable-main', 50)
            api.installed['kcalc'] = ('4:24.12.0-1', 'amd64', 'installed:debian-stable-main')
            api.installed['libkcalc-common'] = ('4:24.12.0-1', 'all', 'installed:debian-stable-main')
            return PK_EXIT_SUCCESS, ''

        api.run_behavior = apply_install
        preview = transact('install', 'kcalc', 'Root', api=api)
        events = []
        transact('install', 'kcalc', 'Root', request=_make_request(preview), emit=events.append, api=api)
        self.assertEqual(len(api.run_calls), 1)
        self.assertTrue(events[-1]['success'])
        self.assertFalse(events[-1]['partial'])

    def test_advice_mode_blocks_execution(self):
        api = self._kcalc_api()
        preview = transact('install', 'kcalc', 'Sadece Öneri', api=api)
        with self.assertRaises(PackageError):
            transact('install', 'kcalc', 'Sadece Öneri', request=_make_request(preview), api=api)
        self.assertEqual(api.run_calls, [])

    def test_tampered_digest_and_expired_approval_rejected(self):
        api = self._kcalc_api()
        preview = transact('install', 'kcalc', 'Root', api=api)
        bad_digest = _make_request(preview)
        bad_digest['digest'] = '0' * 64
        with self.assertRaises(PackageError):
            transact('install', 'kcalc', 'Root', request=bad_digest, api=api)

        expired = _make_request(preview, issued=time.time() - 125)
        with self.assertRaises(PackageError):
            transact('install', 'kcalc', 'Root', request=expired, api=api)
        self.assertEqual(api.run_calls, [])

    def test_changed_plan_on_resimulate_emits_review_changed_without_running(self):
        api = self._kcalc_api()
        preview = transact('install', 'kcalc', 'Root', api=api)
        req = _make_request(preview)
        api.sim_rows = [
            (PK_INFO_INSTALLING, 'kcalc;4:24.12.2-1;amd64;manual:debian-stable-main', 'newer'),
            (PK_INFO_INSTALLING, 'libkcalc-common;4:24.12.2-1;all;auto:debian-stable-main', 'common'),
        ]
        events = []
        transact('install', 'kcalc', 'Root', request=req, emit=events.append, api=api)
        self.assertEqual(events[-1]['event'], 'review_changed')
        self.assertEqual(api.run_calls, [])

    def test_install_plan_with_remove_downgrade_or_unknown_code_rejected(self):
        for code, extra_id in (
            (PK_INFO_REMOVING, 'firefox;120.0;amd64;debian-stable-main'),
            (PK_INFO_OBSOLETING, 'oldpkg;1.0;amd64;debian-stable-main'),
            (PK_INFO_DOWNGRADING, 'libssl3;3.0.1;amd64;debian-stable-main'),
            (99, 'mystery;1.0;amd64;debian-stable-main'),
        ):
            with self.subTest(info_code=code):
                api = self._kcalc_api()
                api.sim_rows.append((code, extra_id, 'bad'))
                with self.assertRaises(PackageError):
                    transact('install', 'kcalc', 'Root', api=api)
                self.assertEqual(api.run_calls, [])

    def test_protected_packages_including_dolphin_cascade_rejected(self):
        # Simulate dolphin remove pulling kde-plasma-desktop and kde-standard
        api = FakePackageKitApi()
        api.installed['dolphin'] = ('4:24.12.0-1', 'amd64', 'installed')
        api.sim_rows = [
            (PK_INFO_REMOVING, 'dolphin;4:24.12.0-1;amd64;installed', 'file manager'),
            (PK_INFO_REMOVING, 'kde-plasma-desktop;5:146;amd64;installed', 'meta'),
            (PK_INFO_REMOVING, 'kde-standard;5:146;amd64;installed', 'meta'),
        ]
        with self.assertRaises(PackageError):
            transact('remove', 'dolphin', 'Root', api=api)
        self.assertEqual(api.run_calls, [])

        for pkg in (
            'apt', 'dpkg', 'libc6', 'libc-bin', 'systemd', 'systemd-sysv',
            'bash', 'coreutils', 'login', 'passwd', 'util-linux', 'init',
            'dbus', 'policykit-1', 'pkexec', 'packagekit', 'grub-pc', 'shim-signed',
            'initramfs-tools', 'xwayland', 'pipewire-pulse', 'wireplumber',
            'python3', 'python3-minimal', 'kde-full', 'task-desktop', 'task-kde-desktop',
            'plasma-nm', 'plasma-desktop', 'plasma-workspace', 'kwin-wayland',
            'sddm', 'network-manager', 'sudo', 'polkitd', 'yaver-linux', 'linux-image-amd64',
        ):
            with self.subTest(pkg=pkg):
                p_api = FakePackageKitApi()
                p_api.installed[pkg] = ('1.0', 'amd64', 'installed')
                p_api.sim_rows = [(PK_INFO_REMOVING, f'{pkg};1.0;amd64;installed', 'protected')]
                with self.assertRaises(PackageError):
                    transact('remove', pkg, 'Root', api=p_api)
                self.assertEqual(p_api.run_calls, [])

    def test_polkit_rejection_reports_clear_turkish_without_retry(self):
        api = self._kcalc_api()
        api.run_behavior = lambda _op, _ids, _p: (2, 'org.freedesktop.PackageKit.Transaction.RefusedByPolicy: not authorized')
        preview = transact('install', 'kcalc', 'Root', api=api)
        events = []
        transact('install', 'kcalc', 'Root', request=_make_request(preview), emit=events.append, api=api)
        self.assertEqual(len(api.run_calls), 1)
        result = events[-1]
        self.assertFalse(result['success'])
        self.assertIn('Polkit', result['text'])

    def test_partial_result_reported_as_partial(self):
        api = self._kcalc_api()

        def apply_partial(_op, _ids, _p):
            api.installed['kcalc'] = ('4:24.12.0-1', 'amd64', 'installed')
            return 2, _format_pk_error([(16, 'dpkg interrupted')])

        api.run_behavior = apply_partial
        preview = transact('install', 'kcalc', 'Root', api=api)
        events = []
        transact('install', 'kcalc', 'Root', request=_make_request(preview), emit=events.append, api=api)
        result = events[-1]
        self.assertFalse(result['success'])
        self.assertTrue(result['partial'])

    def test_unverified_version_is_not_success(self):
        api = self._kcalc_api()

        def apply_wrong_version(_op, _ids, _p):
            api.installed['kcalc'] = ('4:24.11.0-1', 'amd64', 'installed')
            return PK_EXIT_SUCCESS, ''

        api.run_behavior = apply_wrong_version
        preview = transact('install', 'kcalc', 'Root', api=api)
        events = []
        transact('install', 'kcalc', 'Root', request=_make_request(preview), emit=events.append, api=api)
        self.assertFalse(events[-1]['success'])

    def test_missing_packagekit_or_non_apt_backend_not_ready(self):
        api = FakePackageKitApi(backend_name='pacman')
        with self.assertRaises(PackageError) as ctx:
            transact('install', 'kcalc', 'Root', api=api)
        self.assertIn('hazır değil; işlem çalıştırılmadı', str(ctx.exception))


class AppInstallDebianAndArchTests(unittest.TestCase):
    def test_parse_appstream_both_c_and_tr_labels(self):
        sample_c = (
            "Identifier: org.gnome.Music\n"
            "Name: Music\n"
            "Summary: Play and organize your music collection\n"
            "Package: gnome-music\n"
            "---\n"
            "Identifier: org.kde.elisa\n"
            "Ad: Elisa\n"
            "Özet: Basit müzik çalar\n"
            "Paket: elisa\n"
        )
        rows = _parse_appstream_output(sample_c)
        self.assertEqual([r['package'] for r in rows], ['gnome-music', 'elisa'])
        self.assertIn('Basit müzik çalar', rows[1]['description'])

    def test_debian_turkish_query_uses_appstream_and_stays_ambiguous(self):
        def fake_run(argv, **kwargs):
            if argv[:2] == ['/usr/bin/apt-cache', 'search']:
                return {'exit_code': 0, 'output': ''}
            if argv[:2] == ['/usr/bin/appstreamcli', 'search']:
                return {
                    'exit_code': 0,
                    'output': (
                        "Name: Müzik\nSummary: GNOME müzik çalar\nPackage: gnome-music\n---\n"
                        "Name: Elisa\nSummary: KDE müzik çalar\nPackage: elisa\n"
                    ),
                }
            if argv[:2] == ['/usr/bin/dpkg-query', '-W']:
                return {'exit_code': 0, 'output': 'install ok installed\t24.12.0-1\n'} if argv[-1] == 'elisa' else {'exit_code': 1, 'output': ''}
            if argv[:2] == ['/usr/bin/apt-cache', 'policy']:
                return {'exit_code': 0, 'output': 'gnome-music:\n  Installed: (none)\n  Candidate: 47.0-1\n'}
            return {'exit_code': 1, 'output': ''}

        svc = AppInstallService()
        real_is_file = type(svc).__module__ and __import__('pathlib').Path.is_file

        def fake_is_file(self_path):
            if str(self_path) == '/usr/bin/pacman':
                return False
            if str(self_path) == '/usr/bin/appstreamcli':
                return True
            return real_is_file(self_path)

        with patch('yaver_linux.setup_info.distro', return_value=('debian', 'Debian GNU/Linux 13')), \
             patch('pathlib.Path.is_file', autospec=True, side_effect=fake_is_file), \
             patch('yaver_linux.agent.app_install.run_safe_argv', side_effect=fake_run):
            res = svc.resolve_package_candidates('müzik çalar')
            self.assertEqual(res['package_manager'], 'apt')
            self.assertTrue(res['ambiguous'])
            self.assertIsNone(res['recommended'])
            pkgs = {c['package']: c for c in res['candidates']}
            self.assertIn('gnome-music', pkgs)
            self.assertTrue(pkgs['elisa']['installed'])

    def test_debian_natural_name_resolution_and_provider_apt(self):
        calls = []

        def fake_run(argv, **kwargs):
            calls.append(list(argv))
            cmd = argv[:2]
            if cmd == ['/usr/bin/apt-cache', 'search']:
                return {
                    'exit_code': 0,
                    'output': 'kcalc - scientific calculator kcalc hesap makinesi\n'
                              'libkcalc-dev - development files for kcalc\n',
                }
            if cmd == ['/usr/bin/dpkg-query', '-W']:
                return {'exit_code': 1, 'output': ''}
            if cmd == ['/usr/bin/apt-cache', 'policy']:
                if argv[-1] != 'kcalc':  # real apt-cache prints nothing for an unknown name
                    return {'exit_code': 0, 'output': ''}
                return {'exit_code': 0, 'output': 'kcalc:\n  Installed: (none)\n  Candidate: 4:24.12.0-1\n'}
            if cmd == ['/usr/bin/apt-cache', 'show']:
                return {
                    'exit_code': 0,
                    'output': 'Package: kcalc\nVersion: 4:24.12.0-1\nSize: 210000\nInstalled-Size: 800\nDepends: libc6\n\n',
                }
            return {'exit_code': 1, 'output': ''}

        pkg_svc = Mock()
        svc = AppInstallService(package_service=pkg_svc, gui_invoke=lambda fn: fn())
        with patch('yaver_linux.agent.app_install._package_family', return_value=('debian', 'Ubuntu 24.04 LTS')), \
             patch('yaver_linux.agent.app_install.run_safe_argv', side_effect=fake_run):
            res = svc.resolve_package_candidates('hesap makinesi kcalc')
            self.assertEqual(res['package_manager'], 'apt')
            self.assertEqual(res['recommended']['package'], 'kcalc')
            self.assertTrue(all(c[0] != '/usr/bin/pacman' for c in calls))

            prep = svc.prepare_secure_install('hesap makinesi kcalc', mode_value='Root')
            self.assertTrue(prep['ok'])
            self.assertEqual(prep['package'], 'kcalc')
            pkg_svc.prepare.assert_called_once_with('install', 'kcalc', 'apt', 'system', direct_polkit=False)

    def _resolve_with(self, query, appstream='', search='', installed=()):
        calls = []

        def fake_run(argv, **kwargs):
            calls.append((list(argv), kwargs))
            if argv[0] == '/usr/bin/appstreamcli':
                return {'exit_code': 0, 'output': appstream}
            if argv[:2] == ['/usr/bin/apt-cache', 'search']:
                return {'exit_code': 0, 'output': search}
            if argv[0] == '/usr/bin/dpkg-query' and argv[-1] in installed:
                return {'exit_code': 0, 'output': 'install ok installed\t1.0\n'}
            return {'exit_code': 1, 'output': ''}

        real_is_file = __import__('pathlib').Path.is_file
        with patch('yaver_linux.agent.app_install._package_family', return_value=('debian', 'Debian 13')), \
             patch('pathlib.Path.is_file', autospec=True,
                   side_effect=lambda p: True if str(p) == '/usr/bin/appstreamcli' else real_is_file(p)), \
             patch('yaver_linux.agent.app_install.run_safe_argv', side_effect=fake_run):
            return AppInstallService().resolve_package_candidates(query), calls

    def test_appstream_is_asked_in_turkish_without_filler_words(self):
        res, calls = self._resolve_with(
            'ofis programı', 'Name: Calligra\nSummary: Ofis\nPackage: calligra\n---\nName: RKWard\nPackage: rkward\n',
            'profisis - protein\n')
        asked = [(a, k) for a, k in calls if a[0] == '/usr/bin/appstreamcli']
        self.assertEqual(asked[0][0][-1], 'ofis')
        self.assertEqual(asked[0][1].get('language'), 'tr')
        self.assertEqual([c['package'] for c in res['candidates']], ['calligra', 'rkward'])
        self.assertIsNone(res['recommended'])
        self.assertTrue(res['ambiguous'])

    def test_unrelated_lone_hit_is_never_recommended(self):
        res, _ = self._resolve_with('telegram', 'Name: QRQ\nSummary: Morse telegraph trainer\nPackage: qrq\n')
        self.assertIsNone(res['recommended'])
        self.assertTrue(res['ambiguous'])
        res, _ = self._resolve_with('ofis', '', 'profisis - protein interaction\n')
        self.assertIsNone(res['recommended'])

    def test_debian_system_update_shows_unsupported_message_and_clears_stale_action_card(self):
        import tempfile
        from pathlib import Path
        from PySide6.QtCore import QCoreApplication
        from yaver_linux.actions.catalog import make_plan
        from yaver_linux.controller import Controller
        from yaver_linux.security import Mode

        QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as td:
            with patch('yaver_linux.audio.conversation.discover_models', return_value={}):
                ctrl = Controller(Path(td), auto_connect=False)
            try:
                # Place a real stale action card before requesting 'sistemi güncelle'
                ctrl._actions.plan = make_plan('disk.usage', {}, Mode.ADVICE)
                ctrl._actions._state = 'Planlandı'
                ctrl._actions._status = 'Eski plan durumu'
                ctrl._actions._output = 'Eski çıktı'
                ctrl._actions._choices = ['a']
                with patch('yaver_linux.agent.app_install._package_family', return_value=('debian', 'Debian 13')), \
                     patch.object(ctrl.packages.worker, 'submit') as submit_mock:
                    self.assertTrue(ctrl.prepareTask('sistemi güncelle'))
                    submit_mock.assert_not_called()
                self.assertIsNone(ctrl._actions.plan)
                self.assertEqual(ctrl._actions._status, '')
                self.assertEqual(ctrl._actions._output, '')
                self.assertEqual(ctrl._actions._choices, [])
                self.assertIn('desteklenmiyor', ctrl.packages.output)
                self.assertIn('Debian/Ubuntu', ctrl.packages.output)
            finally:
                ctrl.close()

    def test_removing_an_inexact_name_asks_instead_of_guessing(self):
        from yaver_linux.controller import Controller
        from yaver_linux.security import PolicyError
        host = Mock(spec=[])
        host._app_install_service = Mock()
        host._app_install_service.resolve_package_candidates.return_value = {
            'installed_package': '', 'recommended': None, 'ambiguous': True,
            'candidates': [{'package': 'juk', 'version': '1', 'description': 'Müzik çalar', 'installed': True, 'repo': 'apt'}],
        }
        with patch('yaver_linux.agent.app_install._package_family', return_value=('debian', 'Debian 13')), \
             self.assertRaisesRegex(PolicyError, 'juk'):
            Controller._resolve_natural_package(host, 'package.remove', {'package': 'müzik çalar'})
        host._app_install_service.resolve_package_candidates.assert_called_once_with('müzik çalar')

    def test_package_family_prefers_pacman_when_present_or_arch(self):
        real_is_file = __import__('pathlib').Path.is_file

        def with_pacman(self_path):
            if str(self_path) == '/usr/bin/pacman':
                return True
            return real_is_file(self_path)

        with patch('yaver_linux.setup_info.distro', return_value=('debian', 'Debian 13')), \
             patch('pathlib.Path.is_file', autospec=True, side_effect=with_pacman):
            self.assertEqual(_package_family()[0], 'arch')

    def test_arch_path_unchanged(self):
        calls = []

        def fake_run(argv, **kwargs):
            calls.append(list(argv))
            if argv[:2] == ['/usr/bin/pacman', '-Q']:
                return {'exit_code': 1, 'output': ''}
            if argv[:2] == ['/usr/bin/pacman', '-Ss']:
                return {'exit_code': 0, 'output': 'extra/kcalc 24.12.0-1\n    Scientific Calculator\n'}
            return {'exit_code': 1, 'output': ''}

        svc = AppInstallService()
        with patch('yaver_linux.agent.app_install._package_family', return_value=('arch', 'CachyOS')), \
             patch('yaver_linux.agent.app_install.run_safe_argv', side_effect=fake_run):
            res = svc.resolve_package_candidates('kcalc')
            self.assertEqual(res['package_manager'], 'pacman')
            self.assertTrue(any(c[0] == '/usr/bin/pacman' for c in calls))
            self.assertTrue(all(c[0] not in ('/usr/bin/apt-cache', '/usr/bin/dpkg-query') for c in calls))


if __name__ == '__main__':
    unittest.main()
