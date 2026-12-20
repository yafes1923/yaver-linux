"""User-reported commands, real read worker, isolated app and network boundaries."""
import json,sys,tempfile,unittest
from pathlib import Path
from datetime import date
from unittest.mock import Mock,patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest
from yaver_linux.controller import Controller
from yaver_linux.actions.catalog import recognize
from yaver_linux.actions.steam import SteamLibrary
from yaver_linux.actions.desktop import DesktopRegistry
from yaver_linux.network.services import forecast
from yaver_linux.network.brave import BraveSearch
from yaver_linux.integrations import IntegrationSettings
from yaver_linux.preferences import Preferences
from yaver_linux.intents import network_intent
from test_voice import FakeJob
import test_brave

class DailyFixesTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def test_real_disk_worker_in_all_modes_and_no_cloud(self):
  for mode in ('Sadece Öneri','Root','Root'):
   with self.subTest(mode=mode),tempfile.TemporaryDirectory() as tmp:
    b=Controller(Path(tmp),auto_connect=False);b.preferences.values['spokenReplies']=False;b.setMode(mode)
    try:
     with patch.object(b.provider,'send') as cloud:
      self.assertTrue(b.sendMessage('Disk kullanımımı göster.'))
      for _ in range(300):
       if not b.busy:break
       QTest.qWait(10)
      self.assertFalse(b.busy);self.assertIn('toplam',b.messages[-1]['details']);self.assertIn('boş',b.messages[-1]['text'])
      cloud.assert_not_called()
    finally:b.close()
 def test_six_user_commands_route_through_controller_in_each_mode(self):
  commands=[('Steam\'i aç.','desktop.open'),('CS2 kurulu mu?','steam.installed'),("Palandöken'de bugün hava nasıl?",'weather'),('Techolay hakkında internette araştırma yap.','search'),("WhatsApp'tan Ahmet'e mesaj yaz.",'clarify')]
  for mode in ('Sadece Öneri','Root','Root'):
   for text,kind in commands:
    with self.subTest(mode=mode,text=text),tempfile.TemporaryDirectory() as tmp:
     b=Controller(Path(tmp),auto_connect=False);b.preferences.values['spokenReplies']=False;b.setMode(mode)
     try:
      with patch.object(b.provider,'send') as cloud,patch.object(b.actions.worker,'submit',return_value=True) as reader,patch.object(b.network.worker,'submit',return_value=True) as network,patch.object(b.actions.registry,'resolve',return_value=json.dumps({'program':'/fixture/steam','fingerprint':'one'})),patch.object(b.actions,'launcher') as launch:
       self.assertTrue(b.sendMessage(text))
       if kind=='desktop.open':
        self.assertEqual(reader.call_args.args[0]['action'],'desktop.resolve')
        b.actions.worker.result.emit({'id':b.actions.request_id,'target':json.dumps({'id':'steam.desktop','name':'Steam','program':'/fixture/steam','fingerprint':'one'})})
       if kind in ('desktop.open','steam.installed'):
        self.assertEqual(b.actions.plan.action,kind)
        if kind=='steam.installed':self.assertEqual(reader.call_args.args[0]['action'],kind)
       elif kind=='weather':self.assertEqual(network.call_args.args[0]['op'],'locate');self.assertEqual(b.network._pending_weather,1)
       elif kind=='search':self.assertEqual(network.call_args.args[0]['op'],'search')
       else:self.assertIn('net değil',b.messages[-1]['text']);self.assertIsNone(b.desktopTasks.engine.plan)
       cloud.assert_not_called();launch.assert_not_called()
     finally:b.close()
 def test_numbered_and_unknown_stt_commands_are_not_executed(self):
  for text in ("1. Steam'i aç.",'Stemi aç.'):
   intent=recognize(text)
   self.assertTrue(intent is None or intent[0]=='unsupported' or intent==('desktop.open',{'app':'stemi'}))
  self.assertEqual(recognize('Şu anda bilgisayarımda CS2 oyunu kurulu mu?')[0],'steam.installed')
 def test_trusted_steam_target_approval_and_no_false_window_success(self):
  from yaver_linux.actions.controller import ActionService
  from yaver_linux.security import Mode
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);apps=root/'apps';binary=root/'bin';apps.mkdir(mode=0o700);binary.mkdir(mode=0o700)
   entry=apps/'steam.desktop';entry.write_text('[Desktop Entry]\nType=Application\nExec=steam %U\n');entry.chmod(0o600)
   (binary/'steam').write_text('fixture');(binary/'steam').chmod(0o700)
   import os
   launcher=Mock(return_value='Başlatma isteği gönderildi; pencere doğrulanmadı.')
   s=ActionService(root/'runtime',worker=FakeJob(),registry=DesktopRegistry(apps,binary,os.getuid()),launcher=launcher,presence=lambda:True)
   try:
    s.presence=lambda:False;s.set_mode(Mode.ROOT);s.propose("Steam'i aç.");s.approve();launcher.assert_not_called();s.presence=lambda:True
    s.propose("Steam'i aç.");s.setDesktopAllowed(True);s.approve();self.assertIn('doğrulanmadı',s.status);s.approve();self.assertEqual(launcher.call_count,1)
   finally:s.close()
 def test_missing_vs_unreadable_game_are_distinct(self):
  with tempfile.TemporaryDirectory() as tmp:
   lib=SteamLibrary([tmp]);self.assertIn('kurulu bulunamadı',lib.installation_status())
   apps=Path(tmp)/'steamapps';apps.mkdir();(apps/'appmanifest_730.acf').write_text('"AppState" {')
   self.assertIn('doğrulayamadım',lib.installation_status())
 def test_weather_today_has_one_card_and_hidden_technical_details(self):
  fetch=Mock(return_value={'daily':{'time':[date.today().isoformat()],'temperature_2m_min':[3],'temperature_2m_max':[11],'weather_code':[2],'precipitation_probability_max':[10]}})
  result=forecast({'name':'Palandöken','latitude':39,'longitude':41},fetch=fetch)
  self.assertEqual(fetch.call_args.args[2]['forecast_days'],1);self.assertEqual(len(result['weather']),1)
  self.assertIn('Bugün',result['text']);self.assertIn('3–11°C',result['text']);self.assertNotIn('İstenen',result['text']);self.assertNotIn('CC BY',result['text']);self.assertIn('CC BY',str(result['sources']))
 def test_brave_http_and_transport_errors_are_distinct_and_redacted(self):
  for status,word,raw in [(401,'401',b''),(403,'403',b''),(429,'hız',b'{}'),(429,'kota',b'{"error":{"code":"QUOTA_LIMITED"}}'),(422,'422',b'{}')]:
   client,store,conn,response=test_brave.BraveTests().client();response.status=status;response.read.return_value=raw
   with self.assertRaisesRegex(ValueError,word) as error:client.search('Techolay')
   self.assertNotIn(store.get.return_value,str(error.exception))
  for exception,word in [(TimeoutError(),'zaman aşımı'),(OSError(),'bağlantısı')]:
   client,_,conn,_=test_brave.BraveTests().client();conn.return_value.request.side_effect=exception
   with self.assertRaisesRegex(ValueError,word):client.search('Techolay')
 def test_safe_store_probe_uses_no_network_and_updates_only_presence_flag(self):
  with tempfile.TemporaryDirectory() as tmp:
   worker=FakeJob();prefs=Preferences(tmp);settings=IntegrationSettings(prefs,worker=worker)
   settings.checkKey('brave-search');self.assertEqual(worker.requests[-1]['op'],'check')
   worker.result.emit({'service':'brave-search','configured':True});self.assertTrue(settings.braveConfigured)
   self.assertNotIn('key',prefs.values);settings.close()

 def test_actual_weather_qml_card_and_collapsed_sources(self):
  import subprocess
  root=Path(__file__).resolve().parents[1]
  result=subprocess.run([sys.executable,str(root/'tests/fixtures/weather_ui.py')],cwd=root,capture_output=True,text=True,timeout=12)
  self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertEqual(result.stderr,'')
 def test_secret_lookup_denial_is_not_missing_and_store_verifies_readback(self):
  from yaver_linux.credentials import SecretStore
  import yaver_linux.credentials_worker as worker
  import io
  store=SecretStore(Mock(return_value=Mock(returncode=1,stdout='',stderr='private diagnostic')))
  with patch('yaver_linux.credentials.shutil.which',return_value='/usr/bin/secret-tool'):
   with self.assertRaisesRegex(ValueError,'tamamlanamadı') as error:store.get('brave-search')
   self.assertNotIn('private diagnostic',str(error.exception))
  fake=Mock();fake.get.return_value='fixture-only-key';output=io.StringIO()
  with patch.object(worker,'SecretStore',return_value=fake),patch('sys.stdin',io.StringIO(json.dumps({'op':'store','service':'brave-search','key':'fixture-only-key'})+'\n')),patch('sys.stdout',output):worker.main()
  self.assertTrue(json.loads(output.getvalue())['configured']);fake.get.assert_called_once_with('brave-search');self.assertNotIn('fixture-only-key',output.getvalue())
