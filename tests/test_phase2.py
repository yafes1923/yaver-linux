import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import socket
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from PySide6.QtCore import QCoreApplication, QObject, Signal
from yaver_linux.network.services import forecast, locate, search, get_json, PinnedHTTPS
from yaver_linux.network.controller import NetworkTools
from yaver_linux.providers.sandbox import config_overrides, sandbox_command
from yaver_linux.preferences import Preferences
from yaver_linux.session import SessionManager
from yaver_linux.telemetry import TelemetryReader, friendly_sensors
from yaver_linux.intents import network_intent
from yaver_linux.providers.codex import CodexProvider
from test_voice import FakeJob


class NetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_weather_reports_actual_horizon_and_missing_values(self):
        data = {'daily': {'time':['2026-11-01', '2026-11-02'], 'temperature_2m_max':[10, None],
                         'temperature_2m_min':[0, -2], 'weather_code':[0, 71]}}
        fetch = MagicMock(return_value=data)
        result = forecast({'latitude':39, 'longitude':41, 'name':'Palandöken'}, 15, fetch)
        self.assertEqual(fetch.call_args.args[2]['forecast_days'], 15)
        self.assertEqual(result['days'], 2)
        self.assertIn('İstenen: 15 gün; sağlayıcıdan alınan: 2 gün', result['details'])
        self.assertIn('Ölçüm yok', result['text'])
        self.assertTrue(result['sources'])
        forecast({'latitude':39, 'longitude':41, 'name':'Palandöken'}, 30, fetch)
        self.assertEqual(fetch.call_args.args[2]['forecast_days'], 16)

    def test_location_is_user_input_and_search_has_sources(self):
        fetch = MagicMock(return_value={'results':[{'id':1,'name':'Palandöken','admin1':'Erzurum','country':'Türkiye','latitude':39,'longitude':41}]})
        self.assertIn('Erzurum', locate('Palandöken', fetch)[0]['name'])
        self.assertEqual(fetch.call_args.args[2]['name'], 'Palandöken')
        fetch.return_value = {'query':{'search':[{'title':'Linux','timestamp':'2026-11-01'}]}}
        result = search('Linux', fetch)
        self.assertEqual(result['sources'][0]['url'],'https://tr.wikipedia.org/wiki/Linux')
        self.assertIn('genel web/haber araması değildir', result['text'])

    def test_uniquely_exact_city_beats_its_airport_geocoder_matches(self):
        fetch=MagicMock(return_value={'results':[
            {'id':1,'name':'Erzurum','admin1':'Erzurum','country':'Türkiye','latitude':39.9,'longitude':41.2},
            {'id':2,'name':'Erzurum Havaalanı','admin1':'Erzurum','country':'Türkiye','latitude':39.95,'longitude':41.17}]})
        places=locate('Erzurum',fetch)
        self.assertEqual(len(places),1)
        self.assertEqual(places[0]['id'],'1')

    def test_private_dns_and_unknown_host_are_denied(self):
        with self.assertRaises(ValueError): get_json('127.0.0.1', '/', {})
        for address in ['127.0.0.1', '192.168.1.1', '169.254.169.254', '::1']:
            with self.subTest(address=address), patch('socket.getaddrinfo', return_value=[(2,1,6,'',(address,443))]), patch('socket.create_connection') as connect:
                with self.assertRaises(ValueError): PinnedHTTPS('api.open-meteo.com').connect()
                connect.assert_not_called()

    def test_redirects_and_oversized_responses_are_denied(self):
        with patch('yaver_linux.network.services.PinnedHTTPS') as connection:
            response = connection.return_value.getresponse.return_value
            response.status = 302
            with self.assertRaises(ValueError): get_json('api.open-meteo.com', '/v1/forecast', {})
            response.status = 200
            response.read.return_value = b'x' * 1_000_001
            with self.assertRaises(ValueError): get_json('api.open-meteo.com', '/v1/forecast', {})

    def test_offline_failure_and_ambiguous_location_do_not_guess(self):
        job = FakeJob(); network = NetworkTools(worker=job); errors=[]
        network.question.connect(errors.append)
        network.weather_query('Palandöken',15)
        job.result.emit(dict({'places':[{'name':'A'},{'name':'B'}]},**network._request_context))
        self.assertIsNone(network.place)
        self.assertEqual(len(job.requests), 1)
        self.assertTrue(errors)
        network.check(); job.failed.emit('Ağ yok')
        self.assertFalse(network.busy)
        self.assertEqual(network.status, 'Ağ yok')

    def test_natural_weather_request_and_explicit_search(self):
        self.assertEqual(network_intent("Yaver, Erzurum Palandöken'de önümüzdeki 15 gün hava nasıl?"), ('weather','Palandöken',15))
        self.assertEqual(network_intent('/ara Linux'), ('search','Linux',0))
        self.assertIsNone(network_intent('Merhaba Yaver'))


class SensorTests(unittest.TestCase):
    def test_known_labels_only_and_gpu_device_match(self):
        rows = [{'name':name,'label':label,'value':40,'source':str(i),'device':'gpu' if name=='amdgpu' else str(i)}
                for i,(name,label) in enumerate([('k10temp','Tctl'),('amdgpu','edge'),('amdgpu','mem'),
                                                ('amdgpu','junction'),('nvme','Composite'),('nvme','Sensor 2'),('spd5118','temp1')])]
        titles = [x['title'] for x in friendly_sensors(rows,'gpu')]
        self.assertEqual(titles,['İşlemci sıcaklığı','Ekran kartı sıcaklığı','Ekran kartı bellek sıcaklığı','SSD sıcaklığı'])
        self.assertEqual(len(friendly_sensors(rows,'other-gpu')),2)

    def test_amd_zero_invalid_and_positive_fan_values(self):
        with tempfile.TemporaryDirectory() as directory:
            hw = Path(directory)/'class/hwmon/hwmon0'; hw.mkdir(parents=True)
            (hw/'name').write_text('amdgpu')
            reader = TelemetryReader(Path(directory))
            for raw, expected in [('0',None),('invalid',None),('900',900)]:
                (hw/'fan1_input').write_text(raw)
                self.assertEqual(reader.sensors()[1][0]['value'],expected)
            (hw/'fan1_input').unlink()
            self.assertIsNone(reader.sample()['gpuFans'][0]['value'])


class FakeProvider(QObject):
    transportLost = Signal()
    authenticatedChanged = Signal(bool)
    def __init__(self):
        super().__init__(); self.secret_socket=None; self.ready=True; self.starts=0; self.closes=0; self.logged_out=False
    def connect_service(self): self.starts += 1
    def close(self): self.closes += 1
    def logout(self, callback): self.logged_out=True; callback()


class SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_no_file_store_fallback_or_home_mount(self):
        for option in ('file','auto'):
            with self.assertRaises(ValueError): config_overrides(option)
        options = config_overrides('keyring')
        self.assertIn('cli_auth_credentials_store="keyring"',options)
        with patch('yaver_linux.providers.sandbox.shutil.which',return_value='/usr/bin/bwrap'):
            command = sandbox_command(Path('/fixture/codex'), ['app-server'])
        self.assertNotIn('DBUS_SESSION_BUS_ADDRESS',command)
        self.assertIn('--clearenv',command)

    def test_isolated_profile_gets_own_codex_keyring_namespace(self):
        """Owner's Yaver uses CODEX_HOME=/state; Codex derives its keyring entry from that path.

        A test profile must never read, refresh or delete that entry, yet must keep its own login across
        restarts (2026-12-13 live root cause: forced ephemeral store → every restart demanded a browser login).
        """
        with patch('yaver_linux.providers.sandbox.shutil.which', return_value='/usr/bin/bwrap'):
            owner = sandbox_command(Path('/fixture/codex'), ['app-server'])
            with patch.dict('os.environ', {'YAVER_ISOLATED_PROFILE': '/fixture/profile-a'}):
                first = sandbox_command(Path('/fixture/codex'), ['app-server'])
            with patch.dict('os.environ', {'YAVER_ISOLATED_PROFILE': '/fixture/profile-b'}):
                second = sandbox_command(Path('/fixture/codex'), ['app-server'])
        home = lambda command: command[command.index('CODEX_HOME') + 1]
        self.assertEqual(home(owner), '/state')
        self.assertTrue(home(first).startswith('/state/profile-'))
        self.assertNotEqual(home(first), home(second))
        self.assertIn(home(first), first[first.index('--dir', first.index('/state')):])
        self.assertLess(first.index(home(first)), first.index('--chdir'))

    def test_isolated_profile_may_remember_its_own_session(self):
        provider = FakeProvider(); session = SessionManager(provider)
        with patch.dict('os.environ', {'YAVER_ISOLATED_PROFILE': '/fixture/profile-a', 'DBUS_SESSION_BUS_ADDRESS': ''}):
            session.connect_service(True)
        self.assertTrue(session.remember)
        session.disconnect()

    def test_retry_bounded_and_manual_close_does_not_logout(self):
        provider = FakeProvider(); session = SessionManager(provider)
        session.connect_service(False)
        for _ in range(7): provider.transportLost.emit()
        self.assertEqual(session.attempts,5)
        session.disconnect()
        self.assertFalse(session.retry.isActive())
        self.assertFalse(provider.logged_out)
        provider.transportLost.emit()
        self.assertFalse(session.retry.isActive())
        session.logout()
        self.assertTrue(provider.logged_out)

    def test_missing_keyring_bridge_fails_closed(self):
        session=SessionManager(FakeProvider()); messages=[];session.status.connect(messages.append)
        with patch.dict('os.environ', {'DBUS_SESSION_BUS_ADDRESS':''}):
            session.connect_service(True)
        self.assertFalse(session.desired)
        self.assertTrue(messages)
        self.assertEqual(session.provider.starts,0)
        session.disconnect()

    def test_network_failure_does_not_claim_expired_credentials(self):
        message = CodexProvider._error_text('account/read',{'message':'authentication server unreachable'})
        self.assertNotIn('Yeniden giriş',message)
        self.assertIn('Yeniden giriş',CodexProvider._error_text('account/read',{'message':'401'}))

    def test_non_secret_preferences_survive_restart_only_in_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            prefs=Preferences(directory)
            prefs.set(rememberSession=True, autoConnect=True, token='do-not-save')
            other=Preferences(directory)
            self.assertTrue(other.values['rememberSession'])
            self.assertNotIn('token',other.path.read_text())
            self.assertEqual(other.path.stat().st_mode & 0o777,0o600)


if __name__ == '__main__': unittest.main()
