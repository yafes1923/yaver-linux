# SPDX-License-Identifier: GPL-3.0-or-later
"""Odaklı birim testleri (2026-12-21):
- Bölüm 2: Muhafız kapalı uygulama bildirim aktivasyonu (sıkı rota doğrulaması, QLocalSocket JSON
  paket güvenliği, tekil örnek garantisi, kapalıyken güvenli başlatma, HeadlessDbusNotificationRouter,
  guardian_daemon birim uyumluluğu).
- Bölüm 8: Temiz kurulum hazırlığı somut eksikleri (kur.sh, kaldir.sh, pyproject.toml,
  setup_wizard.py, SetupWizard.qml).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import types
import unittest
from unittest.mock import MagicMock, patch

from yaver_linux import desktop_notifications as dn
from yaver_linux.agent import guardian_daemon
from yaver_linux.desktop_startup import profile_id
from yaver_linux.setup_wizard import component_catalog

REPO_ROOT = Path(__file__).resolve().parents[1]


class ActivationRouteValidationTests(unittest.TestCase):
    def test_allowed_pages_and_safe_detail_ids_pass(self) -> None:
        expected_pages = {
            "overview", "yaver", "health", "security", "automation",
            "learning", "software", "hardware", "logs", "settings", "knowledge",
        }
        self.assertEqual(dn.ALLOWED_ACTIVATION_PAGES, expected_pages)
        for page in expected_pages:
            self.assertEqual(dn.validate_activation_route(page), (page, ""))
            self.assertEqual(
                dn.validate_activation_route(page, "python:quasarjson_1.2-rc/item"),
                (page, "python:quasarjson_1.2-rc/item"),
            )
        exact_160 = "a" * 160
        self.assertEqual(dn.validate_activation_route("security", exact_160), ("security", exact_160))

    def test_rejects_unknown_pages_and_malicious_detail_ids(self) -> None:
        for bad_page in ("", "shell", "exec", "root", "security ", "security\n", "../security", None, 123):
            self.assertIsNone(dn.validate_activation_route(bad_page), f"Page should be rejected: {bad_page!r}")

        malicious_details = [
            "; rm -rf /",
            "$(whoami)",
            "`id`",
            "foo|bar",
            "foo&&bar",
            "foo bar",
            "../etc/passwd",
            "a/../b",
            "..",
            "--profile",
            "-m",
            "item\ninjected",
            "item\r\ninjected",
            "item\x00null",
            "a" * 161,
            "vuln:'quoted'",
            'vuln:"quoted"',
            12345,
            ["security"],
        ]
        for bad_detail in malicious_details:
            self.assertIsNone(
                dn.validate_activation_route("security", bad_detail),
                f"detail_id should be rejected: {bad_detail!r}",
            )

    def test_encode_and_decode_activation_message_boundaries_and_security(self) -> None:
        raw = dn.encode_activation_message("security", "python:quasarjson")
        self.assertLessEqual(len(raw), 512)
        parsed = json.loads(raw.decode("utf-8"))
        self.assertEqual(parsed, {"action": "open_route", "page": "security", "detail_id": "python:quasarjson"})
        self.assertEqual(dn.decode_activation_message(raw), ("security", "python:quasarjson"))

        with self.assertRaises(ValueError):
            dn.encode_activation_message("invalid_page", "x")
        with self.assertRaises(ValueError):
            dn.encode_activation_message("security", "; id")

        invalid_packets = [
            b"",
            b"   ",
            b"\xff\xfe",
            b"not-json",
            b'["open_route","security",""]',
            b'{"action":"run_command","page":"security","detail_id":"id"}',
            b'{"action":"open_route","page":"shell","detail_id":""}',
            b'{"action":"open_route","page":"security","detail_id":"../etc/shadow"}',
            b'{"action":"open_route","page":"security","detail_id":"","cmd":"rm -rf /"}',
            b'{"action":"open_route","page":"security","detail_id":"' + (b"a" * 600) + b'"}',
        ]
        for pkt in invalid_packets:
            self.assertIsNone(dn.decode_activation_message(pkt), f"Packet must be rejected: {pkt[:80]!r}")


class ActivateOrLaunchRouteTests(unittest.TestCase):
    def test_rejected_route_never_touches_socket_or_spawns_process(self) -> None:
        popen_mock = MagicMock()
        res = dn.activate_or_launch_yaver_route("security", "; uname -a", popen_factory=popen_mock)
        self.assertEqual(res, "rejected")
        popen_mock.assert_not_called()

    def test_existing_socket_receives_route_and_never_launches_second_instance(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "rt"
            rt.mkdir()
            sock_dir = Path(td) / "tmp"
            sock_dir.mkdir()
            sock_name = f"yaver-{os.getuid()}-{profile_id(rt)}"
            sock_path = sock_dir / sock_name

            received: list[bytes] = []
            ready = threading.Event()

            def _serve() -> None:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
                    srv.bind(str(sock_path))
                    srv.listen(1)
                    srv.settimeout(3.0)
                    ready.set()
                    conn, _ = srv.accept()
                    with conn:
                        conn.settimeout(1.0)
                        received.append(conn.recv(512))

            t = threading.Thread(target=_serve, daemon=True)
            t.start()
            self.assertTrue(ready.wait(timeout=2.0))

            popen_mock = MagicMock()
            with patch.object(dn, "_activation_socket_candidates", return_value=[sock_path]):
                status = dn.activate_or_launch_yaver_route(
                    "security",
                    "python:quasarjson",
                    runtime_dir=rt,
                    popen_factory=popen_mock,
                )
            t.join(timeout=2.0)

            self.assertEqual(status, "activated_existing")
            popen_mock.assert_not_called()
            self.assertEqual(len(received), 1)
            self.assertEqual(dn.decode_activation_message(received[0]), ("security", "python:quasarjson"))

    def test_closed_app_launches_new_instance_with_safe_argv_and_no_shell(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "rt"
            rt.mkdir()
            missing_sock = Path(td) / "nonexistent.sock"
            captured: dict[str, object] = {}

            def fake_popen(cmd, **kwargs):
                captured["cmd"] = list(cmd)
                captured["kwargs"] = dict(kwargs)
                return MagicMock()

            with patch.object(dn, "_activation_socket_candidates", return_value=[missing_sock]):
                status = dn.activate_or_launch_yaver_route(
                    "security",
                    "vuln:libdemo-tls",
                    runtime_dir=rt,
                    profile_dir=rt,
                    popen_factory=fake_popen,
                )

            self.assertEqual(status, "launched_new")
            self.assertEqual(
                captured["cmd"],
                [
                    sys.executable, "-m", "yaver_linux",
                    "--open-page", "security",
                    "--focus-detail", "vuln:libdemo-tls",
                    "--profile", str(rt.resolve()),
                ],
            )
            kwargs = captured["kwargs"]
            self.assertTrue(kwargs.get("start_new_session"))
            self.assertFalse(kwargs.get("shell"))

    def test_qt_qlocalserver_interop_with_activate_or_launch(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtNetwork import QLocalServer

        app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "qt-rt"
            rt.mkdir()
            sock_name = f"yaver-{os.getuid()}-{profile_id(rt)}"
            server = QLocalServer()
            QLocalServer.removeServer(sock_name)
            self.assertTrue(server.listen(sock_name))
            decoded: list[tuple[str, str] | None] = []

            def on_conn() -> None:
                while server.hasPendingConnections():
                    peer = server.nextPendingConnection()
                    raw = b""
                    if peer.bytesAvailable() > 0 or peer.waitForReadyRead(250):
                        raw = bytes(peer.read(512))
                    peer.deleteLater()
                    decoded.append(dn.decode_activation_message(raw))

            server.newConnection.connect(on_conn)
            popen_mock = MagicMock()
            try:
                status = dn.activate_or_launch_yaver_route(
                    "security",
                    "malware_hash_match:crit1",
                    runtime_dir=rt,
                    popen_factory=popen_mock,
                )
                deadline = time.monotonic() + 2.0
                while not decoded and time.monotonic() < deadline:
                    app.processEvents()
                    time.sleep(0.01)
                self.assertEqual(status, "activated_existing")
                popen_mock.assert_not_called()
                self.assertEqual(decoded, [("security", "malware_hash_match:crit1")])
            finally:
                server.close()
                QLocalServer.removeServer(sock_name)


class HeadlessDbusNotificationRouterTests(unittest.TestCase):
    def test_notify_action_invoked_unknown_nid_rejected_and_closed_cleans_up(self) -> None:
        activated: list[tuple[str, str]] = []
        captured_cmd: list[str] = []
        captured_preexec: list[object] = []

        def fake_run(cmd, **kwargs):
            captured_cmd[:] = list(cmd)
            captured_preexec.append(kwargs.get("preexec_fn"))
            return types.SimpleNamespace(returncode=0, stdout="(uint32 77,)\n", stderr="")

        router = dn.HeadlessDbusNotificationRouter(
            activate_cb=lambda p, d: activated.append((p, d)),
            start_monitor=False,
        )
        try:
            with patch.object(dn, "desktop_side_effects_allowed", return_value=True), \
                 patch.object(dn.shutil, "which", return_value="/usr/bin/gdbus"), \
                 patch.object(dn, "_notification_session", return_value="0" * 32 + "/:1.9"), \
                 patch.object(dn, "notification_id_for", return_value=12), \
                 patch.object(dn, "remember_notification_id") as mock_remember, \
                 patch.object(dn.subprocess, "run", side_effect=fake_run):
                ok = router.send(
                    "Güvenlik düzeltmesi yayımlandı",
                    "quasarjson için 3.13.1 düzeltmesi hazır.",
                    urgency="critical",
                    category="security_alert",
                    route={"page": "security", "detail_id": "python:quasarjson"},
                    replace_key="guardian-sec:python:quasarjson",
                )

            self.assertTrue(ok)
            self.assertEqual(captured_cmd[0], "/usr/bin/gdbus")
            self.assertIn("org.freedesktop.Notifications.Notify", captured_cmd)
            self.assertIn("12", captured_cmd)  # replaces_id
            self.assertIn("['default', 'Güvenlik kartını aç']", captured_cmd)
            hints_joined = " ".join(captured_cmd)
            self.assertIn("'desktop-entry': <'yaver-linux'>", hints_joined)
            self.assertIn("'category': <'security_alert'>", hints_joined)
            self.assertIn("'urgency': <byte 2>", hints_joined)
            self.assertIs(captured_preexec[0], dn._set_parent_death_signal)
            mock_remember.assert_called_once_with(
                "guardian-sec:python:quasarjson", 77, session="0" * 32 + "/:1.9"
            )

            # Unknown/forged nid MUST be rejected
            self.assertFalse(
                router.handle_monitor_line(
                    "/org/freedesktop/Notifications: org.freedesktop.Notifications.ActionInvoked (uint32 9999, 'default')"
                )
            )
            # Non-default action key MUST be rejected
            self.assertFalse(
                router.handle_monitor_line(
                    "/org/freedesktop/Notifications: org.freedesktop.Notifications.ActionInvoked (uint32 77, 'evil')"
                )
            )
            self.assertEqual(activated, [])

            # Registered nid + 'default' action activates cleanly
            self.assertTrue(
                router.handle_monitor_line(
                    "/org/freedesktop/Notifications: org.freedesktop.Notifications.ActionInvoked (uint32 77, 'default')"
                )
            )
            self.assertEqual(activated, [("security", "python:quasarjson")])

            # NotificationClosed cleans up nid -> subsequent ActionInvoked is rejected
            self.assertTrue(
                router.handle_monitor_line(
                    "/org/freedesktop/Notifications: org.freedesktop.Notifications.NotificationClosed (uint32 77, uint32 2)"
                )
            )
            self.assertFalse(
                router.handle_monitor_line(
                    "/org/freedesktop/Notifications: org.freedesktop.Notifications.ActionInvoked (uint32 77, 'default')"
                )
            )
            self.assertEqual(len(activated), 1)
        finally:
            router.close()

    def test_pending_routes_bounded_and_ttl_enforced_and_gdbus_fallback(self) -> None:
        activated: list[tuple[str, str]] = []
        router = dn.HeadlessDbusNotificationRouter(
            activate_cb=lambda p, d: activated.append((p, d)),
            max_pending=3,
            ttl_seconds=10.0,
            start_monitor=False,
        )
        try:
            for nid in (1, 2, 3, 4):
                router._record_pending(nid, "security", f"item-{nid}")
            self.assertEqual(len(router._pending_routes), 3)
            self.assertNotIn(1, router._pending_routes)
            self.assertIn(4, router._pending_routes)

            # Expire nid=4 manually
            router._pending_routes[4] = ("security", "item-4", time.monotonic() - 20.0)
            self.assertFalse(
                router.handle_monitor_line(
                    "/org/freedesktop/Notifications: org.freedesktop.Notifications.ActionInvoked (uint32 4, 'default')"
                )
            )
            self.assertEqual(activated, [])

            # Missing gdbus falls back to notify-send through send_desktop_notification
            dn.register_notification_router(router)
            with patch.object(dn, "desktop_side_effects_allowed", return_value=True), \
                 patch.object(dn.shutil, "which", side_effect=lambda b: None if b == "gdbus" else "/usr/bin/notify-send"), \
                 patch.object(dn.subprocess, "run", return_value=types.SimpleNamespace(returncode=0, stdout="", stderr="")) as mock_run:
                sent = dn.send_desktop_notification(
                    "Güvenlik",
                    "Test bildirimi",
                    category="security_alert",
                    route_page="security",
                )
            self.assertTrue(sent)
            self.assertEqual(mock_run.call_args[0][0][0], "notify-send")
        finally:
            router.close()


class GuardianDaemonAndAppWiringTests(unittest.TestCase):
    def test_daemon_unit_has_graphical_session_after_and_partof_and_accepts_legacy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            unit_text = guardian_daemon.render_daemon_unit(root / "rt", project_root=root)
            self.assertIn("After=graphical-session.target", unit_text)
            self.assertIn("PartOf=graphical-session.target", unit_text)

            unit_path = root / "yaver-muhafiz.service"
            unit_path.write_text(unit_text, encoding="utf-8")
            self.assertTrue(guardian_daemon.is_installed_daemon_unit(unit_path))

            # Pre-existing unit without PartOf= still recognized (no false tamper alert)
            legacy = unit_text.replace("PartOf=graphical-session.target\n", "", 1)
            unit_path.write_text(legacy, encoding="utf-8")
            self.assertTrue(guardian_daemon.is_installed_daemon_unit(unit_path))

            # Tampered unit is still rejected
            unit_path.write_text(unit_text + "ExecStartPost=/tmp/evil\n", encoding="utf-8")
            self.assertFalse(guardian_daemon.is_installed_daemon_unit(unit_path))

    def test_run_guardian_daemon_does_not_spawn_gdbus_monitor_in_test_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "rt"
            spawned_cmds: list[list[str]] = []
            real_popen = subprocess.Popen

            def _spy_popen(cmd, *args, **kwargs):
                spawned_cmds.append(list(cmd) if isinstance(cmd, (list, tuple)) else [str(cmd)])
                return real_popen(cmd, *args, **kwargs)

            with patch.object(dn, "desktop_side_effects_allowed", return_value=False), \
                 patch.object(dn.subprocess, "Popen", side_effect=_spy_popen):
                rc = guardian_daemon.run_guardian_daemon(rt, max_seconds=0.05)
            self.assertEqual(rc, 0)
            self.assertFalse(
                any("gdbus" in " ".join(c) and "monitor" in c for c in spawned_cmds),
                f"gdbus monitor must not spawn in test mode: {spawned_cmds}",
            )
            self.assertIsNone(dn._ACTIVE_ROUTER)

    def test_app_py_wires_open_page_and_focus_detail_safely(self) -> None:
        app_src = (REPO_ROOT / "src/yaver_linux/app.py").read_text(encoding="utf-8")
        self.assertIn("--open-page", app_src)
        self.assertIn("--focus-detail", app_src)
        self.assertIn("validate_activation_route", app_src)
        self.assertIn("encode_activation_message", app_src)
        self.assertIn("decode_activation_message", app_src)
        self.assertIn("openNotificationRoute", app_src)


class CleanInstallReadinessTests(unittest.TestCase):
    def test_kur_sh_and_kaldir_sh_pass_bash_syntax_and_fix_concrete_gaps(self) -> None:
        for script_name in ("kur.sh", "kaldir.sh"):
            r = subprocess.run(
                ["bash", "-n", str(REPO_ROOT / script_name)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r.returncode, 0, f"bash -n {script_name} failed: {r.stderr}")

        kur_text = (REPO_ROOT / "kur.sh").read_text(encoding="utf-8")
        self.assertNotIn("install_systemd_timer", kur_text)
        self.assertIn("AutomationService", kur_text)
        self.assertIn("set_systemd_timer_enabled(True)", kur_text)
        self.assertNotIn("packaging/polkit", kur_text)
        self.assertIn("packaging/", kur_text)
        self.assertIn("yaver_linux.video_player_host", kur_text)
        self.assertIn("yaver_linux.video_player_worker", kur_text)

        kaldir_text = (REPO_ROOT / "kaldir.sh").read_text(encoding="utf-8")
        self.assertIn('autostart"/yaver-linux-*.desktop', kaldir_text)
        self.assertIn("$ROOT/.runtime", kaldir_text)
        self.assertIn("Kişisel veriler korundu ($YAVER_DATA_DIR ve $ROOT/.runtime).", kaldir_text)

    def test_pyproject_voice_extra_includes_onnxruntime(self) -> None:
        data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        voice_deps = data["project"]["optional-dependencies"]["voice"]
        self.assertTrue(
            any(dep.startswith("onnxruntime>=1.19") for dep in voice_deps),
            f"onnxruntime>=1.19 missing from voice extras: {voice_deps}",
        )

    def test_setup_wizard_has_no_jarvis_or_install_sh_commands_and_qml_no_double_kde(self) -> None:
        wiz_src = (REPO_ROOT / "src/yaver_linux/setup_wizard.py").read_text(encoding="utf-8")
        self.assertNotIn("./jarvis", wiz_src)
        self.assertNotIn("./install.sh", wiz_src)
        self.assertIn("./yaver --update-guardian-feeds", wiz_src)
        self.assertIn("./kur.sh --extras voice", wiz_src)

        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            cat = component_catalog({}, profile_dir=pdir, models_dir=pdir / "models", isolated_profile=True)
            by_id = {c["id"]: c for c in cat}
            self.assertEqual(by_id["guardian_feeds"]["manualCommand"], "./yaver --update-guardian-feeds")
            self.assertEqual(by_id["voice"]["manualCommand"], "./kur.sh --extras voice")
            self.assertEqual(by_id["pocket_tts"]["manualCommand"], "./kur.sh --with-pocket")
            for item in cat:
                cmd = str(item.get("manualCommand") or "")
                self.assertNotIn("./jarvis", cmd)
                self.assertNotIn("./install.sh", cmd)

        qml_src = (REPO_ROOT / "src/yaver_linux/ui/SetupWizard.qml").read_text(encoding="utf-8")
        self.assertNotIn("KDE KDE", qml_src)
        self.assertIn("KDE ekran izniyle ekran paylaşımını kullanmaya izin ver", qml_src)


if __name__ == "__main__":
    unittest.main()
