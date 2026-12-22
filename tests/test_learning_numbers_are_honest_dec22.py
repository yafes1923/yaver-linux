"""22 Aralık: gerçek kayıtlarda toplam token önbellekten küçük görünüyordu; 8,5'e karşı 16 çağrılık gruplar "eşdeğer" sayılıyordu."""
import unittest

from yaver_linux.learning.presenter import present_measurable_stats


def stats(**given):
    return present_measurable_stats({"sufficient_data": True, **given}, [])


class HonestNumbers(unittest.TestCase):
    def test_the_total_contains_the_cached_part_for_every_provider(self):
        shown = stats(total_input_tokens=100, total_cached_tokens=900, total_uncached_input_tokens=100, total_output_tokens=10)
        self.assertIn("1.010 token (önbellekli: 900)", shown["total_tokens_tr"])

    def test_different_amounts_of_work_are_flagged_and_still_shown(self):
        row = {"before_avg_tool_calls": 8.5, "after_avg_tool_calls": 16.0, "duration_saved_pct": -74.2,
               "before_avg_duration_ms": 35805, "after_avg_duration_ms": 62364}
        shown = stats(duration_saved_pct=-74.2, duration_saved_ms=-26559, comparisons=[row])
        self.assertIn("daha yavaş", shown["duration_saving_tr"])
        self.assertTrue(shown["comparisons"][0]["complexity_mismatch"])
        self.assertTrue(shown["complexity_note_tr"])
        row["after_avg_tool_calls"] = 9.0
        self.assertFalse(stats(comparisons=[row])["comparisons"][0]["complexity_mismatch"])


if __name__ == "__main__":
    unittest.main()
