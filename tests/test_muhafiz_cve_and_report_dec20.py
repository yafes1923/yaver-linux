"""Öncelik 2 Muhafız regresyon testleri (2026-12-20):
- Brave 159.0.8154.107 6 DEBIAN-CVE elemesi, OSV sayfalama fail-closed, package_coverage v1->v2
- Python 79 bağımlılık / 1 orjson ayrımı, /v1/vulns/{id} git commit vs semver, pacman vs venv
- Aktif vs yedek LTS çekirdek impact_scope='standby_kernel' ayrımı
- classify_pending_security_updates 3 sınıf
- guardian.inspect_report sayfalı <4500 krk sınırı, report_manifest, deferred bütçe koruması
- 5 soruluk sade kart, 6 blokluk özet, Yaver ile incele tam bağlamı (~ maskeleme & sıfır sır)
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import types
import unittest

from yaver_linux.agent import coverage_scanner as cs
from yaver_linux.agent import package_coverage as pc
from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES, model_tool_payload
from yaver_linux.agent.domain_guides import guides_for
from yaver_linux.agent.guardian import (
    GuardianService,
    _apply_package_coverage,
    classify_pending_security_updates,
    query_osv_for_third_party_packages,
    verify_osv_records_for_version,
)
from yaver_linux.agent.guardian_alerts import (
    build_vulnerability_plain_card,
    enrich_issue_for_ui,
    is_confirmed_threat,
)
from yaver_linux.agent.registry import CapabilityRegistry


class BraveCveAndCoverageV2Tests(unittest.TestCase):
    def test_brave_159_0_8154_107_filters_all_six_fixed_debian_cves(self) -> None:
        osv_details = {
            "DEBIAN-CVE-2026-147884": {
                "id": "DEBIAN-CVE-2026-147884",
                "details": "Inappropriate implementation in Extensions in Google Chrome on Windows prior to 159.0.8154.58 allowed an attacker to bypass policy.",
                "affected": [{"package": {"ecosystem": "Debian:12", "name": "chromium"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}]}],
            },
            "DEBIAN-CVE-2026-147895": {
                "id": "DEBIAN-CVE-2026-147895",
                "details": "Use after free in WebGPU in Google Chrome prior to 159.0.8154.58.",
                "affected": [{"package": {"ecosystem": "Debian:12", "name": "chromium"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}]}],
            },
            "DEBIAN-CVE-2026-147986": {
                "id": "DEBIAN-CVE-2026-147986",
                "details": "Out of bounds memory access in V8 in Google Chrome prior to 159.0.8154.107.",
                "affected": [{"package": {"ecosystem": "Debian:12", "name": "chromium"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}]}],
            },
            "DEBIAN-CVE-2026-148009": {
                "id": "DEBIAN-CVE-2026-148009",
                "details": "Heap buffer overflow in Skia in Google Chrome prior to 159.0.8154.107.",
                "affected": [{"package": {"ecosystem": "Debian:12", "name": "chromium"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}]}],
            },
            "DEBIAN-CVE-2026-148081": {
                "id": "DEBIAN-CVE-2026-148081",
                "details": "Type Confusion in V8 in Google Chrome prior to 159.0.8154.107.",
                "affected": [{"package": {"ecosystem": "Debian:12", "name": "chromium"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}]}],
            },
            "DEBIAN-CVE-2026-153128": {
                "id": "DEBIAN-CVE-2026-153128",
                "details": "Insufficient validation in Blink in Google Chrome prior to 159.0.8154.107.",
                "affected": [{"package": {"ecosystem": "Debian:12", "name": "chromium"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}]}],
            },
        }
        v_res = verify_osv_records_for_version(
            list(osv_details),
            "159.0.8154.107",
            fetch_detail=osv_details.__getitem__,
            host_os="linux",
            ecosystem_hint="Debian:12",
        )
        self.assertEqual(v_res["affected"], [])
        self.assertEqual(v_res["unverified"], [])
        self.assertEqual(len(v_res["not_applicable"]), 6)

        def fake_fetch(url: str, body=None):
            if url.endswith("/v1/querybatch"):
                qs = body["queries"]
                if len(qs) == 2:
                    return {
                        "results": [
                            {"vulns": [{"id": "DEBIAN-CVE-2024-0001"}]},
                            {"vulns": [{"id": k} for k in list(osv_details)[:3]], "next_page_token": "p2"},
                        ]
                    }
                if qs[0].get("page_token") == "p2":
                    return {"results": [{"vulns": [{"id": k} for k in list(osv_details)[3:]]}]}
            if "/v1/vulns/" in url:
                vid = url.rsplit("/", 1)[-1]
                return osv_details[vid]
            raise AssertionError(f"Unexpected URL: {url}")

        res = query_osv_for_third_party_packages(
            {"brave-bin": "1:1.101.66-1"},
            allow_network=True,
            chromium_version="159.0.8154.107",
            fetch_fn=fake_fetch,
        )
        self.assertTrue(res["available"])
        self.assertTrue(res["positive_control_verified"])
        self.assertFalse(res["pagination_incomplete"])
        self.assertEqual(res["coverage_status"], "audited")
        self.assertEqual(res["matched"], [])
        self.assertEqual(res["checked_packages"][0]["pages_fetched"], 2)
        self.assertEqual(res["checked_packages"][0]["filtered_not_applicable_count"], 6)

    def test_osv_pagination_incomplete_is_marked_unverified_not_audited(self) -> None:
        def endless_pages(url: str, body=None):
            if url.endswith("/v1/querybatch"):
                qs = body["queries"]
                if len(qs) == 2:
                    return {
                        "results": [
                            {"vulns": [{"id": "CTRL-1"}]},
                            {"vulns": [{"id": "DEBIAN-CVE-2026-1"}], "next_page_token": "tok-2"},
                        ]
                    }
                return {"results": [{"vulns": [{"id": "DEBIAN-CVE-2026-2"}], "next_page_token": "tok-more"}]}
            raise AssertionError("Detail fetch should not run when pagination failed")

        res = query_osv_for_third_party_packages(
            {"brave-bin": "1:1.101.66-1"},
            allow_network=True,
            chromium_version="159.0.8154.107",
            fetch_fn=endless_pages,
            max_pages=2,
        )
        self.assertTrue(res["positive_control_verified"])
        self.assertTrue(res["pagination_incomplete"])
        self.assertFalse(res["available"])
        self.assertEqual(res["coverage_status"], "unverified")

    def test_package_coverage_v1_cache_invalidated_and_not_copied_as_fresh(self) -> None:
        self.assertEqual(pc.SCHEMA, 2)
        self.assertEqual(pc.CHECKER_VERSION, 2)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / pc.FILE_NAME
            now = 1_800_000_000.0
            # Write stale SCHEMA=1 cache (like old .runtime/actions/package-coverage.json)
            p.write_text(json.dumps({
                "schema": 1,
                "attempted_at": now - 10,
                "checked_at": now - 10,
                "failed": [],
                "packages": {
                    "brave-bin": {
                        "version": "1:1.101.66-1",
                        "status": "affected",
                        "open": ["DEBIAN-CVE-2026-147884"],
                        "checked_at": now - 10,
                    }
                },
            }), encoding="utf-8")
            self.assertEqual(pc.load(p), {})
            self.assertTrue(pc.is_due(p, {"brave-bin": "1:1.101.66-1"}, now=now))
            called = {"brave": 0}

            def fresh_brave():
                called["brave"] += 1
                return {"status": "audited", "open": [], "unverified_open": [], "reason_tr": "Temiz"}

            data = pc.refresh(
                p,
                {"brave-bin": "1:1.101.66-1"},
                fetch=lambda *a, **kw: {},
                facts=lambda _n: {"repo": "", "signed": True, "has_code": True},
                brave=fresh_brave,
                now=now,
            )
            self.assertEqual(called["brave"], 1)
            self.assertEqual(data["schema"], 2)
            self.assertEqual(data["checker_version"], 2)
            self.assertEqual(data["packages"]["brave-bin"]["status"], "audited")
            self.assertEqual(data["packages"]["brave-bin"]["checker_version"], 2)
            self.assertFalse(pc.is_due(p, {"brave-bin": "1:1.101.66-1"}, now=now + 120))


class PythonOrjsonAndCoverageScannerTests(unittest.TestCase):
    def test_python_79_deps_1_orjson_pacman_detail_no_pip_advice(self) -> None:
        pkgs = {f"cleanpkg-{i:02d}": ("1.0.0", "venv") for i in range(78)}
        pkgs["orjson"] = ("3.13.0", "system-site-packages")
        paths = {"orjson": "/usr/lib/python3.14/site-packages/orjson"}

        commit_sha = "1234567890abcdef1234567890abcdef12345678"
        vuln_db = {
            "PYSEC-2026-4403": {"id": "PYSEC-2026-4403", "aliases": ["CVE-2026-4403"], "summary": "orjson recursion flaw", "affected": []},
            "PYSEC-2026-4404": {"id": "PYSEC-2026-4404", "aliases": ["CVE-2026-4404"], "summary": "orjson parser DoS", "affected": []},
            "PYSEC-2026-4405": {"id": "PYSEC-2026-4405", "aliases": ["CVE-2026-4405"], "summary": "orjson buffer issue", "affected": []},
            "PYSEC-2026-4406": {
                "id": "PYSEC-2026-4406",
                "aliases": ["CVE-2026-4406"],
                "database_specific": {"severity": "HIGH"},
                "summary": "orjson serialization bug",
                "affected": [{"ranges": [{"type": "GIT", "events": [{"introduced": "0"}, {"fixed": commit_sha}]}]}],
            },
        }

        def fake_fetch(url: str, body=None, **_kw):
            if url.endswith("/v1/querybatch"):
                res = []
                for q in body["queries"]:
                    nm = q["package"]["name"]
                    if nm == "requests":
                        res.append({"vulns": [{"id": "PYSEC-2023-74"}]})
                    elif nm == "orjson":
                        res.append({"vulns": [{"id": k} for k in sorted(vuln_db)]})
                    else:
                        res.append({"vulns": []})
                return {"results": res}
            vid = url.rsplit("/", 1)[-1]
            return vuln_db[vid]

        def fake_run(cmd, **_kw):
            self.assertEqual(cmd[:2], ["pacman", "-Qo"])
            return types.SimpleNamespace(
                returncode=0,
                stdout="/usr/lib/python3.14/site-packages/orjson is owned by python-orjson 3.13.0-1.1\n",
            )

        rep = cs.audit_python_dependencies(
            packages=pkgs,
            package_paths=paths,
            fetch_fn=fake_fetch,
            run_fn=fake_run,
            which_fn=lambda name: "/usr/bin/pacman" if name == "pacman" else None,
            allow_network=True,
        )
        self.assertEqual(rep["status"], "affected")
        self.assertEqual(rep["total_count"], 79)
        self.assertEqual(rep["clean_count"], 78)
        self.assertEqual(rep["affected_count"], 1)
        self.assertEqual(len(rep["items"]), 1)
        item = rep["items"][0]
        self.assertEqual(item["name"], "orjson")
        self.assertEqual(item["managed_by"], "pacman")
        self.assertEqual(item["pacman_package"], "python-orjson")
        self.assertFalse(item["fix_available"])
        self.assertEqual(item["fixed_version"], "")
        self.assertEqual(item["upstream_fix_commit"], commit_sha)
        self.assertIn("CVE-2026-4406", item["cve_aliases"])
        self.assertIn("python-orjson", item["remediation_tr"])
        self.assertIn("değiştirmeyin", item["remediation_tr"])
        self.assertNotIn("pip install", item["remediation_tr"].lower())

        # Verify venv package with real semver fixed version
        venv_rep = cs.audit_python_dependencies(
            packages={"demo-lib": ("1.0.0", "venv")},
            fetch_fn=lambda url, body=None, **_kw: (
                {"results": [{"vulns": [{"id": "PYSEC-2026-9999"}]}, {"vulns": [{"id": "CTRL"}]}]}
                if url.endswith("/v1/querybatch")
                else {
                    "id": "PYSEC-2026-9999",
                    "aliases": ["CVE-2026-9999"],
                    "summary": "demo bug",
                    "affected": [{"ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "1.2.0"}]}]}],
                }
            ),
            allow_network=True,
        )
        v_item = venv_rep["items"][0]
        self.assertEqual(v_item["managed_by"], "venv")
        self.assertTrue(v_item["fix_available"])
        self.assertEqual(v_item["fixed_version"], "1.2.0")


class StandbyKernelAndPendingUpdatesTests(unittest.TestCase):
    def test_standby_lts_kernel_separated_from_active_system(self) -> None:
        out = {"matched": [], "standby_kernel_vulnerabilities": [], "needs_review": []}
        rows = {
            "linux-cachyos": {"version": "7.3.9-2", "status": "audited", "open": [], "fixable": [], "reason_tr": "Temiz"},
            "linux-cachyos-lts": {
                "version": "6.18.68-1",
                "status": "affected",
                "open": ["CVE-2026-98972", "CVE-2026-98960"],
                "fixable": ["CVE-2026-98972", "CVE-2026-98960"],
                "fixed_version": "6.18.69",
                "reason_tr": "2 kayıt 6.18.69 sürümünde düzeltildi.",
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
            running_kernel_release="7.3.9-2-cachyos",
        )
        # Active matched MUST NOT contain standby LTS kernel!
        self.assertEqual(out["matched"], [])
        self.assertEqual(len(out["standby_kernel_vulnerabilities"]), 1)
        lts = out["standby_kernel_vulnerabilities"][0]
        self.assertEqual(lts["package"], "linux-cachyos-lts")
        self.assertIs(lts["is_running_kernel"], False)
        self.assertEqual(lts["running_kernel_package"], "linux-cachyos")
        self.assertEqual(lts["running_kernel_release"], "7.3.9-2-cachyos")
        self.assertEqual(lts["impact_scope"], "standby_kernel")
        self.assertIn("Şu an hayır", lts["plain_affects_me"])
        # standby LTS kernel is kept strictly in standby_kernel_vulnerabilities (no duplicate in needs_review)
        self.assertEqual(len(out["needs_review"]), 1)
        self.assertEqual(out["needs_review"][0]["package"], "brave-bin")

        # If LTS IS the running kernel, it goes to matched with impact_scope='active_system'
        out2 = {"matched": [], "standby_kernel_vulnerabilities": [], "needs_review": []}
        _apply_package_coverage(
            out2,
            {"linux-cachyos-lts": rows["linux-cachyos-lts"]},
            running_kernel_pkg="linux-cachyos-lts",
            running_kernel_release="6.18.68-1-cachyos-lts",
        )
        self.assertEqual(len(out2["matched"]), 1)
        self.assertEqual(out2["standby_kernel_vulnerabilities"], [])
        self.assertIs(out2["matched"][0]["is_running_kernel"], True)
        self.assertEqual(out2["matched"][0]["impact_scope"], "active_system")

    def test_classify_pending_security_updates_three_classes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "actions"
            rt.mkdir(parents=True)
            (rt / "arch_advisories_cache.json").write_text(json.dumps([
                {
                    "name": "AVG-9001",
                    "packages": ["curl"],
                    "status": "fixed",
                    "severity": "High",
                    "fixed": "8.12.0-1",
                    "issues": ["CVE-2026-1001"],
                }
            ]), encoding="utf-8")
            (rt / "package-coverage.json").write_text(json.dumps({
                "schema": 2,
                "checker_version": 2,
                "packages": {
                    "linux-cachyos-lts": {
                        "version": "6.18.68-1",
                        "status": "affected",
                        "fixable": ["CVE-2026-98972"],
                        "fixed_version": "6.18.69",
                        "checker_version": 2,
                    },
                    "onlyoffice-bin": {
                        "version": "10.0.0-1",
                        "status": "unverified",
                        "open": [],
                        "checker_version": 2,
                    },
                },
            }), encoding="utf-8")
            (rt / "extended-coverage.json").write_text(json.dumps({
                "schema": 1,
                "checked_at": 1_800_000_000.0,
                "categories": {
                    "python_deps": {
                        "status": "affected",
                        "total_count": 79,
                        "clean_count": 78,
                        "affected_count": 1,
                        "items": [{
                            "name": "orjson",
                            "version": "3.13.0",
                            "pacman_package": "python-orjson",
                            "managed_by": "pacman",
                            "issues": ["PYSEC-2026-4403"],
                            "fix_available": False,
                            "fixed_version": "",
                            "status": "affected",
                        }],
                    }
                },
            }), encoding="utf-8")

            rows = [
                {"name": "curl", "old_version": "8.11.0-1", "new_version": "8.12.0-1"},
                {"name": "linux-cachyos-lts", "old_version": "6.18.68-1", "new_version": "6.18.69-1"},
                {"name": "openssl", "old_version": "3.4.0-1", "new_version": "3.4.1-1"},
                {"name": "onlyoffice-bin", "old_version": "10.0.0-1", "new_version": "10.0.1-1"},
                {"name": "python-orjson", "old_version": "3.13.0-1.1", "new_version": "3.13.0-2.1"},
                {"name": "htop", "old_version": "3.3.0-1", "new_version": "3.3.1-1"},
            ]
            res = classify_pending_security_updates(rt, rows, running_kernel_pkg="linux-cachyos")
            by_name = {x["name"]: x for x in res["items"]}
            self.assertEqual(by_name["curl"]["classification"], "confirmed_security_fix")
            self.assertEqual(by_name["linux-cachyos-lts"]["classification"], "confirmed_security_fix")
            self.assertTrue(by_name["linux-cachyos-lts"]["is_standby_kernel"])
            self.assertEqual(by_name["openssl"]["classification"], "security_sensitive_unverified")
            self.assertEqual(by_name["onlyoffice-bin"]["classification"], "security_sensitive_unverified")
            self.assertEqual(by_name["python-orjson"]["classification"], "security_sensitive_unverified")
            self.assertEqual(by_name["htop"]["classification"], "regular_update")
            self.assertEqual(res["counts"], {
                "confirmed_security_fix": 2,
                "security_sensitive_unverified": 3,
                "regular_update": 1,
            })


class InspectReportSixBlocksAndInvestigationTests(unittest.TestCase):
    def _seed_guardian(self, td: str) -> GuardianService:
        actions_dir = Path(td) / "actions"
        actions_dir.mkdir(parents=True, exist_ok=True)
        # Seed v2 package-coverage with 30 unverified packages + standby LTS
        pkgs = {
            f"thirdparty-pkg-{i:02d}": {
                "version": "1.0-1",
                "status": "unverified",
                "open": [],
                "checked_at": 1_800_000_000.0,
                "checker_version": 2,
                "reason_tr": "Üçüncü parti paket için bağımsız güvenlik beslemesi bulunamadı; üretici sürüm notları izlenmeli.",
            }
            for i in range(30)
        }
        pkgs["linux-cachyos-lts"] = {
            "version": "6.18.68-1",
            "status": "affected",
            "open": ["CVE-2026-98972"],
            "fixable": ["CVE-2026-98972"],
            "fixed_version": "6.18.69",
            "checked_at": 1_800_000_000.0,
            "checker_version": 2,
            "reason_tr": "kernel.org kayıtlarında 6.18.68 için 1 düzeltilebilir kayıt var.",
        }
        (actions_dir / pc.FILE_NAME).write_text(json.dumps({
            "schema": 2, "checker_version": 2, "attempted_at": 1_800_000_000.0,
            "checked_at": 1_800_000_000.0, "failed": [], "packages": pkgs,
        }), encoding="utf-8")
        (actions_dir / "extended-coverage.json").write_text(json.dumps({
            "schema": 1,
            "checked_at": 1_800_000_000.0,
            "categories": {
                "python_deps": {
                    "status": "affected",
                    "total_count": 79,
                    "clean_count": 78,
                    "affected_count": 1,
                    "note_tr": "79 Python bağımlılığının 78 tanesi temiz; yalnız 1 pakette (orjson 3.13.0) OSV PyPI kaydı bulundu.",
                    "items": [{
                        "name": "orjson",
                        "version": "3.13.0",
                        "origin": "system-site-packages",
                        "managed_by": "pacman",
                        "pacman_package": "python-orjson",
                        "issues": ["PYSEC-2026-4403", "PYSEC-2026-4404", "PYSEC-2026-4405", "PYSEC-2026-4406"],
                        "cve_aliases": ["CVE-2026-4403"],
                        "fixed_version": "",
                        "fix_available": False,
                        "upstream_fix_commit": "a" * 40,
                        "remediation_tr": "`orjson` sistem paket yöneticisi (`python-orjson`) ile kuruludur; `pip` ile değiştirmeyin.",
                        "status": "affected",
                    }],
                },
                "aur": {"status": "audited", "count": 0, "note_tr": "AUR yok", "items": []},
                "flatpak": {"status": "not_installed", "count": 0, "eol_runtimes": [], "note_tr": "Flatpak yok"},
                "appimage": {"status": "unverified", "count": 1, "note_tr": "1 AppImage", "items": [{"name": "Demo.AppImage", "status": "unverified"}]},
                "local_executables": {"status": "unverified", "count": 2, "note_tr": "2 yerel araç", "items": []},
                "ai_and_desktop_components": {"status": "unverified", "count": 1, "note_tr": "1 bileşen", "items": []},
            },
        }), encoding="utf-8")
        g = GuardianService(actions_dir)
        # Ingest synthetic Dec 19 grep-like ambiguous cookie event with raw /home path + secret token
        g.ingest_realtime_finding({
            "id": "evt-grep-dec19",
            "rule_id": "realtime_cookie_access",
            "domain": "security",
            "severity": "high",
            "finding_class": "confirmed",  # attribution-only -> must still NOT be marked confirmed threat!
            "component": "Tarayıcı Gizliliği",
            "title_tr": "Beklenmeyen uygulama tarayıcı çerez alanına erişti",
            "measurements_tr": "grep uygulaması Brave çerez klasörüne erişti",
            "possible_cause_tr": "Kullanıcı arama komutu veya beklenmeyen araç erişimi",
            "recommended_action_tr": "Kendi başlattığınız işlem değilse inceleyin.",
            "evidence": {
                "category": "browser_cookies",
                "tag": "brave",
                "path": "/home/secretuser/.config/BraveSoftware/Brave-Browser/Default/Cookies",
                "debug_note": "token=TOP_SECRET_TOKEN_999",
                "accessors": [{"pid": 4321, "name": "grep", "exe": "/usr/bin/grep", "package": "grep"}],
            },
        })
        return g

    def test_inspect_report_pagination_under_4500_chars_and_deferred_capability(self) -> None:
        self.assertNotIn("guardian.inspect_report", CORE_TOP_LEVEL_CAPABILITIES)
        with tempfile.TemporaryDirectory() as td:
            g = self._seed_guardian(td)
            try:
                reg = CapabilityRegistry()
                g.register_capabilities(reg)
                spec = reg.get("guardian.inspect_report")
                self.assertIsNotNone(spec)
                self.assertEqual(spec.category, "automation")
                self.assertTrue(spec.read_only)

                # guardian.status includes report_manifest
                st_cap = reg.get("guardian.status").handler({}, {}, None)
                self.assertIn("report_manifest", st_cap)
                self.assertIn("python_deps", st_cap["report_manifest"]["available_sections"])

                # Paginate all 30 unverified packages; every single page MUST stay < 4500 chars
                collected = []
                offset = 0
                for _ in range(15):
                    page = g.inspect_report("unverified_packages", offset=offset, limit=25)
                    raw_json = json.dumps(page, ensure_ascii=False, separators=(",", ":"))
                    self.assertLess(len(raw_json), 4500, f"Page exceeded 4500 chars: {len(raw_json)}")
                    self.assertTrue(page["ok"])
                    collected.extend(page["items"])
                    if not page["has_more"]:
                        break
                    self.assertIsNotNone(page["next_offset"])
                    offset = int(page["next_offset"])
                self.assertGreaterEqual(len(collected), 30)

                # python_deps section preserves 79 total / 78 clean / 1 affected
                py_page = g.inspect_report("python_deps")
                self.assertLess(len(json.dumps(py_page, ensure_ascii=False, separators=(",", ":"))), 4500)
                self.assertEqual(py_page["python_summary"]["total_count"], 79)
                self.assertEqual(py_page["python_summary"]["clean_count"], 78)
                self.assertEqual(py_page["python_summary"]["affected_count"], 1)
                self.assertEqual(py_page["items"][0]["pacman_package"], "python-orjson")

                # issue_detail masks /home/secretuser and TOP_SECRET_TOKEN_999 even when include_technical=True
                det = g.inspect_report("issue_detail", issue_key="realtime_cookie_access:brave", include_technical=True)
                det_txt = json.dumps(det, ensure_ascii=False)
                self.assertLess(len(det_txt), 4500)
                self.assertNotIn("/home/secretuser", det_txt)
                self.assertNotIn("TOP_SECRET_TOKEN_999", det_txt)
                self.assertIn("~", det_txt)

                # model_tool_payload keeps guardian.scan & guardian.status compact across Codex + MCP providers
                fake_scan = {
                    "ok": True, "verified": True, "scanned_at_tr": "20.12.2026 21:00",
                    "status_label": "ok", "health": {"state": "ok"}, "security": {"state": "attention"},
                    "health_cards": [{"huge": "x" * 2000}], "security_cards": [{"huge": "y" * 2000}],
                    "dashboard_summary": g.build_dashboard_summary(),
                    "report_manifest": g.build_report_manifest(),
                    "summary_tr": "Özet",
                }
                compact_scan = model_tool_payload("guardian.scan", fake_scan)
                self.assertNotIn("health_cards", compact_scan)
                self.assertNotIn("security_cards", compact_scan)
                self.assertIn("report_manifest", compact_scan)
                self.assertIn("inspect_hint", compact_scan)
                self.assertIn("guardian.inspect_report", guides_for("guardian.status", set()))
            finally:
                g.close()

    def test_five_questions_six_blocks_and_investigation_bundle_zero_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            g = self._seed_guardian(td)
            try:
                active = g.list_issues("active")
                self.assertEqual(len(active), 1)
                grep_issue = enrich_issue_for_ui(active[0])
                # Dec 19 grep ambiguity MUST be preserved (never confirmed threat, never whitelisted)
                self.assertFalse(is_confirmed_threat(grep_issue))
                for field in ("plain_what", "plain_affects_me", "plain_severity", "severity_tier", "plain_how_to_fix", "plain_fix_available", "technical_details"):
                    self.assertIn(field, grep_issue)
                    self.assertTrue(bool(grep_issue[field]), field)
                self.assertNotIn("/home/secretuser", json.dumps(grep_issue["technical_details"], ensure_ascii=False))
                self.assertNotIn("TOP_SECRET_TOKEN_999", json.dumps(grep_issue["technical_details"], ensure_ascii=False))

                # 6 blocks dashboard summary
                dash = g.build_dashboard_summary(pending_rows=[{"name": "htop", "old_version": "1.0-1", "new_version": "1.1-1"}])
                block_ids = [b["id"] for b in dash["blocks"]]
                self.assertEqual(block_ids, [
                    "malware_status",
                    "verified_vulnerabilities",
                    "needs_review",
                    "unverified_packages",
                    "pending_security_updates",
                    "recommended_safe_actions",
                ])

                # Investigation bundle + AutomationBridge signals
                bundle = g.build_investigation_bundle("overview", pending_rows=[{"name": "htop", "old_version": "1.0-1", "new_version": "1.1-1"}])
                bundle_json = json.dumps(bundle, ensure_ascii=False)
                self.assertNotIn("/home/secretuser", bundle_json)
                self.assertNotIn("TOP_SECRET_TOKEN_999", bundle_json)
                self.assertIn("orjson", bundle_json)
                self.assertIn("guardian.inspect_report", bundle["context_payload"]["inspect_report_hint"])
                self.assertEqual(bundle["context_payload"]["python_deps"]["total_count"], 79)
                self.assertEqual(bundle["context_payload"]["python_deps"]["affected_count"], 1)

                from PySide6.QtGui import QGuiApplication
                from yaver_linux.agent.automation import AutomationService
                from yaver_linux.automation_bridge import AutomationBridge

                app = QGuiApplication.instance() or QGuiApplication([])
                _ = app
                auto = AutomationService(Path(td) / "actions")
                bridge = AutomationBridge(auto, g, mode_getter=lambda: "only_suggest")
                try:
                    self.assertEqual(len(bridge.guardianSixBlocks), 6)
                    self.assertIn("available_sections", bridge.guardianReportManifest)
                    got_legacy = []
                    got_ctx = []
                    bridge.investigationRequested.connect(lambda p: got_legacy.append(p))
                    bridge.investigationContextRequested.connect(lambda p, b: got_ctx.append((p, b)))
                    bridge.investigateGuardianBlockWithYaver("needs_review")
                    self.assertEqual(len(got_legacy), 1)
                    self.assertEqual(len(got_ctx), 1)
                    self.assertEqual(bridge.lastInvestigationContext["target_id"], "needs_review")
                finally:
                    bridge.close()
            finally:
                g.close()

    def test_guardian_daemon_skipped_package_coverage_does_not_block_extended_coverage(self) -> None:
        daemon_src = Path("src/yaver_linux/agent/guardian_daemon.py").read_text(encoding="utf-8")
        self.assertIn("pkg_cov_res = refresh_package_coverage(guardian.runtime_dir)", daemon_src)
        self.assertIn("if not (isinstance(pkg_cov_res, dict) and pkg_cov_res.get(\"skipped\")):", daemon_src)


if __name__ == "__main__":
    unittest.main()
