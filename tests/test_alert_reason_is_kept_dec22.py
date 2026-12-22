"""22 Aralık: Muhafız'ın "drag" uyarısında neden, uzun yolun arkasında kesildi; Yaver "ayrıntı kesik" dedi."""
import unittest

from yaver_linux.app_context import _short_evidence


class AlertReason(unittest.TestCase):
    def test_a_long_path_does_not_push_the_reason_out(self):
        folder = "/tmp/araclar-1000/s/135280470825/scratchpad/pencere"
        text = _short_evidence(f"Süreç: drag (PID 27057) · Üst süreç: python (PID 26775) · Yol: {folder}/drag · "
                               f"Neden: geçici dizinden ({folder}) başlatıldı")
        for part in ("drag (PID 27057)", "Üst süreç: python", "/tmp/…/pencere/drag", "Neden: geçici dizinden", "başlatıldı"):
            self.assertIn(part, text)
        self.assertLessEqual(len(text), 220)

    def test_a_long_line_keeps_both_ends(self):
        text = _short_evidence("Baş " + "orta " * 100 + "Neden: son")
        self.assertTrue(text.startswith("Baş") and text.endswith("Neden: son"))
        self.assertLessEqual(len(text), 220)
        self.assertEqual(_short_evidence(None), "")


if __name__ == "__main__":
    unittest.main()
