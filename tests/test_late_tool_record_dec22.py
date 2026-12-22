"""A tool that ends after its turn does not enter the record of the next turn."""
from types import SimpleNamespace
import unittest

from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer


class LateRecordTest(unittest.TestCase):
    def test_only_the_turn_that_ran_it_hears_of_it(self):
        told = []
        mcp = YaverCoreMcpServer(SimpleNamespace(), on_tool_executed=told.append)
        mcp._conversation_id, mcp._turn_id = "c", "new"
        mcp._record_tool("late", conversation_id="c", turn_id="old")
        mcp._record_tool("now", conversation_id="c", turn_id="new")
        mcp._record_tool("own")
        self.assertEqual(told, ["now", "own"])
        self.assertEqual(mcp.turn_records, ["now", "own"])


if __name__ == "__main__":
    unittest.main()
