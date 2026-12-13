"""Focused tests for Guardian optimization: independent realtime AV toggle, worker lifecycle, EICAR,
cadence (daily SMART / 5m health / 4h feeds / daily quick / weekly full), scan cache + signature
invalidation, gaming/load deferral, and thermal throttling.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from yaver_linux.agent.guardian import (
    DEFAULT_FULL_SCAN_SCHEDULE,
    DEFAULT_QUICK_SCAN_SCHEDULE,
    SMART_CHECK_INTERVAL_S,
    GuardianService,
)
from yaver_linux.agent.guardian_feeds import DEFAULT_UPDATE_INTERVAL_S, EICAR_TEST_STRING, GuardianFeedManager
from yaver_linux.agent.guardian_scan_cache import ScanCache, compute_signature_fingerprint
from yaver_linux.agent.guardian_scanner import run_targeted_file_scan
from yaver_linux.agent.realtime_guardian import IN_CLOSE_WRITE, IN_MOVED_TO, RealtimeGuardianMonitor


class GuardianOptimizationTests(unittest.TestCase):
    def test_1_defaults_fresh_vs_existing_profile_migration(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-gopt-fresh-") as td:
            g = GuardianService(Path(td) / "actions")
            try:
                cfg = g.get_config()
                self.assertTrue(cfg["enabled"])
                self.assertTrue(cfg["realtime_enabled"])
                # New install MUST default realtime AV file/download scanning to OFF
                self.assertFalse(cfg["antivirus_realtime_enabled"])
                self.assertEqual(cfg["interval_seconds"], 300)
                self.assertEqual(cfg["quick_scan_schedule"]["frequency"], "daily")
                self.assertTrue(cfg["quick_scan_schedule"]["enabled"])
                self.assertEqual(cfg["full_scan_schedule"]["frequency"], "weekly")
                self.assertTrue(cfg["full_scan_schedule"]["enabled"])
                self.assertEqual(SMART_CHECK_INTERVAL_S, 86400.0)
                self.assertEqual(DEFAULT_UPDATE_INTERVAL_S, 4 * 3600)
            finally:
                g.close()

        # Existing profile with previously saved realtime_enabled=True preserves preference!
        with tempfile.TemporaryDirectory(prefix="jarvis-gopt-exist-") as td:
            auto_dir = Path(td) / "actions"
            g1 = GuardianService(auto_dir)
            try:
                with sqlite3.connect(str(g1.db_path)) as conn:
                    conn.execute("INSERT OR REPLACE INTO guardian_config(key, value_json) VALUES ('realtime_enabled', 'true')")
                    conn.execute("DELETE FROM guardian_config WHERE key = 'antivirus_realtime_enabled'")
                    conn.commit()
            finally:
                g1.close()

            g2 = GuardianService(auto_dir)
            try:
                cfg2 = g2.get_config()
                self.assertTrue(cfg2["antivirus_realtime_enabled"])
                # Explicit toggle persists OFF and stays OFF across restart
                g2.update_config({"antivirus_realtime_enabled": False})
                self.assertFalse(g2.get_config()["antivirus_realtime_enabled"])
            finally:
                g2.close()

            g3 = GuardianService(auto_dir)
            try:
                self.assertFalse(g3.get_config()["antivirus_realtime_enabled"])
            finally:
                g3.close()

    def test_2_independent_av_worker_stop_and_eicar_detection_when_reenabled(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-gopt-eicar-") as td:
            base = Path(td)
            dl_dir = base / "fake_downloads"
            dl_dir.mkdir()
            pw_dir = base / "fake_pw"
            pw_dir.mkdir()
            fm = GuardianFeedManager(base)
            findings: list[dict] = []
            ev = threading.Event()

            def _on_finding(f: dict):
                findings.append(f)
                if f.get("rule_id") == "malware_eicar_test":
                    ev.set()

            mon = RealtimeGuardianMonitor(
                on_finding=_on_finding,
                extra_watches=[
                    {"path": dl_dir, "category": "downloads", "tag": "downloads", "mask": IN_CLOSE_WRITE | IN_MOVED_TO},
                    {"path": pw_dir, "category": "password_store", "tag": "synthetic_test"},
                ],
                enable_process_watcher=False,
                enable_antivirus_realtime=False,
                scan_cache_path=base / "scan-cache.sqlite3",
                feed_manager=fm,
            )
            try:
                self.assertTrue(mon.start())
                st0 = mon.status()
                self.assertTrue(st0["active"])
                # Core security watch (password_store) active while AV worker is OFF
                self.assertGreaterEqual(st0["watched_categories"]["password_store"], 1)
                self.assertFalse(st0["antivirus_realtime_enabled"])
                self.assertFalse(st0["antivirus_worker_alive"])
                self.assertEqual(st0["antivirus_watched_paths"], 0)
                self.assertEqual(st0["watched_categories"]["downloads"], 0)

                # Writing EICAR while AV is OFF must NOT trigger AV worker
                (dl_dir / "eicar_off.txt").write_text(EICAR_TEST_STRING, encoding="ascii")
                time.sleep(0.4)
                self.assertFalse(ev.is_set())
                self.assertFalse(mon.status()["antivirus_worker_alive"])

                # Enable independent realtime AV -> worker starts & catches EICAR immediately
                mon.set_antivirus_realtime_enabled(True)
                st1 = mon.status()
                self.assertTrue(st1["active"])
                self.assertTrue(st1["antivirus_realtime_enabled"])
                self.assertTrue(st1["antivirus_worker_alive"])
                self.assertGreaterEqual(st1["antivirus_watched_paths"], 1)

                (dl_dir / "eicar_on.txt").write_text(EICAR_TEST_STRING, encoding="ascii")
                self.assertTrue(ev.wait(timeout=4.0), f"EICAR not detected when AV enabled: {findings}")
                self.assertTrue(any(f.get("rule_id") == "malware_eicar_test" for f in findings))

                # Disable realtime AV again -> worker truly stops while core security monitor stays active!
                mon.set_antivirus_realtime_enabled(False)
                st2 = mon.status()
                self.assertTrue(st2["active"])
                self.assertFalse(st2["antivirus_realtime_enabled"])
                self.assertFalse(st2["antivirus_worker_alive"])
                self.assertEqual(st2["antivirus_watched_paths"], 0)
                self.assertGreaterEqual(st2["watched_categories"]["password_store"], 1)
            finally:
                mon.stop()

    def test_3_scan_cache_skips_unchanged_and_invalidates_on_new_signatures(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-gopt-cache-") as td:
            base = Path(td)
            sample_dir = base / "samples"
            sample_dir.mkdir()
            f1 = sample_dir / "doc1.txt"
            f2 = sample_dir / "doc2.txt"
            f1.write_text("Merhaba Yaver Linux güvenli metin 1.\n", encoding="utf-8")
            f2.write_text("Merhaba Yaver Linux güvenli metin 2.\n", encoding="utf-8")
            fm = GuardianFeedManager(base)
            cache_db = base / "scan-cache.sqlite3"

            r1 = run_targeted_file_scan("custom", custom_paths=[sample_dir], feed_manager=fm, cache_path=cache_db, use_worker=False)
            self.assertEqual(r1["scanned_files"], 2)
            self.assertEqual(r1["cached_skipped"], 0)

            # Second run with unchanged files & unchanged signatures -> both skipped via cache!
            r2 = run_targeted_file_scan("custom", custom_paths=[sample_dir], feed_manager=fm, cache_path=cache_db, use_worker=False)
            self.assertEqual(r2["scanned_files"], 0)
            self.assertEqual(r2["cached_skipped"], 2)

            # Modify one file -> only that file rescanned
            f1.write_text("Merhaba Yaver Linux güncellenmiş metin 1!\n", encoding="utf-8")
            r3 = run_targeted_file_scan("custom", custom_paths=[sample_dir], feed_manager=fm, cache_path=cache_db, use_worker=False)
            self.assertEqual(r3["scanned_files"], 1)
            self.assertEqual(r3["cached_skipped"], 1)

            # Update signature rules.json -> fingerprint changes -> cache invalidated -> all files rescanned!
            rules_p = fm.current_dir / "rules.json"
            bundle = json.loads(rules_p.read_text(encoding="utf-8"))
            bundle["version"] = "2026.12.08-new-sig"
            rules_p.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")

            r4 = run_targeted_file_scan("custom", custom_paths=[sample_dir], feed_manager=fm, cache_path=cache_db, use_worker=False)
            self.assertEqual(r4["scanned_files"], 2)
            self.assertEqual(r4["cached_skipped"], 0)

            # EICAR is never cached clean and always detected
            eicar = sample_dir / "eicar.com"
            eicar.write_text(EICAR_TEST_STRING, encoding="ascii")
            r5 = run_targeted_file_scan("custom", custom_paths=[sample_dir], feed_manager=fm, cache_path=cache_db, use_worker=False)
            self.assertEqual(r5["confirmed_count"], 1)
            r6 = run_targeted_file_scan("custom", custom_paths=[sample_dir], feed_manager=fm, cache_path=cache_db, use_worker=False)
            self.assertEqual(r6["confirmed_count"], 1)

    def test_4_gaming_high_load_defers_background_scan_and_schedule_configurable(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-gopt-defer-") as td:
            base = Path(td)
            sample_dir = base / "samples"
            sample_dir.mkdir()
            (sample_dir / "a.txt").write_text("hello\n", encoding="utf-8")
            fm = GuardianFeedManager(base)
            with patch(
                "yaver_linux.agent.guardian_scan_cache.assess_system_load_and_thermals",
                return_value={
                    "gaming": True, "game_procs": ["cs2"], "heavy_workload": False, "high_load": True,
                    "thermal_high": False, "thermal_critical": False, "defer_heavy": True,
                    "defer_reason_tr": "Oyun etkin (cs2)", "throttle_delay_s": 0.08,
                },
            ):
                res = run_targeted_file_scan(
                    "quick", custom_paths=[sample_dir], feed_manager=fm, background=True, use_worker=False
                )
            self.assertTrue(res["deferred"])
            self.assertIn("cs2", res["deferred_reason_tr"])
            self.assertEqual(res["scanned_files"], 0)

            # Schedule user customization & disable
            g = GuardianService(base / "actions")
            try:
                g.update_config({
                    "quick_scan_schedule": {"enabled": False, "frequency": "off", "hour": 14},
                    "full_scan_schedule": {"enabled": True, "frequency": "biweekly", "weekday": 5, "hour": 22},
                })
                cfg = g.get_config()
                self.assertFalse(cfg["quick_scan_schedule"]["enabled"])
                self.assertFalse(g.is_scheduled_scan_due("quick"))
                self.assertTrue(cfg["full_scan_schedule"]["enabled"])
                self.assertEqual(cfg["full_scan_schedule"]["frequency"], "biweekly")
                self.assertEqual(cfg["full_scan_schedule"]["weekday"], 5)
                self.assertEqual(cfg["full_scan_schedule"]["hour"], 22)
            finally:
                g.close()

    def test_5_daily_smart_cache_and_4h_feed_304_zero_file_rewrite(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-gopt-smart-feed-") as td:
            base = Path(td)
            calls = [0]

            def _fake_smart():
                calls[0] += 1
                return {"available": True, "udisks_available": True, "devices": [], "udisks_drives": [], "note_tr": "ok"}

            g = GuardianService(base / "actions")
            try:
                with patch("yaver_linux.agent.guardian.read_smart_status", side_effect=_fake_smart):
                    g.collect_snapshot(include_vulnerabilities=False, allow_network=False, force_smart=False)
                    g.collect_snapshot(include_vulnerabilities=False, allow_network=False, force_smart=False)
                self.assertEqual(calls[0], 1)
            finally:
                g.close()

            # Restart within 24h -> persisted SMART cache prevents redundant probe!
            g2 = GuardianService(base / "actions")
            try:
                with patch("yaver_linux.agent.guardian.read_smart_status", side_effect=_fake_smart):
                    g2.collect_snapshot(include_vulnerabilities=False, allow_network=False, force_smart=False)
                self.assertEqual(calls[0], 1)
            finally:
                g2.close()

            # 304 conditional feed response -> zero file rewrite (files_changed=False)
            def _fetch_304(url, headers=None, timeout_s=15.0):
                return 304, b"", {}

            fm = GuardianFeedManager(base, fetch_fn=_fetch_304, freshclam_bin="")
            (fm.current_dir / "arch_advisories.json").write_text("[]", encoding="utf-8")
            (fm.current_dir / "cisa_kev.json").write_text('{"cves":{}}', encoding="utf-8")
            res = fm.update_feeds(force=True, allow_network=True)
            self.assertTrue(res["ok"])
            self.assertFalse(res.get("files_changed"))


if __name__ == "__main__":
    unittest.main()
