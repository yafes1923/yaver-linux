"""TDD regression tests for Yaver Linux real-usage quality, summary, speed,
Root update approval simplification, and pre-update Snapper/Limine safety.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from PySide6.QtCore import QCoreApplication

from yaver_linux.actions.native_alpm import digest
from yaver_linux.actions.package_policy import apply_review, make_review
from yaver_linux.actions.package_worker import backup_inventory, inspect_backup_readiness
from yaver_linux.actions.packages import PackageService
from yaver_linux.actions.privileged_packages import snapshot as privileged_snapshot
from yaver_linux.actions.recovery import Mount, restore_preflight
from yaver_linux.network import news_agenda, news_feeds, research_policy as policy
from yaver_linux.security import Mode, PolicyError


def _pkg_change(name='mesa', old='25.0-1', new='25.1-1', op='update'):
    return {
        'name': name,
        'old': old,
        'new': new,
        'source': 'cachyos-extra-v3',
        'operation': op,
        'download': 1024 * 1024,
        'installed_size': 2 * 1024 * 1024,
    }


class _FakeJob:
    def __init__(self):
        self.result = SimpleNamespace(connect=lambda *a: None)
        self.failed = SimpleNamespace(connect=lambda *a: None)

    def submit(self, *a, **kw):
        return True

    def cancel(self):
        pass


class NewsQualitySummaryAndNoiseCleanupTests(unittest.TestCase):
    def test_v_prefixed_version_numbers_ground_cleanly_in_linux_news(self):
        # Linux headlines often say "v6.18" or "v1.39.1" while Turkish prose writes "6.18" / "1.39.1".
        self.assertIn('number:6.18', policy._numbers('Linux v6.18 released with scheduler updates'))
        self.assertIn('number:1.39.1', policy._numbers('Intel Linux NPU Driver v1.39.1 Released'))
        pages = [
            dict(
                id='S1',
                url='https://www.phoronix.com/news/linux-v6-18',
                title='Linux v6.18 Released',
                text='Linux v6.18 released with scheduler and Btrfs improvements.',
                published='2026-11-21T08:00:00+00:00',
                publisher_name='Phoronix',
                primary=False,
            )
        ]
        raw = json.dumps({
            'claims': [{
                'id': 'C1',
                'text': 'Phoronix haberine göre Linux 6.18 zamanlayıcı ve Btrfs iyileştirmeleriyle yayımlandı.',
                'support': ['S1.1'],
            }],
            'conclusion': '',
            'uncertainty': '',
        }, ensure_ascii=False)
        claims, rejected = policy.grounded(raw, pages, {'news_scope': 'linux'})
        self.assertEqual(len(claims), 1)
        self.assertNotIn('unsupported_number', rejected)

    def test_linux_news_has_diverse_sources_and_multi_item_summary_without_inline_domains_or_rss_jargon(self):
        # TOPIC_SOURCES['linux'] should include gaming coverage in addition to kernel/distros/desktop.
        linux_ids = {row[0] for row in news_feeds.TOPIC_SOURCES['linux']}
        self.assertIn('gamingonlinux', linux_ids)

        # Natural Turkish attribution with words between publisher and verb must be accepted.
        pages = [
            dict(id='S1', url='https://www.phoronix.com/news/1', title='Intel NPU',
                 text='Intel Linux NPU Driver 1.39.1 released with Nova Lake support.',
                 published='2026-11-21T10:00:00+00:00', publisher_name='Phoronix', from_publisher_feed=True),
            dict(id='S2', url='https://lwn.net/Articles/1108817/', title='Vim Classic 8.3.1',
                 text='Vim Classic 8.3.1 has been released with bug fixes.',
                 published='2026-11-20T14:00:00+00:00', publisher_name='LWN.net', from_publisher_feed=True),
            dict(id='S3', url='https://www.gamingonlinux.com/2026/11/fedora-epic', title='Epic Launcher Fedora',
                 text='Epic Games Launcher preview now runs across Fedora Linux.',
                 published='2026-11-20T11:00:00+00:00', publisher_name='GamingOnLinux', from_publisher_feed=True),
        ]
        claims = [
            dict(id='C1', text='Phoronix’te yer alan habere göre Intel Linux NPU sürücüsü 1.39.1 Nova Lake desteğiyle yayımlandı.',
                 support=[dict(source='S1', quote=pages[0]['text'])]),
            dict(id='C2', text='LWN.net’in paylaştığı duyuruda Vim Classic 8.3.1 hata düzeltmeleriyle çıktı.',
                 support=[dict(source='S2', quote=pages[1]['text'])]),
            dict(id='C3', text='GamingOnLinux’un aktardığına göre Epic Games Launcher önizlemesi Fedora Linux üzerinde çalışıyor.',
                 support=[dict(source='S3', quote=pages[2]['text'])]),
        ]
        accepted, rejected = news_agenda.filter_claims(claims, pages, 'linux')
        self.assertEqual(len(accepted), 3, f'Unexpected rejections: {rejected}')

        plan = news_agenda.direct_plan('linux dünyasında ne var')
        rendered = policy.render(accepted, pages, plan=plan, query='linux dünyasında ne var')
        # Short news bullet lists must NOT auto-append a repetitive Özet section by default.
        self.assertNotIn('**Özet:**', rendered)
        # When the user explicitly asks for a summary, render includes exactly one Özet block.
        rendered_with_summary = policy.render(accepted, pages, plan=plan, query='linux dünyasında ne var, özetle')
        self.assertIn('**Özet:**', rendered_with_summary)
        self.assertEqual(rendered_with_summary.count('Özet:'), 1)
        # Must NOT leak raw inline domain links or technical RSS/internal jargon!
        for banned in (
            'RSS başlık ve özetleriyle sınırlı',
            'Kaynak makalelerin tam metnine erişilemedi',
            'Grounding',
            'Unsupported number',
            'Draft recovery',
            'Gerçekleşti',
            '[phoronix.com](',
            '[lwn.net](',
            '[gamingonlinux.com](',
        ):
            self.assertNotIn(banned, rendered)
        # Still honest about summary-only scope in natural Turkish!
        self.assertIn('kısa özetlerine', rendered)

    def test_short_release_answer_does_not_force_summary_and_existing_summary_is_not_duplicated(self):
        pages = [dict(id='S1', url='https://www.python.org/downloads/', title='Download Python',
                      text='Latest Python 3 Release - Python 3.15.2 released October 25, 2026.',
                      published='2026-10-25', primary=True)]
        claims = [dict(id='C1', text='Python’un güncel kararlı sürümü 3.15.2 (25 Ekim 2026).',
                       support=[dict(source='S1', quote=pages[0]['text'])])]
        rendered = policy.render(claims, pages, plan={'risk': 'release', 'time': 'now'}, query='python son sürüm kaç')
        self.assertNotIn('Özet:', rendered)

        # Short comparisons omit redundant Özet by default; when explicitly requested with an
        # existing "Özet:" prefix, render must never emit two Özet blocks.
        comp_claims = [
            dict(id='C1', text='KeePassXC kasayı yerel dosyada saklar.', support=[dict(source='S1', quote='a')]),
            dict(id='C2', text='Bitwarden uçtan uca şifreli bulut eşitlemesi sunar.', support=[dict(source='S1', quote='b')]),
        ]
        comp_pages = [dict(id='S1', url='https://example.org/sec', title='Security', text='a b', primary=True)]
        comp_plan = {'comparison': {'options': ['KeePassXC', 'Bitwarden'], 'criteria': []}}
        rendered_short = policy.render(
            comp_claims, comp_pages, plan=comp_plan,
            query='keepassxc mi bitwarden mı güvenli',
            conclusion='Çevrimdışı yerel kontrol önceliğinse KeePassXC, çoklu cihaz bulut eşitlemesi önceliğinse Bitwarden daha uygun.',
            summary='Özet: Çevrimdışı yerel kontrol için KeePassXC, bulut eşitlemesi için Bitwarden öne çıkıyor.',
        )
        self.assertEqual(rendered_short.count('Özet:'), 0)
        rendered_once = policy.render(
            comp_claims, comp_pages, plan=comp_plan,
            query='keepassxc mi bitwarden mı güvenli, özetle',
            conclusion='Çevrimdışı yerel kontrol önceliğinse KeePassXC, çoklu cihaz bulut eşitlemesi önceliğinse Bitwarden daha uygun.',
            summary='Özet: Çevrimdışı yerel kontrol için KeePassXC, bulut eşitlemesi için Bitwarden öne çıkıyor.',
        )
        self.assertEqual(rendered_once.count('Özet:'), 1)

    def test_open_set_comparison_can_approve_grounded_conditional_recommendation_and_summary(self):
        plan = dict(
            query='best graphics card 2026 GPU benchmark',
            user_query='en iyi ekran kartı hangisi',
            risk='general',
            time='none',
            focus=dict(need='comparison', dimensions=['4K oyun performansı', 'Fiyat-performans']),
            comparison=dict(
                options=['GeForce RTX 5090', 'Radeon RX 9070 XT'],
                official_sites=['nvidia.com', 'amd.com'],
                language='en',
                open_set=True,
                criteria=[
                    dict(priority='requested', requires=['measurement', 'independent'], terms='4K gaming fps', supplement=''),
                    dict(priority='key', requires=['independent'], terms='price MSRP value', supplement=''),
                ],
            ),
        )
        pages = [
            dict(id='S1', url='https://www.tomshardware.com/reviews/gpu-hierarchy,4388.html', title='GPU Hierarchy',
                 text='4K Ultra FPS: GeForce RTX 5090 124.8 FPS ($1999), Radeon RX 9070 XT 65.8 FPS ($599).',
                 published='2026-10-15', primary=False),
        ]
        claims = [
            dict(id='C1', text='Tom’s Hardware 4K Ultra testinde GeForce RTX 5090 124.8 FPS, Radeon RX 9070 XT ise 65.8 FPS veriyor.',
                 support=[dict(source='S1', quote=pages[0]['text'])]),
            dict(id='C2', text='Aynı tabloda GeForce RTX 5090 1999 dolar, Radeon RX 9070 XT ise 599 dolar etiketle listeleniyor.',
                 support=[dict(source='S1', quote=pages[0]['text'])]),
        ]
        conclusion = 'En yüksek 4K oyun performansı önceliğinse GeForce RTX 5090, fiyat-performans önceliğinse Radeon RX 9070 XT daha uygun.'
        review = dict(
            answers_question=True,
            supported=['C1', 'C2'],
            contradicted=[],
            irrelevant=[],
            insufficient=[],
            conclusion_supported=False,
            conditional_recommendation=True,
            conclusion_basis=[1, 2],
            gap='Güç tüketimi ölçümü yer almıyor.',
            coverage=[
                dict(status='answered', basis='matched_measurement', claims=['C1'],
                     evidence=[dict(claim='C1', source='S1', kind='benchmark', options=[1, 2],
                                    independent=True, comparable=True, current=True)]),
                dict(status='partial', basis='direct', claims=['C2'],
                     evidence=[dict(claim='C2', source='S1', kind='review', options=[1, 2],
                                    independent=True, current=True)]),
            ],
        )
        accepted, counts = policy.reviewed(json.dumps(review), claims, plan, pages, conclusion=conclusion)
        self.assertIn('conditional_recommendation', counts)
        self.assertEqual(counts['conditional_recommendation']['text'], conclusion)

        rendered = policy.render(
            accepted, pages, plan=plan,
            uncertainty=counts['gap'],
            conclusion=counts['conditional_recommendation']['text'],
            query='en iyi ekran kartı hangisi',
            coverage=counts['coverage'],
        )
        self.assertTrue(rendered.startswith(conclusion))
        self.assertIn('GeForce RTX 5090', rendered)
        self.assertIn('Radeon RX 9070 XT', rendered)
        self.assertNotIn('**Sınır:**', rendered)


class RootUpdateApprovalAndSnapshotSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_package_operations_do_not_require_typed_text_while_preserving_risk_digest_and_mode_gates(self):
        service = PackageService(worker=_FakeJob(), presence=lambda: True)
        try:
            service.set_mode(Mode.ROOT)
            # 1. Root system update touching critical packages (linux-cachyos, mesa) -> risk=3 preserved, NO typed text!
            upd_review = make_review('update', '', 'Root', [_pkg_change('linux-cachyos', '6.12-1', '6.12-2')])
            self.assertEqual(upd_review['risk'], 3)
            service.prepare('update')
            service._preview({'review': upd_review, 'digest': digest(upd_review), 'fresh': True, 'backup': 'Snapper hazır'})
            self.assertTrue(service.canApprove)
            self.assertFalse(service.requiresTypedConfirmation)
            self.assertNotIn('hedefi yazarak', service.describe())
            with patch.object(service, '_trusted'), patch.object(service, '_check_helper_protocol'), patch.object(service.process, 'start') as start:
                service.approve(False, '', service.reviewDigest)
                start.assert_called_once()
                self.assertEqual(service._request['digest'], service.reviewDigest)

            # Changed digest STILL invalidates approval!
            service._busy = False
            service._state = 'Onay bekliyor'
            with patch.object(service, '_trusted'), patch.object(service, '_check_helper_protocol'), patch.object(service.process, 'start') as start:
                service.approve(False, '', 'stale-digest-000')
                start.assert_not_called()
            self.assertIn('değişti', service.output)

            # 2. Root package install touching a risk=3 dependency (e.g. firefox + mesa) -> risk=3 warning preserved, NO typed text!
            inst_review = make_review('install', 'firefox', 'Root', [
                _pkg_change('firefox', '', '161.0-1', op='install'),
                _pkg_change('mesa', '26.1-1', '26.1-2', op='install'),
            ])
            self.assertEqual(inst_review['risk'], 3)
            service.prepare('install', 'firefox')
            service._preview({'review': inst_review, 'digest': digest(inst_review), 'fresh': True})
            self.assertTrue(service.canApprove)
            self.assertFalse(service.requiresTypedConfirmation)
            inst_desc = service.describe()
            self.assertIn('Kritik sistem', inst_desc)
            self.assertNotIn('hedefi yazarak', inst_desc)
            with patch.object(service, '_trusted'), patch.object(service, '_check_helper_protocol'), patch.object(service.process, 'start') as start:
                service.approve(False, '', service.reviewDigest)
                start.assert_called_once()

            # 3. Root package remove (even risk=3) -> risk=3 warning preserved, NO typed text, still goes through Polkit helper!
            service._busy = False
            rem_review = make_review('remove', 'limine', 'Root', [_pkg_change('limine', '9.0-1', '', op='remove')])
            self.assertEqual(rem_review['risk'], 3)
            service.prepare('remove', 'limine')
            service._preview({'review': rem_review, 'digest': digest(rem_review), 'fresh': True})
            self.assertTrue(service.canApprove)
            self.assertFalse(service.requiresTypedConfirmation)
            self.assertIn('Kritik sistem', service.describe())
            self.assertNotIn('hedefi yazarak', service.describe())
            with patch.object(service, '_trusted'), patch.object(service, '_check_helper_protocol'), patch.object(service.process, 'start') as start:
                service.approve(False, '', service.reviewDigest)
                start.assert_called_once()

            # 4. Sadece Öneri mode STILL blocks canApprove and approve()!
            service._busy = False
            service.set_mode(Mode.ADVICE)
            adv_review = make_review('install', 'firefox', 'Sadece Öneri', [_pkg_change('firefox', '', '161.0-1', op='install')])
            service.prepare('install', 'firefox')
            service._preview({'review': adv_review, 'digest': digest(adv_review), 'fresh': True})
            self.assertFalse(service.canApprove)
            with patch.object(service, '_trusted'), patch.object(service, '_check_helper_protocol'), patch.object(service.process, 'start') as start:
                service.approve(False, '', service.reviewDigest)
                start.assert_not_called()
        finally:
            service.close()

    def test_unprivileged_backup_inventory_reads_snapper_dbus_and_limine_without_root_dir_error(self):
        # Simulates real CachyOS system where /.snapshots is root-only (0750) while
        # snapper list-configs, findmnt, /etc/default/limine, and limine-snapper-sync.service are readable.
        def fake_run(cmd, **kw):
            if cmd[:2] == ['/usr/bin/findmnt', '-n']:
                target = cmd[-1]
                if target == '/':
                    return SimpleNamespace(returncode=0, stdout='btrfs /dev/nvme0n1p2[/@]\n')
                if target == '/home':
                    return SimpleNamespace(returncode=0, stdout='btrfs /dev/nvme0n1p2[/@home]\n')
                if target == '/boot':
                    return SimpleNamespace(returncode=0, stdout='vfat /dev/nvme0n1p1\n')
            if cmd[:2] == ['/usr/bin/snapper', 'list-configs']:
                return SimpleNamespace(returncode=0, stdout='Config │ Subvolume\n───────┼──────────\nhome   │ /home\nroot   │ /\n')
            if cmd[:2] == ['/usr/bin/systemctl', 'is-active']:
                return SimpleNamespace(returncode=0, stdout='active\n')
            return SimpleNamespace(returncode=1, stdout='')

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            limine_def = root / 'limine'
            limine_def.write_text('ESP_PATH="/boot"\nBOOT_ORDER="*, *lts, *fallback, Snapshots"\n', encoding='utf-8')
            limine_sync = root / 'limine-snapper-sync'
            limine_sync.write_text('#!/bin/sh\n', encoding='utf-8')
            info = inspect_backup_readiness(
                runner=fake_run,
                limine_default=limine_def,
                limine_sync_bin=limine_sync,
                snapper_bin=limine_sync,
            )
            self.assertTrue(info['snapper_root_ok'])
            self.assertTrue(info['btrfs_root'])
            self.assertEqual(info['root_subvolume'], '/@')
            self.assertEqual(info['boot_fstype'], 'vfat')
            self.assertTrue(info['home_separate'])
            self.assertTrue(info['limine_sync_active'])
            text = backup_inventory(
                runner=fake_run,
                limine_default=limine_def,
                limine_sync_bin=limine_sync,
                snapper_bin=limine_sync,
            )
            self.assertNotIn('Snapper yapılandırması veya son snapshot okunamadı', text)
            self.assertIn('Snapper', text)
            self.assertIn('Limine', text)
            self.assertIn('/boot', text)
            self.assertIn('/home', text)

    def test_privileged_snapshot_verifies_subvolume_and_limine_entry_and_blocks_update_on_failure(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = root / 'snapper-root'
            cfg.write_text('SUBVOLUME="/"\nFSTYPE="btrfs"\n', encoding='utf-8')
            snaps = root / 'snapshots'
            (snaps / '584' / 'snapshot').mkdir(parents=True)
            (snaps / '584' / 'info.xml').write_text('<snapshot><num>584</num><type>single</type></snapshot>', encoding='utf-8')
            limine_conf = root / 'limine.conf'
            (root/'vmlinuz').write_bytes(b'kernel')
            (root/'initramfs').write_bytes(b'initramfs')
            limine_conf.write_text('/Snapshots\n//584 // 2026-11-21\nkernel_path: boot():/vmlinuz\n'
                                   'module_path: boot():/initramfs\nkernel_cmdline: rootflags=subvol=/@/.snapshots/584/snapshot\n',
                                   encoding='utf-8')
            limine_sync_bin = root / 'limine-snapper-sync'
            limine_sync_bin.write_text('#!/bin/sh\n', encoding='utf-8')

            def fake_run(cmd, **kw):
                if cmd[0] == '/usr/bin/findmnt':
                    target = cmd[-1]
                    if target == '/':
                        return SimpleNamespace(returncode=0, stdout='btrfs /dev/nvme0n1p2[/@]\n')
                    if target == '/boot':
                        return SimpleNamespace(returncode=0, stdout='vfat /dev/nvme0n1p1\n')
                    if target == '/home':
                        return SimpleNamespace(returncode=0, stdout='btrfs /dev/nvme0n1p2[/@home]\n')
                if cmd[0] == '/usr/bin/snapper':
                    return SimpleNamespace(returncode=0, stdout='584\n')
                if cmd[0] == '/usr/bin/systemctl':
                    return SimpleNamespace(returncode=0, stdout='active\n')
                return SimpleNamespace(returncode=0, stdout='')

            # Case 1: Snapshot + Limine boot entry both verified!
            ok_res = privileged_snapshot(
                config_path=cfg,
                snapshots_dir=snaps,
                limine_conf=limine_conf,
                limine_sync_bin=limine_sync_bin,
                runner=fake_run,
                verify_owner=False,
                wait_seconds=0.05,
            )
            self.assertTrue(ok_res['ok'])
            self.assertEqual(ok_res['snapshot_id'], 584)
            self.assertEqual(ok_res['subvolume'], '/@')
            self.assertTrue(ok_res['limine_verified'])

            # Case 2: apply_review emits snapshot_verified and includes snapshot ID + recovery info in final result!
            review = make_review('update', '', 'Root', [_pkg_change('mesa')])
            req = {'review': review, 'digest': digest(review), 'issued': 100.0, 'nonce': 'b' * 32, 'backup_override': False}
            adapter = Mock()
            adapter.prepare.return_value = review['changes']
            adapter.verify.return_value = True
            events = []
            outcome = apply_review(adapter, req, lambda: ok_res, events.append, clock=lambda: 101.0)
            self.assertEqual(outcome, 'completed')
            self.assertTrue(any(e.get('event') == 'snapshot_verified' and e.get('snapshot_id') == 584 for e in events))
            final_text = events[-1]['text']
            self.assertIn('#584', final_text)
            self.assertIn('Limine', final_text)
            self.assertIn('/home', final_text)

            # Case 3: Snapshot created, BUT Limine entry missing in /boot/limine.conf -> MUST NOT auto-update!
            limine_conf.write_text('/CachyOS\n  protocol: linux\n', encoding='utf-8')
            fail_res = privileged_snapshot(
                config_path=cfg,
                snapshots_dir=snaps,
                limine_conf=limine_conf,
                limine_sync_bin=limine_sync_bin,
                runner=fake_run,
                verify_owner=False,
                wait_seconds=0.05,
            )
            self.assertFalse(fail_res['ok'])
            self.assertFalse(fail_res['limine_verified'])
            self.assertIn('Limine', fail_res['reason'])

            adapter2 = Mock()
            adapter2.prepare.return_value = review['changes']
            events2 = []
            outcome2 = apply_review(adapter2, req, lambda: fail_res, events2.append, clock=lambda: 101.0)
            self.assertEqual(outcome2, 'backup_failed')
            adapter2.commit.assert_not_called()
            self.assertIn('Limine', events2[-1]['text'])

    def test_restore_preflight_distinguishes_limine_snapshot_boot_from_permanent_rollback(self):
        mounts = [
            Mount('/', '/dev/nvme0n1p2', 'btrfs', '/@'),
            Mount('/home', '/dev/nvme0n1p2', 'btrfs', '/@home'),
            Mount('/boot', '/dev/nvme0n1p1', 'vfat', '/boot'),
        ]
        plan = restore_preflight(584, {584}, mounts, config='root')
        self.assertFalse(plan['allowed_to_execute'])
        self.assertIn('boot_vs_rollback', plan)
        self.assertIn('Limine', plan['boot_vs_rollback'])
        self.assertIn('rollback', plan['boot_vs_rollback'].lower())


if __name__ == '__main__':
    unittest.main()
