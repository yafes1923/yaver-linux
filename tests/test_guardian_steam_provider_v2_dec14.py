"""Muhafız inceleme/kalıcılık, Steam izleyici/otomasyon ve sağlayıcı kurtarma testleri (2026-12-14)."""
from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from yaver_linux.agent.automation import current_results
from yaver_linux.agent.guardian import GuardianService, _issue_key_for
from yaver_linux.agent.guardian_alerts import build_jarvis_investigation_prompt
from yaver_linux.agent.guardian_scanner import RansomwareBurstTracker
from yaver_linux.providers.fallback import is_codex_quota_exhausted


class GuardianSteamProviderV2Tests(unittest.TestCase):
    def test_investigation_prompt_includes_target_and_port_and_triggers_ai(self):
        issue = {
            "key": "new_listening_port",
            "rule_id": "new_listening_port",
            "domain": "security",
            "severity": "warning",
            "title_tr": "Yeni dinleyen port algılandı",
            "measurements_tr": "TCP 9444 dinliyor",
            "evidence": {"port": 9444, "path": "/tmp/test-app", "unit": "demo.service"},
        }
        prompt = build_jarvis_investigation_prompt(issue)
        self.assertIn("9444", prompt)
        self.assertIn("demo.service", prompt)
        self.assertIn("kök neden", prompt.casefold())

    def test_malware_issue_keys_are_distinct_per_file(self):
        k1 = _issue_key_for("malware_eicar_test", {"path": "/tmp/a.com"})
        k2 = _issue_key_for("malware_eicar_test", {"path": "/tmp/b.com"})
        self.assertNotEqual(k1, k2)
        self.assertTrue(k1.startswith("malware_eicar_test:"))

    def test_guardian_card_investigation_covers_all_security_cards_and_quarantine(self):
        with tempfile.TemporaryDirectory() as td:
            g = GuardianService(Path(td))
            for cid in ("suspicious_apps", "network", "integrity", "vulnerabilities", "realtime", "privacy"):
                prompt = g.build_investigation_prompt_for_card(cid)
                self.assertTrue(len(prompt) > 30, cid)
                self.assertTrue(
                    any(k in prompt.casefold() for k in ("kök neden", "doğrula", "kanıtıyla açıkla")),
                    f"Prompt for {cid} should bypass local zero-AI shortcut: {prompt}",
                )
            # Quarantine item investigation uses list_quarantine_items cleanly
            self.assertEqual(g.build_investigation_prompt_for_quarantine("nonexistent-q-id"), "")
            g.close()

    def test_ransomware_burst_tracker_ignores_common_media_and_office_files(self):
        with tempfile.TemporaryDirectory() as td:
            tracker = RansomwareBurstTracker(window_s=10.0, burst_threshold=5)
            # High-entropy random bytes in .webp / .pdf / .docx should not raise false ransomware burst
            import os
            for idx in range(8):
                ext = (".webp", ".pdf", ".docx", ".jpeg", ".mp3")[idx % 5]
                fp = Path(td) / f"file_{idx}{ext}"
                fp.write_bytes(os.urandom(2048))
                self.assertIsNone(tracker.record_write(fp, now=1000.0 + idx * 0.1))

    def test_current_results_preserves_valid_steam_cdn_image_and_defaults_to_header(self):
        items = [
            {
                "title": "Steam Ücretsiz Promosyon: Game A",
                "url": "https://store.steampowered.com/app/4355450/",
                "image_url": "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/4355450/abc123/capsule_sm_120.jpg",
            },
            {
                "title": "Steam Ücretsiz Promosyon: Game B",
                "url": "https://store.steampowered.com/app/42/",
                "image_url": "",
            },
        ]
        res = current_results(items)
        self.assertEqual(res[0]["image_url"], items[0]["image_url"])
        self.assertTrue(res[1]["image_url"].endswith("/42/header.jpg"))

    def test_codex_quota_exhausted_respects_reset_expiry_avoiding_deadlock(self):
        now = time.time()
        expired = SimpleNamespace(failure_category="model_quota", _quota_exhausted=True, _quota_reset_at=now - 5.0)
        exhausted, _ = is_codex_quota_exhausted(expired, now=now)
        self.assertFalse(exhausted)

        active = SimpleNamespace(failure_category="model_quota", _quota_exhausted=True, _quota_reset_at=now + 300.0)
        exhausted2, _ = is_codex_quota_exhausted(active, now=now)
        self.assertTrue(exhausted2)


if __name__ == "__main__":
    unittest.main()
