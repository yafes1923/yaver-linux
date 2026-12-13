"""Daily greeting (2026-12-12): natural, warm, weather-aware, varied, zero model quota."""
import unittest
from datetime import datetime, timedelta, timezone

from yaver_linux.audio.daily_greeting import build_daily_greeting_text, choose_greeting_variant, weather_sentence_tr

IST = timezone(timedelta(hours=3))
W = {"available": True, "location": "İstanbul", "temp_c": 7.4, "min_c": 4.0, "max_c": 11.6,
     "condition_tr": "parçalı bulutlu", "warning_tr": ""}


class NaturalGreetingTests(unittest.TestCase):
    def test_night_greeting_is_not_a_farewell(self):
        text = build_daily_greeting_text(datetime(2026, 12, 12, 1, 10, tzinfo=IST), "Enes")
        self.assertNotIn("İyi geceler", text)
        self.assertIn("Enes", text)

    def test_weather_sentence_uses_real_values_and_no_suffix_guessing(self):
        s = weather_sentence_tr(W)
        self.assertIn("İstanbul", s)
        self.assertIn("7 derece", s)
        self.assertIn("parçalı bulutlu", s)
        self.assertIn("12 derece", s)  # rounded max
        self.assertNotIn("İstanbul'da", s)
        self.assertEqual(weather_sentence_tr({"available": False}), "")
        self.assertIn("eksi 2 derece", weather_sentence_tr(dict(W, temp_c=-2.3)))
        self.assertIn("kuvvetli yağış", weather_sentence_tr(dict(W, warning_tr="kuvvetli yağış (18 mm)")))

    def test_greeting_includes_weather_and_stays_short(self):
        text = build_daily_greeting_text(datetime(2026, 12, 12, 9, 0, tzinfo=IST), "Enes", weather=W, variant=0)
        self.assertTrue(text.startswith("Günaydın Enes"))
        self.assertIn("7 derece", text)
        self.assertLessEqual(len(text), 240)

    def test_variant_changes_between_days_and_never_repeats_yesterday(self):
        seen = set()
        prev = None
        for d in range(1, 15):
            v = choose_greeting_variant(f"2026-12-{d:02d}", previous=prev)
            self.assertNotEqual(v, prev)
            seen.add(v)
            prev = v
        self.assertGreaterEqual(len(seen), 3)
        texts = {build_daily_greeting_text(datetime(2026, 12, 12, 9, tzinfo=IST), "Enes", variant=i) for i in range(4)}
        self.assertEqual(len(texts), 4)

    def test_weekday_context_is_correct(self):
        monday = build_daily_greeting_text(datetime(2026, 12, 14, 9, tzinfo=IST), "", variant=0)
        self.assertIn("hafta", monday.lower())
        saturday = build_daily_greeting_text(datetime(2026, 12, 12, 10, tzinfo=IST), "", variant=0)
        self.assertIn("hafta sonu", saturday.lower())


if __name__ == "__main__":
    unittest.main()


class WeatherPlaceResolutionTests(unittest.TestCase):
    def test_nearby_duplicates_resolve_but_distinct_places_stay_ambiguous(self):
        from yaver_linux.agent.startup_briefing import resolve_unambiguous_place
        cankaya = [{"name": "Çankaya, Ankara, Türkiye", "latitude": 39.918, "longitude": 32.863},
                   {"name": "Cankaya Heliport, Ankara, Türkiye", "latitude": 39.885, "longitude": 32.864}]
        self.assertEqual(resolve_unambiguous_place(cankaya)["latitude"], 39.918)
        ankara = [{"name": "Ankara, Ankara, Türkiye", "latitude": 39.92, "longitude": 32.85},
                  {"name": "Ankaran, Slovenya", "latitude": 45.58, "longitude": 13.74}]
        self.assertIsNone(resolve_unambiguous_place(ankara))
        self.assertIsNone(resolve_unambiguous_place([]))
