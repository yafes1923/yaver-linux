"""2026-12-13 live: saved location "Çankaya, Ankara"; "Çankaya'da hava nasıl" listed 7 Çankaya options."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication, QObject, Signal

from yaver_linux.network.controller import NetworkTools

PLACE = {"name": "Çankaya, Ankara, Türkiye Cumhuriyeti", "latitude": 39.9, "longitude": 32.86, "timezone": "Europe/Istanbul"}


class FakeJob(QObject):
    result = Signal(dict)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.requests = []

    def submit(self, request, timeout=None):
        self.requests.append(request)
        return True


class Prefs:
    def __init__(self, values):
        self.values = values
        self.path = Path(tempfile.gettempdir()) / 'jarvis-test-prefs.json'

    def set(self, **kw):
        self.values.update(kw)


class SavedPlaceNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _net(self):
        job = FakeJob()
        return NetworkTools(worker=job, preferences=Prefs({"savedLocation": "Çankaya, Ankara", "weatherPlace": dict(PLACE)})), job

    def test_name_of_saved_place_uses_saved_coordinates(self):
        for q in ("Çankaya", "çankaya", "Çankaya, Ankara", "Ankara Çankaya"):
            net, job = self._net()
            net.weather_query(q, 1, question=f"{q}'da bu akşam hava")
            self.assertEqual(job.requests[-1]["op"], "weather", q)
            self.assertEqual(job.requests[-1]["place"]["latitude"], 39.9)

    def test_other_place_still_geocodes(self):
        net, job = self._net()
        net.weather_query("Kadıköy", 1)
        self.assertEqual(job.requests[-1]["op"], "locate")

    def test_saved_name_without_coordinates_is_resolved_without_choice_list(self):
        job = FakeJob()
        net = NetworkTools(worker=job, preferences=Prefs({"savedLocation": "Çankaya, Ankara", "weatherPlace": {}}))
        questions = []
        net.question.connect(questions.append)
        net.weather_query("Çankaya", 1, question="Çankaya'da bu akşam hava")
        self.assertEqual(job.requests[-1], {**job.requests[-1], "op": "locate", "query": "Çankaya, Ankara"})
        cands = [{"name": "Çankaya, Mardin, Türkiye", "latitude": 37.3, "longitude": 40.7},
                 dict(PLACE)]
        job.result.emit(dict({"places": cands}, **net._request_context))
        self.assertEqual(questions, [])
        self.assertEqual(job.requests[-1]["op"], "weather")
        self.assertEqual(job.requests[-1]["place"]["latitude"], 39.9)


if __name__ == "__main__":
    unittest.main()
