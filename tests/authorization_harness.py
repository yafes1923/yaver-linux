"""Drives one tool call through the real Codex runtime or the real MCP server (Gemini ACP, sub-agents)."""
from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import zipfile

from PySide6.QtTest import QTest

from test_codex_runtime import _FakeCodexProvider
from yaver_linux.agent.codex_runtime import CodexAppServerRuntime, build_dynamic_tools
from yaver_linux.agent.runtime import RuntimeTurnRequest
from yaver_linux.agent.service import AgentService
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.security import Mode

REAL = ("files.", "archive.", "office.export_pdf")


class Harness:
    """Files are really changed inside a temporary workspace; every other tool only records that it would run."""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="yetki_")
        self.root = Path(self._tmp.name).resolve()
        self.ws = self.root / "ws"
        self.ws.mkdir()
        self.agent = AgentService(runtime_dir=self.root / "rt", workspace_root=self.ws)
        self.agent.set_mode(Mode.ROOT)
        self.agent.set_active_conversation("c")
        # The owner's real focused window must not decide a test.
        backend = getattr(self.agent.desktop, "desktop_backend", None) or getattr(self.agent, "desktop_backend", None)
        if backend is not None:
            backend.read_click_target = lambda capability, params: {}
        self.ran: list[str] = []
        self._chat = 0
        reg = self.agent.registry
        for name, spec in list(reg._specs.items()):
            if not name.startswith(REAL) or name == "files.export_to_user_folder":
                reg.register(replace(spec, handler=self._stub(name), availability_check=None), replace=True)

    def _stub(self, name):
        def run(params, ctx, handle):
            self.ran.append(name)
            return {"ok": True, "verified": True, "summary": "tamam", "pid": os.getpid()}
        return run

    def _conversation(self, given):
        self._chat += 1
        cid = given or f"c{self._chat}"
        self.agent.set_active_conversation(cid)
        return cid

    def files(self):
        for d in ("Belgelerim", "Arşiv", "Karışık"):
            (self.ws / d).mkdir(exist_ok=True)
        for path, text in {
            "Belgelerim/rapor.md": "# Rapor\n2026 yılı\n", "Belgelerim/butce.csv": "a,b\n1,2\n",
            "Belgelerim/notlar.txt": "not\n", "Arşiv/rapor.md": "eski\n", "Arşiv/rapor.pdf": "%PDF-eski",
            "Karışık/eski.log": "1", "Karışık/eski2.log": "2", "Karışık/silinmis.txt": "3", "Karışık/resim.png": "4",
        }.items():
            (self.ws / path).write_text(text, encoding="utf-8")
        for leftover in ("Arşiv/notlar.txt", "Belgelerim/toplantı.txt", "Arşiv/paket.zip", "Açılan/notlar.txt"):
            (self.ws / leftover).unlink(missing_ok=True)
        for folder in ("Proje", "Açılan"):
            if (self.ws / folder).is_dir():
                (self.ws / folder).rmdir()
        with zipfile.ZipFile(self.ws / "Arşiv/eski.zip", "w") as z:
            z.writestr("notlar.txt", "zipten\n")

    def args(self, params):
        text = json.dumps(params).replace("{HOME}", str(Path.home())).replace("{DESKTOP}", str(Path.home() / "Desktop"))
        return json.loads(text)

    def mcp(self, query, capability, params, *, conversation="", provider="antigravity_acp"):
        """Returns (approval cards shown, tool succeeded, text given back to the model)."""
        conversation = self._conversation(conversation)
        srv = YaverCoreMcpServer(self.agent)
        srv._approval_ttl_s = 0.05
        cards = []
        srv._on_approval_required = lambda ap: cards.append(ap)
        self.agent.begin_task_scope(conversation_id=conversation, user_query=query, mode=Mode.ROOT, provider=provider)
        srv.configure_turn(mode=Mode.ROOT, conversation_id=conversation, turn_id="t", workspace_root=str(self.ws),
                           allow_approved_low_medium=True, user_query=query, provider_name=provider)
        self.out = out = srv._handle_tool_call("yaver_call_deferred_tool", {"capability": capability, "arguments": self.args(params)})
        text = " ".join(str(c.get("text") or "") for c in out.get("content", ()))
        return len(cards), not out.get("isError"), text

    def codex(self, query, capability, params, *, conversation=""):
        conversation = self._conversation(conversation)
        prov = _FakeCodexProvider()
        rt = CodexAppServerRuntime(prov, self.agent)
        cards = []
        rt.events.approvalRequired.connect(cards.append)
        self.agent.begin_task_scope(conversation_id=conversation, user_query=query, mode=Mode.ROOT, provider="codex")
        req = RuntimeTurnRequest(conversation_id=conversation, turn_id="t", user_text=query, mode=Mode.ROOT,
                                 workspace_root=str(self.ws), model="gpt-6.2-sol", allow_approved_low_medium=True,
                                 raw_user_query=query, allow_screen_tools=True)
        if not rt.start_turn(req):
            raise AssertionError("tur başlamadı")
        key = next(k for k, v in build_dynamic_tools(self.agent.registry, mode=Mode.ROOT)[1].items() if v == capability)
        namespace, _, tool = key.rpartition(".")
        prov.inject_tool_call(1, tool, self.args(params), namespace=namespace or None)
        for _ in range(1500):
            if prov.replies or cards:
                break
            QTest.qWait(10)
        ok = bool(prov.replies and prov.replies[0].get("success"))
        text = json.dumps(prov.replies[0], ensure_ascii=False) if prov.replies else ""
        rt.close()
        return len(cards), ok, text

    def close(self):
        self.agent.close()
        self._tmp.cleanup()
