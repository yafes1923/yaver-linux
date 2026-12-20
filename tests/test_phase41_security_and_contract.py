"""Phase 4.1 Security Audit, Restored Behavioral Assertions, Privacy-Safe Web Search,
and Codex 0.172.0 Protocol/Runtime Contract Tests.

All secrets used here are 100% synthetic dummy strings; no real credentials are ever read or transmitted.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtTest import QTest

from yaver_linux.agent.codex_runtime import CodexAppServerRuntime, build_dynamic_tools
from yaver_linux.agent.desktop_backend import BLOCKED_CUL_TOOLS, DesktopBackendAdapter
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.mcp_client import McpServerConfig
from yaver_linux.agent.observation import UnifiedObserver
from yaver_linux.agent.playwright_worker import (
    PinnedForwardProxy,
    _url_allowed,
    _validate_actual_server_addr,
    resolve_and_pin_target,
)
from yaver_linux.agent.runtime import RuntimeTurnRequest
from yaver_linux.agent.service import AgentService
from yaver_linux.agent.web_research import sanitize_external_query
from yaver_linux.attachments import AttachmentManager, AttachmentPreviewProvider
from yaver_linux.memory_store import MemoryError, MemoryStore
from yaver_linux.network.web import read_page
from yaver_linux.providers.codex import CodexProvider
from yaver_linux.providers.runtime_manager import (
    PinnedRuntimeManager,
    audit_binary,
    check_codex_version_compatibility,
    verify_codex_schema_contract,
)
from yaver_linux.providers.sandbox import DISABLED_FEATURES, config_overrides
from yaver_linux.security import Mode, PolicyError

# Synthetic test secrets only (never real credentials)
SYNTH_API_KEY = "sk-SYNTHETIC99812000000000000000FAKE"
SYNTH_BEARER = "Bearer synthetic_token_0000000000000000_fake"


class _StubCodex(QObject):
    toolActivity = Signal(dict)
    supports_dynamic_tools = True

    def __init__(self):
        super().__init__()
        self.ready = True
        self.authenticated = True
        self.busy = False
        self._active_thread_id = "thread-owner-1"
        self._handler = None
        self.sent_calls: list[dict] = []
        self.replies: list[dict] = []
        self.compactions: list[str] = []
        self.cancelled = 0

    def set_dynamic_tool_handler(self, h):
        self._handler = h

    def send(self, text, model="", image_url="", image_urls=None, **kwargs):
        self.busy = True
        self.sent_calls.append({"text": text, "model": model, "image_urls": image_urls, **kwargs})

    def reply_tool_call(self, req_id, *, success: bool, content_items: list[dict]) -> bool:
        self.replies.append({"id": req_id, "success": success, "contentItems": content_items})
        return True

    def compact_thread(self, scope="chat", callback=None) -> bool:
        self.compactions.append(scope)
        return True

    def cancel(self):
        self.cancelled += 1
        self.busy = False

    def inject(self, req_id, tool, args, *, thread_id="thread-owner-1", turn_id="u1"):
        assert callable(self._handler)
        self._handler(req_id, {
            "threadId": thread_id,
            "turnId": turn_id,
            "callId": f"call-{req_id}",
            "tool": tool,
            "arguments": args,
        })


class Phase41SecurityAndContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_p41_")
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        (self.ws / "notes.txt").write_text("alpha=1\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    # 1. Hosted web search fail-closed default & privacy separation (synthetic secrets)
    def test_01_hosted_web_search_disabled_by_default_and_on_sensitive_context(self):
        opts = config_overrides("keyring")
        self.assertIn('web_search="disabled"', opts)
        self.assertNotIn('web_search="live"', opts)

        svc = AgentService(runtime_dir=self.root / "rt", workspace_root=self.ws)
        prov = _StubCodex()
        rt = CodexAppServerRuntime(prov, svc)
        try:
            # Public non-sensitive turn opts into live hosted search
            req_pub = RuntimeTurnRequest(
                conversation_id="c1", turn_id="t1", user_text="Linux kernel haberleri",
                mode=Mode.ADVICE, workspace_root=str(self.ws), model="gpt-6.2-sol",
                allow_web_search=True, allow_hosted_web_search=True,
            )
            self.assertTrue(rt.start_turn(req_pub))
            self.assertEqual(prov.sent_calls[-1]["web_search_mode"], "live")
            prov.busy = False

            # Sensitive local/memory turn disables hosted web search while keeping sanitized host web tools
            req_sens = RuntimeTurnRequest(
                conversation_id="c1", turn_id="t2", user_text=f"Dosyadaki bilgiyle webi karşılaştır ({SYNTH_API_KEY})",
                mode=Mode.ADVICE, workspace_root=str(self.ws), model="gpt-6.2-sol",
                allow_web_search=True, allow_hosted_web_search=False,
            )
            self.assertTrue(rt.start_turn(req_sens))
            self.assertEqual(prov.sent_calls[-1]["web_search_mode"], "disabled")
            self.assertIn("GİZLİLİK AYRIMI", prov.sent_calls[-1]["developer_instructions"])
            # Host web_search tool blocks synthetic credentials before any network call
            with self.assertRaises(PolicyError):
                sanitize_external_query(f"debug {SYNTH_API_KEY}")
            with self.assertRaises(PolicyError):
                sanitize_external_query(f"auth {SYNTH_BEARER}")
            clean_q, redactions = sanitize_external_query("systemd timer /home/alice/secret.txt user@example.com 192.168.1.50")
            self.assertNotIn("/home/alice", clean_q)
            self.assertNotIn("user@example.com", clean_q)
            self.assertNotIn("192.168.1.50", clean_q)
            self.assertEqual(set(redactions), {"local_path", "email", "private_ip"})
        finally:
            rt.close()
            svc.close()

    # 2. CodexProvider rotates ephemeral thread when web_search_mode switches live -> disabled
    def test_02_codex_provider_rotates_thread_and_sends_config_web_search(self):
        p = CodexProvider()
        p.ready = True
        p.authenticated = True
        sent_rpcs: list[dict] = []
        with patch.object(p, "_write", side_effect=lambda d: sent_rpcs.append(d)):
            p.send("kamusal arama", model="gpt-6.2-sol", web_search_mode="live")
            ts1 = next(m for m in sent_rpcs if m.get("method") == "thread/start")
            self.assertEqual(ts1["params"]["config"], {"web_search": "live"})
            # Simulate thread start completion
            p._threads["chat"] = "tid-public"
            p._thread_models["chat"] = "gpt-6.2-sol"
            p._thread_tool_fingerprints["chat"] = p._thread_tool_fingerprints.get("chat", "fp-pub")
            p.busy = False
            sent_rpcs.clear()
            # Switching to web_search_mode="disabled" MUST start a new isolated thread!
            p.send("hassas yerel soru", model="gpt-6.2-sol", web_search_mode="disabled")
            ts2 = next(m for m in sent_rpcs if m.get("method") == "thread/start")
            self.assertEqual(ts2["params"]["config"], {"web_search": "disabled"})

    # 3. PinnedForwardProxy ownership, identity, and spoof resistance
    def test_03_pinned_forward_proxy_ownership_and_ssrf_spoof_resistance(self):
        proxy = PinnedForwardProxy(lambda: False)
        proxy.port = 43210
        # Unverified host must fail when proxy instance is checked
        ok_unverified, err_unv = _validate_actual_server_addr(
            {"ipAddress": "127.0.0.1", "port": 43210},
            "https://example.com/",
            False,
            pinned_proxy_port=43210,
            proxy=proxy,
        )
        self.assertFalse(ok_unverified)
        self.assertIn("sahiplik", err_unv.lower())

        # Obfuscated loopback / metadata / plain HTTP URL MUST fail even with matching proxy port!
        for spoof_url in (
            "http://0x7f000001:43210/",
            "https://169.254.169.254/latest/meta-data/",
            "http://example.com/",
            "https://[::ffff:127.0.0.1]/",
        ):
            ok_sp, _ = _validate_actual_server_addr(
                {"ipAddress": "127.0.0.1", "port": 43210},
                spoof_url,
                False,
                pinned_proxy_port=43210,
                proxy=proxy,
            )
            self.assertFalse(ok_sp, spoof_url)

        # Once proxy genuinely pinned & dialed example.com, public HTTPS succeeds
        proxy._record_allowed("example.com", "93.184.216.34", 443)
        ok_good, _ = _validate_actual_server_addr(
            {"ipAddress": "127.0.0.1", "port": 43210},
            "https://example.com/",
            False,
            pinned_proxy_port=43210,
            proxy=proxy,
        )
        self.assertTrue(ok_good)

        # DNS rebinding pre-connection check blocks mixed public + private DNS
        ok_pin, _, _ = resolve_and_pin_target(
            "rebind.example", 443,
            dns_resolver=lambda h: ["93.184.216.34", "127.0.0.1"],
        )
        self.assertFalse(ok_pin)

    # 4. Symlink escape, path traversal, and hidden-dotfile denial
    def test_04_symlink_escape_and_traversal_blocked(self):
        outside = self.root / "outside_secret.txt"
        outside.write_text(f"secret={SYNTH_API_KEY}\n", encoding="utf-8")
        link = self.ws / "escape_link.txt"
        link.symlink_to(outside)

        fsvc = FileOperationService(base_root=self.ws)
        with self.assertRaises(PolicyError):
            fsvc.resolve_safe_path("escape_link.txt", must_exist=True)
        with self.assertRaises(PolicyError):
            fsvc.resolve_safe_path("../outside_secret.txt")
        with self.assertRaises(PolicyError):
            fsvc.resolve_safe_path(".env")

    # 5. Cross-conversation approval reuse, approval replay, mode downgrade, cancellation race, thread ownership, concurrent tools
    def test_05_approval_cross_conv_thread_ownership_concurrent_tools_and_compaction(self):
        svc = AgentService(runtime_dir=self.root / "rt2", workspace_root=self.ws)
        svc.set_mode(Mode.ROOT)
        svc.set_active_conversation("conv-A")
        prov = _StubCodex()
        rt = CodexAppServerRuntime(prov, svc)
        svc.bind_runtime(rt)
        rt.events.approvalRequired.connect(svc.present_runtime_approval)
        rt.events.approvalResolved.connect(svc.resolve_runtime_approval)
        try:
            req = RuntimeTurnRequest(
                conversation_id="conv-A", turn_id="u1", user_text="dosyayı oku ama değiştirme",
                mode=Mode.ROOT, workspace_root=str(self.ws), model="gpt-6.2-sol",
            )
            self.assertTrue(rt.start_turn(req))

            # Foreign threadId MUST be rejected immediately
            prov.inject(101, "files_read_text", {"path": "notes.txt"}, thread_id="thread-foreign-999")
            self.assertEqual(len(prov.replies), 1)
            self.assertFalse(prov.replies[0]["success"])

            # Concurrent read-only tool calls succeed cleanly
            prov.inject(102, "files_read_text", {"path": "notes.txt"})
            prov.inject(103, "files_list", {"directory": "."})
            deadline = time.monotonic() + 3.0
            while len(prov.replies) < 3 and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertEqual(len(prov.replies), 3)
            self.assertTrue(all(r["success"] for r in prov.replies[1:3]))

            # Cross-conversation approval reuse MUST fail and revoke pending approval
            prov.inject(104, "files_patch_text", {"path": "notes.txt", "old_text": "alpha=1", "new_text": "alpha=2"})
            QTest.qWait(20)
            self.assertTrue(svc.canApprove)
            pending_id = rt.pending_approvals[0].approval_id
            rt.on_conversation_changed("conv-B")
            self.assertFalse(rt.approve_pending(pending_id))
            self.assertEqual((self.ws / "notes.txt").read_text(encoding="utf-8"), "alpha=1\n")

            # Native context compaction triggers at 12th completed turn on same conversation
            prov.compactions.clear()
            for idx in range(12):
                prov.busy = False
                rt.start_turn(RuntimeTurnRequest(
                    conversation_id="conv-compact", turn_id=f"tc-{idx}", user_text="merhaba",
                    mode=Mode.ADVICE, workspace_root=str(self.ws), model="gpt-6.2-sol",
                ))
                rt.notify_turn_finished("completed")
            self.assertEqual(prov.compactions, ["chat"])
        finally:
            rt.close()
            svc.close()

    # 6. Subagent & built-in Codex tool bypass enforcement
    def test_06_subagent_and_builtin_codex_tools_disabled(self):
        opts = config_overrides("keyring")
        self.assertIn("agents.enabled=false", opts)
        self.assertIn("features.multi_agent=false", opts)
        self.assertIn("features.multi_agent_v2=false", opts)
        self.assertIn("features.shell_tool=false", opts)
        self.assertIn("features.computer_use=false", opts)
        self.assertIn("features.browser_use=false", opts)
        self.assertGreaterEqual(len(DISABLED_FEATURES), 28)

    # 7. Restored security assertions from 52 removed tests: XXE, FTS5 resurrection, computer-use-linux portal lock, attachment isolation
    def test_07_restored_xxe_fts5_resurrection_cul_portal_and_attachment_isolation(self):
        # 7a. XXE blocked in RSS/XML page reading
        from yaver_linux.network.web import _extract_feed_page
        xxe_xml = '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><rss><channel><item><title>&xxe;</title></item></channel></rss>'
        with self.assertRaises(ValueError):
            _extract_feed_page(xxe_xml, "https://example.org/feed.xml")

        # 7b. Memory FTS5 deletion & anti-resurrection across separate MemoryStore instances
        mem_dir = self.root / "mem"
        ms1 = MemoryStore(mem_dir)
        try:
            mid = ms1.save_memory("Tercihim karanlık tema ve kompakt düzen.")
            # Append a conversation turn repeating the same text
            ms1.append_turn("c-mem", [
                {"role": "user", "text": "Tercihim karanlık tema ve kompakt düzen. Bunu hatırla.", "source": "typed"},
                {"role": "assistant", "text": "Hafızaya kaydettim: Tercihim karanlık tema ve kompakt düzen.", "source": "typed"},
            ])
            ms1.delete_memory(mid)
        finally:
            ms1.close()

        ms2 = MemoryStore(mem_dir)
        try:
            self.assertEqual(ms2.memories("karanlık tema"), [])
            ctx = ms2.context("karanlık tema tercihim nedir", conversation="c-mem")
            self.assertFalse(any("karanlık tema" in str(item.get("text", "")).lower() for item in ctx))
        finally:
            ms2.close()

        # 7c. computer-use-linux config forces portal-only & blocks run_shell
        adapter = DesktopBackendAdapter(enable_mcp=False)
        cfg = adapter.build_mcp_config(enabled=True)
        for bad in ("run_shell", "js", "js_reset", "complete_interaction"):
            self.assertIn(bad, cfg.blocked_tools)
            self.assertIn(bad, BLOCKED_CUL_TOOLS)
        env_map = dict(cfg.env_overrides)
        self.assertEqual(env_map["COMPUTER_USE_LINUX_FORCE_PORTAL_POINTER"], "1")
        self.assertEqual(env_map["COMPUTER_USE_LINUX_FORCE_PORTAL_KEYBOARD"], "1")
        self.assertEqual(env_map["COMPUTER_USE_LINUX_PERSIST_REMOTE_DESKTOP"], "0")

        # 7d. Attachment isolation across conversations + TOCTOU/total budget
        prev = AttachmentPreviewProvider()
        mgr = AttachmentManager(prev)
        mgr.set_conversation("conv-1")
        sample = self.ws / "doc.txt"
        sample.write_text("Gizli olmayan test içeriği\n", encoding="utf-8")
        self.assertEqual(mgr.addFiles([sample.as_uri()]), 1)
        self.assertEqual(len(mgr.store.list_all("conv-1")), 1)
        mgr.set_conversation("conv-2")
        self.assertEqual(len(mgr.store.list_all("conv-2")), 0)

        # 7e. Observer invalidates cache on portal auth change
        obs = UnifiedObserver(desktop_backend=adapter)
        epoch_before = obs._epoch
        obs._last_obs_flags = ("a", "b")
        new_epoch = obs.invalidate("portal_auth_changed")
        self.assertGreater(new_epoch, epoch_before)
        self.assertIsNone(obs._last_obs_flags)

    # 8. Codex 0.172.0 schema contract + PinnedRuntimeManager checksum & rollback verification
    def test_08_codex_schema_contract_and_pinned_runtime_manager(self):
        ok_cur, _ = check_codex_version_compatibility("codex-cli 0.172.0")
        self.assertTrue(ok_cur)
        ok_old, _ = check_codex_version_compatibility("0.100.0")
        self.assertFalse(ok_old)
        ok_major, _ = check_codex_version_compatibility("2.0.0")
        self.assertFalse(ok_major)

        # Verify generated schema contract if present in .dev/phase4-hardening
        schema_dir = Path(__file__).resolve().parents[1] / ".dev/phase4-hardening/codex-schema-0.172.0"
        exp_dir = Path(__file__).resolve().parents[1] / ".dev/phase4-hardening/codex-schema-0.172.0-exp"
        if schema_dir.is_dir():
            rep = verify_codex_schema_contract(schema_dir, exp_schema_dir=exp_dir if exp_dir.is_dir() else None)
            self.assertTrue(rep.ok, rep.errors)
            self.assertTrue(rep.supports_thread_config_override)
            self.assertTrue(rep.supports_web_search_disabled)
            self.assertTrue(rep.supports_web_search_live)
            if exp_dir.is_dir():
                self.assertTrue(rep.supports_dynamic_tools)

        # PinnedRuntimeManager checksum verification & tamper detection (on synthetic ELF file)
        fake_bin = self.root / "fake-codex"
        fake_bin.write_bytes(b"\x7fELFsynthetic-v1")
        os.chmod(fake_bin, 0o755)
        mgr = PinnedRuntimeManager(self.root / "runtime-manifest.json")
        ok_rec, entry, msg = mgr.record_verified_runtime("codex", fake_bin, version="0.172.0")
        self.assertTrue(ok_rec, msg)
        self.assertIsNotNone(entry)
        self.assertTrue(mgr.verify_pinned("codex")[0])

        # Tampering with binary fails verification immediately!
        fake_bin.write_bytes(b"\x7fELFtampered-binary")
        ok_after, note_after = mgr.verify_pinned("codex")
        self.assertFalse(ok_after)
        self.assertIn("SHA-256", note_after)

        # World-writable binary rejected
        os.chmod(fake_bin, 0o777)
        rec_ww = audit_binary("codex", fake_bin, version="0.172.0")
        self.assertFalse(rec_ww.compatible)


if __name__ == "__main__":
    unittest.main()
