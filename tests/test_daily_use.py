import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
import tempfile
import unittest
from yaver_linux.preferences import Preferences
from yaver_linux.network.controller import NetworkTools
from yaver_linux.system_info import software_info, update_suggestion
from yaver_linux.diagnostics import sanitize, report
from yaver_linux.telemetry import TelemetryReader
from test_voice import FakeJob
from PySide6.QtCore import QCoreApplication


class DailyUseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_name_and_location_survive_restart_and_forecast_uses_saved_coordinates(self):
        with tempfile.TemporaryDirectory() as directory:
            prefs = Preferences(directory); prefs.set(addressName='Enes')
            job = FakeJob(); tools = NetworkTools(worker=job, preferences=prefs)
            tools.saveLocation('Palandöken');tools.weather(15)
            job.result.emit(dict({'places':[{'id':'1','name':'Palandöken, Erzurum','latitude':39.8,'longitude':41.2}]},**tools._request_context))
            tools.choose(0)
            saved = Preferences(directory)
            self.assertEqual(saved.values['addressName'],'Enes')
            second = NetworkTools(worker=FakeJob(), preferences=saved)
            self.assertEqual(second.location,'Palandöken, Erzurum')
            second.weather(15)
            self.assertEqual(second.worker.requests[-1]['place']['latitude'],39.8)
            self.assertEqual(second.worker.requests[-1]['days'],15)
            saved.set(addressName=''); self.assertEqual(Preferences(directory).values['addressName'],'')

    def test_invalid_coordinates_not_restored_and_cancel_discards_late_result(self):
        with tempfile.TemporaryDirectory() as directory:
            prefs=Preferences(directory); prefs.set(weatherPlace={'name':'X','latitude':999,'longitude':3})
            job=FakeJob(); tools=NetworkTools(worker=job,preferences=prefs)
            self.assertIsNone(tools.place)
            tools.locate('test'); tools.cancel(); job.result.emit({'places':[{'name':'late'}]})
            self.assertEqual(tools.places,[])

    def test_distribution_and_installed_manager_must_both_match(self):
        arch=software_info({'ID':'cachyos','ID_LIKE':'arch'}, lambda cmd: '/usr/bin/pacman' if cmd=='pacman' else None)
        self.assertIn('pacman -Syu',update_suggestion(arch))
        unknown=software_info({'ID':'unknown'}, lambda _: '/usr/bin/pacman')
        self.assertNotIn('sudo',update_suggestion(unknown))
        missing=software_info({'ID':'arch'},lambda _: None)
        self.assertNotIn('sudo',update_suggestion(missing))

    def test_diagnostics_scrub_secrets_urls_paths_and_exclude_event_contents(self):
        dirty='access_token="oauth-secret" password=pass123 Bearer bearer-secret sk-fixture12345 /home/alice/private/file https://auth.openai.com/?code=oauth user@example.org'
        cleaned=sanitize(dirty)
        for secret in ('oauth-secret','pass123','bearer-secret','fixture12345','alice','code=','example.org'):
            self.assertNotIn(secret,cleaned)
        text=report({}, {}, [{'kind':'hata','time':'12:00','detail':'private conversation'}], {})
        self.assertNotIn('private conversation',text)
        self.assertIn('12:00',text)

    def test_gpu_integer_percent_no_smoothing_and_out_of_range_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'class/drm/card1/device'; path.mkdir(parents=True)
            reader=TelemetryReader(Path(directory))
            for raw,expected in [('100',100),('0',0),('101',None),('nan',None),('3.7',None),('bad',None)]:
                (path/'gpu_busy_percent').write_text(raw)
                self.assertEqual(reader.gpu()['usage'],expected,raw)
