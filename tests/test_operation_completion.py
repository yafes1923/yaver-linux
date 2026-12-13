import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QProcess

from yaver_linux.actions.package_policy import apply_review, make_review, package_result
from yaver_linux.actions.native_alpm import digest
from yaver_linux.actions.packages import PackageService
from yaver_linux.actions.privileged_packages import _native_guard, _native_post, _limine_has_snapshot, _find_root_config, prepare_snapshot
from yaver_linux.actions.store import TaskStore
from yaver_linux.actions.transaction_log import TransactionLog, native_snapshot_id
from yaver_linux.memory_store import MemoryStore


def change(name='alpha'):
    return dict(name=name,old='1.0',new='1.1',source='extra',operation='install',download=0,installed_size=1,identity='')


def snapshot(folder,number,kind,pre=0):
    path=folder/str(number)
    (path/'snapshot').mkdir(parents=True)
    (path/'info.xml').write_text(f'<snapshot><num>{number}</num><type>{kind}</type><pre_num>{pre}</pre_num></snapshot>')


class PackageCompletionTests(unittest.TestCase):
    def test_only_true_completion_or_sealed_receipt_settles_once(self):
        from yaver_linux.security import Mode
        app=QCoreApplication.instance() or QCoreApplication([])
        with patch.object(PackageService,'_check_helper_protocol'),patch.object(PackageService,'_trusted'):
            service=PackageService(presence=lambda:True)
            service.set_mode(Mode.ROOT)
            service.worker.submit=Mock(return_value=True)
            service.process.start=Mock()
            service.prepare('update')
            review=make_review('update','','Root',[change()])
            service._preview({'review':review,'digest':digest(review)})
            service.approve(False,'',service.reviewDigest)
            messages=[]
            service.finished.connect(messages.append)
            service._event({'event':'committing'})
            service._event({'event':'progress','percent':100})
            self.assertTrue(service.active)
            self.assertFalse(service.cancel())
            result=dict(event='result',success=True,text='Doğrulanmış sonuç',protocol=2,exit_code=0,worker_pid=64201)
            service._event(result)
            self.assertFalse(messages)
            with patch.object(service,'_read_outcome',return_value=result),patch.object(service,'_worker_exited',side_effect=[False,True]):
                service._poll_receipt()
                self.assertTrue(service.active)
                service._poll_receipt()
            service._ended(0,QProcess.ExitStatus.NormalExit)
            service._event(result)
            self.assertEqual(messages,['Doğrulanmış sonuç'])
            self.assertFalse(service.active)
            self.assertEqual(service.review,{})
            service.close()

    def test_detached_worker_remains_active_after_waiter_exit(self):
        app=QCoreApplication.instance() or QCoreApplication([])
        service=PackageService()
        service._busy=True
        with patch.object(service,'_detached_running',return_value=True):
            service._ended(1,QProcess.ExitStatus.CrashExit)
        self.assertTrue(service.active)
        with patch.object(service,'_detached_running',return_value=False):
            service._poll_receipt()
        self.assertEqual(service.state,'Başarısız')
        self.assertFalse(service.active)
        service.close()

    def test_major_update_cannot_override_required_protection(self):
        review=make_review('update','','Root',[change()])
        adapter=Mock()
        adapter.prepare.return_value=review['changes']
        req=dict(review=review,digest=digest(review),issued=100,nonce='a'*32,backup_override=True)
        events=[]
        self.assertEqual(apply_review(adapter,req,lambda:{'ok':False,'reason':'Snapshot oluşturulamadı.'},
                                      events.append,clock=lambda:101),'backup_failed')
        adapter.commit.assert_not_called()
        self.assertEqual(events[-1]['text'],'Snapshot oluşturulamadı.')

    def test_verified_versions_snapshot_pair_reboot_and_partial_are_distinct(self):
        review=make_review('update','','Root',[change(),change('bravo')])
        native=dict(ok=True,native=True,after=lambda _:dict(snapshot_id=622,post_snapshot_id=623,
                    snapshot_verified=True,limine_verified=True))
        log=dict(completed=True,hook_failed=False,reboot=True,warnings=['Bir uyarı'])
        good=package_result(review,native,{'alpha':'1.1','bravo':'1.1'},log,duration=5)
        self.assertTrue(good['success'])
        self.assertEqual(good['updated'],2)
        for evidence in ('#622','#623','Limine','Sistem yeniden başlatmayı önerdi','5.0 sn.','1.0 → 1.1'):
            self.assertIn(evidence,good['text'])
        partial=package_result(review,native,{'alpha':'1.1','bravo':'1.0'},dict(log,completed=False),error='Kanca hatası')
        self.assertTrue(partial['partial'])
        self.assertFalse(partial['success'])
        self.assertEqual(partial['updated'],1)
        failed=package_result(review,native,{'alpha':'1.0','bravo':'1.0'},dict(log,completed=False),error='Kanca hatası')
        self.assertFalse(failed['partial'])
        self.assertFalse(failed['success'])
        self.assertEqual(failed['updated'],0)

    def test_snapper_root_configuration_is_selected_by_subvolume(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            (root/'home').write_text('SUBVOLUME="/home"\n')
            (root/'system').write_text('SUBVOLUME="/"\n')
            with patch('yaver_linux.actions.privileged_packages.trusted_system_path'):
                self.assertEqual(_find_root_config(root).name,'system')
                (root/'also-system').write_text('SUBVOLUME="/"\n')
                from yaver_linux.actions.native_alpm import PackageError
                with self.assertRaises(PackageError):
                    _find_root_config(root)

    def test_working_native_integration_adds_guard_and_masks_post_hook_without_running_snapper(self):
        with tempfile.TemporaryDirectory() as td:
            workspace=Path(td)
            adapter=Mock()
            with (patch('yaver_linux.actions.privileged_packages._find_root_config',return_value=Path('/etc/snapper/configs/root')),
                  patch('yaver_linux.actions.privileged_packages.trusted_system_path'),
                  patch('yaver_linux.actions.privileged_packages.subprocess.run') as run,
                  patch('yaver_linux.actions.privileged_packages._native_hooks',
                        return_value={'pre':'05-snap-pac-pre.hook','post_hooks':['zz-snap-pac-post.hook']}),
                  patch('yaver_linux.actions.privileged_packages._snapshot_ids',return_value={620,621}),
                  patch('yaver_linux.actions.privileged_packages._effective_hooks',return_value={}),
                  patch('yaver_linux.actions.privileged_packages.checkpoint',return_value=[1,2,3]),
                  patch('yaver_linux.actions.privileged_packages.snapshot') as fallback):
                run.return_value=Mock(returncode=0,stdout='btrfs\n')
                result=prepare_snapshot(adapter,Path('/usr/lib/yaver-linux/management-helper'),workspace)
                self.assertTrue(result['ok'] and result['native'])
                self.assertEqual(result['post_snapshot_id'],0)
                self.assertEqual(result['masked_post_hooks'],['zz-snap-pac-post.hook'])
                fallback.assert_not_called()
                adapter.add_hook_dir.assert_called_once_with(workspace/'hooks')
            masked=workspace/'hooks'/'zz-snap-pac-post.hook'
            self.assertTrue(masked.is_symlink())
            self.assertEqual(os.readlink(masked),'/dev/null')
            guards=[p for p in (workspace/'hooks').iterdir() if not p.is_symlink()]
            self.assertEqual(len(guards),1)
            guard=guards[0]
            self.assertGreater(guard.name,'05-snap-pac-pre.hook')
            self.assertIn('When = PreTransaction',guard.read_text())
            self.assertIn('AbortOnFail',guard.read_text())

    def test_single_pre_update_snapshot_never_creates_post_snapshot_and_rejects_unexpected_post(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            old=621
            snapshot(root,old,'pre')
            snapshot(root,622,'pre')
            log=root/'pacman.log'
            log.write_text('[now] [ALPM-SCRIPTLET] ==> root: 622\n')
            with patch('yaver_linux.actions.transaction_log.trusted_system_path'):
                marker=[log.stat().st_dev,log.stat().st_ino,0]
                ident=native_snapshot_id(marker,log)
            self.assertEqual(ident,622)
            self.assertTrue(_native_guard(root,root/'missing.conf',old,0)['reason'])
            with patch.object(Path,'is_file',return_value=False):
                native=_native_guard(root,root/'missing.conf',old,ident)
            self.assertTrue(native['snapshot_verified'])
            import json
            (root/'pre.json').write_text(json.dumps(native))
            # Exactly ONE pre-update snapshot (622), ZERO post-update snapshots -> succeeds!
            post_res=_native_post(root,root,True)
            self.assertEqual(post_res['snapshot_id'],622)
            self.assertEqual(post_res['post_snapshot_id'],0)
            self.assertEqual(post_res['reason'],'')
            # If an unexpected post-update snapshot appears, _native_post flags the regression!
            snapshot(root,623,'post',622)
            bad_res=_native_post(root,root,True)
            self.assertEqual(bad_res['post_snapshot_id'],0)
            self.assertIn('Beklenmeyen son snapshot',bad_res['reason'])

    def test_fallback_snapshot_masks_overlapping_snap_pac_hooks_and_creates_only_one_snapshot(self):
        with tempfile.TemporaryDirectory() as td:
            workspace=Path(td)/'ws'
            workspace.mkdir()
            snaps=Path(td)/'snaps'
            snaps.mkdir()
            hooks_src=Path(td)/'sys_hooks'
            hooks_src.mkdir()
            pre_hook=hooks_src/'05-snap-pac-pre.hook'
            post_hook=hooks_src/'zz-snap-pac-post.hook'
            pre_hook.write_text('Exec = /usr/share/libalpm/scripts/snap-pac pre\n')
            post_hook.write_text('Exec = /usr/share/libalpm/scripts/snap-pac post\n')
            snapshot(snaps,700,'single')
            adapter=Mock()
            with (patch('yaver_linux.actions.privileged_packages._find_root_config',return_value=Path('/etc/snapper/configs/root')),
                  patch('yaver_linux.actions.privileged_packages.trusted_system_path'),
                  patch('yaver_linux.actions.privileged_packages.subprocess.run') as run,
                  patch('yaver_linux.actions.privileged_packages._native_hooks',return_value={}),
                  patch('yaver_linux.actions.privileged_packages._snapshot_ids',return_value={700}),
                  patch('yaver_linux.actions.privileged_packages._effective_hooks',
                        return_value={'05-snap-pac-pre.hook':pre_hook,'zz-snap-pac-post.hook':post_hook}),
                  patch('yaver_linux.actions.privileged_packages.snapshot',
                        return_value={'ok':True,'snapshot_id':700,'limine_present':False,'limine_verified':False}) as fallback):
                run.return_value=Mock(returncode=0,stdout='btrfs\n')
                result=prepare_snapshot(adapter,Path('/usr/lib/yaver-linux/management-helper'),workspace)
                self.assertTrue(result['ok'])
                self.assertEqual(result['snapshot_id'],700)
                self.assertEqual(result['post_snapshot_id'],0)
                fallback.assert_called_once()
                # Both overlapping snap-pac hooks are masked to /dev/null!
                self.assertEqual(os.readlink(workspace/'hooks'/'05-snap-pac-pre.hook'),'/dev/null')
                self.assertEqual(os.readlink(workspace/'hooks'/'zz-snap-pac-post.hook'),'/dev/null')
                # Running the post-transaction check NEVER invokes snapper to create a post snapshot!
                run.reset_mock()
                after_res=result['after'](True)
                self.assertEqual(after_res.get('post_snapshot_id'),0)
                self.assertNotIn('reason',after_res)
                run.assert_not_called()

    def test_limine_entry_requires_matching_subvolume_and_existing_artifacts(self):
        import hashlib
        from yaver_linux.actions.privileged_packages import _guard_hook_name
        from yaver_linux.actions.package_policy import package_result
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            conf=root/'limine.conf'
            conf.write_text('/Snapshots\n//622\n kernel_path: $boot():/kernel\n module_path: boot():/initrd\n'
                            ' kernel_cmdline: rootflags=subvol=/@/.snapshots/622/snapshot\n')
            self.assertFalse(_limine_has_snapshot(conf,622))
            (root/'kernel').write_bytes(b'abc')
            (root/'initrd').write_bytes(b'def')
            self.assertTrue(_limine_has_snapshot(conf,622))
            self.assertFalse(_limine_has_snapshot(conf,62))

            # Limine v8+ image_path / path + ENABLE_VERIFICATION=yes #<blake2b> hashes (CachyOS real format)
            k_hash = hashlib.blake2b(b'abc').hexdigest()
            m_hash = hashlib.blake2b(b'def').hexdigest()
            conf.write_text(
                f'/CachyOS\n//Snapshots\n///632 2026-11-25\n'
                f' image_path: boot():/kernel#{k_hash}\n'
                f' module_path: boot():/initrd#{m_hash}\n'
                f' cmdline: quiet rootflags=subvol=@/.snapshots/632/snapshot\n'
            )
            self.assertTrue(_limine_has_snapshot(conf, 632))
            # Tampered / mismatched BLAKE2b hash MUST be rejected
            bad_hash = ('0' if k_hash[0] != '0' else '1') + k_hash[1:]
            conf.write_text(
                f'/CachyOS\n//Snapshots\n///632 2026-11-25\n'
                f' image_path: boot():/kernel#{bad_hash}\n'
                f' module_path: boot():/initrd#{m_hash}\n'
                f' cmdline: quiet rootflags=subvol=@/.snapshots/632/snapshot\n'
            )
            self.assertFalse(_limine_has_snapshot(conf, 632))

        # Guard hook MUST sort AFTER both 05-snap-pac-pre.hook AND 10-limine-snapper-lock.hook
        guard = _guard_hook_name('05-snap-pac-pre.hook', {'05-snap-pac-pre.hook': Path('/a'), '10-limine-snapper-lock.hook': Path('/b')})
        self.assertGreater(guard, '05-snap-pac-pre.hook')
        self.assertGreater(guard, '10-limine-snapper-lock.hook')

        # Failed hook error produces clear Turkish root-cause explanation + preserves technical output
        review = {'operation': 'update', 'package': '', 'mode': 'Root', 'risk': 3,
                  'changes': [{'name': 'kwin', 'old': '6.8.3-2.1', 'new': '6.8.3-3', 'source': 'extra'}]}
        res = package_result(
            review,
            {'ok': True, 'native': True, 'snapshot_id': 632, 'snapshot_verified': True,
             'limine_present': True, 'limine_verified': False,
             'reason': 'Ön snapshot #632 oluşturuldu ancak Limine kurtarma girdisi doğrulanamadı.'},
            {'kwin': '6.8.3-2.1'},
            {'completed': False, 'hook_failed': True, 'reboot': False, 'warnings': []},
            error='Paket işlemi durdu: failed to run transaction hooks',
            duration=12.4,
        )
        self.assertFalse(res['success'])
        self.assertIn('İşlem öncesi güvenlik doğrulaması başarısız', res['text'])
        self.assertIn('Teknik hata çıktısı:', res['text'])
        self.assertIn('failed to run transaction hooks', res['technical_error'])

    def test_only_new_log_records_count_and_reboot_requires_explicit_marker(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'pacman.log'
            path.write_text('[old] [ALPM] transaction completed\n')
            with patch('yaver_linux.actions.transaction_log.trusted_system_path'),TransactionLog(path) as log:
                self.assertFalse(log.read()['completed'])
                with path.open('a') as stream:
                    stream.write('[now] [ALPM-SCRIPTLET] ==> INFO: Reboot is recommended due to upgrade.\n')
                    stream.write('[now] [ALPM] transaction completed\n')
                result=log.read()
            self.assertTrue(result['completed'])
            self.assertTrue(result['reboot'])

    def test_terminal_result_updates_only_its_original_turn_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            mem=MemoryStore(root/'memory')
            turn=[dict(text='sistemi güncelle',role='user'),dict(text='Onay bekliyor',role='assistant',turn_id='turn1',operation_turn=True)]
            mem.append_turn('c1',turn)
            mem.append_turn('c2',turn[:1]+[dict(text='Başka plan',role='assistant')])
            self.assertFalse(mem.complete_operation('c2','turn1','Yanlış sohbet',''))
            self.assertTrue(mem.complete_operation('c1','turn1','Doğrulandı',''))
            mem.close()
            mem=MemoryStore(root/'memory')
            self.assertEqual([m['text'] for m in mem.open_conversation('c1')],['sistemi güncelle','Doğrulandı'])
            self.assertEqual(mem.open_conversation('c2')[-1]['text'],'Başka plan')
            mem.close()
            history=TaskStore(root/'tasks.sqlite3')
            history.save_package('p1','Sistem güncellemesi','Tamamlandı','Ön snapshot #622')
            history.close()
            history=TaskStore(root/'tasks.sqlite3')
            self.assertEqual(history.recent()[0]['result'],'Ön snapshot #622')
            history.close()
