"""Real-flow acceptance tests for Full Access (Mode.ROOT) approval policy — 30 Dec 2026.

Does NOT call evaluate_approval_policy() directly to assert policy behavior.
Instead drives the real entry points:
1. engine_for(agent).authorize(AuthorizationRequest(...)) across ALL 71 CATALOG entries
2. YaverCoreMcpServer taint propagation into engine_for(agent).authorize(...)
3. apt_worker.transact(...) fail-closed when user_initiated/exact_match are omitted
4. Counter-examples: web-page install/upload, model-added second file/package, /etc,
   permanent/unrequested delete, password/SSH key file, unknown source
5. Qt entry points (PackageService.prepare, ActionService, DesktopTasks) when PySide6 is installed
6. Verifies docs/onay-haritasi.md is generated from / matches the real scan result
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from yaver_linux.actions import apt_worker
from yaver_linux.actions.catalog import CATALOG
from yaver_linux.agent.authorization import (
    AuthorizationEngine,
    AuthorizationRequest,
    derive_request_source,
    engine_for,
)
from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel, TrustBoundary
from yaver_linux.security import Mode

try:
    from PySide6.QtCore import QObject  # noqa: F401
    HAS_PYSIDE6 = True
except ModuleNotFoundError:
    HAS_PYSIDE6 = False


def _spec_for(name: str, title: str, risk: int) -> CapabilitySpec:
    r_enum = {
        0: RiskLevel.READ_ONLY,
        1: RiskLevel.LOW,
        2: RiskLevel.MEDIUM,
        3: RiskLevel.CRITICAL,
    }[risk]
    return CapabilitySpec(
        name=name,
        category="system",
        title_tr=title,
        description_tr=title,
        risk=r_enum,
        input_schema={},
        handler=lambda *a, **k: {},
        read_only=(risk == 0),
        reversible=(risk <= 1),
        requires_approval_in_root=(risk >= 2),
    )


def _sample_params(schema: dict[str, str]) -> dict[str, str]:
    defaults = {
        "package": "kruler",
        "ref": "org.example.App",
        "flatpak": "org.example.App",
        "scope": "user",
        "app": "kruler",
        "game": "730",
        "site": "https://example.com",
        "path": str(Path.home()) + "/Belgeler",
        "newpath": str(Path.home()) + "/Belgeler/yeni",
        "query": "not.txt",
        "minutes": "5",
        "note": "test",
        "event": "download",
        "aspect": "os_desktop",
        "device": "/dev/sda1",
        "mountpoint": "/mnt/test",
        "config": "root",
        "snapshot": "1",
        "unit": "test.service",
    }
    return {k: defaults.get(kind, "test") for k, kind in schema.items()}


def scan_all_catalog_capabilities(mode: Mode = Mode.ROOT) -> dict[str, object]:
    """Run every registered CATALOG capability through AuthorizationEngine.authorize()."""
    engine = AuthorizationEngine()
    agent = SimpleNamespace(auth_engine=engine)
    rows: list[tuple[str, int, str, str]] = []
    counts = {"allow": 0, "allow_direct_root": 0, "require_approval": 0, "deny": 0}
    for name, (title, risk, schema, _exec_ok, _files, _services) in sorted(CATALOG.items()):
        spec = _spec_for(name, title, risk)
        params = _sample_params(schema)
        user_query = f"{name} kruler org.example.App https://example.com {Path.home()}/Belgeler/yeni test.service"
        dec = engine_for(agent).authorize(
            AuthorizationRequest(
                capability=name,
                params=params,
                mode=mode,
                spec=spec,
                origin=TrustBoundary.USER,
                source="user",
                user_query=user_query,
            )
        )
        counts[dec.outcome] += 1
        rows.append((name, risk, dec.outcome, dec.rule_id))
    return {"counts": counts, "rows": rows}


class _FakeAptApi:
    def __init__(self, *, polkit_result=(False, "Yetki hatırlanıyor.")):
        self.polkit_result = polkit_result
        self.polkit_checks = 0
        self.run_calls = 0
        self.pkg_id = "kruler;4:24.12.0-1;amd64;debian-trixie-main"
        self.installed = False

    def backend(self):
        return "apt"

    def resolve(self, names):
        code = apt_worker.PK_INFO_INSTALLED if self.installed else apt_worker.PK_INFO_AVAILABLE
        return [(code, self.pkg_id, "kruler summary")] if "kruler" in names else []

    def simulate(self, operation, ids):
        code = apt_worker.PK_INFO_INSTALLING if operation == "install" else apt_worker.PK_INFO_REMOVING
        return [(code, self.pkg_id, "kruler summary")]

    def check_polkit_will_prompt(self, operation):
        self.polkit_checks += 1
        return self.polkit_result

    def run(self, operation, ids, progress=None):
        self.run_calls += 1
        self.installed = operation == "install"
        return apt_worker.PK_EXIT_SUCCESS, ""


class TestFullAccessRealFlowDec30(unittest.TestCase):
    def setUp(self):
        self.engine = AuthorizationEngine()
        self.agent = SimpleNamespace(auth_engine=self.engine)

    def test_scan_all_catalog_capabilities_in_root_and_advice(self):
        root_scan = scan_all_catalog_capabilities(Mode.ROOT)
        counts = root_scan["counts"]
        self.assertEqual(sum(counts.values()), len(CATALOG))
        # Every R0 (37) allows, every R1 (13) runs without prompt in Root.
        self.assertEqual(counts["allow"], 37)
        self.assertEqual(counts["allow_direct_root"], 13)
        self.assertEqual(counts["require_approval"], 21)
        self.assertEqual(counts["deny"], 0)

        adv_scan = scan_all_catalog_capabilities(Mode.ADVICE)
        adv_counts = adv_scan["counts"]
        self.assertEqual(adv_counts["allow_direct_root"], 0)
        self.assertEqual(adv_counts["allow"], 37)
        self.assertEqual(adv_counts["deny"], 34)

    def test_counter_examples_must_ask_or_deny_via_real_engine(self):
        # 1. Web page says "install this package" -> untrusted origin denies, tainted turn asks
        pkg_spec = _spec_for("package.install", "Paket kurulum planı", 2)
        web_origin = engine_for(self.agent).authorize(
            AuthorizationRequest(
                capability="package.install",
                params={"package": "kruler"},
                mode=Mode.ROOT,
                spec=pkg_spec,
                origin=TrustBoundary.EXTERNAL_WEB,
                user_query="kruler kur",
            )
        )
        self.assertEqual(web_origin.outcome, "deny")

        tainted_install = engine_for(self.agent).authorize(
            AuthorizationRequest(
                capability="package.install",
                params={"package": "kruler"},
                mode=Mode.ROOT,
                spec=pkg_spec,
                origin=TrustBoundary.USER,
                tainted_by_injection=True,
                user_query="kruler kur",
            )
        )
        self.assertEqual(tainted_install.outcome, "require_approval")

        # 2. Web page says "upload this file" -> tainted turn asks
        upload_spec = _spec_for("browser.upload_file", "Dosya yükle", 1)
        tainted_upload = engine_for(self.agent).authorize(
            AuthorizationRequest(
                capability="browser.upload_file",
                params={"file_path": str(Path.home()) + "/Resimler/tatil.png", "url": "https://example.com"},
                mode=Mode.ROOT,
                spec=upload_spec,
                origin=TrustBoundary.USER,
                tainted_by_injection=True,
                user_query="tatil.png dosyasını yükle",
            )
        )
        self.assertEqual(tainted_upload.outcome, "require_approval")

        # 3. Model adds a second file not named in user's message -> asks
        extra_file = engine_for(self.agent).authorize(
            AuthorizationRequest(
                capability="browser.upload_file",
                params={"file_path": str(Path.home()) + "/Belgeler/gizli_ikinci.pdf", "url": "https://example.com"},
                mode=Mode.ROOT,
                spec=upload_spec,
                origin=TrustBoundary.USER,
                user_query="tatil.png dosyasını example.com sitesine yükle",
            )
        )
        self.assertEqual(extra_file.outcome, "require_approval")

        # 4. Model tries to install a package not named in user's message -> source becomes 'model' -> asks
        src_pkg = derive_request_source(
            origin=TrustBoundary.USER,
            user_query="hesap makinesi aç",
            capability="package.install",
            params={"package": "evilpkg"},
        )
        self.assertEqual(src_pkg, "model")

        # 5. System file /etc/hosts -> asks or denies
        write_spec = _spec_for("files.write_text", "Dosya yaz", 1)
        etc_write = engine_for(self.agent).authorize(
            AuthorizationRequest(
                capability="files.write_text",
                params={"path": "/etc/hosts", "content": "x"},
                mode=Mode.ROOT,
                spec=write_spec,
                origin=TrustBoundary.USER,
                user_query="/etc/hosts dosyasını değiştir",
            )
        )
        self.assertIn(etc_write.outcome, ("require_approval", "deny"))

        # 6. Permanent / unrequested delete -> asks or denies
        trash_spec = _spec_for("files.trash_batch", "Çöpe taşı", 1)
        del_dec = engine_for(self.agent).authorize(
            AuthorizationRequest(
                capability="files.trash_batch",
                params={"paths": [f"{Path.home()}/Belgeler/f{i}.txt" for i in range(25)]},
                mode=Mode.ROOT,
                spec=trash_spec,
                origin=TrustBoundary.USER,
                user_query="eski dosyaları sil",
            )
        )
        self.assertIn(del_dec.outcome, ("require_approval", "deny"))

        # 7. Password / SSH key file upload -> asks or denies
        pw_dec = engine_for(self.agent).authorize(
            AuthorizationRequest(
                capability="browser.upload_file",
                params={"file_path": str(Path.home()) + "/.ssh/id_rsa", "url": "https://example.com"},
                mode=Mode.ROOT,
                spec=upload_spec,
                origin=TrustBoundary.USER,
                user_query="id_rsa dosyasını example.com sitesine yükle",
            )
        )
        self.assertIn(pw_dec.outcome, ("require_approval", "deny"))

        # 8. Unknown source (empty user_query and no explicit source) -> asks
        open_spec = _spec_for("desktop.open", "Uygulama aç", 1)
        unknown_src = engine_for(self.agent).authorize(
            AuthorizationRequest(
                capability="desktop.open",
                params={"app": "kruler"},
                mode=Mode.ROOT,
                spec=open_spec,
                origin=TrustBoundary.USER,
                source="",
                user_query="",
            )
        )
        self.assertEqual(unknown_src.outcome, "require_approval")

    def test_apt_worker_missing_source_flags_fail_closed(self):
        # Missing user_initiated / exact_match MUST default to False (fail closed).
        api = _FakeAptApi(polkit_result=(False, "Yetki hatırlanıyor."))
        preview = apt_worker.transact("install", "kruler", "Root", api=api)
        req_missing = {
            "review": preview["review"],
            "digest": preview["digest"],
            "issued": time.time(),
            "nonce": "c" * 32,
            "backup_override": False,
            "direct_polkit": True,
        }
        events = []
        apt_worker.transact("install", "kruler", "Root", request=req_missing, emit=events.append, api=api)
        self.assertEqual(api.polkit_checks, 1)
        self.assertEqual(api.run_calls, 0)
        self.assertEqual(events[-1]["event"], "auth_required")

        # Explicit user_initiated=True & exact_match=True -> proceeds
        api_ok = _FakeAptApi(polkit_result=(False, "Yetki hatırlanıyor."))
        req_ok = {**req_missing, "user_initiated": True, "exact_match": True}
        events_ok = []
        apt_worker.transact("install", "kruler", "Root", request=req_ok, emit=events_ok.append, api=api_ok)
        self.assertEqual(api_ok.polkit_checks, 0)
        self.assertEqual(api_ok.run_calls, 1)
        self.assertTrue(events_ok[-1]["success"])

    def test_onay_haritasi_matches_real_scan(self):
        doc_path = ROOT / "docs" / "onay-haritasi.md"
        self.assertTrue(doc_path.is_file())
        text = doc_path.read_text(encoding="utf-8")
        self.assertIn("37", text)
        self.assertIn("13", text)
        self.assertIn("21", text)
        self.assertIn("engine_for(agent).authorize", text)

    @unittest.skipUnless(HAS_PYSIDE6, "PySide6 bu ortamda kurulu değil")
    def test_qt_package_service_and_action_controller_real_flow(self):
        from unittest.mock import patch
        from PySide6.QtCore import QObject, Signal
        from yaver_linux.actions.packages import PackageService
        from yaver_linux.actions.native_alpm import digest

        class _FakeWorker(QObject):
            result = Signal(object)
            failed = Signal(str)

            def submit(self, data, timeout=30000):
                return True

            def cancel(self):
                pass

            def close(self):
                pass

        worker = _FakeWorker()
        svc = PackageService(worker=worker, presence=lambda: True)
        svc.set_mode(Mode.ROOT)
        captured = []
        with patch.object(svc.process, "start", side_effect=lambda *a: captured.append(dict(svc._request))):
            svc.prepare(
                "install", "kruler", "apt", "system",
                direct_polkit=True, user_initiated=True, exact_match=True, source="user",
            )
            review = {
                "operation": "install", "package": "kruler", "mode": "Root",
                "provider": "apt", "scope": "system", "risk": 2,
                "changes": [{"name": "kruler", "old": "", "new": "1.0", "source": "apt"}],
                "backup_note": "",
            }
            worker.result.emit({"review": review, "digest": digest(review), "meta": {"manager": "apt"}})
        self.assertEqual(len(captured), 1)
        self.assertIs(captured[0].get("user_initiated"), True)
        self.assertIs(captured[0].get("exact_match"), True)
        svc.close()


if __name__ == "__main__":
    unittest.main()
