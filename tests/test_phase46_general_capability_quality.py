"""Phase 4.6 General Capability Quality, Tool Intelligence, Provider Parity & Privacy Tests."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.app_install import AppInstallService, parse_arch_version
from yaver_linux.agent.codex_runtime import (
    CORE_TOP_LEVEL_CAPABILITIES,
    build_dynamic_tools,
    classify_tool_error,
)
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.agent.service import AgentService
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.memory_store import MemoryStore
from yaver_linux.preferences import Preferences
from yaver_linux.security import Mode
from yaver_linux.system_info import inventory as ui_inventory, read_dmi_identity


class Phase46GeneralCapabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QCoreApplication.instance() or QCoreApplication(["phase46-tests"])

    def test_01_hardware_inventory_reads_dmi_cpu_gpu_ram_without_serials_or_uuid(self):
        svc = SystemOpsService()
        res = svc.inspect_hardware_inventory(include_usb=True, include_audio=True, include_network=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        inv = res["inventory"]
        self.assertTrue(inv["cpu"]["available"])
        self.assertNotIn(inv["cpu"]["model"], ("", "Doğrulanamadı"))
        self.assertTrue(inv["motherboard"]["available"])
        self.assertTrue(inv["bios"]["available"])
        self.assertTrue(inv["bios"]["version"])
        self.assertTrue(inv["ram"]["available"])
        self.assertFalse(inv["ram"]["modules"]["available"])
        self.assertEqual(inv["ram"]["modules"]["reason"], "requires_privileged_dmi")
        # Privacy guarantee: no serials, product_uuid, or machine-id data fields
        inv_no_note = {k: v for k, v in inv.items() if k != "privacy_note"}
        blob = str(inv_no_note).casefold()
        self.assertNotIn("board_serial", blob)
        self.assertNotIn("product_serial", blob)
        self.assertNotIn("product_uuid", blob)
        # UI inventory consistency
        ui_inv = ui_inventory()
        dmi = read_dmi_identity()
        self.assertEqual(ui_inv["hardware"]["Anakart"], dmi["motherboard"]["display"])
        self.assertEqual(ui_inv["hardware"]["BIOS"], dmi["bios"]["display"])

    def test_02_arch_version_parser_and_multi_source_software_inventory(self):
        v1 = parse_arch_version("1:1.100.59-1")
        self.assertEqual(v1["epoch"], "1")
        self.assertEqual(v1["upstream_version"], "1.100.59")
        self.assertEqual(v1["package_release"], "1")
        self.assertEqual(v1["raw"], "1:1.100.59-1")
        self.assertIn("1.100.59", v1["display"])

        v2 = parse_arch_version("133.0.3-1.1")
        self.assertEqual(v2["epoch"], "")
        self.assertEqual(v2["upstream_version"], "133.0.3")
        self.assertEqual(v2["package_release"], "1.1")

        app_svc = AppInstallService()
        res = app_svc.inspect_installed_software(category="browser", limit=20)
        self.assertTrue(res["ok"])
        self.assertIn("pacman_native", res["sources_checked"])
        self.assertIn("desktop_entries", res["sources_checked"])
        self.assertGreaterEqual(res["count"], 1)
        # Verify normalized version metadata is attached to pacman-owned entries
        pacman_items = [it for it in res["items"] if it.get("source", "").startswith("pacman")]
        self.assertTrue(pacman_items)
        self.assertTrue(pacman_items[0]["version"]["upstream_version"])

    def test_03_process_attribution_identifies_python_and_sanitizes_secrets(self):
        secret_tok = "sk-FAKE_TEST_SECRET_TOKEN_9876543210abcdef"
        sanitized = SystemOpsService._sanitize_process_cmdline(
            [
                "/usr/bin/python3",
                "-m",
                "yaver_linux",
                "--api-key",
                secret_tok,
                "--token=Bearer_secret_value_1234567890",
                "https://user:pass@example.com/private",
            ],
            "/usr/bin/python3",
        )
        self.assertIn("yaver_linux", sanitized)
        self.assertNotIn(secret_tok, sanitized)
        self.assertNotIn("pass", sanitized)
        self.assertNotIn("Bearer", sanitized)

        svc = SystemOpsService()
        res = svc.inspect_processes(name_filter="python", limit=10)
        self.assertTrue(res["ok"])
        self.assertTrue(res["processes"])
        my_pid = os.getpid()
        mine = next((p for p in res["processes"] if p["pid"] == my_pid), None)
        self.assertIsNotNone(mine)
        self.assertTrue(mine["owner_app"])
        self.assertNotEqual(mine["attribution_evidence"], "process_name_only")
        self.assertIn("gereksiz olduğu anlamına gelmez", res["summary"])

    def test_04_structured_tool_error_classification_and_safe_alternatives(self):
        e_perm = classify_tool_error("files.read_text", "Çalışma alanı dışı yola erişim reddedildi")
        self.assertEqual(e_perm["error_category"], "permission_denied")
        self.assertIn("system.hardware_inventory", e_perm["safe_alternatives"])

        e_net = classify_tool_error("web.read_page", "HTTP 403 engellendi (robots)")
        self.assertEqual(e_net["error_category"], "inaccessible_source")
        self.assertIn("web.search", e_net["safe_alternatives"])

        e_miss = classify_tool_error("packages.discover_sources", "Araç bulunamadı")
        self.assertEqual(e_miss["error_category"], "missing_utility")
        self.assertIn("packages.software_inventory", e_miss["safe_alternatives"])

    def test_05_preferences_acp_persistence_and_model_diagnostics_identity(self):
        with tempfile.TemporaryDirectory() as td:
            p1 = Preferences(td)
            p1.set(chatProvider="antigravity_acp", acpModel="gemini-3.8-flash-medium")
            p2 = Preferences(td)
            self.assertEqual(p2.values["chatProvider"], "antigravity_acp")
            self.assertEqual(p2.values["acpModel"], "gemini-3.8-flash-medium")

            from yaver_linux.controller import Controller
            ctrl = Controller(Path(td) / "rt", auto_connect=False, memory_directory=Path(td) / "mem")
            try:
                ctrl.setChatProvider("antigravity_acp")
                ctrl._models = [
                    {"id": "gemini-3.8-flash-medium", "name": "Gemini 3.8 Flash", "default": True},
                ]
                ctrl._model = "gemini-3.8-flash-medium"
                diag = ctrl.modelDiagnostics
                self.assertIn("Antigravity ACP", diag)
                self.assertIn("Sunucu varsayılanı", diag)

                ctrl.setChatProvider("codex")
                ctrl._models = [
                    {"id": "gpt-6.2-sol", "name": "GPT-6.2 Sol", "default": True},
                    {"id": "gpt-6.1-terra", "name": "GPT-6.1 Terra", "default": False},
                ]
                ctrl._saved_model = "gpt-6.1-terra"
                ctrl._model = "gpt-6.1-terra"
                diag2 = ctrl.modelDiagnostics
                self.assertIn("Kayıtlı kullanıcı tercihi (gpt-6.1-terra)", diag2)
                self.assertIn("Sunucu varsayılanı: gpt-6.2-sol", diag2)
            finally:
                ctrl.close()

    def test_06_acp_mcp_telemetry_strict_conversation_and_turn_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            agent = AgentService(Path(td))
            mcp = YaverCoreMcpServer(agent)
            try:
                mcp.configure_turn(mode=Mode.ADVICE, conversation_id="conv-A", turn_id="turn-1", workspace_root=td)
                res = mcp._handle_tool_call("system_hardware_inventory", {"include_usb": False})
                self.assertFalse(res.get("isError"))
                self.assertEqual(len(mcp.turn_records), 1)

                # New turn in same conversation isolates records strictly
                mcp.configure_turn(mode=Mode.ADVICE, conversation_id="conv-A", turn_id="turn-2", workspace_root=td)
                self.assertEqual(mcp.turn_records, [])

                # Conversation change clears records strictly
                mcp._handle_tool_call("system_hardware_inventory", {"include_usb": False})
                self.assertEqual(len(mcp.turn_records), 1)
                mcp.on_conversation_changed("conv-B")
                self.assertEqual(mcp.turn_records, [])
            finally:
                mcp.close()

    def test_07_ordinary_turkish_memory_deletion_and_supersession_anti_resurrection(self):
        with tempfile.TemporaryDirectory() as td:
            ms = MemoryStore(Path(td))
            try:
                cid = "conv-ordinary-tr"
                # 1. Ordinary Turkish fact (no synthetic alphanumeric code!)
                ms.save_memory("Kedimin adı Pamuk")
                ms.save_memory("Favori rengim mor")
                ms.append_turn(
                    cid,
                    [
                        {"role": "user", "text": "Kedim Pamuk çok hareketli, ayrıca mor rengi seviyorum."},
                        {"role": "assistant", "text": "Anladım, kedinizin adı Pamuk ve mor rengi sevdiğinizi hatırlıyorum."},
                    ],
                )
                # Delete Pamuk memory; supersede mor -> yeşil
                pamuk_row = ms.memories("Pamuk")[0]
                ms.delete_memory(pamuk_row["id"])
                mor_row = ms.memories("mor")[0]
                ms.supersede_memory(mor_row["id"], "Favori rengim yeşil")

                ctx_cat = ms.context("kedimin adı neydi Pamuk", conversation=cid)
                self.assertFalse(any("pamuk" in str(x.get("text", "")).casefold() for x in ctx_cat))

                ctx_color = ms.context("favori rengim ne mor yeşil", conversation=cid)
                self.assertFalse(any("mor" in str(x.get("text", "")).casefold() for x in ctx_color))
                self.assertTrue(any("yeşil" in str(x.get("text", "")).casefold() for x in ctx_color))
            finally:
                ms.close()

    def test_08_all_capabilities_audit_schemas_descriptions_and_core_discoverability(self):
        with tempfile.TemporaryDirectory() as td:
            agent = AgentService(Path(td))
            specs = agent.registry.list_capabilities()
            self.assertGreaterEqual(len(specs), 123)
            for s in specs:
                self.assertTrue(s.title_tr.strip(), f"Missing title_tr on {s.name}")
                self.assertTrue(s.description_tr.strip(), f"Missing description_tr on {s.name}")
                self.assertIsInstance(s.input_schema, dict, f"Missing input_schema on {s.name}")

            # Verify new core capabilities are top-level (deferLoading=False) in Codex dynamicTools & MCP
            for must_core in (
                "system.hardware_inventory",
                "packages.software_inventory",
                "research.ai_benchmarks",
                "system.processes_inspect",
            ):
                self.assertIn(must_core, CORE_TOP_LEVEL_CAPABILITIES)

            tools, lookup = build_dynamic_tools(agent.registry, mode=Mode.ADVICE, allow_web_tools=True)
            top_names = {t["name"] for t in tools if t.get("type") == "function" and t.get("deferLoading") is False}
            self.assertIn("system_hardware_inventory", top_names)
            self.assertIn("packages_software_inventory", top_names)
            self.assertIn("research_ai_benchmarks", top_names)
            self.assertIn("system_processes_inspect", top_names)

            mcp = YaverCoreMcpServer(agent)
            try:
                mcp.configure_turn(mode=Mode.ADVICE, conversation_id="c1", turn_id="t1", workspace_root=td)
                mcp_tools, _mcp_lookup = mcp._build_mcp_tools()
                mcp_names = {t["name"] for t in mcp_tools}
                self.assertIn("system_hardware_inventory", mcp_names)
                self.assertIn("packages_software_inventory", mcp_names)
                self.assertIn("research_ai_benchmarks", mcp_names)
            finally:
                mcp.close()

    def test_09_indirect_followup_keeps_hosted_search_disabled_in_sensitive_conversation(self):
        from yaver_linux.controller import Controller
        with tempfile.TemporaryDirectory() as td:
            ctrl = Controller(Path(td) / "rt", auto_connect=False, memory_directory=Path(td) / "mem")
            captured: list = []
            try:
                orig_rt = ctrl._runtime
                class _StubRuntime:
                    supports_native_tools = True
                    active = False
                    turn_records = []
                    turn_sources = []
                    def start_turn(self, req):
                        captured.append(req)
                        return True
                    def on_conversation_changed(self, cid): pass
                    def clear_turn_telemetry(self): pass
                ctrl._runtime = _StubRuntime()
                ctrl._authenticated = True
                ctrl.codex_provider.ready = True
                ctrl.codex_provider.authenticated = True
                ctrl._models = [{"id": "gpt-6.2-sol", "name": "GPT-6.2 Sol", "default": True}]
                ctrl._model = "gpt-6.2-sol"
                ctrl._busy = True

                # Turn 1 has personal memory / sensitive context -> marks conversation sensitive
                ctrl._turn_query = "benim notuma göre ne yapalım"
                ctrl._turn_sensitive = True
                ctrl._deliver_model("test", [{"type": "memory", "text": "özel not"}], include_live=False)
                self.assertEqual(len(captured), 1)
                self.assertFalse(captured[0].allow_hosted_web_search)
                self.assertTrue(ctrl._conversation_had_sensitive_context)

                # Turn 2 is an indirect follow-up with NO new memory/attachment -> MUST STILL block hosted search!
                ctrl._turn_query = "peki internette son sürümü ne çıkmış"
                ctrl._turn_sensitive = False
                ctrl._deliver_model("test2", [], include_live=False)
                self.assertEqual(len(captured), 2)
                self.assertFalse(captured[1].allow_hosted_web_search)
                self.assertTrue(captured[1].allow_web_search)

                # Verify Antigravity ACP ALSO uses unified AgentRuntime (_use_native_runtime() == True)
                ctrl._chat_provider = "antigravity_acp"
                ctrl.provider = ctrl.acp_provider
                ctrl.acp_provider.ready = True
                ctrl.acp_provider.authenticated = True
                self.assertTrue(ctrl._use_native_runtime())
                ctrl._chat_provider = "codex"
                ctrl.provider = ctrl.codex_provider

                # After clearConversation(), a fresh clean conversation permits hosted search again
                ctrl._busy = False
                ctrl.clearConversation()
                self.assertFalse(ctrl._conversation_had_sensitive_context)
                ctrl._busy = True
                ctrl._turn_query = "linux kernel son sürüm ne"
                ctrl._turn_sensitive = False
                ctrl._deliver_model("test3", [], include_live=False)
                self.assertEqual(len(captured), 3)
                self.assertTrue(captured[2].allow_hosted_web_search)
            finally:
                ctrl._runtime = orig_rt
                ctrl.close()

    def test_10_acp_bubblewrap_isolation_and_ai_benchmarks_exact_names(self):
        from unittest import mock as _mock
        proxy = _mock.patch("yaver_linux.providers.secret_bus.SecretBus._program", return_value="/yok/xdg-dbus-proxy")
        proxy.start()
        self.addCleanup(proxy.stop)
        import shutil
        from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
        from yaver_linux.agent.web_research import WebResearchToolService

        if shutil.which("bwrap"):
            prog, args = AntigravityAcpProvider._build_launch_command(Path("/usr/bin/agy"), "/tmp/fake-cwd")
            self.assertTrue(prog.endswith("bwrap"))
            self.assertIn("--ro-bind", args)
            self.assertIn("--tmpfs", args)
            self.assertIn("--die-with-parent", args)
            self.assertIn("--sandbox", args)

        # Verify research_ai_benchmarks preserves exact model names from snapshot
        from unittest.mock import patch
        fake_snap = {
            "models": [
                {"model": "GPT-6.2 Astra Max", "creator": "OpenAI", "intelligence_index": 62, "scicode": 65.1, "context_window": "1M"},
                {"model": "Gemini 4 Neon Xhigh", "creator": "Google", "intelligence_index": 62, "scicode": 64.0, "context_window": "1M"},
            ],
            "coding_agents": [
                {"agent": "Codex CLI", "model": "GPT-6.2 Astra", "accuracy": 64.1, "date": "2026-11"},
            ],
            "display_url": "https://artificialanalysis.ai/leaderboards/models",
            "retrieved": "2026-11-27T13:00:00+03:00",
        }
        with patch("yaver_linux.network.artificial_analysis.ArtificialAnalysisAdapter.fetch_snapshot", return_value=fake_snap):
            r = WebResearchToolService().research_ai_benchmarks(query="gemini vs chatgpt coding", focus="coding", limit=8)
            self.assertTrue(r["ok"])
            names = [m["model"] for m in r["models"]]
            self.assertIn("GPT-6.2 Astra Max", names)
            self.assertIn("Gemini 4 Neon Xhigh", names)
            self.assertEqual(len(r["terminal_bench"]), 1)
            self.assertIn("GPT-6.2 Astra Max", r["summary"])
            self.assertIn("Gemini 4 Neon Xhigh", r["summary"])


if __name__ == "__main__":
    unittest.main()
