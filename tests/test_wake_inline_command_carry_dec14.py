"""'Yaver uyan. Bugün Erzurum'da hava nasıl?' tek nefeste söylenince komutun başı kaybolmamalı (2026-12-14).

Kök neden: uyandırma sözü doğrulanırken bekleme akışının okuduğu ses atılıyor, komut kaydı ancak
doğrulama + uyarı sesinden sonra açılıyordu; komutun ilk kelimeleri ("Bugün Erzurum'da hava") düşüyordu.
"""
from __future__ import annotations

import unittest
from pathlib import Path

from yaver_linux.audio.wake_word import PostWakeCarry

ROOT = Path(__file__).resolve().parents[1]


class PostWakeCarryTests(unittest.TestCase):
    def test_audio_after_wake_burst_is_carried_into_capture(self) -> None:
        c = PostWakeCarry(max_seconds=8.0)
        c.feed(b"\x01\x00" * 100, now=0.0)  # before any wake: not kept
        c.arm(now=1.0)
        c.feed(b"\x02\x00" * 16000, now=1.5)  # "Bugün Erzurum'da hava" while verifying
        c.feed(b"\x03\x00" * 8000, now=2.0)
        out = c.take(now=2.2)
        self.assertEqual(len(out), (16000 + 8000) * 2)
        self.assertTrue(out.startswith(b"\x02\x00"))
        self.assertEqual(c.take(now=2.3), b"")  # consumed once

    def test_buffer_is_capped_to_most_recent_audio(self) -> None:
        c = PostWakeCarry(max_seconds=1.0)
        c.arm(now=0.0)
        c.feed(b"\x01\x00" * 16000, now=0.5)
        c.feed(b"\x02\x00" * 16000, now=1.0)
        out = c.take(now=1.1)
        self.assertEqual(len(out), 32000)
        self.assertTrue(out.startswith(b"\x02\x00"))

    def test_stale_or_unarmed_carry_is_dropped(self) -> None:
        c = PostWakeCarry(max_seconds=8.0, ttl_seconds=6.0)
        self.assertEqual(c.take(now=0.0), b"")
        c.arm(now=0.0)
        c.feed(b"\x02\x00" * 100, now=0.1)
        self.assertEqual(c.take(now=7.0), b"")

    def test_command_burst_during_verification_does_not_drop_earlier_words(self) -> None:
        c = PostWakeCarry(ttl_seconds=10.0)
        c.arm(now=0.0)
        c.feed(b"\x01\x00" * 10, now=0.1)
        c.arm(now=0.2)  # komutun kendisi ikinci bir parça olarak algılandı
        c.feed(b"\x02\x00" * 10, now=0.3)
        self.assertEqual(c.take(now=0.4), b"\x01\x00" * 10 + b"\x02\x00" * 10)

    def test_stale_arm_is_replaced(self) -> None:
        c = PostWakeCarry(ttl_seconds=5.0)
        c.arm(now=0.0)
        c.feed(b"\x01\x00" * 10, now=0.1)
        c.arm(now=20.0)
        c.feed(b"\x02\x00" * 10, now=20.1)
        self.assertEqual(c.take(now=20.2), b"\x02\x00" * 10)

    def test_device_backend_prepends_carry_when_capture_starts(self) -> None:
        src = (ROOT / "src" / "yaver_linux" / "audio" / "devices.py").read_text(encoding="utf-8")
        start = src[src.index("    def start_input(self, device_id):"):]
        start = start[: start.index("\n    def ", 10)]
        self.assertIn("_post_wake.take(", start)
        self.assertIn("self._feed_capture(", start)
        read = src[src.index("    def _read(self):"):]
        self.assertIn("_post_wake.arm(", read)
        self.assertIn("_post_wake.feed(", read)


if __name__ == "__main__":
    unittest.main()
