"""Focused regression tests for Dec 2 (19:41 TRT) owner acceptance findings (Items 1-4)."""
from __future__ import annotations

import math
from pathlib import Path
import re
import tempfile
import threading
import unittest
from unittest.mock import patch

from PySide6.QtGui import QGuiApplication

from yaver_linux.actions.catalog import recognize
from yaver_linux.actions.portal import LivePipeWireStream
from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES, build_base_instructions
from yaver_linux.agent.contracts import RiskLevel
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from authorization_query import runs_without_card
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.audio.devices import PcmNormalizer
from yaver_linux.controller import Controller
from yaver_linux.operation_notifications import OperationEvent, OperationNotificationManager
from yaver_linux.providers.fallback import FallbackContext, choose_fallback
from yaver_linux.safety_constitution import assess_step_constitution
from yaver_linux.security import Mode


class Item1SteamDesktopParityTests(unittest.TestCase):
    def test_desktop_capabilities_identical_across_codex_and_acp_and_partial_completion_guided(self):
        required_desktop = {
            "desktop.focus_app",
            "desktop.capture_screen",
            "desktop.inspect_region",
            "desktop.hover",
            "desktop.click",
            "desktop.scroll",
            "desktop.type_text",
            "desktop.press_key",
        }
        self.assertTrue(required_desktop.issubset(CORE_TOP_LEVEL_CAPABILITIES))

        instr = build_base_instructions()
        self.assertIn("tüm görevi baştan reddetme", instr)
        self.assertIn("desktop_capture_screen", instr)

        # Safety constitution STILL blocks unsolicited friend requests without explicit confirmation
        verdict = assess_step_constitution(
            capability="desktop.click",
            params={"target": "Add Friend / Arkadaş Ekle"},
            mode=Mode.ROOT,
        )
        self.assertIn(verdict.decision, ("require_approval", "deny"))


class Item2IdleResourceTests(unittest.TestCase):
    def test_live_pipewire_stream_defaults_no_keepalive_resend_and_low_fps(self):
        stream = LivePipeWireStream(99, "node-1", serial=123, autostart=False)
        cmd = stream._build_command(99, y444=True)
        joined = " ".join(cmd)
        self.assertNotIn("keepalive-time=250", joined)
        self.assertNotIn("resend-last=true", joined)
        # Computer Use V2/V3 raised the old 2 fps default on purpose; the rate stays capped and callers can lower it.
        self.assertIn("framerate=10/1", joined)
        capped = " ".join(LivePipeWireStream(99, "node-1", serial=123, fps=60, autostart=False)._build_command(99, y444=True))
        self.assertIn("framerate=15/1", capped)
        self.assertFalse(stream.idle_paused)

    def test_vectorized_pcm_normalizer_handles_silence_and_stereo_cleanly(self):
        norm = PcmNormalizer(16000, 2, "int16")
        silence = b"\x00" * 1280  # 320 stereo frames -> 320 mono frames (640 bytes)
        out = norm.convert(silence)
        self.assertEqual(len(out), 640)
        self.assertEqual(out, b"\x00" * 640)


class Item3FallbackUiAndBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_qml_has_no_undefined_theme_tokens_no_arrows_and_no_nan_budget(self):
        ui_dir = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui"
        theme_txt = (ui_dir / "Theme.qml").read_text(encoding="utf-8")
        defined = set(re.findall(r"property\s+\w+\s+(\w+)\s*:", theme_txt))
        for qml in sorted(ui_dir.glob("*.qml")):
            txt = qml.read_text(encoding="utf-8")
            for m in re.finditer(r"\btheme\.(\w+)\b", txt):
                self.assertIn(m.group(1), defined, f"Undefined theme token in {qml.name}: theme.{m.group(1)}")

        sp = "".join((ui_dir / name).read_text(encoding="utf-8") for name in ("SettingsPage.qml", "AccountSettings.qml"))
        self.assertNotIn("theme.surfaceElevated", sp)
        self.assertNotIn("backend.openAiBudgetUsd", sp)
        self.assertIn("backend.openaiBudgetDisplay", sp)
        self.assertIn("setAutoFallbackProviderPriority", sp)
        # Ensure up/down arrows are removed from autoFallbackCard
        card_start = sp.index('objectName: "autoFallbackCard"')
        card_end = sp.index('objectName: "accountDetails"', card_start)
        card_block = sp[card_start:card_end]
        self.assertNotIn('text: "↑"', card_block)
        self.assertNotIn('text: "↓"', card_block)
        self.assertIn('model: ["1", "2", "3"]', card_block)

    def test_priority_auto_swap_restart_persistence_and_execution_order(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl1 = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
            try:
                self.assertEqual(ctrl1.autoFallbackOrder, ["codex", "antigravity_acp", "openai_api"])
                # Swap antigravity_acp from #2 to #1 -> codex automatically moves to #2!
                ctrl1.setAutoFallbackProviderPriority("antigravity_acp", 1)
                self.assertEqual(ctrl1.autoFallbackOrder, ["antigravity_acp", "codex", "openai_api"])
                # Swap openai_api from #3 to #2 -> codex automatically moves to #3!
                ctrl1.setAutoFallbackProviderPriority("openai_api", 2)
                self.assertEqual(ctrl1.autoFallbackOrder, ["antigravity_acp", "openai_api", "codex"])
            finally:
                ctrl1.close()

            # Reopen fresh Controller on same runtime dir -> order MUST persist!
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl2 = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
            try:
                self.assertEqual(ctrl2.autoFallbackOrder, ["antigravity_acp", "openai_api", "codex"])

                # Verify choose_fallback follows persisted order (skipping paid openai_api unless explicitly allowed)
                class _FakeProvider:
                    failure_category = ""
                    budget_usd = 5.0
                    def usage_summary(self):
                        return {"budget_usd": 5.0, "budget_exceeded": False}

                dec_no_paid = choose_fallback(FallbackContext(
                    enabled=True,
                    order=ctrl2.autoFallbackOrder,
                    allow_paid_api=False,
                    current_provider="antigravity_acp",
                    tried_providers=set(),
                    mutating_actions=[],
                    manual_disconnect={},
                    codex_available=True,
                    codex_provider=_FakeProvider(),
                    acp_available=True,
                    acp_provider=_FakeProvider(),
                    acp_models=[],
                    openai_api_configured=True,
                    openai_api_provider=_FakeProvider(),
                ))
                self.assertTrue(dec_no_paid.should_fallback)
                self.assertEqual(dec_no_paid.target_provider, "codex")

                # Owner rule (2026-12-22): subscriptions come first even when the saved order puts the paid API ahead.
                dec_with_paid = choose_fallback(FallbackContext(
                    enabled=True,
                    order=ctrl2.autoFallbackOrder,
                    allow_paid_api=True,
                    current_provider="antigravity_acp",
                    tried_providers=set(),
                    mutating_actions=[],
                    manual_disconnect={},
                    codex_available=True,
                    codex_provider=_FakeProvider(),
                    acp_available=True,
                    acp_provider=_FakeProvider(),
                    acp_models=[],
                    openai_api_configured=True,
                    openai_api_provider=_FakeProvider(),
                ))
                self.assertTrue(dec_with_paid.should_fallback)
                self.assertEqual(dec_with_paid.target_provider, "codex")

                # Only when no subscription is left does the consented, budgeted paid API take over.
                dec_paid_last = choose_fallback(FallbackContext(
                    enabled=True,
                    order=ctrl2.autoFallbackOrder,
                    allow_paid_api=True,
                    current_provider="antigravity_acp",
                    tried_providers=set(),
                    mutating_actions=[],
                    manual_disconnect={},
                    codex_available=False,
                    codex_provider=_FakeProvider(),
                    acp_available=True,
                    acp_provider=_FakeProvider(),
                    acp_models=[],
                    openai_api_configured=True,
                    openai_api_provider=_FakeProvider(),
                ))
                self.assertTrue(dec_paid_last.should_fallback)
                self.assertEqual(dec_paid_last.target_provider, "openai_api")
            finally:
                ctrl2.close()

    def test_invalid_or_nan_budget_disables_paid_fallback_everywhere(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
            try:
                for bad in ("NaN", None, "", 0, -2.5, "abc"):
                    ctrl.preferences.set(openaiApiBudgetUsd=bad)
                    self.assertEqual(ctrl.openaiBudgetUsd, 0.0)
                    self.assertFalse(ctrl.openaiBudgetValid)
                    self.assertNotIn("NaN", ctrl.openaiBudgetDisplay)
                    ctrl.setAutoFallbackAllowPaidApi(True)
                    self.assertFalse(ctrl.autoFallbackAllowPaidApi)

                # Policy layer also refuses paid fallback when provider budget is NaN or <= 0
                class _BadBudgetProvider:
                    budget_usd = float("nan")
                    def usage_summary(self):
                        return {"budget_usd": 0.0, "budget_exceeded": False}

                dec = choose_fallback(FallbackContext(
                    enabled=True,
                    order=["openai_api"],
                    allow_paid_api=True,
                    current_provider="antigravity_acp",
                    tried_providers=set(),
                    mutating_actions=[],
                    manual_disconnect={},
                    codex_available=False,
                    codex_provider=None,
                    acp_available=False,
                    acp_provider=None,
                    acp_models=[],
                    openai_api_configured=True,
                    openai_api_provider=_BadBudgetProvider(),
                ))
                self.assertFalse(dec.should_fallback)
                self.assertIn("openai_api", dec.skipped)
            finally:
                ctrl.close()


class Item4AuthCancellationAndPackageCardTests(unittest.TestCase):
    def test_direct_polkit_dispatch_cancel_and_operation_card_consistency(self):
        from types import SimpleNamespace
        allow_v = SimpleNamespace(decision="allow", category="general")
        spec_med = SimpleNamespace(risk=RiskLevel.MEDIUM, reversible=True, read_only=False)
        self.assertTrue(runs_without_card(
            "system.privileged_hardware_info", {"target": "ram_dmi"},
            mode=Mode.ROOT, verdict=allow_v, spec=spec_med,        ))
        self.assertFalse(runs_without_card(
            "system.privileged_hardware_info", {"target": "ram_dmi"},
            mode=Mode.ADVICE, verdict=allow_v, spec=spec_med,        ))

        # Immediate cancellation returns authorization_cancelled cleanly
        ops = SystemOpsService()
        ev = threading.Event()
        ev.set()
        res = ops.inspect_privileged_hardware_info(target="ram_dmi", cancel_event=ev)
        self.assertFalse(res["ok"])
        self.assertTrue(res["authorization_cancelled"])

        # Natural Turkish package removal parsing
        self.assertEqual(recognize("Lütfen btopu kaldır"), ("package.remove", {"package": "btopu"}))
        self.assertEqual(recognize("Şimdi htop'u kaldır"), ("package.remove", {"package": "htop"}))

        # Operation notification deduplication / single terminal card
        mgr = OperationNotificationManager()
        p1 = mgr.accept(OperationEvent(op_id="op-99", kind="package_remove", title="Paket kaldırma · htop", phase="started"))
        p2 = mgr.accept(OperationEvent(op_id="op-99", kind="package_remove", title="Paket kaldırma · htop", phase="cancelled", summary="İptal edildi"))
        self.assertIsNotNone(p1)
        self.assertIsNotNone(p2)
        self.assertEqual(p2["phase"], "cancelled")


if __name__ == "__main__":
    unittest.main()
