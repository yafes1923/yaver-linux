"""Focused tests for the upgraded Setup Wizard (Dec 8): hardware detection, tiers,
safe user-space install + rollback, crash recovery, resume persistence, real verification,
free/paid guides, and zero-warning QML step rendering.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from yaver_linux.preferences import Preferences
from yaver_linux.setup_wizard import (
    SetupWizardBridge,
    WizardStateStore,
    component_catalog,
    detect_system_hardware,
    provider_guides,
    run_operational_verification,
)


def _wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.03)
    return bool(predicate())


class SetupWizardUpgradedTests(unittest.TestCase):
    def test_hardware_detection_reads_real_system_without_secrets(self) -> None:
        hw = detect_system_hardware()
        self.assertTrue(hw["os"])
        self.assertTrue(hw["cpu"])
        self.assertGreater(hw["ramGiB"], 0)
        cards = hw["summaryCards"]
        self.assertEqual(len(cards), 8)
        ids = {c["id"] for c in cards}
        self.assertEqual(ids, {"os", "desktop", "cpu", "gpu", "ram", "storage", "audio", "security"})
        serialized = json.dumps(hw, ensure_ascii=False).lower()
        for forbidden in ("serial", "sk-", "password", "token"):
            self.assertNotIn(forbidden, serialized)

    def test_component_catalog_separates_required_recommended_optional_and_blocks_polkit_auto_install(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-wiz-cat-") as td:
            pdir = Path(td)
            cat = component_catalog({}, profile_dir=pdir, models_dir=pdir / "models", isolated_profile=True)
            tiers = {c["tier"] for c in cat}
            self.assertEqual(tiers, {"required", "recommended", "optional"})

            by_id = {c["id"]: c for c in cat}
            # Required tier checks
            for req_id in ("core_runtime", "keys", "sandbox", "portal"):
                self.assertEqual(by_id[req_id]["tier"], "required")
                self.assertEqual(by_id[req_id]["tierLabel"], "Zorunlu")
            # Recommended tier checks
            for rec_id in ("chat", "voice", "piper_model", "whisper_model", "web", "ocr", "documents", "computer_use", "guardian", "guardian_feeds", "desktop_entry"):
                self.assertEqual(by_id[rec_id]["tier"], "recommended")
                self.assertEqual(by_id[rec_id]["tierLabel"], "Önerilen")
            # Optional tier checks
            for opt_id in ("wakeword_models", "browser", "pocket_tts", "clamav", "root_helpers"):
                self.assertEqual(by_id[opt_id]["tier"], "optional")
                self.assertEqual(by_id[opt_id]["tierLabel"], "İsteğe bağlı")

            # Polkit items must NEVER be auto-installable via wizard
            for pk_id in ("keys", "sandbox", "portal", "clamav", "root_helpers"):
                self.assertTrue(by_id[pk_id]["requiresPolkit"])
                self.assertFalse(by_id[pk_id]["installable"])

            # Attempting installComponentById on a Polkit component must be refused cleanly
            w = SetupWizardBridge(Preferences(pdir), fresh_profile=True, isolated_profile=True, models_dir=pdir / "models")
            w.refresh()
            w.installComponentById("clamav")
            self.assertFalse(w.installBusy)
            self.assertIn("Polkit", w.lastError)

    def test_desktop_entry_install_and_manual_rollback_in_isolated_profile(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-wiz-inst-") as td:
            pdir = Path(td)
            w = SetupWizardBridge(Preferences(pdir), fresh_profile=True, isolated_profile=True, models_dir=pdir / "models")
            w.refresh()

            desktop_file = pdir / "xdg-data" / "applications" / "yaver-linux.desktop"
            icon_file = pdir / "xdg-data" / "icons/hicolor/512x512/apps" / "yaver-linux.png"
            self.assertFalse(desktop_file.exists())

            w.installComponentById("desktop_entry")
            self.assertTrue(_wait_until(lambda: not w.installBusy, timeout=10.0))
            self.assertEqual(w.lastError, "")
            self.assertTrue(desktop_file.is_file(), "Isolated .desktop launcher should be installed")
            self.assertTrue(icon_file.is_file(), "Isolated icon should be installed")

            w.refresh()
            row = next(c for c in w.checks if c["id"] == "desktop_entry")
            self.assertTrue(row["ok"])
            self.assertTrue(row["rollbackAvailable"])

            # Roll back cleanly
            w.rollbackComponent("desktop_entry")
            self.assertFalse(desktop_file.exists(), "Rollback must remove newly created .desktop file")
            self.assertFalse(icon_file.exists(), "Rollback must remove newly created icon file")
            self.assertEqual(w.lastError, "")
            self.assertIn("Geri alma tamamlandı", w.lastNotice)
            actions = [h["action"] for h in w.installHistory]
            self.assertIn("install", actions)
            self.assertIn("rollback", actions)

    def test_piper_checksum_failure_rolls_back_and_restores_previous_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-wiz-rb-") as td:
            pdir = Path(td)
            mdir = pdir / "models"
            mdir.mkdir()
            existing = mdir / "tr_TR-dfki-medium.onnx"
            existing.write_bytes(b"original-placeholder-bytes")

            w = SetupWizardBridge(Preferences(pdir), fresh_profile=True, isolated_profile=True, models_dir=mdir)
            w.refresh()

            class _FakeResp:
                headers = {"Content-Length": "12"}
                def __init__(self):
                    self._sent = False
                def read(self, _n=-1):
                    if self._sent:
                        return b""
                    self._sent = True
                    return b"corrupt-data"
                def __enter__(self):
                    return self
                def __exit__(self, *a):
                    return False

            with mock.patch("yaver_linux.setup_wizard.urllib.request.urlopen", return_value=_FakeResp()):
                w.installComponentById("piper_model")
                self.assertTrue(_wait_until(lambda: not w.installBusy, timeout=5.0))

            self.assertIn("SHA-256", w.lastError)
            self.assertTrue(existing.is_file())
            self.assertEqual(existing.read_bytes(), b"original-placeholder-bytes", "Original file must be restored byte-for-byte")
            self.assertFalse((mdir / "tr_TR-dfki-medium.onnx.part").exists(), ".part temp file must be removed")

    def test_crash_recovery_rolls_back_interrupted_transaction_on_restart(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-wiz-crash-") as td:
            pdir = Path(td)
            mdir = pdir / "models"
            mdir.mkdir()
            stale_tmp = mdir / "tr_TR-dfki-medium.onnx.part"
            stale_tmp.write_bytes(b"partial-download")
            target = mdir / "tr_TR-dfki-medium.onnx"
            target.write_bytes(b"corrupted-mid-write")

            backup_dir = pdir / ".wizard-rollback" / "piper_model-1"
            backup_dir.mkdir(parents=True)
            backup_file = backup_dir / "0-tr_TR-dfki-medium.onnx"
            backup_file.write_bytes(b"healthy-previous-model")

            store = WizardStateStore(pdir)
            state = store.load()
            state["status"] = "in_progress"
            state["currentStep"] = 1
            state["activeTransaction"] = {
                "componentId": "piper_model",
                "startedAt": "2026-12-08T14:00:00+03:00",
                "backupDir": str(backup_dir),
                "backups": {str(target): str(backup_file)},
                "createdPaths": [],
                "tempPaths": [str(stale_tmp)],
            }
            store.save(state)

            # New process starts on the same profile -> automatic crash recovery & resume!
            with mock.patch.dict(os.environ, {"YAVER_SKIP_SETUP_WIZARD": ""}):
                w = SetupWizardBridge(Preferences(pdir), fresh_profile=False, isolated_profile=True, models_dir=mdir)
            self.assertTrue(w.needed)
            self.assertTrue(w.resumed)
            self.assertEqual(w.currentStep, 1)
            self.assertFalse(stale_tmp.exists(), "Stale .part file must be deleted on crash recovery")
            self.assertEqual(target.read_bytes(), b"healthy-previous-model", "Backup must be restored on crash recovery")
            self.assertIn("geri alındı", w.lastNotice)
            self.assertIsNone(store.load()["activeTransaction"])

    def test_resume_from_saved_step_across_restarts_and_0600_state_permissions(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-wiz-resume-") as td:
            pdir = Path(td)
            with mock.patch.dict(os.environ, {"YAVER_SKIP_SETUP_WIZARD": ""}):
                w1 = SetupWizardBridge(Preferences(pdir), fresh_profile=True, isolated_profile=True)
                self.assertTrue(w1.needed)
                self.assertEqual(w1.currentStep, 0)
                w1.setStep(1)
                w1.setStep(2)
                w1.setStep(3)
                w1.pauseForLater()

                state_file = pdir / "setup-wizard-state.json"
                self.assertTrue(state_file.is_file())
                mode = stat.S_IMODE(state_file.stat().st_mode)
                self.assertEqual(mode & 0o077, 0, f"State file must be 0600, got {oct(mode)}")

                # Simulate second Yaver launch on same profile (preferences.json may now exist too)
                Preferences(pdir).set(theme="obsidian")
                w2 = SetupWizardBridge(Preferences(pdir), fresh_profile=False, isolated_profile=True)
                self.assertTrue(w2.needed)
                self.assertTrue(w2.resumed)
                self.assertEqual(w2.currentStep, 3)
                self.assertEqual(w2.completedSteps, [0, 1, 2])

                # Finish wizard -> third launch must NOT reopen wizard
                w2.finish()
                self.assertFalse(w2.needed)
                w3 = SetupWizardBridge(Preferences(pdir), fresh_profile=False, isolated_profile=True)
                self.assertFalse(w3.needed)
                self.assertFalse(w3.resumed)

    def test_real_operational_verification_and_honest_manual_pending(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-wiz-ver-") as td:
            pdir = Path(td)
            res = run_operational_verification(profile_dir=pdir, values={})
            self.assertTrue(res["ok"], f"Unexpected failure in verification: {res}")
            by_id = {item["id"]: item for item in res["items"]}
            self.assertEqual(by_id["profile_sqlite"]["status"], "pass")
            self.assertEqual(by_id["system_telemetry"]["status"], "pass")
            self.assertEqual(by_id["sandbox_bwrap"]["status"], "pass")
            self.assertEqual(by_id["manual_pending"]["status"], "pending_manual")
            # Temporary probe SQLite DB must be cleaned up
            self.assertFalse((pdir / ".wizard-verify-probe.sqlite3").exists())

    def test_provider_guides_cover_free_and_paid_options_clearly(self) -> None:
        guides = provider_guides()
        ids = {g["id"] for g in guides}
        self.assertEqual(ids, {"codex", "antigravity_acp", "openai_api", "openrouter_free", "search_free_paid"})
        by_id = {g["id"]: g for g in guides}
        self.assertIn("Ücretli", by_id["openai_api"]["costBadge"])
        self.assertIn("Ücretsiz", by_id["search_free_paid"]["costBadge"])
        for g in guides:
            self.assertTrue(g["url"].startswith("https://"))
            self.assertGreaterEqual(len(g["steps"]), 3)

    def test_setup_wizard_all_steps_render_zero_qml_warnings_across_sizes(self) -> None:
        script = f"""
import os, sys, tempfile
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["YAVER_DESKTOP_SIDE_EFFECTS"] = "0"
os.environ["YAVER_SKIP_SETUP_WIZARD"] = ""
from pathlib import Path
from PySide6.QtCore import QObject, QUrl, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

warnings = []
def handler(mode, ctx, msg):
    if any(k in msg for k in ("ReferenceError", "TypeError", "Unable to assign", "Binding loop", "is not a type")):
        warnings.append(msg)
qInstallMessageHandler(handler)

app = QGuiApplication(sys.argv)
tmp = Path(tempfile.mkdtemp(prefix="jarvis-wiz-qml-"))
from yaver_linux.controller import Controller
from yaver_linux.setup_wizard import SetupWizardBridge

ctrl = Controller(tmp, auto_connect=False)
wiz = SetupWizardBridge(ctrl.preferences, fresh_profile=True, isolated_profile=True, parent=ctrl)
wiz.reopen()  # the full wizard, as Settings opens it
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("backend", ctrl)
engine.rootContext().setContextProperty("setupWizard", wiz)
ui_dir = Path({str(Path(__file__).resolve().parents[1] / "src/yaver_linux/ui")!r})
engine.load(QUrl.fromLocalFile(str(ui_dir / "Main.qml")))
assert engine.rootObjects(), f"Main.qml failed: {{warnings}}"
win = engine.rootObjects()[0]
for _ in range(5):
    app.processEvents()
dialog = win.findChild(QObject, "setupWizard")
assert dialog is not None
for _ in range(5):
    app.processEvents()

for w, h in ((1420, 940), (760, 700)):
    win.setWidth(w); win.setHeight(h)
    for step_idx in range(len(wiz.stepTitles)):
        wiz.setStep(step_idx)
        for _ in range(5):
            app.processEvents()

for name in (
    "wizardStepCounter", "wizardHardwareGrid", "wizardInstallProfiles",
    "wizardAdvancedProviders", "wizardAdvancedKeys", "wizardOpenAiKeyInput",
    "wizardTtsEngine", "wizardSttEngineCombo", "wizardInputDeviceCombo",
    "wizardOutputDeviceCombo", "wizardWakeWordSwitch", "wizardDaemonSwitch",
    "wizardScreenSharingSwitch", "wizardRunVerifyBtn",
    "wizardSkip", "wizardPause", "wizardBack", "wizardNext",
):
    assert win.findChild(QObject, name) is not None, f"Missing wizard control: {{name}}"

assert not warnings, f"QML warnings: {{warnings}}"
ctrl.close()
assert len(wiz.stepTitles) == 9
print("WIZARD_QML_ALLSTEPS_OK")
"""
        env = dict(os.environ)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=45, env=env, check=False)
        self.assertEqual(r.returncode, 0, f"STDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
        self.assertIn("WIZARD_QML_ALLSTEPS_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
