"""Focused unit + live Linux inotify detection tests for Yaver Guardian realtime & Avast-style UI cards."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid

from yaver_linux.actions.guardian_helper import GuardianHelperError, handle_request, run_smart_nvme_full
from yaver_linux.agent.guardian import (
    GuardianService,
    derive_hardware_thresholds,
    format_alert_tr,
)
from yaver_linux.agent.realtime_guardian import (
    IN_MODIFY,
    IN_OPEN,
    RealtimeGuardianMonitor,
    is_legitimate_accessor,
)


class GuardianRealtimeAndCardsTests(unittest.TestCase):
    def test_legitimate_vs_suspicious_accessor_separation(self):
        self.assertTrue(is_legitimate_accessor("browser_cookies", "brave", {"pid": 100, "name": "brave", "exe": "/opt/brave-bin/brave"}))
        self.assertTrue(is_legitimate_accessor("password_store", "kwalletd", {"pid": 101, "name": "kwalletd6", "exe": "/usr/bin/kwalletd6"}))
        self.assertTrue(is_legitimate_accessor("password_store", "gnupg", {"pid": 102, "name": "gpg-agent", "exe": "/usr/bin/gpg-agent"}))
        self.assertTrue(is_legitimate_accessor("password_store", "ssh", {"pid": 103, "name": "ssh", "exe": "/usr/bin/ssh"}))
        # Non-owning or /tmp processes must NEVER be classified legitimate
        self.assertFalse(is_legitimate_accessor("browser_cookies", "brave", {"pid": 200, "name": "python3", "exe": "/usr/bin/python3"}))
        self.assertFalse(is_legitimate_accessor("password_store", "kwalletd", {"pid": 201, "name": "curl", "exe": "/usr/bin/curl"}))
        self.assertFalse(is_legitimate_accessor("browser_cookies", "brave", {"pid": 202, "name": "brave", "exe": "/tmp/brave"}))

    def test_live_inotify_detects_controlled_process_on_harmless_test_file(self):
        """Real Linux kernel inotify + controlled subprocess proof (never touches user secrets!)."""
        with tempfile.TemporaryDirectory(prefix="jarvis-rt-test-") as td:
            rt_dir = Path(td) / "rt"
            vault_dir = Path(td) / "synthetic-vault"
            vault_dir.mkdir()
            target_file = vault_dir / "Cookies"
            target_file.write_text("harmless-synthetic-marker-only", encoding="utf-8")

            alerts: list[tuple[dict, bool]] = []
            ev_received = threading.Event()

            def _on_alert(f: dict, is_crit: bool):
                alerts.append((f, is_crit))
                ev_received.set()

            grd = GuardianService(rt_dir, on_alert=_on_alert)
            ok = grd.start_realtime(
                extra_watches=[{
                    "path": vault_dir,
                    "category": "browser_cookies",
                    "tag": "synthetic_test",
                    "label_tr": "Sentetik test çerez deposu",
                    "mask": IN_OPEN | IN_MODIFY,
                    "filenames": {"cookies"},
                }]
            )
            try:
                self.assertTrue(ok)
                st = grd.realtime_status()
                self.assertTrue(st["active"])
                self.assertGreater(st["watched_paths"], 0)

                # Launch a harmless controlled subprocess that opens the synthetic file and holds it for 0.6s
                proc = subprocess.Popen(
                    [sys.executable, "-c", f"import time; f = open({str(target_file)!r}, 'rb'); time.sleep(0.6); f.close()"],
                )
                try:
                    triggered = ev_received.wait(timeout=3.0)
                finally:
                    proc.wait(timeout=3.0)

                self.assertTrue(triggered, "Realtime inotify monitor failed to detect controlled process access!")
                finding, is_crit = alerts[0]
                self.assertEqual(finding["rule_id"], "realtime_cookie_access")
                self.assertEqual(finding["domain"], "security")
                self.assertFalse(finding["evidence"]["content_read"])
                self.assertTrue(finding["evidence"]["realtime"])
                self.assertTrue(is_crit)
                # Confirm persisted into active security issues & notification history
                active_sec = [i for i in grd.list_issues("active") if i["rule_id"] == "realtime_cookie_access"]
                self.assertEqual(len(active_sec), 1)
                # Confirm concise modern <=2 line desktop notification
                ntitle, nbody = format_alert_tr(finding)
                self.assertEqual(ntitle, "Güvenlik")
                self.assertLessEqual(len(nbody.splitlines()), 2)
            finally:
                grd.stop_realtime()
                self.assertFalse(grd.realtime_status()["active"])

    def test_hardware_specific_thermal_thresholds_and_avast_cards(self):
        temps = {
            "cpu_c": 44.0,
            "gpu_edge_c": 38.0,
            "gpu_junction_c": 40.0,
            "nvme_c": 35.0,
            "ddr_ram_c": 31.0,
            "hw_limits": {"gpu_edge_c_crit": 100.0, "gpu_junction_c_crit": 110.0, "nvme_max": 74.85, "nvme_crit": 79.85},
            "available": True,
        }
        derived = derive_hardware_thresholds(temps, "AMD Ryzen 5 7500F 6-Core Processor")
        self.assertEqual(derived["cpu_temp_warn_c"], 85.0)
        self.assertEqual(derived["cpu_temp_crit_c"], 93.0)
        self.assertEqual(derived["gpu_edge_warn_c"], 88.0)
        self.assertEqual(derived["gpu_edge_crit_c"], 98.0)
        self.assertEqual(derived["gpu_junction_crit_c"], 108.0)
        self.assertEqual(derived["nvme_temp_warn_c"], 69.8)
        self.assertEqual(derived["nvme_temp_crit_c"], 77.8)

        with tempfile.TemporaryDirectory(prefix="yaver-cards-") as td:
            grd = GuardianService(Path(td), on_alert=lambda f, c: None)
            res = grd.run_scan(manual=True, include_vulnerabilities=False)
            health, _ = grd.build_ui_cards({"temps": temps}, [], derived)
            thm = next(c for c in health if c["id"] == "thermal")
            self.assertEqual(thm["view"]["kind"], "thermal")
            self.assertEqual(len(thm["view"]["tiles"]), 4)
            self.assertEqual(thm["view"]["tiles"][0]["value"], "44.0 °C")
            self.assertIn("85 / kritik 93", thm["details"][0]["value"])
            self.assertNotIn("chart", thm)
            self.assertNotIn("chart", next(c for c in health if c["id"] == "performance"))
            self.assertNotIn("health_score", res)
            h_ids = [c["id"] for c in res["health_cards"]]
            s_ids = [c["id"] for c in res["security_cards"]]
            # Health cards are strictly distinct from HardwarePage (no CPU/GPU/RAM usage duplication)
            self.assertEqual(h_ids, ["storage", "thermal", "hardware_errors", "stability", "performance", "services"])
            self.assertEqual(s_ids, ["realtime", "privacy", "suspicious_apps", "network", "integrity", "vulnerabilities"])
            # All cards use modern vector icon keys, never text abbreviation boxes
            forbidden_icons = {"CPU", "GPU", "RAM", "SSD", "°C", "SYS", "SVC", "RT", "KEY", "APP", "NET", "INT", "CVE"}
            for c in res["health_cards"] + res["security_cards"]:
                self.assertNotIn(c["icon"], forbidden_icons)
            # When realtime is stopped, realtime & privacy cards MUST NOT report "ok" / active!
            rt_card = next(c for c in res["security_cards"] if c["id"] == "realtime")
            self.assertEqual(rt_card["status"], "inactive")
            # Health and Security coverage rows are strictly separated by domain
            domains = {c["domain"] for c in res["coverage"]}
            self.assertEqual(domains, {"health", "security"})

    def test_port_origin_verification_steam_legit_vs_fake_impersonation(self):
        from yaver_linux.agent.guardian import classify_listening_port
        home_steam_exe = str(Path.home() / ".local/share/Steam/ubuntu12_32/steam")
        # Verified real Steam binary on port 27036 -> legitimate, low risk
        legit = classify_listening_port({
            "ip": "0.0.0.0", "port": 27036, "public": True, "pid": 4321,
            "proc_name": "steam", "exe": home_steam_exe, "exe_deleted": False,
        })
        self.assertTrue(legit["legitimate"])
        self.assertFalse(legit["suspicious"])
        self.assertEqual(legit["origin_class"], "verified_steam")

        # Fake binary named "steam" running from /tmp -> NEVER trusted by name!
        fake = classify_listening_port({
            "ip": "0.0.0.0", "port": 27036, "public": True, "pid": 9999,
            "proc_name": "steam", "exe": "/tmp/steam", "exe_deleted": False,
        })
        self.assertFalse(fake["legitimate"])
        self.assertTrue(fake["suspicious"])
        self.assertEqual(fake["risk"], "critical")

        # Fake binary named "steam" from ~/Downloads -> suspicious!
        dl_fake = classify_listening_port({
            "ip": "0.0.0.0", "port": 27036, "public": True, "pid": 9998,
            "proc_name": "steam", "exe": str(Path.home() / "Downloads/steam"), "exe_deleted": False,
        })
        self.assertFalse(dl_fake["legitimate"])
        self.assertTrue(dl_fake["suspicious"])

        # Atomic keyring temp filenames (both .temp-* and login.keyring.temp-*) are recognized
        from yaver_linux.agent.realtime_guardian import is_transient_store_temp_file
        self.assertTrue(is_transient_store_temp_file(".temp-P0MVZ3"))
        self.assertTrue(is_transient_store_temp_file("login.keyring.temp-688733515"))
        self.assertFalse(is_transient_store_temp_file("login.keyring"))
        self.assertFalse(is_transient_store_temp_file("Cookies"))

    def test_reevaluate_old_false_alarms_and_remediate_with_rollback(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-rem-") as td:
            rt_dir = Path(td) / "rt"
            grd = GuardianService(rt_dir, on_alert=lambda f, c: None)
            now = "2026-12-06T10:00:00+00:00"
            # Seed an old schema-migration false alarm (uid: null -> 1000) and a Steam 27036 false alarm
            with grd._connect() as conn:
                conn.execute(
                    "INSERT INTO guardian_issues (key, rule_id, domain, status, severity, component, title_tr, "
                    "measurements_tr, evidence_json, possible_cause_tr, confidence, recommended_action_tr, "
                    "first_seen, last_seen, occurrences) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        "sensitive_file_changed", "sensitive_file_changed", "security", "active", "high",
                        "Hassas Dosyalar", "Hassas dosyalarda değişiklik algılandı", "bashrc: sahibi değişti",
                        json.dumps({"changes": [{"key": "bashrc", "fields": {"uid": [None, 1000]}}]}),
                        "test", "düşük", "incele", now, now, 1,
                    ),
                )
                conn.execute(
                    "INSERT INTO guardian_issues (key, rule_id, domain, status, severity, component, title_tr, "
                    "measurements_tr, evidence_json, possible_cause_tr, confidence, recommended_action_tr, "
                    "first_seen, last_seen, occurrences) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        "new_listening_port", "new_listening_port", "security", "active", "high",
                        "Ağ Portları", "Yeni genel ağ dinleme portu algılandı: 27036", "Yeni portlar: [27036]",
                        json.dumps({"new_ports": [27036], "all_public_ports": [27036]}),
                        "test", "yüksek", "incele", now, now, 1,
                    ),
                )
                conn.commit()

            # 1. 'Sorunu çöz' on Steam false alarm resolves without killing anything and supports rollback
            home_steam_exe = str(Path.home() / ".local/share/Steam/ubuntu12_32/steam")
            snap_steam = {
                "listeners": [{
                    "ip": "0.0.0.0", "port": 27036, "public": True, "pid": 4321,
                    "proc_name": "steam", "exe": home_steam_exe, "exe_deleted": False,
                }],
            }
            resolved = grd.reevaluate_active_issues(snap_steam)
            r_ids = {r["rule_id"] for r in resolved}
            self.assertIn("sensitive_file_changed", r_ids)
            self.assertIn("new_listening_port", r_ids)
            self.assertEqual(len(grd.list_issues("active")), 0)

            # 2. Test reversible quarantine remediation + rollback on a harmless test persistence file
            test_desktop = rt_dir / "fake-startup.desktop"
            test_desktop.write_text("[Desktop Entry]\nName=Test\nExec=/tmp/harmless\n", encoding="utf-8")
            with grd._connect() as conn:
                conn.execute(
                    "INSERT INTO guardian_issues (key, rule_id, domain, status, severity, component, title_tr, "
                    "measurements_tr, evidence_json, possible_cause_tr, confidence, recommended_action_tr, "
                    "first_seen, last_seen, occurrences) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        "realtime_persistence_event", "realtime_persistence_event", "security", "active", "high",
                        "Sistem Bütünlüğü", "Gerçek zamanlı kalıcılık değişikliği algılandı",
                        "fake-startup.desktop", json.dumps({"target": str(test_desktop)}),
                        "test", "yüksek", "kaldır", now, now, 1,
                    ),
                )
                conn.commit()
            # First call without approval MUST ask for approval
            plan = grd.remediate_issue("realtime_persistence_event", approved=False)
            self.assertEqual(plan["status"], "needs_approval")
            self.assertTrue(test_desktop.is_file())
            # Approved call quarantines file, resolves issue, and provides rollback
            applied = grd.remediate_issue("realtime_persistence_event", approved=True)
            self.assertEqual(applied["status"], "resolved")
            self.assertTrue(applied["can_rollback"])
            self.assertFalse(test_desktop.exists())
            # Rollback restores the exact file!
            rb = grd.rollback_remediation(applied["id"])
            self.assertTrue(rb["ok"])
            self.assertTrue(test_desktop.is_file())

            # 3. Health page recommendations NEVER contain security recommendations!
            res = grd.run_scan(manual=True, include_vulnerabilities=False)
            self.assertIn("health_recommendations_tr", res)
            for rec in res["health_recommendations_tr"]:
                self.assertNotIn("port", rec.casefold())
                self.assertNotIn("parola", rec.casefold())

    def test_guardian_helper_protocol_and_smart_redaction(self):
        fake_scan = subprocess.CompletedProcess([], 0, "/dev/nvme0 -d nvme # /dev/nvme0, NVMe device\n", "")
        fake_smart = subprocess.CompletedProcess([], 0, json.dumps({
            "model_name": "KINGSTON SNV3S1000G",
            "serial_number": "SECRET-SERIAL-9999",
            "device": {"protocol": "NVMe"},
            "smart_status": {"passed": True},
            "temperature": {"current": 35},
            "power_on_time": {"hours": 1200},
            "nvme_smart_health_information_log": {
                "percentage_used": 3,
                "available_spare": 100,
                "available_spare_threshold": 10,
                "critical_warning": 0,
                "media_errors": 0,
                "unsafe_shutdowns": 4,
                "data_units_written": 500000,
            },
        }), "")
        res = run_smart_nvme_full(runner=lambda cmd, **kw: fake_scan if "--scan" in cmd else fake_smart)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["devices"]), 1)
        self.assertEqual(res["devices"][0]["percentage_used"], 3)
        self.assertNotIn("serial_number", res["devices"][0])
        self.assertNotIn("SECRET-SERIAL-9999", json.dumps(res))

        # Protocol rejects expired or unknown ops
        with self.assertRaises(GuardianHelperError):
            handle_request({"op": "shell_exec", "issued": time.time(), "nonce": uuid.uuid4().hex})
        with self.assertRaises(GuardianHelperError):
            handle_request({"op": "privileged_integrity_stat", "issued": time.time() - 500, "nonce": uuid.uuid4().hex})


if __name__ == "__main__":
    unittest.main()
