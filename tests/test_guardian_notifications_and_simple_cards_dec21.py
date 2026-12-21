"""Bölüm 5 & Bölüm 6 Muhafız regresyon testleri (2026-12-21):
- Bölüm 5: Dinamik sade kart (`simple_card`), 8 durumsal öneri, salt-okunur `pacman -Qi` bağımlılık
  ve temel sistem paketi koruması, meşru CVE paketinin asla zararlı/karantina sayılmaması,
  aktif vs yedek çekirdek ayrımı, "Bilinen açık yok" vs "tamamen güvenli" ayrımı,
  `guardian.inspect_report(auto_collect_all=True)` (<6000 krk) ve `cache_freshness`,
  UI <-> sohbet birebir paket sayısı eşitliği.
- Bölüm 6: `GuardianNotificationTracker` (`0o600` kalıcı durum), yeni doğrulanmış güvenlik
  bulgusu + düzeltme yayımlandı (`fix_available: False -> True` & bekleyen `confirmed_security_fix`),
  dedup + yeniden başlatma sonrası tekrar etmeme, sessiz saat (`23:00–08:00`) ve oyun modu
  erteleme/iletim + kritik olay kaybolmama, `category="security_alert"` & `route_page="security"` &
  `route_detail`, kapalı GUI'de `guardian_daemon` üzerinden çalışma.
"""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import stat
import tempfile
import types
import unittest
from zoneinfo import ZoneInfo

from yaver_linux.agent import package_coverage as pc
from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES
from yaver_linux.agent.guardian import GuardianService
from yaver_linux.agent.guardian_alerts import (
    SIMPLE_CARD_ACTIONS,
    build_issue_simple_card,
    build_vulnerability_plain_card,
    build_vulnerability_simple_card,
    enrich_issue_for_ui,
    inspect_package_removal_impact,
)
from yaver_linux.agent.guardian_daemon import evaluate_daemon_security_notifications
from yaver_linux.agent.guardian_notifications import (
    SECURITY_ALERT_CATEGORY,
    STATE_FILE_NAME,
    GuardianNotificationTracker,
    is_within_quiet_hours,
)
from yaver_linux.agent.registry import CapabilityRegistry

TZ_IST = ZoneInfo("Europe/Istanbul")


class SimpleCardAndRemovalImpactTests(unittest.TestCase):
    def test_inspect_package_removal_impact_protects_essential_and_required_packages(self) -> None:
        # Essential system packages MUST NEVER be suggested for removal
        for essential in ("glibc", "systemd", "linux-cachyos", "pacman", "plasma-desktop", "openssl"):
            res = inspect_package_removal_impact(
                essential,
                run_fn=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Essential must short-circuit")),
                which_fn=lambda _: "/usr/bin/pacman",
            )
            self.assertFalse(res["safe_to_consider_removal"], essential)
            self.assertTrue(res["is_essential"], essential)

        # Package with active Required By MUST NOT be suggested for removal
        def fake_required_by(cmd, **_kw):
            self.assertEqual(cmd, ["pacman", "-Qi", "python-quasar-json"])
            return types.SimpleNamespace(
                returncode=0,
                stdout=(
                    "Name            : python-quasar-json\n"
                    "Groups          : None\n"
                    "Required By     : python-fastapi  yaver-helper\n"
                    "Optional For    : None\n"
                    "Install Reason  : Installed as a dependency for another package\n"
                ),
            )

        req_res = inspect_package_removal_impact(
            "python-quasar-json",
            run_fn=fake_required_by,
            which_fn=lambda _: "/usr/bin/pacman",
        )
        self.assertTrue(req_res["checked"])
        self.assertFalse(req_res["safe_to_consider_removal"])
        self.assertEqual(req_res["required_by"], ["python-fastapi", "yaver-helper"])

        # Protected group (e.g. base / plasma) MUST NOT be suggested for removal
        def fake_protected_group(cmd, **_kw):
            return types.SimpleNamespace(
                returncode=0,
                stdout=(
                    "Name            : helper-core-tool\n"
                    "Groups          : base\n"
                    "Required By     : None\n"
                    "Optional For    : None\n"
                    "Install Reason  : Explicitly installed\n"
                ),
            )

        grp_res = inspect_package_removal_impact(
            "helper-core-tool",
            run_fn=fake_protected_group,
            which_fn=lambda _: "/usr/bin/pacman",
        )
        self.assertFalse(grp_res["safe_to_consider_removal"])
        self.assertTrue(grp_res["is_essential"])

        # Truly optional standalone package with Required By: None -> safe_to_consider_removal = True
        def fake_optional_pkg(cmd, **_kw):
            return types.SimpleNamespace(
                returncode=0,
                stdout=(
                    "Name            : libzeta-preview-cli\n"
                    "Groups          : None\n"
                    "Required By     : None\n"
                    "Optional For    : None\n"
                    "Install Reason  : Explicitly installed\n"
                ),
            )

        opt_res = inspect_package_removal_impact(
            "libzeta-preview-cli",
            run_fn=fake_optional_pkg,
            which_fn=lambda _: "/usr/bin/pacman",
        )
        self.assertTrue(opt_res["checked"])
        self.assertTrue(opt_res["installed"])
        self.assertTrue(opt_res["safe_to_consider_removal"])
        self.assertEqual(opt_res["required_by"], [])

    def test_all_eight_recommended_actions_are_dynamically_generated(self) -> None:
        observed_actions: set[str] = set()

        # 1. update_system (verified fix available)
        c_update = build_vulnerability_plain_card({
            "package": "libzeta-net",
            "installed": "2.1.0-1",
            "fixed": "2.1.2-1",
            "fix_available": True,
            "severity": "High",
            "issues": ["CVE-2026-50001"],
            "managed_by": "pacman",
        })["simple_card"]
        self.assertEqual(c_update["recommended_action"], "update_system")
        self.assertEqual(c_update["primary_action_label_tr"], "Güncellemeyi önizle")
        self.assertEqual(c_update["severity_label"], "Yüksek")
        self.assertNotEqual(c_update["recommended_action"], "quarantine_malware")
        observed_actions.add(c_update["recommended_action"])

        # 2. wait_security_update (no fix yet, package is required by another package -> MUST NOT suggest removal)
        c_wait = build_vulnerability_plain_card(
            {
                "name": "quasarjson",
                "version": "4.2.0",
                "managed_by": "pacman",
                "pacman_package": "python-quasarjson",
                "fix_available": False,
                "fixed_version": "",
                "issues": ["PYSEC-2026-7701"],
                "source": "OSV PyPI",
                "status": "affected",
            },
            removal_impact={
                "package": "python-quasarjson",
                "checked": True,
                "installed": True,
                "is_essential": False,
                "safe_to_consider_removal": False,
                "required_by": ["python-uvicorn"],
                "note_tr": "python-uvicorn tarafından kullanılıyor.",
            },
        )["simple_card"]
        self.assertEqual(c_wait["recommended_action"], "wait_security_update")
        self.assertEqual(c_wait["primary_action_label_tr"], "Güncellemeyi takip et")
        self.assertIn("quasarjson", c_wait["short_title"])
        self.assertNotEqual(c_wait["recommended_action"], "quarantine_malware")
        observed_actions.add(c_wait["recommended_action"])

        # 3. consider_remove_package (no fix yet, optional standalone package with Required By: None)
        c_remove = build_vulnerability_plain_card(
            {
                "package": "legacy-codec-tool",
                "installed": "1.0.0-1",
                "managed_by": "pacman",
                "fix_available": False,
                "issues": ["CVE-2026-7702"],
                "status": "affected",
            },
            removal_impact={
                "package": "legacy-codec-tool",
                "checked": True,
                "installed": True,
                "is_essential": False,
                "safe_to_consider_removal": True,
                "required_by": [],
                "note_tr": "Başka paket tarafından zorunlu istenmiyor.",
            },
        )["simple_card"]
        self.assertEqual(c_remove["recommended_action"], "consider_remove_package")
        self.assertEqual(c_remove["primary_action_label_tr"], "Paketi kaldırmayı değerlendir")
        self.assertTrue(c_remove["removal_impact"]["safe_to_consider_removal"])
        observed_actions.add(c_remove["recommended_action"])

        # 4. quarantine_malware (ONLY confirmed malware file in temp/user dir, NEVER legitimate CVE package!)
        with tempfile.TemporaryDirectory(dir="/tmp") as td:
            mal_file = Path(td) / "dropper.bin"
            mal_file.write_bytes(b"synthetic-test-malware")
            mal_issue = enrich_issue_for_ui({
                "key": "malware_hash_match:test",
                "rule_id": "malware_hash_match",
                "domain": "security",
                "status": "active",
                "severity": "critical",
                "finding_class": "confirmed",
                "title_tr": "Zararlı dosya eşleşti",
                "evidence": {"path": str(mal_file), "threat_name": "Test.Trojan.Generic", "quarantinable": True},
            })
            c_mal = mal_issue["simple_card"]
            self.assertEqual(c_mal["recommended_action"], "quarantine_malware")
            self.assertEqual(c_mal["primary_action_label_tr"], "Karantinaya al")
            self.assertEqual(c_mal["severity_tier"], "critical")
            self.assertEqual(c_mal["severity_label"], "Kritik")
            observed_actions.add(c_mal["recommended_action"])

        # 5. restart_app (upgraded browser/app running stale binary)
        restart_issue = enrich_issue_for_ui({
            "key": "browser_upgraded_while_running:brave",
            "rule_id": "browser_upgraded_while_running",
            "domain": "security",
            "status": "active",
            "severity": "medium",
            "finding_class": "suspected",
            "title_tr": "Tarayıcı güncel sürümle yeniden başlatılmalı",
            "evidence": {
                "upgraded_while_running": True,
                "accessors": [{"pid": 9999, "name": "brave", "exe": "/usr/lib/brave-bin/brave (deleted)", "package": "brave-bin"}],
            },
        })
        c_restart = restart_issue["simple_card"]
        self.assertEqual(c_restart["recommended_action"], "restart_app")
        self.assertEqual(c_restart["primary_action_label_tr"], "Uygulamayı yeniden başlat")
        observed_actions.add(c_restart["recommended_action"])

        # 6. reboot_system (new kernel/system component installed)
        c_reboot = build_vulnerability_simple_card({
            "package": "linux-cachyos",
            "installed": "7.4.1-1",
            "reboot_required": True,
        })
        self.assertEqual(c_reboot["recommended_action"], "reboot_system")
        self.assertEqual(c_reboot["primary_action_label_tr"], "Bilgisayarı yeniden başlat")
        observed_actions.add(c_reboot["recommended_action"])

        # 7. extra_investigation (ambiguous realtime credential access)
        amb_issue = enrich_issue_for_ui({
            "key": "realtime_password_access:kwallet",
            "rule_id": "realtime_password_access",
            "domain": "security",
            "status": "active",
            "severity": "high",
            "finding_class": "confirmed",  # attribution-only rule -> never confirmed malware!
            "title_tr": "Parola deposuna erişim",
            "evidence": {
                "category": "password_store",
                "tag": "kwallet",
                "path": "/home/testowner/.local/share/kwalletd/kdewallet.kwl",
                "accessors": [{"pid": 1234, "name": "rg", "exe": "/usr/bin/rg", "package": "ripgrep"}],
            },
        })
        c_inv = amb_issue["simple_card"]
        self.assertEqual(c_inv["recommended_action"], "extra_investigation")
        self.assertEqual(c_inv["primary_action_label_tr"], "Ek inceleme yap")
        self.assertEqual(c_inv["severity_tier"], "attention")
        self.assertNotIn("/home/testowner", json.dumps(c_inv, ensure_ascii=False))
        observed_actions.add(c_inv["recommended_action"])

        # 8. no_action_needed (audited package — "Bilinen açık yok", NEVER "tamamen güvenli"!)
        c_clean = build_vulnerability_plain_card({
            "package": "ripgrep",
            "installed": "14.1.1-1",
            "status": "audited",
            "issues": [],
        })["simple_card"]
        self.assertEqual(c_clean["recommended_action"], "no_action_needed")
        self.assertEqual(c_clean["primary_action_label_tr"], "İşlem gerekmiyor")
        self.assertEqual(c_clean["severity_tier"], "clean")
        self.assertEqual(c_clean["severity_label"], "Bilinen açık yok")
        self.assertNotIn("tamamen güvenli", c_clean["affects_summary_tr"].casefold())
        observed_actions.add(c_clean["recommended_action"])

        self.assertEqual(observed_actions, set(SIMPLE_CARD_ACTIONS))

    def test_standby_kernel_vs_active_kernel_and_unverified_neutral(self) -> None:
        # Standby LTS kernel -> attention (yellow), NEVER critical
        c_standby = build_vulnerability_plain_card({
            "package": "linux-custom-lts",
            "installed": "6.18.68-1",
            "fixed": "6.18.69-1",
            "fix_available": True,
            "impact_scope": "standby_kernel",
            "is_running_kernel": False,
            "running_kernel_package": "linux-cachyos",
            "issues": ["CVE-2026-88001"],
        })["simple_card"]
        self.assertEqual(c_standby["severity_tier"], "attention")
        self.assertEqual(c_standby["severity_label"], "İncelenmeli")
        self.assertIn("Yedek çekirdek", c_standby["short_title"])
        self.assertIn("etkilenmiyor", c_standby["affects_summary_tr"])
        self.assertEqual(c_standby["recommended_action"], "update_system")

        # Unverified package -> neutral tier, NEVER declared safe or critical
        c_unv = build_vulnerability_plain_card({
            "package": "vendor-cad-bin",
            "installed": "3.0.0-1",
            "status": "unverified",
        })["simple_card"]
        self.assertEqual(c_unv["severity_tier"], "unverified")
        self.assertEqual(c_unv["severity_label"], "Doğrulanamadı")
        self.assertEqual(c_unv["recommended_action"], "extra_investigation")


class InspectReportAutoCollectAndConsistencyTests(unittest.TestCase):
    def _seed_guardian(self, td: str) -> GuardianService:
        actions_dir = Path(td) / "actions"
        actions_dir.mkdir(parents=True, exist_ok=True)
        now_ts = 1_800_000_000.0
        pkgs = {
            f"thirdparty-app-{i:03d}": {
                "version": "1.0-1",
                "status": "unverified",
                "open": [],
                "checked_at": now_ts,
                "checker_version": 2,
                "reason_tr": "Üçüncü parti paket için otomatik güvenlik beslemesi bulunamadı.",
            }
            for i in range(45)
        }
        pkgs["linux-cachyos-lts"] = {
            "version": "6.18.68-1",
            "status": "affected",
            "open": ["CVE-2026-98972"],
            "fixable": ["CVE-2026-98972"],
            "fixed_version": "6.18.69",
            "checked_at": now_ts,
            "checker_version": 2,
            "reason_tr": "Yedek LTS çekirdeğinde 1 düzeltilebilir kayıt var.",
        }
        (actions_dir / pc.FILE_NAME).write_text(json.dumps({
            "schema": 2,
            "checker_version": 2,
            "attempted_at": now_ts,
            "checked_at": now_ts,
            "failed": [],
            "packages": pkgs,
        }), encoding="utf-8")
        (actions_dir / "extended-coverage.json").write_text(json.dumps({
            "schema": 1,
            "checked_at": now_ts,
            "categories": {
                "python_deps": {
                    "status": "affected",
                    "total_count": 64,
                    "clean_count": 63,
                    "affected_count": 1,
                    "note_tr": "64 Python bağımlılığının 63'ü temiz, 1 pakette kayıt var.",
                    "items": [{
                        "name": "quasarjson",
                        "version": "3.13.0",
                        "origin": "system-site-packages",
                        "managed_by": "pacman",
                        "pacman_package": "python-quasarjson",
                        "issues": ["PYSEC-2026-9001"],
                        "cve_aliases": ["CVE-2026-9001"],
                        "fixed_version": "",
                        "fix_available": False,
                        "status": "affected",
                    }],
                },
                "appimage": {"status": "unverified", "count": 2, "note_tr": "2 AppImage", "items": []},
            },
        }), encoding="utf-8")
        return GuardianService(actions_dir)

    def test_auto_collect_all_under_6000_chars_cache_freshness_and_ui_chat_count_parity(self) -> None:
        self.assertNotIn("guardian.inspect_report", CORE_TOP_LEVEL_CAPABILITIES)
        with tempfile.TemporaryDirectory() as td:
            g = self._seed_guardian(td)
            try:
                reg = CapabilityRegistry()
                g.register_capabilities(reg)
                spec = reg.get("guardian.inspect_report")
                self.assertIn("auto_collect_all", spec.input_schema["properties"])

                # 1. Overview with auto_collect_all=True stays < 6000 chars and includes simple_cards + cache_freshness
                ov = g.inspect_report("overview", auto_collect_all=True, pending_rows=[])
                ov_json = json.dumps(ov, ensure_ascii=False, separators=(",", ":"))
                self.assertLess(len(ov_json), 6000)
                self.assertTrue(ov["auto_collected"])
                self.assertIn("cache_freshness", ov)
                self.assertIn("simple_cards", ov)
                self.assertEqual(len(ov["items"]), 6)

                # 2. Large unverified_packages with auto_collect_all=True stays < 6000 chars with lossless pagination
                seen_names: list[str] = []
                offset = 0
                for _ in range(10):
                    page = g.inspect_report("unverified_packages", offset=offset, auto_collect_all=True, pending_rows=[])
                    raw = json.dumps(page, ensure_ascii=False, separators=(",", ":"))
                    self.assertLess(len(raw), 6000, f"auto_collect_all exceeded 6000 chars: {len(raw)}")
                    self.assertTrue(page["auto_collected"])
                    seen_names.extend(it["name"] for it in page["items"])
                    if not page["has_more"]:
                        self.assertTrue(page["complete"])
                        break
                    self.assertIsNotNone(page["next_offset"])
                    offset = int(page["next_offset"])
                self.assertEqual(len(seen_names), 45)

                # 3. UI dashboard summary counts == Chat inspect_report counts (exact parity!)
                dash = g.build_dashboard_summary(pending_rows=[])
                rep = g.inspect_report("python_deps", pending_rows=[])
                for shared_key in (
                    "active_issues",
                    "confirmed_vulnerabilities",
                    "verified_vulnerabilities",
                    "standby_kernel_vulnerabilities",
                    "python_deps_total",
                    "python_deps_clean",
                    "python_deps_affected",
                    "unverified_packages",
                    "extended_unverified_count",
                    "unverified_total",
                    "pending_security_updates",
                ):
                    self.assertEqual(dash["counts"][shared_key], rep["counts"][shared_key], shared_key)
                self.assertEqual(dash["counts"]["python_deps_total"], 64)
                self.assertEqual(dash["counts"]["python_deps_affected"], 1)

                # 4. cache_freshness detects pacman local DB modified after cache write
                fresh = g._build_cache_freshness(now_ts=1_800_000_300.0, pacman_local_mtime=1_799_999_000.0)
                self.assertFalse(fresh["is_stale"])
                self.assertFalse(fresh["pacman_changed_since_cache"])

                stale_pac = g._build_cache_freshness(now_ts=1_800_000_300.0, pacman_local_mtime=1_800_000_200.0)
                self.assertTrue(stale_pac["is_stale"])
                self.assertTrue(stale_pac["pacman_changed_since_cache"])
                self.assertIn("değişmiş", stale_pac["summary_tr"])
            finally:
                g.close()


class SecurityNotificationsEngineTests(unittest.TestCase):
    def _write_prefs(self, rt_dir: Path, **overrides) -> None:
        prefs = {
            "desktopNotifications": True,
            "proactiveQuietHoursEnabled": True,
            "proactiveQuietHoursStart": "23:00",
            "proactiveQuietHoursEnd": "08:00",
            "proactiveRespectGameMode": True,
        }
        prefs.update(overrides)
        (rt_dir / "preferences.json").write_text(json.dumps(prefs), encoding="utf-8")

    def test_new_finding_fix_published_dedup_restart_and_0600_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td)
            self._write_prefs(rt)
            daytime = datetime(2026, 12, 21, 14, 0, tzinfo=TZ_IST)
            delivered: list[dict] = []

            def fake_send(notif: dict) -> bool:
                delivered.append(notif)
                return True

            tracker = GuardianNotificationTracker(
                rt,
                send_fn=fake_send,
                now_fn=lambda: daytime,
                workload_fn=lambda: {"gaming": False},
            )

            ext_unfixed = {
                "categories": {
                    "python_deps": {
                        "status": "affected",
                        "total_count": 79,
                        "clean_count": 78,
                        "affected_count": 1,
                        "items": [{
                            "name": "quasarjson",
                            "version": "3.13.0",
                            "managed_by": "pacman",
                            "pacman_package": "python-quasarjson",
                            "issues": ["PYSEC-2026-4403"],
                            "cve_aliases": ["CVE-2026-4403"],
                            "fix_available": False,
                            "fixed_version": "",
                            "status": "affected",
                        }],
                    }
                }
            }
            vulns_unverified_only = {
                "matched": [],
                "standby_kernel_vulnerabilities": [],
                "needs_review": [{"package": "unknown-bin", "status": "needs_review", "issues": ["CVE-2026-0001"]}],
            }

            # 1. First run -> notifies ONCE for verified Python finding (NOT for unverified/needs_review!)
            res1 = tracker.evaluate(vulnerabilities=vulns_unverified_only, extended_coverage=ext_unfixed)
            self.assertEqual(len(res1["delivered"]), 1)
            n1 = delivered[0]
            self.assertEqual(n1["category"], SECURITY_ALERT_CATEGORY)
            self.assertEqual(n1["route_page"], "security")
            self.assertEqual(n1["route_detail"], "python:quasarjson")
            self.assertEqual(n1["event_type"], "new_security_finding")
            self.assertIn("quasarjson", n1["title"])

            # Verify 0o600 permissions on guardian-notifications-state.json
            state_file = rt / STATE_FILE_NAME
            self.assertTrue(state_file.is_file())
            self.assertEqual(stat.S_IMODE(os.stat(state_file).st_mode), 0o600)

            # 2. Same state again -> ZERO duplicates!
            res2 = tracker.evaluate(vulnerabilities=vulns_unverified_only, extended_coverage=ext_unfixed)
            self.assertEqual(len(res2["delivered"]), 0)
            self.assertEqual(res2["suppressed_duplicates"], 1)

            # 3. Simulate daemon / app RESTART (brand-new tracker instance reading from disk) -> STILL ZERO duplicates!
            tracker_restarted = GuardianNotificationTracker(
                rt,
                send_fn=fake_send,
                now_fn=lambda: daytime,
                workload_fn=lambda: {"gaming": False},
            )
            res3 = tracker_restarted.evaluate(vulnerabilities=vulns_unverified_only, extended_coverage=ext_unfixed)
            self.assertEqual(len(res3["delivered"]), 0)
            self.assertEqual(res3["suppressed_duplicates"], 1)

            # 4. Fix published (`fix_available: False -> True` with `fixed_version="3.13.1"`) -> emits "Güvenlik düzeltmesi yayımlandı"!
            ext_fixed = json.loads(json.dumps(ext_unfixed))
            ext_fixed["categories"]["python_deps"]["items"][0]["fix_available"] = True
            ext_fixed["categories"]["python_deps"]["items"][0]["fixed_version"] = "3.13.1"
            res4 = tracker_restarted.evaluate(vulnerabilities=vulns_unverified_only, extended_coverage=ext_fixed)
            self.assertEqual(len(res4["delivered"]), 1)
            n_fix = delivered[-1]
            self.assertEqual(n_fix["event_type"], "security_fix_published")
            self.assertEqual(n_fix["title"], "Güvenlik düzeltmesi yayımlandı")
            self.assertEqual(n_fix["category"], SECURITY_ALERT_CATEGORY)
            self.assertEqual(n_fix["route_page"], "security")
            self.assertEqual(n_fix["route_detail"], "python:quasarjson")
            self.assertIn("3.13.1", n_fix["body"])

            # 5. Restart again after fix notification -> does NOT repeat fix notification!
            tracker_restarted2 = GuardianNotificationTracker(
                rt,
                send_fn=fake_send,
                now_fn=lambda: daytime,
                workload_fn=lambda: {"gaming": False},
            )
            res5 = tracker_restarted2.evaluate(vulnerabilities=vulns_unverified_only, extended_coverage=ext_fixed)
            self.assertEqual(len(res5["delivered"]), 0)
            self.assertEqual(res5["suppressed_duplicates"], 1)

    def test_followed_package_notifies_when_pending_confirmed_security_fix_arrives(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td)
            self._write_prefs(rt)
            daytime = datetime(2026, 12, 21, 15, 0, tzinfo=TZ_IST)
            delivered: list[dict] = []
            tracker = GuardianNotificationTracker(
                rt,
                send_fn=lambda n: (delivered.append(n) or True),
                now_fn=lambda: daytime,
                workload_fn=lambda: {"gaming": False},
            )
            f_res = tracker.follow_package(
                "libdemo-tls",
                card_key="vuln:libdemo-tls",
                issues=["CVE-2026-12345"],
                managed_by="pacman",
                pacman_package="libdemo-tls",
            )
            self.assertTrue(f_res["ok"])
            self.assertEqual(len(tracker.list_followed_packages()), 1)

            pending_updates = {
                "confirmed_security_fixes": [{
                    "name": "libdemo-tls",
                    "old_version": "1.0.0-1",
                    "new_version": "1.0.1-1",
                    "classification": "confirmed_security_fix",
                    "issues": ["CVE-2026-12345"],
                }]
            }
            res = tracker.evaluate(pending_updates=pending_updates)
            self.assertEqual(len(res["delivered"]), 1)
            self.assertEqual(delivered[0]["event_type"], "security_fix_published")
            self.assertEqual(delivered[0]["title"], "Güvenlik düzeltmesi yayımlandı")
            self.assertEqual(delivered[0]["route_page"], "security")
            self.assertEqual(delivered[0]["route_detail"], "vuln:libdemo-tls")

    def test_quiet_hours_and_game_mode_defer_noncritical_and_never_lose_critical(self) -> None:
        self.assertTrue(is_within_quiet_hours(datetime(2026, 12, 21, 23, 30, tzinfo=TZ_IST)))
        self.assertTrue(is_within_quiet_hours(datetime(2026, 12, 21, 3, 15, tzinfo=TZ_IST)))
        self.assertFalse(is_within_quiet_hours(datetime(2026, 12, 21, 12, 0, tzinfo=TZ_IST)))

        with tempfile.TemporaryDirectory() as td:
            rt = Path(td)
            self._write_prefs(rt)
            delivered: list[dict] = []

            # A. Quiet hours (01:30): non-critical deferred; critical delivered immediately (or queued if delivery fails)
            quiet_time = datetime(2026, 12, 21, 1, 30, tzinfo=TZ_IST)
            tracker = GuardianNotificationTracker(rt, send_fn=lambda n: (delivered.append(n) or True))

            ext_py = {
                "categories": {
                    "python_deps": {
                        "status": "affected",
                        "total_count": 10,
                        "clean_count": 9,
                        "affected_count": 1,
                        "items": [{
                            "name": "noncrit-py",
                            "version": "1.0.0",
                            "managed_by": "venv",
                            "issues": ["PYSEC-2026-1111"],
                            "fix_available": False,
                            "status": "affected",
                        }],
                    }
                }
            }
            crit_malware_issue = enrich_issue_for_ui({
                "key": "malware_hash_match:crit1",
                "rule_id": "malware_hash_match",
                "domain": "security",
                "status": "active",
                "severity": "critical",
                "finding_class": "confirmed",
                "title_tr": "Doğrulanmış zararlı dosya",
                "evidence": {"path": "/tmp/fake-malware.bin", "threat_name": "Trojan.Test.Crit"},
            })

            res_quiet = tracker.evaluate(
                extended_coverage=ext_py,
                active_issues=[crit_malware_issue],
                now=quiet_time,
                workload_state={"gaming": False},
            )
            self.assertTrue(res_quiet["quiet_hours_active"])
            # Critical delivered immediately; non-critical queued!
            self.assertEqual(len(res_quiet["delivered"]), 1)
            self.assertEqual(res_quiet["delivered"][0]["urgency"], "critical")
            self.assertEqual(len(res_quiet["deferred"]), 1)
            self.assertEqual(res_quiet["deferred"][0]["deferred_reason"], "quiet_hours")
            self.assertEqual(res_quiet["deferred_queue_size"], 1)

            # B. Game mode during daytime (14:00): another non-critical alert is also deferred;
            #    simulate critical alert with failing desktop delivery -> MUST stay queued, NEVER lost!
            day_time = datetime(2026, 12, 21, 14, 0, tzinfo=TZ_IST)
            crit_tamper = enrich_issue_for_ui({
                "key": "guardian_self_tampered:core",
                "rule_id": "guardian_self_tampered",
                "domain": "security",
                "status": "active",
                "severity": "critical",
                "finding_class": "confirmed",
                "title_tr": "Muhafız bütünlük uyarısı",
                "evidence": {"source": "self_integrity"},
            })
            res_game = tracker.evaluate(
                active_issues=[crit_tamper],
                send_fn=lambda _n: False,  # temporary D-Bus failure during game!
                now=day_time,
                workload_state={"gaming": True},
            )
            self.assertTrue(res_game["game_mode_active"])
            self.assertEqual(len(res_game["delivered"]), 0)
            self.assertEqual(len(res_game["deferred"]), 1)
            self.assertTrue(res_game["deferred"][0]["critical"])
            self.assertEqual(res_game["deferred_queue_size"], 2)

            # C. Restart tracker after game & quiet hours end -> BOTH flushed, CRITICAL delivered FIRST!
            delivered_after: list[dict] = []
            tracker_post = GuardianNotificationTracker(rt, send_fn=lambda n: (delivered_after.append(n) or True))
            res_flush = tracker_post.flush_deferred(
                now=datetime(2026, 12, 21, 15, 0, tzinfo=TZ_IST),
                workload_state={"gaming": False},
            )
            self.assertEqual(len(res_flush["flushed"]), 2)
            self.assertEqual(res_flush["flushed"][0]["urgency"], "critical")
            self.assertEqual(res_flush["flushed"][1]["route_detail"], "python:noncrit-py")
            self.assertEqual(res_flush["deferred_queue_size"], 0)

    def test_headless_daemon_notification_evaluation_works_without_gui(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            actions = base / "actions"
            actions.mkdir(parents=True)
            self._write_prefs(base)
            (actions / "extended-coverage.json").write_text(json.dumps({
                "schema": 1,
                "checked_at": 1_800_000_000.0,
                "categories": {
                    "python_deps": {
                        "status": "affected",
                        "total_count": 20,
                        "clean_count": 19,
                        "affected_count": 1,
                        "items": [{
                            "name": "daemonpkg",
                            "version": "1.0.0",
                            "managed_by": "venv",
                            "issues": ["PYSEC-2026-5555"],
                            "fix_available": False,
                            "status": "affected",
                        }],
                    }
                },
            }), encoding="utf-8")

            g = GuardianService(actions)
            try:
                sent: list[dict] = []
                day_dt = datetime(2026, 12, 21, 13, 0, tzinfo=TZ_IST)
                res1 = evaluate_daemon_security_notifications(
                    g,
                    send_fn=lambda n: (sent.append(n) or True),
                    now=day_dt,
                    workload_state={"gaming": False},
                )
                self.assertTrue(res1["ok"])
                self.assertEqual(len(res1["delivered"]), 1)
                self.assertEqual(sent[0]["category"], SECURITY_ALERT_CATEGORY)
                self.assertEqual(sent[0]["route_page"], "security")
                self.assertEqual(sent[0]["route_detail"], "python:daemonpkg")

                # Update extended-coverage with fix published while GUI stays closed -> daemon sends fix notice!
                (actions / "extended-coverage.json").write_text(json.dumps({
                    "schema": 1,
                    "checked_at": 1_800_003_600.0,
                    "categories": {
                        "python_deps": {
                            "status": "affected",
                            "total_count": 20,
                            "clean_count": 19,
                            "affected_count": 1,
                            "items": [{
                                "name": "daemonpkg",
                                "version": "1.0.0",
                                "managed_by": "venv",
                                "issues": ["PYSEC-2026-5555"],
                                "fix_available": True,
                                "fixed_version": "1.0.2",
                                "status": "affected",
                            }],
                        }
                    },
                }), encoding="utf-8")
                res2 = evaluate_daemon_security_notifications(
                    g,
                    send_fn=lambda n: (sent.append(n) or True),
                    now=day_dt,
                    workload_state={"gaming": False},
                )
                self.assertEqual(len(res2["delivered"]), 1)
                self.assertEqual(sent[-1]["title"], "Güvenlik düzeltmesi yayımlandı")
                self.assertEqual(sent[-1]["event_type"], "security_fix_published")
            finally:
                g.close()

        daemon_src = Path("src/yaver_linux/agent/guardian_daemon.py").read_text(encoding="utf-8")
        self.assertIn("evaluate_daemon_security_notifications(guardian)", daemon_src)
        self.assertIn("SECURITY_ALERT_CATEGORY", daemon_src)


if __name__ == "__main__":
    unittest.main()
