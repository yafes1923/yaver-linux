import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import tempfile
import unittest
from unittest.mock import patch
from yaver_linux.security import Mode, PolicyError, authorize, require_normal_user, safe_auth_url, redact
from yaver_linux.storage import EventStore
from yaver_linux.telemetry import TelemetryReader


class SecurityTests(unittest.TestCase):
    def test_no_mode_enables_mutations(self):
        for mode in Mode:
            authorize("telemetry.read", mode)
            for action in ("shell.exec", "pacman.install", "snapshot.delete", "snapshot.restore", "snapper.rollback", "btrfs.restore", "echo ok; rm -rf /", "", "telemetry.read --extra"):
                with self.subTest(mode=mode, action=action), self.assertRaises(PolicyError):
                    authorize(action, mode)
            with self.assertRaises(PolicyError):
                authorize("telemetry.read", mode, {"path": "/home/example/.env"})

    def test_root_and_unrecognized_mode_denied(self):
        with self.assertRaises(PolicyError): require_normal_user(0)
        require_normal_user(1000)
        with self.assertRaises(PolicyError): authorize("telemetry.read", "admin")

    def test_only_official_https_auth_urls(self):
        self.assertTrue(safe_auth_url("https://auth.openai.com/oauth/authorize?state=fixture"))
        for url in ("http://auth.openai.com/", "https://auth.openai.com.evil.example/", "file:///tmp/test",
                    "https://user@chatgpt.com/", "https://chatgpt.com:9999/", "https://chatgpt.com:invalid/",
                    "javascript:alert(1)", "https://chatgpt.com/\n"):
            self.assertFalse(safe_auth_url(url), url)

    def test_log_redaction(self):
        value = redact("\x1b[31mBearer secret-value /home/alice/private sk-fixture123456\x1b[0m")
        self.assertNotIn("secret-value", value)
        self.assertNotIn("alice", value)
        self.assertNotIn("fixture123456", value)
        self.assertNotIn("\x1b", value)


class StorageTests(unittest.TestCase):
    def test_bounded_metadata_and_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            store = EventStore(Path(directory))
            for i in range(510): store.add("test", f"event {i}")
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 500)
            self.assertEqual(len(store.recent()), 100)
            self.assertEqual(store.recent()[0]["detail"], "event 509")
            store.clear()
            self.assertEqual(store.recent(), [])
            store.close()


class TelemetryTests(unittest.TestCase):
    def test_missing_gpu_is_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            reader = TelemetryReader(Path(directory))
            self.assertIsNone(reader.gpu()["usage"])
            self.assertEqual(reader.sensors(), ([], []))

    def test_gpu_and_sensor_units_and_invalid_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            hw = root / "class/hwmon/hwmon0"
            gpu = root / "class/drm/card1/device"
            hw.mkdir(parents=True); gpu.mkdir(parents=True)
            for key, value in {"name": "k10temp", "temp1_input": "45000", "temp1_label": "Tctl",
                               "temp2_input": "65261000", "temp3_input": "not a number", "fan1_input": "0"}.items():
                (hw / key).write_text(value)
            for key, value in {"vendor": "0x1002", "gpu_busy_percent": "27", "mem_info_vram_total": "17179869184"}.items():
                (gpu / key).write_text(value)
            reader = TelemetryReader(root)
            temperatures, fans = reader.sensors()
            self.assertEqual(len(temperatures), 1)
            self.assertEqual(temperatures[0]["value"], 45.0)
            self.assertIsNone(fans[0]["value"])
            self.assertEqual(fans[0]["rawValue"], 0)
            self.assertEqual(reader.gpu()["usage"], 27)
            self.assertIsNone(reader.gpu()["vramUsed"])

    def test_first_cpu_sample_is_not_fake_zero(self):
        reader = TelemetryReader()
        first, second = reader.sample(), reader.sample()
        self.assertIsNone(first["cpu"])
        self.assertIsNotNone(second["cpu"])
        self.assertGreater(second["ramTotal"], 0)
        self.assertGreater(second["diskTotal"], 0)


if __name__ == "__main__": unittest.main()
