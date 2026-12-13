"""Controller + AgentService + CodexAppServerRuntime UI approval & cancellation integration tests."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QGuiApplication

from yaver_linux.agent.contracts import ActionPlanStep, ExecutionPlan, RiskLevel
from yaver_linux.agent.xdg_paths import resolve_xdg_dir
from yaver_linux.controller import Controller
from yaver_linux.security import Mode


def _spin_until(predicate, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    QCoreApplication.processEvents()
    return bool(predicate())


class TestPhase4ControllerUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="jarvis-p4-ctrl-")
        self.runtime = Path(self.tmp.name) / "runtime"
        self.ws = Path(self.tmp.name) / "workspace"
        self.runtime.mkdir(mode=0o700)
        self.ws.mkdir(mode=0o700)
        self.ctrl = Controller(self.runtime, auto_connect=False, memory_directory=self.runtime / "personal")
        self.ctrl.preferences.values["spokenReplies"] = False
        self.ctrl.agent.set_workspace_root(self.ws)
        self.ctrl.agent.files.allow_gio_trash = False

    def tearDown(self):
        self.ctrl.close()
        QCoreApplication.processEvents()
        self.tmp.cleanup()

    def test_controller_suggestion_vs_root_and_approval_flow(self):
        # Default mode is Suggestion (Mode.ADVICE)
        self.assertEqual(self.ctrl.mode, Mode.ADVICE.value)

        # R0 read-only local network check works in Suggestion mode
        self.assertTrue(self.ctrl.sendMessage("internet bağlantımı kontrol et"))
        self.assertTrue(_spin_until(lambda: not self.ctrl.busy))
        self.assertIn("Aktif arayüz", self.ctrl.messages[-1]["text"])

        desktop_dir = resolve_xdg_dir("DESKTOP", base_root=self.ws)

        # R1 write plan blocked in Suggestion mode
        plan_mk = ExecutionPlan(
            plan_id="mk-adv-1",
            title_tr="Klasör oluştur",
            objective="TestKlasor oluştur",
            mode=Mode.ADVICE.value,
            steps=(ActionPlanStep("s1", "files.mkdir", "Klasör oluştur", {"path": str(desktop_dir / "TestKlasor")}),),
            max_risk=RiskLevel.LOW,
            created_monotonic=time.monotonic(),
            workspace_root=str(self.ws),
        )
        kind, msg = self.ctrl.agent.submit_plan(plan_mk)
        self.assertEqual(kind, "blocked")
        self.assertIn("Sadece Öneri", msg)
        self.assertFalse((desktop_dir / "TestKlasor").exists())

        # Switch to Root mode -> multi-step create folder + file executes and verifies
        self.ctrl.setMode(Mode.ROOT.value)
        folder_rel = str(desktop_dir / "TestKlasor")
        file_rel = str(desktop_dir / "TestKlasor" / "not.txt")
        plan_root = ExecutionPlan(
            plan_id="mk-root-1",
            title_tr="Klasör ve dosya oluştur",
            objective="TestKlasor/not.txt oluştur",
            mode=Mode.ROOT.value,
            steps=(
                ActionPlanStep("s1", "files.mkdir", "Klasör oluştur", {"path": folder_rel, "parents": True}),
                ActionPlanStep("s2", "files.write_text", "Dosya yaz", {"path": file_rel, "content": "Deneme123"}, depends_on=("s1",)),
            ),
            max_risk=RiskLevel.LOW,
            created_monotonic=time.monotonic(),
            workspace_root=str(self.ws),
        )
        kind2, _ = self.ctrl.agent.submit_plan(plan_root)
        self.assertEqual(kind2, "started")
        self.assertTrue(_spin_until(lambda: not self.ctrl.agent.busy))
        self.assertTrue((desktop_dir / "TestKlasor" / "not.txt").is_file())

        # R2 reversible trash on a pre-existing user file triggers approval card (canApprove=True), text "tamam sen çalıştır" does NOT bypass!
        user_file = desktop_dir / "sahip_notu.txt"
        user_file.write_text("Kullanıcının mevcut dosyası", encoding="utf-8")
        plan_trash = ExecutionPlan(
            plan_id="trash-root-1",
            title_tr="Çöp kutusuna taşı",
            objective="sahip_notu.txt çöp kutusuna taşı",
            mode=Mode.ROOT.value,
            steps=(ActionPlanStep("s1", "files.trash", "Çöp kutusuna taşı", {"path": str(user_file)}),),
            max_risk=RiskLevel.MEDIUM,
            created_monotonic=time.monotonic(),
            workspace_root=str(self.ws),
        )
        kind3, _ = self.ctrl.agent.submit_plan(plan_trash)
        self.assertEqual(kind3, "awaiting_approval")
        self.assertTrue(self.ctrl.agent.active)
        self.assertTrue(self.ctrl.agent.canApprove)

        # Trying to bypass via text confirmation is refused!
        self.assertTrue(self.ctrl.sendMessage("tamam sen çalıştır"))
        self.assertTrue(_spin_until(lambda: not self.ctrl.busy))
        self.assertIn("Onayla ve çalıştır", self.ctrl.messages[-1]["text"])
        self.assertTrue(user_file.is_file())

        # Wrong digest cannot approve
        self.ctrl.agent.approvePlan("wrong-digest-0000")
        self.assertTrue(self.ctrl.agent.canApprove)
        self.assertTrue(user_file.is_file())

        # Valid digest approves & executes reversible trash
        valid_digest = self.ctrl.agent.plan["digest"]
        self.ctrl.agent.approvePlan(valid_digest)
        self.assertTrue(_spin_until(lambda: not self.ctrl.agent.busy and not self.ctrl.agent.active))
        self.assertFalse(user_file.exists())

        # Verify persisted in İşlem Geçmişi export
        export = self.ctrl.formatOperationHistoryExport("all")
        self.assertIn("Klasör ve dosya oluştur", export)
        self.assertIn("Çöp kutusuna taşı", export)

    def test_controller_cancel_command(self):
        self.ctrl.setMode(Mode.ROOT.value)
        (self.ws / "demo.txt").write_text("abc")
        plan_trash = ExecutionPlan(
            plan_id="trash-cancel-1",
            title_tr="Çöp kutusuna taşı",
            objective="demo.txt çöp kutusuna taşı",
            mode=Mode.ROOT.value,
            steps=(ActionPlanStep("s1", "files.trash", "Çöp kutusuna taşı", {"path": "demo.txt"}),),
            max_risk=RiskLevel.MEDIUM,
            created_monotonic=time.monotonic(),
            workspace_root=str(self.ws),
        )
        kind, _ = self.ctrl.agent.submit_plan(plan_trash)
        self.assertEqual(kind, "awaiting_approval")
        self.assertTrue(self.ctrl.agent.active)
        self.assertTrue(self.ctrl.sendMessage("yaptığın işlemi durdur"))
        self.assertTrue(_spin_until(lambda: not self.ctrl.agent.active))
        self.assertTrue((self.ws / "demo.txt").is_file())


if __name__ == "__main__":
    unittest.main()
