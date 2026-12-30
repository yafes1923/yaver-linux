"""Daily-use acceptance. No game, download, installation or removal is executed."""
import copy
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest
from yaver_linux.controller import Controller
from yaver_linux.actions.catalog import recognize, parameters
from yaver_linux.actions.steam import SteamLibrary, vdf, launch_args
from yaver_linux.actions.readonly import execute
from yaver_linux.actions.native_alpm import Alpm, PackageError, digest, signature_level
from yaver_linux.actions.package_policy import apply_review, make_review
from yaver_linux.actions.packages import PackageService
from yaver_linux.preferences import Preferences
from yaver_linux.memory_store import MemoryStore
from yaver_linux.security import Mode, PolicyError
from test_voice import FakeJob


class QtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
    def wait(self,predicate):
        deadline=time.monotonic()+5
        while not predicate() and time.monotonic()<deadline:
            QTest.qWait(1)
            if not predicate():
                time.sleep(0.005)
        self.assertTrue(predicate())


class DailyDesktopTests(QtTests):
    def test_window_subprocess_must_have_a_same_user_trusted_application_ancestor(self):
        from yaver_linux.actions.desktop import application_process
        parent=Mock();parent.pid=10;parent.uids.return_value=SimpleNamespace(real=os.getuid());parent.exe.return_value='/fixture/steam';parent.parent.return_value=None
        child=Mock();child.pid=11;child.uids.return_value=SimpleNamespace(real=os.getuid());child.exe.return_value='/fixture/steamwebhelper';child.parent.return_value=parent
        self.assertTrue(application_process(child,'/fixture/steam'))
        parent.uids.return_value=SimpleNamespace(real=os.getuid()+1)
        self.assertFalse(application_process(child,'/fixture/steam'))
        child.parent.return_value=None
        self.assertFalse(application_process(child,'/fixture/steam'))

    def test_actual_settings_and_package_consent_qml(self):
        import subprocess
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run([sys.executable,str(root/'tests/fixtures/daily_settings_ui.py')],cwd=root,capture_output=True,text=True,timeout=12)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(result.stderr,'')

    def test_root_explicit_auto_open_permission_opens_four_verified_apps(self):
        for name,identity in [('Dolphin','org.kde.dolphin.desktop'),('Steam','steam.desktop'),('Brave','brave-browser.desktop'),('Konsole','org.kde.konsole.desktop')]:
            with self.subTest(app=name),tempfile.TemporaryDirectory() as temporary:
                b=Controller(Path(temporary));b.preferences.values['spokenReplies']=False;b.setMode('Root');b.setAutoOpenApps(True)
                target=json.dumps({'id':identity,'name':name,'program':'/fixture/'+name.lower()})
                try:
                    with patch.object(b.actions.worker,'submit',return_value=True),patch.object(b.actions.registry,'verify') as verify,patch.object(b.actions,'presence',return_value=True),patch.object(b.actions,'launcher',return_value=name+': Başlatma isteği gönderildi.') as launch,patch.object(b.provider,'send') as cloud:
                        self.assertTrue(b.preferences.values['autoOpenApps'])
                        self.assertTrue(b.sendMessage(name+' aç'))
                        b.actions.worker.result.emit({'id':b.actions.request_id,'target':target})
                        launch.assert_called_once();verify.assert_called_once();cloud.assert_not_called()
                        self.assertEqual(b.actions.state,'Tamamlandı');self.assertFalse(b.busy)
                        b.actions.approve();self.assertEqual(launch.call_count,1)
                finally:b.close()

    def test_advice_and_absent_session_do_not_launch_even_with_explicit_permission(self):
        for mode,presence in [('Sadece Öneri',True),('Root',False)]:
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as temporary:
                b=Controller(Path(temporary));b.preferences.values['spokenReplies']=False;b.setMode(mode);b.setAutoOpenApps(True)
                try:
                    with patch.object(b.actions.worker,'submit',return_value=True),patch.object(b.actions,'presence',return_value=presence),patch.object(b.actions,'launcher') as launch:
                        b.sendMessage('Konsole aç')
                        b.actions.worker.result.emit({'id':b.actions.request_id,'target':json.dumps({'id':'org.kde.konsole.desktop','name':'Konsole','program':'/fixture/konsole'})})
                        launch.assert_not_called();self.assertFalse(b.busy)
                finally:b.close()

    def test_default_diagnosis_is_short_and_details_retain_technical_measurements(self):
        tele={'gpu':{'usage':17,'name':'Fixture'},'friendlyTemperatures':[{'value':48}],'fans':[]}
        with patch('yaver_linux.telemetry.TelemetryReader.sample',return_value=tele),patch('psutil.cpu_percent',return_value=12.0):
            report=execute('system.slowness',{},Mock(return_value=(0,'')),structured=True)
        self.assertIn('İşlemci: %12',report['text']);self.assertIn('Ekran kartı: %17',report['text'])
        self.assertIn('48°C',report['text']);self.assertIn('hangi uygulamada',report['text'])
        for technical in ('PID','yük ortalaması','hata kaydı','Swap:'):self.assertNotIn(technical,report['text'])
        self.assertIn('yük ortalaması',report['details'])

    def test_critical_measurements_and_service_uncertainty_are_not_hidden(self):
        tele={'gpu':{'usage':98},'friendlyTemperatures':[{'value':93}],'fans':[]}
        runner=Mock(side_effect=[(0,'fixture.service loaded failed failed Fixture\n'),(0,''),(0,'')])
        with patch('yaver_linux.telemetry.TelemetryReader.sample',return_value=tele),patch('psutil.cpu_percent',return_value=94.0):
            text=execute('system.slowness',{},runner)
        self.assertIn('Yüksek',text);self.assertIn('93°C',text)
        self.assertIn('1 servis hatası',text);self.assertIn('ilişkisi henüz doğrulanmadı',text)
        self.assertNotIn('genel durumu iyi',text)

    def test_comparison_collects_three_separate_live_samples(self):
        tele={'gpu':{'usage':17},'friendlyTemperatures':[{'value':48}]}
        with patch('yaver_linux.telemetry.TelemetryReader.sample',return_value=tele),patch('psutil.cpu_percent',side_effect=[10.,20.,30.]) as cpu:
            report=execute('system.slowness.compare',{},structured=True)
        self.assertIn('ortalama %20',report['text']);self.assertIn('en yüksek %30',report['text'])
        self.assertEqual(cpu.call_count,3);self.assertEqual(len(json.loads(report['details'])),3)


class SteamDiscoveryTests(unittest.TestCase):
    def game(self,root,appid='730',name='Counter-Strike 2'):
        install=root/'steamapps/common'/name;install.mkdir(parents=True,exist_ok=True)
        executable=install/'game/bin/linuxsteamrt64/cs2' if appid=='730' else install/'game.bin'
        executable.parent.mkdir(parents=True,exist_ok=True);executable.write_text('fixture; never executed');executable.chmod(0o700)
        manifest=root/'steamapps'/f'appmanifest_{appid}.acf'
        manifest.write_text('"AppState" '+json.dumps({'appid':appid,'name':name,'StateFlags':'4','installdir':name}).replace(':','').replace(',',''))
        return manifest

    def test_cs2_aliases_and_numeric_phrases_share_appid(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);self.game(root);library=SteamLibrary([root])
            for query in ('cs2','CS2','Counter-Strike 2','counter strike 2','730'):
                self.assertEqual(library.resolve(query)['appid'],'730')
            for phrase in ('cs2 aç','counter strike 2 aç','Counter-Strike 2 aç','730 numaralı oyunu aç','Steam üzerinden 730 numaralı oyunu aç'):
                action,params=recognize(phrase);self.assertEqual(action,'steam.play')
                self.assertEqual(params,{'game':'730'});self.assertEqual(launch_args(action,params),['-applaunch','730'])

    def test_native_flatpak_and_external_libraries_are_discovered_and_deduplicated(self):
        with tempfile.TemporaryDirectory() as temporary:
            home=Path(temporary);native=home/'.local/share/Steam';flatpak=home/'.var/app/com.valvesoftware.Steam/.local/share/Steam';external=home/'external'
            self.game(native,'10','Çılgın Köprü');self.game(flatpak,'20','Portal 2');self.game(external)
            (native/'steamapps/libraryfolders.vdf').write_text('"libraryfolders" { "1" { "path" '+json.dumps(str(external))+' } }')
            (home/'.steam').mkdir();(home/'.steam/steam').symlink_to(native,target_is_directory=True)
            with patch('pathlib.Path.home',return_value=home):library=SteamLibrary();games=library.discover()
            self.assertEqual({game['appid'] for game in games},{'10','20','730'})
            self.assertEqual(len(games),3);self.assertEqual(library.resolve('cilgin kopru')['appid'],'10')

    def test_malformed_metadata_partial_install_and_missing_files_do_not_claim_installation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);manifest=self.game(root);library=SteamLibrary([root])
            for contents in ('"AppState" {','junk "AppState" {}','"AppState" { "appid" "730" "appid" "730" }'):
                manifest.write_text(contents)
                self.assertEqual(library.discover(),[])
                with self.assertRaises(PolicyError):library.resolve('730')
            self.game(root);manifest.write_text(manifest.read_text().replace('"4"','"6"'))
            self.assertEqual(library.discover(),[])
            self.game(root);(root/'steamapps/common/Counter-Strike 2/game/bin/linuxsteamrt64/cs2').unlink()
            self.assertEqual(library.discover(),[])
            with self.assertRaisesRegex(PolicyError,'Kontrol edilen Steam kütüphaneleri'):library.resolve('730')

    def test_same_name_requires_choice_and_changed_manifest_invalidates_target(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);self.game(root,'10','Portal');self.game(root,'20','Portal')
            library=SteamLibrary([root]);self.assertEqual(len(library.matches('portal')),2)
            with self.assertRaisesRegex(PolicyError,'birden fazla'):library.resolve('portal')
            game=library.resolve('10');manifest=root/'steamapps/appmanifest_10.acf';manifest.write_text(manifest.read_text().replace('"4"','"6"'))
            with self.assertRaises(PolicyError):library.verify(game)

    def test_vdf_extra_tokens_and_excessive_depth_fail_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'libraryfolders.vdf'
            for contents in ('{} garbage','"x" "v" trailing','"x" {'*12+'}'*12):
                path.write_text(contents)
                with self.assertRaises(ValueError):vdf(path)


class GameLifecycleTests(QtTests):
    def test_request_running_proof_and_unverified_timeout_are_separate(self):
        from yaver_linux.actions.controller import ActionService
        game={'appid':'730','name':'Counter-Strike 2','executable':'/fixture/cs2','directory':'/fixture','library':'/fixture','fingerprint':'one'}
        for outcome in ('running','timeout','already_running'):
            with self.subTest(outcome=outcome),tempfile.TemporaryDirectory() as temporary:
                registry=Mock();registry.resolve.return_value=json.dumps({'id':'steam.desktop','name':'Steam','program':'/fixture/steam'})
                launch=Mock(return_value='Başlatma isteği gönderildi.')
                service=ActionService(Path(temporary),worker=FakeJob(),registry=registry,launcher=launch,presence=lambda:True)
                service.games=Mock();service.games.resolve.return_value=game
                service.games.running.return_value=[{'pid':123}] if outcome=='already_running' else []
                try:
                    service.set_mode(Mode.ROOT);service.setAutoOpenAllowed(True);service.propose('CS2 aç');self.assertTrue(service.try_auto_open())
                    if outcome=='already_running':
                        launch.assert_not_called();self.assertIn('zaten çalışıyor',service.status);continue
                    launch.assert_called_once();self.assertIn('kanıtı değildir',service.status)
                    if outcome=='running':service.games.running.return_value=[{'pid':123}]
                    else:service._game_watch=(service.plan,time.monotonic()-1)
                    service._observe_game()
                    self.assertIn('çalışıyor',service.status) if outcome=='running' else self.assertIn('henüz doğrulanamadı',service.status)
                    self.assertFalse(service._game_timer.isActive())
                finally:service.close()


def change(name='discord',old='',new='1.0'):
    return {'name':name,'old':old,'new':new,'source':'extra','operation':'install','download':12,'installed_size':24}


class PackagePolicyTests(unittest.TestCase):
    def request(self,review):return {'review':review,'digest':digest(review),'issued':100.0,'nonce':'a'*32,'backup_override':False}
    def adapter(self,changes):
        adapter=Mock();adapter.prepare.return_value=changes;adapter.verify.return_value=True
        return adapter
    def test_install_aliases_validate_exact_package_and_source(self):
        for app in ('Discord','Steam','vlc'):
            for verb in ('indir','kur','yükle'):
                action,params=recognize(app+' '+verb)
                self.assertEqual(action,'package.install');self.assertEqual(parameters(action,params),{'package':app.lower()})
        for query in ('Discord; reboot kur','--overwrite kur','$(id) indir'):
            intent=recognize(query)
            if intent:
                with self.assertRaises(PolicyError):parameters(*intent)
        self.assertEqual(recognize('Snapshot 2 geri yükle')[0],'snapshot.restore')

    def test_advice_expired_changed_and_critical_basic_plans_never_commit(self):
        for mode,rows,expired in [('Sadece Öneri',[change()],False),('Sadece Öneri',[change('linux-cachyos')],False),('Root',[change()],True)]:
            review=make_review('install','discord',mode,rows);adapter=self.adapter(rows)
            with self.assertRaises(PackageError):apply_review(adapter,self.request(review),Mock(return_value=True),Mock(),clock=lambda:300 if expired else 101)
            adapter.commit.assert_not_called()
        review=make_review('install','discord','Root',[change()]);adapter=self.adapter([change(new='2.0')]);events=[]
        self.assertEqual(apply_review(adapter,self.request(review),Mock(),events.append,clock=lambda:101),'changed')
        self.assertEqual(events[-1]['event'],'review_changed');adapter.commit.assert_not_called()

    def test_backup_failure_requires_new_explicit_override_and_commit_is_verified(self):
        review=make_review('install','discord','Root',[change()]);adapter=self.adapter([change()]);events=[]
        self.assertEqual(apply_review(adapter,self.request(review),lambda:False,events.append,clock=lambda:101),'backup_failed')
        adapter.commit.assert_not_called()
        request=self.request(review);request['backup_override']=True
        self.assertEqual(apply_review(adapter,request,lambda:False,events.append,clock=lambda:101),'completed')
        adapter.commit.assert_called_once();self.assertTrue(events[-1]['success'])
        adapter.verify.return_value=False
        with self.assertRaises(PackageError):apply_review(adapter,request,lambda:True,Mock(),clock=lambda:101)

    def test_native_install_includes_full_upgrade_and_uses_transaction_lock(self):
        adapter=object.__new__(Alpm);adapter.lib=Mock();adapter.handle=1;adapter.transaction=False;adapter.question=False;adapter.hold=[];adapter.databases=[20]
        adapter.lib.alpm_get_localdb.return_value=10;adapter.lib.alpm_db_get_pkg.return_value=30
        adapter.lib.alpm_trans_get_add.return_value=None;adapter.lib.alpm_trans_get_remove.return_value=None
        adapter.check=Mock()
        adapter.prepare('install','discord',locked=True)
        adapter.lib.alpm_sync_sysupgrade.assert_called_once_with(1,0)
        self.assertEqual(adapter.lib.alpm_trans_init.call_args.args[1] & (1<<17),0)
        adapter.lib.alpm_add_pkg.assert_called_once_with(1,30)

    def test_unsigned_or_untrusted_packages_are_rejected(self):
        self.assertEqual(signature_level(['PackageRequired','PackageTrustedOnly','DatabaseOptional']),3073)
        for levels in (['PackageOptional'],['PackageRequired','PackageTrustAll']):
            with self.assertRaises(PackageError):signature_level(levels)

    def test_revoked_parent_before_commit_cannot_apply_packages(self):
        review=make_review('install','discord','Root',[change()]);adapter=self.adapter([change()])
        live=iter((True,True,False))
        with self.assertRaises(PackageError):apply_review(adapter,self.request(review),lambda:True,Mock(),clock=lambda:101,guard=lambda:next(live))
        adapter.commit.assert_not_called()


    def test_approval_expiry_during_backup_stops_before_commit(self):
        review=make_review('install','discord','Root',[change()]);adapter=self.adapter([change()]);now=[100.]
        def backup():now[0]=250.;return True
        with self.assertRaisesRegex(PackageError,'süresi doldu'):apply_review(adapter,self.request(review),backup,Mock(),clock=lambda:now[0])
        adapter.commit.assert_not_called()


class PackagePreviewBoundaryTests(unittest.TestCase):
    def test_fresh_preview_uses_only_private_checkupdates_metadata_and_no_download_flag(self):
        from yaver_linux.actions.package_worker import refresh_preview
        process=Mock();process.wait.return_value=2
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'private-db'
            with patch('pathlib.Path.stat',return_value=SimpleNamespace(st_mode=0o100755,st_uid=0)),patch('subprocess.Popen',return_value=process) as spawn:
                self.assertTrue(refresh_preview(path))
            args=spawn.call_args.args[0]
            self.assertEqual(args,['/usr/bin/checkupdates','--nocolor'])
            self.assertNotIn('--download',args)
            self.assertEqual(spawn.call_args.kwargs['env']['CHECKUPDATES_DB'],str(path))
            self.assertTrue(spawn.call_args.kwargs['start_new_session'])

    def test_readonly_preview_cannot_commit_even_in_a_privileged_process(self):
        adapter=object.__new__(Alpm);adapter.readonly=True;adapter.transaction=True;adapter.lib=Mock()
        with patch('yaver_linux.actions.native_alpm.os.geteuid',return_value=0):
            with self.assertRaises(PackageError):adapter.commit()
        adapter.lib.alpm_trans_commit.assert_not_called()

    def test_helper_archive_contains_only_reviewed_standard_library_modules(self):
        import importlib.util,zipfile,subprocess
        root=Path(__file__).resolve().parents[1]
        spec=importlib.util.spec_from_file_location('jarvis_helper_builder',root/'tools/build_management_helper.py')
        builder=importlib.util.module_from_spec(spec);spec.loader.exec_module(builder)
        with tempfile.TemporaryDirectory() as temporary:
            path=builder.build(Path(temporary)/'helper')
            with zipfile.ZipFile(path) as archive:
                modules={name for name in archive.namelist() if name.endswith('.py')}
                self.assertEqual(modules,{'__main__.py','jarvis_management/__init__.py','jarvis_management/native_alpm.py','jarvis_management/package_policy.py','jarvis_management/privileged_packages.py','jarvis_management/transaction_log.py'})
            result=subprocess.run([str(path),'--check'],capture_output=True,text=True,timeout=5)
            self.assertEqual(result.returncode,0,result.stderr);self.assertIn('protocol 2',result.stdout)
            for args in (('--unexpected-option',), ('--verify-native-snapshot','/run/yaver-linux/invalid')):
                with self.subTest(args=args):
                    result=subprocess.run([str(path),*args],stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=5)
                    self.assertEqual(result.returncode,1,result.stderr)
                    self.assertEqual(result.stdout,'')

class IsolatedAlpmTests(unittest.TestCase):
    def test_native_commit_and_removal_only_touch_a_temporary_synthetic_root(self):
        import ctypes as C
        import io
        import tarfile
        if not Path('/usr/lib/libalpm.so').is_file():self.skipTest('libalpm unavailable')
        with tempfile.TemporaryDirectory(prefix='jarvis-alpm-fixture-') as temporary:
            root=Path(temporary)/'root';database=Path(temporary)/'database'
            root.mkdir();(database/'local').mkdir(parents=True)
            archive=Path(temporary)/'jarvis-fixture-1-1-any.pkg.tar'
            with tarfile.open(archive,'w') as output:
                for name,text in [('.PKGINFO','pkgname = jarvis-fixture\npkgver = 1-1\npkgdesc = Isolated test only\narch = any\nsize = 24\n'),('usr/share/jarvis-fixture.txt','synthetic fixture only')]:
                    raw=text.encode();entry=tarfile.TarInfo(name);entry.size=len(raw);entry.mode=0o644
                    output.addfile(entry,io.BytesIO(raw))
            def adapter():
                a=object.__new__(Alpm);a.lib=C.CDLL('/usr/lib/libalpm.so');a._bind();error=C.c_int()
                a.handle=a.lib.alpm_initialize((str(root)+'/').encode(),(str(database)+'/').encode(),C.byref(error))
                self.assertTrue(a.handle);a.transaction=False;a.question=False;a.hold=[];a.databases=[]
                return a
            a=adapter()
            try:
                # Only this test handle accepts an unsigned synthetic archive.
                # Hooks and scriptlets are disabled; no host path is a target.
                a.lib.alpm_pkg_load.argtypes=[C.c_void_p,C.c_char_p,C.c_int,C.c_int,C.POINTER(C.c_void_p)];a.lib.alpm_pkg_load.restype=C.c_int
                pkg=C.c_void_p();a.check(a.lib.alpm_pkg_load(a.handle,str(archive).encode(),1,0,C.byref(pkg)))
                a.check(a.lib.alpm_trans_init(a.handle,(1<<7)|(1<<10)));a.transaction=True
                a.check(a.lib.alpm_add_pkg(a.handle,pkg));data=C.c_void_p();a.check(a.lib.alpm_trans_prepare(a.handle,C.byref(data)))
                with patch('yaver_linux.actions.native_alpm.os.geteuid',return_value=0):a.commit()
                self.assertEqual((root/'usr/share/jarvis-fixture.txt').read_text(),'synthetic fixture only')
                self.assertTrue(a.verify([{'name':'jarvis-fixture','new':'1-1'}]))
            finally:a.close()
            a=adapter()
            try:
                initialize=a.lib.alpm_trans_init
                a.lib.alpm_trans_init=lambda handle,flags:initialize(handle,flags|(1<<7)|(1<<10))
                changes=a.prepare('remove','jarvis-fixture',locked=True)
                self.assertEqual(changes[0]['name'],'jarvis-fixture')
                with patch('yaver_linux.actions.native_alpm.os.geteuid',return_value=0):a.commit()
                self.assertFalse((root/'usr/share/jarvis-fixture.txt').exists());self.assertTrue(a.verify(changes))
            finally:a.close()


class FlatpakPolicyTests(unittest.TestCase):
    def api(self):
        installed={}
        installation=Mock()
        def refs():return [SimpleNamespace(format_ref=lambda key=key:key,get_commit=lambda value=value:value) for key,value in installed.items()]
        installation.list_installed_refs.side_effect=lambda _:refs()
        remote=Mock();remote.get_name.return_value='flathub';remote.get_gpg_verify.return_value=True;remote.get_disabled.return_value=False
        installation.list_remotes.return_value=[remote]
        operation=Mock();operation.get_ref.return_value='app/com.discordapp.Discord/x86_64/stable'
        operation.get_operation_type.return_value=0;operation.get_remote.return_value='flathub';operation.get_commit.return_value='a'*64
        operation.get_download_size.return_value=12;operation.get_installed_size.return_value=24
        callbacks={};transaction=Mock();transaction.connect.side_effect=lambda name,callback:callbacks.update({name:callback})
        transaction.get_operations.return_value=[operation]
        def run(_):
            if not callbacks['ready-pre-auth'](transaction):return False
            if 'ready' in callbacks and not callbacks['ready'](transaction):return False
            installed[operation.get_ref()]='a'*64
            return True
        transaction.run.side_effect=run
        api=SimpleNamespace(Installation=Mock(),Transaction=Mock(),TransactionOperationType=SimpleNamespace(UNINSTALL=2))
        api.Installation.new_user.return_value=installation;api.Installation.new_system.return_value=installation
        api.Transaction.new_for_installation.return_value=transaction
        return api,installed,remote,transaction

    def test_flatpak_preview_aborts_before_auth_and_approved_commits_are_verified(self):
        from yaver_linux.actions.flatpak_worker import transact
        api,installed,remote,tx=self.api()
        preview=transact('install','com.discordapp.Discord','Root',api=api)
        self.assertEqual(installed,{})
        request={'review':preview['review'],'digest':preview['digest'],'issued':time.time(),'nonce':'b'*32,'backup_override':False}
        events=[]
        transact('install','com.discordapp.Discord','Root',request=request,emit=events.append,api=api)
        self.assertTrue(events[-1]['success']);self.assertTrue(installed)
        self.assertEqual(tx.add_install.call_args.args,('flathub','com.discordapp.Discord',None))

    def test_flatpak_changed_commit_advice_and_untrusted_remote_never_deploy(self):
        from yaver_linux.actions.flatpak_worker import transact
        api,installed,remote,tx=self.api();preview=transact('install','com.discordapp.Discord','Root',api=api)
        request={'review':copy.deepcopy(preview['review']),'digest':'','issued':time.time(),'nonce':'b'*32,'backup_override':False}
        request['review']['changes'][0]['new']='b'*64;request['digest']=digest(request['review'])
        events=[];transact('install','com.discordapp.Discord','Root',request=request,emit=events.append,api=api)
        self.assertEqual(events[-1]['event'],'review_changed');self.assertEqual(installed,{})
        with self.assertRaises(PackageError):transact('install','com.discordapp.Discord','Sadece Öneri',request=request,api=api)
        remote.get_gpg_verify.return_value=False
        with self.assertRaises(PackageError):transact('install','com.discordapp.Discord','Root',api=api)


class PackageServiceTests(QtTests):
    def test_stale_dialog_digest_never_approves_a_new_plan(self):
        worker=FakeJob();service=PackageService(worker=worker,presence=lambda:True);service.set_mode(Mode.ROOT)
        try:
            first=make_review('install','discord','Root',[change()]);second=make_review('install','discord','Root',[change(new='2.0')])
            service.prepare('install','discord');worker.result.emit({'review':first,'digest':digest(first)})
            old=service.reviewDigest
            service.prepare('install','discord');worker.result.emit({'review':second,'digest':digest(second)})
            with patch.object(service.process,'start') as start:service.approve(False,'',old);start.assert_not_called()
            self.assertIn('değişti',service.output)
        finally:service.close()

    def test_cached_empty_update_never_claims_current_repositories_are_up_to_date(self):
        worker=FakeJob();service=PackageService(worker=worker,presence=lambda:True);service.set_mode(Mode.ROOT)
        try:
            review=make_review('update','','Root',[])
            service.prepare('update');worker.result.emit({'review':review,'digest':digest(review),'fresh':False})
            self.assertIn('henüz doğrulanmadı',service.describe());self.assertTrue(service.canApprove)
        finally:service.close()

    def test_root_mode_expires_while_its_single_approved_authorization_waits(self):
        from PySide6.QtCore import QProcess
        worker=FakeJob();service=PackageService(worker=worker,presence=lambda:True);service.set_mode(Mode.ROOT)
        try:
            service._busy=True
            with patch.object(service.process,'state',return_value=QProcess.ProcessState.Running),patch.object(service.process,'kill') as kill:
                service.set_mode(Mode.ADVICE,preserve_pending=True);kill.assert_not_called()
                self.assertEqual(service._mode,Mode.ADVICE);self.assertFalse(service.canApprove)
        finally:service.close()

    def test_consent_sends_only_bound_plan_then_progress_and_result_are_distinct(self):
        worker=FakeJob();service=PackageService(worker=worker,presence=lambda:True);service.set_mode(Mode.ROOT)
        review=make_review('install','discord','Root',[change()])
        try:
            service.prepare('install','discord');worker.result.emit({'review':review,'digest':digest(review)})
            with patch.object(service,'_trusted'),patch.object(service,'_check_helper_protocol'),patch.object(service.process,'start') as start:
                service.approve(False,'',service.reviewDigest);start.assert_called_once()
                self.assertTrue(service.busy);self.assertNotEqual(service.state,'Tamamlandı')
                self.assertEqual(service._request['review'],review)
                self.assertNotIn('password',json.dumps(service._request))
                service._event({'event':'committing'});service._event({'event':'progress','package':'discord','percent':50})
                service._publish_progress()
                self.assertEqual(service.percent,50);self.assertNotEqual(service.state,'Tamamlandı')
                service._event({'event':'result','success':True,'text':'Paket sürümü doğrulandı.','protocol':2,'exit_code':0});service._ended(0)
                self.assertEqual(service.state,'Tamamlandı');self.assertFalse(service.busy)
        finally:service.close()

    def test_advice_missing_helper_and_changed_mode_do_not_launch(self):
        for mode in (Mode.ADVICE,Mode.ROOT):
            worker=FakeJob();service=PackageService(worker=worker,presence=lambda:True);service.set_mode(mode)
            try:
                review=make_review('remove','discord',mode.value,[change(old='1.0',new='')])
                service.prepare('remove','discord');worker.result.emit({'review':review,'digest':digest(review)})
                with patch.object(service.process,'start') as start:
                    if mode==Mode.ROOT:
                        with patch.object(service,'_trusted',side_effect=PolicyError('Yardımcı kurulu değil.')):service.approve(False,'',service.reviewDigest)
                    else:service.approve(False,'')
                    start.assert_not_called()
                service.set_mode(Mode.ADVICE if mode==Mode.ROOT else Mode.ROOT);self.assertFalse(service.review)
            finally:service.close()

    def test_controller_install_request_uses_package_review_without_cloud(self):
        with tempfile.TemporaryDirectory() as temporary:
            b=Controller(Path(temporary));b.preferences.values['spokenReplies']=False;b.setMode('Root')
            try:
                with patch.object(b.packages.worker,'submit',return_value=True) as preview,patch.object(b.provider,'send') as cloud:
                    self.assertTrue(b.sendMessage('Discord indir'))
                    self.wait(lambda: preview.called)
                    self.assertEqual(preview.call_args.args[0],{'operation':'install','package':'discord','mode':'Root'})
                    review=make_review('install','discord','Root',[change()]);b.packages.worker.result.emit({'review':review,'digest':digest(review)})
                    self.assertFalse(b.busy);self.assertIn('discord',b.messages[-1]['text']);self.assertIn('extra',b.messages[-1]['text'])
                    self.assertNotIn('tamamlandı',b.messages[-1]['text']);cloud.assert_not_called()
            finally:b.close()


class MemoryLocationTests(QtTests):
    def test_empty_demonstrative_note_asks_for_content_instead_of_saving_bunu(self):
        with tempfile.TemporaryDirectory() as temporary:
            b=Controller(Path(temporary));b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready);self.assertTrue(b.sendMessage('Bunu hatırla'))
                self.wait(lambda:not b.memory.busy)
                self.assertEqual(b.memory.memories,[]);self.assertIn('Neyi hatırlamamı',b.messages[-1]['text'])
            finally:b.close()

    def test_three_letter_technical_terms_retrieve_existing_memories(self):
        with tempfile.TemporaryDirectory() as temporary:
            store=MemoryStore(temporary)
            try:
                store.save_memory('KDE Plasma ve GPU ayarlarını kullanıyorum')
                self.assertTrue(store.context('KDE nedir?'));self.assertTrue(store.context('GPU'))
            finally:store.close()

    def test_explicit_memory_crud_search_and_forget_without_login(self):
        with tempfile.TemporaryDirectory() as temporary:
            b=Controller(Path(temporary));b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready)
                self.assertTrue(b.sendMessage('Bunu hatırla: Çılgın Köprü sevdiğim oyundur.'))
                self.wait(lambda:not b.busy and not b.memory.busy)
                self.assertEqual(len(b.memory.memories),1)
                b.memory.searchMemories('cilgin kopru');self.wait(lambda:not b.memory.busy)
                self.assertEqual(len(b.memory.memories),1)
                self.assertTrue(b.sendMessage('Bunu unut'))
                self.wait(lambda:not b.busy and not b.memory.busy)
                self.assertEqual(b.memory.memories,[]);self.assertIn('sildim',b.messages[-1]['text'])
                self.assertTrue(b.memory.conversations)
            finally:b.close()

    def test_saving_a_note_clears_stale_search_and_validation_does_not_hide_records(self):
        with tempfile.TemporaryDirectory() as temporary:
            b=Controller(Path(temporary))
            try:
                self.wait(lambda:b.memory.ready)
                b.memory.searchMemories('bulunmayan');self.wait(lambda:not b.memory.busy)
                b.memory.saveMemory('','KDE kullanıyorum');self.wait(lambda:not b.memory.busy)
                self.assertEqual(b.memory.memoryQuery,'');self.assertEqual(len(b.memory.memories),1)
                b.memory.saveMemory('','password=fixture-only');self.wait(lambda:not b.memory.busy)
                self.assertTrue(b.memory.ready);self.assertEqual(len(b.memory.memories),1)
            finally:b.close()

    def test_location_persists_only_on_explicit_save_and_does_not_change_launch_authority(self):
        with tempfile.TemporaryDirectory() as temporary:
            b=Controller(Path(temporary));b.preferences.values['spokenReplies']=False;b.setMode('Root');b.setAutoOpenApps(False)
            try:
                self.assertTrue(b.sendMessage('Konumumu Erzurum Palandöken olarak kaydet'))
                self.assertEqual(b.network.savedLocation,'Erzurum Palandöken')
                self.assertFalse(b.actions.autoOpenAllowed)
                self.assertEqual(Preferences(temporary).values['savedLocation'],'Erzurum Palandöken')
                with patch.object(b.network.worker,'submit',return_value=True) as worker:
                    b.network.weather(1);self.assertEqual(worker.call_args.args[0]['query'],'Erzurum Palandöken')
                b.network.cancel()
                self.assertTrue(b.sendMessage('Konumumu sil'));self.assertEqual(b.network.savedLocation,'')
                self.assertFalse(b.actions.autoOpenAllowed)
            finally:b.close()

    def test_privacy_and_appearance_preferences_survive_restart_and_control_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            b=Controller(Path(temporary));b.preferences.values['spokenReplies']=False
            try:
                b.setReducedMotion(True);b.setOrbPaused(True);b.setShareMetrics(True);b.setDefaultLanguage('en')
                b.setScreenSharingAllowed(False);b.network.setLocationUseAllowed(False);b.voice.setEnabled(False)
                with patch.object(b.desktopTasks.portal,'request') as capture:b.desktopTasks.requestPortal();capture.assert_not_called()
                self.assertFalse(b.voice.canRecord)
            finally:b.close()
            b=Controller(Path(temporary))
            try:
                self.assertTrue(b.reducedMotion and b.orbPaused and b.shareMetrics)
                self.assertFalse(b.screenSharingAllowed or b.network.locationUseAllowed or b.voice.enabled)
                self.assertEqual(b.defaultLanguage,'en')
            finally:b.close()
