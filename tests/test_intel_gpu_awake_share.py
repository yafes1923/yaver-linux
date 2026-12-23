"""Intel graphics: the sleep counter (RC6) gives an honest awake share; AMD keeps its own busy counter."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux import telemetry


class IntelGpuTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.card = self.root / "class/drm/card0"
        (self.card / "device").mkdir(parents=True)
        (self.card / "device/uevent").write_text("DRIVER=i915\nPCI_ID=8086:5A85\n")
        self.gt("gt0", 1000)
        (self.card / "gt_act_freq_mhz").write_text("400\n")
        self.reader = telemetry.TelemetryReader(sysroot=self.root)
        self.reader.gpu_names[str(self.card / "device")] = "Intel test"

    def gt(self, name: str, asleep_ms: int, enabled: int = 1) -> None:
        folder = self.card / "gt" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "rc6_residency_ms").write_text(f"{asleep_ms}\n")
        (folder / "rc6_enable").write_text(f"{enabled}\n")

    def at(self, second: float) -> dict:
        with mock.patch.object(telemetry.time, "monotonic", return_value=second):
            return self.reader.gpu()

    def test_share_covers_the_whole_interval(self) -> None:
        self.assertIsNone(self.at(10)["usage"])  # one reading is not a measurement
        self.gt("gt0", 1000 + 4000)  # slept 4 of 5 seconds
        gpu = self.at(15)
        self.assertEqual((gpu["usage"], gpu["usageKind"], gpu["activeClockMhz"]), (20.0, "awake", 400))

    def test_busiest_engine_group_decides(self) -> None:
        self.gt("gt1", 0)
        self.at(10)
        self.gt("gt0", 6000)
        self.gt("gt1", 1000)
        self.assertEqual(self.at(15)["usage"], 80.0)

    def test_reset_or_disabled_counter_is_not_shown_as_load(self) -> None:
        self.at(10)
        self.gt("gt0", 0)  # driver reload: the counter went back
        self.assertIsNone(self.at(15)["usage"])
        self.gt("gt0", 0, enabled=0)
        self.at(20)
        self.assertIsNone(self.at(25)["usage"])

    def test_amd_card_keeps_its_own_counter(self) -> None:
        amd = self.root / "class/drm/card1/device"
        amd.mkdir(parents=True)
        (amd / "gpu_busy_percent").write_text("30\n")
        self.reader.gpu_names[str(amd)] = "AMD test"
        gpu = self.at(10)
        self.assertEqual((gpu["name"], gpu["usage"]), ("AMD test", 30.0))
        self.assertNotIn("usageKind", gpu)


if __name__ == "__main__":
    unittest.main()
