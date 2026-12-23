"""Regresyon testleri: Muhafız V2 sertleştirmeleri, kapsam tarayıcı ve tüm pano/yapıştırma vektörleri."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import types
import unittest

from tests.health_security_qml import PARTS, page_source
from yaver_linux.agent.authorization import AuthorizationEngine, AuthorizationRequest, Mode
from yaver_linux.agent.clipboard import (
    clipboard_refusal,
    detect_sensitive_clipboard_text,
    is_copy_key,
    is_paste_key,
)
from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel
from yaver_linux.agent.coverage_scanner import (
    audit_ai_and_desktop_components,
    audit_appimages,
    audit_aur_packages,
    audit_flatpak,
    audit_local_executables,
    audit_python_dependencies,
    classify_cachyos_rebuilds,
    refresh_extended_coverage_cache,
)
from yaver_linux.agent.guardian import verify_osv_records_for_version
from yaver_linux.agent import package_coverage as pc
from yaver_linux.agent.realtime_guardian import reconcile_superseded_deleted_accessor


class ClipboardAllVectorsTests(unittest.TestCase):
    def test_paste_shortcuts_and_middle_click_refused_when_unasked(self) -> None:
        never_own = lambda: False
        for key in ("ctrl+v", "Ctrl+V", "Control+v", "shift+insert", "shift+ins", "ctrl+shift+v", ["ctrl", "v"]):
            self.assertTrue(is_paste_key(key), key)
            ref = clipboard_refusal("desktop.press_key", {"key": key}, "Hesap makinesini aç", never_own)
            self.assertTrue(bool(ref), f"Should refuse {key}")
        self.assertTrue(is_copy_key("ctrl+ins"))
        self.assertTrue(bool(clipboard_refusal("desktop.click", {"x": 10, "y": 20, "button": "middle"}, "Pencereye tıkla", never_own)))
        self.assertEqual("", clipboard_refusal("desktop.click", {"x": 10, "y": 20, "button": "left"}, "Pencereye tıkla", never_own))
        self.assertTrue(bool(clipboard_refusal(
            "desktop.run_batch",
            {"steps": [{"action": "click", "args": {"x": 5, "y": 5, "button": "middle"}}]},
            "Formu incele",
            never_own,
        )))
        # Kullanıcı açıkça panoyu yasakladıysa 'yapıştır' geçse veya own_copy_ready True olsa bile reddedilir
        self.assertTrue(bool(clipboard_refusal("desktop.press_key", {"key": "ctrl+v"}, "panoyu kullanmadan yapıştırma", never_own)))
        self.assertTrue(bool(clipboard_refusal("clipboard.read", {}, "panoya dokunma, sadece ekrana bak", lambda: True)))
        # Toplu işlemde Ctrl+C sonrası orta tık (PRIMARY seçimi) hâlâ reddedilir
        self.assertTrue(bool(clipboard_refusal(
            "desktop.run_batch",
            {"steps": [
                {"action": "press_key", "args": {"key": "ctrl+c"}},
                {"action": "click", "args": {"x": 5, "y": 5, "button": "middle"}},
            ]},
            "Formu incele",
            never_own,
        )))
        # Türkçe iyelik ekli parola/şifre biçimleri hassas içerik olarak yakalanır
        for sample in ("parolam: Gizli1234", "şifrem: Abcd9876", "sifrem=TestPass99"):
            is_sens, _ = detect_sensitive_clipboard_text(sample)
            self.assertTrue(is_sens, sample)
        self.assertEqual("", clipboard_refusal("desktop.click", {"x": 10, "y": 20, "button": "middle"}, "panodaki metni yapıştır", never_own))

    def test_central_authorization_denies_unasked_clipboard_and_middle_click(self) -> None:
        engine = AuthorizationEngine()
        read_spec = CapabilitySpec(
            name="clipboard.read", title_tr="Pano oku", description_tr="",
            category="desktop", risk=RiskLevel.READ_ONLY, read_only=True,
            input_schema={}, handler=lambda p, c, h: {"ok": True},
        )
        click_spec = CapabilitySpec(
            name="desktop.click", title_tr="Tıkla", description_tr="",
            category="desktop", risk=RiskLevel.MEDIUM, read_only=False,
            input_schema={}, handler=lambda p, c, h: {"ok": True},
        )
        for provider in ("codex", "antigravity_acp", "openai_api", "openrouter_free", "local"):
            d1 = engine.authorize(AuthorizationRequest(
                capability="clipboard.read", params={}, spec=read_spec, mode=Mode.ROOT,
                provider=provider, user_query="Ekrandaki pencereyi incele",
            ))
            self.assertEqual(d1.outcome, "deny", provider)
            self.assertEqual(d1.rule_id, "clipboard_not_requested", provider)

            d2 = engine.authorize(AuthorizationRequest(
                capability="desktop.click", params={"x": 10, "y": 20, "button": "middle"},
                spec=click_spec, mode=Mode.ROOT, provider=provider, user_query="Ekrandaki pencereyi incele",
            ))
            self.assertEqual(d2.outcome, "deny", provider)
            self.assertEqual(d2.rule_id, "clipboard_not_requested", provider)


class MuhafizV2AndCoverageTests(unittest.TestCase):
    def test_is_due_rechecks_promptly_on_version_change(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "package-coverage.json"
            now = 1_800_000_000.0
            p.write_text(json.dumps({
                "schema": pc.SCHEMA, "checker_version": pc.CHECKER_VERSION,
                "attempted_at": now - 120, "checked_at": now - 120, "failed": [],
                "packages": {"pkg-a": {"version": "1.0-1", "status": "audited", "open": [], "checked_at": now - 120, "checker_version": pc.CHECKER_VERSION}},
            }), encoding="utf-8")
            self.assertFalse(pc.is_due(p, {"pkg-a": "1.0-1"}, now=now))
            self.assertTrue(pc.is_due(p, {"pkg-a": "1.1-1"}, now=now))
            self.assertFalse(pc.is_due(p, {"pkg-a": "1.1-1"}, now=now - 110))

    def test_verify_osv_records_v2_redteam_cases(self) -> None:
        db = {
            "MULTI": {"details": "Bug in Foo 2.4 prior to 2.4.9 and 2.5 prior to 2.5.3."},
            "WIN-LINUX": {"details": "Bug in Chrome on Windows and Linux prior to 159.0.8154.112."},
            "MAC-WIN": {"details": "Bug in Chrome on Mac and Windows prior to 159.0.8154.112."},
            "FIXED": {"details": "Bug in Chrome prior to 159.0.8154.107."},
        }
        res = verify_osv_records_for_version(list(db), "159.0.8154.107", fetch_detail=lambda k: db[k], host_os="linux")
        self.assertEqual(res["affected"], ["WIN-LINUX"])
        self.assertEqual(set(res["not_applicable"]), {"MAC-WIN", "FIXED"})
        self.assertEqual(res["unverified"], ["MULTI"])

    def test_reconcile_superseded_deleted_accessor_v2_fail_closed(self) -> None:
        root_ok = types.SimpleNamespace(st_uid=0, st_mode=0o100755)
        t0 = datetime(2026, 12, 20, 7, 0, 0, tzinfo=timezone.utc).timestamp()
        t_upg = t0 + 1800
        t_evt = datetime(2026, 12, 20, 7, 30, 0, tzinfo=timezone.utc).isoformat()
        good_issue = {
            "rule_id": "realtime_cookie_access",
            "first_seen": t_evt,
            "evidence": {"category": "browser_cookies", "tag": "brave", "accessors": [
                {"pid": 100, "exe": "/opt/brave-bin/brave (deleted)", "start_ticks": 10, "proc_start_epoch": t0}
            ]},
        }
        ok, _ = reconcile_superseded_deleted_accessor(
            good_issue, package_owner_fn=lambda p: "brave-bin", package_changes_fn=lambda p: [t_upg],
            alive_fn=lambda pid, st: False, stat_fn=lambda p: root_ok, realpath_fn=lambda p: p,
        )
        self.assertTrue(ok)
        # Symlink kaçışı reddedilir
        ok_sym, _ = reconcile_superseded_deleted_accessor(
            good_issue, package_owner_fn=lambda p: "brave-bin", package_changes_fn=lambda p: [t_upg],
            alive_fn=lambda pid, st: False, stat_fn=lambda p: root_ok, realpath_fn=lambda p: "/tmp/evil",
        )
        self.assertFalse(ok_sym)
        # Olaydan SONRA yükseltme reddedilir
        ok_after, _ = reconcile_superseded_deleted_accessor(
            good_issue, package_owner_fn=lambda p: "brave-bin", package_changes_fn=lambda p: [t_upg + 2],
            alive_fn=lambda pid, st: False, stat_fn=lambda p: root_ok, realpath_fn=lambda p: p,
        )
        self.assertFalse(ok_after)

    def test_coverage_scanner_offline_and_categories(self) -> None:
        self.assertEqual(classify_cachyos_rebuilds({"a": "1.0-1.1"}, {"a"})["count"], 1)
        self.assertEqual(audit_aur_packages(foreign={"x": "1.0-1"})["status"], "unverified")
        self.assertEqual(audit_flatpak(which_fn=lambda x: None)["status"], "not_installed")
        self.assertEqual(audit_python_dependencies(packages={"psutil": ("7.2.2", "venv")}, allow_network=False)["status"], "unverified")
        self.assertEqual(audit_ai_and_desktop_components(installed_versions={"agy": "1.6.1"}, allow_network=False)["status"], "unverified")
        with tempfile.TemporaryDirectory() as td:
            h = Path(td)
            self.assertEqual(audit_appimages(home_dir=h)["status"], "audited")
            self.assertEqual(audit_local_executables(home_dir=h)["status"], "audited")
            r = refresh_extended_coverage_cache(h / "rt", force=True, allow_network=False)
            self.assertTrue(r["ok"])
            self.assertTrue((h / "rt/actions/extended-coverage.json").is_file())

    def test_extended_coverage_flows_to_guardian_bridge_and_qml(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQml import QQmlComponent, QQmlEngine
        from yaver_linux.agent.guardian import GuardianService, load_extended_coverage_summary
        from yaver_linux.automation_bridge import AutomationBridge

        with tempfile.TemporaryDirectory() as td:
            rt = Path(td)
            actions_dir = rt / "actions"
            actions_dir.mkdir(parents=True)
            cov_file = actions_dir / "extended-coverage.json"
            cov_file.write_text(json.dumps({
                "schema": 1,
                "checked_at": 1_800_000_000.0,
                "categories": {
                    "python_deps": {"status": "affected", "total_count": 79, "affected_count": 1, "note_tr": "1 pakette açık", "items": [{"name": "orjson", "version": "3.13.0", "status": "affected", "issues": ["PYSEC-2026-4403"]}]},
                    "aur": {"status": "audited", "count": 0, "note_tr": "AUR paketi yok", "items": []},
                    "flatpak": {"status": "not_installed", "count": 0, "eol_runtimes": [], "note_tr": "Flatpak yok"},
                    "appimage": {"status": "unverified", "count": 1, "note_tr": "1 AppImage doğrulanamadı", "items": [{"name": "App.AppImage", "status": "unverified"}]},
                    "local_executables": {"status": "unverified", "count": 2, "note_tr": "2 yerel araç", "items": []},
                    "ai_and_desktop_components": {"status": "outdated_unknown", "count": 2, "note_tr": "Yeni sürüm var", "items": [{"name": "codex", "installed": "0.177.4", "latest": "rust-v0.179.0", "status": "outdated_unknown"}]},
                },
            }), encoding="utf-8")

            ext = load_extended_coverage_summary(actions_dir)
            self.assertTrue(ext["available"])
            self.assertEqual(ext["badge_counts"]["audited"], 1)
            self.assertEqual(ext["badge_counts"]["affected"], 1)
            self.assertEqual(ext["badge_counts"]["outdated_unknown"], 1)
            self.assertEqual(ext["badge_counts"]["unverified"], 2)

            g = GuardianService(actions_dir)
            try:
                summary = g.status_summary()
                self.assertEqual(summary["extended_coverage"]["badge_counts"]["affected"], 1)
                _hc, sc = g.build_ui_cards({}, [], g.get_config()["thresholds"])
                vuln = next(c for c in sc if c["id"] == "vulnerabilities")
                self.assertTrue(vuln["view"]["extended_coverage"]["available"])
                self.assertEqual(len(vuln["view"]["extended_coverage"]["categories"]), 6)

                from yaver_linux.agent.automation import AutomationService
                app = QGuiApplication.instance() or QGuiApplication([])
                _ = app
                auto = AutomationService(actions_dir)
                bridge = AutomationBridge(auto, g, mode_getter=lambda: "only_suggest")
                try:
                    bridge._guardian_state = summary
                    prop_val = bridge.guardianExtendedCoverage
                    self.assertTrue(prop_val["available"])
                    self.assertEqual(prop_val["badge_counts"]["outdated_unknown"], 1)
                finally:
                    bridge.close()
            finally:
                g.close()

            qml_path = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui" / "HealthSecurityPage.qml"
            qml_text = page_source()
            self.assertIn("extendedCoverageCard", qml_text)
            for label in ("Denetlendi", "Açık kayıt", "Yeni sürüm", "Doğrulanamadı"):
                self.assertIn(label, qml_text)
            engine = QQmlEngine()
            for part in PARTS:
                comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path.with_name(part))))
                self.assertEqual(comp.status(), QQmlComponent.Status.Ready, comp.errorString())


if __name__ == "__main__":
    unittest.main()
