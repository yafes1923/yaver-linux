"""Ses karıştırıcı sessizlik algılama (salt-okunur), wake-word ve Enerji Küresi V2 testleri (2026-12-14)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from yaver_linux.audio.mixer_state import (
    inspect_yaver_output_mixer_state,
    parse_wireplumber_stream_properties,
)
from yaver_linux.audio.wake_word import confirm_unbiased_wake


class VoiceMixerAndWakeV2Tests(unittest.TestCase):
    def test_wireplumber_muted_device_worker_detected_readonly(self):
        sample = """
[stream-properties]
Output/Audio:application.name:discord={"channelVolumes":[1.0, 1.0], "volume":1.0, "mute":false}
Output/Audio:media.name:device_worker.py={"channelMap":["FL", "FR"], "channelVolumes":[0.000064, 0.000064], "volume":1.0, "mute":true}
Input/Audio:media.name:device_worker.py={"mute":false, "channelVolumes":[1.0], "volume":1.0}
"""
        st = parse_wireplumber_stream_properties(sample)
        self.assertIsNotNone(st)
        self.assertTrue(st.muted)
        self.assertEqual(st.volume_pct, 4)
        self.assertIn("KDE Ses Karıştırıcısı", st.warning_tr)
        self.assertIn("device_worker.py", st.warning_tr)

    def test_wireplumber_unmuted_normal_volume_has_no_warning(self):
        sample = 'Output/Audio:media.name:device_worker.py={"channelVolumes":[0.729, 0.729], "volume":1.0, "mute":false}\n'
        st = parse_wireplumber_stream_properties(sample)
        self.assertIsNotNone(st)
        self.assertFalse(st.muted)
        self.assertFalse(st.low_volume)
        self.assertEqual(st.volume_pct, 90)
        self.assertEqual(st.warning_tr, "")

    def test_inspect_reads_custom_path_without_mutating_file(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "stream-properties"
            raw = 'Output/Audio:media.name:device_worker.py={"channelVolumes":[0.000064, 0.000064], "volume":1.0, "mute":true}\n'
            p.write_text(raw, encoding="utf-8")
            st = inspect_yaver_output_mixer_state(stream_properties_path=p, check_live=False, check_system_sink=False)
            self.assertTrue(st.muted)
            self.assertEqual(p.read_text(encoding="utf-8"), raw)

    def test_confirm_unbiased_wake_apostrophe_and_empty_confidence_guard(self):
        # Apostrophe tokenization fix: "Yavruyu'nun." stays single token 'yavruyun' -> yaver-shaped
        self.assertTrue(confirm_unbiased_wake("Yavruyu'nun."))
        # Tightened "ya da" rule: 3+ words without wake-like 3rd word rejected
        self.assertFalse(confirm_unbiased_wake("Ya da ne yapalım?"))
        self.assertTrue(confirm_unbiased_wake("Ya ver uyan"))
        # Empty unbiased decode rejected when Pass 1 was noisy/low-confidence
        self.assertFalse(confirm_unbiased_wake("", first_confidence={"noSpeechProb": 0.45, "avgLogprob": -0.8}))
        self.assertTrue(confirm_unbiased_wake("", first_confidence={"noSpeechProb": 0.12, "avgLogprob": -0.35}))
        # Known negatives still rejected
        self.assertFalse(confirm_unbiased_wake("Yavaş yavaş uyan"))
        self.assertFalse(confirm_unbiased_wake("Yeter artık uyan"))


if __name__ == "__main__":
    unittest.main()
