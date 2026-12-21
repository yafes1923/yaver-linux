"""Masaüstü durum küresi: durum seçimi, birebir yazılar/renkler, gerçek kaynak sözleşmesi, tıklama ve QML."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QObject, Signal, QUrl  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from yaver_linux import status_orb as so  # noqa: E402
from yaver_linux.status_orb import OrbInputs, OrbStateMachine  # noqa: E402

APP = QGuiApplication.instance() or QGuiApplication([])

TABLE = {   # sahibin tablosu (birebir)
    "idle": ("Beklemede", "#94A3B8"), "listening": ("Dinliyor", "#22D3EE"),
    "thinking": ("Düşünüyor", "#A855F7"), "processing": ("İşlem yapıyor", "#3B82F6"),
    "approval": ("Onay bekliyor", "#F59E0B"), "speaking": ("Konuşuyor", "#06B6D4"),
    "completed": ("Tamamlandı", "#22C55E"), "error": ("Hata oluştu", "#EF4444"),
    "mic_off": ("Mikrofon kapalı", "#475569"),
}


class SpecTests(unittest.TestCase):
    def test_nine_states_labels_and_colors_verbatim(self):
        self.assertEqual(so.STATE_SPECS, TABLE)

    def test_default_size_normal_64_and_sphere_diameter(self):
        self.assertEqual(so.PREFERENCE_DEFAULTS["statusOrbSize"], "normal")
        self.assertEqual(so.SIZE_PX["normal"], 64)
        for key, px in so.SIZE_PX.items():
            self.assertAlmostEqual(so.sphere_item_px(key) * so.SPHERE_RADIUS, px, delta=0.5)
        frag = (ROOT / "src/yaver_linux/ui/shaders/yaver_status_orb.frag").read_text()
        self.assertIn(f"const float R = {so.SPHERE_RADIUS:.2f};", frag)

    def test_preference_defaults_merge_with_existing_preferences(self):
        from yaver_linux import preferences
        self.assertTrue(set(so.PREFERENCE_DEFAULTS).issubset(preferences.DEFAULTS))
        for key, value in so.PREFERENCE_DEFAULTS.items():
            self.assertEqual(preferences.DEFAULTS[key], value)
            self.assertIn(type(value), (bool, str, dict))


class StateMachineTests(unittest.TestCase):
    def setUp(self):
        self.m = OrbStateMachine()

    def ev(self, now=100.0, **kw):
        return self.m.evaluate(OrbInputs(**kw), now)

    def test_basic_states(self):
        self.assertEqual(self.ev(), "idle")
        self.assertEqual(self.ev(voice_enabled=False), "mic_off")
        self.assertEqual(self.ev(mic_available=False), "mic_off")
        self.assertEqual(self.ev(mic_active=True, voice_state="listening"), "listening")
        self.assertEqual(self.ev(voice_state="listening", mic_active=False), "idle")   # mikrofon gerçekten açık değil
        self.assertEqual(self.ev(busy=True), "thinking")
        self.assertEqual(self.ev(voice_state="transcribing"), "thinking")
        self.assertEqual(self.ev(busy=True, tool_active=True), "processing")
        self.assertEqual(self.ev(voice_state="speaking"), "speaking")

    def test_approval_is_never_suppressed(self):
        for kw in ({"mic_active": True, "voice_state": "listening"}, {"busy": True}, {"busy": True, "tool_active": True},
                   {"voice_state": "speaking"}, {"voice_enabled": False}, {"voice_state": "thinking"}):
            self.assertEqual(self.ev(approval_pending=True, **kw), "approval", kw)
        self.m.error(100.0)
        self.assertEqual(self.ev(approval_pending=True), "approval")
        self.m.turn_finished("completed", 100.0)
        self.assertEqual(self.ev(approval_pending=True), "approval")

    def test_completed_is_a_short_flash_then_idle(self):
        self.m.turn_finished("completed", 100.0)
        self.assertEqual(self.ev(now=100.5), "completed")
        self.assertAlmostEqual(self.m.next_deadline(100.5), so.COMPLETED_FLASH_S - 0.5)
        self.assertEqual(self.ev(now=100.0 + so.COMPLETED_FLASH_S + 0.01), "idle")
        self.assertIsNone(self.m.next_deadline(103.0))

    def test_interrupted_or_partial_turn_claims_neither_success_nor_error(self):
        for outcome in ("interrupted", "partial", ""):
            self.m.turn_finished(outcome, 100.0)
            self.assertEqual(self.ev(now=100.2), "idle")

    def test_error_holds_then_returns_and_new_activity_clears_it(self):
        self.m.turn_finished("failed", 100.0)
        self.assertEqual(self.ev(now=101.0), "error")
        self.assertFalse(self.m.error_settled(101.0))
        self.assertTrue(self.m.error_settled(100.0 + so.ERROR_ANIMATE_S))
        self.assertEqual(self.ev(now=100.0 + so.ERROR_HOLD_S + 0.1), "idle")
        self.m.error(200.0)
        self.assertEqual(self.ev(now=200.5, busy=True), "thinking")
        self.m.activity_started()
        self.assertEqual(self.ev(now=200.6), "idle")


# --- Gerçek kaynak sözleşmesi (sahte denetleyici yalnız arayüz şeklini taklit eder) ---------------------
class _Events(QObject):
    statusChanged = Signal(str)
    toolExecuted = Signal(object)
    approvalRequired = Signal(object)
    approvalResolved = Signal(str, bool, str)


class _Voice(QObject):
    changed = Signal()
    levelsChanged = Signal()

    def __init__(self):
        super().__init__()
        self.state, self.microphoneActive, self.enabled = "idle", False, True
        self.inputLevel = self.outputLevel = 0.0
        self._availability = "available"


class _Controller(QObject):
    stateChanged = Signal()
    messagesChanged = Signal()
    preferencesChanged = Signal()

    def __init__(self):
        super().__init__()
        self.busy = False
        self.errorMessage = ""
        self.voice = _Voice()
        self._runtime = SimpleNamespace(events=_Events(), pending_approvals=[])
        self._agent = SimpleNamespace(plan={}, _awaiting_approval=False)
        self._packages = SimpleNamespace(review=None)
        self._messages = []
        self.visionPending = self.visionOfferPending = self.screenPending = self.screenNeedsMonitorChoice = False
        self.routes, self.opened = [], 0
        self.tray_indicator = SimpleNamespace(show_window=self._open)
        self.preferences = SimpleNamespace(values=dict(so.PREFERENCE_DEFAULTS), set=self._set)

    def _open(self):
        self.opened += 1

    def _set(self, **v):
        self.preferences.values.update(v)

    def openNotificationRoute(self, page, detail=""):
        self.routes.append(page)


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.c = _Controller()
        self.src = so.ControllerOrbSource(self.c)
        self.events = []
        self.src.turnFinished.connect(lambda o: self.events.append(("turn", o)))
        self.src.errorRaised.connect(lambda: self.events.append(("error",)))

    def test_tool_phase_follows_runtime_events(self):
        self.c.busy = True
        self.c.stateChanged.emit()
        ev = self.c._runtime.events
        ev.statusChanged.emit("Dosyalar listeleniyor…")
        self.assertTrue(self.src.inputs().tool_active)
        ev.toolExecuted.emit(object())
        self.assertFalse(self.src.inputs().tool_active)
        ev.statusChanged.emit("Komut çalıştırılıyor…")
        ev.statusChanged.emit("Yanıt hazırlanıyor…")
        self.assertFalse(self.src.inputs().tool_active)
        ev.statusChanged.emit("Onay bekleniyor: Paket kur")
        self.assertFalse(self.src.inputs().tool_active)

    def test_stale_runtime_events_are_ignored_after_provider_switch(self):
        old = self.c._runtime.events
        self.c._runtime = SimpleNamespace(events=_Events(), pending_approvals=[])
        self.c.busy = True
        self.c.stateChanged.emit()
        old.statusChanged.emit("Dosyalar listeleniyor…")
        self.assertFalse(self.src.inputs().tool_active)

    def test_every_real_approval_source_counts(self):
        self.assertFalse(self.src.approval_pending())
        cases = [lambda: setattr(self.c._runtime, "pending_approvals", [object()]),
                 lambda: self.c._agent.plan.update(awaitingApproval=True),
                 lambda: setattr(self.c._agent, "_awaiting_approval", True),
                 lambda: setattr(self.c._packages, "review", {"id": 1}),
                 lambda: setattr(self.c, "screenPending", True),
                 lambda: setattr(self.c, "visionOfferPending", True)]
        for make in cases:
            self.setUp()
            make()
            self.assertTrue(self.src.approval_pending())

    def test_structured_controller_property_is_preferred(self):
        self.c.statusOrbApprovalPending = False
        self.c._runtime.pending_approvals = [object()]
        self.assertFalse(self.src.approval_pending())

    def test_turn_outcome_from_last_assistant_message(self):
        for status, text, expected in (("", "Bellek %41 dolu.", "completed"), ("Tamamlanamadı", "x", "failed"),
                                       ("Durduruldu", "", "interrupted"), ("Kısmen tamamlandı", "x", "interrupted")):
            self.events.clear()
            self.c._messages = [{"role": "user", "text": "?"}, {"role": "assistant", "status": status, "text": text}]
            self.c.busy = True
            self.c.stateChanged.emit()
            self.c.busy = False
            self.c.stateChanged.emit()
            self.assertIn(("turn", expected), self.events)

    def test_messages_signal_after_busy_drop_reports_outcome_without_idle_gap(self):
        orb_states = []
        self.c._messages = [{"role": "assistant", "status": "", "text": "47.8 °C"}]
        self.c.busy = True
        self.c.stateChanged.emit()
        self.c.busy = False
        self.c.messagesChanged.emit()          # gerçek sırada önce mesajlar güncelleniyor
        self.assertEqual(self.events, [("turn", "completed")])
        self.c.stateChanged.emit()
        self.assertEqual(self.events, [("turn", "completed")])
        del orb_states

    def test_new_error_message_and_voice_error_raise_once(self):
        self.c.errorMessage = "Bağlantı kesildi"
        self.c.stateChanged.emit()
        self.c.stateChanged.emit()
        self.c.voice.state = "error"
        self.c.voice.changed.emit()
        self.c.voice.changed.emit()
        self.assertEqual(self.events.count(("error",)), 2)

    def test_mic_off_inputs(self):
        self.c.voice.enabled = False
        self.assertFalse(self.src.inputs().voice_enabled)
        self.c.voice.enabled = True
        self.c.voice._availability = "denied"
        self.assertFalse(self.src.inputs().mic_available)


class _NoPlacement(QObject):
    placed = Signal(dict)
    moved = Signal(dict)

    def __init__(self):
        super().__init__()
        self.available, self.calls = False, []

    def place(self, *a):
        self.calls.append(("place", a))
        return True

    def guard(self, *a):
        self.calls.append(("guard", a))
        return True

    def stop_guard(self):
        self.calls.append(("stop_guard",))

    def close(self):
        self.calls.append(("close",))


class OrbOwnerTests(unittest.TestCase):
    def make(self):
        from PySide6.QtQml import QQmlEngine
        self.engine = QQmlEngine()
        self.c = _Controller()
        self.placement = _NoPlacement()
        orb = so.StatusOrb(self.engine, self.c, None, placement=self.placement)
        self.addCleanup(orb.close)
        return orb

    def test_window_is_created_transparent_frameless_on_top_without_focus(self):
        from PySide6.QtCore import Qt
        orb = self.make()
        win = orb._window
        self.assertIsNotNone(win)
        self.assertEqual(win.title(), so.WINDOW_TITLE)
        flags = win.flags()
        for f in (Qt.WindowType.FramelessWindowHint, Qt.WindowType.WindowStaysOnTopHint,
                  Qt.WindowType.WindowDoesNotAcceptFocus):
            self.assertTrue(flags & f, f)
        self.assertEqual(win.color().alpha(), 0)
        self.assertEqual((win.width(), win.height()), (120, so.sphere_item_px("normal") + 11 + 4))

    def test_no_frames_in_idle_and_mic_off_animation_only_when_needed(self):
        orb = self.make()
        from PySide6.QtCore import QTimer
        visual = orb._window.contentItem().childItems()[0]
        timer = visual.findChildren(QTimer)
        self.assertFalse(visual.property("animated"))
        self.c.voice.enabled = False
        self.c.voice.changed.emit()
        self.assertEqual(orb.bridge.stateKey, "mic_off")
        self.assertFalse(visual.property("animated"))
        self.c.voice.enabled = True
        self.c.busy = True
        self.c.stateChanged.emit()
        self.assertEqual(orb.bridge.stateKey, "thinking")
        self.assertTrue(visual.property("animated"))
        self.c.preferences.values["reducedMotion"] = True
        self.c.preferencesChanged.emit()
        self.assertFalse(visual.property("animated"))
        del timer

    def test_click_opens_main_window_or_approval_screen_never_approves(self):
        orb = self.make()
        orb.bridge.activate()
        self.assertEqual((self.c.opened, self.c.routes), (1, []))
        self.c._runtime.pending_approvals = [object()]
        orb.bridge.activate()
        self.assertEqual(self.c.routes, ["overview"])
        self.c._packages.review = {"id": 1}
        orb.bridge.activate()
        self.assertEqual(self.c.routes, ["overview", "software"])
        self.assertEqual(self.c._runtime.pending_approvals and len(self.c._runtime.pending_approvals), 1)

    def test_preferences_disable_resize_and_reset_position(self):
        orb = self.make()
        orb.set_size("large")
        self.assertEqual(orb.bridge.sizePx, 80)
        self.assertEqual(orb._window.width(), 120)
        orb.set_enabled(False)
        self.assertIsNone(orb._window)
        self.assertFalse(orb.bridge.shown)
        orb.set_enabled(True)
        self.assertIsNotNone(orb._window)
        orb._remember_position({"ok": True, "fx": 0.25, "fy": 0.5, "output": "DP-1"})
        self.assertEqual(self.c.preferences.values["statusOrbPosition"], {"fx": 0.25, "fy": 0.5, "output": "DP-1"})
        orb.reset_position()
        self.assertEqual(self.c.preferences.values["statusOrbPosition"], {})
        self.assertEqual(self.placement.calls[-1], ("place", (1.0, 1.0, "")))

    def test_game_hides_window_and_shows_again(self):
        orb = self.make()
        orb._games.gaming = True
        orb._evaluate_visibility()
        self.assertIsNone(orb._window)
        orb._games.gaming = False
        orb._evaluate_visibility()
        self.assertIsNotNone(orb._window)
        self.c.preferences.values["statusOrbHideInGames"] = False
        orb._games.gaming = True
        orb._evaluate_visibility()
        self.assertIsNotNone(orb._window)

    def test_soft_hide_passes_clicks_through_and_mask_covers_only_orb_and_label(self):
        orb = self.make()
        mask = orb._window.mask()
        w, item = orb.bridge.windowWidth, orb.bridge.sphereItemPx
        from PySide6.QtCore import QPoint
        self.assertTrue(mask.contains(QPoint(w // 2, item // 2)))          # küre
        self.assertTrue(mask.contains(QPoint(w // 2, item + 3)))           # yazı ve nokta
        self.assertFalse(mask.contains(QPoint(1, 1)))                      # şeffaf köşe tıklamayı geçirir
        orb.bridge.update(soft_hidden=True)
        orb._update_mask()
        self.assertEqual(orb._window.mask().boundingRect().width(), 1)

    def test_levels_forwarded_only_while_listening_or_speaking(self):
        orb = self.make()
        self.c.voice.inputLevel = 0.6
        self.c.voice.levelsChanged.emit()
        self.assertEqual(orb.bridge.inputLevel, 0.0)
        self.c.voice.state, self.c.voice.microphoneActive = "listening", True
        self.c.voice.changed.emit()
        self.c.voice.levelsChanged.emit()
        self.assertAlmostEqual(orb.bridge.inputLevel, 0.6)

    def test_close_releases_window_thread_and_placement(self):
        orb = self.make()
        orb.close()
        self.assertIsNone(orb._window)
        self.assertIn(("close",), self.placement.calls)
        self.assertIsNone(orb._games._thread)


class SettingsSectionTests(unittest.TestCase):
    def test_settings_qml_drives_existing_preferences(self):
        from PySide6.QtQml import QQmlComponent, QQmlEngine
        engine = QQmlEngine()
        c = _Controller()
        orb = so.StatusOrb(engine, c, None, placement=_NoPlacement())
        self.addCleanup(orb.close)
        comp = QQmlComponent(engine, QUrl.fromLocalFile(str(ROOT / "src/yaver_linux/ui/StatusOrbSettings.qml")))
        item = comp.createWithInitialProperties({"orb": orb})
        self.assertIsNotNone(item, [e.toString() for e in comp.errors()])
        sw = item.findChild(QObject, "statusOrbHideInGamesSwitch")
        self.assertTrue(sw.property("checked"))
        orb.set_hide_in_games(False)
        self.assertFalse(sw.property("checked"))
        self.assertFalse(item.findChild(QObject, "statusOrbResetPositionButton").property("enabled"))
        orb._remember_position({"ok": True, "fx": 0.1, "fy": 0.2, "output": ""})
        self.assertTrue(item.findChild(QObject, "statusOrbResetPositionButton").property("enabled"))
        self.assertEqual(item.findChild(QObject, "statusOrbSizeCombo").property("currentIndex"), 1)
        orb.set_enabled(False)
        self.assertFalse(item.findChild(QObject, "statusOrbEnabledSwitch").property("checked"))
        self.assertFalse(orb.enabled)


class KWinScriptTests(unittest.TestCase):
    def test_script_only_touches_its_own_window_and_unloads(self):
        s = so._KWIN_SCRIPT
        self.assertIn("w.pid === req.pid && w.caption.indexOf(req.caption) === 0", s)
        self.assertIn("w.closed.connect", s)
        self.assertIn("nonce: req.nonce", s)
        for prop in ("keepAbove", "skipTaskbar", "skipPager", "skipSwitcher", "interactiveMoveResizeFinished", "windowActivated",
                     "KWin.MaximizeArea"):
            self.assertIn(prop, s)
        for forbidden in ("writeConfig", "readConfig", "registerShortcut", "callDBus(\"org.kde.KWin\""):
            self.assertNotIn(forbidden, s)
        src = (ROOT / "src/yaver_linux/status_orb.py").read_text()
        self.assertIn('"unloadScript"', src)
        self.assertEqual(so._KWIN_SCRIPT_NAMES["place"], "yaver_status_orb_place")
        self.assertEqual(so._KWIN_SCRIPT_NAMES["guard"], "yaver_status_orb_guard")

    def test_receipt_rejects_missing_or_wrong_nonce_and_position_clamps_invalid(self):
        received = []
        r = so._Receipt("secret-nonce-123")
        r.received.connect(received.append)
        r.receive('{"kind":"moved","ok":true,"fx":0.5,"fy":0.5}')
        r.receive('{"kind":"moved","ok":true,"fx":0.5,"fy":0.5,"nonce":"wrong"}')
        self.assertEqual(received, [])
        r.receive('{"kind":"moved","ok":true,"fx":0.5,"fy":0.5,"nonce":"secret-nonce-123"}')
        self.assertEqual(len(received), 1)
        from PySide6.QtQml import QQmlEngine
        orb = so.StatusOrb(QQmlEngine(), _Controller(), None, placement=_NoPlacement())
        self.addCleanup(orb.close)
        orb._remember_position({"ok": True, "fx": float("nan"), "fy": 0.5, "output": "DP-1"})
        self.assertEqual(orb._c.preferences.values["statusOrbPosition"], {})
        orb._remember_position({"ok": True, "fx": 5.0, "fy": -2.0, "output": "DP-1;rm -rf /"})
        self.assertEqual(orb._c.preferences.values["statusOrbPosition"], {"fx": 1.0, "fy": 0.0, "output": "DP-1rm-rf"})

    def test_real_controller_exposes_structured_orb_contract(self):
        import tempfile
        from yaver_linux.controller import Controller
        with tempfile.TemporaryDirectory(prefix="yaver-orb-contract-") as td:
            rt = Path(td) / "rt"
            rt.mkdir()
            ctrl = Controller(rt, auto_connect=False, memory_directory=Path(td) / "pers")
            try:
                for name in so.CONTRACT:
                    self.assertTrue(hasattr(ctrl, name), f"Missing contract member: {name}")
                self.assertFalse(ctrl.statusOrbApprovalPending)
                self.assertEqual(ctrl.statusOrbTurnPhase, "")
                ctrl._busy = True
                self.assertEqual(ctrl.statusOrbTurnPhase, "thinking")
                ctrl._orb_tool_active = True
                self.assertEqual(ctrl.statusOrbTurnPhase, "tool")
                ctrl._busy = False
                ctrl._orb_tool_active = False
                self.assertEqual(ctrl.statusOrbTurnPhase, "")
            finally:
                ctrl.close()

    def test_unavailable_outside_kde_wayland(self):
        env = dict(os.environ)
        try:
            os.environ["XDG_SESSION_TYPE"] = "x11"
            p = so.KWinOrbPlacement()
            self.assertFalse(p.available)
            self.assertFalse(p.place(1, 1))
            p.close()
        finally:
            os.environ.clear()
            os.environ.update(env)


class QmlContentTests(unittest.TestCase):
    def test_only_sphere_and_label_no_chat_buttons_or_panels(self):
        ui = ROOT / "src/yaver_linux/ui"
        text = (ui / "StatusOrb.qml").read_text() + (ui / "StatusOrbVisual.qml").read_text()
        import re
        for forbidden in ("Button", "RoundButton", "TextField", "TextArea", "ListView", "Popup", "Menu", "Image",
                          "Dialog", "Drawer"):
            self.assertIsNone(re.search(rf"\b{forbidden}\s*\{{", text), forbidden)
        for forbidden in ("transcript", "backend.", "messages"):
            self.assertNotIn(forbidden, text)
        self.assertEqual(text.count("Text {"), 1)
        self.assertEqual(text.count("Rectangle {"), 1)          # yalnız durum rengi noktası
        self.assertEqual(text.count("ShaderEffect {"), 1)
        self.assertTrue((ui / "shaders/yaver_status_orb.frag.qsb").is_file())

    def test_install_is_inert_offscreen(self):
        self.assertIsNone(so.install_status_orb(None, _Controller(), None))


if __name__ == "__main__":
    unittest.main()
