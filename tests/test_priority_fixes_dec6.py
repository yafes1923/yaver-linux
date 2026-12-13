"""Focused regression tests for Priorities 1-5 (2026-12-06)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.automation import run_due_jobs_cli
from yaver_linux.agent.guardian import GuardianService, read_smart_status
from yaver_linux.agent.web_research import WebResearchToolService
from yaver_linux.component_updates import CATALOG, ComponentUpdates, _non_updatable_reason_tr
from yaver_linux.preferences import Preferences
from yaver_linux.providers.codex import CodexProvider
from yaver_linux.system_info import _read_udisks_nvme_smart_attrs
from yaver_linux.venv_updater import assess_venv_compatibility


class Priority1SessionPersistenceTests(unittest.TestCase):
    def test_codex_attempts_silent_token_refresh_before_requesting_manual_login(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        _ = app
        p = CodexProvider()
        p.secret_socket = "/tmp/fake-secret-socket"
        p.authenticated = False
        sent = []
        p._request = lambda method, params, handler=None: sent.append((method, params))
        # Simulate account/read(refreshToken=False) returning unauthenticated while keyring proxy is active
        p._account({"account": None, "requiresOpenaiAuth": True})
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "account/read")
        self.assertEqual(sent[0][1], {"refreshToken": True})
        self.assertTrue(p._refresh_attempted)
        # If the silent refresh ALSO returns unauthenticated, only then request manual login
        p._account({"account": None, "requiresOpenaiAuth": True})
        self.assertEqual(len(sent), 1)
        self.assertFalse(p.authenticated)

    def test_hibernated_codex_state_never_claims_logged_out(self):
        from yaver_linux.controller import Controller
        app = QCoreApplication.instance() or QCoreApplication([])
        _ = app
        with TemporaryDirectory(prefix="jarvis-p1-") as td:
            c = Controller(Path(td), auto_connect=False)
            try:
                c.preferences.set(
                    accountProfiles={
                        "codex": {
                            "email": "user@example.com",
                            "name": "Test User",
                            "plan": "Plus",
                            "verified": True,
                        }
                    }
                )
                c._chat_provider = "codex"
                c._authenticated = False
                c._provider_deferred = True
                c._hibernated_provider = "codex"
                self.assertTrue(c.providerHibernated)
                self.assertEqual(c.providerConnectionState, "hibernated")
                self.assertEqual(c.providerHealthState, "hibernated")
                self.assertNotIn("Oturum açılmadı", c.accountDisplayTitle)
                self.assertIn("Test User", c.accountDisplayTitle)
                self.assertIn("Uykuda", c.providerHealthLabel)
            finally:
                c.close()


class Priority2ResearchAndSchedulerTests(unittest.TestCase):
    def test_web_research_handles_stale_pref_flags_and_falls_back_cleanly(self):
        prefs = {
            "searchProvider": "brave",
            "braveConfigured": True,
            "serperConfigured": True,
            "exaConfigured": True,
            "tavilyConfigured": True,
        }
        svc = WebResearchToolService(preferences_getter=lambda: prefs)
        with patch.object(svc, "_has_stored_secret", return_value=False):
            _prov, _ep, cfg = svc._active_search_config()
            self.assertFalse(cfg["configured"])
            self.assertFalse(cfg["serper_configured"])
            self.assertFalse(cfg["exa_configured"])
            self.assertFalse(cfg["tavily_configured"])

    def test_steam_free_research_uses_zero_cost_official_store_fast_path(self):
        svc = WebResearchToolService(preferences_getter=lambda: {"searchProvider": "auto"})
        fake_hits = [
            {
                "title": "Demo Free Game",
                "url": "https://store.steampowered.com/app/12345/Demo_Free_Game/",
                "snippet": "%100 indirimle ücretsiz",
                "provider": "Steam Mağazası (resmî)",
                "published_at": "",
            }
        ]
        with patch("yaver_linux.network.public_search.search_steam_store_official", return_value=fake_hits):
            res = svc.web_search({"query": "Steam ücretsiz oyun kampanyaları", "max_results": 5})
            self.assertTrue(res["ok"])
            self.assertIn("Steam", res["provider"])
            self.assertEqual(len(res["results"]), 1)
            self.assertIn("store.steampowered.com/app/12345", res["results"][0]["url"])

    def test_run_due_jobs_cli_resolves_profile_and_actions_dirs(self):
        with TemporaryDirectory(prefix="jarvis-p2-cli-") as td:
            root = Path(td)
            prefs = Preferences(root)
            prefs.set(searchProvider="auto")
            (root / "actions").mkdir(parents=True, exist_ok=True)
            rc = run_due_jobs_cli(root)
            self.assertEqual(rc, 0)


class Priority3ComponentUpdatesTests(unittest.TestCase):
    def test_every_catalog_component_has_specific_turkish_purpose(self):
        for comp in CATALOG:
            self.assertTrue(comp.purpose and len(comp.purpose) >= 8, f"Missing purpose for {comp.id}")
            self.assertNotEqual(comp.purpose, "Yaver Python bağımlılığı", f"Generic purpose left on {comp.id}")

    def test_non_updatable_reasons_explain_why_and_what_user_can_do(self):
        r_pac = _non_updatable_reason_tr("system_pacman", "pacman", "3.14.0", "python")
        self.assertIn("Yazılım Bilgileri", r_pac)
        self.assertIn("pacman -Syu", r_pac)
        r_cli = _non_updatable_reason_tr("external_cli", "AUR / yerel pacman", "0.1.0", "codex")
        self.assertIn("güncelleyebilirsiniz", r_cli)

    def test_pocket_tts_compatibility_detects_real_dependent_pin_conflict(self):
        pocket_py = Path.home() / "Projects/pocket-tts-test/.venv/bin/python"
        if not pocket_py.is_file():
            self.skipTest("Pocket TTS separate venv not present on host")
        compat = assess_venv_compatibility("pocket-tts", "3.3.0", "4.0.1", python_exe=pocket_py)
        self.assertFalse(compat["eligible"])
        self.assertEqual(compat["tier"], "blocked_compat")
        self.assertIn("pocket-tts-turkish", compat["reason_tr"])
        # Within compatible range (e.g. 3.2.0 -> 3.3.0), pocket-tts IS eligible!
        compat_ok = assess_venv_compatibility("pocket-tts", "3.2.0", "3.3.0", python_exe=pocket_py)
        self.assertTrue(compat_ok["eligible"])
        self.assertFalse(compat_ok["auto_eligible"])


class Priority4And5HealthSecurityQuarantineTests(unittest.TestCase):
    def test_udisks_nvme_smart_parser_extracts_wear_and_spare_without_serial(self):
        sample = (
            'a{sv} 15 "avail_spare" y 100 "spare_thresh" y 10 "percent_used" y 1 '
            '"total_data_written" t 5344489472000 "unsafe_shutdowns" t 16 "media_errors" t 0'
        )
        with patch("yaver_linux.system_info._run_readonly_cmd", return_value=(True, sample)):
            attrs = _read_udisks_nvme_smart_attrs("/org/freedesktop/UDisks2/drives/TEST_DRIVE")
            self.assertEqual(attrs["percent_used"], 1)
            self.assertEqual(attrs["avail_spare"], 100)
            self.assertEqual(attrs["media_errors"], 0)
            self.assertEqual(attrs["unsafe_shutdowns"], 16)

    def test_exited_process_security_alert_is_never_marked_resolved(self):
        with TemporaryDirectory(prefix="jarvis-p5-exited-") as td:
            g = GuardianService(Path(td))
            g.ingest_realtime_finding({
                "rule_id": "realtime_password_access",
                "severity": "critical",
                "title_tr": "Parola kasasına doğrulanmayan erişim",
                "measurements_tr": "Bilinmeyen süreç (PID 999999) parola deposuna erişti",
                "evidence": {"target_name": "kdewallet.kwl", "tag": "kwallet", "accessors": [{"pid": 999999, "name": "suspicious_bin"}]},
            })
            active = g.list_issues("active")
            self.assertEqual(len(active), 1)
            key = active[0]["key"]
            res = g.remediate_issue(key, approved=True)
            self.assertEqual(res["status"], "guided")
            self.assertIn("çözüldü sayılmadı", res["title_tr"].lower())
            # Must STILL be active, NOT resolved!
            self.assertEqual(len(g.list_issues("active")), 1)
            self.assertEqual(len(g.list_issues("resolved")), 0)

    def test_quarantine_full_lifecycle_isolate_restore_and_confirmed_delete(self):
        with TemporaryDirectory(prefix="jarvis-p5-quar-") as td:
            rt = Path(td)
            g = GuardianService(rt)
            sample = rt / "harmless_test_autostart.desktop"
            sample.write_text("[Desktop Entry]\nName=Test\n", encoding="utf-8")
            g.ingest_realtime_finding({
                "rule_id": "realtime_persistence_event",
                "severity": "high",
                "title_tr": "Yeni otomatik başlatma dosyası",
                "measurements_tr": f"Yeni dosya: {sample.name}",
                "evidence": {"target": str(sample), "target_name": sample.name},
            })
            key = g.list_issues("active")[0]["key"]
            # Step 1: Preview requires approval
            r_prev = g.remediate_issue(key, approved=False)
            self.assertEqual(r_prev["status"], "needs_approval")
            self.assertTrue(sample.is_file())
            # Step 2: Approved quarantine moves & verifies on disk
            r_q = g.remediate_issue(key, approved=True)
            self.assertEqual(r_q["status"], "resolved")
            self.assertTrue(r_q["verified"])
            self.assertFalse(sample.exists())
            items = g.list_quarantine_items()
            self.assertEqual(len(items), 1)
            qid = items[0]["id"]
            self.assertEqual(items[0]["status"], "quarantined")
            self.assertEqual(items[0]["original_path"], str(sample))
            self.assertTrue(items[0]["can_restore"])
            self.assertTrue(items[0]["can_delete"])
            # Step 3: Delete without confirmation is refused
            r_no = g.delete_quarantine_item(qid, confirmed=False)
            self.assertFalse(r_no["ok"])
            self.assertTrue(r_no.get("needs_confirmation"))
            # Step 4: Restore puts file back on disk & updates manifest
            r_rest = g.restore_quarantine_item(qid)
            self.assertTrue(r_rest["ok"])
            self.assertTrue(sample.is_file())
            self.assertEqual(g.list_quarantine_items()[0]["status"], "restored")
            # Step 5: Re-quarantine & explicitly confirmed permanent deletion removes file on disk
            g.ingest_realtime_finding({
                "rule_id": "realtime_persistence_event",
                "severity": "high",
                "title_tr": "Yeni otomatik başlatma dosyası",
                "measurements_tr": f"Yeni dosya: {sample.name}",
                "evidence": {"target": str(sample), "target_name": sample.name},
            })
            r_q2 = g.remediate_issue(g.list_issues("active")[0]["key"], approved=True)
            qid2 = r_q2["rollback_data"]["quarantine_id"]
            q_file_path = Path(next(x for x in g.list_quarantine_items() if x["id"] == qid2)["quarantined_path"])
            self.assertTrue(q_file_path.is_file())
            r_del = g.delete_quarantine_item(qid2, confirmed=True)
            self.assertTrue(r_del["ok"])
            self.assertFalse(q_file_path.exists())
            self.assertEqual(next(x for x in g.list_quarantine_items() if x["id"] == qid2)["status"], "deleted")


if __name__ == "__main__":
    unittest.main()
