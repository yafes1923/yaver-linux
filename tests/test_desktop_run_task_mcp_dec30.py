"""desktop.run_task çağrısının araç denetimi yolunda hata vermemesi."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from yaver_linux.agent import yaver_core_mcp as M


class DesktopRunTaskMcpTests(unittest.TestCase):
    def test_tool_is_never_treated_as_read_only_and_does_not_crash(self):
        cls = next(c for c in vars(M).values() if isinstance(c, type) and "is_read_only_tool" in vars(c))
        srv = cls.__new__(cls)
        for ad in ("desktop_run_task", "desktop.run_task"):
            self.assertIs(srv.is_read_only_tool(ad), False)
            self.assertIs(srv.is_read_only_tool(ad, {}), False)


if __name__ == "__main__":
    unittest.main()
