"""The light process scan still sees real running games and heavy work."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

from yaver_linux import workload_state


class ProcessScanTest(unittest.TestCase):
    def start(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(shutil.which("sleep"), path)
        process = subprocess.Popen([path, "30"])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)

    def test_games_and_heavy_work_are_seen(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.start(folder / "cs2")
        self.start(folder / "steamapps/common/Oyun Adı/oyunşğ")
        heavy_name = sorted(n for n in workload_state.HEAVY_WORKLOAD_NAMES if len(n) < 16)[0]
        self.start(folder / heavy_name)
        time.sleep(0.2)
        games, heavy = workload_state._scan_proc_workloads()
        self.assertIn("cs2", games)
        self.assertIn("oyunşğ", games)
        self.assertIn(heavy_name, heavy)

    def test_a_long_command_line_is_cut_at_the_same_place(self):
        with tempfile.NamedTemporaryFile() as file:
            file.write(b"x" * 2000)
            file.flush()
            self.assertEqual(workload_state._read_proc(file.name), b"x" * 512)


if __name__ == "__main__":
    unittest.main()
