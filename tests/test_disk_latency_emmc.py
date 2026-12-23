"""An eMMC disk reports its latency too, but the SSD limits do not raise an alert for it."""
from pathlib import Path
import tempfile
import unittest

from yaver_linux.agent.guardian import GuardianService, read_ssd_io_stat


class DiskLatencyTest(unittest.TestCase):
    def disk(self, *names):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for n, name in enumerate(names):
            (Path(folder.name) / name).mkdir()
            (Path(folder.name) / name / "stat").write_text(f"{100 + n} 0 0 400 50 0 0 900 0 0 0\n")
        return read_ssd_io_stat(Path(folder.name))

    def test_emmc_is_read_without_its_boot_parts(self):
        got = self.disk("mmcblk0", "mmcblk0boot0", "mmcblk0boot1")
        self.assertEqual((got["available"], got["device"], got["reads"], got["write_ms"]), (True, "mmcblk0", 100, 900))

    def test_an_ssd_still_comes_first_and_nothing_stays_unavailable(self):
        self.assertEqual(self.disk("mmcblk0", "nvme0n1", "sda")["device"], "nvme0n1")
        self.assertFalse(self.disk("loop0")["available"])

    def test_only_an_ssd_is_judged_by_the_ssd_limits(self):
        with tempfile.TemporaryDirectory() as folder:
            guardian = GuardianService(Path(folder), on_alert=lambda *_: None, dnd_getter=lambda: False)
            for device, expected in (("nvme0n1", True), ("sda", True), ("mmcblk0", False)):
                found = guardian.evaluate_snapshot({"ssd_latency_ms": 90.0, "ssd_io": {"device": device}})
                self.assertEqual(any(f["rule_id"] == "ssd_io_latency" for f in found), expected, device)


if __name__ == "__main__":
    unittest.main()
