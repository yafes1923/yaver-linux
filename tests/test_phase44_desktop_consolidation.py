"""Phase 4.4 Desktop Consolidation, Wayland Safety, and Isolated Virtual KWin Tests."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.desktop_backend import (
    BLOCKED_CUL_TOOLS,
    DesktopBackendAdapter,
    default_computer_use_linux_binary,
    verify_pinned_binary,
)
from yaver_linux.agent.desktop_control import DesktopControlService
from yaver_linux.agent.observation import EnvironmentObservation, UnifiedObserver, compute_window_fingerprint
from yaver_linux.agent.portal_input import WaylandPortalInputController


class Phase44DesktopConsolidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_01_window_ownership_focus_stale_atspi_multimonitor_and_fractional_scale(self):
        w1 = {
            "window_id": "w1", "pid": 1234, "app_id": "org.kde.kate",
            "title": "rapor.md — Kate", "geometry": {"x": 0, "y": 0, "width": 800, "height": 600},
            "output": "DP-1", "scale": 1.0,
        }
        w1_scaled = dict(w1, scale=1.25)
        w1_other_mon = dict(w1, output="HDMI-A-1")
        fp1 = compute_window_fingerprint(w1)
        self.assertNotEqual(fp1, compute_window_fingerprint(w1_scaled))
        self.assertNotEqual(fp1, compute_window_fingerprint(w1_other_mon))

        obs = EnvironmentObservation(
            timestamp_mono=time.monotonic(),
            focused_window=w1,
            window_fingerprint=fp1,
            observation_epoch=1,
            atspi_ref_valid=True,
        )
        self.assertFalse(obs.is_stale_compared_to(w1, current_epoch=1))
        self.assertTrue(obs.is_stale_compared_to(w1_scaled, current_epoch=1))
        self.assertTrue(obs.is_stale_compared_to(w1_other_mon, current_epoch=1))
        obs.invalidate("focus_changed")
        self.assertFalse(obs.atspi_ref_valid)
        self.assertTrue(obs.is_stale_compared_to(w1, current_epoch=1))

    def test_02_unsaved_document_protection_and_unexpected_dialogs(self):
        for unsaved in ("*notlar.txt — Kate", "rapor.md [modified]", "belge.txt (değiştirildi)", "Unsaved Document - KWrite"):
            self.assertTrue(DesktopControlService._title_suggests_unsaved(unsaved), unsaved)
        self.assertFalse(DesktopControlService._title_suggests_unsaved("rapor.md — Kate"))

        # Unexpected auth/password/banking dialogs MUST be blocked by _guard_input_target
        adapter = DesktopBackendAdapter(enable_mcp=False)
        for blocked_app in ("polkit-kde-authentication-agent-1", "keepassxc", "kwalletmanager5"):
            err = adapter._guard_input_target(app_id=blocked_app, check_focused=False, check_game=False)
            self.assertIsNotNone(err, blocked_app)

        # Focused unexpected dialog blocks input even if target app_id looks benign
        with patch.object(adapter, "focused_window", return_value={"ok": True, "window": {"app_id": "polkit-kde", "title": "Kimlik Doğrulama"}}):
            err_focus = adapter._guard_input_target(app_id="org.kde.kate", check_focused=True, check_game=False)
            self.assertIsNotNone(err_focus)

    def test_03_turkish_unicode_input_allowed_and_portal_revocation_fails_closed(self):
        class _FakePortal:
            active = False
        adapter = DesktopBackendAdapter(enable_mcp=False, portal_input=_FakePortal())

        # Portal inactive -> physical input fails closed
        err_portal = adapter._guard_input_target(app_id="org.kde.kate", text="Çalışma özetini güncelledim: ğüşıöçĞÜŞİÖÇ", check_focused=False, check_game=False, require_portal_input_active=True)
        self.assertIsNotNone(err_portal)
        self.assertIn("Portal", err_portal)

        # Portal active -> Turkish Unicode text passes cleanly, password/secret text blocked
        _FakePortal.active = True
        err_tr = adapter._guard_input_target(app_id="org.kde.kate", text="Çalışma özetini güncelledim: ğüşıöçĞÜŞİÖÇ", check_focused=False, check_game=False, require_portal_input_active=True)
        self.assertIsNone(err_tr)

        err_pw = adapter._guard_input_target(app_id="org.kde.kate", text="sudo password", check_focused=False, check_game=False, require_portal_input_active=True)
        self.assertIsNotNone(err_pw)

        # Portal owner loss revokes authorization cleanly
        pctrl = WaylandPortalInputController()
        pctrl._active = True
        pctrl._session_handle = "/org/freedesktop/portal/desktop/session/test"
        pctrl.on_portal_owner_changed("org.freedesktop.portal.Desktop", ":1.99", "")
        self.assertFalse(pctrl.active)

    def test_04_pinned_computer_use_linux_and_isolated_virtual_kwin_session(self):
        cul_bin = default_computer_use_linux_binary()
        if cul_bin.is_file():
            ok, note = verify_pinned_binary(cul_bin)
            self.assertTrue(ok, note)
        self.assertIn("run_shell", BLOCKED_CUL_TOOLS)

        # Real isolated virtual Wayland session with strict D-Bus + XDG isolation
        # (NEVER connects to owner's live DBUS_SESSION_BUS_ADDRESS, kglobalaccel, or XDG_CONFIG_HOME!)
        if shutil.which("kwin_wayland") and shutil.which("dbus-run-session"):
            import tempfile
            with tempfile.TemporaryDirectory(prefix="jarvis-virt-kwin-") as td:
                rt_dir = Path(td) / "run"
                cfg_dir = Path(td) / "config"
                data_dir = Path(td) / "data"
                cache_dir = Path(td) / "cache"
                for d in (rt_dir, cfg_dir, data_dir, cache_dir):
                    d.mkdir(mode=0o700, parents=True, exist_ok=True)
                sock = f"jarvis-test-virt-{os.getpid()}"
                env = dict(os.environ)
                for drop in ("WAYLAND_DISPLAY", "DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "SESSION_MANAGER"):
                    env.pop(drop, None)
                env["XDG_RUNTIME_DIR"] = str(rt_dir)
                env["XDG_CONFIG_HOME"] = str(cfg_dir)
                env["XDG_DATA_HOME"] = str(data_dir)
                env["XDG_CACHE_HOME"] = str(cache_dir)
                cp = subprocess.run(
                    [
                        "dbus-run-session",
                        "--",
                        "kwin_wayland",
                        "--virtual",
                        "--no-lockscreen",
                        "--no-global-shortcuts",
                        "--no-kactivities",
                        "--width",
                        "1024",
                        "--height",
                        "640",
                        "--socket",
                        sock,
                        "--exit-with-session",
                        "/usr/bin/true",
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=12,
                )
                self.assertEqual(cp.returncode, 0, cp.stderr[:300])


if __name__ == "__main__":
    unittest.main()
