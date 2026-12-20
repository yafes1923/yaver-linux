"""Focused regression tests for Alan 2 (voice/wake reliability) and Alan 7 (gaming throttle & config guard)."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from yaver_linux.actions.screen_watch import ScreenWatch
from yaver_linux.audio.providers import speech_summary
from yaver_linux.audio.wake_word import (
    WakeWordMonitor,
    confirm_unbiased_wake,
    match_wake_phrase,
)
from yaver_linux.config_guard import AtomicConfigTransaction, user_config_mutation_allowed
from yaver_linux.security import PolicyError
from yaver_linux import workload_state


class WakeWordReliabilityTests(unittest.TestCase):
    def test_sensitivity_curve_is_monotonic_decreasing_threshold(self) -> None:
        """Higher sensitivity must LOWER the Silero speech threshold (not raise it)."""
        seen_thresholds: list[float] = []

        class _FakeSilero:
            available = True

            def _ensure_loaded(self):
                return True

            def reset(self):
                pass

            def feed_pcm(self, pcm):
                return [(0.34, 0.01)]

        pcm = b"\x00\x05" * 512  # > floor
        # Sensitivity 0.30 -> threshold = 0.46 -> prob 0.34 should NOT activate
        m_low = WakeWordMonitor(sensitivity=0.30)
        m_low._silero = _FakeSilero()
        m_low.configure(enabled=True, sensitivity=0.30)
        m_low._feed_frame(pcm, 1.0)
        self.assertFalse(m_low._speech_active)

        # Sensitivity 0.70 -> threshold = 0.30 -> prob 0.34 SHOULD activate
        m_high = WakeWordMonitor(sensitivity=0.70)
        m_high._silero = _FakeSilero()
        m_high.configure(enabled=True, sensitivity=0.70)
        m_high._feed_frame(pcm, 1.0)
        self.assertTrue(m_high._speech_active)
        seen_thresholds.append(0.34)
        self.assertEqual(len(seen_thresholds), 1)

    def test_leading_filler_and_turkish_variants_without_false_positives(self) -> None:
        positives = [
            ("Yaver uyan", ""),
            ("Hey Yaver uyan", ""),
            ("Ee Yaver uyan, saat kaç?", "saat kaç"),
            ("Yafer uyan", ""),
            ("Yaver uyansana", ""),
        ]
        for phrase, expected_rem in positives:
            ok, rem = match_wake_phrase(phrase)
            self.assertTrue(ok, phrase)
            self.assertEqual(rem, expected_rem, phrase)

        self.assertTrue(confirm_unbiased_wake("hey yaver uyan"))
        self.assertTrue(confirm_unbiased_wake("yafer uyan"))

        negatives = [
            "yavrular uyan",
            "yavaş yavaş uyan",
            "yarın uyan",
            "yaver hazır mısın",
            "yaprak dökümü",
        ]
        for neg in negatives:
            ok, _ = match_wake_phrase(neg)
            self.assertFalse(ok, f"Should not match: {neg}")
            self.assertFalse(confirm_unbiased_wake(neg), f"Should not confirm: {neg}")

    def test_speech_summary_never_truncates_mid_sentence(self) -> None:
        long_text = (
            "İlk cümle gayet açık ve kısa bitti. "
            "İkinci cümle de kullanıcıya tam bir anlam verecek şekilde burada sonlanıyor. "
            + ("Üçüncü cümle gereksiz derecede uzun ve uzayıp giden bir açıklama içeriyor " * 6)
            + "."
        )
        summary = speech_summary(long_text, detailed=False)
        self.assertTrue(summary.endswith("."))
        self.assertIn("İkinci cümle", summary)
        self.assertLessEqual(len(summary), 320)


class GamingThrottleAndConfigGuardTests(unittest.TestCase):
    def test_screen_watch_skips_auto_capture_during_gaming(self) -> None:
        class _FakeSignal:
            def connect(self, fn): pass

        class _FakePortal:
            generation = 1
            jobs = []
            captured = _FakeSignal()

            def __init__(self):
                self.calls = 0

            def capture_async(self):
                self.calls += 1

        portal = _FakePortal()
        sw = ScreenWatch(portal, lambda: True, lambda: True)
        sw.running = True
        sw.epoch = 1
        with patch.object(workload_state, "is_gaming_active", return_value=True):
            sw.tick()
            self.assertEqual(portal.calls, 0)
            self.assertFalse(sw.capturing)
        with patch.object(workload_state, "is_gaming_active", return_value=False):
            sw.tick()
            self.assertEqual(portal.calls, 1)
            self.assertTrue(sw.capturing)

    def test_isolation_gate_blocks_real_steam_and_config_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td) / "userhome"
            steam_cfg = fake_home / ".local/share/Steam/userdata/123/730/local/cfg/cs2_user_convars.vcfg"
            kde_cfg = fake_home / ".config/kdeglobals"
            isolated_tmp = Path(td) / "isolated_profile/prefs.json"

            ok1, msg1 = user_config_mutation_allowed(steam_cfg, real_home=fake_home, force_isolated_check=True)
            self.assertFalse(ok1)
            self.assertIn("Steam", msg1)

            ok2, _ = user_config_mutation_allowed(kde_cfg, real_home=fake_home, force_isolated_check=True)
            self.assertFalse(ok2)

            ok3, _ = user_config_mutation_allowed(isolated_tmp, real_home=fake_home, force_isolated_check=True)
            self.assertTrue(ok3)

    def test_atomic_config_transaction_backup_commit_rollback_and_tamper_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            cfg = base / "game_settings.cfg"
            cfg.write_text("fps_max 240\n", encoding="utf-8")
            os.chmod(cfg, 0o600)

            txm = AtomicConfigTransaction(base / "backups", enforce_isolation=False)
            manifest = txm.begin(cfg, tool="test_tool", reason="verify rollback")
            tx_id = manifest["tx_id"]

            # Commit new content atomically
            txm.commit_text(tx_id, "fps_max 0\n")
            self.assertEqual(cfg.read_text(encoding="utf-8"), "fps_max 0\n")

            # Rollback restores exact original bytes
            txm.rollback(tx_id)
            self.assertEqual(cfg.read_text(encoding="utf-8"), "fps_max 240\n")

            # Tampered backup blob is rejected fail-closed
            blob = base / "backups" / tx_id / "original.bin"
            blob.write_text("corrupted", encoding="utf-8")
            with self.assertRaises(PolicyError):
                txm.rollback(tx_id)

            # Non-existent file fails closed when require_existing_read=True (never guesses old values!)
            with self.assertRaises(PolicyError):
                txm.begin(base / "missing.cfg", tool="test_tool", reason="missing", require_existing_read=True)


if __name__ == "__main__":
    unittest.main()
