"""Kontrol Noktası 2 — Bölüm 12 regresyon testleri (2026-12-21):
- Brave CVE `prior to <sürüm>` `fixed_version` çıkarımı, `refresh_package_coverage()` kaydı ve `X.0.0.0` OSV yolunun kapatılması
- 5 açık güvenlik doğrulama durumu (`verified_affected`, `potential_match`, `unaffected`, `fixed`, `unverified`)
- `build_ui_cards()` `vuln_rows` -> `simple_card` & `verification_status`/`verification_label_tr` eksiksiz aktarımı
- `standby_kernel_vulnerabilities` kayıtlarının `needs_review` listesine çift eklenmemesi
- `quarantine_issue_file()` ve `validate_quarantine_target()` sunucu-tarafı sertleştirmesi
- 7 durumsal tekil ana eylem eşlemesi + `urgency_reason_tr`
- `update_all_security()` / `updateGuardianSecurity()` bayat/değişmiş önbellek yenileme + çevrimdışı önbellek koruması
- `GuardianNotificationTracker` kapanmış/düzeltilmiş paketleri `tracked_packages`'tan temizleyip `resolved` işaretleme
- `HealthSecurityPage.qml` güncel etiketler, 5 doğrulama rozeti, `severity_label` korunumu, 4 sade soru ve tüm ana eylem bağlantıları
"""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

from yaver_linux.agent import package_coverage as pc
from yaver_linux.agent.guardian import (
    GuardianService,
    _apply_package_coverage,
    _detect_brave_chromium_major_version,
    _is_exact_four_part_chromium_version,
    check_arch_package_vulnerabilities,
    query_osv_for_third_party_packages,
    refresh_package_coverage,
    verify_osv_records_for_version,
)
from yaver_linux.agent.guardian_alerts import (
    PRIMARY_ACTION_SEVEN_STATES,
    VERIFICATION_STATUS_LABELS_TR,
    _PROTECTED_DOTFILES,
    build_vulnerability_plain_card,
    enrich_issue_for_ui,
    resolve_verification_status,
    validate_quarantine_target,
)
from yaver_linux.agent.guardian_notifications import GuardianNotificationTracker

TZ_IST = ZoneInfo("Europe/Istanbul")
REPO_ROOT = Path(__file__).resolve().parents[1]


class BraveCveAndFiveStatusTests(unittest.TestCase):
    def test_verify_osv_extracts_fixed_version_and_refresh_package_coverage_persists_it(self) -> None:
        db = {
            "DEBIAN-CVE-2026-1001": {
                "id": "DEBIAN-CVE-2026-1001",
                "details": "Use after free in V8 in Google Chrome on Linux prior to 159.0.8154.112.",
                "affected": [{"package": {"ecosystem": "Debian:12", "name": "chromium"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}]}],
            },
            "DEBIAN-CVE-2026-1002": {
                "id": "DEBIAN-CVE-2026-1002",
                "details": "Heap buffer overflow in Skia in Google Chrome prior to 159.0.8154.120.",
                "affected": [{"package": {"ecosystem": "Debian:12", "name": "chromium"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}]}],
            },
            "DEBIAN-CVE-2026-1003": {
                "id": "DEBIAN-CVE-2026-1003",
                "details": "Older issue in Google Chrome prior to 159.0.8154.100.",
                "affected": [{"package": {"ecosystem": "Debian:12", "name": "chromium"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}]}],
            },
        }
        res = verify_osv_records_for_version(
            list(db),
            "159.0.8154.107",
            fetch_detail=db.__getitem__,
            host_os="linux",
            ecosystem_hint="Debian:12",
        )
        self.assertEqual(set(res["affected"]), {"DEBIAN-CVE-2026-1001", "DEBIAN-CVE-2026-1002"})
        self.assertEqual(res["not_applicable"], ["DEBIAN-CVE-2026-1003"])
        self.assertEqual(res["unverified"], [])
        self.assertEqual(res["fixed_version"], "159.0.8154.120")
        self.assertEqual(res["fixed_versions"]["DEBIAN-CVE-2026-1001"], "159.0.8154.112")
        self.assertEqual(res["fixed_versions"]["DEBIAN-CVE-2026-1002"], "159.0.8154.120")

        # Verify refresh_package_coverage().brave() persists fixed_version, fix_available, and potential_match
        def fake_osv_query(installed, *, timeout_s=30.0, chromium_version=""):
            return {
                "available": True,
                "positive_control_verified": True,
                "pagination_incomplete": False,
                "checked_packages": [{
                    "package": "brave-bin",
                    "fixed_version": "159.0.8154.120",
                    "fix_available": True,
                    "filtered_not_applicable_count": 1,
                    "unverified_vuln_ids": [],
                    "vuln_ids": ["DEBIAN-CVE-2026-1001", "DEBIAN-CVE-2026-1002"],
                }],
                "matched": [{
                    "package": "brave-bin",
                    "issues": ["DEBIAN-CVE-2026-1001", "DEBIAN-CVE-2026-1002"],
                    "fixed_version": "159.0.8154.120",
                    "fix_available": True,
                    "remediation_tr": "Brave olası eşleşme: Chromium 159.0.8154.120 ile düzeltildi.",
                }],
            }

        with tempfile.TemporaryDirectory() as td:
            rt = Path(td)
            with mock.patch("yaver_linux.agent.guardian.installed_outside_arch", return_value={"brave-bin": "1:1.101.66-1"}), \
                 mock.patch("yaver_linux.agent.guardian._brave_chromium_version", return_value="159.0.8154.107"), \
                 mock.patch("yaver_linux.agent.guardian.query_osv_for_third_party_packages", side_effect=fake_osv_query):
                ref = refresh_package_coverage(rt, force=True)
            self.assertTrue(ref["ok"])
            stored = pc.load(rt / pc.FILE_NAME)
            brave_row = stored["packages"]["brave-bin"]
            self.assertEqual(brave_row["status"], "affected")
            self.assertEqual(brave_row["fixed_version"], "159.0.8154.120")
            self.assertTrue(brave_row["fix_available"])
            self.assertEqual(brave_row["verification_status"], "potential_match")
            self.assertEqual(brave_row["verification_label_tr"], "Olası eşleşme")

    def test_synthetic_x_0_0_0_brave_osv_path_is_closed_and_stays_unverified(self) -> None:
        self.assertFalse(_is_exact_four_part_chromium_version("159.0.0.0"))
        self.assertFalse(_is_exact_four_part_chromium_version("159"))
        self.assertTrue(_is_exact_four_part_chromium_version("159.0.8154.107"))

        # Even if `brave --version` outputs "Brave Browser 159.1.101.66", detector MUST NOT return "159.0.0.0"
        fake_proc = types.SimpleNamespace(returncode=0, stdout="Brave Browser 159.1.101.66\n")
        with mock.patch("pathlib.Path.is_file", return_value=True), \
             mock.patch("subprocess.run", return_value=fake_proc):
            self.assertEqual(_detect_brave_chromium_major_version(), "")

        # Direct synthetic "159.0.0.0" passed to query_osv_for_third_party_packages MUST NOT call network!
        called = {"n": 0}

        def fail_if_called(*_a, **_kw):
            called["n"] += 1
            raise AssertionError("OSV must never be queried with synthetic X.0.0.0!")

        res = query_osv_for_third_party_packages(
            {"brave-bin": "1:1.101.66-1"},
            allow_network=True,
            chromium_version="159.0.0.0",
            fetch_fn=fail_if_called,
        )
        self.assertEqual(called["n"], 0)
        self.assertFalse(res["available"])
        self.assertEqual(res["coverage_status"], "unverified")
        self.assertEqual(res["matched"], [])
        self.assertTrue(any(p["package"] == "brave-bin" for p in res["unverified_packages"]))

        # Fallback path inside check_arch_package_vulnerabilities also stays unverified with zero fake CVEs
        with tempfile.TemporaryDirectory() as td:
            with mock.patch("yaver_linux.agent.guardian._detect_brave_chromium_major_version", return_value=""):
                arch_res = check_arch_package_vulnerabilities(
                    Path(td) / "arch.json",
                    allow_network=True,
                    installed_override={"brave-bin": "1:1.101.66-1"},
                    advisories_override=[],
                )
            osv_tp = arch_res.get("osv_third_party") or {}
            self.assertEqual(osv_tp.get("coverage_status"), "unverified")
            self.assertEqual(osv_tp.get("matched"), [])

    def test_five_verification_statuses_and_build_ui_cards_transfer(self) -> None:
        self.assertEqual(VERIFICATION_STATUS_LABELS_TR, {
            "verified_affected": "Doğrulanmış açık",
            "potential_match": "Olası eşleşme",
            "unaffected": "Etkilenmiyor",
            "fixed": "Düzeltildi",
            "unverified": "Doğrulanamadı",
        })
        cases = [
            ({"package": "openssl", "status": "affected", "source": "Arch Security Tracker", "issues": ["CVE-2026-1"]}, "verified_affected"),
            ({"package": "brave-bin", "status": "affected", "source": "Debian vekil OSV", "issues": ["DEBIAN-CVE-2026-2"]}, "potential_match"),
            ({"package": "ripgrep", "status": "audited", "issues": []}, "unaffected"),
            ({"package": "curl", "status": "fixed", "issues": []}, "fixed"),
            ({"package": "local-bin", "status": "unverified", "issues": []}, "unverified"),
        ]
        for item, expected in cases:
            st, lbl = resolve_verification_status(item)
            self.assertEqual(st, expected)
            self.assertEqual(lbl, VERIFICATION_STATUS_LABELS_TR[expected])
            plain = build_vulnerability_plain_card(item)
            self.assertEqual(plain["verification_status"], expected)
            self.assertEqual(plain["verification_label_tr"], VERIFICATION_STATUS_LABELS_TR[expected])
            self.assertEqual(plain["simple_card"]["verification_status"], expected)
            self.assertEqual(plain["simple_card"]["verification_label_tr"], VERIFICATION_STATUS_LABELS_TR[expected])

        # Verify build_ui_cards transfers simple_card + verification_status/verification_label_tr + deduplicates standby from needs_review
        with tempfile.TemporaryDirectory() as td:
            g = GuardianService(Path(td) / "actions")
            try:
                standby_entry = {
                    "package": "linux-cachyos-lts",
                    "installed": "6.18.68-1",
                    "fixed": "6.18.69",
                    "fix_available": True,
                    "impact_scope": "standby_kernel",
                    "is_running_kernel": False,
                    "severity": "High",
                    "issues": ["CVE-2026-9001"],
                }
                standby_entry.update(build_vulnerability_plain_card(standby_entry))
                active_entry = {
                    "package": "brave-bin",
                    "installed": "1:1.101.66-1",
                    "fixed": "159.0.8154.120",
                    "fix_available": True,
                    "severity": "High",
                    "source": "Debian vekil OSV",
                    "verification_status": "potential_match",
                    "issues": ["DEBIAN-CVE-2026-1002"],
                }
                active_entry.update(build_vulnerability_plain_card(active_entry))
                snap = {
                    "vulnerabilities": {
                        "available": True,
                        "advisory_fresh": True,
                        "arch_tracked_count": 1200,
                        "untracked_packages": ["brave-bin"],
                        "running_kernel_package": "linux-cachyos",
                        "running_kernel_release": "7.3.10-1-cachyos",
                        "matched": [active_entry],
                        "standby_kernel_vulnerabilities": [standby_entry],
                        # Even if stale input had standby_entry in needs_review, build_ui_cards must filter it out!
                        "needs_review": [standby_entry],
                    },
                    "listeners": [],
                    "persistence": {},
                    "journal": {},
                }
                _hcards, scards = g.build_ui_cards(snap, [], dict(g.get_config()["thresholds"]))
                vcard = next(c for c in scards if c["id"] == "vulnerabilities")
                view = vcard["view"]
                self.assertEqual(len(view["matched"]), 1)
                row = view["matched"][0]
                self.assertIsInstance(row.get("simple_card"), dict)
                self.assertEqual(row["verification_status"], "potential_match")
                self.assertEqual(row["verification_label_tr"], "Olası eşleşme")
                self.assertEqual(row["simple_card"]["verification_status"], "potential_match")
                self.assertEqual(len(view["standby_kernel_vulnerabilities"]), 1)
                self.assertEqual(view["needs_review"], [])
            finally:
                g.close()

    def test_standby_kernel_is_not_double_added_to_needs_review(self) -> None:
        out = {"matched": [], "standby_kernel_vulnerabilities": [], "needs_review": []}
        rows = {
            "linux-cachyos": {"version": "7.3.10-1", "status": "audited", "open": [], "fixable": [], "reason_tr": "Temiz"},
            "linux-cachyos-lts": {
                "version": "6.18.68-1",
                "status": "affected",
                "open": ["CVE-2026-98972"],
                "fixable": ["CVE-2026-98972"],
                "fixed_version": "6.18.69",
                "reason_tr": "1 kayıt 6.18.69 sürümünde düzeltildi.",
            },
            "brave-bin": {
                "version": "1:1.101.66-1",
                "status": "needs_review",
                "open": [],
                "unverified_open": ["DEBIAN-CVE-2026-999999"],
                "reason_tr": "Düzeltme sürümü çelişkili.",
            },
        }
        _apply_package_coverage(
            out,
            rows,
            running_kernel_pkg="linux-cachyos",
            running_kernel_release="7.3.10-1-cachyos",
        )
        self.assertEqual(len(out["standby_kernel_vulnerabilities"]), 1)
        self.assertEqual(out["standby_kernel_vulnerabilities"][0]["package"], "linux-cachyos-lts")
        # needs_review MUST contain ONLY brave-bin, NOT a duplicate of linux-cachyos-lts!
        self.assertEqual([x["package"] for x in out["needs_review"]], ["brave-bin"])


class QuarantineHardeningAndActionsTests(unittest.TestCase):
    def test_protected_dotfiles_and_server_side_quarantine_hardening(self) -> None:
        for req in (".env", ".netrc", ".gitconfig", ".config/fish/config.fish", ".runtime", ".bashrc", ".zshrc"):
            self.assertIn(req, _PROTECTED_DOTFILES)

        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td) / "home"
            fake_home.mkdir()
            rt_dir = fake_home / ".runtime" / "actions"
            rt_dir.mkdir(parents=True)

            protected_files = [
                fake_home / ".env",
                fake_home / "project" / ".env",
                fake_home / ".netrc",
                fake_home / ".gitconfig",
                fake_home / ".bashrc",
                fake_home / ".zshrc",
                fake_home / ".config" / "fish" / "config.fish",
                fake_home / ".ssh" / "id_ed25519",
                fake_home / ".gnupg" / "pubring.kbx",
                rt_dir / "guardian.db",
                rt_dir / "something.txt",
            ]
            for pf in protected_files:
                pf.parent.mkdir(parents=True, exist_ok=True)
                pf.write_text("secret-or-config", encoding="utf-8")
                ok, _reason = validate_quarantine_target(
                    {"rule_id": "malware_hash_match", "finding_class": "confirmed"},
                    str(pf),
                    runtime_dir=rt_dir,
                    home_dir=fake_home,
                )
                self.assertFalse(ok, f"Protected path must be rejected: {pf}")

            # Non-confirmed malware heuristic MUST be rejected
            sus_file = fake_home / "Downloads" / "sus.sh"
            sus_file.parent.mkdir(parents=True, exist_ok=True)
            sus_file.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
            ok_sus, _ = validate_quarantine_target(
                {"rule_id": "malware_double_extension", "finding_class": "suspected"},
                str(sus_file),
                runtime_dir=rt_dir,
                home_dir=fake_home,
            )
            self.assertFalse(ok_sus)

            # Confirmed malware in $HOME/Downloads owned by self -> ALLOWED
            ok_conf, _ = validate_quarantine_target(
                {"rule_id": "malware_hash_match", "finding_class": "confirmed"},
                str(sus_file),
                runtime_dir=rt_dir,
                home_dir=fake_home,
            )
            self.assertTrue(ok_conf)

            # Foreign UID -> REJECTED
            ok_uid, _ = validate_quarantine_target(
                {"rule_id": "malware_hash_match", "finding_class": "confirmed"},
                str(sus_file),
                uid=os.getuid() + 1000,
                runtime_dir=rt_dir,
                home_dir=fake_home,
            )
            self.assertFalse(ok_uid)

            # Persistence rule allowed ONLY inside ~/.config/autostart
            auto_file = fake_home / ".config" / "autostart" / "rogue.desktop"
            auto_file.parent.mkdir(parents=True, exist_ok=True)
            auto_file.write_text("[Desktop Entry]\nName=Rogue\n", encoding="utf-8")
            ok_auto, _ = validate_quarantine_target(
                {"rule_id": "persistence_changed", "finding_class": "suspected"},
                str(auto_file),
                runtime_dir=rt_dir,
                home_dir=fake_home,
            )
            self.assertTrue(ok_auto)
            ok_non_auto, _ = validate_quarantine_target(
                {"rule_id": "persistence_changed", "finding_class": "suspected"},
                str(sus_file),
                runtime_dir=rt_dir,
                home_dir=fake_home,
            )
            self.assertFalse(ok_non_auto)

            # End-to-end GuardianService.quarantine_issue_file() rejects protected .env even if active in DB!
            svc = GuardianService(rt_dir)
            try:
                env_file = Path(td) / ".env"
                env_file.write_text("SECRET=1\n", encoding="utf-8")
                with mock.patch.object(svc, "list_issues", return_value=[{
                    "key": "malware_hash_match:env",
                    "rule_id": "malware_hash_match",
                    "finding_class": "confirmed",
                    "can_quarantine": True,
                    "evidence": {"path": str(env_file)},
                }]):
                    q_res = svc.quarantine_issue_file("malware_hash_match:env")
                self.assertFalse(q_res["ok"])
                self.assertTrue(env_file.exists())
            finally:
                svc.close()

    def test_seven_primary_actions_and_urgency_reason_tr(self) -> None:
        self.assertEqual(set(PRIMARY_ACTION_SEVEN_STATES.values()), {
            "Güncelle",
            "Düzeltmeyi takip et",
            "Güncelleme bekle",
            "Paketi kaldırmayı değerlendir",
            "Yeniden başlat",
            "Karantinaya al",
            "İşlem gerekmiyor",
        })

        # 1. Güncelle
        c1 = build_vulnerability_plain_card({
            "package": "openssl", "installed": "3.0.0", "fixed": "3.0.1", "fix_available": True, "severity": "Critical", "issues": ["CVE-1"],
        })["simple_card"]
        self.assertEqual((c1["primary_action"], c1["primary_action_short_tr"]), ("update", "Güncelle"))
        self.assertEqual(c1["urgency_reason_tr"], "")  # Critical + fix available -> urgency matches severity

        # 2. Düzeltmeyi takip et (upstream commit exists, no distro fix yet + high severity -> urgency_reason_tr explains!)
        c2 = build_vulnerability_plain_card({
            "name": "orjson", "version": "3.13.0", "managed_by": "pacman", "pacman_package": "python-orjson",
            "fix_available": False, "upstream_fix_commit": "abcdef123456", "severity": "High", "issues": ["PYSEC-1"],
        })["simple_card"]
        self.assertEqual((c2["primary_action"], c2["primary_action_short_tr"]), ("follow_fix", "Düzeltmeyi takip et"))
        self.assertTrue(bool(c2["urgency_reason_tr"]))

        # 3. Güncelleme bekle (standby kernel without fix + critical severity -> urgency_reason_tr explains!)
        c3 = build_vulnerability_plain_card({
            "package": "linux-cachyos-lts", "installed": "6.18.68-1", "fix_available": False,
            "impact_scope": "standby_kernel", "is_running_kernel": False, "running_kernel_package": "linux-cachyos",
            "severity": "Critical", "issues": ["CVE-2"],
        })["simple_card"]
        self.assertEqual((c3["primary_action"], c3["primary_action_short_tr"]), ("wait_security_update", "Güncelleme bekle"))
        self.assertIn("çalışmadığı için acil değildir", c3["urgency_reason_tr"])

        # 4. Paketi kaldırmayı değerlendir (with removal_impact safe_to_consider_removal=True)
        c4 = build_vulnerability_plain_card(
            {"package": "old-codec", "installed": "1.0", "managed_by": "pacman", "fix_available": False, "severity": "High", "issues": ["CVE-3"]},
            removal_impact={"package": "old-codec", "checked": True, "installed": True, "is_essential": False, "safe_to_consider_removal": True, "required_by": []},
        )["simple_card"]
        self.assertEqual((c4["primary_action"], c4["primary_action_short_tr"]), ("consider_remove_package", "Paketi kaldırmayı değerlendir"))
        self.assertTrue(bool(c4["urgency_reason_tr"]))

        # 5. Yeniden başlat
        c5 = build_vulnerability_plain_card({"package": "linux-cachyos", "installed": "7.4.0", "reboot_required": True})["simple_card"]
        self.assertEqual((c5["primary_action"], c5["primary_action_short_tr"]), ("reboot_system", "Yeniden başlat"))
        self.assertTrue(bool(c5["urgency_reason_tr"]))

        # 6. Karantinaya al (ONLY confirmed malware)
        with tempfile.TemporaryDirectory(dir="/tmp") as td:
            f = Path(td) / "bad.bin"
            f.write_bytes(b"bad")
            c6 = enrich_issue_for_ui({
                "key": "malware_hash_match:1", "rule_id": "malware_hash_match", "domain": "security",
                "status": "active", "severity": "critical", "finding_class": "confirmed",
                "evidence": {"path": str(f), "threat_name": "Trojan.Test"},
            })["simple_card"]
            self.assertEqual((c6["primary_action"], c6["primary_action_short_tr"]), ("quarantine", "Karantinaya al"))

        # 7. İşlem gerekmiyor
        c7 = build_vulnerability_plain_card({"package": "ripgrep", "installed": "14.1.1", "status": "fixed"})["simple_card"]
        self.assertEqual((c7["primary_action"], c7["primary_action_short_tr"]), ("no_action", "İşlem gerekmiyor"))
        self.assertEqual(c7["verification_status"], "fixed")


class StaleCacheRefreshAndNotificationPruningTests(unittest.TestCase):
    def test_update_all_security_refreshes_stale_caches_and_preserves_when_offline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "actions"
            rt.mkdir(parents=True)
            stale_ts = time.time() - (48 * 3600)
            cov_path = rt / pc.FILE_NAME
            ext_path = rt / "extended-coverage.json"
            cov_orig = {"schema": 2, "checker_version": 2, "attempted_at": stale_ts, "checked_at": stale_ts, "failed": [], "packages": {"pkg-a": {"version": "1.0-1", "status": "audited", "open": [], "checked_at": stale_ts, "checker_version": 2}}}
            ext_orig = {"schema": 1, "checked_at": stale_ts, "categories": {"python_deps": {"status": "audited", "total_count": 10, "clean_count": 10, "affected_count": 0, "items": []}}}
            cov_path.write_text(json.dumps(cov_orig), encoding="utf-8")
            ext_path.write_text(json.dumps(ext_orig), encoding="utf-8")

            g = GuardianService(rt)
            try:
                # 1. Offline: skips without error and preserves existing caches untouched!
                with mock.patch.object(g.feed_manager, "update_all_security", return_value={"ok": False, "status": "offline", "summary_tr": "Çevrimdışı"}):
                    res_off = g.update_all_security(force=True, allow_network=False)
                self.assertTrue(res_off["coverage_refresh"].get("offline"))
                self.assertEqual(json.loads(cov_path.read_text(encoding="utf-8"))["checked_at"], stale_ts)
                self.assertEqual(json.loads(ext_path.read_text(encoding="utf-8"))["checked_at"], stale_ts)

                # 2. Online: attempts both stale package-coverage and extended-coverage refresh!
                calls = {"pkg": 0, "ext": 0}

                def fake_pkg_refresh(_rt, force=False):
                    calls["pkg"] += 1
                    return {"ok": True, "skipped": False, "count": 1}

                def fake_ext_refresh(_rt, force=False, allow_network=True):
                    calls["ext"] += 1
                    return {"ok": True, "skipped": False, "payload": {"categories": {"python_deps": {"status": "audited"}}}}

                with mock.patch.object(g.feed_manager, "update_all_security", return_value={"ok": True, "status": "ok", "summary_tr": "Güncellendi"}), \
                     mock.patch("yaver_linux.agent.guardian.installed_outside_arch", return_value={"pkg-a": "1.1-1"}), \
                     mock.patch("yaver_linux.agent.guardian.refresh_package_coverage", side_effect=fake_pkg_refresh), \
                     mock.patch("yaver_linux.agent.coverage_scanner.refresh_extended_coverage_cache", side_effect=fake_ext_refresh):
                    res_on = g.update_all_security(force=True, allow_network=True)
                self.assertEqual(calls["pkg"], 1)
                self.assertEqual(calls["ext"], 1)
                self.assertTrue(res_on["coverage_refresh"]["package_coverage"]["ok"])
                self.assertTrue(res_on["coverage_refresh"]["extended_coverage"]["ok"])
            finally:
                g.close()

    def test_notification_tracker_prunes_resolved_packages_while_preserving_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td)
            daytime = datetime(2026, 12, 21, 14, 0, tzinfo=TZ_IST)
            delivered: list[dict] = []
            tracker = GuardianNotificationTracker(
                rt,
                send_fn=lambda n: (delivered.append(n) or True),
                now_fn=lambda: daytime,
                workload_fn=lambda: {"gaming": False},
            )
            vulns_open = {
                "available": True,
                "matched": [{
                    "package": "libfoo",
                    "installed": "1.0-1",
                    "fixed": "1.1-1",
                    "fix_available": True,
                    "severity": "High",
                    "issues": ["CVE-2026-5010"],
                }],
                "standby_kernel_vulnerabilities": [],
            }
            ext_open = {
                "categories": {
                    "python_deps": {
                        "status": "affected",
                        "items": [{
                            "name": "orjson",
                            "version": "3.13.0",
                            "managed_by": "pacman",
                            "pacman_package": "python-orjson",
                            "issues": ["PYSEC-2026-4403"],
                            "fix_available": False,
                            "status": "affected",
                        }],
                    }
                }
            }
            r1 = tracker.evaluate(vulnerabilities=vulns_open, extended_coverage=ext_open)
            self.assertEqual(len(r1["delivered"]), 2)
            self.assertEqual(tracker.get_status()["tracked_package_count"], 2)

            # Next scan: both packages were upgraded and no longer appear in observed_records!
            vulns_clean = {"available": True, "matched": [], "standby_kernel_vulnerabilities": []}
            ext_clean = {"categories": {"python_deps": {"status": "audited", "items": []}}}
            r2 = tracker.evaluate(vulnerabilities=vulns_clean, extended_coverage=ext_clean)
            self.assertEqual(len(r2["delivered"]), 0)
            st = tracker.get_status()
            self.assertEqual(st["tracked_package_count"], 0)
            self.assertEqual(st["resolved_package_count"], 2)

            # Re-evaluating the same old alerts after restart still deduplicates via sent_fingerprints
            tracker2 = GuardianNotificationTracker(
                rt,
                send_fn=lambda n: (delivered.append(n) or True),
                now_fn=lambda: daytime,
                workload_fn=lambda: {"gaming": False},
            )
            r3 = tracker2.evaluate(vulnerabilities=vulns_open, extended_coverage=ext_open)
            self.assertEqual(len(r3["delivered"]), 0)
            self.assertEqual(r3["suppressed_duplicates"], 2)


class HealthSecurityQmlDec21Tests(unittest.TestCase):
    def test_qml_labels_five_verification_badges_and_all_primary_actions(self) -> None:
        script = f"""
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["YAVER_DESKTOP_SIDE_EFFECTS"] = "0"
from pathlib import Path
from PySide6.QtCore import QObject, Property, QUrl, Slot, Signal, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem

warnings = []
def handler(mode, ctx, msg):
    if any(k in msg for k in ("ReferenceError", "TypeError", "Error", "Unable to assign", "Binding loop")):
        warnings.append(msg)
qInstallMessageHandler(handler)

app = QGuiApplication(sys.argv)

class FakeAuto(QObject):
    changed = Signal()
    guardianChanged = Signal()
    scanProgressChanged = Signal()
    securityUpdateProgressChanged = Signal()
    def __init__(self):
        super().__init__()
        self.calls = []
        self._followed = []
        self._scan = {{
            "scanned_at": "2026-12-21T10:00:00Z",
            "scanned_at_tr": "21.12.2026 13:00",
            "security": {{"state": "attention"}},
            "health": {{"state": "ok"}},
            "coverage": [],
            "security_cards": [{{
                "id": "vulnerabilities",
                "title": "Güvenlik Açıkları",
                "icon": "bug_shield",
                "status": "attention",
                "status_tr": "İncelenmeli",
                "headline": "2 kayıt",
                "subtitle": "Detay",
                "summary_tr": "Özet",
                "details": [],
                "view": {{
                    "kind": "vulnerabilities",
                    "tracked_count": 1000,
                    "untracked_count": 2,
                    "running_kernel_package": "linux-cachyos",
                    "running_kernel_release": "7.3.10-1-cachyos",
                    "matched": [
                        {{
                            "package": "openssl",
                            "installed": "3.0.0-1",
                            "fixed": "3.0.1-1",
                            "fix_available": True,
                            "card_key": "vuln:openssl",
                            "short_title": "openssl — Paket güvenlik açığı",
                            "severity_label": "Yüksek",
                            "severity_tier": "critical",
                            "verification_status": "verified_affected",
                            "verification_label_tr": "Doğrulanmış açık",
                            "plain_what": "openssl paketinde açık bulundu.",
                            "plain_affects_me": "Evet — aktif sistem etkileniyor.",
                            "plain_risk": "Yüksek önem",
                            "what_to_do_tr": "Onaylı sistem güncellemesi uygula.",
                            "recommended_action": "update_system",
                            "primary_action": "update",
                            "primary_action_label_tr": "Güncelle",
                            "technical_details": {{"package": "openssl", "identifiers": ["CVE-2026-1001"]}},
                        }},
                        {{
                            "package": "brave-bin",
                            "installed": "1:1.101.66-1",
                            "fixed": "159.0.8154.120",
                            "fix_available": False,
                            "card_key": "vuln:brave-bin",
                            "short_title": "brave-bin — Olası eşleşme",
                            "severity_label": "Düşük",
                            "severity_tier": "attention",
                            "verification_status": "potential_match",
                            "verification_label_tr": "Olası eşleşme",
                            "plain_what": "Debian vekil kaydı eşleşti.",
                            "plain_affects_me": "Olası eşleşme — üretici notu doğrulanmalı.",
                            "plain_risk": "Düşük önem",
                            "urgency_reason_tr": "Doğrudan Arch eşleşmesi değildir.",
                            "what_to_do_tr": "Düzeltmeyi takip et.",
                            "recommended_action": "wait_security_update",
                            "primary_action": "follow_fix",
                            "primary_action_label_tr": "Düzeltmeyi takip et",
                            "technical_details": {{"package": "brave-bin", "identifiers": ["DEBIAN-CVE-2026-2002"]}},
                        }},
                        {{
                            "package": "old-codec",
                            "installed": "1.0-1",
                            "fix_available": False,
                            "card_key": "vuln:old-codec",
                            "short_title": "old-codec — Kaldırma adayı",
                            "severity_label": "İncelenmeli",
                            "severity_tier": "attention",
                            "verification_status": "verified_affected",
                            "verification_label_tr": "Doğrulanmış açık",
                            "plain_what": "Düzeltmesi yok.",
                            "plain_affects_me": "Başka paket zorunlu istemiyor.",
                            "plain_risk": "Orta",
                            "what_to_do_tr": "Paketi kaldırmayı değerlendir.",
                            "recommended_action": "consider_remove_package",
                            "primary_action": "consider_remove_package",
                            "primary_action_label_tr": "Paketi kaldırmayı değerlendir",
                            "technical_details": {{"package": "old-codec"}},
                        }},
                        {{
                            "package": "linux-cachyos",
                            "installed": "7.4.0-1",
                            "card_key": "vuln:linux-cachyos",
                            "short_title": "linux-cachyos — Yeniden başlat",
                            "severity_label": "İncelenmeli",
                            "severity_tier": "attention",
                            "verification_status": "fixed",
                            "verification_label_tr": "Düzeltildi",
                            "plain_what": "Yeni çekirdek kurulu.",
                            "plain_affects_me": "Eski çekirdek hâlâ çalışıyor.",
                            "plain_risk": "Düşük",
                            "what_to_do_tr": "Yeniden başlat.",
                            "recommended_action": "reboot_system",
                            "primary_action": "reboot_system",
                            "primary_action_label_tr": "Yeniden başlat",
                            "technical_details": {{"package": "linux-cachyos"}},
                        }},
                        {{
                            "package": "ripgrep",
                            "installed": "14.1.1-1",
                            "card_key": "vuln:ripgrep",
                            "short_title": "ripgrep — Etkilenmiyor",
                            "severity_label": "Bilinen açık yok",
                            "severity_tier": "clean",
                            "verification_status": "unaffected",
                            "verification_label_tr": "Etkilenmiyor",
                            "plain_what": "Bilinen açık yok.",
                            "plain_affects_me": "Etkilenmiyor.",
                            "plain_risk": "Normal",
                            "what_to_do_tr": "İşlem gerekmiyor.",
                            "recommended_action": "no_action_needed",
                            "primary_action": "no_action",
                            "primary_action_label_tr": "İşlem gerekmiyor",
                            "technical_details": {{"package": "ripgrep"}},
                        }},
                    ],
                    "standby_kernel_vulnerabilities": [{{
                        "package": "linux-cachyos-lts",
                        "installed": "6.18.68-1",
                        "impact_scope": "standby_kernel",
                        "severity_label": "İncelenmeli",
                        "severity_tier": "attention",
                        "verification_status": "verified_affected",
                        "verification_label_tr": "Doğrulanmış açık",
                        "short_title": "linux-cachyos-lts — Yedek çekirdek",
                        "plain_what": "Yedek çekirdek kaydı.",
                        "plain_affects_me": "Şu an hayır.",
                        "plain_risk": "Orta",
                        "what_to_do_tr": "Güncelleme bekle.",
                        "recommended_action": "wait_security_update",
                        "primary_action": "wait_security_update",
                        "primary_action_label_tr": "Güncelleme bekle",
                    }}],
                    "needs_review": [{{
                        "package": "linux-cachyos-lts",
                        "impact_scope": "standby_kernel",
                        "short_title": "DUPLICATE_MUST_NOT_SHOW",
                    }}],
                }},
            }}],
            "health_cards": [],
        }}
    @Property(bool, notify=changed)
    def busy(self): return False
    @Property(str, notify=changed)
    def statusMessage(self): return ""
    @Property(bool, notify=guardianChanged)
    def guardianEnabled(self): return True
    @Property(bool, notify=guardianChanged)
    def guardianRealtimeEnabled(self): return True
    @Property(bool, notify=guardianChanged)
    def guardianAntivirusRealtimeEnabled(self): return False
    @Property(bool, notify=guardianChanged)
    def guardianSpokenCritical(self): return False
    @Property("QVariantMap", notify=guardianChanged)
    def guardianRealtimeStatus(self): return {{"active": True}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianAccessMonitor(self): return {{}}
    @Property(bool, notify=guardianChanged)
    def guardianAccessBusy(self): return False
    @Property("QVariantMap", notify=guardianChanged)
    def guardianLastScan(self): return self._scan
    @Property("QVariantMap", notify=guardianChanged)
    def guardianExtendedCoverage(self): return {{}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianDashboardSummary(self): return {{}}
    @Property("QVariantList", notify=guardianChanged)
    def guardianSixBlocks(self): return [
        {{"id": "recommended_safe_actions", "title_tr": "Önerilen Güvenli İşlemler", "tier": "clean", "count": 1, "headline_tr": "Hazır", "detail_tr": "", "items_preview": []}},
    ]
    @Property("QVariantMap", notify=guardianChanged)
    def guardianReportManifest(self): return {{}}
    @Property("QVariantList", notify=guardianChanged)
    def guardianIssuesActive(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianIssuesAcknowledged(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianIssuesResolved(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianHistory(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianCustomRules(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianQuarantineItems(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianPermissions(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianFollowedSecurityPackages(self): return self._followed
    @Property("QVariantMap", notify=guardianChanged)
    def guardianFeedState(self): return {{"last_security_update_tr": "21.12.2026 13:05"}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianLastFileScan(self): return {{}}
    @Property("QVariantMap", notify=scanProgressChanged)
    def guardianScanProgress(self): return {{"running": False}}
    @Property("QVariantMap", notify=securityUpdateProgressChanged)
    def guardianSecurityUpdateProgress(self): return {{"running": False}}
    @Property(bool, notify=securityUpdateProgressChanged)
    def guardianSecurityUpdating(self): return False
    @Property("QVariantMap", notify=guardianChanged)
    def guardianEnginesStatus(self): return {{}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianDaemonStatus(self): return {{}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianLastRemediation(self): return {{}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianSecurityInvestigation(self): return {{}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianQuickScanSchedule(self): return {{"enabled": True, "frequency": "daily", "hour": 13, "minute": 0}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianFullScanSchedule(self): return {{"enabled": True, "frequency": "weekly", "weekday": 6, "hour": 21, "minute": 0}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianDeferredScanStatus(self): return {{}}
    @Property(str, notify=changed)
    def guardianNextScanText(self): return ""
    @Property(int, notify=guardianChanged)
    def guardianInterval(self): return 300
    @Property("QVariantMap", notify=guardianChanged)
    def guardianThresholds(self): return {{}}
    @Property("QVariantList", constant=True)
    def guardianRuleMetrics(self): return []
    @Slot(bool)
    def setSecurityPageActive(self, _v): pass
    @Slot(bool)
    def setHealthPageActive(self, _v): pass
    @Slot(str)
    def investigateGuardianBlockWithYaver(self, bid): self.calls.append(("block", bid))
    @Slot(str)
    def investigateGuardianCardWithYaver(self, cid): self.calls.append(("card", cid))
    @Slot(str, str)
    def followSecurityUpdate(self, pkg, ck):
        self.calls.append(("follow", pkg, ck))
        self._followed.append({{"package": pkg, "card_key": ck}})
        self.guardianChanged.emit()
    @Slot(str)
    def quarantineGuardianIssue(self, key): self.calls.append(("quarantine", key))

auto = FakeAuto()
class FakeBackend(QObject):
    @Property(QObject, constant=True)
    def automation(self): return auto
    @Property(str, constant=True)
    def themeName(self): return "obsidian"
    @Property(bool, constant=True)
    def reducedMotion(self): return True
    @Slot(str, str, str, str)
    def updateAppContextState(self, *a): pass

backend = FakeBackend()
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("backend", backend)
ui_dir = Path({str(REPO_ROOT / "src/yaver_linux/ui")!r})
engine.addImportPath(str(ui_dir))
host = '''
import QtQuick
import QtQuick.Controls
ApplicationWindow {{
    width: 1280; height: 860; visible: true
    HealthSecurityPage {{
        id: page
        objectName: "secRoot"
        anchors.fill: parent
        scope: "security"
    }}
}}
'''
engine.loadData(host.encode("utf-8"), QUrl.fromLocalFile(str(ui_dir / "Dec21AccHost.qml")))
assert engine.rootObjects(), f"QML load failed: {{warnings}}"
win = engine.rootObjects()[0]
for _ in range(8): app.processEvents()

def all_nodes():
    seen = set()
    out = []
    stack = [win]
    if hasattr(win, "contentItem") and win.contentItem() is not None:
        stack.append(win.contentItem())
    while stack:
        cur = stack.pop()
        if cur is None or id(cur) in seen:
            continue
        seen.add(id(cur))
        out.append(cur)
        if hasattr(cur, "childItems"):
            for ch in cur.childItems():
                stack.append(ch)
        if hasattr(cur, "children"):
            for ch in cur.children():
                stack.append(ch)
        if hasattr(cur, "contentItem") and callable(cur.contentItem):
            ci = cur.contentItem()
            if ci is not None:
                stack.append(ci)
        elif hasattr(cur, "property"):
            try:
                ci = cur.property("contentItem")
                if isinstance(ci, QObject):
                    stack.append(ci)
            except Exception:
                pass
    return out

def find_all(obj, name):
    return [c for c in all_nodes() if c.objectName() == name]

# 1. Exact updated hero button & timestamp labels
upd_btn = find_all(win, "guardianUpdateAllBtn")[0]
assert str(upd_btn.property("text")) == "Güvenlik veritabanını güncelle", upd_btn.property("text")
last_upd = find_all(win, "guardianLastUpdateText")[0]
assert str(last_upd.property("text")) == "Son güvenlik veritabanı güncellemesi: 21.12.2026 13:05", last_upd.property("text")

# 2. Redundant preview button removed from recommended_safe_actions block
assert not find_all(win, "guardianBlockPreviewUpdatesBtn"), "Redundant preview button should be removed"

# 3. Open vulnerabilities dialog & inspect VulnerabilityPlainCard badges, 4-question structure, standby dedup, and action wiring
page = find_all(win, "secRoot")[0]
page.openCardDetail("vulnerabilities")
for _ in range(8): app.processEvents()

sev_texts = [str(ch.property("text")) for c in find_all(win, "vulnSeverityBadge") for ch in (c.childItems() if hasattr(c, "childItems") else c.findChildren(QObject)) if ch.property("text") is not None]
ver_texts = [str(ch.property("text")) for c in find_all(win, "vulnVerificationBadge") for ch in (c.childItems() if hasattr(c, "childItems") else c.findChildren(QObject)) if ch.property("text") is not None]
assert "Yüksek" in sev_texts, f"severity_label 'Yüksek' crushed: {{sev_texts}}"
assert "Düşük" in sev_texts, f"severity_label 'Düşük' crushed: {{sev_texts}}"
assert "Doğrulanmış açık" in ver_texts, ver_texts
assert "Olası eşleşme" in ver_texts, ver_texts
assert "Düzeltildi" in ver_texts, ver_texts
assert "Etkilenmiyor" in ver_texts, ver_texts

# Verify standby duplicate in needs_review is filtered out
titles = [str(c.property("text")) for c in find_all(win, "vulnShortTitle")]
assert "DUPLICATE_MUST_NOT_SHOW" not in titles, titles

# Verify 4 plain-Turkish sections exist
assert find_all(win, "vulnWhatFoundText"), "Ne bulundu missing"
assert find_all(win, "vulnAffectsMeText"), "Bilgisayarım gerçekten etkileniyor mu missing"
assert find_all(win, "vulnRiskText"), "Risk nedir missing"
assert find_all(win, "vulnWhatToDoText"), "Ne yapmalıyım missing"

# Click primary action buttons for update, follow_fix, consider_remove_package, reboot_system; check no_action is disabled
btns = find_all(win, "vulnPrimaryActionBtn")
by_text = {{str(b.property("text")): b for b in btns}}
assert "Güncelle" in by_text and "Düzeltmeyi takip et" in by_text and "Paketi kaldırmayı değerlendir" in by_text and "Yeniden başlat" in by_text and "İşlem gerekmiyor" in by_text, list(by_text)
assert not bool(by_text["İşlem gerekmiyor"].property("enabled")), "no_action button must be disabled"
by_text["Güncelle"].clicked.emit()
by_text["Düzeltmeyi takip et"].clicked.emit()
by_text["Paketi kaldırmayı değerlendir"].clicked.emit()
by_text["Yeniden başlat"].clicked.emit()
for _ in range(5): app.processEvents()
assert ("block", "pending_security_updates") in auto.calls, auto.calls
assert ("follow", "brave-bin", "vuln:brave-bin") in auto.calls, auto.calls
assert ("card", "vulnerabilities") in auto.calls, auto.calls

assert not warnings, f"QML runtime warnings: {{warnings}}"
print("DEC21_ACCURACY_QML_OK")
"""
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT / "src")
        r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=45, env=env, check=False)
        self.assertEqual(r.returncode, 0, f"STDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
        self.assertIn("DEC21_ACCURACY_QML_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
