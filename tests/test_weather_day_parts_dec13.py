"""Day-part weather answers (2026-12-12 live: tomorrow's -0.5 °C night minimum was reported as the morning temperature)."""
import unittest
from datetime import datetime

from yaver_linux.network.services import TURKEY_TZ, _asked_day_parts, _hourly_day_parts, forecast


def _fake_fetch(_host, _path, params):
    hours = [f"2026-12-{d:02d}T{h:02d}:00" for d in (12, 13) for h in range(24)]
    temps = [(-0.5 if h == 23 else 7.0 if 6 <= h <= 11 else 4.0) for _d in (12, 13) for h in range(24)]
    assert "hourly" in params
    return {
        "current": {"temperature_2m": 5.0},
        "daily": {"time": ["2026-12-12", "2026-12-13"], "temperature_2m_max": [8.0, 8.0],
                  "temperature_2m_min": [-0.5, -0.5], "precipitation_probability_max": [80, 100],
                  "weather_code": [80, 80], "snowfall_sum": [0, 0], "precipitation_sum": [1, 2],
                  "wind_speed_10m_max": [10, 10]},
        "hourly": {"time": hours, "temperature_2m": temps, "apparent_temperature": temps,
                   "precipitation_probability": [90] * len(hours)},
    }


class WeatherDayPartTests(unittest.TestCase):
    def test_asked_parts(self):
        self.assertEqual(_asked_day_parts("Yarın sabah mont gerekir mi?"), ["sabah"])
        self.assertEqual(_asked_day_parts("hafta sonu hava nasıl"), [])

    def test_night_hours_after_midnight_belong_to_previous_evening(self):
        parts = _hourly_day_parts({"time": ["2026-12-13T02:00"], "temperature_2m": [-1.0]})
        self.assertIn("gece", parts["2026-12-12"])

    def test_morning_question_reports_morning_range_for_named_day_only(self):
        place = {"name": "Çankaya", "latitude": 39.9, "longitude": 32.86}
        now = datetime(2026, 12, 12, 23, 0, tzinfo=TURKEY_TZ)
        res = forecast(place, 2, fetch=_fake_fetch, question="Yarın sabah mont almam gerekir mi?", now=now)
        text = res["text"].split("```")[0]
        self.assertIn("Yarın sabah (06–11): 7,0–7,0 °C", text)
        self.assertNotIn("Bugün sabah", text)


if __name__ == "__main__":
    unittest.main()
