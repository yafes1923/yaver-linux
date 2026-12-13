"""Regressions for the production Phase 4 acceptance failures."""
import hashlib
import tempfile
import threading
from pathlib import Path
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

from yaver_linux.actions.portal import screen_control_intent, screen_share_requested
from yaver_linux.actions.screen_language import vision_intent
from yaver_linux.agent.codex_runtime import build_dynamic_tools
from yaver_linux.agent.contracts import SchemaValidationError
from yaver_linux.agent.documents import ArchiveAndDocumentService
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.interaction import _parse_simple_arithmetic, _same_calculator_value
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.security import Mode, PolicyError


class RealWorldRepairTests(unittest.TestCase):
    def test_visual_intent_keeps_settings_distinct_from_perception(self):
        self.assertIsNone(vision_intent("Ekran ayarlarını aç kaç Hz kullandığıma bak değiştirme."))
        self.assertIsNone(vision_intent("Ekran yapılandırmasını aç, etkin kipi incele.", sharing=True))
        self.assertEqual(screen_control_intent("ekranı paylaş sonra penceredeki metni incele"), "start_compound")
        self.assertEqual(screen_control_intent("ekranımı paylaş"), "start")
        self.assertIsNone(screen_control_intent("ekranımı paylaşma"))
        self.assertTrue(screen_share_requested("uygulamayı aç ve ekranı paylaş"))
        self.assertFalse(screen_share_requested('Fikrini yaz, "ekranımı paylaş" alıntıdır.'))
        self.assertIsNone(screen_control_intent("Ekran paylaşımını aç diye yaz."))
        self.assertIsNone(screen_control_intent("Ekranı paylaş ama görüntüyü gönderme."))


    def test_table_invalid_rows_never_publish_and_ods_has_typed_values_and_formula(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            service = ArchiveAndDocumentService(FileOperationService(root))
            registry = CapabilityRegistry()
            service.register_capabilities(registry)
            invalid = {"path": "bad.ods", "headers": ["Tür", "Miktar"], "rows": ["çay,3"]}
            with self.assertRaises(SchemaValidationError):
                registry.validate_params("office.create_spreadsheet", invalid)
            for rows in (["çay,3"], [["çay"]], [["çay", float("nan")]], [["çay", {"formula": "1"}]]):
                with self.assertRaises(PolicyError):
                    service.create_spreadsheet("bad.ods", ["Tür", "Miktar"], rows)
                self.assertFalse(list(root.iterdir()))
            with self.assertRaises(PolicyError):
                service.create_spreadsheet("bad.csv", ["Tür", "Miktar"], [["çay", "3"]], sum_column=1)
            result = service.create_spreadsheet("ok.ods", ["Tür", "Miktar"], [["çay", 3.25], ["su", 8]], sum_column=1)
            self.assertTrue(result["verified"])
            with zipfile.ZipFile(root / "ok.ods") as archive:
                doc = ET.fromstring(archive.read("content.xml"))
            rows = doc.findall(".//{*}table-row")
            self.assertEqual([len(row) for row in rows], [2, 2, 2, 2])
            self.assertEqual(rows[1][0].findtext("{*}p"), "çay")
            self.assertEqual(next(v for k, v in rows[1][1].attrib.items() if k.endswith("}value")), "3.25")
            self.assertEqual(next(v for k, v in rows[-1][1].attrib.items() if k.endswith("}formula")), "of:=SUM([.B2:.B3])")

    def test_export_writes_only_exact_new_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            workspace = home / "scope"
            workspace.mkdir()
            desktop = home / "Desk"
            desktop.mkdir()
            docs = home / "Docs"
            docs.mkdir()
            (workspace / "source.txt").write_text("Çekirdek bilgisi", encoding="utf-8")
            service = FileOperationService(workspace)
            with patch("pathlib.Path.home", return_value=home), patch(
                "yaver_linux.agent.files.resolve_xdg_dir", side_effect=[desktop, docs] * 4
            ):
                target = desktop / "report.txt"
                result = service.export_to_user_folder("source.txt", str(target))
                self.assertTrue(result["verified"])
                self.assertEqual(target.read_text(), "Çekirdek bilgisi")
                with self.assertRaises(PolicyError):
                    service.export_to_user_folder("source.txt", str(target))
                link = desktop / "link.txt"
                link.symlink_to(target)
                with self.assertRaises(PolicyError):
                    service.export_to_user_folder("source.txt", str(link))
                with self.assertRaises(PolicyError):
                    service.export_to_user_folder("source.txt", str(home / "report.txt"))
                self.assertEqual(target.read_text(), "Çekirdek bilgisi")

    def test_sandbox_runs_only_matching_python_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            payload = b'print(sum([9, 12]))\n'
            (root / "check.py").write_bytes(payload)
            service = SystemOpsService()
            files = FileOperationService(root)
            with self.assertRaises(PolicyError):
                service.verify_python_script("check.py", "0" * 64, file_service=files)
            # Host sandbox can be absent on unsupported CI. No unisolated fallback.
            if Path("/usr/bin/bwrap").is_file():
                result = service.verify_python_script("check.py", hashlib.sha256(payload).hexdigest(), file_service=files)
                if not result["ok"] and "bwrap:" in result["output"]:
                    self.skipTest("Bu ortam Bubblewrap kullanıcı ad alanını açamıyor.")
                self.assertTrue(result["verified"], result)
                self.assertEqual(result["output"], "21")
            else:
                self.skipTest("Bubblewrap bu sistemde kurulu değil.")

    def test_calculator_does_not_accept_matching_prefix_or_unrelated_integer(self):
        self.assertFalse(_same_calculator_value("124", "12"))
        self.assertFalse(_same_calculator_value("7 + 12", "12"))
        self.assertTrue(_same_calculator_value("12", "12"))
        self.assertEqual(_parse_simple_arithmetic("12 + 0")[1], "12")

    def test_approved_input_waits_for_the_same_portal_session(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter

        portal = SimpleNamespace(active=False, pending=False, status="KDE izni bekleniyor")
        stop = Mock()
        portal.stop = stop
        emitted = Mock()
        timers = []

        def request():
            portal.pending = True
            def grant():
                portal.active = True
                portal.pending = False
            timer = threading.Timer(0.03, grant)
            timers.append(timer)
            timer.start()

        adapter = DesktopBackendAdapter(portal_input=portal, input_start=request, input_allowed=lambda: True)
        with patch.object(adapter, "_guard_input_target", return_value=None), \
                patch.object(adapter, "focused_target", return_value={"app_id": "app"}):
            result = adapter._run_portal_input(emitted, app_id="app", cancel_event=threading.Event())
        for timer in timers:
            timer.join()
        emitted.assert_called_once_with(portal)
        stop.assert_not_called()
        self.assertTrue(result["ok"])
        self.assertFalse(result["verified"])  # KDE event acknowledgement alone.

    def test_cancelled_portal_wait_never_sends_input(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter

        request_cancelled = threading.Event()
        portal = SimpleNamespace(active=False, pending=False, status="KDE izni bekleniyor", stop=Mock())
        emitted = Mock()

        def request():
            portal.pending = True
            request_cancelled.set()

        adapter = DesktopBackendAdapter(portal_input=portal, input_start=request, input_allowed=lambda: True)
        with patch.object(adapter, "_guard_input_target", return_value=None):
            result = adapter._run_portal_input(emitted, app_id="app", cancel_event=request_cancelled)
        self.assertFalse(result["ok"])
        emitted.assert_not_called()
        portal.stop.assert_called_once()

    def test_mcp_tool_result_json_preserves_trust_and_bounds_both_representations(self):
        import json
        from yaver_linux.agent.contracts import TrustBoundary, UntrustedContent
        from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer

        server = YaverCoreMcpServer(object())
        content = UntrustedContent.wrap(TrustBoundary.SCREEN_CONTENT, "test")
        result = server._format_mcp_result("interaction.read_state", True, {"untrusted": content}, "ok")
        self.assertIn("untrusted_data", json.dumps(result))
        result = server._format_mcp_result("packages.software_inventory", True, {"rows": "x" * 20_000}, "summary")
        self.assertTrue(result["structuredContent"]["data_truncated"])
        self.assertIn("karakter atlandı", str(result["structuredContent"].get("rows", "")))
        self.assertLess(len(json.dumps(result)), 16_000)

    def test_scope_hides_desktop_navigation_when_web_disallowed(self):
        from yaver_linux.agent.desktop_control import DesktopControlService
        registry = CapabilityRegistry()
        DesktopControlService().register_capabilities(registry)
        _, lookup = build_dynamic_tools(registry, mode=Mode.ROOT, allow_web_tools=False)
        self.assertIn("desktop_launch_app", lookup)
        self.assertNotIn("desktop_open_url", lookup)
