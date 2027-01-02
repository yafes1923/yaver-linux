"""İlk açılış sihirbazı (21 Aralık): 8 adım, sağlayıcı açıklamaları, dürüst bağlantı özeti,
kurulum biçimine göre sonradan kurulum yolu ve mevcut kullanıcıya sihirbaz dayatılmaması."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from yaver_linux.preferences import Preferences
from yaver_linux import setup_wizard as sw
from yaver_linux.setup_wizard import (
    STEP_TITLES,
    SetupWizardBridge,
    WizardStateStore,
    component_catalog,
    connection_summary,
    install_command,
    later_install_hint,
    profile_has_user_history,
    provider_guides,
)

REPO = Path(__file__).resolve().parents[1]
QML = REPO / "src/yaver_linux/ui/SetupWizard.qml"


class StepLayoutTests(unittest.TestCase):
    def test_nine_steps_in_required_order(self) -> None:
        self.assertEqual(
            STEP_TITLES,
            ("Hoş geldiniz", "Uyumluluk", "Sağlayıcı", "Bağlantı", "Arama", "Ses", "Ekran ve kontrol", "Muhafız", "Özet"),
        )
        qml = QML.read_text(encoding="utf-8")
        fallback = re.search(r': \[("Hoş geldiniz".*?)\]', qml).group(1)
        self.assertEqual(tuple(x.strip().strip('"') for x in fallback.split(",")), STEP_TITLES)
        # One scroll view per step in the StackLayout.
        self.assertEqual(len(re.findall(r"^                UiScrollView \{", qml, re.M)), len(STEP_TITLES))

    def test_old_six_step_state_is_remapped_to_new_layout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            (pdir / "setup-wizard-state.json").write_text(json.dumps({
                "version": 2, "status": "in_progress", "currentStep": 3, "completedSteps": [0, 1, 2],
            }), encoding="utf-8")
            state = WizardStateStore(pdir).load()
            self.assertEqual(state["currentStep"], 5)  # eski "Ses" → yeni "Ses"
            self.assertEqual(state["completedSteps"], [0, 1, 2])
            WizardStateStore(pdir).save(state)
            again = WizardStateStore(pdir).load()
            self.assertEqual(again["currentStep"], 5, "remap must not be applied twice")
            self.assertEqual(again["version"], 4)


class ProviderGuideTests(unittest.TestCase):
    def test_methods_and_subscription_vs_api_cost_are_explained(self) -> None:
        by_id = {g["id"]: g for g in provider_guides()}
        codex = by_id["codex"]
        self.assertIn("codex login", " ".join(codex["steps"]) + codex["summary"])
        self.assertIn("Abonelik", codex["costBadge"])
        self.assertIn("ücret alınmaz", codex["summary"])
        self.assertEqual(codex["keyService"], "")
        acp = by_id["antigravity_acp"]
        self.assertIn("agy", acp["summary"])
        self.assertIn("Google", acp["title"])
        self.assertEqual(acp["keyService"], "")
        api = by_id["openai_api"]
        self.assertIn("Ücretli", api["costBadge"])
        self.assertIn("kullanım başına", api["costBadge"])
        self.assertIn("ChatGPT aboneliğinden ayrıdır", api["summary"])
        self.assertIn("Zorunlu değildir", api["summary"])
        orf = by_id["openrouter_free"]
        self.assertEqual((orf["providerId"], orf["apiService"]), ("openai_api", "openrouter_free"))
        self.assertIn("Ücretsiz", orf["costBadge"])
        for g in by_id.values():
            self.assertIsInstance(g["available"], bool)
        qml = QML.read_text(encoding="utf-8")
        self.assertIn("Ücretli API anahtarı zorunlu değildir", qml)
        self.assertIn("yerel model sağlayıcısı henüz desteklenmiyor", qml)

    def test_cli_availability_is_not_presented_as_connection(self) -> None:
        with mock.patch.object(sw.shutil, "which", return_value="/usr/bin/x"):
            cat = {c["id"]: c for c in component_catalog({})}
        self.assertNotIn("Hazır:", cat["chat"]["detail"])
        self.assertIn("gerçek testle", cat["chat"]["detail"])


class ConnectionSummaryTests(unittest.TestCase):
    def test_success_only_after_real_test(self) -> None:
        for prov in ("codex", "antigravity_acp"):
            # Signed-in looking session without a test is NOT success.
            s = connection_summary(prov, "", True, True)
            self.assertFalse(s["verified"])
            self.assertNotIn("doğrulandı", s["title"])
            self.assertTrue(connection_summary(prov, "ok", True, True)["verified"])
            q = connection_summary(prov, "quota_limited", True, True)
            self.assertTrue(q["verified"])
            self.assertEqual(q["tone"], "warning")
            for bad in ("auth_error", "connection_error", "testing"):
                b = connection_summary(prov, bad, True, True)
                self.assertFalse(b["verified"], bad)
        fail = connection_summary("codex", "auth_error", False, False)
        self.assertIn("Ayarlar", fail["detail"])

    def test_api_requires_real_model_list(self) -> None:
        self.assertFalse(connection_summary("openai_api", "", True, False)["verified"])
        self.assertFalse(connection_summary("openai_api", "", False, True)["verified"])
        ok = connection_summary("openai_api", "", True, True, "openrouter_free")
        self.assertTrue(ok["verified"])
        self.assertIn("OpenRouter", ok["provider"])
        # A stale "ok" from a subscription test must not mark the API path verified.
        self.assertFalse(connection_summary("openai_api", "ok", False, False)["verified"])

    def test_no_provider_can_continue_later(self) -> None:
        s = connection_summary("", "", False, False)
        self.assertFalse(s["verified"])
        self.assertIn("daha sonra bağlanabilirsiniz", s["detail"])

    def test_bridge_slot_matches_function(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            w = SetupWizardBridge(Preferences(Path(td)), fresh_profile=False, isolated_profile=True)
            self.assertEqual(w.connectionSummary("codex", "ok", True, True, ""), connection_summary("codex", "ok", True, True))
            self.assertEqual(list(w.stepTitles), list(STEP_TITLES))


class InstallPathTests(unittest.TestCase):
    def test_source_checkout_keeps_kur_sh(self) -> None:
        with mock.patch.dict(os.environ, {"YAVER_HOME": ""}):
            self.assertTrue(sw.is_source_checkout())
            self.assertEqual(install_command("./kur.sh --extras voice"), "./kur.sh --extras voice")
            self.assertIn("./kur.sh --extras voice,browser,ocr", later_install_hint())

    def test_wheel_install_never_shows_kur_sh(self) -> None:
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"YAVER_HOME": td}):
            self.assertFalse(sw.is_source_checkout())
            cmd = install_command("./kur.sh --extras ocr")
            self.assertIn("-m pip install 'yaver-linux[ocr]'", cmd)
            self.assertIn(sys.executable, cmd)
            self.assertEqual(install_command("./yaver --update-guardian-feeds"), "yaver --update-guardian-feeds")
            self.assertEqual(install_command(".venv/bin/python tools/fetch_voice_model.py"), "")
            self.assertEqual(install_command("./kur.sh --with-pocket"), "")
            self.assertEqual(install_command("sudo pacman -S --needed bubblewrap"), "sudo pacman -S --needed bubblewrap")
            hint = later_install_hint()
            self.assertNotIn("kur.sh", hint)
            self.assertIn("Ayarlar", hint)
            pdir = Path(td) / "profile"
            for item in component_catalog({}, profile_dir=pdir, models_dir=pdir / "models", project_root=Path(td), isolated_profile=True):
                self.assertNotIn("kur.sh", item["manualCommand"], item["id"])
                self.assertFalse(item["manualCommand"].startswith(".venv/"), item["id"])

    def test_wheel_pip_extra_installs_package_extra_not_editable_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "home"
            root.mkdir()
            w = SetupWizardBridge(Preferences(Path(td) / "p"), fresh_profile=False, isolated_profile=True, project_root=root)
            proc = mock.Mock(returncode=0)
            proc.poll.return_value = 0
            proc.communicate.return_value = ("", "")
            with mock.patch.object(sw.sys, "prefix", "/venv"), mock.patch.object(sw.sys, "base_prefix", "/usr"), \
                    mock.patch.object(sw.subprocess, "Popen", return_value=proc) as popen:
                ok, _ = w._install_pip_extra("ocr", "ocr", lambda *_: None)
            self.assertTrue(ok)
            cmd = popen.call_args.args[0]
            self.assertIn("yaver-linux[ocr]", cmd)
            self.assertNotIn("-e", cmd)


class ExistingUserTests(unittest.TestCase):
    def _memory_db(self, pdir: Path, with_conversation: bool) -> None:
        pdir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(pdir / "memory.sqlite3")
        conn.execute("CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL, updated TEXT NOT NULL)")
        if with_conversation:
            conn.execute("INSERT INTO conversations VALUES ('c1', 'Eski sohbet', '2026-12-01')")
        conn.commit()
        conn.close()

    def test_existing_conversations_block_auto_open_even_without_preferences(self) -> None:
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"YAVER_SKIP_SETUP_WIZARD": ""}):
            pdir = Path(td)
            self._memory_db(pdir, with_conversation=True)
            self.assertTrue(profile_has_user_history(pdir))
            w = SetupWizardBridge(Preferences(pdir), fresh_profile=True, isolated_profile=True)
            self.assertFalse(w.needed)
            self.assertTrue(Preferences(pdir).values["setupCompleted"])
            w.reopen()  # elle açılabilir
            self.assertTrue(w.needed)

    def test_empty_new_profile_still_gets_wizard(self) -> None:
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"YAVER_SKIP_SETUP_WIZARD": ""}):
            pdir = Path(td)
            self._memory_db(pdir, with_conversation=False)  # Controller creates an empty DB before the bridge
            self.assertFalse(profile_has_user_history(pdir))
            w = SetupWizardBridge(Preferences(pdir), fresh_profile=True, isolated_profile=True)
            self.assertTrue(w.needed)
            self.assertEqual(w.currentStep, 0)

    def test_existing_preferences_profile_is_not_interrupted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            Preferences(pdir).set(theme="obsidian")
            w = SetupWizardBridge(Preferences(pdir), fresh_profile=False, isolated_profile=True)
            self.assertFalse(w.needed)
            self.assertFalse((pdir / "setup-wizard-state.json").exists() and json.loads(
                (pdir / "setup-wizard-state.json").read_text(encoding="utf-8")).get("status") == "in_progress")


class WizardQmlOffscreenTests(unittest.TestCase):
    def test_all_eight_steps_load_without_warnings_and_show_honest_state(self) -> None:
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
    src = (ctx.file or "") if ctx else ""
    if "SetupWizard.qml" in src or "SetupWizard.qml" in msg or any(k in msg for k in ("ReferenceError", "TypeError", "Unable to assign", "Binding loop", "is not a type")):
        warnings.append(msg)
qInstallMessageHandler(handler)

app = QGuiApplication(sys.argv)
tmp = Path(tempfile.mkdtemp(prefix="yaver-wiz21-"))
from yaver_linux.controller import Controller
from yaver_linux.setup_wizard import SetupWizardBridge
ctrl = Controller(tmp, auto_connect=False)
wiz = SetupWizardBridge(ctrl.preferences, fresh_profile=True, isolated_profile=True, parent=ctrl)
wiz.reopen()  # the full wizard, as Settings opens it
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("backend", ctrl)
engine.rootContext().setContextProperty("setupWizard", wiz)
engine.load(QUrl.fromLocalFile({str(REPO / "src/yaver_linux/ui/Main.qml")!r}))
assert engine.rootObjects(), warnings
win = engine.rootObjects()[0]
import time
for _ in range(100):
    app.processEvents()
    dialog = win.findChild(QObject, "setupWizard")
    if dialog is not None and dialog.property("opened"):
        break
    time.sleep(0.02)
assert dialog is not None and dialog.property("opened"), "fresh profile must open the wizard"
for w, h in ((1420, 940), (760, 700)):
    win.setWidth(w); win.setHeight(h)
    for i in range(9):
        wiz.setStep(i)
        for _ in range(5):
            app.processEvents()
        counter = win.findChild(QObject, "wizardStepCounter").property("text")
        assert counter.startswith("Adım " + str(i + 1) + " / 9"), counter
for name in ("wizardWelcomeTitle", "wizardStartSetupBtn", "wizardWelcomeAdvancedBtn",
             "wizardSidebarVersion", "wizardLicenseLink", "wizardReleaseNotesLink",
             "wizardProfile_normal", "wizardProfile_minimal", "wizardAccountRequirementBanner",
             "wizardAddressNameInput", "wizardSaveAddressNameBtn",
             "wizardAdvancedProviders", "wizardAdvancedKeys", "wizardConnectApiBtn",
             "wizardConnectionSummary", "wizardLaterInstallHint", "wizardVoiceLaterHint", "wizardScreenSharingSwitch",
             "wizardRequestPortalBtn", "wizardDaemonSwitch", "wizardFinalSummary", "wizardRunVerifyBtn"):
    assert win.findChild(QObject, name) is not None, name
assert win.findChild(QObject, "wizardWelcomeTitle").property("text") == "Hoş Geldiniz"
assert wiz.installProfile == "normal"
# Address name (Hitap tercihi) saves cleanly via backend.setAddressName and supports blank
addr_input = win.findChild(QObject, "wizardAddressNameInput")
addr_input.setProperty("text", "Enes")
win.findChild(QObject, "wizardSaveAddressNameBtn").clicked.emit()
app.processEvents()
assert ctrl.addressName == "Enes"
addr_input.setProperty("text", "")
win.findChild(QObject, "wizardSaveAddressNameBtn").clicked.emit()
app.processEvents()
assert ctrl.addressName == ""
# Clicking Next from Step 3 without a verified AI account emits clear requirement guidance
wiz.setStep(3)
app.processEvents()
win.findChild(QObject, "wizardNext").clicked.emit()
app.processEvents()
assert wiz.currentStep == 4
assert "en az bir desteklenen yapay zekâ hesabı" in wiz.lastNotice.lower()
wiz.setStep(8)
app.processEvents()
title = win.findChild(QObject, "wizardConnectionSummaryTitle").property("text")
assert "doğrulandı" not in title, title
final = win.findChild(QObject, "wizardFinalConnectionText").property("text")
assert "doğrulanmadı" in final, final
assert win.findChild(QObject, "wizardNext").property("text") == "Yaver'i başlat"
assert not warnings, warnings
ctrl.close()
print("WIZ21_OK")
"""
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO / "src")
        r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60, env=env, check=False)
        self.assertEqual(r.returncode, 0, f"STDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr[-4000:]}")
        self.assertIn("WIZ21_OK", r.stdout)


class WizardR5RedesignTests(unittest.TestCase):
    def test_default_profile_is_normal_and_metadata_is_populated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            w = SetupWizardBridge(Preferences(pdir), fresh_profile=True, isolated_profile=True)
            self.assertEqual(w.installProfile, "normal")
            w.setInstallProfile("minimal")
            self.assertEqual(w.installProfile, "minimal")
            reloaded = SetupWizardBridge(Preferences(pdir), fresh_profile=False, isolated_profile=True)
            self.assertEqual(reloaded.installProfile, "minimal")
            self.assertTrue(w.appVersion)
            self.assertIn("GPL", w.licenseSummary)
            self.assertIn(w.appVersion, w.releaseNotesSummary)

    def test_wizard_qml_has_zero_orbs_and_uses_official_wayland_portal_rules(self) -> None:
        qml = QML.read_text(encoding="utf-8")
        for forbidden in ("StatusOrb", "HolographicFaceView"):
            self.assertNotIn(forbidden, qml)
        self.assertIn("/dev/uinput atlatması kapalıdır", qml)
        for expected in ("Masaüstü Kontrolü", "Güvenlik ve Koruma", "Sistem Sağlığı", "Önerilen Kurulum", "Minimal Kurulum", "Kurulumu Başlat", "Gelişmiş Ayarlar"):
            self.assertIn(expected, qml)
        from yaver_linux.actions import portal, screen_restore
        from yaver_linux.agent import desktop_engine
        self.assertNotIn("/dev/uinput", Path(portal.__file__).read_text(encoding="utf-8"))
        self.assertNotIn("/dev/uinput", Path(sw.__file__).read_text(encoding="utf-8"))
        self.assertIn("RemoteDesktop", portal.QtPortalTransport.REMOTE)
        self.assertIn("ScreenCast", portal.QtPortalTransport.SCREEN)
        self.assertEqual(screen_restore.source_options(4)["persist_mode"], 2)
        self.assertIn("X-KDE-Wayland-Interfaces=org_kde_kwin_fake_input", desktop_engine.render_desktop_permission_entry(Path("/usr/bin/true")))


if __name__ == "__main__":
    unittest.main()
