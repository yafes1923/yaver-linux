"""The gate and the runtime that owns it each have a lock. Neither may wait for the other while it holds its own.

2026-12-22: V2 with Codex froze the whole window. The engine's thread reported a finished step with the gate's lock held, while the
window asked the runtime, with the runtime's lock held, whether an approval was pending."""
from __future__ import annotations

import ast
import os
from pathlib import Path
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import yaver_linux.agent as agent

HERE = Path(agent.__file__).parent


def under_lock(name, unwanted):
    """Lines inside `with self._lock` for which `unwanted(node)` holds."""
    found = []
    for block in ast.walk(ast.parse((HERE / name).read_text())):
        if isinstance(block, ast.With) and any(ast.unparse(i.context_expr) == "self._lock" for i in block.items):
            found += [n.lineno for stmt in block.body for n in ast.walk(stmt) if unwanted(n)]
    return sorted(set(found))


class LockOrderTest(unittest.TestCase):
    def test_a_runtime_never_asks_its_gate_with_its_own_lock_held(self):
        for name in ("codex_runtime.py", "acp_runtime.py"):
            self.assertEqual(under_lock(name, lambda n: isinstance(n, ast.Attribute) and ast.unparse(n.value) == "self.mcp"), [], name)

    def test_the_gate_never_reports_with_its_own_lock_held(self):
        calls = ("self._on_tool_executed", "self._tell_of", "self._record_tool")
        self.assertEqual(under_lock("yaver_core_mcp.py", lambda n: isinstance(n, ast.Call) and ast.unparse(n.func) in calls), [])

    def test_the_gate_answers_the_window_while_it_reports_a_step(self):
        from authorization_harness import Harness
        from yaver_linux.agent.policy import Mode
        from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
        bench = Harness()
        self.addCleanup(bench.close)
        bench.files()
        answered = []

        def report(_rec):
            window = threading.Thread(target=lambda: gate.pending_approvals, daemon=True)
            window.start()
            window.join(3)
            answered.append(not window.is_alive())

        gate = YaverCoreMcpServer(bench.agent, on_tool_executed=report)
        query = "Belgelerim klasöründe ne var?"
        bench.agent.begin_task_scope(conversation_id="c", user_query=query, mode=Mode.ROOT, provider="codex")
        gate.configure_turn(mode=Mode.ROOT, conversation_id="c", turn_id="t", workspace_root=str(bench.ws), user_query=query, provider_name="codex")
        out = gate._handle_tool_call("yaver_call_deferred_tool", {"capability": "files.list", "arguments": {"directory": "Belgelerim"}})
        self.assertFalse(out.get("isError"), out)
        self.assertEqual(answered, [True])


if __name__ == "__main__":
    unittest.main()
