"""Focused tests for Guardian Overview centralization, realtime AV worker isolation, and unified bulk security update."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from yaver_linux.agent.guardian import GuardianService
from yaver_linux.agent.guardian_feeds import GuardianFeedManager


class GuardianOverviewRedesignTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis-g-overview-")
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_realtime_av_toggle_stops_worker_independently_and_persists(self) -> None:
        actions_dir = self.root / "actions"
        actions_dir.mkdir(parents=True)
        # Create synthetic watch targets so test does not depend on host directories
        pw_dir = self.root / "pw_store"
        dl_dir = self.root / "downloads"
        pw_dir.mkdir()
        dl_dir.mkdir()

        g = GuardianService(actions_dir)
        try:
            g.update_config({"enabled": True, "realtime_enabled": True, "antivirus_realtime_enabled": True})
            ok = g.start_realtime(
                force_local=True,
                extra_watches=[
                    {"path": str(pw_dir), "category": "password_store", "tag": "synthetic_test", "label_tr": "Test Kasa"},
                    {"path": str(dl_dir), "category": "downloads", "tag": "synthetic_test", "label_tr": "Test İndirme"},
                ],
            )
            self.assertTrue(ok)
            st_on = g.realtime_status()
            self.assertTrue(st_on["active"])
            self.assertTrue(st_on["antivirus_realtime_enabled"])
            self.assertTrue(st_on["antivirus_worker_alive"])
            self.assertGreater(st_on["antivirus_watched_paths"], 0)
            self.assertGreater(st_on["watched_categories"]["password_store"], 0)

            # Turn OFF realtime antivirus: AV worker & watches must genuinely stop while core watches stay active!
            g.update_config({"antivirus_realtime_enabled": False})
            st_off = g.realtime_status()
            self.assertTrue(st_off["active"], "Core realtime monitor must stay active when AV realtime is turned off")
            self.assertFalse(st_off["antivirus_realtime_enabled"])
            self.assertFalse(st_off["antivirus_worker_alive"], "AV worker thread must stop immediately")
            self.assertEqual(st_off["antivirus_watched_paths"], 0)
            self.assertGreater(st_off["watched_categories"]["password_store"], 0, "Password store monitoring must stay active")
            self.assertGreater(st_off["watched_categories"]["sensitive_system"] + st_off["watched_categories"]["persistence"], 0)

            # Toggle back ON
            g.update_config({"antivirus_realtime_enabled": True})
            st_back = g.realtime_status()
            self.assertTrue(st_back["antivirus_realtime_enabled"])
            self.assertTrue(st_back["antivirus_worker_alive"])
            self.assertGreater(st_back["antivirus_watched_paths"], 0)

            # Turn OFF again and verify SQLite persistence across fresh GuardianService instance
            g.update_config({"antivirus_realtime_enabled": False})
        finally:
            g.close()

        g2 = GuardianService(actions_dir)
        try:
            self.assertFalse(g2.get_config()["antivirus_realtime_enabled"])
            self.assertTrue(g2.get_config()["realtime_enabled"])
        finally:
            g2.close()

    def test_bulk_security_update_progress_sources_no_os_packages(self) -> None:
        fm = GuardianFeedManager(self.root)
        # Provide deterministic mocked fetchers: Arch & CISA succeed, YARA-Forge fails (to verify partial failure reporting!)
        arch_payload = json.dumps([
            {"name": f"AVG-{i}", "packages": ["openssl"], "issues": [f"CVE-2026-{i:04d}"], "status": "Fixed", "severity": "High", "fixed": "3.0.1"}
            for i in range(60)
        ]).encode("utf-8")
        kev_payload = json.dumps({
            "catalogVersion": "2026.12.07",
            "vulnerabilities": [
                {"cveID": f"CVE-2026-{i:04d}", "vendorProject": "Test", "product": "Prod", "vulnerabilityName": "V", "dateAdded": "2026-12-01"}
                for i in range(60)
            ],
        }).encode("utf-8")

        def fake_fetch(url: str, *, headers=None, timeout_s=15.0):
            if "security.archlinux.org" in url:
                return 200, arch_payload, {"etag": '"arch-1"'}
            if "cisa.gov" in url:
                return 200, kev_payload, {"etag": '"kev-1"'}
            if "api.github.com" in url:
                raise RuntimeError("simulated GitHub timeout")
            raise AssertionError(f"Unexpected URL: {url}")

        fm._fetch = fake_fetch  # type: ignore[method-assign]
        fm._get_abuse_ch_key = lambda: ""  # type: ignore[method-assign]
        fm._resolve_freshclam = lambda: ""  # type: ignore[method-assign]

        progress_events: list[dict] = []
        subproc_calls: list[list[str]] = []
        orig_run = subprocess.run

        def spy_run(cmd, *args, **kwargs):
            subproc_calls.append([str(c) for c in cmd] if isinstance(cmd, (list, tuple)) else [str(cmd)])
            return orig_run(cmd, *args, **kwargs)

        trusted_pypi = json.dumps({
            "info": {
                "version": "1.0.0",
                "requires_python": ">=3.10",
                "yanked": False,
                "project_urls": {"Repository": "https://github.com/VirusTotal/yara-x"},
            },
            "urls": [],
        }).encode("utf-8")

        with mock.patch("subprocess.run", side_effect=spy_run), \
             mock.patch("yaver_linux.venv_updater._installed_version_in_env", return_value="1.0.0"):
            res = fm.update_all_security(
                force=True,
                allow_network=True,
                on_progress=progress_events.append,
                engine_kwargs={"pypi_reader": lambda _u: trusted_pypi},
            )

        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "partial")
        self.assertGreaterEqual(len(progress_events), 5)
        self.assertTrue(progress_events[0]["running"])
        self.assertFalse(progress_events[-1]["running"])

        succ_ids = {s["id"] for s in res["succeeded"]}
        fail_ids = {s["id"] for s in res["failed"]}
        skip_ids = {s["id"] for s in res["skipped"]}
        self.assertIn("arch_security", succ_ids)
        self.assertIn("cisa_kev", succ_ids)
        self.assertIn("guardian_engine", succ_ids)
        self.assertIn("yara_forge_core", fail_ids)
        self.assertIn("abuse_ch", skip_ids)

        # Verify clean DD.MM.YYYY HH:MM timestamp format persisted in state
        st = fm.get_state()
        self.assertRegex(st["last_security_update_tr"], r"^\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}$")
        self.assertEqual(st["last_bulk_update"]["status"], "partial")
        self.assertTrue(any(h.get("kind") == "bulk_security_update" for h in st.get("history") or []))

        # Strictly verify ZERO OS package manager commands were executed
        for argv in subproc_calls:
            joined = " ".join(argv).casefold()
            for forbidden in ("pacman", "yay", "paru", "pkexec", "apt", "dnf"):
                self.assertNotIn(forbidden, joined)

    def test_security_overview_qml_structure_sync_and_resize(self) -> None:
        # Verify QML loads with 0 warnings, hero card controls exist, duplicates are gone,
        # Overview switch syncs with Koruma Ayarları switch, and resizing works cleanly.
        script = f"""
import os, sys, tempfile
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["YAVER_DESKTOP_SIDE_EFFECTS"] = "0"
from pathlib import Path
from PySide6.QtCore import QObject, Property, QUrl, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

warnings = []
def handler(mode, ctx, msg):
    if any(k in msg for k in ("ReferenceError", "TypeError", "Error", "Unable to assign", "Binding loop")):
        warnings.append(msg)
qInstallMessageHandler(handler)

app = QGuiApplication(sys.argv)
tmp = Path(tempfile.mkdtemp(prefix="jarvis-qml-g-"))
from yaver_linux.agent.automation import AutomationService
from yaver_linux.agent.guardian import GuardianService
from yaver_linux.automation_bridge import AutomationBridge

auto = AutomationService(tmp / "actions")
guard = GuardianService(tmp / "actions")
bridge = AutomationBridge(auto, guard, mode_getter=lambda: "advice")

class FakeBackend(QObject):
    @Property(QObject, constant=True)
    def automation(self):
        return bridge
    @Property(str, constant=True)
    def themeName(self):
        return "obsidian"
    @Property(bool, constant=True)
    def reducedMotion(self):
        return True

backend = FakeBackend()
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("backend", backend)
ui_dir = Path({str(Path(__file__).resolve().parents[1] / "src/yaver_linux/ui")!r})
engine.addImportPath(str(ui_dir))
qml_wrapper = '''
import QtQuick
import QtQuick.Window
Window {{
    id: win
    width: 1280; height: 860; visible: true
    HealthSecurityPage {{
        id: page
        objectName: "sectionHost"
        anchors.fill: parent
        scope: "security"
    }}
}}
'''
engine.loadData(qml_wrapper.encode("utf-8"), QUrl.fromLocalFile(str(ui_dir / "TestHost.qml")))
assert engine.rootObjects(), f"QML failed to load: {{warnings}}"
win = engine.rootObjects()[0]
for _ in range(10):
    app.processEvents()
# Sections are built when first opened: visit settings and history, then return to the overview.
page = win.findChild(QObject, "sectionHost")
assert win.findChild(QObject, "guardianRollbackFeedsBtn") is None, "Unopened section was built at start"
for tab in (3, 4, 0):
    page.setProperty("tab", tab)
    for _ in range(5): app.processEvents()

# Check required Overview controls exist and duplicated bottom cards do NOT exist
hero = win.findChild(QObject, "securityStatusCard")
ov_sw = win.findChild(QObject, "guardianOverviewAvSwitch")
set_sw = win.findChild(QObject, "guardianAntivirusRealtimeSwitch")
scan_btn = win.findChild(QObject, "guardianScanButton")
upd_btn = win.findChild(QObject, "guardianUpdateAllBtn")
last_upd = win.findChild(QObject, "guardianLastUpdateText")
rollback_btn = win.findChild(QObject, "guardianRollbackFeedsBtn")
hist_upd = win.findChild(QObject, "hsHistoryUpdates")

assert hero is not None, "securityStatusCard missing"
assert ov_sw is not None, "guardianOverviewAvSwitch missing"
assert set_sw is not None, "guardianAntivirusRealtimeSwitch missing"
assert scan_btn is not None, "guardianScanButton missing"
assert upd_btn is not None, "guardianUpdateAllBtn missing"
assert last_upd is not None, "guardianLastUpdateText missing"
assert rollback_btn is not None, "guardianRollbackFeedsBtn missing from settings"
assert hist_upd is not None, "hsHistoryUpdates missing from history"
assert win.findChild(QObject, "guardianScanShortcutCard") is None, "Duplicate scan shortcut card must be removed"
assert win.findChild(QObject, "guardianThreatDbCard") is None, "Duplicate threat DB card must be removed"

# Verify switch bounding box fits cleanly inside card (no clipping) and equal-width hero buttons on desktop width
assert float(ov_sw.property("width")) >= 48.0, f"Switch width too small: {{ov_sw.property('width')}}"
assert abs(float(scan_btn.property("width")) - float(upd_btn.property("width"))) <= 2.0, (
    scan_btn.property("width"), upd_btn.property("width")
)

# Verify Overview switch and Koruma Ayarları switch stay 100% synchronized
assert bool(ov_sw.property("checked")) == bool(set_sw.property("checked"))
bridge.setGuardianAntivirusRealtimeEnabled(True)
for _ in range(5): app.processEvents()
assert bool(ov_sw.property("checked")) is True
assert bool(set_sw.property("checked")) is True
bridge.setGuardianAntivirusRealtimeEnabled(False)
for _ in range(5): app.processEvents()
assert bool(ov_sw.property("checked")) is False
assert bool(set_sw.property("checked")) is False

# Verify responsive window resizing (wide -> medium -> narrow) produces zero warnings
for w, h in ((1400, 920), (880, 720), (540, 680)):
    win.setWidth(w); win.setHeight(h)
    for _ in range(5): app.processEvents()
    assert float(hero.property("width")) > 0
    assert float(scan_btn.property("width")) > 0
    assert float(upd_btn.property("width")) > 0

# Verify no technical file paths on Overview texts
for obj_name in ("securityHeroTitle", "securityHeroSubtitle", "guardianOverviewAvSubtitle", "guardianLastUpdateText"):
    obj = win.findChild(QObject, obj_name)
    txt = str(obj.property("text") or "")
    for bad in ("/usr/lib/", "/etc/yaver-linux/", "/etc/systemd/"):
        assert bad not in txt, f"Technical path leaked on Overview ({{obj_name}}): {{txt}}"

assert not warnings, f"QML runtime warnings: {{warnings}}"
bridge.close()
print("QML_OVERVIEW_OK")
"""
        env = dict(os.environ)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30, env=env, check=False)
        self.assertEqual(r.returncode, 0, f"STDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
        self.assertIn("QML_OVERVIEW_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
