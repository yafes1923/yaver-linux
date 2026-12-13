import json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication
from yaver_linux.actions.catalog import recognize,make_plan,parameters
from yaver_linux.actions.readonly import execute
from yaver_linux.actions.controller import ActionService
from yaver_linux.actions.tasks import DesktopTasks,desktop_intent
from yaver_linux.security import Mode,PolicyError
from test_voice import FakeJob


class BasicModeAndDiagnosticsTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])

 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
  self.worker=FakeJob();self.registry=Mock()
  self.registry.resolve.side_effect=lambda app:json.dumps({'id':app+'.desktop','name':app.capitalize(),'program':'/fixture/'+app,'args':[],'fingerprint':'fp-'+app})
  self.launcher=Mock(return_value='Başlatma isteği gönderildi.');self.present=True
  self.service=ActionService(self.root/'runtime',worker=self.worker,registry=self.registry,launcher=self.launcher,presence=lambda:self.present)

 def tearDown(self):
  self.service.close();self.temp.cleanup()

 def test_stage2_app_focus_browser_and_running_apps_recognition_and_execution(self):
  self.assertEqual(recognize('Çalışan uygulamaları göster'),('desktop.windows',{}))
  self.assertEqual(recognize('Açık pencereleri göster'),('desktop.windows',{}))
  self.assertEqual(recognize("Dolphin penceresini öne getir"),('desktop.focus',{'app':'dolphin'}))
  self.assertEqual(recognize("Steam'i öne getir"),('desktop.focus',{'app':'steam'}))
  self.assertEqual(recognize("Şu pencereyi öne getir"),('desktop.focus',{'app':''}))
  with self.assertRaises(PolicyError):parameters('desktop.focus',{'app':''})
  self.assertEqual(recognize("Brave'i aç ve GitHub'a git"),('browser.open',{'site':'github'}))
  self.assertEqual(recognize("Tarayıcıda CachyOS'u aç"),('browser.open',{'site':'cachyos'}))
  self.assertEqual(recognize("Brave'de YouTube'u aç"),('browser.youtube',{}))
  checked=parameters('browser.open',{'site':'github'})
  self.assertEqual(checked['site'],'https://github.com/')
  with self.assertRaises(PolicyError):parameters('browser.open',{'site':'file:///etc/passwd'})
  self.service.set_mode(Mode.ROOT);self.service.setDesktopAllowed(True)
  self.service.propose("Brave'i aç ve GitHub'a git")
  self.service.approve()
  self.launcher.assert_called_once()
  self.assertEqual(self.launcher.call_args.args[1],['https://github.com/'])
  bridge=Mock();bridge.focus.return_value=True
  self.service.window_control=Mock(bridge=bridge,available=True)
  self.service.propose('Dolphin penceresini öne getir')
  self.service.approve()
  bridge.focus.assert_called_once_with('dolphin.desktop')
  self.assertIn('öne getirildi',self.service.status)

 def test_stage3_package_aur_and_pacman_log_commands(self):
  self.assertEqual(recognize('Hangi paketler güncellenecek?'),('packages.check',{}))
  self.assertEqual(recognize("VLC'yi kur"),('package.install',{'package':'vlc'}))
  self.assertEqual(recognize('vlc paketini kaldır'),('package.remove',{'package':'vlc'}))
  self.assertEqual(recognize('Bu programı kaldır'),('package.remove',{'package':''}))
  with self.assertRaises(PolicyError):make_plan('package.remove',{'package':''},Mode.ROOT)
  self.assertEqual(recognize('AUR paketlerini kontrol et'),('aur.check',{}))
  self.assertEqual(recognize('Son güncellemede ne değişti?'),('pacman.log',{}))
  runner=Mock(return_value=(0,'visual-studio-code-bin 1.90 -> 1.91\n'))
  with patch('yaver_linux.actions.readonly.capabilities',return_value={'tools':{'paru':True}}):
   out=execute('aur.check',{},runner)
  self.assertIn('visual-studio-code-bin',out)
  out_log=execute('pacman.log',{},runner)
  self.assertTrue('pacman.log' in out_log or 'Son paket' in out_log)

 def test_stage4_multistep_natural_language_tasks(self):
  tasks=DesktopTasks(self.service,lambda:self.service._mode)
  try:
   self.service.set_mode(Mode.ROOT)
   for phrase,expected_kind,step_count in [
    ('Yaver, VLC kur ve ardından aç.','install_and_launch',4),
    ("Dolphin'i aç ve öne getir.",'open_and_focus',3),
    ("Steam'i aç, oyun indirmeyi başlat ve tamamlanınca haber ver.",'steam_download',4),
    ('Güncellemeleri kontrol et ve yedek al.','check_and_snapshot',3),
   ]:
    self.assertEqual(desktop_intent(phrase)[0],expected_kind,phrase)
    self.assertIsNone(recognize(phrase),phrase)
    self.assertTrue(tasks.prepare(phrase))
    self.assertEqual(len(tasks.steps),step_count,phrase)
    self.assertEqual(tasks.state,'Planlandı')
  finally:
   tasks.close()

 def test_stage5_system_diagnostics_and_scheduled_reminders(self):
  self.assertEqual(recognize('Hatalı servisleri bul'),('services.failed',{}))
  self.assertEqual(recognize('Kernel ve GPU hatalarını araştır'),('kernel.errors',{}))
  self.assertEqual(recognize('İnternet bağlantısını kontrol et'),('network.check',{}))
  self.assertEqual(recognize('Büyük dosyaları analiz et'),('files.large',{}))
  self.assertEqual(recognize('Yaver, bilgisayar neden kasıyor?'),('system.slowness',{}))
  self.assertEqual(recognize('3 saat sonra bilgisayarı kapat'),('power.schedule',{'minutes':'180'}))
  self.assertEqual(recognize('30 dakika sonra bana haber ver'),('reminder.schedule',{'minutes':'30','note':'Hatırlatma zamanı geldi.'}))
  self.assertEqual(recognize('15 dakika sonra toplantıya katıl diye hatırlat'),('reminder.schedule',{'minutes':'15','note':'toplantıya katıl'}))
  self.assertEqual(recognize('Zamanlanmış görevleri göster'),('reminder.list',{}))
  self.assertEqual(recognize('Hatırlatıcıyı iptal et'),('reminder.cancel',{}))
  self.assertEqual(recognize('İndirme bitince bildirim gönder'),('watch.notify',{'event':'download'}))
  self.assertEqual(recognize('Güncellemeler tamamlanınca haber ver'),('watch.notify',{'event':'update'}))
  runner=Mock(return_value=(0,'0 loaded units listed.'))
  self.assertIn('başarısız (failed) durumda systemd servisi görünmüyor',execute('services.failed',{},runner))
  runner_err=Mock(return_value=(0,'Nov 03 kernel: amdgpu: ring gfx_0.0.0 timeout\n'))
  self.assertIn('amdgpu',execute('kernel.errors',{},runner_err))
  slow_out=execute('system.slowness',{},runner,structured=True)['details']
  self.assertIn('Ölçümler: CPU %',slow_out)
  self.service.set_mode(Mode.ROOT);self.service.setDesktopAllowed(True)
  self.service.propose('30 dakika sonra bana haber ver')
  self.service.approve()
  self.assertIn('30 dakika sonrası için hatırlatıcı kuruldu',self.service.status)
  self.assertIn('oturumu kapatılırsa',self.service.status)
  self.service.propose('Zamanlanmış görevleri göster')
  self.service.execute()
  self.assertIn('Hatırlatma zamanı geldi.',self.service.output)
  self.service.propose('Hatırlatıcıyı iptal et')
  self.service.approve()
  self.assertIn('1 aktif hatırlatıcı iptal edildi',self.service.status)

 def test_stage6_files_downloads_and_snapshots(self):
  self.assertEqual(recognize('İndirilenler klasörünü analiz et'),('downloads.analyze',{}))
  self.assertEqual(recognize('Dosya ara: config'),('files.search',{'query':'config'}))
  self.assertEqual(recognize('Son yedekleri göster'),('snapshots.list',{'config':'root'}))
  self.assertEqual(recognize("Son snapshot'ın durumunu kontrol et"),('snapshots.list',{'config':'root'}))
  self.assertEqual(recognize('Bu güncellemeden önce yedek al'),('snapshot.create',{'config':'root'}))
  with patch('pathlib.Path.home',return_value=self.root):
   dl=self.root/'Downloads';dl.mkdir()
   (dl/'ornek.zip').write_bytes(b'x'*2048)
   (dl/'notlar.pdf').write_bytes(b'y'*1024)
   dl_out=execute('downloads.analyze',{})
   self.assertIn('toplam 2 dosya',dl_out);self.assertIn('Arşiv: 1',dl_out);self.assertIn('Belge: 1',dl_out)
   search_out=execute('files.search',{'query':'ornek'})
   self.assertIn('~/Downloads/ornek.zip',search_out)
   with self.assertRaises(PolicyError):parameters('folder.create',{'newpath':'../escape'})
   with self.assertRaises(PolicyError):parameters('folder.create',{'newpath':'.gizli'})
   self.service.set_mode(Mode.ROOT);self.service.setDesktopAllowed(True)
   self.service.propose('Klasör oluştur: YeniProje')
   self.service.approve()
   self.assertTrue((self.root/'YeniProje').is_dir())
   with self.assertRaises(PolicyError):parameters('folder.create',{'newpath':'YeniProje'})


if __name__=='__main__':
 unittest.main()
