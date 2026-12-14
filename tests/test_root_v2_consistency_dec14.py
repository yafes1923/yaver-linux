"""Tam Yetki V2 tutarlılık ve gereksiz onay/ret kök neden testleri (2026-12-14)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from yaver_linux.agent.browser import BrowserAutomationService
from yaver_linux.agent.codex_runtime import CodexAppServerRuntime
from yaver_linux.agent.acp_runtime import AntigravityAcpRuntime
from yaver_linux.agent.policy import (
    is_reversible_task_scoped_r2,
    is_root_portal_direct_operation,
    user_explicitly_authorized_user_release,
)
from yaver_linux.agent.runtime import RuntimeTurnRequest, is_network_tool
from yaver_linux.safety_constitution import resolve_write_targets
from yaver_linux.security import Mode, PolicyError


class RootV2ConsistencyTests(unittest.TestCase):
    def test_portal_direct_operation_resolves_nested_desktop_backend_portal(self):
        revoked_portal = SimpleNamespace(control_revoked=True, active=False)
        desktop_svc = SimpleNamespace(desktop_backend=SimpleNamespace(portal_session=revoked_portal))
        self.assertFalse(
            is_root_portal_direct_operation(
                "desktop.screen_share_start",
                {},
                desktop_service=desktop_svc,
                user_query="Ekranı paylaş ve kontrol et",
            )
        )

        saved_portal = SimpleNamespace(
            control_revoked=False,
            active=False,
            has_saved_restore_token=lambda mode: mode is Mode.ROOT,
        )
        desktop_svc_saved = SimpleNamespace(desktop_backend=SimpleNamespace(portal_session=saved_portal))
        self.assertTrue(
            is_root_portal_direct_operation(
                "desktop.screen_share_start",
                {},
                desktop_service=desktop_svc_saved,
                user_query="",
            )
        )

    def test_user_release_authorization_handles_hyphens_and_turkish_i(self):
        self.assertTrue(
            user_explicitly_authorized_user_release(
                "OBS Studio uygulamasını GitHub'dan indirip kur",
                "packages.install_user_release",
                {"repo": "obsproject/obs-studio"},
            )
        )
        self.assertTrue(
            user_explicitly_authorized_user_release(
                "İmageMagick aracını kur",
                "packages.install_user_release",
                {"repo": "ImageMagick/ImageMagick"},
            )
        )
        # Fail-closed when unrelated repo is requested
        self.assertFalse(
            user_explicitly_authorized_user_release(
                "OBS Studio uygulamasını kur",
                "packages.install_user_release",
                {"repo": "evil/other-tool"},
            )
        )

    def test_files_rename_uses_source_for_yaver_owned_r2_and_write_targets(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "taslak.txt"
            p.write_text("merhaba", encoding="utf-8")
            targets, state = resolve_write_targets("files.rename", {"source": str(p), "new_name": "yeni.txt"}, td)
            self.assertEqual(state, "existing")
            self.assertEqual(targets, [p])

            fake_fs = SimpleNamespace(
                is_jarvis_owned_artifact=lambda raw, root_override=None, require_unmodified=True: raw == str(p)
            )
            self.assertTrue(
                is_reversible_task_scoped_r2(
                    "files.rename",
                    {"source": str(p), "new_name": "yeni.txt"},
                    file_service=fake_fs,
                    workspace_root=td,
                )
            )

    def test_local_preview_not_network_tool_and_allows_default_yaver_workspace(self):
        self.assertFalse(is_network_tool("browser.open_local_preview"))
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            default_ws = home / ".local" / "share" / "yaver-linux" / "workspace"
            default_ws.mkdir(parents=True)
            draft = default_ws / "rehber.html"
            draft.write_text("<h1>Test</h1>", encoding="utf-8")
            bad = home / ".config" / "secret.html"
            bad.parent.mkdir(parents=True)
            bad.write_text("<h1>Bad</h1>", encoding="utf-8")

            svc = BrowserAutomationService(workspace_root=None, backend="playwright")
            svc._resolve_backend = lambda: "playwright"
            svc._call = lambda op, params, **kw: {"ok": True, "title": "Test", "image_count": 0}
            with mock.patch("yaver_linux.agent.browser.Path.home", return_value=home):
                self.assertTrue(svc.open_local_preview(str(draft))["ok"])
                with self.assertRaises(PolicyError):
                    svc.open_local_preview(str(bad))

    def test_cancel_turn_accepts_reason_on_both_runtimes(self):
        # CodexAppServerRuntime.cancel_turn(reason)
        agent = SimpleNamespace(registry=SimpleNamespace(list_specs=lambda: []), gate=None)
        provider = SimpleNamespace(busy=False, cancel=mock.Mock())
        codex_rt = CodexAppServerRuntime(provider, agent)
        codex_rt.cancel_turn("Sağlayıcı değiştirildi.")

        # AntigravityAcpRuntime.cancel_turn(reason)
        acp_rt = AntigravityAcpRuntime(provider, agent)
        acp_rt.mcp = SimpleNamespace(cancel_active=mock.Mock())
        acp_rt.cancel_turn("Sağlayıcı değiştirildi.")
        acp_rt.mcp.cancel_active.assert_called_once_with("Sağlayıcı değiştirildi.")

    def test_codex_runtime_record_denial_does_not_raise_name_error(self):
        spec = SimpleNamespace(name="files.write_text", read_only=False, risk="medium", title_tr="Yaz")
        agent = SimpleNamespace(
            registry=SimpleNamespace(get=lambda cap: spec if cap == "files.write_text" else None),
            gate=None,
        )
        provider = SimpleNamespace(busy=False, cancel=mock.Mock())
        rt = CodexAppServerRuntime(provider, agent)
        rt._active = True
        rt._current_request = RuntimeTurnRequest(conversation_id="c1", turn_id="t1", user_text="test", mode=Mode.ADVICE)
        rt._active_mode = Mode.ADVICE
        rt._active_tool_lookup = {"files_write_text": "files.write_text"}
        rt._allow_dynamic_tools = True
        rt._allow_web_tools = True
        rt._allow_screen_tools = False
        replied = []
        rt._reply_immediate_error = lambda req_id, msg: replied.append((req_id, msg))
        rt._on_tool_call_request(
            "req-1",
            {"tool": "files_write_text", "arguments": {"path": "a.txt", "content": "x"}, "callId": "call-1"},
        )
        self.assertEqual(len(replied), 1)
        self.assertEqual(len(rt._turn_records), 1)
        self.assertEqual(rt._turn_records[0].tool_name, "files_write_text")
        self.assertTrue(rt._turn_records[0].denied)


if __name__ == "__main__":
    unittest.main()
