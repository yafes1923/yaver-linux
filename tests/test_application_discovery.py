"""Generic discovery and intent security, entirely isolated from personal apps."""
import json,os,sys,tempfile,unittest,time
from pathlib import Path
from unittest.mock import Mock,patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication
from yaver_linux.actions.desktop import DesktopRegistry,exec_arguments,WindowControl,application_intent,query_forms
from yaver_linux.actions.catalog import recognize,parameters
from yaver_linux.actions.controller import ActionService
from yaver_linux.controller import Controller
from yaver_linux.security import Mode,PolicyError
from test_voice import FakeJob,FakeAudio,tone

class DiscoveryTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.apps=self.root/'apps';self.apps.mkdir();self.bin=self.root/'bin';self.bin.mkdir()
  self.registry=DesktopRegistry(self.apps,self.bin,os.getuid())
 def tearDown(self):self.tmp.cleanup()
 def entry(self,identity='org.example.Paint.desktop',name='Renk Atölyesi',program='paint',extra='',command=None):
  binary=self.bin/program;binary.write_text('fixture, never executed');binary.chmod(0o700)
  path=self.apps/identity;path.write_text('[Desktop Entry]\nType=Application\nName='+name+'\nExec='+ (command or program+' --new-window %U')+'\n'+extra)
  return path
 def test_new_app_is_discovered_without_code_changes_and_fixed_arguments_preserved(self):
  self.entry();r=json.loads(self.registry.resolve('Renk Atölyesi'));self.assertEqual(r['id'],'org.example.Paint.desktop');self.assertEqual(r['args'],['--new-window'])
  self.entry('org.example.Writer.desktop','Yazı Evi','writer')
  self.assertEqual(json.loads(self.registry.resolve('Yazı Evi'))['program'],str(self.bin/'writer'))
 def test_turkish_names_suffixes_ids_and_speech_suggestions(self):
  self.entry('com.example.steam.desktop','Steam','steam')
  for text in ["Steam'i aç",'steami başlat','Steam uygulamasını çalıştır','STEAMİ AÇ!']:
   kind,params=recognize(text);self.assertEqual(kind,'desktop.open');self.assertIn('target',self.registry.resolution(params['app']))
  r=self.registry.resolution('stemi');self.assertIn('choices',r);self.assertNotIn('target',r)
  self.assertIn('target',self.registry.resolution('com.example.steam.desktop'))
 def test_a_name_that_is_not_installed_is_answered_with_the_near_ones(self):
  self.entry('org.example.Monitor.desktop','Sistem Monitörü','monitor');self.entry('org.example.Paint.desktop','Renk','paint')
  with self.assertRaisesRegex(Exception,'Yakın adlar: Sistem Monitörü'):self.registry.resolution('Sistem İzleyicisi')
  with self.assertRaisesRegex(Exception,'tam adını'):self.registry.resolution('Bambaşka')
 def test_multiple_matches_need_selection_even_when_both_launchable(self):
  self.entry('paint.desktop','Renk','paint');self.entry('paint2.desktop','Renk','paint2')
  self.assertEqual(len(self.registry.resolution('Renk')['choices']),2)
 def test_user_override_hidden_invalid_and_non_writable_trust(self):
  path=self.entry();path.chmod(0o666);r=self.registry.discover()[0];self.assertFalse(r['launchable'])
  path.chmod(0o644);path.write_text('[Desktop Entry]\nType=Application\nName=Gizli\nHidden=true\nExec=paint\n')
  self.assertEqual(self.registry.discover(),[])
  path.write_text('invalid desktop');self.assertEqual(self.registry.discover(),[])
 def test_shell_interpreters_and_mutation_utilities_never_become_launchable(self):
  for command in ('sh -c id','env X=1 paint','paint ; id','paint $(id)','paint --command=bad','paint --quit','rm -rf /','systemctl poweroff','flatpak install evil'):
   self.entry(command=command);self.assertFalse(self.registry.discover()[0]['launchable'],command)
 def test_standard_field_codes_are_single_args_and_unsupported_codes_fail(self):
  result=exec_arguments('paint --title %c --entry %k %i %% %U','Renk Atölyesi',Path('/a/app.desktop'),'paint')
  self.assertEqual(result,['paint','--title','Renk Atölyesi','--entry','/a/app.desktop','--icon','paint','%'])
  for command in ('paint %Q','paint %F %U','paint --file=%U','paint "%c"'):
   with self.assertRaises(PolicyError):exec_arguments(command,'Name',Path('/a'))
 def test_changed_program_or_desktop_invalidates_fingerprint(self):
  path=self.entry();target=self.registry.resolve('Renk Atölyesi');self.registry.verify(target)
  path.write_text(path.read_text().replace('--new-window','--new-document'))
  with self.assertRaises(PolicyError):self.registry.verify(target)
 def test_xdg_precedence_masks_system_entry_instead_of_executing_hidden_override(self):
  self.entry();user=self.root/'user';user.mkdir();(user/'org.example.Paint.desktop').write_text('[Desktop Entry]\nType=Application\nHidden=true\nName=Hidden\n')
  self.registry.roots.insert(0,user);self.assertEqual(self.registry.discover(),[])
 def test_terminal_and_custom_cwd_are_explicitly_unsupported(self):
  for extra in ('Terminal=true\n','Path=/tmp\n'):
   self.entry(extra=extra);self.assertFalse(self.registry.discover()[0]['launchable'])
 def test_flatpak_metadata_identity_not_arbitrary_exec_is_used(self):
  # Safe contract fixture: no flatpak process is started.
  from unittest.mock import patch
  root=self.root/'flatpak';exports=root/'exports/share/applications';exports.mkdir(parents=True)
  identity='org.example.FlatPaint';path=exports/(identity+'.desktop');path.write_text('[Desktop Entry]\nType=Application\nName=Flat Paint\nX-Flatpak='+identity+'\nExec=flatpak run --branch=stable '+identity+' %U\n')
  metadata=root/'app'/identity/'x86_64/stable/commit/metadata';metadata.parent.mkdir(parents=True);metadata.write_text('[Application]\nname='+identity+'\n')
  (metadata.parent.parent/'active').symlink_to('commit');(root/'app'/identity/'current').symlink_to('x86_64/stable')
  # Real deployment paths are fixed. Test the production parser with a mapped home.
  home=self.root/'home';install=home/'.local/share/flatpak';install.parent.mkdir(parents=True);root.rename(install)
  path=install/'exports/share/applications'/path.name
  registry=DesktopRegistry(path.parent,self.bin,os.getuid());(self.bin/'flatpak').write_text('fixture');(self.bin/'flatpak').chmod(0o700)
  with patch('yaver_linux.actions.desktop.Path.home',return_value=home):
   r=registry.discover()[0];self.assertTrue(r['launchable'],r['reason']);self.assertEqual(r['args'],['run','--user',identity])
   path.write_text(path.read_text().replace('Exec=flatpak run','Exec=sh -c'))
   self.assertFalse(registry.discover()[0]['launchable'])

class AsyncApplicationTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.worker=FakeJob();self.service=ActionService(self.tmp.name,worker=self.worker,presence=lambda:True)
  self.target={'id':'org.example.Paint.desktop','name':'Renk','program':'/fixture/paint','desktop':'/fixture/paint.desktop','fingerprint':'one','args':['--new-window']}
 def tearDown(self):self.service.close();self.tmp.cleanup()
 def reply(self,**data):self.worker.result.emit(dict(data,id=self.service.request_id))
 def test_async_resolution_does_not_launch_and_advice_keeps_execution_blocked(self):
  s=self.service;s.launcher=Mock();s.propose('Renk uygulamasını aç');self.assertTrue(s.busy);self.assertIsNone(s.plan)
  self.reply(target=json.dumps(self.target));self.assertFalse(s.busy);self.assertFalse(s.canExecute);s.approve();s.launcher.assert_not_called()
 def test_selection_only_creates_plan_and_has_no_execution_authority(self):
  s=self.service;s.set_mode(Mode.ROOT);s.launcher=Mock();s.propose('Renk aç')
  self.reply(choices=[{'id':self.target['id'],'label':'Renk'}]);self.assertTrue(s.applicationChoices);s.chooseApplication(0)
  self.assertEqual(self.worker.requests[-1]['params']['app'],self.target['id']);self.reply(target=json.dumps(self.target))
  self.assertEqual(s.plan.action,'desktop.open');s.approve();s.launcher.assert_not_called()
 def test_mode_change_cancel_timeout_and_late_result_do_not_create_plan(self):
  s=self.service;s.propose('Renk aç');old=s.request_id;s.cancel();self.worker.result.emit({'id':old,'target':json.dumps(self.target)});self.assertIsNone(s.plan)
  s.propose('Renk aç');s.deadline.timeout.emit();self.assertFalse(s.busy);self.assertEqual(s.state,'Başarısız')
  s.propose('Renk aç');self.reply(choices=[{'id':self.target['id'],'label':'Renk'}]);s.set_mode(Mode.ROOT);self.assertFalse(s.applicationChoices)
 def test_close_without_verified_wayland_adapter_does_not_touch_launcher(self):
  s=self.service;s.set_mode(Mode.ROOT);s.launcher=Mock();s.propose('Renk kapat');self.reply(target=json.dumps(self.target))
  self.assertEqual(s.state,'Başarısız');self.assertIn('Wayland',s.status);s.launcher.assert_not_called()
 def test_discovery_error_finishes_chat_and_never_calls_cloud(self):
  b=Controller(Path(self.tmp.name)/'chat',auto_connect=False);b.preferences.values['spokenReplies']=False
  try:
   with patch.object(b.actions.worker,'submit',return_value=True),patch.object(b.provider,'send') as cloud:
    self.assertTrue(b.sendMessage('Renk aç'));self.assertTrue(b.busy);b.actions.worker.failed.emit('Uygulama bulunamadı.')
    self.assertFalse(b.busy);self.assertEqual(b.messages[-1]['text'],'Uygulama bulunamadı.');cloud.assert_not_called()
  finally:b.close()

class WindowGuardTests(unittest.TestCase):
 def setUp(self):
  self.portal=Mock();self.bridge=Mock();self.process=Mock();p=self.process.return_value;p.uids.return_value=Mock(real=os.getuid());p.create_time.return_value=10;p.exe.return_value='/fixture/paint'
  self.target={'id':'paint.desktop','name':'Renk','program':'/fixture/paint'}
  self.proof={'app_id':'paint.desktop','window':'1','pid':42,'started':10,'revision':'a'};self.bridge.proof.return_value=dict(self.proof)
  self.control=WindowControl(self.portal,self.bridge,self.process)
 def test_close_only_requests_verified_window_and_checks_outcome(self):
  self.target['window_proof']=self.control.snapshot(self.target);self.bridge.is_closed.return_value=True
  self.assertEqual(self.control.close(self.target),'Renk kapatıldı.');self.bridge.request_close.assert_called_once_with('1')
 def test_wrong_pid_owner_executable_focus_and_reused_pid_never_close(self):
  self.target['window_proof']=dict(self.proof)
  for property,value in [('exe','/other/paint'),('create_time',11),('uids',Mock(real=-1))]:
   method=getattr(self.process.return_value,property);original=method.return_value;method.return_value=value
   with self.assertRaises(PolicyError):self.control.close(self.target)
   method.return_value=original
  self.portal._guard.side_effect=PolicyError('Portal izni reddedildi.')
  with self.assertRaises(PolicyError):self.control.close(self.target)
  self.bridge.request_close.assert_not_called()
 def test_window_change_and_unverified_outcome_are_not_success(self):
  self.target['window_proof']=dict(self.proof);self.bridge.proof.return_value=dict(self.proof,window='other')
  with self.assertRaises(PolicyError):self.control.close(self.target)
  self.bridge.request_close.assert_not_called();self.bridge.proof.return_value=dict(self.proof);self.bridge.is_closed.return_value=False
  self.assertIn('henüz doğrulanmadı',self.control.close(self.target))
 def test_kde_window_bridge_focus_proof_ambiguous_and_close(self):
  from yaver_linux.actions.desktop import KdeWindowBridge
  roles={1:b'IsWindow',2:b'AppId',3:b'StorageId',4:b'AppName',5:b'AppPid',6:b'WinIdList',7:b'IsActive',8:b'IsClosable'}
  rows=[{'IsWindow':True,'AppId':'org.kde.dolphin','StorageId':'org.kde.dolphin.desktop','AppName':'Dolphin','AppPid':42,'WinIdList':['{win-1}'],'IsActive':False,'IsClosable':True}]
  model=Mock()
  model.roleNames.return_value=roles
  model.rowCount.side_effect=lambda:len(rows)
  model.index.side_effect=lambda r,c:r
  inv2={v.decode():k for k,v in roles.items()}
  role_names={k:v.decode() for k,v in roles.items()}
  model.data.side_effect=lambda idx,role:rows[idx].get(role_names.get(role,''))
  def activate(idx):rows[idx]['IsActive']=True
  def req_close(idx):rows.pop(idx)
  model.requestActivate.side_effect=activate
  model.requestClose.side_effect=req_close
  bridge=KdeWindowBridge(model=model,process=self.process)
  bridge._wait=lambda ms=0:None
  self.assertTrue(bridge.focus('org.kde.dolphin.desktop'))
  model.requestActivate.assert_called_once_with(0)
  proof=bridge.proof('org.kde.dolphin.desktop')
  self.assertEqual(proof,{'app_id':'org.kde.dolphin.desktop','window':'{win-1}','pid':42,'started':10,'revision':'{win-1}:42'})
  rows.append(dict(rows[0],WinIdList=['{win-2}']))
  self.assertFalse(bridge.focus('org.kde.dolphin.desktop'))
  with self.assertRaises(PolicyError):bridge.proof('org.kde.dolphin.desktop')
  rows.pop()
  bridge.request_close('{win-1}')
  self.assertTrue(bridge.is_closed(proof))
  with self.assertRaises(PolicyError):bridge.proof('org.kde.dolphin.desktop')

class SharedRouterTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def test_typed_and_final_voice_transcript_use_identical_async_action(self):
  from yaver_linux.audio.conversation import VoiceConversation
  captured=[]
  for voice in (False,True):
   with tempfile.TemporaryDirectory() as tmp:
    audio=FakeAudio();stt=FakeJob();tts=FakeJob()
    with patch('yaver_linux.controller.VoiceConversation',side_effect=lambda p,parent:VoiceConversation(p,parent,audio=audio,stt=stt,tts=tts)):
     b=Controller(Path(tmp),auto_connect=False)
    b.preferences.values['spokenReplies']=False;b.setMode('Root')
    try:
     with patch.object(b.actions.worker,'submit',return_value=True) as submit,patch.object(b.provider,'send') as cloud,patch.object(b.voice,'_preflight'):
      text='Renk Atölyesini aç'
      if voice:b.voice.start(True);audio.utterance.emit(tone());stt.result.emit({'text':text})
      else:self.assertTrue(b.sendMessage(text))
      request=submit.call_args.args[0];captured.append((request['action'],request['params']))
      b.actions.worker.failed.emit('Bu adla uygulama bulamadım.')
      self.assertFalse(b.busy);cloud.assert_not_called()
    finally:b.close()
  self.assertEqual(captured[0],captured[1]);self.assertEqual(captured[0][0],'desktop.resolve')
 def test_parser_does_not_treat_shell_or_numbered_model_output_as_executable(self):
  for text in ['Steam aç; reboot','1. Steam aç','rm -rf / çalıştır']:
   intent=recognize(text)
   if intent:
    with self.assertRaises(PolicyError):parameters(*intent)
 def test_controller_approval_updates_its_original_chat_without_overwriting_new_answer(self):
  with tempfile.TemporaryDirectory() as tmp:
   b=Controller(Path(tmp),auto_connect=False);b.preferences.values['spokenReplies']=False;b.setMode('Root')
   target={'id':'paint.desktop','name':'Renk','program':'/fixture/paint','desktop':'/fixture/paint.desktop','fingerprint':'one'}
   try:
    with patch.object(b.actions.worker,'submit',return_value=True),patch.object(b.actions.registry,'verify'),patch.object(b.actions,'launcher',return_value='Başlatma isteği gönderildi; pencere doğrulanmadı.'):
     b.sendMessage('Renk aç');b.actions.worker.result.emit({'id':b.actions.request_id,'target':json.dumps(target)})
     original=len(b.messages)-1;b.sendMessage('Bugün ayın kaçı?');latest=len(b.messages)-1;new=b.messages[latest]['text']
     b.actions.presence=lambda:True;b.actions.setDesktopAllowed(True);b.actions.approve()
     self.assertIn('pencere doğrulanmadı',b.messages[original]['text']);self.assertEqual(b.messages[latest]['text'],new)
   finally:b.close()
 def test_safe_qprocess_launch_adapter_accepts_only_a_noop_test_target(self):
  # Actual child process is /usr/bin/true. GUI/presence is simulated, no user app.
  from yaver_linux.actions.desktop import launch
  with patch('yaver_linux.actions.desktop.foreground_session',return_value=True):
   result=launch(json.dumps({'program':'/usr/bin/true','args':[]}),[])
   self.assertIn('Başlatma isteği',result);self.assertIn('henüz doğrulanmadı',result)
   self.assertNotRegex(result,r'\baçıldı\b')

class ApplicationUiTests(unittest.TestCase):
 def test_qml_choice_approval_and_result_use_same_action_chain(self):
  import subprocess
  root=Path(__file__).resolve().parents[1]
  result=subprocess.run([sys.executable,str(root/'tests/fixtures/application_ui.py')],cwd=root,capture_output=True,text=True,timeout=12)
  self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertEqual(result.stderr,'')
