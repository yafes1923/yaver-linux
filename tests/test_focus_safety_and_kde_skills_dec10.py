"""Dec 10 — Window focus safety, wrong-window click prevention, zero Steam hardcoding,
generalized KWin rule transfer across apps, and expanded KDE ready skills."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from yaver_linux.agent.codex_runtime import build_base_instructions
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.kde_personalize import KdePersonalizationService
from yaver_linux.agent.portal_input import WaylandPortalInputController
from yaver_linux.learning.bundled_skills import BundledSkillLibrary
from yaver_linux.learning.distiller import EpisodeInput
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.store import LearningStore
from yaver_linux.security import PolicyError


class _FakePortal:
    def __init__(self, *, on_move=None, on_click=None):
        self.active = True
        self.pending = False
        self.status = "active"
        self._shared_session = True
        self._stream_position = (0, 0)
        self._stream_size = (1920, 1080)
        self.moves: list[tuple[int, int, str]] = []
        self.clicks: list[tuple[str, str]] = []
        self._on_move = on_move
        self._on_click = on_click

    def move_pointer_absolute(self, x: int, y: int, *, target_app: str, verified_window=None):
        assert verified_window and verified_window.get("window_id")
        self.moves.append((x, y, target_app))
        if callable(self._on_move):
            self._on_move(x, y, target_app)

    def click_pointer(self, button: str = "left", *, target_app: str = "", window_id=None, point=None, verified_window=None):
        assert verified_window and verified_window.get("window_id") == window_id
        self.clicks.append((button, target_app))
        if callable(self._on_click):
            self._on_click(button, target_app)


class WindowFocusSafetyTests(unittest.TestCase):
    def test_focus_change_during_pointer_motion_aborts_click(self):
        """If KWin focus shifts between move_pointer_absolute and click_pointer, clicking is aborted."""
        state = {
            "window": {
                "window_id": 101,
                "app_id": "org.kde.kate",
                "wm_class": "kate",
                "title": "notlar.txt — Kate",
                "focused": True,
                "hidden": False,
                "bounds": {"x": 100, "y": 100, "width": 800, "height": 600},
            }
        }

        def steal_focus(_x, _y, _app):
            state["window"] = {
                "window_id": 202,
                "app_id": "brave-browser",
                "wm_class": "brave-browser",
                "title": "Brave",
                "focused": True,
                "hidden": False,
                "bounds": {"x": 0, "y": 0, "width": 1920, "height": 1050},
            }

        portal = _FakePortal(on_move=steal_focus)
        adapter = DesktopBackendAdapter(portal_input=portal, input_allowed=lambda: True, enable_mcp=False)
        fresh_flags: list[bool] = []

        def fake_focused(cancel_event=None, fresh=False):
            fresh_flags.append(fresh)
            return {"ok": True, "window": dict(state["window"])}

        with patch.object(adapter, "focused_window", side_effect=fake_focused), \
                patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value=""):
            res = adapter.portal_click(x=250, y=250, app_id="org.kde.kate", cancel_event=threading.Event())

        self.assertFalse(res["ok"])
        self.assertIn("yanlış pencere", res["error"].casefold())
        self.assertEqual(len(portal.moves), 1)
        self.assertEqual(len(portal.clicks), 0, "click_pointer MUST NOT run after focus left target window")
        self.assertTrue(all(fresh_flags), f"All focus checks must bypass 300ms cache, got {fresh_flags}")

    def test_second_click_aborted_when_first_click_changes_window(self):
        state = {
            "window": {
                "window_id": 301,
                "app_id": "org.kde.kcalc",
                "wm_class": "kcalc",
                "title": "KCalc",
                "focused": True,
                "bounds": {"x": 200, "y": 200, "width": 400, "height": 400},
            }
        }

        def close_after_first_click(_btn, _app):
            state["window"] = {
                "window_id": 999,
                "app_id": "org.kde.konsole",
                "wm_class": "konsole",
                "title": "Konsole",
                "focused": True,
                "bounds": {"x": 0, "y": 0, "width": 1920, "height": 1050},
            }

        portal = _FakePortal(on_click=close_after_first_click)
        adapter = DesktopBackendAdapter(portal_input=portal, input_allowed=lambda: True, enable_mcp=False)
        with patch.object(adapter, "focused_window", side_effect=lambda **k: {"ok": True, "window": dict(state["window"])}), \
                patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value=""):
            res = adapter.portal_click(x=300, y=300, click_count=2, app_id="org.kde.kcalc", cancel_event=threading.Event())

        self.assertFalse(res["ok"])
        self.assertEqual(len(portal.clicks), 1, "Second click must be blocked after focus shifted")

    def test_ambiguous_multi_window_refuses_blind_focus_without_window_id(self):
        portal = _FakePortal()
        adapter = DesktopBackendAdapter(portal_input=portal, input_allowed=lambda: True, enable_mcp=False)
        windows = [
            {"window_id": 11, "app_id": "org.kde.konsole", "wm_class": "konsole", "title": "Tab A", "focused": False, "bounds": {"x": 0, "y": 0, "width": 900, "height": 800}},
            {"window_id": 12, "app_id": "org.kde.konsole", "wm_class": "konsole", "title": "Tab B", "focused": False, "bounds": {"x": 920, "y": 0, "width": 900, "height": 800}},
        ]
        with patch.object(adapter, "focused_window", return_value={"ok": True, "window": {"window_id": 99, "pid": os.getpid(), "app_id": "yaver-linux", "title": "Yaver Linux", "focused": True}}), \
                patch.object(adapter, "list_windows", return_value={"ok": True, "windows": windows}), \
                patch.object(adapter, "activate_window") as act_mock, \
                patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value=""):
            res = adapter.portal_click(x=100, y=100, app_id="org.kde.konsole", cancel_event=threading.Event())

        self.assertFalse(res["ok"])
        self.assertIn("birden çok" if "birden çok" in res["error"].casefold() else "açık pencere", res["error"].casefold())
        act_mock.assert_not_called()
        self.assertEqual(portal.clicks, [])

    def test_explicit_window_id_rejects_sibling_window_of_same_app(self):
        portal = _FakePortal()
        adapter = DesktopBackendAdapter(portal_input=portal, input_allowed=lambda: True, enable_mcp=False)
        sibling = {
            "window_id": 12,
            "app_id": "org.kde.kate",
            "wm_class": "kate",
            "title": "BaskaDosya.txt — Kate",
            "focused": True,
            "bounds": {"x": 0, "y": 0, "width": 1000, "height": 800},
        }
        with patch.object(adapter, "focused_window", return_value={"ok": True, "window": sibling}), \
                patch.object(adapter, "list_windows", return_value={"ok": True, "windows": [sibling]}), \
                patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value=""):
            res = adapter.portal_click(x=200, y=200, app_id="org.kde.kate", window_id=11, cancel_event=threading.Event())

        self.assertFalse(res["ok"])
        self.assertEqual(portal.clicks, [])

    def test_resolve_target_app_prefers_focused_window_over_stale_cached_app(self):
        adapter = DesktopBackendAdapter(enable_mcp=False)
        adapter._last_target_app = "brave-browser"
        adapter.focused_window = MagicMock(return_value={
            "ok": True,
            "window": {"window_id": 55, "app_id": "org.kde.kate", "title": "rapor.md — Kate", "focused": True},
        })
        adapter.list_windows = MagicMock(return_value={
            "ok": True,
            "windows": [
                {"window_id": 44, "app_id": "brave-browser", "title": "Brave"},
                {"window_id": 55, "app_id": "org.kde.kate", "title": "rapor.md — Kate"},
            ],
        })
        self.assertEqual(adapter._resolve_target_app(""), "org.kde.kate")

        # Sensitive focused window must NEVER fall back to cached background app!
        adapter._last_target_app = "brave-browser"
        adapter.focused_window = MagicMock(return_value={
            "ok": True,
            "window": {"window_id": 77, "app_id": "org.keepassxc.KeePassXC", "title": "KeePassXC - Passwords", "focused": True},
        })
        self.assertEqual(adapter._resolve_target_app(""), "")

    def test_activate_window_fails_closed_when_focus_unverified(self):
        adapter = DesktopBackendAdapter(enable_mcp=False)
        with patch.object(adapter, "_call_mcp_json", return_value=(True, {})), \
                patch.object(adapter, "focused_window", return_value={"ok": True, "window": {"window_id": 999, "app_id": "org.kde.konsole", "title": "Wrong"}}), \
                patch.object(adapter, "list_windows", return_value={"ok": True, "windows": []}):
            res = adapter.activate_window(app_id="org.kde.kate")
        self.assertFalse(res["ok"])
        self.assertFalse(res["verified"])
        self.assertFalse(res["focus_verified"])

    def test_generic_app_id_prefixes_do_not_cross_match(self):
        adapter = DesktopBackendAdapter(enable_mcp=False)
        self.assertFalse(adapter._app_id_aliases("kde-foo") & adapter._app_id_aliases("kde-bar"))
        self.assertFalse(adapter._app_id_aliases("xdg-foo") & adapter._app_id_aliases("xdg-bar"))

    def test_portal_input_blocks_hidden_and_self_window_pointer_moves(self):
        ctrl = WaylandPortalInputController()
        ctrl._active = True
        ctrl._session_handle = "/org/freedesktop/portal/desktop/session/test/1"
        ctrl._bus = Mock()
        ctrl._shared_session = True
        ctrl._stream_node = 1
        ctrl._stream_size = (1920, 1080)
        ctrl._stream_position = (0, 0)

        ctrl.focused_target = lambda _app: {
            "app_id": "org.kde.kate", "hidden": True, "bounds": {"x": 0, "y": 0, "width": 800, "height": 600},
        }
        with self.assertRaises(PolicyError):
            ctrl.move_pointer_absolute(100, 100, target_app="org.kde.kate")

        ctrl.focused_target = lambda _app: {
            "app_id": "yaver-linux", "pid": os.getpid(), "focused": True, "bounds": {"x": 0, "y": 0, "width": 800, "height": 600},
        }
        with self.assertRaises(PolicyError):
            ctrl.move_pointer_absolute(100, 100, target_app="org.kde.kate")

        ctrl.focused_target = lambda _app: {
            "app_id": "org.kde.kate", "window_id": 99, "focused": True,
            "bounds": {"x": 0, "y": 0, "width": 800, "height": 600},
        }
        with self.assertRaises(PolicyError):
            ctrl.set_pointer_button("left", True, target_app="org.kde.kate", window_id=100, point=(100, 100))
        with self.assertRaises(PolicyError):
            ctrl.set_pointer_button("left", True, target_app="org.kde.kate", window_id=99, point=(900, 100))
        ctrl._bus.call.assert_not_called()


class SteamHardcodingAuditAndTransferTests(unittest.TestCase):
    def test_zero_steam_hardcoding_in_window_rule_focus_and_kde_skills(self):
        root = Path(__file__).resolve().parents[1]
        for rel in (
            "src/yaver_linux/agent/kwin_rules.py",
            "src/yaver_linux/agent/desktop_backend.py",
            "src/yaver_linux/agent/portal_input.py",
            "src/yaver_linux/agent/turn_outcome.py",
            "src/yaver_linux/agent/continuation.py",
        ):
            text = (root / rel).read_text(encoding="utf-8").casefold()
            self.assertNotIn("steam", text, f"Unexpected Steam hardcoding in {rel}")

        self.assertNotIn("steam", build_base_instructions().casefold())

        catalog = json.loads((root / "src/yaver_linux/learning/catalog/ready_skills.json").read_text(encoding="utf-8"))
        desk_skills = [s for s in catalog["skills"] if s.get("category") == "desktop_customization"]
        for sk in desk_skills:
            self.assertNotIn("steam", json.dumps(sk, ensure_ascii=False).casefold(), f"Steam hardcoded in KDE skill {sk['slug']}")

    def test_kwin_window_rule_transfers_across_multiple_non_steam_apps_preserving_existing_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            rules_file = directory / "kwinrulesrc"
            existing = "[General]\nOrder=owner-custom\n\n[owner-custom]\nDescription=Owner Rule\nwmclass=vlc\nkeepabove=true\n"
            rules_file.write_text(existing, encoding="utf-8")

            windows = [
                {"window_id": 10, "wm_class": "org.kde.kcalc", "app_id": "org.kde.kcalc", "title": "KCalc", "client_type": "wayland"},
                {"window_id": 20, "wm_class": "discord", "app_id": "discord", "title": "Discord", "client_type": "xwayland"},
                {"window_id": 30, "wm_class": "org.kde.kate", "app_id": "org.kde.kate", "title": "notlar.md — Kate", "client_type": "wayland"},
            ]
            svc = KdePersonalizationService(
                directory,
                config_dir=directory,
                list_windows_fn=lambda **_: {"ok": True, "windows": windows},
            )
            svc.installed_plasma_version = lambda: "6.8.4"
            svc._kwin_reconfigure = Mock(return_value=True)
            svc._plasma_eval = Mock(return_value=json.dumps({"panels": [], "desktops": []}))
            svc._list_virtual_desktops = Mock(return_value=[{"position": 0, "id": "d1", "name": "Masaüstü 1"}])

            r1 = svc.apply_window_rule(window_id=10, decoration="server", maximize_on_open=False)
            r2 = svc.apply_window_rule(window_id=20, decoration="server", maximize_on_open=True)
            r3 = svc.apply_window_rule(window_id=30, decoration="unchanged", maximize_on_open=True)
            self.assertTrue(r1["verified"] and r2["verified"] and r3["verified"])
            self.assertEqual(len({r1["rule_id"], r2["rule_id"], r3["rule_id"]}), 3)

            inspected = svc.inspect_desktop()
            rule_ids = [r["rule_id"] for r in inspected["window_rules"]]
            self.assertEqual(rule_ids[0], "owner-custom")
            self.assertIn(r1["rule_id"], rule_ids)
            self.assertIn(r2["rule_id"], rule_ids)
            self.assertIn(r3["rule_id"], rule_ids)

            # Undo all 3 cleanly; owner-custom rule MUST survive byte-preserved!
            for _ in range(3):
                self.assertTrue(svc.undo_last_change()["ok"])
            final_text = rules_file.read_text(encoding="utf-8")
            self.assertIn("[owner-custom]\nDescription=Owner Rule\nwmclass=vlc\nkeepabove=true", final_text)
            for rid in (r1["rule_id"], r2["rule_id"], r3["rule_id"]):
                self.assertNotIn(rid, final_text)

    def test_kde_screen_edges_and_panel_floating_length_mode_with_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            svc = KdePersonalizationService(directory, config_dir=directory)
            svc._kwin_reconfigure = Mock(return_value=True)

            # Screen edge / corner setting with read-back and lossless undo
            res_edge = svc.set_window_behavior(file_name="kwinrc", group="ElectricBorders", key="TopRight", value="ShowDesktop")
            self.assertTrue(res_edge["verified"])
            res_tile = svc.set_window_behavior(file_name="kwinrc", group="Windows", key="ElectricBorderTiling", value="false")
            self.assertTrue(res_tile["verified"])
            with self.assertRaises(PolicyError):
                svc.set_window_behavior(file_name="kwinrc", group="ElectricBorders", key="TopRight", value="RunArbitraryShell")

            svc._plasma_eval = Mock(return_value=json.dumps({
                "panels": [{
                    "id": 1, "location": "bottom", "height": 44, "alignment": "center",
                    "hiding": "none", "floating": False, "lengthMode": "fill", "widgets": [], "widgetIds": [],
                }],
                "desktops": [],
            }))
            svc._list_virtual_desktops = Mock(return_value=[{"position": 0, "id": "d1", "name": "Masaüstü 1"}])
            inspected = svc.inspect_desktop()
            self.assertEqual(inspected["window_behavior"]["electric_borders"]["TopRight"], "ShowDesktop")
            self.assertEqual(inspected["window_behavior"]["electric_border_tiling"], "false")

            # Panel floating + length_mode support with read-back and undo
            panel_state = {"panel_id": 1, "location": "bottom", "height": 44, "alignment": "center", "hiding": "none", "floating": False, "lengthMode": "fill"}
            def fake_apply_panel(props):
                panel_state.update(props)
                return dict(panel_state)

            svc._apply_panel_props = fake_apply_panel
            res_panel = svc.configure_panel(panel_id=1, floating=True, length_mode="fit")
            self.assertTrue(res_panel["verified"])
            self.assertTrue(panel_state["floating"])
            self.assertEqual(panel_state["lengthMode"], "fit")
            self.assertTrue(svc.undo_last_change()["ok"])
            self.assertFalse(panel_state["floating"])
            self.assertEqual(panel_state["lengthMode"], "fill")

            # Undo ElectricBorderTiling and ElectricBorders/TopRight
            self.assertTrue(svc.undo_last_change()["ok"])
            self.assertTrue(svc.undo_last_change()["ok"])

    def test_kde_ready_skills_transfer_to_unseen_non_steam_queries_across_providers(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "learning.sqlite3")
            shared = SharedLearningRuntimeBridge(store)
            try:
                # 1. Record a verified generic window-rule recovery episode
                shared.on_turn_completed(EpisodeInput(
                    provider="codex",
                    model_id="gpt-5.4",
                    mode="root",
                    goal_signature="XWayland istemci dekorasyonlu pencere sağ üst köşe boşluğu için KWin kuralı uygula",
                    domain_tags=["desktop", "kwin", "window_rules", "xwayland"],
                    tool_chain=[
                        {"cap": "desktop.list_windows", "ok": True},
                        {"cap": "kde.apply_window_rule", "ok": True},
                        {"cap": "desktop.list_windows", "ok": True},
                    ],
                    outcome_class="first_attempt_success",
                    verified=True,
                    duration_ms=4200,
                ))

                # 2. Query about a completely different unseen app (Discord / Spotify / Brave) on BOTH providers
                queries_and_expected_skills = [
                    ("Discord penceresi büyüyünce sağ üst köşede 1 piksel boşluk kalıyor, KWin kuralı ile sunucu dekorasyonu ver", "desk_kwin_window_rules_decoration"),
                    ("KDE ekran köşesi sıcak köşe ve kenar döşeme ayarını nasıl kapatırım?", "desk_kwin_screen_edges_corners"),
                    ("XWayland uygulaması Wayland üzerinde bulanık ve ölçekleme sorunu var", "desk_wayland_xwayland_troubleshoot"),
                ]
                for q, expected_slug in queries_and_expected_skills:
                    adv_codex = shared.build_per_turn_advisory_context(provider="codex", user_query=q)
                    adv_acp = shared.build_per_turn_advisory_context(provider="antigravity_acp", user_query=q)
                    self.assertTrue(adv_codex["injected"], q)
                    self.assertIn(expected_slug, adv_codex["skill_slugs"], f"{expected_slug} not matched for: {q}")
                    self.assertEqual(adv_codex["skill_slugs"], adv_acp["skill_slugs"])
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
