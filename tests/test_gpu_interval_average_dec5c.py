"""amdgpu gpu_busy_percent is an instantaneous value. Measured on the owner's RX 9060 XT
(2026-12-05, .dev/2026-12-05c-hardware): with bursty load the 5 s point reads were 1-3 % while the
same windows averaged 16-24 %. The graph must show the interval average, like CPU %."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from yaver_linux.telemetry import TelemetryReader


class GpuIntervalAverageTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        root = Path(self.td.name)
        self.dev = root / "class/drm/card1/device"
        self.dev.mkdir(parents=True)
        (self.dev / "vendor").write_text("0x1002\n")
        (self.dev / "mem_info_vram_total").write_text("17179869184\n")
        (self.dev / "mem_info_vram_used").write_text("1073741824\n")
        self.reader = TelemetryReader(sysroot=root)
        self.reader.gpu_names[str(self.dev)] = "Test GPU"

    def tearDown(self):
        self.td.cleanup()

    def busy(self, value):
        (self.dev / "gpu_busy_percent").write_text(f"{value}\n")

    def test_usage_is_the_mean_of_the_interval_reads(self):
        self.busy(30)
        self.reader.gpu()  # learns the device
        for v in (40, 0, 0, 40):
            self.busy(v)
            self.reader.poll_gpu_busy()
        self.busy(0)  # the instantaneous read at sample time
        gpu = self.reader.gpu()
        self.assertEqual(gpu["usage"], 16.0)  # (40+0+0+40+0)/5
        self.assertEqual(gpu["rawUsage"], 0)
        self.assertEqual(gpu["usageSamples"], 5)

    def test_window_restarts_after_each_sample(self):
        self.busy(10)
        self.reader.gpu()
        self.reader.poll_gpu_busy()
        self.reader.gpu()
        self.busy(50)
        self.assertEqual(self.reader.gpu()["usage"], 50.0)

    def test_without_polls_the_point_value_is_reported(self):
        self.busy(27)
        gpu = self.reader.gpu()
        self.assertEqual((gpu["usage"], gpu["usageSamples"]), (27.0, 1))

    def test_missing_counter_is_not_zero(self):
        self.busy(30)
        self.reader.gpu()
        (self.dev / "gpu_busy_percent").write_text("garbage\n")
        self.reader.poll_gpu_busy()
        self.assertIsNone(self.reader.gpu()["usage"])


class NvmeVendorSensorTests(unittest.TestCase):
    def test_sensor_2_is_vendor_defined_and_invalid_limit_is_dropped(self):
        with tempfile.TemporaryDirectory() as td:
            hw = Path(td) / "class/hwmon/hwmon0"
            hw.mkdir(parents=True)
            for name, value in {"name": "nvme", "temp1_input": "35850", "temp1_label": "Composite",
                                "temp1_max": "74850", "temp1_crit": "79850", "temp3_input": "70850",
                                "temp3_label": "Sensor 2", "temp3_max": "65261850"}.items():
                (hw / name).write_text(value + "\n")
            temps, _fans = TelemetryReader(sysroot=Path(td)).sensors()
            comp = next(t for t in temps if t["label"] == "Composite")
            s2 = next(t for t in temps if t["label"] == "Sensor 2")
            self.assertEqual((comp["max"], comp["crit"]), (74.8, 79.8))
            self.assertFalse(comp.get("vendorDefined", False))
            self.assertTrue(s2["vendorDefined"])
            self.assertIsNone(s2["max"])
            self.assertIn("üretici tanımlı", s2["note"].lower())


if __name__ == "__main__":
    unittest.main()
