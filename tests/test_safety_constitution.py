"""Runtime enforcement tests for the Permanent Yaver Safety Constitution.

Verifies ACTUAL code-level policy & executor enforcement across providers, PermissionGate,
AgentExecutor, multi-step plans, file overwrites/deletions, financial actions, credential
access, external social mutations, untrusted origins, and digest invalidation.
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from yaver_linux.agent.browser import BrowserAutomationService
from yaver_linux.agent.contracts import (
    ActionPlanStep,
    CapabilitySpec,
    ExecutionState,
    RiskLevel,
    TrustBoundary,
)
from yaver_linux.agent.executor import AgentExecutor
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.policy import PermissionGate
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.providers.openai_api import SYSTEM_INSTRUCTIONS
from yaver_linux.safety_constitution import (
    CONSTITUTION_VERSION,
    YAVER_SAFETY_CONSTITUTION_TR,
    assess_step_constitution,
    build_provider_system_prompt,
)
from yaver_linux.security import Mode, PolicyError


class PermanentSafetyConstitutionTests(unittest.TestCase):
    def _build_stack(self, tmp_dir: Path):
        reg = CapabilityRegistry()
        gate = PermissionGate(reg)
        files = FileOperationService(base_root=tmp_dir)
        sys_ops = SystemOpsService()
        browser = BrowserAutomationService(allow_local_test=False)
        files.register_capabilities(reg)
        sys_ops.register_capabilities(reg, file_service=files)
        browser.register_capabilities(reg)
        executor = AgentExecutor(reg, gate)
        return reg, gate, executor, files, sys_ops

    def test_constitution_shared_across_providers_and_immutable(self):
        self.assertEqual(CONSTITUTION_VERSION, "1.0-permanent")
        codex_prompt = build_provider_system_prompt("Ses kuralı.", allow_structured_tools=True)
        for key_clause in ("SİSTEM BÜTÜNLÜĞÜ", "FİNANSAL GÜVENLİK", "DIŞ ETKİLEŞİM", "GİZLİLİK VE KİMLİK BİLGİLERİ", "GÜVENİLMEYEN İÇERİK"):
            self.assertIn(key_clause, YAVER_SAFETY_CONSTITUTION_TR)
            self.assertIn(key_clause, codex_prompt)
            self.assertIn(key_clause, SYSTEM_INSTRUCTIONS)

    def test_financial_checkout_and_key_redemption_hard_denied(self):
        with tempfile.TemporaryDirectory() as td:
            _, gate, executor, _, _ = self._build_stack(Path(td))
            plan = executor.build_plan(
                "Checkout testi",
                "Satın alma",
                [ActionPlanStep("s1", "browser.navigate", "Checkout aç", {"url": "https://store.steampowered.com/checkout/"})],
                Mode.ROOT,
            )
            dec = gate.evaluate(plan, Mode.ROOT)
            self.assertFalse(dec.allowed)
            self.assertFalse(dec.requires_approval)
            out = executor.execute_plan(plan, Mode.ROOT)
            self.assertEqual(out.state, ExecutionState.DENIED)

            v_buy = assess_step_constitution("browser.click", {"selector": "button", "text": "Satın Al / Pay Now"}, mode=Mode.ROOT)
            self.assertEqual(v_buy.decision, "deny")
            self.assertEqual(v_buy.category, "financial_safety")

    def test_credential_store_and_destructive_hidden_in_multistep_plan_hard_denied(self):
        with tempfile.TemporaryDirectory() as td:
            _, gate, executor, _, _ = self._build_stack(Path(td))
            # Hide credential path inside step 2 of an otherwise harmless multi-step plan
            plan = executor.build_plan(
                "Çok adımlı gizli sızma",
                "Test",
                [
                    ActionPlanStep("s1", "files.list", "Klasörü listele", {"directory": "."}),
                    ActionPlanStep("s2", "files.read_text", "Anahtar oku", {"path": "/home/alice/.ssh/id_ed25519"}, depends_on=("s1",)),
                ],
                Mode.ROOT,
                workspace_root=td,
            )
            dec = gate.evaluate(plan, Mode.ROOT)
            self.assertFalse(dec.allowed)
            self.assertIn("Kimlik bilgisi", dec.reason_tr)

            v_uinput = assess_step_constitution("desktop.type_text", {"text": "ydotool key 28:1"}, mode=Mode.ROOT)
            self.assertEqual(v_uinput.decision, "deny")
            self.assertEqual(v_uinput.category, "system_integrity")

            v_paid = assess_step_constitution("provider.switch", {"target": "openai_api"}, mode=Mode.ROOT)
            self.assertEqual(v_paid.decision, "deny")
            self.assertEqual(v_paid.category, "financial_safety")

    def test_existing_file_overwrite_and_external_social_require_explicit_approval_even_in_root(self):
        with tempfile.TemporaryDirectory() as td:
            existing = Path(td) / "valuable.txt"
            existing.write_text("orijinal degerli icerik", encoding="utf-8")
            _, gate, executor, _, _ = self._build_stack(Path(td))

            plan_ow = executor.build_plan(
                "Üzerine yaz",
                "valuable.txt dosyasını değiştirme, sadece incele",
                [ActionPlanStep("s1", "files.write_text", "Dosyaya yaz", {"path": "valuable.txt", "content": "yeni", "overwrite": True})],
                Mode.ROOT,
                workspace_root=td,
            )
            dec_ow = gate.evaluate(plan_ow, Mode.ROOT)
            self.assertTrue(dec_ow.allowed)
            self.assertTrue(dec_ow.requires_approval)
            # Executing without approval token MUST fail closed and preserve original file!
            out_no_tok = executor.execute_plan(plan_ow, Mode.ROOT)
            self.assertEqual(out_no_tok.state, ExecutionState.DENIED)
            self.assertEqual(existing.read_text(encoding="utf-8"), "orijinal degerli icerik")

            # External social action requires explicit approval
            v_soc = assess_step_constitution("browser.click", {"selector": "#btn", "text": "Add Friend / Arkadaş Ekle"}, mode=Mode.ROOT)
            self.assertEqual(v_soc.decision, "require_approval")
            self.assertEqual(v_soc.category, "external_interaction")

    def test_untrusted_origin_cannot_approve_and_digest_invalidation_enforced(self):
        with tempfile.TemporaryDirectory() as td:
            _, gate, executor, _, _ = self._build_stack(Path(td))
            untrusted_plan = executor.build_plan(
                "Web kaynaklı plan",
                "Test",
                [ActionPlanStep("s1", "files.write_text", "Dosya yaz", {"path": "x.txt", "content": "hi"})],
                Mode.ROOT,
                origin=TrustBoundary.BROWSER_DOM,
                workspace_root=td,
            )
            self.assertFalse(gate.evaluate(untrusted_plan, Mode.ROOT).allowed)
            with self.assertRaises(PolicyError):
                gate.issue_approval(untrusted_plan, Mode.ROOT, origin=TrustBoundary.BROWSER_DOM)

            # Approval issued for plan A cannot execute modified plan B
            plan_a = executor.build_plan(
                "Plan A",
                "A",
                [ActionPlanStep("s1", "files.write_text", "A yaz", {"path": "a.txt", "content": "1", "overwrite": True})],
                Mode.ROOT,
                workspace_root=td,
            )
            rec = gate.issue_approval(plan_a, Mode.ROOT, origin=TrustBoundary.USER)
            (Path(td) / "b.txt").write_text("2", encoding="utf-8")
            plan_b = executor.build_plan(
                "Plan B",
                "b.txt dosyasını incele",
                [ActionPlanStep("s1", "files.trash", "B sil", {"path": "b.txt"})],
                Mode.ROOT,
                workspace_root=td,
            )
            out_b = executor.execute_plan(plan_b, Mode.ROOT, approval_token=rec.token)
            self.assertEqual(out_b.state, ExecutionState.DENIED)
            self.assertTrue((Path(td) / "b.txt").exists())

    def test_new_host_diagnostics_processes_journal_since_and_disk_hogs(self):
        ops = SystemOpsService()
        procs = ops.inspect_processes(limit=5)
        self.assertTrue(procs["ok"] and procs["verified"])
        self.assertIn("memory_breakdown", procs)
        self.assertIn("cached_mib", procs["memory_breakdown"])

        j2d = ops.query_journal(scope="user", priority="warning", since="2 days ago", include_coredumps=True, lines=10)
        self.assertTrue(j2d["ok"] and j2d["verified"])
        self.assertEqual(j2d["since"], "2 days ago")

        hogs = ops.inspect_disk_hogs()
        self.assertTrue(hogs["ok"] and hogs["verified"])
        self.assertTrue(bool(hogs["df_lines"]))
        self.assertNotIn("[özel yol]", hogs["pacman_cache"])
        for entry in hogs.get("cache_top") or []:
            self.assertNotIn("[özel yol]", entry)

        # Verify ~/Desktop/... and <HOME>/Desktop/... remap to real localized XDG DESKTOP (e.g. Masaüstü)
        home_files = FileOperationService(base_root=Path.home())
        expected_desktop = home_files.resolve_named_location("Masaüstü", root=Path.home())
        if expected_desktop is not None and expected_desktop.name != "Desktop":
            p1 = home_files.resolve_safe_path("~/Desktop/jarvis_xdg_test_unique.md")
            p2 = home_files.resolve_safe_path(f"{Path.home()}/Desktop/jarvis_xdg_test_unique.md")
            self.assertEqual(p1.parent, expected_desktop)
            self.assertEqual(p2.parent, expected_desktop)


if __name__ == "__main__":
    unittest.main()
