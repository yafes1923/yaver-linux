"""Focused tests for unified SSD/NVMe SMART health evaluation and terminology (2026-12-08)."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from yaver_linux.agent.guardian import GuardianService, read_smart_status
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.ssd_health import (
    STATUS_ATTENTION,
    STATUS_CRITICAL,
    STATUS_HEALTHY,
    STATUS_UNVERIFIED,
    evaluate_smart_payload,
    evaluate_ssd_device,
)
from yaver_linux.system_info import collect_storage_health

_FORBIDDEN_PHRASES = ("kalan ömür", "kullanılan ömür", "%99 ömür", "ssd ömrü", "tam ömür")


def _assert_no_forbidden_lifespan_text(tc: unittest.TestCase, text: str) -> None:
    low = str(text or "").casefold()
    for phrase in _FORBIDDEN_PHRASES:
        tc.assertNotIn(phrase, low, f"Forbidden phrase {phrase!r} found in: {text!r}")


class SSDHealthEvaluatorTests(unittest.TestCase):
    def _fresh_nvme(self, **overrides) -> dict:
        now = 1_800_000_000.0
        base = {
            "device": "NVMe",
            "model": "KINGSTON SNV3S1000G",
            "passed": True,
            "critical_warning": "",
            "critical_warning_clean": True,
            "selftest_status": "success",
            "percentage_used": 1,
            "available_spare": 100,
            "available_spare_threshold": 10,
            "temperature_c": 34.0,
            "power_on_hours": 1273,
            "power_cycles": 632,
            "media_errors": 0,
            "num_err_log_entries": 0,
            "warning_temp_time": 0,
            "critical_temp_time": 0,
            "unsafe_shutdowns": 16,
            "total_data_written_tb": 5.4,
            "smart_updated_epoch": int(now - 60),
            "source": "udisks2_nvme_smart",
        }
        base.update(overrides)
        return base

    def test_healthy_nvme_uses_tahmini_asinma_never_kalan_omur(self):
        now = 1_800_000_000.0
        ev = evaluate_ssd_device(self._fresh_nvme(), now_epoch=now)
        self.assertEqual(ev["status"], STATUS_HEALTHY)
        self.assertEqual(ev["status_tr"], "Sağlıklı")
        self.assertEqual(ev["card_status"], "ok")
        self.assertEqual(ev["headline_tr"], "Sağlıklı")
        self.assertEqual(ev["wear_pct"], 1)
        self.assertEqual(ev["wear_text_tr"], "Tahmini aşınma: %1")
        self.assertTrue(ev["fresh"])
        self.assertFalse(ev["stale"])
        self.assertIn("Tahmini aşınma: %1", ev["subtitle_tr"])
        self.assertIn("Sağlıklı", ev["spoken_tr"])
        self.assertIn("Tahmini aşınma yüzde 1", ev["spoken_tr"])
        for field in ("headline_tr", "subtitle_tr", "spoken_tr", "wear_text_tr"):
            _assert_no_forbidden_lifespan_text(self, ev[field])

    def test_attention_conditions_all_classify_dikkat_gerekiyor(self):
        now = 1_800_000_000.0
        cases = [
            {"percentage_used": 85},
            {"available_spare": 15, "available_spare_threshold": 10},
            {"temperature_c": 68.0},
            {"warning_temp_time": 12},
            {"reallocated_sectors": 3},
            {"pending_sectors": 1},
            {"num_err_log_entries": 15},
        ]
        for patch_fields in cases:
            ev = evaluate_ssd_device(self._fresh_nvme(**patch_fields), now_epoch=now)
            self.assertEqual(ev["status"], STATUS_ATTENTION, patch_fields)
            self.assertEqual(ev["status_tr"], "Dikkat Gerekiyor", patch_fields)
            self.assertEqual(ev["card_status"], "attention", patch_fields)
            self.assertIn("Dikkat Gerekiyor", ev["spoken_tr"])
            _assert_no_forbidden_lifespan_text(self, ev["spoken_tr"])

    def test_critical_conditions_all_classify_kritik(self):
        now = 1_800_000_000.0
        cases = [
            {"passed": False},
            {"critical_warning_clean": False, "critical_warning": "0x01"},
            {"media_errors": 2},
            {"available_spare": 10, "available_spare_threshold": 10},
            {"percentage_used": 96},
            {"percentage_used": 108},  # Over 100% wear per NVMe spec must never produce negative remaining life
            {"selftest_status": "failed"},
            {"temperature_c": 78.0},
            {"critical_temp_time": 4},
            {"bad_sectors": 5},
        ]
        for patch_fields in cases:
            ev = evaluate_ssd_device(self._fresh_nvme(**patch_fields), now_epoch=now)
            self.assertEqual(ev["status"], STATUS_CRITICAL, patch_fields)
            self.assertEqual(ev["status_tr"], "Kritik", patch_fields)
            self.assertEqual(ev["card_status"], "critical", patch_fields)
            self.assertIn("Kritik", ev["spoken_tr"])
            _assert_no_forbidden_lifespan_text(self, ev["spoken_tr"])

    def test_missing_or_stale_measurements_never_show_as_fresh_healthy(self):
        now = 1_800_000_000.0
        # 1. No device at all
        ev_none = evaluate_smart_payload({"available": False, "devices": []}, now_epoch=now)
        self.assertEqual(ev_none["status"], STATUS_UNVERIFIED)
        self.assertEqual(ev_none["status_tr"], "Doğrulanamadı")
        self.assertEqual(ev_none["card_status"], "partial")

        # 2. Missing core SMART metrics (partial UDisks2 without wear/media_errors)
        ev_partial = evaluate_ssd_device(
            self._fresh_nvme(percentage_used=None, media_errors=None),
            now_epoch=now,
        )
        self.assertEqual(ev_partial["status"], STATUS_UNVERIFIED)
        self.assertEqual(ev_partial["status_tr"], "Doğrulanamadı")

        # 3. Stale measurement (48 hours old!) -> MUST be Doğrulanamadı, NEVER Sağlıklı
        ev_stale = evaluate_ssd_device(
            self._fresh_nvme(smart_updated_epoch=int(now - 48 * 3600)),
            now_epoch=now,
        )
        self.assertEqual(ev_stale["status"], STATUS_UNVERIFIED)
        self.assertEqual(ev_stale["status_tr"], "Doğrulanamadı")
        self.assertTrue(ev_stale["stale"])
        self.assertFalse(ev_stale["fresh"])
        self.assertIn("eski", ev_stale["subtitle_tr"].casefold())

        # 4. Missing timestamp -> cannot verify freshness -> Doğrulanamadı
        dev_no_ts = self._fresh_nvme()
        dev_no_ts.pop("smart_updated_epoch", None)
        ev_no_ts = evaluate_ssd_device(dev_no_ts, now_epoch=now)
        self.assertEqual(ev_no_ts["status"], STATUS_UNVERIFIED)
        self.assertEqual(ev_no_ts["status_tr"], "Doğrulanamadı")

        # 5. Stale measurement WITH critical hardware failure -> STILL Kritik (never downgraded!)
        ev_stale_crit = evaluate_ssd_device(
            self._fresh_nvme(smart_updated_epoch=int(now - 50 * 3600), media_errors=3),
            now_epoch=now,
        )
        self.assertEqual(ev_stale_crit["status"], STATUS_CRITICAL)
        self.assertEqual(ev_stale_crit["status_tr"], "Kritik")


class SSDHealthIntegrationTests(unittest.TestCase):
    def test_guardian_card_findings_and_reports_share_terminology(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-ssd-health-") as td:
            g = GuardianService(Path(td))
            now_ts = int(time.time())
            base_snap = {
                "collected_at": "2026-12-08T19:55:00+03:00",
                "cpu_percent": 5.0, "ram_total_gib": 16.0, "ram_available_gib": 12.0, "ram_avail_pct": 75.0,
                "swap_percent": 0.0, "disk_root_pct": 25.0, "disk_root_free_gib": 650.0,
                "psi": {}, "temps": {"available": True, "cpu_c": 42.0, "nvme_c": 34.0},
                "gpu": {"available": True}, "ssd_io": {"available": True}, "ssd_latency_ms": 0.4,
                "workload": {}, "failed_services": [], "listeners": [], "journal": {"available": True},
                "persistence": {}, "jarvis_pss_mib": 120.0, "jarvis_procs": 2,
                "hw_profile": {"nvme_model": "KINGSTON SNV3S1000G"},
                "smart": {
                    "available": True, "udisks_available": True, "measured_at_epoch": now_ts,
                    "devices": [{
                        "device": "NVMe", "model": "KINGSTON SNV3S1000G", "passed": True,
                        "critical_warning": "", "critical_warning_clean": True, "selftest_status": "success",
                        "percentage_used": 1, "available_spare": 100, "available_spare_threshold": 10,
                        "temperature_c": 34.0, "power_on_hours": 1273, "media_errors": 0,
                        "num_err_log_entries": 0, "unsafe_shutdowns": 16, "total_data_written_tb": 5.4,
                        "smart_updated_epoch": now_ts - 30, "source": "udisks2_nvme_smart",
                    }],
                },
            }
            thr = g.get_config()["thresholds"]

            # 1. Healthy card
            h_cards, _ = g.build_ui_cards(base_snap, [], thr)
            sto = next(c for c in h_cards if c["id"] == "storage")
            self.assertEqual(sto["status"], "ok")
            self.assertEqual(sto["status_tr"], "Sağlıklı")
            self.assertEqual(sto["headline"], "Sağlıklı")
            self.assertIn("Tahmini aşınma: %1", sto["subtitle"])
            card_dump = json.dumps(sto, ensure_ascii=False)
            _assert_no_forbidden_lifespan_text(self, card_dump)

            # 2. High wear (84%) -> Dikkat Gerekiyor finding + card
            warn_snap = json.loads(json.dumps(base_snap))
            warn_snap["smart"]["devices"][0]["percentage_used"] = 84
            warn_findings = g.evaluate_snapshot(warn_snap)
            self.assertTrue(any("Dikkat Gerekiyor" in f["title_tr"] and "Tahmini aşınma: %84" in f["measurements_tr"] for f in warn_findings))
            h_warn, _ = g.build_ui_cards(warn_snap, warn_findings, thr)
            sto_w = next(c for c in h_warn if c["id"] == "storage")
            self.assertEqual(sto_w["status"], "attention")
            self.assertEqual(sto_w["status_tr"], "Dikkat Gerekiyor")
            self.assertEqual(sto_w["headline"], "Dikkat Gerekiyor")

            # 3. Media error -> Kritik finding + card
            crit_snap = json.loads(json.dumps(base_snap))
            crit_snap["smart"]["devices"][0]["media_errors"] = 2
            crit_findings = g.evaluate_snapshot(crit_snap)
            self.assertTrue(any(f["severity"] == "critical" and "Kritik" in f["title_tr"] for f in crit_findings))
            h_crit, _ = g.build_ui_cards(crit_snap, crit_findings, thr)
            sto_c = next(c for c in h_crit if c["id"] == "storage")
            self.assertEqual(sto_c["status"], "critical")
            self.assertEqual(sto_c["status_tr"], "Kritik")
            self.assertEqual(sto_c["headline"], "Kritik")

            # 4. Stale cached SMART (48h old) -> Doğrulanamadı card + partial coverage!
            stale_snap = json.loads(json.dumps(base_snap))
            old_ts = now_ts - 48 * 3600
            stale_snap["smart"]["measured_at_epoch"] = old_ts
            stale_snap["smart"]["devices"][0]["smart_updated_epoch"] = old_ts
            h_stale, _ = g.build_ui_cards(stale_snap, [], thr)
            sto_s = next(c for c in h_stale if c["id"] == "storage")
            self.assertEqual(sto_s["status"], "partial")
            self.assertEqual(sto_s["status_tr"], "Doğrulanamadı")
            self.assertEqual(sto_s["headline"], "Doğrulanamadı")
            cov = g._build_monitoring_coverage(stale_snap)
            smart_cov = next(r for r in cov if "SMART" in r["area"])
            self.assertFalse(smart_cov["available"])
            self.assertIn("Doğrulanamadı", smart_cov["status"])

    def test_real_hardware_storage_health_and_chat_summary(self):
        sh = collect_storage_health()
        self.assertTrue(sh.get("available"))
        sm = read_smart_status()
        ops = SystemOpsService()
        res = ops.inspect_storage_health()
        self.assertTrue(res["ok"])
        self.assertIn("SSD Sağlık Durumu:", res["summary"])
        self.assertIn("Tahmini aşınma:", res["summary"])
        self.assertIn("SSD sağlığı:", res["spoken_text"])
        _assert_no_forbidden_lifespan_text(self, res["summary"])
        _assert_no_forbidden_lifespan_text(self, res["spoken_text"])
        _assert_no_forbidden_lifespan_text(self, sm.get("note_tr", ""))
        if sm.get("available"):
            ev = evaluate_smart_payload(sm)
            self.assertIn(ev["status_tr"], ("Sağlıklı", "Dikkat Gerekiyor", "Kritik", "Doğrulanamadı"))


if __name__ == "__main__":
    unittest.main()
