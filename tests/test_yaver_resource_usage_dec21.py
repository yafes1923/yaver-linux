from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from yaver_linux.workload_state import YaverResourceSampler


class YaverResourceUsageTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.proc = self.root / "proc"
        self.proc.mkdir()

    def process(self, pid, parent, args, pss_kib, *, start=10, ticks=100):
        entry = self.proc / str(pid)
        entry.mkdir(exist_ok=True)
        fields = ["S", str(parent)] + ["0"] * 18
        fields[11] = str(ticks)
        fields[19] = str(start)
        (entry / "stat").write_text(f"{pid} (name (with) parentheses) " + " ".join(fields))
        (entry / "cmdline").write_bytes(b"\x00".join(arg.encode() for arg in args) + b"\x00")
        if pss_kib is not None:
            (entry / "smaps_rollup").write_text(f"Rss: 99999 kB\nPss: {pss_kib} kB\n")

    def test_partition_is_disjoint_and_unknown_values_remain_unknown(self) -> None:
        self.process(10, 1, ["python", "-m", "yaver_linux"], 2048)
        self.process(11, 10, ["bwrap", "--", "/codex-bin/codex", "app-server"], 1024)
        self.process(12, 11, ["codex", "app-server"], 512)
        self.process(13, 10, ["python", "-m", "yaver_linux.audio.worker"], None)
        self.process(14, 10, ["python", "-m", "yaver_linux.video_player_worker"], 4096)
        self.process(15, 14, ["QtWebEngineProcess"], 2048)
        self.process(16, 10, ["gst-launch-1.0", "pipewiresrc"], 1024)
        self.process(17, 10, ["python", "-m", "yaver_linux.audio.worker"], 512)
        self.process(19, 1, ["agy", "acp"], 102400)
        self.process(20, 1, ["python", "-m", "yaver_linux", "--guardian-daemon", "--profile", str(self.root)], 2048)
        self.process(21, 20, ["clamscan"], 512)
        self.process(22, 1, ["python", "-m", "yaver_linux", "--guardian-daemon", "--profile", str(self.root / "other")], 102400)

        sampler = YaverResourceSampler()
        with patch("yaver_linux.agent.guardian_daemon.read_daemon_heartbeat", return_value={"pid": 20}):
            result = sampler.sample(self.root, main_pid=10, proc_root=self.proc)
        groups = {row["key"]: row for row in result["components"]}
        self.assertEqual(groups["providers"]["pss_mib"], 1.5)
        self.assertEqual(groups["video"]["pss_mib"], 6)
        self.assertEqual(groups["screen"]["pss_mib"], 1)
        self.assertEqual(groups["guardian"]["pss_mib"], 2.5)
        self.assertEqual(groups["audio"]["status"], "partial")
        self.assertEqual(groups["audio"]["pss_mib"], 0.5)
        self.assertEqual(groups["orb"]["status"], "in_process")
        self.assertIsNone(groups["orb"]["pss_mib"])
        self.assertIsNone(groups["learning"]["pss_mib"])
        self.assertEqual(result["total"]["pss_mib"], 13.5)
        self.assertEqual(result["total"]["process_count"], 10)
        self.assertEqual(result["total"]["pss_count"], 9)
        self.assertNotIn("gpu_pct", result)

        with patch("yaver_linux.agent.guardian_daemon.read_daemon_heartbeat", return_value={"pid": 22}):
            result = sampler.sample(self.root, main_pid=10, proc_root=self.proc)
        self.assertEqual(result["total"]["pss_mib"], 11)
        self.assertEqual(result["components"][3]["status"], "in_process")

    def test_cpu_samples_require_same_process_identity(self) -> None:
        sampler = YaverResourceSampler()
        self.process(10, 1, ["python", "-m", "yaver_linux"], 2048, start=100, ticks=50)
        self.process(11, 10, ["agy", "acp"], 1024, start=100, ticks=50)
        with patch("yaver_linux.workload_state.time.monotonic", side_effect=[10, 12]):
            before = sampler.sample(self.root, main_pid=10, proc_root=self.proc)
            self.process(10, 1, ["python", "-m", "yaver_linux"], 2048, start=100, ticks=50 + sampler._clock_ticks)
            self.process(11, 10, ["agy", "acp"], 1024, start=300, ticks=40)
            after = sampler.sample(self.root, main_pid=10, proc_root=self.proc)
        self.assertIsNone(before["total"]["cpu_pct"])
        self.assertEqual(after["total"]["cpu_pct"], 50)
        self.assertEqual(after["total"]["cpu_count"], 1)
        self.assertIsNone(after["components"][1]["cpu_pct"])
