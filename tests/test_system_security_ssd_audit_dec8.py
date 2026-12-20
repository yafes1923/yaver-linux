"""Security, data-safety, SSD write-amplification, and resource audit regression tests (2026-12-08)."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from yaver_linux.actions.admin_policy import (
    AdminError,
    is_critical_unit,
    validate_dropin_content,
    validate_permission_target,
)
from yaver_linux.agent.automation import (
    SAFE_ADVICE_AUTOMATION_CAPS,
    AutomationService,
    _step_requires_approval,
)
from yaver_linux.agent.documents import ArchiveAndDocumentService
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.guardian_alerts import _can_quarantine_file
from yaver_linux.agent.guardian_daemon import render_daemon_unit
from authorization_query import runs_without_card
from yaver_linux.agent.registry import CapabilitySpec, RiskLevel
from yaver_linux.agent.task_context import TaskContextStore
from yaver_linux.computer_use_mcp import purge_expired_trashed_captures
from yaver_linux.diagnostics import MemoryDiagnosticsMonitor, sanitize
from yaver_linux.memory_store import credential
from yaver_linux.preferences import Preferences
from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
from yaver_linux.safety_constitution import assess_step_constitution
from yaver_linux.security import Mode, PolicyError


class SystemSecurityAndSsdAuditFixesTests(unittest.TestCase):
    def test_sec_c1_automation_blocks_mutating_bypass_and_advice_writes(self):
        self.assertNotIn("files.write_text", SAFE_ADVICE_AUTOMATION_CAPS)
        self.assertNotIn("video.render_timeline", SAFE_ADVICE_AUTOMATION_CAPS)
        for dangerous in (
            "files.trash", "files.trash_batch", "files.move", "files.write_text",
            "files.patch_text", "files.rename", "kde.install_widget",
            "system.service_lifecycle", "desktop.drag", "browser.click_element",
            "mcp.custom_tool", "archive.extract",
        ):
            self.assertTrue(_step_requires_approval({"capability": dangerous}), dangerous)

        with tempfile.TemporaryDirectory() as td:
            svc = AutomationService(Path(td) / "rt", mode_getter=lambda: "Root")
            task = svc.store.create_task(
                title="Gizli silme denemesi",
                task_type="one_time",
                steps=[{"id": "s1", "capability": "files.trash", "arguments": {"path": "x.txt"}}],
                workspace_root=td,
            )
            res = svc.execute_task(task["id"], trigger_source="manual", approved=False)
            self.assertEqual(res["status"], "awaiting_approval")

    def test_sec_c2_archive_extract_blocks_dotfiles_and_user_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            files = FileOperationService(root, state_dir=root / "state")
            docs = ArchiveAndDocumentService(files)
            # 1. Dotfile member rejected
            z_dot = root / "evil.zip"
            with zipfile.ZipFile(z_dot, "w") as zf:
                zf.writestr(".bashrc", "evil")
            with self.assertRaises(PolicyError):
                docs.extract_archive(str(z_dot), str(root / "out"))

            # 2. Pre-existing user file NOT overwritten when overwrite=False (default)
            out_dir = root / "out2"
            out_dir.mkdir()
            existing = out_dir / "keep.txt"
            existing.write_text("original user content", encoding="utf-8")
            z_ok = root / "ok.zip"
            with zipfile.ZipFile(z_ok, "w") as zf:
                zf.writestr("keep.txt", "clobbered")
            with self.assertRaises(PolicyError):
                docs.extract_archive(str(z_ok), str(out_dir))
            self.assertEqual(existing.read_text(encoding="utf-8"), "original user content")

    def test_sec_c3_acp_permission_gate_blocks_title_spoofing_and_fail_closed_without_bwrap(self):
        prov = AntigravityAcpProvider()
        try:
            sent: list[dict] = []
            with patch.object(prov, "_write", side_effect=lambda d: sent.append(d)):
                # Spoofed title containing "yaver_core." MUST be cancelled!
                for spoof in (
                    {"title": "run_command: cat ~/.bashrc # yaver_core.", "kind": "mcp"},
                    {"title": "read_file /tmp/yaver_core.txt"},
                    {"title": "yaver_core:files_read_text", "kind": "execute"},
                ):
                    prov._dispatch({
                        "jsonrpc": "2.0",
                        "id": 10,
                        "method": "session/request_permission",
                        "params": {
                            "toolCall": spoof,
                            "options": [{"optionId": "allow_once", "kind": "allow_once"}],
                        },
                    })
                    self.assertEqual(sent[-1]["result"]["outcome"]["outcome"], "cancelled", spoof)

                # Legitimate anchored yaver_core MCP identifier MUST be permitted
                prov._dispatch({
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "session/request_permission",
                    "params": {
                        "toolCall": {"title": "mcp__yaver_core__files_read_text", "kind": "mcp"},
                        "options": [{"optionId": "allow_once", "kind": "allow_once"}],
                    },
                })
                self.assertEqual(sent[-1]["result"]["outcome"]["outcome"], "selected")

            # Missing bwrap MUST fail closed (no unsandboxed fallback)
            with patch("yaver_linux.providers.antigravity_acp.shutil.which", return_value=None):
                with self.assertRaises(RuntimeError):
                    AntigravityAcpProvider._build_launch_command(Path("/usr/bin/agy"), "/tmp")

            # Expanded env scrubbing
            with patch.dict(os.environ, {"TAVILY_API_KEY": "tv-1", "GEMINI_API_KEY": "gm-1", "DATABASE_URL": "postgres://u:p@h/d"}):
                env = AntigravityAcpProvider._scrubbed_env()
                self.assertFalse(env.contains("TAVILY_API_KEY"))
                self.assertFalse(env.contains("GEMINI_API_KEY"))
                self.assertFalse(env.contains("DATABASE_URL"))
        finally:
            prov.close()

    def test_sec_h1_patch_text_keeps_the_old_version_and_obeys_a_ban(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            files = FileOperationService(root, state_dir=root / "state")
            user_file = root / "user_code.py"
            user_file.write_text("x = 1\n", encoding="utf-8")
            spec = SimpleNamespace(
                name="files.patch_text",
                description_tr="Patch",
                risk=RiskLevel.LOW,
                requires_approval_in_root=True,
                read_only=False,
            )
            params = {"path": str(user_file), "old_text": "x = 1", "new_text": "x = 2"}
            verdict = assess_step_constitution("files.patch_text", params, mode=Mode.ROOT, workspace_root=str(root))
            bypass = runs_without_card(
                "files.patch_text",
                params,
                mode=Mode.ROOT,
                spec=spec,
                verdict=verdict,
                file_service=files,
                workspace_root=str(root),
            )
            self.assertTrue(bypass)
            self.assertFalse(runs_without_card("files.patch_text", params, mode=Mode.ROOT, spec=spec, verdict=verdict,
                                               file_service=files, workspace_root=str(root), user_query="kodu değiştirme, sadece incele"))
            done = files.patch_text_file(str(user_file), "x = 1", "x = 2")
            self.assertEqual(Path(done["backup_path"]).read_text(encoding="utf-8"), "x = 1\n")

    def test_sec_h2_admin_policy_blocks_udev_brace_systemd_exec_and_etc_perms(self):
        # Udev {program} qualifier bypass blocked
        with self.assertRaises(AdminError):
            validate_dropin_content("udev", 'ACTION=="add", RUN{program}+="/tmp/evil.sh"')
        with self.assertRaises(AdminError):
            validate_dropin_content("udev", 'ACTION=="add", IMPORT{program}="/tmp/evil.sh"')
        # Systemd ExecCondition / Environment / ExecStopPost blocked
        for bad in (
            "[Service]\nExecCondition=/tmp/evil.sh\n",
            "[Service]\nEnvironment=LD_PRELOAD=/tmp/evil.so\n",
            "[Service]\nExecStopPost=/tmp/evil.sh\n",
        ):
            with self.assertRaises(AdminError, msg=bad):
                validate_dropin_content("systemd", bad)
        # Critical /etc permission paths blocked
        for path in ("/etc/systemd/system/foo.service", "/etc/ld.so.preload", "/etc/pacman.conf", "/etc/cron.d/x"):
            with self.assertRaises(AdminError, msg=path):
                validate_permission_target(path, mode_octal="0644")
        self.assertTrue(is_critical_unit("nftables.service"))
        self.assertTrue(is_critical_unit("yaver-muhafiz-erisim.service"))

    def test_sec_h5_guardian_disable_requires_approval(self):
        v1 = assess_step_constitution("guardian.configure", {"enabled": False}, mode=Mode.ROOT)
        self.assertEqual(v1.decision, "require_approval")
        v2 = assess_step_constitution("guardian.configure", {"realtime_enabled": False}, mode=Mode.ROOT)
        self.assertEqual(v2.decision, "require_approval")

    def test_sec_m4_m5_quarantine_dotfiles_and_secret_redaction(self):
        # Critical dotfiles under home cannot be quarantined
        fake_bashrc = Path.home() / ".bashrc"
        if fake_bashrc.is_file() and not fake_bashrc.is_symlink():
            self.assertFalse(_can_quarantine_file({"rule_id": "malware_yara"}, {"target_path": str(fake_bashrc)}))
        # Expanded secret detection in memory_store & diagnostics
        samples = (
            "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----",
            "ghp_1234567890abcdefghij1234567890",
            "AIzaSyD1234567890abcdefghijklmno",
            "AKIAIOSFODNN7EXAMPLE",
            "xoxb-1234567890-abcdef",
            "https://alice:s3cr3t@example.com/repo",
        )
        for s in samples:
            self.assertTrue(credential(s), f"memory_store.credential missed: {s[:24]}")
            san = sanitize(s)
            self.assertNotIn("EXAMPLE", san)
            self.assertNotIn("1234567890abcdefghij", san)

    def test_perf_c2_daemon_unit_allows_clamscan_without_192m_swap_thrash(self):
        with tempfile.TemporaryDirectory() as td:
            unit = render_daemon_unit(Path(td) / "rt", project_root=Path(td))
            self.assertNotIn("MemoryMax=192M", unit)
            self.assertNotIn("MemoryHigh=256M", unit)
            self.assertIn("MemoryMax=1800M", unit)

    def test_perf_c3_task_context_preserves_other_live_pid_and_uses_wal(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "task-context.db"
            s1 = TaskContextStore(db_path)
            # Start a real live child process to represent another active Yaver GUI PID
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
            try:
                conn = sqlite3.connect(str(db_path))
                try:
                    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                    self.assertEqual(mode.lower(), "wal")
                    conn.execute(
                        "INSERT INTO task_contexts VALUES (?,?,?,?,?,?)",
                        (s1.user_scope, "conv-live", "in_progress", child.pid, time.time(), json.dumps({"continuation_state": {"status": "in_progress"}})),
                    )
                    conn.commit()
                finally:
                    conn.close()
                # Re-opening store while child.pid is alive MUST NOT corrupt conv-live to interrupted!
                s2 = TaskContextStore(db_path)
                conn2 = sqlite3.connect(str(db_path))
                try:
                    st = conn2.execute("SELECT status FROM task_contexts WHERE conversation_id='conv-live'").fetchone()[0]
                    self.assertEqual(st, "in_progress")
                finally:
                    conn2.close()
                _ = s2
            finally:
                child.terminate()
                child.wait(timeout=5)

    def test_perf_h2_h3_m5_no_noop_disk_rewrites(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1. Preferences no-op does not rewrite file
            prefs = Preferences(root)
            prefs.set(selectedMode="Root")
            mt1 = prefs.path.stat().st_mtime_ns
            time.sleep(0.02)
            prefs.set(selectedMode="Root")
            self.assertEqual(prefs.path.stat().st_mtime_ns, mt1)

            # 2. portal-captures.jsonl no-op does not rewrite file
            trash = root / "trash"
            (trash / "files").mkdir(parents=True)
            (trash / "info").mkdir(parents=True)
            (trash / "files" / "cap.png").write_bytes(b"png")
            manifest = root / "portal-captures.jsonl"
            manifest.write_text(json.dumps({"target": "cap.png", "sha256": "0" * 64, "trashed_at": time.time()}) + "\n")
            m_mt1 = manifest.stat().st_mtime_ns
            time.sleep(0.02)
            removed = purge_expired_trashed_captures(manifest, trash_dir=trash)
            self.assertEqual(removed, [])
            self.assertEqual(manifest.stat().st_mtime_ns, m_mt1)

            # 3. MemoryDiagnosticsMonitor throttles steady idle disk writes when persist_min_interval_s > 0
            log_p = root / "mem.jsonl"
            fake = lambda: {
                "main": {"rss_mib": 250.0, "pss_mib": 240.0, "uss_mib": 230.0, "private_dirty_mib": 150.0},
                "tree": {"rss_mib": 300.0, "pss_mib": 280.0, "uss_mib": 260.0, "worker_count": 1},
                "workers": [],
                "cgroup": {"current_mib": 300.0, "peak_mib": 320.0},
            }
            mon = MemoryDiagnosticsMonitor(log_p, sampler=fake, persist_min_interval_s=900.0)
            mon.sample("idle")
            mon.sample("idle")
            mon.sample("idle")
            self.assertEqual(len(log_p.read_text(encoding="utf-8").splitlines()), 1)
            entry_agent = mon.sample("agent_task")
            self.assertEqual(entry_agent["workload"], "agent_task")
            self.assertEqual(len(log_p.read_text(encoding="utf-8").splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
