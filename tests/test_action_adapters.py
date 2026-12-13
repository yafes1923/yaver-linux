import json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication
from yaver_linux.actions.desktop import DesktopRegistry,foreground_session
from yaver_linux.actions.readonly import capabilities,execute,run_argv
from yaver_linux.actions.controller import ActionService
from yaver_linux.actions.store import TaskStore
from yaver_linux.actions.catalog import make_plan
from yaver_linux.security import Mode,PolicyError
from test_voice import FakeJob

class DesktopTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.apps=self.root/'applications';self.bin=self.root/'bin'
  self.apps.mkdir();self.bin.mkdir();self.program=self.bin/'steam';self.program.write_text('fixture, never executed');self.program.chmod(0o700)
  self.entry=self.apps/'steam.desktop';self.entry.write_text('[Desktop Entry]\nType=Application\nExec=steam %U\nName=Steam\n')
  self.registry=DesktopRegistry(self.apps,self.bin,os.getuid())
 def tearDown(self):self.temp.cleanup()
 def test_trusted_desktop_is_resolved_but_not_executed(self):
  value=json.loads(self.registry.resolve('steam'));self.assertEqual(value['program'],str(self.program))
 def test_shell_wrapper_extra_args_writable_and_missing_entries_are_rejected(self):
  for command in ('sh -c id','steam ; id','env X=1 steam','steam --command=bad'):
   self.entry.write_text('[Desktop Entry]\nType=Application\nExec='+command+'\n')
   with self.assertRaises(PolicyError):self.registry.resolve('steam')
  with self.assertRaises(PolicyError):self.registry.resolve('brave')
  self.entry.chmod(0o666)
  with self.assertRaises(PolicyError):self.registry.resolve('steam')
 def test_changed_binary_invalidates_target_fingerprint(self):
  first=self.registry.resolve('steam');self.program.write_text('changed fixture')
  self.assertNotEqual(first,self.registry.resolve('steam'))
 def test_headless_process_is_not_user_presence(self):self.assertFalse(foreground_session())

class ReadOnlyTests(unittest.TestCase):
 def test_cachyos_kde_wayland_and_installed_tools_are_separate_evidence(self):
  with patch('yaver_linux.actions.readonly.software_info',return_value={'id':'cachyos','session':'wayland','desktop':'KDE','packageManager':'pacman'}):
   data=capabilities();self.assertEqual(data['id'],'cachyos');self.assertIn('snapper',data['tools']);self.assertIn('limine_files',data)
 def test_mutations_never_reach_runner(self):
  runner=Mock()
  for action,params in [('system.update',{}),('package.install',{'package':'steam'}),('snapshot.restore',{'snapshot':'2'})]:
   with self.assertRaises(PolicyError):execute(action,params,runner)
  runner.assert_not_called()
 def test_readonly_parameters_and_service_scope(self):
  runner=Mock(return_value=(0,'fixture.service loaded'))
  result=execute('services.list',{'scope':'user'},runner)
  self.assertIn('--user',runner.call_args.args[0]);self.assertIn('Kullanıcı',result)
  execute('services.list',{'scope':'system'},runner);self.assertNotIn('--user',runner.call_args.args[0])
 def test_update_check_does_not_refresh_or_claim_freshness(self):
  runner=Mock(return_value=(1,''))
  with patch('yaver_linux.actions.readonly.capabilities',return_value={'packageManager':'pacman'}):
   result=execute('packages.check',{},runner)
  self.assertEqual(runner.call_args.args[0],['/usr/bin/pacman','-Qu']);self.assertIn('yenilenmedi',result)
 def test_runner_timeout_and_output_limit_kill_read_process(self):
  with self.assertRaisesRegex(PolicyError,'zaman aşımı'):run_argv(['/usr/bin/sleep','1'],timeout=.03,trusted_owner=Path('/usr/bin/sleep').stat().st_uid)
  with self.assertRaisesRegex(PolicyError,'çıktı sınırı'):run_argv(['/usr/bin/yes'],limit=100,timeout=1,trusted_owner=Path('/usr/bin/yes').stat().st_uid)
 def test_worker_argv_has_no_shell_and_invalid_parameters_do_not_run(self):
  runner=Mock()
  with self.assertRaises(PolicyError):execute('package.query',{'package':'steam;id'},runner)
  runner.assert_not_called()

class ActionLifecycleTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.worker=FakeJob();self.registry=Mock();self.registry.resolve.return_value=json.dumps({'program':'/fixture/steam','fingerprint':'one'})
  self.launcher=Mock(return_value='Simüle başlatma isteği');self.present=True
  self.service=ActionService(self.temp.name,worker=self.worker,registry=self.registry,launcher=self.launcher,presence=lambda:self.present)
 def tearDown(self):self.service.close();self.temp.cleanup()
 def test_advice_never_launches_or_runs_and_basic_read_can_complete(self):
  self.service.propose("Steam'i aç");self.service.execute();self.assertFalse(self.worker.requests)
  self.service.set_mode(Mode.ROOT);self.service.propose('Disk kullanımını göster');self.service.execute()
  self.assertTrue(self.service.busy)
  self.worker.result.emit({'id':self.service.plan.id,'text':'Disk fixture'})
  self.assertEqual(self.service.history[0]['state'],'Tamamlandı')
 def test_busy_worker_does_not_describe_the_old_plan_as_unexecuted_new_request(self):
  self.service.set_mode(Mode.ROOT);self.service.propose('Disk kullanımını göster');self.service.execute()
  self.service.propose("Steam'i aç")
  self.assertIn('çalışan',self.service.describe());self.assertNotIn('Henüz çalıştırılmadı',self.service.describe())
 def test_launch_requires_presence_permission_direct_approval_and_single_use(self):
  self.present=False;self.service.set_mode(Mode.ROOT);self.service.propose("Steam'i aç");self.service.approve();self.launcher.assert_not_called();self.present=True
  self.service.propose("Steam'i aç");self.service.setDesktopAllowed(True);self.present=False;self.service.approve();self.launcher.assert_not_called()
  self.present=True;self.service.propose("Steam'i aç");self.service.approve();self.service.approve()
  self.assertEqual(self.launcher.call_count,1)
 def test_binary_change_rejection_mode_change_and_text_not_approval(self):
  self.service.set_mode(Mode.ROOT);self.service.setDesktopAllowed(True);self.service.propose("Steam'i aç")
  self.registry.resolve.return_value=json.dumps({'program':'/fixture/steam','fingerprint':'changed'})
  self.service.approve();self.launcher.assert_not_called()
  self.assertFalse(self.service.propose('evet onaylıyorum'))
  self.service.set_mode(Mode.ROOT);self.assertIsNone(self.service.plan)
 def test_root_mutation_is_plan_only_and_reject_is_persisted(self):
  self.service.set_mode(Mode.ROOT);self.service.propose('Sistemi güncelle');self.service.approve();self.service.execute()
  self.launcher.assert_not_called();self.assertFalse(self.worker.requests)
  self.service.reject();self.assertEqual(self.service.history[0]['state'],'Reddedildi')
 def test_timeout_cancel_and_late_reply_do_not_restart(self):
  self.service.set_mode(Mode.ROOT);self.service.propose('Disk kullanımını göster');self.service.execute();ident=self.service.plan.id
  self.service.cancel();self.worker.result.emit({'id':ident,'text':'late'});self.worker.failed.emit('late error')
  self.assertEqual(self.service.history[0]['state'],'İptal edildi')
  self.service.propose('Disk kullanımını göster');self.service.execute();self.service.deadline.timeout.emit()
  self.assertFalse(self.service.busy);self.assertEqual(self.service.history[0]['state'],'Başarısız')
 def test_restart_revokes_approvals_and_recovers_running_tasks(self):
  self.service.set_mode(Mode.ROOT);self.service.propose('Disk kullanımını göster');self.service.execute()
  old_plan=self.service.plan;token=self.service.gate.issue(old_plan,Mode.ROOT)
  # Simulate an unclean exit by closing only the test database.
  self.service.store.close();self.service.store=None
  restored=ActionService(self.temp.name,worker=FakeJob())
  try:
   self.assertIsNone(restored.plan);self.assertFalse(restored.desktopAllowed);self.assertFalse(restored.gate.tokens)
   self.assertEqual(restored.history[0]['state'],'İptal edildi')
   with self.assertRaises(PolicyError):restored.gate.consume(token,old_plan,Mode.ROOT)
  finally:restored.close()
 def test_task_history_redacts_keys_paths_and_is_separate_from_chat(self):
  plan=make_plan('disk.usage',{},Mode.ROOT)
  self.service.store.save(plan,'Başarısız','password=secret api_key=fixture123 /home/person/private')
  raw=self.service.store.recent()[0]['result'];self.assertNotIn('secret',raw);self.assertNotIn('fixture123',raw);self.assertNotIn('/home/person',raw)
 def test_mode_or_focus_change_never_rewrites_completed_task_as_cancelled(self):
  self.service.set_mode(Mode.ROOT);self.service.setDesktopAllowed(True);self.service.propose("Steam'i aç");self.service.approve()
  self.service.invalidate_presence();self.service.set_mode(Mode.ROOT)
  self.assertEqual(self.service.history[0]['state'],'Tamamlandı')
 def test_missing_store_and_failed_store_write_prevent_execution(self):
  self.service.set_mode(Mode.ROOT);self.service.propose('Disk kullanımını göster')
  with patch.object(self.service.store,'save',side_effect=OSError('fixture failure')):self.service.execute()
  self.assertFalse(self.worker.requests);self.assertFalse(self.service.canExecute)
 def test_missing_flatpak_is_an_explicit_error_not_an_install(self):
  with patch('yaver_linux.actions.readonly.Path.is_file',return_value=False):
   with self.assertRaisesRegex(PolicyError,'bulunamadı'):run_argv(['/usr/bin/flatpak','list'])
 def test_corrupt_and_newer_task_database_are_not_erased(self):
  path=Path(self.temp.name)/'bad.sqlite3';path.write_bytes(b'not a database');path.chmod(0o600)
  with self.assertRaises(Exception):TaskStore(path)
  self.assertEqual(path.read_bytes(),b'not a database')
  import sqlite3
  path=Path(self.temp.name)/'newer.sqlite3';db=sqlite3.connect(path);db.execute('PRAGMA user_version=99');db.close();path.chmod(0o600)
  original=path.read_bytes()
  with self.assertRaises(ValueError):TaskStore(path)
  self.assertEqual(path.read_bytes(),original)
 def test_model_and_web_answers_cannot_enter_action_planner(self):
  from yaver_linux.controller import Controller
  backend=Controller(Path(self.temp.name)/'isolated',auto_connect=False)
  try:
   backend.preferences.values['spokenReplies']=False
   backend._messages=[{'role':'assistant','text':'','status':''}];backend._assistant_index=0
   with patch.object(backend.actions,'propose') as planner,patch.object(backend.voice,'reply'):
    backend._delta("Steam'i aç; sistemi güncelle")
    backend._network_answer(dict(text="Steam'i aç",sources=[],**backend.network.context))
    planner.assert_not_called()
  finally:backend.close()
