from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from yaver_linux import component_updates as updates
from yaver_linux.computer_use import DesktopInputLease, active_binary, qt_editable_matches
from yaver_linux.computer_use_mcp import checked_tool


class ComponentUpdateTests(unittest.TestCase):
    def setUp(self):
        context = tempfile.TemporaryDirectory()
        self.addCleanup(context.cleanup)
        self.profile = Path(context.name)
        self.install = self.profile / "managed-components"
        self.install.mkdir()
        runtime = self.profile / "run"
        runtime.mkdir(mode=0o700)
        env = patch.dict(os.environ, XDG_RUNTIME_DIR=str(runtime))
        env.start()
        self.addCleanup(env.stop)
        self.old, self.new = "v0.7.67", "v0.7.68"
        digests = {}
        for tag, data in ((self.old, b"harmless test v1"), (self.new, b"harmless test v2")):
            path = self.install / tag / "computer-use-linux"
            path.parent.mkdir()
            path.write_bytes(data)
            path.chmod(0o700)
            digests[tag] = sha256(data).hexdigest()
        pin = patch.dict(updates.DIGESTS, digests, clear=True)
        pin.start()
        self.addCleanup(pin.stop)
        updates.write_file(self.install / "current", self.old + "\n")
        self.fail_when_active = False
        self.idle = True
        self.service = updates.ComponentUpdates(self.profile, root=self.install,
                                                tester=self.smoke, idle=lambda: self.idle)
        self.row = {"id": "computer-use", "installed": self.old, "available": self.new,
                    "digest": digests[self.new], "highlights": []}
        self.service.state["rows"] = [self.row]

    def smoke(self, path):
        if self.fail_when_active and self.active() == self.new and path.parent.name == self.new:
            raise RuntimeError("Controlled isolated startup failure")
        return {"ms": 10, "cpu_ms": 1, "pss_mib": 12, "tools": 20}

    def active(self):
        return active_binary(self.install)[0]

    def test_install_and_manual_rollback_preserve_data(self):
        settings = self.profile / "preferences.json"
        settings.write_bytes(b'{"keep": true}')
        self.assertFalse(self.service.policies["automatic"])
        self.service.compare()
        self.assertEqual(self.active(), self.old)
        self.service.install()
        self.assertEqual(self.active(), self.new)
        self.assertEqual(self.service.backup_list()[0]["sha256"], updates.DIGESTS[self.old])
        self.service.restore()
        self.assertEqual(self.active(), self.old)
        self.assertEqual(settings.read_bytes(), b'{"keep": true}')
        parsed = updates.ComponentUpdates(self.profile, root=self.install)
        self.assertEqual([x["outcome"] for x in parsed.state["history"]], ["Geri dönüldü", "Güncellendi"])

    def test_failed_post_activation_restores_verified_version(self):
        self.fail_when_active = True
        with self.assertRaisesRegex(ValueError, "Önceki sürüm geri yüklendi"):
            self.service.install()
        self.assertEqual(self.active(), self.old)
        self.assertFalse(self.service.journal.exists())
        self.assertIn("eski sürüm geri yüklendi", self.service.state["history"][0]["outcome"])

    def test_bad_provenance_busy_and_sensitive_auto_updates_stop(self):
        self.row["digest"] = "0" * 64
        with self.assertRaises(ValueError):
            self.service.install()
        self.row["digest"] = updates.DIGESTS[self.new]
        self.row["highlights"] = ["Güvenlik düzeltmesi bildiriliyor."]
        with self.assertRaisesRegex(ValueError, "açık kullanıcı onayı"):
            self.service.install(automatic=True)
        self.idle = False
        with self.assertRaises(BlockingIOError):
            self.service.install()
        self.assertEqual(self.active(), self.old)
        self.assertEqual(self.service.backup_list(), [])

    def test_verified_automatic_install_requires_opt_in(self):
        with self.assertRaisesRegex(ValueError, "Otomatik kurulum kapalı"):
            self.service.install(automatic=True)
        self.service.set_policy("automatic", True)
        self.service.install(automatic=True)
        self.assertEqual(self.active(), self.new)

    def test_performance_regression_requires_justified_explicit_acceptance(self):
        self.service.tester = lambda path: {"ms": 100 if path.parent.name == self.old else 180,
                                            "cpu_ms": 3, "pss_mib": 25}
        self.assertIn("Süre 100 → 180", self.service.compare()["regressions"])
        with self.assertRaisesRegex(ValueError, "performans gerilemesi"):
            self.service.install(accept_tradeoff=True)
        self.row["highlights"] = ["Güvenlik düzeltmesi bildiriliyor."]
        with self.assertRaisesRegex(ValueError, "ayrı açık onay"):
            self.service.install()
        self.assertEqual(self.active(), self.old)
        self.service.install(accept_tradeoff=True)
        self.assertEqual(self.active(), self.new)

    def test_paired_regression_detector_tolerates_outlier_and_reports_missing_metric(self):
        old = iter((100, 103, 101))
        new = iter((102, 600, 106))
        report = updates.paired_benchmark(lambda: {"ms": next(old)}, lambda: {"ms": next(new)})
        self.assertEqual(report["regressions"], [])
        self.assertEqual(report["missing_metrics"], ["CPU", "PSS"])

    def test_interrupted_update_reconciles(self):
        updates.write_file(self.install / "current", self.new + "\n")
        updates.write_file(self.service.journal, json.dumps(
            {"old": self.old, "new": self.new, "action": "update", "backup": "fixture"}))
        self.service.reconcile()
        self.assertEqual(self.active(), self.old)
        self.assertFalse(self.service.journal.exists())

    def test_automatic_startup_rollback_checks_previous_binary(self):
        self.service.install()
        self.fail_when_active = True
        self.service.set_policy("rollback", False)
        self.assertIn("kapalı", self.service.verify_installed_update())
        self.assertEqual(self.active(), self.new)
        self.service.set_policy("rollback", True)
        self.assertIn("geri yüklendi", self.service.verify_installed_update())
        self.assertEqual(self.active(), self.old)

    def test_discovery_keeps_offline_information_labeled_stale(self):
        def unavailable(_):
            raise OSError("offline")
        self.service.reader = unavailable
        with patch.object(updates, "CATALOG", updates.CATALOG[:1]):
            row = next(r for r in self.service.check() if r["id"] == "computer-use")
        self.assertEqual(row["available"], self.new)
        self.assertTrue(row["stale"])
        self.assertIn("çevrimdışı", row["status"])

    def test_first_install_selects_only_the_reviewed_build(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            profile, root = Path(tmp) / "p", Path(tmp) / "cu"
            profile.mkdir(mode=0o700)
            service = updates.ComponentUpdates(profile, root=root, reader=lambda *_a, **_k: b"sahte", tester=lambda _p: {})
            self.assertTrue(service.first_install_available())
            with self.assertRaises(ValueError):
                service.install_first()
            self.assertFalse((root / "current").exists())
            (root / "current").write_text("bozuk")
            self.assertFalse(service.first_install_available())
            with self.assertRaises(ValueError):
                service.install_first()

    def test_setup_and_doctor_see_the_selected_build(self):
        from yaver_linux import setup_wizard
        from yaver_linux.computer_use import INSTALL
        if not (INSTALL / "current").is_file():
            self.skipTest("Bu kopyada Computer Use kurulu değil")
        self.assertTrue(setup_wizard._computer_use_ready(INSTALL.parents[1])[0])

    def test_unreviewed_build_is_not_offered(self):
        from yaver_linux.component_update_bridge import computer_use_candidate_ready
        row = {"id": "computer-use", "installed": self.old, "ownership_kind": "jarvis_binary"}
        row.update(self.service._evaluate_row_status(row, "v9.9.9"))
        self.assertIn("incelemede", row["status"])
        self.assertFalse(computer_use_candidate_ready({**row, "digest": "0" * 64}))

    def test_screen_lists_only_components_that_matter(self):
        rows = [{"id": "codex", "ownership_kind": "external_cli"}, {"id": "qt", "ownership_kind": "system_pacman", "status": "Yeni sürüm var"},
                {"id": "whisper-models", "ownership_kind": "bundled"}, {"id": "numpy", "ownership_kind": "jarvis_venv", "compatibility": {"eligible": False}},
                {"id": "av", "ownership_kind": "jarvis_venv", "compatibility": {"eligible": True}},
                {"id": "pocket-tts", "ownership_kind": "not_installed"}]
        self.assertEqual([r["id"] for r in updates.visible_rows(rows)], ["codex", "av"])

    def test_headless_discovery_notifies_once_and_leaves_active_version_unchanged(self):
        self.service.set_policy("automatic", True)
        self.service.state["rows"] = []
        self.service.save()
        seen = []

        def source(url):
            seen.append(url)
            return json.dumps({"tag_name": self.new, "body": "Security fix for a critical crash"}).encode()

        self.service.reader = source
        with (patch.object(updates, "CATALOG", updates.CATALOG[:1]),
              patch("yaver_linux.agent.automation.send_kde_notification") as notify):
            check = lambda: updates.check_daily_components(
                self.profile, root=self.install, service_factory=lambda *args, **kwargs: self.service)
            self.assertEqual(check()["status"], "checked")
            self.assertEqual(check()["status"], "not-due")
            notify.assert_called_once_with("Önemli bileşen güncellemesi", "Computer Use Linux")
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.active(), self.old)
        self.assertEqual(self.service.state["history"], [])

    def test_python_prereleases_require_opt_in(self):
        component = next(c for c in updates.CATALOG if c.id == "python")
        html = (b'<span class="release-number"><a href="/downloads/release/python-3160a1/">Python 3.16.0a1</a></span>'
                b'<span class="release-number"><a href="/downloads/release/python-3152/">Python 3.15.2</a></span>')
        self.assertEqual(updates.release(component, False, lambda url: html)["available"], "3.15.2")
        self.assertEqual(updates.release(component, True, lambda url: html)["available"], "3.16.0a1")

    def test_verified_chromium_revision_is_bound_to_the_compared_candidate(self):
        chromium = {"id": "chromium", "installed": "159.0.8154.6 (1255)", "stale": True}
        playwright = {"id": "playwright", "available": "v1.65.3",
                      "browserComparison": {"new": "1.65.3", "before": {"browser": "159.0.8154.6"},
                                            "after": {"browser": "159.0.8154.6"}}}
        self.service.state["rows"].extend([chromium, playwright])
        self.assertTrue(self.service.note_verified_browser_revision("2026-12-04"))
        self.assertEqual(chromium["available"], chromium["installed"])
        self.assertFalse(chromium["stale"])
        playwright["available"] = "v1.65.4"
        self.assertFalse(self.service.note_verified_browser_revision("2026-12-04"))

    def test_targeted_tool_scope_and_qt_readback(self):
        self.assertTrue(checked_tool("press_key", {"pid": 55, "key": "Home"}))
        self.assertFalse(checked_tool("get_app_state", {"pid": 55}))
        with self.assertRaises(ValueError):
            checked_tool("run_batch", {"steps": [{"tool": "click", "args": {"pid": 55, "delivery": "background"}}]})
        node = {"object_ref": ":1/field", "supports_editable_text": True,
                "text": {"content": "Çığ\u2029İpek"}}
        self.assertTrue(qt_editable_matches(node, ":1/field", "Çığ\nİpek"))
        self.assertFalse(qt_editable_matches(node, ":1/other", "Çığ\nİpek"))
        self.assertFalse(qt_editable_matches(node, ":1/field", "Çığ\nİpek "))
        node["text"]["character_count"] = len("\nÇığ\nİpek\n")
        with patch("yaver_linux.computer_use._read_atspi_text", return_value="\u2029Çığ\u2029İpek\u2029"):
            self.assertTrue(qt_editable_matches(node, ":1/field", "\nÇığ\nİpek\n"))
            self.assertFalse(qt_editable_matches(node, ":1/field", "Çığ\nİpek\n\n"))


if __name__ == "__main__":
    unittest.main()
