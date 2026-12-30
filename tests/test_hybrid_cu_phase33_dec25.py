"""Phase 3.3 Hybrid Computer Use Engine regression tests (2026-12-25).

Verifies:
- Debian multiarch libei/libeis discovery in probe_desktop_interaction_capabilities().
- ConnectToEIS fail-closed guard in WaylandPortalInputController._try_connect_eis()
  so NotifyPointer*/NotifyKeyboard* are never permanently disabled without a verified
  functional libei client sender.
- AtSpiBridge.discover_for_app() visible-panel prioritization over menu-bar subtrees,
  direct auth/browser_tree_refusal enforcement, and password skipping.
- AtSpiBridge.build_interactive_snapshot() read_only/authority_granted=False invariants
  and stale-element fail-closed guard.
- Fail-closed portal input guard when no user-consented portal session is active.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from yaver_linux.agent import interaction
from yaver_linux.agent.portal_input import WaylandPortalInputController
from yaver_linux.security import PolicyError


class MultiarchLibeiAndConnectToEisGuardTest(unittest.TestCase):
    def test_probe_detects_debian_multiarch_libei_and_disables_unsafe_eis_connect(self):
        real_exists = Path.exists

        def fake_exists(path_obj: Path) -> bool:
            s = str(path_obj)
            if s == "/usr/lib/x86_64-linux-gnu/libeis.so.1":
                return True
            if s in ("/usr/lib/x86_64-linux-gnu/libei.so.1", "/usr/lib/libei.so.1"):
                return False
            return real_exists(path_obj)

        with patch.object(interaction, "_gdbus_call", return_value=(True, "ConnectToEIS")), \
             patch.object(Path, "exists", fake_exists):
            caps = interaction.probe_desktop_interaction_capabilities()

        self.assertTrue(caps["libeis_library"])
        self.assertEqual(caps["libeis_library_path"], "/usr/lib/x86_64-linux-gnu/libeis.so.1")
        self.assertFalse(caps["libei_library"])
        self.assertFalse(caps["eis_client_sender_ready"])
        self.assertFalse(caps["eis_safe_to_connect"])

        # Even if multiarch libei.so.1 is present, eis_safe_to_connect stays False without a verified sender
        def fake_exists_with_libei(path_obj: Path) -> bool:
            if str(path_obj) == "/usr/lib/x86_64-linux-gnu/libei.so.1":
                return True
            return fake_exists(path_obj)

        with patch.object(interaction, "_gdbus_call", return_value=(True, "ConnectToEIS")), \
             patch.object(Path, "exists", fake_exists_with_libei):
            caps2 = interaction.probe_desktop_interaction_capabilities()

        self.assertTrue(caps2["libei_library"])
        self.assertEqual(caps2["libei_library_path"], "/usr/lib/x86_64-linux-gnu/libei.so.1")
        self.assertFalse(caps2["eis_client_sender_ready"])
        self.assertFalse(caps2["eis_safe_to_connect"])

    def test_try_connect_eis_never_calls_connect_without_functional_client_sender(self):
        ctrl = WaylandPortalInputController()
        calls: list[str] = []

        class FakeBus:
            def call(self, msg, timeout=0):
                calls.append(msg.member() if hasattr(msg, "member") else str(msg))
                return SimpleNamespace(type=lambda: None, arguments=lambda: [])

        ctrl._bus = FakeBus()
        ctrl._session_handle = "/org/freedesktop/portal/desktop/session/u1/s1"

        with patch.object(
            interaction,
            "probe_desktop_interaction_capabilities",
            return_value={"libei_library": True, "eis_client_sender_ready": False},
        ):
            ctrl._try_connect_eis()

        self.assertEqual(calls, [])
        self.assertEqual(ctrl._eis_fd, -1)
        caps = ctrl.capabilities()
        self.assertFalse(caps["eis_client_sender_ready"])
        self.assertTrue(caps["notify_input_preserved"])

    def test_portal_guard_target_fails_closed_without_user_session(self):
        ctrl = WaylandPortalInputController()
        with self.assertRaises(PolicyError):
            ctrl._guard_target("dolphin")


class AtSpiPrioritizationAndSecurityTest(unittest.TestCase):
    def _build_starvation_bridge(self) -> interaction.AtSpiBridge:
        bridge = interaction.AtSpiBridge()
        # Tree mimics LibreOffice/Dolphin: menu bar with 15 menu items appears before workspace panel
        tree = {
            "/app": ("application", "soffice.bin", ["/win"]),
            "/win": ("frame", "Belge", ["/menubar", "/workspace"]),
            "/menubar": ("menu bar", "Menü", [f"/m{i}" for i in range(15)]),
            "/workspace": ("panel", "Belge Alanı", ["/save_btn", "/editor", "/pw"]),
            "/save_btn": ("push button", "Kaydet", []),
            "/editor": ("paragraph", "Metin", []),
            "/pw": ("password text", "Parola", []),
            **{f"/m{i}": ("menu item", f"Öğe {i}", []) for i in range(15)},
        }
        bridge._get_role = lambda _b, p: tree[p][0]
        bridge._get_prop = lambda _b, p, _i, prop: tree[p][1] if prop == "Name" else ""
        bridge._get_children = lambda _b, p: [(":1.1", c) for c in tree[p][2]]
        bridge._get_actions = lambda _b, p: ("click",) if tree[p][0] == "push button" else ()
        bridge._get_text = lambda _b, p, max_len=1024: "secret" if p == "/pw" else "Ornek" if p == "/editor" else ""
        bridge._get_interfaces = lambda _b, _p: ("org.a11y.atspi.Accessible",)
        return bridge

    def test_discover_for_app_prioritizes_visible_workspace_over_menu_bar(self):
        bridge = self._build_starvation_bridge()
        elems = bridge.discover_for_app(
            {"bus_name": ":1.1", "path": "/app", "name": "soffice.bin"},
            max_nodes=8,
            use_cache=False,
            prioritize_visible=True,
        )
        names = [e.name for e in elems]
        roles = [e.role for e in elems]
        self.assertIn("Kaydet", names)
        self.assertIn("Metin", names)
        self.assertNotIn("password text", roles)
        self.assertNotIn("Parola", names)

    def test_discover_for_app_enforces_auth_and_browser_tree_refusal_directly(self):
        bridge = self._build_starvation_bridge()
        bridge.refuse_app = lambda app: "browser_tree_refusal" if "firefox" in app.casefold() else ""

        with self.assertRaises(PolicyError):
            bridge.discover_for_app({"bus_name": ":1.2", "path": "/app", "name": "kwalletd6"})

        with self.assertRaises(PolicyError):
            bridge.discover_for_app({"bus_name": ":1.3", "path": "/app", "name": "firefox-esr"})

    def test_snapshot_marks_read_only_no_authority_and_fails_closed_when_stale(self):
        bridge = self._build_starvation_bridge()
        snap = bridge.build_interactive_snapshot({"bus_name": ":1.1", "path": "/app", "name": "soffice.bin"})
        self.assertTrue(snap["read_only"])
        self.assertFalse(snap["authority_granted"])
        ref_id = snap["elements"][0]["ref"]

        # Mutate role to simulate stale UI element -> must fail closed
        bridge._get_role = lambda _b, _p: ""
        fresh, _sref, err = bridge.verify_ref_fresh(ref_id)
        self.assertFalse(fresh)
        self.assertIn("bayatladı", err)

    def test_enter_text_prefers_named_editable_document_over_unnamed_hidden_input(self):
        bridge = interaction.AtSpiBridge()
        svc = interaction.DesktopInteractionService(atspi=bridge)
        elems = [
            interaction.AccessibleElement(":1.1", "/search", "", "text"),
            interaction.AccessibleElement(":1.1", "/doc", "kwrite_not.txt", "text", text="baslangic"),
        ]
        bridge.find_application = lambda _q, cancel_event=None: {"bus_name": ":1.1", "path": "/app", "name": "kwrite"}
        bridge.discover_for_app = lambda *a, **k: elems
        bridge._get_interfaces = lambda _b, _p: ("org.a11y.atspi.EditableText",)
        written: list[str] = []

        def fake_set_editable(elem, text, **_k):
            written.append(elem.path)
            return (True, text) if elem.path == "/doc" else (False, "")

        bridge.set_editable_text = fake_set_editable
        res = svc.enter_text("kwrite", "Yaver test satiri")
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertEqual(written, ["/doc"])


if __name__ == "__main__":
    unittest.main()
