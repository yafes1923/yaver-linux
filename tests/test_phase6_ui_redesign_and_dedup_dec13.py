"""Regression tests for Phase 6 Health/Security/Automation structured views and semantic deduplication."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.automation_summary import presentation
from yaver_linux.agent.guardian import GuardianService


class AutomationSemanticDedupTests(unittest.TestCase):
    def test_semantically_duplicate_turkish_stories_are_merged_with_extra_source(self):
        items = [
            {
                "source_index": 1,
                "url": "https://example.com/firefox-146-bugs",
                "title": "Mozilla finds 146 Firefox bugs with AI",
                "published": "2026-12-12",
                "snippet": "...",
                "image_url": "",
            },
            {
                "source_index": 2,
                "url": "https://news.example.org/mozilla-ai-firefox-146",
                "title": "Firefox AI audit uncovers 146 defects",
                "published": "2026-12-12",
                "snippet": "...",
                "image_url": "https://cdn.example.org/firefox.jpg",
            },
            {
                "source_index": 3,
                "url": "https://kde.org/announcements/plasma-6-8/",
                "title": "KDE Plasma 6.8 released",
                "published": "2026-12-11",
                "snippet": "...",
                "image_url": "",
            },
        ]
        summary = (
            "[1] Mozilla yapay zekâ taramasıyla Firefox'ta 146 güvenlik açığı tespit etti.\n"
            "[2] Yapay zekâ destekli taramada Firefox'ta 146 güvenlik hatası bulundu.\n"
            "[3] KDE Plasma 6.8 sürümü yeni Wayland iyileştirmeleriyle yayımlandı."
        )
        cards, caption = presentation(items, summary)
        self.assertEqual(caption, "")
        self.assertEqual(len(cards), 2)
        self.assertIn("news.example.org", cards[0]["extra_sources"])
        self.assertEqual(cards[0]["image_url"], "https://cdn.example.org/firefox.jpg")
        self.assertEqual(cards[1]["source_domain"], "kde.org")

    def test_campaign_items_strip_raw_appid_clutter(self):
        items = [
            {
                "source_index": 1,
                "url": "https://store.steampowered.com/app/123456/",
                "title": "Örnek Oyun (AppID 123456)",
                "snippet": "AppID: 123456 · Kalıcı ücretsiz",
                "item_type": "permanent_free",
                "item_type_label_tr": "Ana Oyun · Kalıcı Ücretsiz",
            }
        ]
        cards, _ = presentation(items, "")
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["title"], "Örnek Oyun")
        self.assertNotIn("AppID", cards[0]["snippet"])


class GuardianCardStructuredViewTests(unittest.TestCase):
    def test_all_12_cards_expose_structured_views_without_meaningless_count_charts(self):
        with tempfile.TemporaryDirectory() as td:
            svc = GuardianService(Path(td))
            try:
                snap = {
                    "collected_at": "2026-12-13T12:00:00Z",
                    "cpu_percent": 18.0,
                    "ram_total_gib": 16.0,
                    "ram_used_gib": 5.5,
                    "ram_available_gib": 10.5,
                    "ram_avail_pct": 65.6,
                    "swap_percent": 0.0,
                    "disk_root_pct": 33.4,
                    "disk_root_total_gib": 927.5,
                    "disk_root_used_gib": 310.0,
                    "disk_root_free_gib": 617.5,
                    "top_processes": [{"name": "firefox", "pid": 1234, "cpu_pct": 4.2, "ram_mib": 420.0}],
                    "psi": {"cpu": {"some_avg60": 0.2}, "memory": {"full_avg60": 0.0}, "io": {"full_avg60": 0.1}},
                    "temps": {"available": True, "cpu_c": 54.0, "gpu_edge_c": 41.0, "gpu_junction_c": 45.0, "nvme_c": 36.0, "ddr_ram_c": 32.5, "gpu_fan_rpm": 0, "gpu_power_w": 17.0},
                    "hw_profile": {"cpu_model": "Ryzen 5 7500F", "gpu_model": "RX 9060 XT", "nvme_model": "Kingston NVMe"},
                    "hw_thresholds": {"cpu_temp_warn_c": 85.0, "cpu_temp_crit_c": 95.0, "gpu_edge_warn_c": 85.0, "gpu_edge_crit_c": 95.0, "gpu_junction_crit_c": 105.0, "nvme_temp_warn_c": 70.0, "nvme_temp_crit_c": 80.0},
                    "gpu": {"busy_percent": 5.0},
                    "smart": {"available": False, "devices": [], "udisks_drives": []},
                    "failed_services": {"system": [], "user": []},
                    "listeners": [{"port": 27036, "public": True, "proc_name": "steam", "known_service": "Steam", "legitimate": True, "suspicious": False, "origin_class": "known"}],
                    "journal": {"available": True, "oom_events": [], "amdgpu_errors": [], "kwin_errors": [], "auth_failures": [], "crashes": [], "crash_records": [], "other_errors": 0},
                    "persistence": {"autostart_files": [], "user_systemd_units": [], "sensitive_metadata": {}},
                    "jarvis_pss_mib": 320.0,
                    "jarvis_procs": 2,
                    "vulnerabilities": {"available": True, "advisory_fresh": True, "arch_tracked_count": 1200, "cachyos_specific_count": 42, "untracked_packages": ["linux-cachyos"], "matched": []},
                }
                health_cards, sec_cards = svc.build_ui_cards(snap, [], snap["hw_thresholds"])
                by_id = {c["id"]: c for c in health_cards + sec_cards}
                for cid, card in by_id.items():
                    self.assertNotIn("chart", card, f"Meaningless progress bar chart still present on {cid}")
                    self.assertIn("view", card, f"Structured view missing on {cid}")
                self.assertEqual(len(by_id["thermal"]["view"]["tiles"]), 4)
                self.assertEqual(by_id["thermal"]["view"]["history_cpu"], [])  # never fabricate fake history!
                self.assertEqual(len(by_id["realtime"]["view"]["modules"]), 4)
                self.assertEqual(len(by_id["realtime"]["view"]["counters"]), 3)
                self.assertIn("izler", by_id["privacy"]["view"]["monitoring_note"].lower())
                self.assertEqual(len(by_id["network"]["view"]["ports"]), 1)
                self.assertEqual(by_id["vulnerabilities"]["view"]["tracked_count"], 1200)
                self.assertTrue(svc.build_investigation_prompt_for_card("stability"))
            finally:
                svc.close()


if __name__ == "__main__":
    unittest.main()
