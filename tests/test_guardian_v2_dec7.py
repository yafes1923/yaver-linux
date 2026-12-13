"""Comprehensive tests for Dec 7 Guardian v2 protection, automatic threat feeds, scoped permissions,
plain-Turkish 4-question alerts, Gemini 429 vs quota separation, test leak prevention, and count consistency."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QGuiApplication

app = QCoreApplication.instance() or QGuiApplication([])

from yaver_linux.agent.guardian import GuardianService, rule_domain
from yaver_linux.agent.guardian_access_client import evaluate_event, is_test_probe_artifact, monitor_status
from yaver_linux.agent.guardian_alerts import (
    build_jarvis_investigation_prompt,
    enrich_issue_for_ui,
    is_generic_interpreter,
)
from yaver_linux.agent.guardian_feeds import (
    EICAR_SHA256,
    EICAR_TEST_STRING,
    GuardianFeedManager,
    validate_feed_url,
    verify_manifest_signature,
    verify_sha256,
)
from yaver_linux.agent.guardian_scanner import (
    RansomwareBurstTracker,
    check_rootkit_and_persistence_indicators,
    run_targeted_file_scan,
    scan_single_file,
)
from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider


class Gemini429VsQuotaTests(unittest.TestCase):
    def setUp(self):
        self.prov = AntigravityAcpProvider()
        self.prov.authenticated = True
        self.prov.requested_model = "gemini-4-hydrogen"

    def test_transient_429_is_rate_limit_not_quota(self):
        msg = self.prov._map_acp_error("session/prompt", {"message": "HTTP 429 Too Many Requests: rate limit exceeded"})
        self.assertEqual(self.prov.failure_category, "model_rate_limit")
        self.assertIn("hız sınırına", msg.lower())
        self.assertEqual(self.prov._model_quota_limits, {})

    def test_real_quota_exhaustion_remains_model_quota(self):
        msg = self.prov._map_acp_error("session/prompt", {"message": "429 RESOURCE_EXHAUSTED: quota exceeded, resets in 45m"})
        self.assertEqual(self.prov.failure_category, "model_quota")
        self.assertIn("kullanım sınırına", msg.lower())
        self.assertIn("gemini-4-hydrogen", self.prov._model_quota_limits)

    def test_429_does_not_trigger_auto_fallback_in_controller(self):
        from yaver_linux.controller import Controller
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
            try:
                ctrl.preferences.set(chatProvider="antigravity_acp", autoFallbackEnabled=True)
                ctrl._chat_provider = "antigravity_acp"
                ctrl._messages = [{"role": "user", "text": "selam"}, {"role": "assistant", "text": ""}]
                ctrl._assistant_index = 1
                ctrl._busy = True
                ctrl._turn_id = ctrl._turn_requested_provider = "t1"
                ctrl.provider.failure_category = "model_rate_limit"
                with mock.patch.object(type(ctrl), "_try_auto_fallback", return_value=True) as fb:
                    ctrl._provider_error("Google AI Pro (Gemini ACP) geçici istek hız sınırına ulaştı.")
                fb.assert_not_called()
            finally:
                ctrl.close()


class GuardianScannerAndRansomwareTests(unittest.TestCase):
    def test_eicar_detected_as_confirmed_and_benign_is_clean(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            eicar = root / "eicar.com.txt"
            eicar.write_text(EICAR_TEST_STRING, encoding="ascii")
            benign = root / "notes.txt"
            benign.write_text("Normal Türkçe metin belgesi.", encoding="utf-8")

            hit = scan_single_file(eicar, context="downloads")
            self.assertIsNotNone(hit)
            self.assertEqual(hit["rule_id"], "malware_eicar_test")
            self.assertEqual(hit["finding_class"], "confirmed")
            self.assertEqual(rule_domain(hit["rule_id"]), "security")
            self.assertIsNone(scan_single_file(benign, context="downloads"))

    def test_disguised_elf_and_double_extension_are_suspected_not_confirmed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake_pdf = root / "fatura.pdf"
            fake_pdf.write_bytes(b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 64)
            hit = scan_single_file(fake_pdf, context="downloads")
            self.assertIsNotNone(hit)
            self.assertEqual(hit["rule_id"], "malware_disguised_executable")
            self.assertEqual(hit["finding_class"], "suspected")

            dbl = root / "belge.pdf.sh"
            dbl.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
            hit2 = scan_single_file(dbl, context="downloads")
            self.assertIsNotNone(hit2)
            self.assertEqual(hit2["rule_id"], "malware_double_extension")
            self.assertEqual(hit2["finding_class"], "suspected")

    def test_custom_scan_and_quarantine_and_safe_restore(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            svc = GuardianService(root / "actions")
            try:
                scan_dir = root / "target"
                scan_dir.mkdir()
                eicar = scan_dir / "eicar-test.txt"
                eicar.write_text(EICAR_TEST_STRING, encoding="ascii")
                res = svc.run_malware_scan("custom", custom_paths=[scan_dir])
                self.assertTrue(res["ok"])
                self.assertEqual(res["confirmed_count"], 1)

                active = svc.list_issues("active")
                self.assertEqual(len(active), 1)
                key = active[0]["key"]
                self.assertTrue(active[0]["can_quarantine"])
                self.assertFalse(active[0]["can_allow_always"])

                q_res = svc.quarantine_issue_file(key)
                self.assertTrue(q_res["ok"])
                self.assertFalse(eicar.exists())
                q_items = svc.list_quarantine_items()
                self.assertEqual(len(q_items), 1)
                self.assertEqual(q_items[0]["status"], "quarantined")
                self.assertEqual(svc.list_issues("active"), [])

                r_res = svc.restore_quarantine_item(q_items[0]["id"])
                self.assertTrue(r_res["ok"])
                self.assertTrue(eicar.exists())
                self.assertEqual(eicar.read_text(encoding="ascii"), EICAR_TEST_STRING)
            finally:
                svc.close()

    def test_ransomware_burst_tracker_detects_mass_locked_extensions(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tracker = RansomwareBurstTracker(window_s=10.0, burst_threshold=15)
            hit = None
            for i in range(6):
                f = root / f"doc_{i}.locked"
                f.write_bytes(os.urandom(600))
                hit = tracker.record_write(f, now=100.0 + i * 0.2)
                if hit:
                    break
            self.assertIsNotNone(hit)
            self.assertEqual(hit["rule_id"], "realtime_ransomware_behavior")
            self.assertEqual(hit["finding_class"], "suspected")

    def test_rootkit_indicator_check_states_honest_scope(self):
        with tempfile.TemporaryDirectory() as td:
            res = check_rootkit_and_persistence_indicators(home=Path(td))
            self.assertIn("scope_note_tr", res)
            self.assertIn("çekirdek", res["scope_note_tr"].lower())


class GuardianFeedUpdatesTests(unittest.TestCase):
    def _valid_kev(self) -> bytes:
        vulns = [
            {
                "cveID": f"CVE-2026-{1000 + i}",
                "vendorProject": "TestVendor",
                "product": "TestProduct",
                "vulnerabilityName": f"Test Vuln {i}",
                "dateAdded": "2026-12-01",
                "knownRansomwareCampaignUse": "Unknown",
            }
            for i in range(60)
        ]
        return json.dumps({"catalogVersion": "2026.12.04", "dateReleased": "2026-12-04", "vulnerabilities": vulns}).encode()

    def _valid_arch(self) -> bytes:
        rows = [
            {"name": f"AVG-{i}", "packages": ["openssl"], "status": "Fixed", "severity": "High", "fixed": "9.9.9-1", "issues": ["CVE-2026-1001"]}
            for i in range(60)
        ]
        return json.dumps(rows).encode()

    def test_url_allowlist_and_signature_verification(self):
        validate_feed_url("https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json")
        with self.assertRaises(ValueError):
            validate_feed_url("http://www.cisa.gov/insecure.json")
        with self.assertRaises(ValueError):
            validate_feed_url("https://evil.example.com/rules.json")
        key = b"test-secret-key"
        payload = b"guardian-manifest-v1"
        sig = hmac.new(key, payload, hashlib.sha256).hexdigest()
        self.assertTrue(verify_manifest_signature(payload, sig, hmac_key=key))
        self.assertFalse(verify_manifest_signature(payload, "00" * 32, hmac_key=key))
        self.assertTrue(verify_sha256(payload, "sha256:" + hashlib.sha256(payload).hexdigest()))

    def test_atomic_update_self_test_offline_fallback_and_rollback(self):
        kev_bytes = self._valid_kev()
        arch_bytes = self._valid_arch()

        def fake_fetch(url, **kwargs):
            if "security.archlinux.org" in url:
                return 200, arch_bytes, {}
            if "cisa.gov" in url:
                return 200, kev_bytes, {"etag": '"v1"'}
            raise OSError("unexpected url")

        with tempfile.TemporaryDirectory() as td:
            mgr = GuardianFeedManager(Path(td), fetch_fn=fake_fetch)
            res = mgr.update_feeds(force=True, allow_network=True)
            self.assertTrue(res["ok"])
            self.assertEqual(len(mgr.load_kev_map()), 60)
            self.assertTrue(mgr.get_state()["has_previous_backup"])

            # Offline update preserves last known good KEV map
            res_off = mgr.update_feeds(force=True, allow_network=False)
            self.assertTrue(res_off["offline"])
            self.assertEqual(len(mgr.load_kev_map()), 60)

            # Corrupt remote payload fails validation and preserves last known good DB
            def bad_fetch(url, **kwargs):
                return 200, b"NOT_JSON", {}
            mgr._fetch = bad_fetch
            res_bad = mgr.update_feeds(force=True, allow_network=True)
            self.assertFalse(res_bad["ok"])
            self.assertTrue(res_bad.get("offline_fallback"))
            self.assertEqual(len(mgr.load_kev_map()), 60)

            # Rollback succeeds cleanly
            rb = mgr.rollback()
            self.assertTrue(rb["ok"])


class ScopedPermissionsAndAlertsTests(unittest.TestCase):
    def test_generic_interpreters_cannot_get_permanent_trust(self):
        for name in ("/usr/bin/python3.14", "/usr/bin/bash", "/usr/bin/node", "/usr/bin/sh", "/usr/bin/perl"):
            self.assertTrue(is_generic_interpreter(name), name)
        self.assertFalse(is_generic_interpreter("/usr/bin/kbackup", "kbackup"))

    def test_four_question_plain_turkish_alert_hides_raw_json_and_gates_buttons(self):
        # 1. Generic interpreter access alert: NO "Her zaman izin ver", NO "Engelle"
        py_issue = {
            "key": "realtime_password_access:kwallet",
            "rule_id": "realtime_password_access",
            "domain": "security",
            "severity": "high",
            "status": "active",
            "finding_class": "suspected",
            "title_tr": "Parola veya anahtar deposunu beklenmeyen bir program açtı",
            "measurements_tr": "Hedef: kdewallet.kwl · Açan: python3 (PID 12345, /usr/bin/python3.14)",
            "evidence": {
                "category": "password_store", "tag": "kwallet", "target_name": "kdewallet.kwl",
                "accessors": [{"pid": 12345, "name": "python3", "exe": "/usr/bin/python3.14", "uid": 1000, "package": "python"}],
                "source": "fanotify",
            },
        }
        ui_py = enrich_issue_for_ui(py_issue)
        self.assertTrue(ui_py["what_happened_tr"])
        self.assertTrue(ui_py["risk_tr"])
        self.assertTrue(ui_py["guardian_recommends_tr"])
        self.assertTrue(ui_py["permission_scope_tr"])
        self.assertNotIn("PID 12345", ui_py["what_happened_tr"])
        self.assertIn("PID 12345", ui_py["technical_details_tr"])
        self.assertTrue(ui_py["can_allow_once"])
        self.assertFalse(ui_py["can_allow_always"])
        self.assertFalse(ui_py["can_block"])  # read-only fanotify cannot block!
        self.assertTrue(ui_py["can_investigate_jarvis"])

        # 2. Dedicated app (non-interpreter): allows permanent scoped trust, still no fake "Engelle"
        app_issue = dict(py_issue)
        app_issue["evidence"] = {
            "category": "password_store", "tag": "kwallet", "target_name": "kdewallet.kwl",
            "accessors": [{"pid": 12346, "name": "kbackup", "exe": "/usr/bin/kbackup", "uid": 1000, "package": "kbackup"}],
            "source": "fanotify",
        }
        ui_app = enrich_issue_for_ui(app_issue)
        self.assertTrue(ui_app["can_allow_once"])
        self.assertTrue(ui_app["can_allow_always"])
        self.assertFalse(ui_app["can_block"])

        prompt = build_jarvis_investigation_prompt(app_issue)
        self.assertIn("Guardian güvenlik uyarısını incele", prompt)
        self.assertNotIn("PID 12346", prompt)

    def test_permission_grant_rejects_python_always_and_supports_app_revoke(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            svc = GuardianService(root / "actions")
            # Create app inside a non-/tmp directory so permission hardening allows permanent grant for a real app
            app_dir = Path.home() / ".cache" / f"jarvis-perm-test-{os.getpid()}"
            app_dir.mkdir(parents=True, exist_ok=True)
            fake_app = app_dir / "mybackup"
            fake_app.write_bytes(b"#!/bin/sh\necho ok\n")
            os.chmod(fake_app, 0o755)
            try:
                # Ingest an alert for a dedicated app
                svc.ingest_realtime_finding({
                    "id": "rt-app1",
                    "rule_id": "realtime_password_access",
                    "domain": "security",
                    "severity": "high",
                    "title_tr": "Parola deposuna erişim",
                    "measurements_tr": "Test",
                    "evidence": {
                        "category": "password_store", "tag": "kwallet", "target_name": "wallet.kwl",
                        "accessors": [{"pid": 999, "name": "mybackup", "exe": str(fake_app), "uid": 1000, "package": ""}],
                    },
                })
                active = svc.list_issues("active")
                self.assertEqual(len(active), 1)
                res = svc.grant_permission_for_issue(active[0]["key"], grant_type="always")
                self.assertTrue(res["ok"], res)
                self.assertTrue(svc.has_active_permission(str(fake_app), "password_store"))
                self.assertFalse(svc.has_active_permission(str(fake_app), "browser_cookies"))

                # Binary modification MUST immediately invalidate SHA-256-bound permanent permission
                fake_app.write_bytes(b"#!/bin/sh\necho tampered\n")
                self.assertFalse(svc.has_active_permission(str(fake_app), "password_store"))
                # Restore original bytes -> valid again
                fake_app.write_bytes(b"#!/bin/sh\necho ok\n")
                self.assertTrue(svc.has_active_permission(str(fake_app), "password_store"))

                # Subsequent event for same exe+scope is suppressed
                sup = svc.ingest_realtime_finding({
                    "id": "rt-app2",
                    "rule_id": "realtime_password_access",
                    "domain": "security",
                    "severity": "high",
                    "title_tr": "Parola deposuna erişim",
                    "measurements_tr": "Test",
                    "evidence": {
                        "category": "password_store", "tag": "kwallet", "target_name": "wallet.kwl",
                        "accessors": [{"pid": 999, "name": "mybackup", "exe": str(fake_app), "uid": 1000, "package": ""}],
                    },
                })
                self.assertTrue(sup.get("suppressed_by_permission"))

                # Revoking removes permission
                perms = svc.list_permissions()
                self.assertEqual(len(perms), 1)
                rev = svc.revoke_permission(perms[0]["id"])
                self.assertTrue(rev["ok"])
                self.assertFalse(svc.has_active_permission(str(fake_app), "password_store"))

                # Binary in /tmp MUST be rejected from permanent trust
                tmp_bin = root / "tmpapp"
                tmp_bin.write_bytes(b"#!/bin/sh\n")
                svc.ingest_realtime_finding({
                    "id": "rt-tmp1",
                    "rule_id": "realtime_password_access",
                    "domain": "security",
                    "severity": "high",
                    "title_tr": "Temp erişim",
                    "measurements_tr": "Test",
                    "evidence": {
                        "category": "password_store", "tag": "kwallet", "target_name": "wallet.kwl",
                        "accessors": [{"pid": 997, "name": "tmpapp", "exe": str(tmp_bin), "uid": 1000, "package": ""}],
                    },
                })
                tmp_key = svc.list_issues("active")[0]["key"]
                rej_tmp = svc.grant_permission_for_issue(tmp_key, grant_type="always")
                self.assertFalse(rej_tmp["ok"])
                svc.dismiss_issue(tmp_key)

                # Generic interpreter permanent grant MUST be rejected
                svc.ingest_realtime_finding({
                    "id": "rt-py1",
                    "rule_id": "realtime_password_access",
                    "domain": "security",
                    "severity": "high",
                    "title_tr": "Parola deposuna python erişimi",
                    "measurements_tr": "Test",
                    "evidence": {
                        "category": "password_store", "tag": "kwallet", "target_name": "wallet.kwl",
                        "accessors": [{"pid": 998, "name": "python3", "exe": "/usr/bin/python3", "uid": 1000, "package": "python"}],
                    },
                })
                py_key = svc.list_issues("active")[0]["key"]
                rej = svc.grant_permission_for_issue(py_key, grant_type="always")
                self.assertFalse(rej["ok"])
                self.assertIn("yorumlayıcı", rej["summary_tr"])
            finally:
                svc.close()
                import shutil
                shutil.rmtree(app_dir, ignore_errors=True)

    def test_attacker_cannot_bypass_guardian_with_probe_filename(self):
        # Security hardening: arbitrary filenames like 'jarvis-guardian-probe.txt' MUST NOT evade Guardian!
        self.assertFalse(is_test_probe_artifact("/home/u/.local/share/kwalletd/jarvis-guardian-probe.txt"))
        ev = {
            "kind": "open", "category": "password_store", "label": "kwallet",
            "path": "/home/u/.local/share/kwalletd/jarvis-guardian-probe.txt",
            "process": {"pid": 55, "exe": "/home/u/evil", "comm": "evil", "uid": 1000, "gone": False},
        }
        self.assertIsNotNone(evaluate_event(ev, owner_fn=lambda _: None))

        with tempfile.TemporaryDirectory() as td:
            svc = GuardianService(Path(td) / "actions")
            try:
                res = svc.ingest_realtime_finding({
                    "id": "rt-internal-test",
                    "rule_id": "realtime_password_access",
                    "domain": "security",
                    "severity": "high",
                    "title_tr": "Internal synthetic flag only",
                    "evidence": {"test_event": True, "category": "password_store"},
                })
                self.assertTrue(res.get("ignored_test_artifact"))
                self.assertEqual(svc.list_issues("all"), [])
            finally:
                svc.close()

    def test_yarax_worker_compilation_scan_and_self_integrity_tamper_detection(self):
        from yaver_linux.agent.guardian_scan_worker import compile_yara_file
        from yaver_linux.agent.guardian_daemon import run_guardian_daemon
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            yar = root / "sample.yar"
            yrx = root / "sample.yrx"
            yar.write_text(
                'rule Custom_Benign_Marker {\n'
                '  strings: $m = "YAVER_CUSTOM_YARA_TEST_MARKER_9911"\n'
                '  condition: $m\n'
                '}\n',
                encoding="utf-8",
            )
            cres = compile_yara_file(yar, yrx)
            self.assertTrue(cres["ok"])
            self.assertTrue(yrx.is_file())

            svc = GuardianService(root / "actions")
            try:
                # Install compiled .yrx into active feed dir & record integrity
                (svc.feed_manager.current_dir / "yara_forge_core.yrx").write_bytes(yrx.read_bytes())
                svc.feed_manager.record_self_integrity()
                self.assertTrue(svc.feed_manager.check_self_integrity()["ok"])

                scan_dir = root / "scan"
                scan_dir.mkdir()
                marker_f = scan_dir / "marker.bin"
                marker_f.write_text("prefix YAVER_CUSTOM_YARA_TEST_MARKER_9911 suffix", encoding="utf-8")
                clean_f = scan_dir / "clean.txt"
                clean_f.write_text("Sıradan temiz belge.", encoding="utf-8")

                progress_ticks = []
                res = run_targeted_file_scan(
                    "custom", custom_paths=[scan_dir], feed_manager=svc.feed_manager,
                    on_progress=lambda s, t, c: progress_ticks.append((s, t, c)),
                    use_worker=True,
                )
                self.assertTrue(res["ok"])
                self.assertIn("yara_x", res["engines_used"])
                self.assertTrue(any(f.get("rule_id") == "malware_yarax_match" for f in res["findings"]), res)
                self.assertTrue(len(progress_ticks) >= 1)

                # Tamper with rules.json externally -> Guardian self-integrity MUST alert!
                (svc.feed_manager.current_dir / "rules.json").write_text('{"tampered": true}', encoding="utf-8")
                t_res = svc.check_self_integrity_and_alert()
                self.assertFalse(t_res["ok"])
                self.assertTrue(any(i.get("rule_id") == "guardian_self_tampered" for i in svc.list_issues("active")))
            finally:
                svc.close()

            # Headless background daemon runs cleanly without GUI and releases lock on exit
            daemon_root = root / "daemon-rt"
            rc = run_guardian_daemon(daemon_root, max_seconds=1.5)
            self.assertEqual(rc, 0)

    def test_coverage_and_labels_reflect_active_kernel_protection_without_yardimci_wording(self):
        with tempfile.TemporaryDirectory() as td:
            svc = GuardianService(Path(td) / "actions")
            try:
                fake_acc = {"installed": True, "active": True, "outdated": False, "label_tr": "Guardian çekirdek koruması etkin"}
                with mock.patch("yaver_linux.agent.guardian_access_client.monitor_status", return_value=fake_acc):
                    cov = svc._build_monitoring_coverage({"persistence": {"sensitive_metadata": {"a": {}}}}, is_live_host=True)
                    priv_row = next(c for c in cov if "/etc/shadow" in c["area"])
                    self.assertTrue(priv_row["available"])
                    self.assertNotIn("yardımcı", priv_row["status"].lower())
                    self.assertNotIn("yardımcı", priv_row["detail"].lower())

                    _h, s_cards = svc.build_ui_cards({"persistence": {"sensitive_metadata": {}}}, [], svc.get_config()["thresholds"])
                    for card in s_cards:
                        blob = json.dumps(card, ensure_ascii=False).lower()
                        self.assertNotIn("yardımcı", blob, card["id"])
                    int_card = next(c for c in s_cards if c["id"] == "integrity")
                    self.assertEqual(int_card["status"], "ok")
            finally:
                svc.close()


if __name__ == "__main__":
    unittest.main()
