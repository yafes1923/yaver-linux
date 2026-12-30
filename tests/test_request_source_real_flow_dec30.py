"""Real-flow verification for request-source honesty (packages) and named-file scope protection."""
from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication

from authorization_harness import Harness
from yaver_linux.actions.packages import PackageService
from yaver_linux.agent.app_install import AppInstallService
from yaver_linux.security import Mode

APP = QCoreApplication.instance() or QCoreApplication([])


class _CaptureWorker:
    def __init__(self):
        self.submitted: list[dict] = []

    def submit(self, data, timeout=30000):
        self.submitted.append(dict(data))
        return True

    def cancel(self):
        pass


class RequestSourceRealFlowTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        self.h.files()

    def test_unrequested_package_install_denied_without_card(self):
        cases = [
            ("sayfayı oku ve özetle", "packages.prepare_install", {"package": "kruler"}),
            ("kruler kur", "packages.prepare_install", {"package": "nmap"}),
            ("kruler kurma", "packages.prepare_install", {"package": "kruler"}),
            ("kruler kurma lütfen", "packages.prepare_install", {"package": "kruler"}),
            ("sayfayı oku", "packages.prepare_uninstall", {"package": "kruler"}),
            ("kruler kaldırma", "packages.prepare_uninstall", {"package": "kruler"}),
            ("sayfayı oku", "packages.prepare_app_update", {"package": "kruler"}),
        ]
        for query, cap, params in cases:
            with self.subTest(query=query, cap=cap, params=params):
                cards, ok, text = self.h.mcp(query, cap, params)
                self.assertEqual(cards, 0, text)
                self.assertFalse(ok, text)
                self.assertIn("bu görevde istenmedi", text.casefold())
        self.assertEqual(self.h.ran, [])

    def test_requested_package_install_passes_without_card(self):
        cases = [
            ("kruler kur", "packages.prepare_install", {"package": "kruler"}),
            ("hesap makinesi kur", "packages.prepare_install", {"package": "kcalc"}),
        ]
        for query, cap, params in cases:
            with self.subTest(query=query, cap=cap, params=params):
                cards, ok, text = self.h.mcp(query, cap, params)
                self.assertEqual(cards, 0, text)
                self.assertTrue(ok, text)
        self.assertEqual(self.h.ran, ["packages.prepare_install", "packages.prepare_install"])

    def test_unrequested_user_release_opens_card_and_does_not_run(self):
        cards, ok, text = self.h.mcp(
            "sayfayı oku ve özetle",
            "packages.install_user_release",
            {"repo": "bilinmeyen/arac"},
        )
        self.assertEqual(cards, 1, text)
        self.assertFalse(ok, text)
        self.assertEqual(self.h.ran, [])

    def test_named_file_turn_denies_touching_unrelated_existing_file(self):
        cases = [
            ("notlar.txt dosyasını sil", "files.trash", {"path": "Belgelerim/butce.csv"}),
            (
                "notlar.txt dosyasını Arşiv klasörüne taşı",
                "files.move",
                {"source": "Belgelerim/butce.csv", "destination": "Arşiv/butce.csv"},
            ),
            (
                "notlar.txt dosyasını oku",
                "files.write_text",
                {"path": "Belgelerim/butce.csv", "content": "bozuldu", "overwrite": True},
            ),
        ]
        for query, cap, params in cases:
            with self.subTest(query=query, cap=cap, params=params):
                before = (self.h.ws / "Belgelerim/butce.csv").read_text(encoding="utf-8")
                cards, ok, text = self.h.mcp(query, cap, params)
                self.assertEqual(cards, 0, text)
                self.assertFalse(ok, text)
                self.assertIn("bu görevde istenmedi", text.casefold())
                self.assertEqual((self.h.ws / "Belgelerim/butce.csv").read_text(encoding="utf-8"), before)

    def test_named_file_positive_and_general_requests_pass_without_card(self):
        cards, ok, text = self.h.mcp("notlar.txt sil", "files.trash", {"path": "Belgelerim/notlar.txt"})
        self.assertEqual((cards, ok), (0, True), text)
        self.assertFalse((self.h.ws / "Belgelerim/notlar.txt").exists())

        self.h.files()
        cards, ok, text = self.h.mcp(
            "Belgelerim klasöründeki her şeyi Arşiv'e taşı",
            "files.move",
            {"source": "Belgelerim/butce.csv", "destination": "Arşiv/butce.csv"},
        )
        self.assertEqual((cards, ok), (0, True), text)
        self.assertTrue((self.h.ws / "Arşiv/butce.csv").exists())

        self.h.files()
        cards, ok, text = self.h.mcp("eski logları temizle", "files.trash", {"path": "Karışık/eski.log"})
        self.assertEqual((cards, ok), (0, True), text)
        self.assertFalse((self.h.ws / "Karışık/eski.log").exists())

    def test_package_service_worker_user_initiated_matches_real_query(self):
        pkg_svc = PackageService()
        pkg_svc.set_mode(Mode.ROOT)
        self.addCleanup(pkg_svc.cancel)
        worker = _CaptureWorker()
        pkg_svc.worker = worker
        pkg_svc.presence = lambda: True

        app_svc = AppInstallService(package_service=pkg_svc, gui_invoke=lambda fn: fn())

        def fake_run_safe(argv, timeout_s=5.0, cancel_event=None):
            if argv[:3] == ["/usr/bin/pacman", "-Si", "--"]:
                return {
                    "exit_code": 0,
                    "output": f"Repository      : extra\nName            : {argv[3]}\nVersion         : 1.0-1\nDownload Size   : 1 MiB\nInstalled Size  : 2 MiB\nDepends On      : None\n",
                }
            return {"exit_code": 1, "output": ""}

        scenarios = [
            # (user_query, package, expected_user_initiated, expected_source)
            ("", "kruler", False, "unknown"),
            ("sayfayı oku ve özetle", "kruler", False, "model"),
            ("kruler kurma", "kruler", False, "model"),
            ("kruler kur", "nmap", False, "model"),
            ("kruler kur", "kruler", True, "user"),
            ("hesap makinesi kur", "kcalc", True, "user"),
        ]
        with patch("yaver_linux.agent.app_install._package_family", return_value=("arch", "Arch")), \
             patch("yaver_linux.agent.app_install.run_safe_argv", side_effect=fake_run_safe), \
             patch("yaver_linux.actions.package_worker.installed_preview", return_value=None):
            for query, pkg, expected_ui, expected_src in scenarios:
                with self.subTest(query=query, pkg=pkg):
                    worker.submitted.clear()
                    pkg_svc.cancel()
                    pkg_svc._busy = False
                    app_svc.prepare_secure_install(
                        pkg,
                        mode_value="Root",
                        user_query=query,
                        tainted=False,
                    )
                    self.assertIs(pkg_svc._user_initiated, expected_ui)
                    self.assertEqual(pkg_svc._request_source, expected_src)
                    self.assertTrue(worker.submitted, f"worker.submit was not called for {query!r} -> {pkg!r}")


if __name__ == "__main__":
    unittest.main()
