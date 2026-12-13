import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import sqlite3
import tempfile
import unittest
from datetime import datetime,timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo
from PySide6.QtCore import QObject, Signal, QCoreApplication
from yaver_linux.network.controller import NetworkTools
from yaver_linux.network.location import LocationService
from yaver_linux.memory_store import MemoryStore
from yaver_linux.preferences import Preferences
from yaver_linux.intents import network_intent
from yaver_linux.presentation import message_blocks
from yaver_linux.audio.conversation import VoiceConversation
from test_voice import FakeJob, FakeAudio


class FakeLocation(QObject):
    located=Signal(dict); failed=Signal(str)
    def __init__(self): super().__init__(); self.requests=0
    def request(self): self.requests+=1
    def cancel(self): pass


class Phase31Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QCoreApplication.instance() or QCoreApplication([])

    def test_chat_location_fallback_choice_and_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            preferences=Preferences(directory); job=FakeJob(); locator=FakeLocation()
            network=NetworkTools(worker=job,preferences=preferences,location_service=locator)
            questions=[]; network.question.connect(questions.append)
            network.weather(15)
            self.assertIn('Hangi şehir',questions[-1]); self.assertEqual(locator.requests,0)
            network.location_reply('Ankara')
            self.assertEqual(job.requests[-1]['query'],'Ankara')
            places=[{'id':'a','name':'Ankara fixture A','latitude':39,'longitude':32},
                    {'id':'b','name':'Ankara fixture B','latitude':40,'longitude':33}]
            job.result.emit(dict({'places':places},**network._request_context))
            self.assertIsNone(network.place)
            self.assertIn('Numarasını',questions[-1])
            network.location_reply('2')
            self.assertEqual(job.requests[-1]['place']['id'],'b')
            self.assertEqual(job.requests[-1]['days'],15)
            self.assertEqual(Preferences(directory).values['weatherPlace'],{})

    def test_auto_location_opt_in_denial_and_disable_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            preferences=Preferences(directory); job=FakeJob(); locator=FakeLocation()
            network=NetworkTools(worker=job,preferences=preferences,location_service=locator)
            questions=[]; network.question.connect(questions.append)
            network.setAutoLocation(True); network.weather(7)
            self.assertEqual(locator.requests,1)
            locator.failed.emit('İzin reddedildi')
            self.assertFalse(network.busy); self.assertTrue(network.awaiting_reply)
            self.assertIn('Hangi şehir',questions[-1])
            network.weather(7); network.setAutoLocation(False)
            self.assertFalse(network.busy); self.assertTrue(network.awaiting_reply)
            network.cancel()
            count=len(questions); locator.failed.emit('Geç yanıt')
            self.assertEqual(len(questions),count)

    def test_approximate_location_is_not_persisted_as_precise_user_location(self):
        with tempfile.TemporaryDirectory() as directory:
            prefs=Preferences(directory); job=FakeJob(); locator=FakeLocation()
            network=NetworkTools(worker=job,preferences=prefs,location_service=locator)
            network.setAutoLocation(True); network.weather(7)
            locator.located.emit({'id':'geoclue','name':'İzinli yaklaşık konum','latitude':39.91,'longitude':32.86})
            self.assertEqual(job.requests[-1]['op'],'weather')
            self.assertEqual(Preferences(directory).values['weatherPlace'],{})

    def test_missing_geoclue_and_denied_permission_do_not_enable_tracking(self):
        location=LocationService(); errors=[]; location.failed.connect(errors.append)
        with patch('PySide6.QtPositioning.QGeoPositionInfoSource.availableSources',return_value=[]):
            location.active=True; location._start()
        self.assertFalse(location.active); self.assertIn('GeoClue',errors[-1])

    def test_fenced_code_is_plain_and_preserves_clipboard_contents(self):
        blocks=message_blocks('Açıklama\n```sh\nsudo pacman -Syu\n```\nSonuç <img src="https://example.invalid/x">')
        self.assertEqual([x['code'] for x in blocks],[False,True,False])
        self.assertEqual(blocks[1]['text'],'sudo pacman -Syu')
        self.assertIn('<img',blocks[2]['text']) # renderer remains PlainText
        self.assertEqual(message_blocks('```python\nprint(1)')[0]['text'],'print(1)')

    def test_disk_cards_do_not_repeat_btrfs_subvolumes_or_bind_mounts(self):
        from types import SimpleNamespace
        from yaver_linux.system_info import disk_inventory
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); disk=root/'nvme0n1'; (disk/'device').mkdir(parents=True)
            (disk/'size').write_text('2000000'); (disk/'device/model').write_text('Fixture disk')
            mounts=[SimpleNamespace(device='/dev/nvme0n1p2',fstype='btrfs',mountpoint=p) for p in ('/','/home','/srv','/home/fixture/project/.git')]
            mounts.append(SimpleNamespace(device='/dev/nvme0n1p1',fstype='vfat',mountpoint='/boot'))
            stats=SimpleNamespace(used=100,total=200,percent=50)
            with patch('yaver_linux.system_info.psutil.disk_partitions',return_value=mounts),patch('yaver_linux.system_info.psutil.disk_usage',return_value=stats) as usage:
                info=disk_inventory(root)
                self.assertEqual(usage.call_count,2)
                self.assertEqual(len(info),1); self.assertEqual(info[0]['model'],'Fixture disk')
                self.assertNotIn('.git',info[0]['usage']); self.assertIn('/boot',info[0]['usage'])

    def test_new_memory_defaults_and_legacy_master_off_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            store=MemoryStore(directory)
            self.assertTrue(store.settings()['enabled']); self.assertTrue(store.settings()['history'])
            store.configure(False,False,False); store.close()
            store=MemoryStore(directory)
            self.assertFalse(store.settings()['enabled']); self.assertFalse(store.settings()['history']); store.close()
        with tempfile.TemporaryDirectory() as directory:
            db=sqlite3.connect(Path(directory)/'memory.sqlite3')
            db.execute('CREATE TABLE settings(id INTEGER PRIMARY KEY,enabled INTEGER,history INTEGER,voice INTEGER)')
            db.execute('INSERT INTO settings VALUES(1,0,1,0)'); db.execute('PRAGMA user_version=1'); db.commit(); db.close()
            store=MemoryStore(directory)
            settings=store.settings()
            self.assertFalse(settings['enabled']); self.assertTrue(settings['history']); self.assertFalse(settings['separate'])
            self.assertFalse(store.append_turn('x',[])) # legacy effective master-off remains off
            store.close()

    def test_microphone_connected_is_not_listening_and_errors_are_distinct(self):
        with tempfile.TemporaryDirectory() as directory:
            audio=FakeAudio(); voice=VoiceConversation(Preferences(directory),audio=audio,stt=FakeJob(),tts=FakeJob())
            try:
                voice.refreshDevices()
                self.assertIn('bağlı',voice.microphoneStatus); self.assertFalse(voice.microphoneActive)
                self.assertEqual(audio.started,0)
                voice._error('Mikrofon izni reddedildi')
                self.assertIn('reddedildi',voice.microphoneStatus)
                voice.refreshDevices(); self.assertIn('reddedildi',voice.microphoneStatus)
                voice._devices([],[]); self.assertIn('bulunamadı',voice.microphoneStatus)
                voice._error('Mikrofon kaydı kesildi'); self.assertIn('hatası',voice.microphoneStatus)
            finally: voice.close()

class RoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QCoreApplication.instance() or QCoreApplication([])

    def test_general_search_and_verified_update_questions_use_local_routes_not_model(self):
        from yaver_linux.controller import Controller
        with tempfile.TemporaryDirectory() as directory:
            controller=Controller(Path(directory))
            try:
                with patch.object(controller.provider,'send') as model, patch.object(controller.network.worker,'submit',return_value=True) as request:
                    self.assertTrue(controller.sendMessage('Gram altın kaç TL?'))
                    self.assertEqual(request.call_args.args[0]['op'],'market')
                    self.assertEqual(request.call_args.args[0]['product'],'XAU-TRY-GRAM')
                    self.assertFalse(model.called)
                    controller.network.worker.failed.emit('Kaynak erişilemiyor; test senaryosu.')
                    self.assertFalse(controller.busy)
                    controller._metrics={'inventory':{'software':{'id':'arch','packageManager':'pacman'}}}
                    self.assertTrue(controller.sendMessage('Bilgisayarımı nasıl güncellerim?'))
                    self.assertIn('```sh\nsudo pacman -Syu',controller.messages[-1]['text'])
                    self.assertFalse(model.called)
            finally: controller.close()

    def test_event_store_never_persists_known_credentials(self):
        from yaver_linux.storage import EventStore
        with tempfile.TemporaryDirectory() as directory:
            store=EventStore(Path(directory))
            try:
                store.add('hata','password=private-fixture api_key=hidden-key')
                self.assertNotIn('private-fixture',str(store.recent()))
                self.assertNotIn('hidden-key',str(store.recent()))
            finally: store.close()
