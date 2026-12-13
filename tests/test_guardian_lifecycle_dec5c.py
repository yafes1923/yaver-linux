"""System Health & Security (Guardian) finding lifecycle, separated health/security status,
sensitive-file metadata, Yaver-owned unit provenance and custom-rule regressions (2026-12-05)."""
from __future__ import annotations

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.agent.guardian import GuardianService, record_yaver_managed_file


def base_snap(t: str = "2026-12-05T10:00:00+00:00", **over):
    snap = {
        "collected_at": t,
        "cpu_percent": 12.0, "ram_avail_pct": 60.0, "ram_available_gib": 18.0, "swap_percent": 0.0,
        "disk_root_pct": 40.0, "disk_root_free_gib": 500.0,
        "psi": {"cpu": {"some_avg60": 1.0}, "memory": {"full_avg60": 0.0}, "io": {"full_avg60": 0.1}},
        "temps": {"cpu_c": 45.0, "gpu_edge_c": 40.0, "gpu_junction_c": 45.0, "nvme_c": 35.0, "available": True},
        "workload": {}, "failed_services": {"system": [], "user": []}, "listeners": [],
        "journal": {"available": True, "oom_events": [], "amdgpu_errors": [], "kwin_errors": [], "auth_failures": [], "crashes": []},
        "persistence": {"autostart_files": [], "user_systemd_units": [], "user_unit_hashes": {},
                        "sensitive_metadata": {"bashrc": {"exists": True, "mtime": 1, "size": 10, "mode": "0o644"}}},
        "jarvis_pss_mib": 200.0, "jarvis_procs": 3,
        "vulnerabilities": {"available": True, "advisory_fresh": True, "matched": []},
        "smart": {"available": False}, "gpu": {"available": True},
    }
    for k, v in over.items():
        snap[k] = v
    return snap


class GuardianLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="grd-life-")
        self.rt = Path(self.td.name)
        self.alerts = []
        self.g = GuardianService(self.rt, on_alert=lambda f, crit: self.alerts.append((f["rule_id"], f.get("alert_kind", "new"))),
                                 dnd_getter=lambda: False)

    def tearDown(self):
        self.td.cleanup()

    def scan(self, snap):
        with patch("yaver_linux.agent.guardian.detect_active_workload", return_value={}):
            return self.g.run_scan(manual=False, snapshot_override=snap, record_baseline=True)

    def test_custom_rule_trigger_does_not_crash_the_full_scan(self):
        self.g.update_config({"enabled": True})
        self.g.add_custom_rule(title="CPU testi", metric="cpu_percent", op=">", threshold=1.0)
        res = self.scan(base_snap(cpu_percent=50.0))
        self.assertTrue(res["ok"])
        self.assertTrue(any(f["rule_id"].startswith("custom_") for f in res["findings"]))
        issue = next(i for i in self.g.list_issues("active") if i["rule_id"].startswith("custom_"))
        self.assertEqual(issue["domain"], "health")

    def test_sustained_breach_notifies_once_then_recovers(self):
        hot = base_snap(disk_root_pct=95.0)
        self.scan(hot)
        self.scan(base_snap("2026-12-05T10:05:00+00:00", disk_root_pct=95.5))
        self.assertEqual([a for a in self.alerts if a[0] == "disk_capacity"], [("disk_capacity", "new")])
        active = self.g.list_issues("active")
        self.assertEqual(len([i for i in active if i["rule_id"] == "disk_capacity"]), 1)
        self.assertEqual(active[0]["occurrences"], 2)
        self.scan(base_snap("2026-12-05T10:10:00+00:00", disk_root_pct=50.0))
        self.assertEqual(self.g.list_issues("active"), [])
        resolved = self.g.list_issues("resolved")
        self.assertEqual(resolved[0]["rule_id"], "disk_capacity")
        self.assertTrue(resolved[0]["resolved_at"])
        self.assertIn(("disk_capacity", "resolved"), self.alerts)

    def test_restart_does_not_repeat_the_notification(self):
        self.scan(base_snap(disk_root_pct=95.0))
        g2 = GuardianService(self.rt, on_alert=lambda f, crit: self.alerts.append((f["rule_id"], "after_restart")),
                             dnd_getter=lambda: False)
        with patch("yaver_linux.agent.guardian.detect_active_workload", return_value={}):
            g2.run_scan(manual=False, snapshot_override=base_snap("2026-12-05T10:05:00+00:00", disk_root_pct=95.0),
                        record_baseline=True)
        self.assertNotIn(("disk_capacity", "after_restart"), self.alerts)

    def test_unmeasured_area_is_not_resolved(self):
        self.scan(base_snap(temps={"cpu_c": 97.0, "available": True}))
        self.assertTrue(any(i["rule_id"] == "cpu_temp_crit" for i in self.g.list_issues("active")))
        self.scan(base_snap("2026-12-05T10:05:00+00:00", temps={"available": False}))
        self.assertTrue(any(i["rule_id"] == "cpu_temp_crit" for i in self.g.list_issues("active")))

    def test_acknowledged_issue_stays_quiet_until_it_escalates(self):
        self.scan(base_snap(disk_root_pct=88.0))
        key = self.g.list_issues("active")[0]["key"]
        self.assertTrue(self.g.acknowledge_issue(key))
        self.alerts.clear()
        self.scan(base_snap("2026-12-05T10:05:00+00:00", disk_root_pct=88.5))
        self.assertEqual(self.g.list_issues("active"), [])
        self.assertEqual(self.alerts, [])
        self.scan(base_snap("2026-12-05T10:10:00+00:00", disk_root_pct=96.0))  # medium -> critical
        self.assertEqual(self.g.list_issues("active")[0]["severity"], "critical")
        self.assertIn(("disk_capacity", "escalated"), self.alerts)

    def test_health_and_security_status_are_separate_and_never_scored(self):
        res = self.scan(base_snap(disk_root_pct=95.0))
        self.assertEqual(res["health"]["state"], "critical")
        self.assertEqual(res["security"]["state"], "ok")
        self.assertNotIn("/100", res["summary_tr"])
        no_vuln = self.scan(base_snap("2026-12-05T10:05:00+00:00", vulnerabilities={"available": False}))
        self.assertIn("Paket Güvenlik Açıkları (Arch/CachyOS)", [a["area"] for a in no_vuln["security"]["unmeasured"]])
        self.assertNotEqual(no_vuln["security"]["state"], "ok")

    def test_sensitive_file_metadata_change_is_a_security_finding_without_content(self):
        meta1 = {"ssh_authorized_keys": {"exists": True, "mtime": 100, "size": 90, "mode": "0o600"}}
        meta2 = {"ssh_authorized_keys": {"exists": True, "mtime": 200, "size": 480, "mode": "0o600"}}
        self.scan(base_snap(persistence={"autostart_files": [], "user_systemd_units": [], "sensitive_metadata": meta1}))
        res = self.scan(base_snap("2026-12-05T10:05:00+00:00",
                                  persistence={"autostart_files": [], "user_systemd_units": [], "sensitive_metadata": meta2}))
        f = next(f for f in res["findings"] if f["rule_id"] == "sensitive_file_changed")
        self.assertEqual(f["domain"], "security")
        self.assertIn("ssh_authorized_keys", f["measurements_tr"])
        # sticky: stays active (needs owner verification), not auto-resolved on the next quiet scan
        self.scan(base_snap("2026-12-05T10:10:00+00:00",
                            persistence={"autostart_files": [], "user_systemd_units": [], "sensitive_metadata": meta2}))
        self.assertTrue(any(i["rule_id"] == "sensitive_file_changed" for i in self.g.list_issues("active")))

    def test_jarvis_written_unit_is_recognised_by_content_not_by_name(self):
        unit_dir = self.rt / "units"
        unit_dir.mkdir()
        content = "[Unit]\nDescription=Yaver zamanlayıcı\n"
        path = unit_dir / "yaver-zamanlayici.service"
        path.write_text(content, encoding="utf-8")
        record_yaver_managed_file(self.rt, path, content)
        digest = hashlib.sha256(content.encode()).hexdigest()
        empty = {"autostart_files": [], "user_systemd_units": [], "user_unit_hashes": {}, "sensitive_metadata": {}}
        own = {"autostart_files": [], "user_systemd_units": ["yaver-zamanlayici.service"],
               "user_unit_hashes": {"yaver-zamanlayici.service": digest}, "user_unit_paths": {"yaver-zamanlayici.service": str(path)},
               "sensitive_metadata": {}}
        self.scan(base_snap(persistence=empty))
        res = self.scan(base_snap("2026-12-05T10:05:00+00:00", persistence=own))
        self.assertFalse(any(f["rule_id"] == "persistence_changed" for f in res["findings"]))
        # Same name, different content: not Yaver's -> reported.
        forged = copy.deepcopy(own)
        forged["user_unit_hashes"]["yaver-zamanlayici.service"] = "0" * 64
        res2 = self.scan(base_snap("2026-12-05T10:10:00+00:00", persistence=forged))
        self.assertTrue(any(f["rule_id"] == "yaver_managed_file_modified" for f in res2["findings"]))

    def test_custom_rules_can_be_edited_and_toggled(self):
        self.g.update_config({"enabled": True})
        rule = self.g.add_custom_rule(title="RAM", metric="ram_percent", op=">", threshold=90.0)
        rid = rule["rule"]["id"] if "rule" in rule else rule["id"]
        self.assertTrue(self.g.update_custom_rule(rid, {"threshold": 80.0, "enabled": False}))
        stored = next(r for r in self.g.get_config()["custom_rules"] if r["id"] == rid)
        self.assertEqual((stored["threshold"], stored["enabled"]), (80.0, False))
        self.assertFalse(self.g.update_custom_rule(rid, {"metric": "rm -rf"}))

    def test_provider_memory_is_not_blamed_on_jarvis(self):
        # 2026-12-13: helper/provider memory with plenty of free RAM is normal use, not a finding at all.
        roomy = self.scan(base_snap(jarvis_pss_mib=1590.0, jarvis_procs=10,
                                    jarvis_pss_breakdown={"core_mib": 380.0, "helpers_mib": {"node": 700.0, "codex": 450.0}}))
        self.assertFalse(any(f["rule_id"] == "jarvis_self_pss" for f in roomy["findings"]))
        # Under real memory pressure it is reported, informationally, with the helpers as evidence.
        snap = base_snap("2026-12-05T09:55:00+00:00", jarvis_pss_mib=1590.0, jarvis_procs=10, ram_avail_pct=15.0,
                         jarvis_pss_breakdown={"core_mib": 380.0, "helpers_mib": {"node": 700.0, "codex": 450.0}})
        res = self.scan(snap)
        f = next(f for f in res["findings"] if f["rule_id"] == "jarvis_self_pss")
        self.assertEqual(f["severity"], "low")
        self.assertIn("node 700 MiB", f["measurements_tr"])
        self.assertEqual(self.alerts, [])  # informational, no desktop notification
        sample = self.scan(base_snap(jarvis_pss_mib=1600.0, jarvis_pss_breakdown={"core_mib": 1500.0}))
        measured = next(f for f in sample["findings"] if f["rule_id"] == "jarvis_self_pss")
        self.assertEqual(measured["severity"], "low")
        self.assertEqual(self.alerts, [])
        core = self.scan(base_snap("2026-12-05T10:05:00+00:00", jarvis_pss_mib=1600.0, ram_avail_pct=10.0,
                                   jarvis_pss_breakdown={"core_mib": 1500.0, "helpers_mib": {}}))
        self.assertEqual(next(f for f in core["findings"] if f["rule_id"] == "jarvis_self_pss")["severity"], "high")

    def test_quick_check_and_full_scan_share_one_custom_issue(self):
        self.g.update_config({"enabled": True})
        self.g.add_custom_rule(title="RAM", metric="ram_percent", op=">", threshold=90.0, sustained_seconds=60,
                               cooldown_seconds=600)
        with patch("yaver_linux.agent.guardian.detect_active_workload", return_value={}):
            for t in (0, 30, 60, 90):
                self.g.run_quick_rule_check(metrics={"ram_percent": 95.0}, now_ts=1_800_000_000 + t)
        self.assertEqual([a for a in self.alerts if a[0].startswith("custom_")], [(self.alerts[0][0], "new")])
        self.assertEqual(len([i for i in self.g.list_issues("active") if i["rule_id"].startswith("custom_")]), 1)
        with patch("yaver_linux.agent.guardian.detect_active_workload", return_value={}):
            self.g.run_quick_rule_check(metrics={"ram_percent": 50.0}, now_ts=1_800_000_120)
        self.assertEqual([i for i in self.g.list_issues("active") if i["rule_id"].startswith("custom_")], [])
        self.assertEqual(self.alerts[-1][1], "resolved")


if __name__ == "__main__":
    unittest.main()


class SsdLatencyStateTests(unittest.TestCase):
    """Disk I/O latency is a delta between scans; its absence must carry the reason."""

    def test_first_sample_then_no_io_then_measured(self):
        with tempfile.TemporaryDirectory() as td:
            g = GuardianService(Path(td), on_alert=lambda f, c: None, dnd_getter=lambda: False)
            stats = [
                {"available": True, "device": "nvme0n1", "reads": 100, "writes": 50, "read_ms": 100, "write_ms": 100},
                {"available": True, "device": "nvme0n1", "reads": 100, "writes": 50, "read_ms": 100, "write_ms": 100},
                {"available": True, "device": "nvme0n1", "reads": 110, "writes": 60, "read_ms": 120, "write_ms": 120},
            ]
            states = []
            with patch("yaver_linux.agent.guardian.read_ssd_io_stat", side_effect=stats):
                for _ in stats:
                    snap = g.collect_snapshot(include_vulnerabilities=False, allow_network=False)
                    states.append((snap["ssd_latency_state"], snap["ssd_latency_ms"]))
            self.assertEqual(states, [("first_sample", None), ("no_io", None), ("measured", 2.0)])


class DomainStatusFollowsQuickChecksTests(unittest.TestCase):
    """A custom-rule issue opened by the quick check must show in the domain cards at once,
    not only after the next full scan (seen in the real GUI on 2026-12-05)."""

    def test_status_summary_reflects_issue_opened_after_last_full_scan(self):
        with tempfile.TemporaryDirectory() as td:
            g = GuardianService(Path(td), on_alert=lambda f, c: None, dnd_getter=lambda: False)
            g.update_config({"enabled": True})
            g.add_custom_rule(title="Yük", metric="cpu_percent", op=">", threshold=40.0)
            with patch("yaver_linux.agent.guardian.detect_active_workload", return_value={}):
                g.run_scan(manual=False, snapshot_override=base_snap(cpu_percent=10.0), record_baseline=True)
            self.assertEqual(g.status_summary()["last_scan"]["health"]["active_count"], 0)
            g.run_quick_rule_check(metrics={"cpu_percent": 90.0})
            self.assertTrue(any(i["rule_id"].startswith("custom_") for i in g.list_issues("active")))
            for summary in (g.status_summary(), g.status_summary(compact=True)):
                health = summary["last_scan"]["health"]
                self.assertEqual(health["state"], "attention")
                self.assertEqual(health["active_count"], 1)
                self.assertIn("Sağlık: ", summary["last_scan"]["status_label"])
                self.assertNotIn("sorun yok", summary["last_scan"]["status_label"].split("·")[0])


class ThermalTrendLoadExplainedTests(unittest.TestCase):
    """A CPU temperature rise that the current CPU load explains is not an anomaly
    (real false positive on 2026-12-05: 49 -> 81 °C under a deliberate 60 % load)."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.g = GuardianService(Path(self.td.name), on_alert=lambda f, c: None, dnd_getter=lambda: False)

    def tearDown(self):
        self.td.cleanup()

    def rules(self, cpu_percent, cpu_c):
        snap = base_snap(cpu_percent=cpu_percent)
        snap["temps"] = dict(snap["temps"], cpu_c=cpu_c)
        return {f["rule_id"] for f in self.g.evaluate_snapshot(snap, prev_baseline={"cpu_temp_c": 49.0})}

    def test_rise_under_high_cpu_load_is_not_reported(self):
        self.assertNotIn("thermal_trend_anomaly", self.rules(59.0, 81.4))

    def test_rise_while_cpu_is_nearly_idle_is_still_reported(self):
        self.assertIn("thermal_trend_anomaly", self.rules(6.0, 81.4))


class CpuIntervalAverageTests(unittest.TestCase):
    """Rules see the CPU average since the previous Guardian sample, not a 50 ms point
    (real GUI: "Ölçüm normale döndü: 0.0%" 11 s after a 60 % load ended)."""

    @staticmethod
    def times(busy, idle):
        from types import SimpleNamespace
        return SimpleNamespace(user=busy, nice=0.0, system=0.0, idle=idle, iowait=0.0, irq=0.0,
                               softirq=0.0, steal=0.0, guest=0.0, guest_nice=0.0)

    def test_average_over_interval_between_samples(self):
        with tempfile.TemporaryDirectory() as td:
            g = GuardianService(Path(td), on_alert=lambda f, c: None, dnd_getter=lambda: False)
            seq = [self.times(100.0, 900.0), self.times(130.0, 970.0)]
            with patch("yaver_linux.agent.guardian.psutil.cpu_times", side_effect=seq), \
                 patch("yaver_linux.agent.guardian.psutil.cpu_percent", return_value=7.0) as point:
                first = g._cpu_percent_since_last_sample()
                second = g._cpu_percent_since_last_sample()
            self.assertEqual(first, 7.0)          # no previous sample: one short real measurement
            point.assert_called_once()
            self.assertAlmostEqual(second, 30.0)  # 30 busy of 100 elapsed jiffies


class SensitiveMetadataSchemaTests(unittest.TestCase):
    """A field the previous baseline never recorded is not a change (real false positive on the
    owner's profile, 2026-12-05: bashrc/zshrc/sudoers "sahibi değişti" with uid null -> 1000/0)."""

    def evaluate(self, prev_entry, cur_entry):
        with tempfile.TemporaryDirectory() as td:
            g = GuardianService(Path(td), on_alert=lambda f, c: None, dnd_getter=lambda: False)
            found = []
            g._evaluate_persistence({"sensitive_metadata": {"bashrc": prev_entry}},
                                    {"sensitive_metadata": {"bashrc": cur_entry}},
                                    lambda rule_id, *a, **k: found.append((rule_id, a)))
            return found

    def test_newly_recorded_uid_is_not_an_owner_change(self):
        prev = {"exists": True, "size": 10, "mtime": 1, "mode": "0o644"}
        cur = dict(prev, uid=1000)
        self.assertEqual(self.evaluate(prev, cur), [])

    def test_real_owner_change_is_still_reported(self):
        prev = {"exists": True, "size": 10, "mtime": 1, "mode": "0o644", "uid": 1000}
        cur = dict(prev, uid=0)
        found = self.evaluate(prev, cur)
        self.assertEqual([f[0] for f in found], ["sensitive_file_changed"])
