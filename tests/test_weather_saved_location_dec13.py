"""weather.forecast must use the saved location name before background geocoding fills weatherPlace.

2026-12-12 live: Settings → Kayıtlı konum "Çankaya, Ankara" saved, then "Yarın mont almam gerekir mi?"
→ "Hangi şehir veya ilçede olacaksınız?" because only the geocoded `weatherPlace` was consulted.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.agent.service import AgentService

PLACE = {"name": "Çankaya", "latitude": 39.9, "longitude": 32.86, "timezone": "Europe/Istanbul"}


class WeatherSavedLocationTests(unittest.TestCase):
    def _svc(self, td, prefs):
        ws = Path(td) / "ws"
        ws.mkdir()
        svc = AgentService(ws / "runtime", workspace_root=ws)
        svc._preferences_getter = lambda: prefs
        return svc

    def test_saved_name_is_geocoded_when_weather_place_missing(self):
        with tempfile.TemporaryDirectory() as td:
            svc = self._svc(td, {"savedLocation": "Çankaya, Ankara", "weatherPlace": {}})
            with patch("yaver_linux.network.services.locate", return_value=[PLACE]) as loc, \
                 patch("yaver_linux.network.services.forecast", return_value={"ok": True, "text": "Yarın 3°C"}), \
                 patch("yaver_linux.network.research_cache.cached_forecast", return_value=None):
                res = svc._weather_forecast_tool(days=2)
            loc.assert_called_once_with("Çankaya, Ankara")
            self.assertNotIn("Kayıtlı hava durumu konumu bulunmuyor", str(res))

    def test_location_use_disabled_still_asks(self):
        with tempfile.TemporaryDirectory() as td:
            svc = self._svc(td, {"savedLocation": "Çankaya, Ankara", "weatherPlace": {}, "locationUseAllowed": False})
            with patch("yaver_linux.network.services.locate") as loc:
                res = svc._weather_forecast_tool(days=1)
            loc.assert_not_called()
            self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()
