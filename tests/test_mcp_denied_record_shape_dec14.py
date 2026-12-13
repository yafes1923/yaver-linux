"""A denied MCP tool call must not break the turn's record list (live crash 2026-12-14:
``TypeError: cannot unpack non-iterable RuntimeToolRecord`` in ``turn_records`` dropped the whole
turn completion, response status and learning episode)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.agent.service import AgentService
from yaver_linux.security import Mode


class DeniedRecordShape(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_mcp_deny_")
        root = Path(self._tmp.name)
        self.svc = AgentService(runtime_dir=root / "rt", workspace_root=root)
        self.mcp = YaverCoreMcpServer(self.svc)

    def tearDown(self):
        self.mcp.close()
        self.svc.close()
        self._tmp.cleanup()

    def _call(self, name):
        return self.mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                        "params": {"name": name, "arguments": {}}})["result"]

    def test_unknown_tool_denial_is_listed_for_current_turn_only(self):
        self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="c1", turn_id="t1",
                                allow_screen_tools=False, allow_web_tools=False)
        self.assertTrue(self._call("totally_unknown_tool").get("isError"))
        self.assertTrue(self._call("desktop_capture_screen").get("isError"))
        records = self.mcp.turn_records
        self.assertEqual(len(records), 2)
        self.assertTrue(all(r.denied for r in records))
        self.mcp.configure_turn(mode=Mode.ROOT, conversation_id="c1", turn_id="t2",
                                allow_screen_tools=False, allow_web_tools=False)
        self.assertEqual(self.mcp.turn_records, [])


if __name__ == "__main__":
    unittest.main()
