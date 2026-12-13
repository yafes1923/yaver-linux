"""Focused tests for autonomous evidence-based problem solving and Option 1 signed PKGBUILD packaging."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from zipfile import ZipFile

from yaver_linux.actions.native_alpm import PackageError, signature_level
from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor, truncate_tool_payload
from yaver_linux.providers.openai_api import OpenAIProvider


class AutonomousProblemSolvingTests(unittest.TestCase):
    def test_evidence_preserving_truncation_retains_errors_and_head_tail(self):
        filler = "\n".join(f"2026-12-02 08:00:{i:02d} info routine log line {i} " + ("x" * 60) for i in range(180))
        verbose_log = "HEADER_FIRST_LINE: unit=test-demo.service\n" + filler + "\nFATAL_ROOT_CAUSE: EACCES missing /var/lib/demo/socket\n"
        raw = {
            "ok": False,
            "error": "Service exited with status 1",
            "error_category": "execution_error",
            "safe_alternatives": ["system.coredump_inspect", "files.read_text"],
            "logs": verbose_log,
            "lines": [f"line-{i}" for i in range(120)],
        }
        truncated_json = truncate_tool_payload(
            raw, capability="system.journal_query", ok=False, summary="Servis hata verdi", max_chars=7000
        )
        parsed = json.loads(truncated_json)
        self.assertTrue(parsed["data_truncated"])
        self.assertEqual(parsed["error"], "Service exited with status 1")
        self.assertIn("HEADER_FIRST_LINE", parsed["logs"])
        self.assertIn("FATAL_ROOT_CAUSE: EACCES missing /var/lib/demo/socket", parsed["logs"])
        self.assertIn("karakter atlandı", parsed["logs"])
        self.assertIn("omitted_evidence_hint", parsed)
        self.assertEqual(parsed["lines"]["total_items"], 120)
        self.assertEqual(parsed["lines"]["tail"][-1], "line-119")

    def test_adaptive_plan_repeated_failure_detection_and_completion_audit(self):
        mon = TurnStrategyMonitor()
        plan_state = mon.update_plan(
            steps=[
                {"step": "Günlükleri incele", "status": "completed"},
                {"step": "Yapılandırmayı düzelt", "status": "in_progress"},
                {"step": "Yetkili sistem adımını uygula", "status": "blocked"},
            ],
            hypotheses=[
                {"hypothesis": "Eksik ortam değişkeni", "status": "ruled_out", "evidence": "env tam"},
                {"hypothesis": "Yanlış port çakışması", "status": "confirmed", "evidence": "EADDRINUSE"},
            ],
        )
        self.assertEqual(plan_state["pending_count"], 1)
        self.assertEqual(plan_state["blocked_count"], 1)

        # First failure records unresolved failure without loop nudge
        note1 = mon.observe("files.read_text", {"ok": False, "error": "ENOENT"}, arguments_digest="abc123", read_only=True)
        self.assertEqual(note1, "")
        # Second identical failure triggers bounded loop-prevention nudge!
        note2 = mon.observe(
            "files.read_text",
            {"ok": False, "error": "ENOENT", "safe_alternatives": ["files.find_files"]},
            arguments_digest="abc123",
            read_only=True,
        )
        self.assertIn("Tekrarlanan hata engeli", note2)
        self.assertIn("files.find_files", note2)

        audit_before = mon.completion_audit()
        self.assertFalse(audit_before["complete_cleanly"])
        self.assertEqual(len(audit_before["unresolved_failures"]), 1)
        self.assertEqual(len(audit_before["blocked_steps"]), 1)

        # Recovery on files.read_text clears unresolved_failures, but blocked step STILL prevents false completion!
        mon.observe("files.read_text", {"ok": True}, arguments_digest="def456", read_only=True)
        audit_mid = mon.completion_audit()
        self.assertFalse(audit_mid["complete_cleanly"])
        self.assertEqual(len(audit_mid["unresolved_failures"]), 0)
        self.assertEqual(len(audit_mid["blocked_steps"]), 1)

    def test_safe_parallel_readonly_tools_capped_at_four_and_mutations_serialized(self):
        active = 0
        max_concurrent = 0
        lock = threading.Lock()

        def fake_handler(name, args):
            nonlocal active, max_concurrent
            with lock:
                active += 1
                max_concurrent = max(max_concurrent, active)
            time.sleep(0.08)
            with lock:
                active -= 1
            return {"content": [{"type": "text", "text": f"{name}:{args['idx']}"}]}

        ro_calls = [
            {"id": f"c{i}", "function": {"name": "files_read_text", "arguments": json.dumps({"idx": i})}}
            for i in range(6)
        ]
        cancel = threading.Event()
        t0 = time.monotonic()
        res_ro = OpenAIProvider._execute_tool_batch(ro_calls, fake_handler, cancel, lambda n: n == "files_read_text")
        elapsed_ro = time.monotonic() - t0
        self.assertEqual([r["content"][0]["text"] for r in res_ro], [f"files_read_text:{i}" for i in range(6)])
        self.assertGreaterEqual(max_concurrent, 2)
        self.assertLessEqual(max_concurrent, 4)
        self.assertLess(elapsed_ro, 0.35)

        # Mutating calls MUST stay strictly sequential (max_concurrent == 1)
        max_concurrent = 0
        mut_calls = [
            {"id": f"m{i}", "function": {"name": "files_patch_text", "arguments": json.dumps({"idx": i})}}
            for i in range(3)
        ]
        res_mut = OpenAIProvider._execute_tool_batch(mut_calls, fake_handler, cancel, lambda n: n == "files_read_text")
        self.assertEqual(len(res_mut), 3)
        self.assertEqual(max_concurrent, 1)


class Option1SignedPkgbuildLifecycleTests(unittest.TestCase):
    def test_signature_level_never_weakened(self):
        self.assertGreater(signature_level(["PackageRequired", "DatabaseRequired"]), 0)
        for bad in (["PackageOptional"], ["PackageNever"], ["PackageRequired", "PackageTrustAll"], ["PackageRequired", "DatabaseTrustAll"]):
            with self.assertRaises(PackageError):
                signature_level(bad)

    def test_isolated_signed_pkgbuild_repo_and_atomic_self_update_rollback(self):
        if not all(shutil.which(cmd) for cmd in ("makepkg", "repo-add", "gpg")):
            self.skipTest("makepkg/repo-add/gpg not available")
        repo_root = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(repo_root / "tools"))
        from build_signed_helper_repo import build_signed_package_and_repo

        with tempfile.TemporaryDirectory(prefix="jarvis-gpg-iso-") as td:
            base = Path(td)
            gnupg = base / "gnupg"
            gnupg.mkdir(mode=0o700)
            env = dict(os.environ, GNUPGHOME=str(gnupg))
            batch = (
                "%no-protection\n"
                "Key-Type: eddsa\n"
                "Key-Curve: ed25519\n"
                "Name-Real: Yaver Isolated Test Key\n"
                "Name-Email: test-isolated@example.invalid\n"
                "Expire-Date: 1d\n"
                "%commit\n"
            )
            gen = subprocess.run(["gpg", "--batch", "--gen-key"], input=batch, text=True, env=env, capture_output=True, timeout=30, check=False)
            self.assertEqual(gen.returncode, 0, gen.stderr)
            fpr_proc = subprocess.run(["gpg", "--with-colons", "--fingerprint"], text=True, env=env, capture_output=True, timeout=15, check=False)
            fpr = next(ln.split(":")[9] for ln in fpr_proc.stdout.splitlines() if ln.startswith("fpr:"))

            out_repo = base / "signed-repo"
            built = build_signed_package_and_repo(
                repo_root=repo_root,
                output_repo_dir=out_repo,
                gpg_key=fpr,
                repo_name="yaver-local",
                pkgver="0.4.0",
                pkgrel="1",
                gnupg_home=gnupg,
            )
            self.assertTrue(built["ok"] and built["signature_verified"])
            self.assertTrue(Path(built["package_path"]).is_file())
            self.assertTrue(Path(built["package_sig"]).is_file())
            self.assertTrue(Path(built["repo_db"]).is_file())
            self.assertTrue(Path(built["repo_db_sig"]).is_file())

            # Validate atomic inode self-update & rollback on an active running zipapp in isolation
            helper_live = base / "management-helper"
            helper_v1 = base / "helper-v1.bak"
            helper_v2 = base / "helper-v2.new"
            with ZipFile(helper_live, "w") as zf:
                zf.writestr("__main__.py", "import time, sys; print('v1-start', flush=True); time.sleep(0.15); print('v1-end', flush=True)\n")
            helper_live.chmod(0o755)
            shutil.copy2(helper_live, helper_v1)
            with ZipFile(helper_v2, "w") as zf:
                zf.writestr("__main__.py", "print('v2-ok')\n")
            helper_v2.chmod(0o755)

            running_v1 = subprocess.Popen([sys.executable, str(helper_live)], stdout=subprocess.PIPE, text=True)
            time.sleep(0.05)
            # Atomic rename while v1 is running (exact libalpm inode replacement behavior!)
            os.replace(helper_v2, helper_live)
            out_v1, _ = running_v1.communicate(timeout=5)
            self.assertEqual(running_v1.returncode, 0)
            self.assertIn("v1-start", out_v1)
            self.assertIn("v1-end", out_v1)

            # New process runs v2 cleanly
            out_v2 = subprocess.run([sys.executable, str(helper_live)], capture_output=True, text=True, timeout=5, check=True)
            self.assertEqual(out_v2.stdout.strip(), "v2-ok")

            # Rollback restores v1 cleanly
            os.replace(helper_v1, helper_live)
            out_rb = subprocess.run([sys.executable, str(helper_live)], capture_output=True, text=True, timeout=5, check=True)
            self.assertIn("v1-end", out_rb.stdout)


class VerifyScriptIsolationAndTokenOptimizationsTests(unittest.TestCase):
    def test_verify_python_script_stages_sibling_configs_readonly_and_excludes_secrets(self):
        if not shutil.which("bwrap"):
            self.skipTest("bwrap not available")
        import hashlib
        from yaver_linux.agent.files import FileOperationService
        from yaver_linux.agent.system_ops import SystemOpsService

        with tempfile.TemporaryDirectory(prefix="jarvis-verify-sib-") as td:
            ws = Path(td)
            (ws / "port.conf").write_text("PORT=8085\n", encoding="utf-8")
            (ws / "override.d").mkdir()
            (ws / "override.d" / "99-local.json").write_text('{"timeout": 30}\n', encoding="utf-8")
            # Sensitive sibling files MUST NOT be staged into the sandbox!
            (ws / ".env").write_text("API_KEY=super-secret-value\n", encoding="utf-8")
            (ws / "private.key").write_text("PRIVATE_KEY_DATA\n", encoding="utf-8")

            script = ws / "check_all.py"
            code = (
                "import json\nfrom pathlib import Path\n"
                "root = Path(__file__).parent\n"
                "assert (root / 'port.conf').read_text().strip() == 'PORT=8085'\n"
                "assert json.loads((root / 'override.d' / '99-local.json').read_text())['timeout'] == 30\n"
                "assert not (root / '.env').exists(), 'ENV_LEAKED'\n"
                "assert not (root / 'private.key').exists(), 'KEY_LEAKED'\n"
                "try:\n"
                "    (root / 'port.conf').write_text('MUTATED')\n"
                "    raise AssertionError('WORKSPACE_WRITABLE')\n"
                "except OSError:\n"
                "    pass\n"
                "print('SIBLING_RO_VERIFIED')\n"
            )
            script.write_text(code, encoding="utf-8")
            sha = hashlib.sha256(script.read_bytes()).hexdigest()

            fs = FileOperationService(ws)
            ops = SystemOpsService()
            res = ops.verify_python_script("check_all.py", sha, file_service=fs, root_override=ws)
            self.assertTrue(res["ok"], res)
            self.assertTrue(res["verified"], res)
            self.assertIn("SIBLING_RO_VERIFIED", res.get("output", ""))

    def test_token_based_compaction_and_task_aware_api_history_and_compact_schemas(self):
        from yaver_linux.agent.codex_runtime import CodexAppServerRuntime, compact_tool_description, compact_tool_schema
        from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel

        # 1. Task-aware API history retention preserves initial task goal + recent turns + summary note
        history = [{"role": "user", "content": "INITIAL_GOAL: Fix CachyOS audio routing"}]
        for i in range(18):
            history.append({"role": "user" if i % 2 == 0 else "assistant", "content": f"Step {i}: " + ("a" * 1600)})
        trimmed = OpenAIProvider._trim_history_task_aware(history, max_chars=8000, keep_recent=6)
        self.assertEqual(trimmed[0]["content"], "INITIAL_GOAL: Fix CachyOS audio routing")
        self.assertIn("Önceki görev bağlamı özeti", trimmed[1]["content"])
        self.assertLess(sum(len(m["content"]) for m in trimmed), 10_000)

        # 2. Compact tool description & schema preserve structure while cutting bloat
        spec = CapabilitySpec(
            name="demo.inspect",
            title_tr="Demo",
            description_tr="Bu çok uzun bir açıklama metnidir " * 10,
            category="system",
            risk=RiskLevel.READ_ONLY,
            read_only=True,
            idempotent=True,
            input_schema={
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Çok uzun parametre açıklaması " * 6, "maxLength": 80},
                },
                "required": ["target"],
            },
            handler=lambda p, c, h: {"ok": True},
        )
        cdesc = compact_tool_description(spec)
        cschema = compact_tool_schema(spec.input_schema)
        self.assertLessEqual(len(cdesc), 120)
        self.assertEqual(cschema["properties"]["target"]["maxLength"], 80)
        self.assertLessEqual(len(cschema["properties"]["target"]["description"]), 50)

        # 3. Native token-based Codex compaction triggers when input_tokens >= 65% of context window
        compacted = []
        fake_prov = type("P", (), {
            "last_token_usage": {"input_tokens": 140_000, "cached_input_tokens": 100_000, "model_context_window": 200_000},
            "compact_thread": lambda self, scope="chat": compacted.append(scope),
            "set_tool_call_handler": lambda self, fn: None,
            "completed": type("S", (), {"connect": lambda self, fn: None})(),
            "error": type("S", (), {"connect": lambda self, fn: None})(),
        })()
        rt = CodexAppServerRuntime(fake_prov, agent_service=None)
        rt._active_conversation_id = "conv-tok"
        rt.notify_turn_finished("completed")
        self.assertEqual(compacted, ["chat"])

        # 4. CodexProvider parses thread/tokenUsage/updated into cached vs uncached input tokens
        from yaver_linux.providers.codex import CodexProvider
        prov = CodexProvider()
        prov._dispatch(
            {
                "method": "thread/tokenUsage/updated",
                "params": {
                    "tokenUsage": {
                        "last": {
                            "inputTokens": 40_000,
                            "cachedInputTokens": 31_000,
                            "outputTokens": 1_200,
                            "totalTokens": 41_200,
                        },
                        "modelContextWindow": 200_000,
                    }
                },
            }
        )
        self.assertEqual(prov.last_token_usage["input_tokens"], 40_000)
        self.assertEqual(prov.last_token_usage["cached_input_tokens"], 31_000)
        self.assertEqual(prov.last_token_usage["uncached_input_tokens"], 9_000)
        self.assertEqual(prov.last_token_usage["output_tokens"], 1_200)
        self.assertEqual(prov.last_token_usage["model_context_window"], 200_000)


if __name__ == "__main__":
    unittest.main()
