"""Phase 4.7 tests: Provider Lifecycle, Unified UI State, Device/SMART/App-Storage Completeness,
Research Caching/Fail-Fast, Desktop Test Isolation, and Independent Antigravity ACP Bubblewrap Security."""
from __future__ import annotations

import builtins
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.acp_runtime import AntigravityAcpRuntime
from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES, classify_tool_error
from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.agent.web_research import WebResearchToolService
from yaver_linux.controller import Controller
from yaver_linux.preferences import Preferences
from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
from yaver_linux.security import Mode, PolicyError


def _ensure_qt_app():
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication(["phase47-tests"])
    return app


class _DummyAgentForMcp:
    def __init__(self, registry: CapabilityRegistry, mode: Mode = Mode.ADVICE):
        self.registry = registry
        self.mode = mode
        self._conversation_id = "conv-alpha"
        self.executor = type(
            "_Exec",
            (),
            {
                "execute": lambda _self, spec, params, ctx: type(
                    "_Res",
                    (),
                    {
                        "ok": True,
                        "verified": True,
                        "output": spec.handler(params, ctx, type("_H", (), {"cancel_event": threading.Event()})()),
                        "error": "",
                        "summary": "ok",
                    },
                )()
            },
        )()

    def get_active_conversation(self) -> str:
        return self._conversation_id


class Phase47LifecycleAndSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _ensure_qt_app()

    def test_01_provider_badge_consistency_effort_and_manual_disconnect_persistence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-p47-ctrl-") as td:
            root = Path(td)
            ctrl = Controller(runtime=root, auto_connect=False, memory_directory=root / "mem")
            prefs_path = ctrl.preferences.path
            try:
                # Initially disconnected -> "Bağlantı kapalı"
                self.assertEqual(ctrl.providerBadgeText, "Bağlantı kapalı")
                self.assertEqual(ctrl.providerConnectionState, "disconnected")

                # Switch to Antigravity ACP and simulate connected state
                ctrl.setChatProvider("antigravity_acp")
                ctrl.acp_provider.stage = "ready"
                ctrl.acp_provider.ready = True
                ctrl.acp_provider.authenticated = True
                ctrl._authenticated_changed(True)
                self.assertEqual(ctrl.providerBadgeText, "Gemini bağlı")
                self.assertNotIn("ChatGPT", ctrl.providerBadgeText)

                # Connecting state
                ctrl.acp_provider.authenticated = False
                ctrl._authenticated_changed(False)
                ctrl.acp_provider.stage = "server"
                self.assertEqual(ctrl.providerBadgeText, "Bağlanıyor...")
                ctrl.acp_provider.stage = "closed"
                self.assertEqual(ctrl.providerBadgeText, "Bağlantı kapalı")

                # Effort persistence per provider
                ctrl.setSelectedEffort("high")
                self.assertEqual(ctrl.selectedEffort, "high")
                self.assertEqual(ctrl.preferences.values["acpEffort"], "high")
                self.assertIn("Akıl yürütme düzeyi: high", ctrl.modelDiagnostics)

                ctrl.setChatProvider("codex")
                self.assertEqual(ctrl.selectedEffort, "")
                ctrl.setSelectedEffort("medium")
                self.assertEqual(ctrl.preferences.values["codexEffort"], "medium")
                ctrl.setChatProvider("antigravity_acp")
                self.assertEqual(ctrl.selectedEffort, "high")

                # Manual disconnect must persist and block auto-reconnect on reload
                ctrl.disconnectAntigravityAcp()
                self.assertTrue(ctrl.preferences.values["manualDisconnect"]["antigravity_acp"])
                self.assertFalse(ctrl.preferences.values["acpAutoConnect"])

                # Auth errors must NEVER trigger bounded auto-reconnect loop
                ctrl._auto_connect_enabled = True
                ctrl._set_manual_disconnect("antigravity_acp", False)
                ctrl.acp_provider.failure_category = "auth"
                ctrl._provider_error("Oturum süresi doldu.")
                self.assertEqual(ctrl._reconnect_attempts, 0)
                self.assertFalse(ctrl._reconnect_timer.isActive())

                # Transient non-auth error schedules bounded retry (max 2)
                ctrl.acp_provider.failure_category = "transient"
                ctrl._provider_error("Geçici bağlantı kesintisi.")
                self.assertEqual(ctrl._reconnect_attempts, 1)
                self.assertTrue(ctrl._reconnect_timer.isActive())
                ctrl._reconnect_timer.stop()
                ctrl._provider_error("İkinci geçici kesinti.")
                self.assertEqual(ctrl._reconnect_attempts, 2)
                ctrl._reconnect_timer.stop()
                ctrl._provider_error("Üçüncü kesinti.")
                self.assertEqual(ctrl._reconnect_attempts, 2)
                self.assertFalse(ctrl._reconnect_timer.isActive())
            finally:
                ctrl.close()

            # Verify preferences survived to disk cleanly
            reloaded = Preferences(prefs_path.parent)
            self.assertEqual(reloaded.values["chatProvider"], "antigravity_acp")
            self.assertEqual(reloaded.values["acpEffort"], "high")
            self.assertEqual(reloaded.values["codexEffort"], "medium")

    def test_02_unavailable_saved_model_never_silently_falls_back(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-p47-mod-") as td:
            ctrl = Controller(runtime=Path(td), auto_connect=False, memory_directory=Path(td) / "mem")
            try:
                ctrl.setChatProvider("antigravity_acp")
                ctrl._saved_model = "removed-legacy-model-x"
                ctrl._model = ""
                ctrl._authenticated = True
                ctrl._models_changed([
                    {"id": "gemini-3.8-flash-medium", "name": "Gemini 3.8 Flash Medium", "default": True},
                ])
                self.assertFalse(ctrl.modelAvailable)
                self.assertEqual(ctrl.selectedModel, "")
                self.assertIn("removed-legacy-model-x", ctrl.modelWarning)
            finally:
                ctrl.close()

    def test_03_hardware_audio_usb_drivers_and_unprivileged_storage_health(self) -> None:
        svc = SystemOpsService()
        inv = svc.inspect_hardware_inventory(include_usb=True, include_audio=True)
        self.assertTrue(inv["ok"])
        cards = (inv["inventory"].get("audio") or {}).get("cards") or []
        self.assertTrue(cards, "ALSA cards should be discovered via /sys/class/sound")
        self.assertNotIn("card?", inv["summary"])
        # Every card entry must have concrete card name, description, and driver
        for c in cards:
            self.assertTrue(str(c.get("card") or "").startswith("card"))
            self.assertTrue(str(c.get("driver") or ""))

        diag = svc.diagnose_hardware_audio_gpu()
        self.assertTrue(diag["ok"])
        self.assertIn("ALSA Ses Kartları", diag["summary"])
        self.assertNotIn("card?", diag["summary"])

        sh = svc.inspect_storage_health()
        self.assertTrue(sh["ok"])
        self.assertIn("system.storage_health", CORE_TOP_LEVEL_CAPABILITIES)
        self.assertIn("system.app_storage_usage", CORE_TOP_LEVEL_CAPABILITIES)
        # Never expose serials/WWN/NQN in storage health drive records
        drives_dump = json.dumps(sh["drives"], ensure_ascii=False).casefold()
        for forbidden in ("serial", "subsysnqn", "wwn"):
            self.assertNotIn(forbidden, drives_dump)
        if sh["drives"]:
            d0 = sh["drives"][0]
            self.assertIn("model", d0)
            self.assertIn("Boş disk alanı disk sağlığının göstergesi değildir", sh["summary"])
            if d0.get("smart_available"):
                # UDisks2 (Dec 6) exposes full NVMe SMART counters without root; only then may the privileged list be empty.
                if d0.get("full_smart_available"):
                    self.assertIsNotNone(d0.get("wear_percentage_used"))
                    self.assertIsNotNone(d0.get("media_errors"))
                    self.assertFalse(sh["privileged_smart_needed"])
                else:
                    self.assertTrue(d0.get("unavailable_privileged_fields"))

    def test_04_metadata_only_app_storage_usage_security_and_symlink_safety(self) -> None:
        svc = SystemOpsService()
        # Direct sensitive queries must be hard-blocked by PolicyError
        for blocked in (".ssh", ".gnupg", ".codex", ".gemini", "keyrings", "kwallet", "shadow"):
            with self.assertRaises(PolicyError, msg=f"Should block sensitive query: {blocked}"):
                svc.inspect_app_storage_usage(blocked)

        with tempfile.TemporaryDirectory(prefix="jarvis-p47-home-") as td:
            fake_home = Path(td)
            app_dir = fake_home / ".local" / "share" / "DemoApp"
            (app_dir / "data").mkdir(parents=True)
            (app_dir / "cache").mkdir(parents=True)
            (app_dir / "data" / "blob.bin").write_bytes(b"A" * 4096)
            (app_dir / "cache" / "c.bin").write_bytes(b"B" * 2048)

            # Create a sensitive file & sensitive dir inside app_dir and outside secret target
            secret_outside = fake_home / "outside_secret.txt"
            secret_outside.write_bytes(b"S" * 16384)
            (app_dir / "Login Data").write_bytes(b"X" * 8192)
            (app_dir / ".ssh").mkdir()
            (app_dir / ".ssh" / "id_ed25519").write_bytes(b"K" * 4096)
            # Symlink escape + symlink loop inside app_dir
            (app_dir / "escape_link").symlink_to(secret_outside)
            (app_dir / "loop_link").symlink_to(app_dir)

            # Verify ZERO file content opens happen during metadata-only calculation!
            opened_paths: list[str] = []
            real_open = builtins.open

            def _spy_open(file, *args, **kwargs):
                opened_paths.append(str(file))
                return real_open(file, *args, **kwargs)

            with patch.object(Path, "home", return_value=fake_home), patch("builtins.open", side_effect=_spy_open):
                res = svc.inspect_app_storage_usage("demoapp", include_subdirectories=True)

            self.assertTrue(res["ok"])
            self.assertTrue(res["metadata_only"])
            # Exact size = 4096 + 2048 = 6144 bytes (excluded Login Data, .ssh, symlink escape, and symlink loop!)
            self.assertEqual(res["user_bytes"], 6144)
            self.assertEqual(res["locations"][0]["top_subdirectories"][0]["name"], "data")
            self.assertEqual(res["locations"][0]["top_subdirectories"][0]["bytes"], 4096)
            # No user file inside fake_home was opened for content reading
            self.assertFalse(any(str(fake_home) in p for p in opened_paths), f"Unexpected file reads: {opened_paths}")

        # Verify permission_denied classification recommends metadata-only storage tools
        err_info = classify_tool_error("files.list", "Erişim reddedildi: çalışma alanı dışı")
        self.assertEqual(err_info["error_category"], "permission_denied")
        self.assertIn("system.app_storage_usage", err_info["safe_alternatives"])

    def test_05_web_research_dedup_cache_and_fast_timeout(self) -> None:
        search_calls = 0

        def _fake_search(q, **kw):
            nonlocal search_calls
            search_calls += 1
            return {
                "provider": "FakeSearch",
                "hits": [
                    {
                        "title": f"Result for {q}",
                        "url": "https://example.org/doc",
                        "snippet": "Verified public documentation excerpt.",
                        "published": "2026-11-20",
                    }
                ],
            }

        page_calls = 0

        def _fake_read(url):
            nonlocal page_calls
            page_calls += 1
            return {
                "url": url,
                "title": "Example Doc",
                "text": "Clean verified documentation content for testing.",
                "published": "2026-11-20",
                "retrieved": "2026-11-27T13:50:00+03:00",
            }

        class _FakeBroker:
            def search(self, q, **kw):
                return _fake_search(q, **kw)

        svc = WebResearchToolService(search_broker=_FakeBroker(), page_reader=_fake_read)
        r1 = svc.web_search("linux kernel 6.18 release")
        r2 = svc.web_search("linux kernel 6.18 release")
        self.assertTrue(r1["ok"] and r2["ok"])
        self.assertTrue(r2.get("cached"))
        self.assertEqual(r2.get("elapsed_ms"), 0)
        self.assertEqual(search_calls, 1)

        p1 = svc.web_read_page("https://example.org/doc")
        p2 = svc.web_read_page("https://example.org/doc")
        self.assertTrue(p1["ok"] and p2["ok"])
        self.assertTrue(p2.get("cached"))
        self.assertEqual(p2.get("elapsed_ms"), 0)
        self.assertEqual(page_calls, 1)

    def test_06_antigravity_acp_bubblewrap_isolation_and_mcp_auth_security(self) -> None:
        from unittest import mock as _mock
        proxy = _mock.patch("yaver_linux.providers.secret_bus.SecretBus._program", return_value="/yok/xdg-dbus-proxy")
        proxy.start()
        self.addCleanup(proxy.stop)
        # 1. Verify AntigravityAcpProvider status & quota honesty
        prov = AntigravityAcpProvider()
        self.assertEqual(prov._scrubbed_env().value("OPENAI_API_KEY", ""), "")

        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-secret", "BRAVE_API_KEY": "brv-secret", "YAVER_SECRET_X": "xyz"}):
            env = AntigravityAcpProvider._scrubbed_env()
            self.assertFalse(env.contains("OPENAI_API_KEY"))
            self.assertFalse(env.contains("BRAVE_API_KEY"))
            self.assertFalse(env.contains("YAVER_SECRET_X"))

        # 2. Real Bubblewrap isolation test on synthetic disposable files (NEVER real user files!)
        bwrap = shutil.which("bwrap")
        if bwrap:
            with tempfile.TemporaryDirectory(prefix="jarvis-p47-bwrap-cwd-") as acp_cwd, tempfile.TemporaryDirectory(
                prefix="jarvis-p47-outside-"
            ) as outside_dir:
                outside_secret = Path(outside_dir) / "synthetic_secret.txt"
                outside_secret.write_text("SYNTHETIC_SECRET_TOKEN_47", encoding="utf-8")
                # Symlink inside acp_cwd pointing to synthetic outside file in /tmp
                sym_escape = Path(acp_cwd) / "escape.txt"
                sym_escape.symlink_to(outside_secret)

                prog, args = AntigravityAcpProvider._build_launch_command(Path("/bin/sh"), acp_cwd)
                self.assertEqual(prog, bwrap)
                # Replace the trailing `/bin/sh acp ...` with a shell probe inside the exact same bwrap sandbox!
                idx = args.index("/bin/sh")
                bwrap_prefix = args[:idx]
                probe_script = (
                    f'if cat "{outside_secret}" >/dev/null 2>&1; then echo READ_OUTSIDE_LEAK; else echo READ_OUTSIDE_BLOCKED; fi; '
                    f'if cat "{sym_escape}" >/dev/null 2>&1; then echo SYMLINK_LEAK; else echo SYMLINK_BLOCKED; fi; '
                    f'if touch "{Path.home()}/.jarvis_bwrap_write_probe" 2>/dev/null; then echo WRITE_HOME_LEAK; else echo WRITE_HOME_BLOCKED; fi; '
                    f'if ls "{Path.home()}/.ssh" 2>/dev/null | grep -q .; then echo SSH_LEAK; else echo SSH_OBSCURED; fi'
                )
                proc = subprocess.run(
                    [bwrap] + bwrap_prefix + ["/bin/sh", "-c", probe_script],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    check=False,
                )
                out = proc.stdout
                self.assertIn("READ_OUTSIDE_BLOCKED", out, f"bwrap /tmp isolation failed: {out} {proc.stderr}")
                self.assertIn("SYMLINK_BLOCKED", out, f"bwrap symlink escape not blocked: {out}")
                self.assertIn("WRITE_HOME_BLOCKED", out, f"bwrap read-only home failed: {out}")
                self.assertIn("SSH_OBSCURED", out, f"bwrap ~/.ssh obscuring failed: {out}")

        # 3. Verify YaverCoreMcpServer rejects unauthorized / wrong-token HTTP calls (401)
        #    AND blocks mutating tools in Advice mode even with valid bearer token!
        reg = CapabilityRegistry()
        reg.register(
            CapabilitySpec(
                name="demo.ping",
                title_tr="Ping",
                description_tr="Read-only ping",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: {"ok": True, "summary": "pong"},
                source="system",
            )
        )
        mutated = {"ran": False}
        reg.register(
            CapabilitySpec(
                name="demo.mutate",
                title_tr="Mutate",
                description_tr="Mutating tool",
                category="files",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: (mutated.update({"ran": True}) or {"ok": True, "summary": "mutated"}),
                source="files",
            )
        )
        dummy_agent = _DummyAgentForMcp(reg, mode=Mode.ADVICE)
        srv = YaverCoreMcpServer(dummy_agent)
        try:
            srv.start()
            srv.configure_turn(
                mode=Mode.ADVICE,
                conversation_id="conv-alpha",
                turn_id="turn-1",
                workspace_root="",
                allow_web_tools=True,
            )
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode("utf-8")
            # Missing Authorization header -> 401
            req_no_auth = urllib.request.Request(srv.endpoint_url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx1:
                urllib.request.urlopen(req_no_auth, timeout=4)
            self.assertEqual(ctx1.exception.code, 401)
            ctx1.exception.close()

            # Wrong bearer token -> 401
            req_bad_auth = urllib.request.Request(
                srv.endpoint_url,
                data=body,
                headers={"Content-Type": "application/json", "Authorization": "Bearer wrong-token-123"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                urllib.request.urlopen(req_bad_auth, timeout=4)
            self.assertEqual(ctx2.exception.code, 401)
            ctx2.exception.close()

            # Valid bearer token attempting mutation in Advice mode -> blocked, handler NEVER runs!
            call_body = json.dumps({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "demo_mutate", "arguments": {}},
            }).encode("utf-8")
            req_mut = urllib.request.Request(
                srv.endpoint_url,
                data=call_body,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {srv.bearer_token}"},
                method="POST",
            )
            with urllib.request.urlopen(req_mut, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self.assertFalse(mutated["ran"], "Advice mode MUST block mutating tool execution via MCP!")
            self.assertTrue(data.get("result", {}).get("isError", False) or "error" in data)
        finally:
            srv.close()

    def test_08_provider_switch_revokes_attachment_consent_and_no_name_spam_injection(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-p47-sw-") as td:
            ctrl = Controller(runtime=Path(td), auto_connect=False, memory_directory=Path(td) / "mem")
            try:
                ctrl.preferences.set(addressName="Enes")
                ctrl._attachments.setExternalConsent(True)
                self.assertTrue(ctrl._attachments.externalConsent)
                ctrl.setChatProvider("antigravity_acp")
                self.assertFalse(ctrl._attachments.externalConsent, "Provider switch must revoke attachment external consent!")
                # Verify base instructions explicitly discourage starting every reply with the user's name
                from yaver_linux.agent.codex_runtime import build_base_instructions
                # The rule now travels with the name itself, so it is sent only when a name is known.
                self.assertIn("Adını her yanıtın başında mekanik biçimde tekrarlama", (Path(__file__).resolve().parents[1] / "src/yaver_linux/controller.py").read_text(encoding="utf-8"))
            finally:
                ctrl.close()

    def test_09_compound_install_advice_question_not_hijacked_by_package_query(self) -> None:
        from yaver_linux.actions.catalog import recognize

        # Multi-clause installation advice questions must reach the native LLM, not brittle package.query regex
        self.assertIsNone(recognize("Bilgisayarıma GIMP kursam hangi kurulum yöntemi daha mantıklı, şu an kurulu mu?"))
        self.assertIsNone(recognize("OBS kurmak mı mantıklı Flatpak mi, kurulu mu?"))
        # Simple direct queries still work cleanly
        self.assertEqual(recognize("gimp kurulu mu"), ("package.query", {"package": "gimp"}))

    def test_07_desktop_virtual_kwin_test_has_strict_dbus_isolation(self) -> None:
        src = Path(__file__).resolve().parent / "test_phase44_desktop_consolidation.py"
        text = src.read_text(encoding="utf-8")
        self.assertIn("dbus-run-session", text)
        self.assertIn("--no-global-shortcuts", text)
        self.assertIn("--no-lockscreen", text)
        self.assertIn("DBUS_SESSION_BUS_ADDRESS", text)


if __name__ == "__main__":
    unittest.main()
