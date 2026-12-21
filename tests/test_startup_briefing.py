"""Focused tests for Smart Startup Briefing, Guardian background critical vuln alerts, and VAD sensitivity."""
from __future__ import annotations

from datetime import datetime
import math
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from yaver_linux.agent.guardian import (
    GuardianService,
    check_arch_package_vulnerabilities,
    classify_vulnerability_status,
)
from yaver_linux.agent.startup_briefing import (
    StartupBriefingService,
    evaluate_boot_against_baseline,
)
from yaver_linux.audio.vad import VoiceDetector

IST = ZoneInfo("Europe/Istanbul")


def _sine_pcm(amp: float, duration_ms: int = 300, freq: float = 220.0, rate: int = 16000) -> bytes:
    n = int(rate * duration_ms / 1000)
    samples = [int(max(-1.0, min(1.0, amp * math.sin(2.0 * math.pi * freq * i / rate))) * 32767) for i in range(n)]
    return struct.pack("<" + "h" * n, *samples)


def _base_overrides() -> dict:
    return {
        "weather": {
            "available": True, "stale": False, "unconfigured": False, "location": "Palandöken, Erzurum",
            "temp_c": -2.0, "min_c": -6.0, "max_c": 2.0,
            "condition_tr": "parçalı bulutlu", "warning_tr": "",
        },
        "news": {"available": True, "stale": False, "age_hours": 0.5, "quiet_day": True, "items": []},
        "guardian_scan": {"findings": [], "coverage_pct": 100, "unavailable_checks": []},
        "vulnerabilities": {
            "available": True, "advisory_fresh": True, "advisory_age_hours": 0.2,
            "installed_count": 900, "arch_tracked_count": 900, "cachyos_specific_count": 0,
            "matched": [], "unaffected_critical": [],
        },
        "boot": {"available": True, "boot_id": "boot-normal-1", "total_s": 13.4, "slow_services": []},
        "boot_history": [
            {"boot_id": "b1", "total_s": 12.8},
            {"boot_id": "b2", "total_s": 13.5},
            {"boot_id": "b3", "total_s": 13.2},
        ],
        "updates": {"available": True, "total_count": 0, "security_packages": [], "sample_packages": []},
        "tasks": [
            {"id": "t_old", "title": "Süresi geçmiş görev", "due_local": "08:00", "status": "completed"},
            {"id": "t1", "title": "Haftalık yedekleme kontrolü", "due_local": "18:00", "status": "scheduled"},
        ],
        "state": {},
    }


class StartupBriefingAndGuardianTests(unittest.TestCase):
    def test_manual_preview_does_not_consume_automatic_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = StartupBriefingService(Path(tmp))
            now = datetime(2026, 12, 21, 11, 30, tzinfo=IST)
            prefs = {"enabled": True, "frequency": "once_daily"}
            inputs = _base_overrides()
            del inputs["state"]
            preview = service.run_briefing(prefs, now_dt=now, force=True, allow_network=False, overrides=inputs)
            self.assertTrue(preview["delivered"])
            self.assertEqual(service._load_state(), {})
            automatic = service.run_briefing(prefs, now_dt=now, allow_network=False, overrides=inputs)
            self.assertTrue(automatic["delivered"])
            repeated = service.run_briefing(prefs, now_dt=now, allow_network=False, overrides=inputs)
            self.assertTrue(repeated["suppressed"])

    def test_nine_controlled_scenarios(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc = StartupBriefingService(Path(tmp))
            prefs = {
                "enabled": True, "user_name": "Enes", "frequency": "once_daily",
                "weather": True, "news": True, "security": True,
                "system_health": True, "updates": True, "tasks": True, "spoken": True,
            }
            morning = datetime(2026, 12, 3, 9, 15, tzinfo=IST)
            evening = datetime(2026, 12, 3, 20, 30, tzinfo=IST)

            # 1. Normal system and quiet news day (check natural spoken constraints too!)
            r1 = svc.run_briefing(prefs, now_dt=morning, overrides=_base_overrides())
            self.assertTrue(r1["delivered"])
            self.assertIn("Günaydın Enes", r1["spoken_tr"])
            self.assertIn("İzlenen sistem kontrolleri normal.", r1["spoken_tr"])
            self.assertIn("Erzurum Palandöken'de", r1["spoken_tr"])
            self.assertNotIn("Güvenlik:", r1["spoken_tr"])
            self.assertNotIn("Sistem Sağlığı:", r1["spoken_tr"])
            self.assertNotIn("13.4", r1["spoken_tr"])
            self.assertNotIn("Süresi geçmiş görev", r1["text_tr"])
            self.assertNotIn("İstanbul", r1["text_tr"])
            self.assertTrue(r1["coverage_complete"])

            # Verify collect_weather_brief NEVER silently defaults to Istanbul when unconfigured
            from yaver_linux.agent.startup_briefing import collect_weather_brief
            w_empty = collect_weather_brief("", weather_place=None, allow_network=False)
            self.assertTrue(w_empty["unconfigured"])
            self.assertEqual(w_empty["location"], "")

            # 2. Major breaking news
            ov2 = _base_overrides()
            ov2["news"] = {
                "available": True, "stale": False, "age_hours": 0.1, "quiet_day": False,
                "items": [{
                    "headline": "Merkez Bankası olağanüstü toplantı sonrası yeni faiz kararını açıkladı",
                    "source": "TRT Haber", "breaking": True,
                }],
            }
            r2 = svc.run_briefing(prefs, now_dt=morning, overrides=ov2)
            self.assertIn("Öne Çıkan Gündem:", r2["text_tr"])
            self.assertIn("Merkez Bankası", r2["text_tr"])

            # 3. Critical vulnerability NOT affecting the system
            ov3 = _base_overrides()
            ov3["vulnerabilities"] = check_arch_package_vulnerabilities(
                Path(tmp) / "adv.json",
                allow_network=False,
                installed_override={"openssl": "3.4.0-1", "glibc": "2.40-1"},
                advisories_override=[{
                    "name": "AVG-9901", "status": "fixed", "severity": "Critical",
                    "packages": ["openssh"], "fixed": "9.9p1-2", "issues": ["CVE-2026-10001"],
                }],
            )
            r3 = svc.run_briefing(prefs, now_dt=morning, overrides=ov3)
            self.assertFalse(r3["has_critical"])
            self.assertIn("etkilemiyor", r3["text_tr"])
            self.assertIn("OpenSSH", r3["spoken_tr"])
            self.assertIn("CVE-2026-10001", r3["text_tr"])

            # 4. Critical vulnerability AFFECTING the system
            ov4 = _base_overrides()
            ov4["vulnerabilities"] = check_arch_package_vulnerabilities(
                Path(tmp) / "adv.json",
                allow_network=False,
                installed_override={"openssl": "3.3.1-1"},
                advisories_override=[{
                    "name": "AVG-9902", "status": "fixed", "severity": "Critical",
                    "packages": ["openssl"], "fixed": "3.4.0-1", "issues": ["CVE-2026-20002"],
                }],
            )
            r4 = svc.run_briefing(prefs, now_dt=morning, overrides=ov4)
            self.assertTrue(r4["has_critical"])
            self.assertIn("openssl", r4["text_tr"])
            self.assertIn("tam sistem güncellemesi", r4["text_tr"])
            self.assertIn("tam sistem güncellemesi", r4["spoken_tr"])
            self.assertNotIn("CVE-2026-20002", r4["spoken_tr"])
            self.assertNotIn("3.3.1-1", r4["spoken_tr"])
            self.assertNotIn("3.4.0-1", r4["spoken_tr"])

            # 5. Abnormally slow boot
            ov5 = _base_overrides()
            ov5["boot"] = {
                "available": True, "boot_id": "boot-slow-1", "total_s": 42.6,
                "slow_services": [{"unit": "NetworkManager-wait-online.service", "seconds": 18.4}],
            }
            r5 = svc.run_briefing(prefs, now_dt=morning, overrides=ov5)
            self.assertIn("42.6 saniyede", r5["text_tr"])
            self.assertIn("43 saniyede", r5["spoken_tr"])
            self.assertIn("uzun süren adımlar arasında", r5["spoken_tr"])
            self.assertIn("NetworkManager-wait-online.service", r5["text_tr"])

            # 6. Hardware or service problems
            ov6 = _base_overrides()
            ov6["guardian_scan"] = {
                "coverage_pct": 100, "unavailable_checks": [],
                "findings": [{
                    "rule_id": "systemd_failed_services", "severity": "high",
                    "title_tr": "Başarısız systemd servisi algılandı",
                    "measurements_tr": "2 servis hatalı: bluetooth.service, docker.service",
                    "immediate_action_needed": False,
                }],
            }
            r6 = svc.run_briefing(prefs, now_dt=morning, overrides=ov6)
            self.assertIn("Sistem ve Donanım:", r6["text_tr"])
            self.assertIn("bluetooth.service", r6["text_tr"])

            # 7. Unavailable or stale data (must NEVER claim full system health)
            ov7 = _base_overrides()
            ov7["weather"] = {"available": False, "stale": True}
            ov7["news"] = {"available": True, "stale": True, "age_hours": 30.0, "items": []}
            ov7["vulnerabilities"] = {
                "available": False, "advisory_fresh": False, "matched": [],
                "note_tr": "Çevrimdışı: Arch güvenlik takipçisine erişilemedi.",
            }
            ov7["guardian_scan"] = {
                "coverage_pct": 57,
                "findings": [],
                "unavailable_checks": [{"area": "SSD / NVMe SMART", "status": "Kısmi (Ayrıcalık Gerekir)"}],
            }
            r7 = svc.run_briefing(prefs, now_dt=morning, overrides=ov7)
            self.assertFalse(r7["coverage_complete"])
            self.assertIn("tamamen güvenli olduğu iddia edilemez", r7["text_tr"])
            self.assertIn("tam sistem sağlığı doğrulanamadı", r7["text_tr"])

            # 8. Repeated startup on the same day (suppressed when no new critical alert)
            ov8 = _base_overrides()
            ov8["state"] = {"last_date": "2026-12-03", "last_bucket": "daily", "last_alert_fingerprints": []}
            r8 = svc.run_briefing(prefs, now_dt=morning, overrides=ov8)
            self.assertFalse(r8["delivered"])
            self.assertTrue(r8["suppressed"])

            # 9. Morning and evening greetings
            prefs_me = dict(prefs, frequency="morning_and_evening")
            r9_m = svc.run_briefing(prefs_me, now_dt=morning, overrides=_base_overrides())
            ov9_e = _base_overrides()
            ov9_e["state"] = {"last_date": "2026-12-03", "last_bucket": "morning", "variant_idx": 1}
            r9_e = svc.run_briefing(prefs_me, now_dt=evening, overrides=ov9_e)
            self.assertIn("Günaydın", r9_m["text_tr"])
            self.assertIn("İyi akşamlar", r9_e["text_tr"])
            self.assertIn("18:00", r9_m["spoken_tr"])
            self.assertNotIn("18:00", r9_e["spoken_tr"])
            self.assertNotIn("yedekleme", r9_e["spoken_tr"])

    def test_guardian_background_critical_vulnerability_immediate_and_deduplicated(self):
        with tempfile.TemporaryDirectory() as tmp:
            alerts = []
            g = GuardianService(Path(tmp), on_alert=lambda f, crit: alerts.append((f, crit)))
            vulns = check_arch_package_vulnerabilities(
                Path(tmp) / "adv.json",
                allow_network=False,
                installed_override={"curl": "8.9.0-1"},
                advisories_override=[{
                    "name": "AVG-8801", "status": "fixed", "severity": "Critical",
                    "packages": ["curl"], "fixed": "8.10.1-1", "issues": ["CVE-2026-88001"],
                }],
            )
            snap = {
                "collected_at": "2026-12-03T10:00:00+00:00",
                "cpu_percent": 10.0, "ram_total_gib": 32.0, "ram_available_gib": 24.0, "ram_avail_pct": 75.0,
                "swap_percent": 0.0, "disk_root_pct": 40.0, "disk_root_free_gib": 300.0,
                "psi": {}, "temps": {"available": True, "cpu_c": 45.0}, "gpu": {"available": True},
                "smart": {"available": True}, "ssd_io": {"available": True}, "ssd_latency_ms": 1.0,
                "workload": {"gaming": True}, "failed_services": [], "listeners": [],
                "journal": {"available": True}, "persistence": {}, "jarvis_pss_mib": 150.0, "jarvis_procs": 2,
                "vulnerabilities": vulns,
            }
            # First background scan: notifies immediately even while gaming=True!
            g.run_scan(manual=False, snapshot_override=snap)
            self.assertEqual(len(alerts), 1)
            self.assertTrue(alerts[0][1])  # is_crit == True
            self.assertEqual(alerts[0][0]["severity"], "critical")

            # Second background scan with SAME critical vulnerability: deduplicated (no spam)
            g.run_scan(manual=False, snapshot_override=snap)
            self.assertEqual(len(alerts), 1)

            # Third background scan with a BRAND-NEW critical vulnerability: alerts immediately!
            vulns2 = check_arch_package_vulnerabilities(
                Path(tmp) / "adv.json",
                allow_network=False,
                installed_override={"curl": "8.9.0-1", "sudo": "1.9.15-1"},
                advisories_override=[
                    {"name": "AVG-8801", "status": "fixed", "severity": "Critical", "packages": ["curl"], "fixed": "8.10.1-1", "issues": ["CVE-2026-88001"]},
                    {"name": "AVG-8802", "status": "fixed", "severity": "Critical", "packages": ["sudo"], "fixed": "1.9.16-1", "issues": ["CVE-2026-88002"]},
                ],
            )
            snap2 = dict(snap, vulnerabilities=vulns2)
            g.run_scan(manual=False, snapshot_override=snap2)
            self.assertEqual(len(alerts), 2)

    def test_vad_rejects_faint_ambient_noise_while_capturing_quiet_speech(self):
        # 1. Faint ambient noise (RMS ~0.003, weak Silero prob 0.48) must NOT trigger recording
        fake_silero_amb = MagicMock()
        fake_silero_amb.available = True
        fake_silero_amb.feed_pcm.return_value = [(0.48, 0.0030)]
        det = VoiceDetector(threshold=0.018, silence_ms=600, automatic=True, use_silero=False)
        det._silero = fake_silero_amb
        det.feed(_sine_pcm(0.004, duration_ms=300))
        self.assertEqual(det.voiced, 0)

        # 2. Genuine quiet speech (RMS ~0.006+, sustained Silero prob 0.80) IS captured cleanly
        fake_silero_sp = MagicMock()
        fake_silero_sp.available = True
        fake_silero_sp.feed_pcm.return_value = [(0.80, 0.0065)]
        det2 = VoiceDetector(threshold=0.018, silence_ms=600, automatic=True, use_silero=False)
        det2._silero = fake_silero_sp
        det2.feed(_sine_pcm(0.008, duration_ms=300))
        self.assertGreaterEqual(det2.voiced, 10)


if __name__ == "__main__":
    unittest.main()
