import json,sys,tempfile,unittest,os
from pathlib import Path
from unittest.mock import Mock,patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication
from yaver_linux.actions.steam import SteamLibrary,launch_args
from yaver_linux.actions.catalog import recognize
from yaver_linux.actions.controller import ActionService
from yaver_linux.security import Mode,PolicyError
from test_voice import FakeJob

class SteamTaskTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.apps=self.root/'steamapps';self.apps.mkdir()
  self.binary=self.apps/'common/Counter-Strike 2/game/bin/linuxsteamrt64/cs2';self.binary.parent.mkdir(parents=True);self.binary.write_text('fixture, never executed');self.binary.chmod(0o700)
  self.manifest=self.apps/'appmanifest_730.acf';self.manifest.write_text('"AppState" { "appid" "730" "StateFlags" "4" "installdir" "Counter-Strike 2" }')
  self.library=SteamLibrary([self.root])
 def tearDown(self):self.temp.cleanup()
 def test_installed_game_and_missing_game_without_downloading(self):
  self.assertEqual(self.library.installed()['appid'],'730')
  self.manifest.unlink()
  with self.assertRaisesRegex(PolicyError,'indirme yapılmadı'):self.library.installed()
 def test_wrong_appid_traversal_update_required_and_truncated_manifest_rejected(self):
  for data in ('"AppState" { "appid" "999" "StateFlags" "4" "installdir" "Counter-Strike 2" }',
               '"AppState" { "appid" "730" "StateFlags" "6" "installdir" "Counter-Strike 2" }',
               '"AppState" { "appid" "730" "StateFlags" "4" "installdir" "../escape" }','"AppState" { "appid" "730"'):
   self.manifest.write_text(data)
   with self.assertRaises((PolicyError,ValueError)):self.library.installed()
 def test_game_process_matches_executable_and_current_user_only(self):
  proc=Mock();proc.info={'pid':30,'uids':Mock(real=os.getuid()),'exe':str(self.binary.resolve()),'create_time':1}
  wrong=Mock();wrong.info=dict(proc.info,pid=31,exe='/other/cs2')
  with patch('psutil.process_iter',return_value=[proc,wrong]):self.assertEqual(len(self.library.running()),1)
 def test_fixed_launch_urls_close_and_turkish_aliases(self):
  self.assertEqual(launch_args('steam.start',{}),['-applaunch','730'])
  self.assertEqual(launch_args('steam.close',{}),['-shutdown'])
  for text,action in [("Steam'den CS2'yi çalıştır",'steam.start'),("Brave'de YouTube'u aç",'browser.youtube'),('Steam kütüphanemi aç','steam.library'),("Steam'i kapat",'desktop.close'),('CS2 çalışıyor mu?','steam.status')]:self.assertEqual(recognize(text)[0],action)
 def test_launch_is_simulated_and_request_not_claimed_as_running_game(self):
  registry=Mock();registry.resolve.return_value=json.dumps({'program':'/fixture/steam','fingerprint':'x'});launcher=Mock(return_value='Başlatma isteği gönderildi.')
  service=ActionService(self.root/'runtime',worker=FakeJob(),registry=registry,launcher=launcher,presence=lambda:True);service.games=self.library
  try:
   service.set_mode(Mode.ROOT);service.setDesktopAllowed(True);service.propose("Steam'den CS2'yi çalıştır");service.approve()
   self.assertEqual(launcher.call_args.args[1],['-applaunch','730']);self.assertIn('kanıtı değildir',service.status)
  finally:service.close()
