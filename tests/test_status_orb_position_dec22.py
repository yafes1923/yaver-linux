"""Durum küresi konumu: geç eşlenen pencere, sürüklemenin kaydı, ikinci süreç, ekran değişimi.

Üretimdeki KWin betiği (``_KWIN_SCRIPT``) burada QJSEngine içinde sahte bir ``workspace`` ile çalıştırılır;
gerçek KWin davranışının yerine geçmez.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from PySide6.QtQml import QJSEngine, QQmlEngine  # noqa: E402

from test_status_orb_dec21 import APP, _Controller, _NoPlacement  # noqa: E402
from yaver_linux import status_orb as so  # noqa: E402

FAKE_KWIN = r"""
var sent = [];
function send(v) { sent.push(v); }
function sig() { const s = []; return {connect: f => s.push(f), fire: (...a) => s.slice().forEach(f => f(...a))}; }
var KWin = {MaximizeArea: 2};
function screen(name, x, y, w, h) { return {name: name, area: {x: x, y: y, width: w, height: h}}; }
var windows = [];
var workspace = {
    screens: [screen('HDMI-A-1', 0, 0, 1920, 1036)], currentDesktop: 'd1', activeWindow: null, stackingOrder: windows,
    windowAdded: sig(), windowActivated: sig(),
    windowList: () => windows, clientArea: (_o, out, _d) => out.area,
};
workspace.activeScreen = workspace.screens[0];
function win(pid, caption, x, y) {
    const w = {pid: pid, caption: caption, deleted: false, minimized: false, normalWindow: true, skipSwitcher: false,
               onAllDesktops: false, desktops: ['d1'], move: false, output: workspace.screens[0], keepAbove: false,
               frameGeometry: {x: x, y: y, width: 120, height: 106},
               closed: sig(), interactiveMoveResizeStarted: sig(), interactiveMoveResizeFinished: sig()};
    return w;
}
function map(w) { windows.push(w); workspace.windowAdded.fire(w); }
function drag(w, x, y) {
    w.interactiveMoveResizeStarted.fire();
    w.frameGeometry = {x: x, y: y, width: 120, height: 106};
    w.interactiveMoveResizeFinished.fire();
}
"""
TITLE = so.WINDOW_TITLE


class ScriptBehaviour(unittest.TestCase):
    def setUp(self):
        self.js = QJSEngine()
        self.ev(FAKE_KWIN)

    def ev(self, code):
        r = self.js.evaluate(code)
        self.assertFalse(r.isError(), r.toString())
        return r.toVariant()

    def run_script(self, action, fx=0.2, fy=0.8, output="HDMI-A-1"):
        req = {"action": action, "pid": 7, "caption": TITLE, "fx": fx, "fy": fy, "output": output,
               "margin": so.PLACE_MARGIN_PX, "nonce": "n"}
        self.ev("(() => { const req = " + json.dumps(req) + ";\n" + so._KWIN_SCRIPT + "\n})()")

    def sent(self, kind):
        return [m for m in json.loads(self.ev("JSON.stringify(sent)")) if m["kind"] == kind]

    def xy(self, name="w"):
        return tuple(json.loads(self.ev(f"JSON.stringify([{name}.frameGeometry.x, {name}.frameGeometry.y])")))

    def test_window_mapped_after_guard_is_placed_and_its_drag_is_reported(self):
        self.run_script("guard")
        self.assertTrue(self.sent("guard")[0]["ok"])
        self.ev(f"var w = win(7, '{TITLE}', 900, 465); map(w)")
        self.assertEqual(self.xy(), (366, 738))                 # KWin'in ortası değil, kayıtlı yer
        self.assertTrue(self.ev("w.keepAbove"))
        self.assertEqual(self.sent("moved"), [])                # yerleştirme sürükleme sayılmaz
        self.ev("drag(w, 1386, 500)")
        moved = self.sent("moved")
        self.assertEqual(len(moved), 1)
        self.assertAlmostEqual(moved[0]["fx"], (1386 - 10) / 1780, places=4)

    def test_already_mapped_window_is_guarded(self):
        self.ev(f"var w = win(7, '{TITLE}', 900, 465); map(w)")
        self.run_script("guard")
        self.assertEqual(self.xy(), (366, 738))
        self.ev("drag(w, 10, 10)")
        self.assertEqual((self.sent("moved")[0]["fx"], self.sent("moved")[0]["fy"]), (0, 0))

    def test_suffix_of_a_second_yaver_and_foreign_windows(self):
        self.run_script("guard")
        self.ev(f"var other = win(8, '{TITLE}', 900, 465); map(other); var main = win(7, 'Yaver Linux', 1, 1); map(main);"
                f"var w = win(7, '{TITLE} <2>\\u200E', 900, 465); map(w)")
        self.assertEqual((self.xy("other"), self.xy("main"), self.xy()), ((900, 465), (1, 1), (366, 738)))

    def test_cancelled_drag_is_not_reported(self):
        self.ev(f"var w = win(7, '{TITLE}', 900, 465); map(w)")
        self.run_script("guard", output="DP-9")                 # kayıtlı ekran yok: geçici yer kaydı ezmemeli
        self.ev("drag(w, w.frameGeometry.x, w.frameGeometry.y)")
        self.assertEqual(self.sent("moved"), [])

    def test_drop_outside_is_pulled_into_the_work_area(self):
        self.ev(f"var w = win(7, '{TITLE}', 900, 465); map(w)")
        self.run_script("guard")
        self.ev("drag(w, 1900, 1030)")
        self.assertEqual(self.xy(), (1790, 920))

    def test_place_does_not_fight_a_running_drag(self):
        self.ev(f"var w = win(7, '{TITLE}', 900, 465); map(w); w.move = true")
        self.run_script("place")
        self.assertEqual(self.xy(), (900, 465))
        self.assertFalse(self.sent("place")[0]["ok"])

    def test_missing_output_uses_visible_screen_and_returns_later(self):
        self.ev(f"var w = win(7, '{TITLE}', 900, 465); map(w)")
        self.run_script("place", fx=1.0, fy=1.0, output="DP-1")
        self.assertEqual(self.xy(), (1790, 920))
        self.ev("workspace.screens.push(screen('DP-1', 1920, 0, 1280, 720))")
        self.run_script("place", fx=1.0, fy=1.0, output="DP-1")
        self.assertEqual(self.xy(), (1920 + 1280 - 130, 720 - 116))
        self.assertEqual(self.sent("moved"), [])


class OwnerBehaviour(unittest.TestCase):
    def make(self, pos):
        self.engine, self.c, self.placement = QQmlEngine(), _Controller(), _NoPlacement()
        self.c.preferences.values["statusOrbPosition"] = pos
        shown = []
        original = self.placement.guard
        self.placement.guard = lambda *a: (shown.append(self.orb_visible()), original(*a))[1]
        self.shown = shown
        orb = so.StatusOrb(self.engine, self.c, None, placement=self.placement)
        self.addCleanup(orb.close)
        return orb

    def orb_visible(self):
        return any(w.title() == TITLE and w.isVisible() for w in APP.topLevelWindows())

    def test_guard_is_armed_with_saved_position_before_window_is_shown(self):
        self.make({"fx": 0.2, "fy": 0.8, "output": "HDMI-A-1"})
        self.assertIn(("guard", (0.2, 0.8, "HDMI-A-1")), self.placement.calls)
        self.assertEqual(self.shown, [False])

    def test_recreated_window_uses_last_drag_and_placement_never_saves(self):
        saved = {"fx": 0.2, "fy": 0.8, "output": "HDMI-A-1"}
        orb = self.make(dict(saved))
        self.placement.placed.emit({"kind": "place", "ok": True, "x": 900, "y": 465, "output": "eDP-1"})
        orb._place()
        self.assertEqual(self.c.preferences.values["statusOrbPosition"], saved)
        self.placement.moved.emit({"ok": True, "fx": 0.7, "fy": 0.4, "output": "HDMI-A-1"})
        orb.set_enabled(False)
        orb.set_enabled(True)
        self.assertEqual([c for c in self.placement.calls if c[0] == "guard"][-1], ("guard", (0.7, 0.4, "HDMI-A-1")))


class _Reply:
    def __init__(self, *args): self._args = list(args)
    def arguments(self): return self._args


class _Iface:
    def __init__(self): self.calls = []
    def call(self, method, *args):
        self.calls.append((method, *args))
        return _Reply(len(self.calls))


class PlacementLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def make(self):
        p = so.KWinOrbPlacement()
        p.available, p._iface = True, _Iface()
        p._start_script = lambda _id: None
        p._service = ":1.1"
        self.addCleanup(p.close)
        return p

    def test_two_instances_never_unload_each_other(self):
        a, b = self.make(), self.make()
        a.guard(0.2, 0.8, "")
        b._remove_orphans()
        b.guard(0.5, 0.5, "")
        b.stop_guard()
        name = next(c[2] for c in a._iface.calls if c[0] == "loadScript")
        self.assertNotIn(("unloadScript", name), b._iface.calls)

    def test_orphan_of_a_dead_process_is_unloaded(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        p = self.make()
        stem = f"yaver_status_orb_guard_{dead.pid}_abcd1234"
        (p._script_dir / f"{stem}.js").write_text("")
        p._remove_orphans()
        self.assertIn(("unloadScript", stem), p._iface.calls)
        self.assertFalse((p._script_dir / f"{stem}.js").exists())

    def test_unconfirmed_guard_is_retried_a_bounded_number_of_times(self):
        p = self.make()
        p.guard(0.2, 0.8, "")
        self.assertTrue(p._guard_timer.isActive())
        for _ in range(50):
            if p._guard_timer.isActive():
                p._retry_guard()
        self.assertFalse(p._guard_timer.isActive())
        loads = [c[2] for c in p._iface.calls if c[0] == "loadScript"]
        guards = [n for n in loads if "_guard_" in n]
        self.assertEqual(len(guards), 1 + len(so.GUARD_RETRY_MS))
        self.assertEqual(len(loads) - len(guards), 1, "the window is still placed once without a guard")
        self.assertEqual(len(set(guards)), len(guards))
        self.assertFalse(p._spares)
        unloaded = {c[1] for c in p._iface.calls if c[0] == "unloadScript"}
        self.assertTrue(set(guards[:-1]) <= unloaded, "no unanswered copy stays behind")

    def test_retry_moves_past_a_foreign_script_on_the_same_number(self):
        from test_kwin_script_number_collision_dec22 import _KWin

        class KWin(_KWin):
            def call(self, method, *args):
                if method == "unloadScript" and args[0] not in self.scripts:
                    return _Reply(False)
                return super().call(method, *args)
        for resident in ((), (1,), (1, 2)):
            with self.subTest(resident):
                p, kwin, reached = self.make(), KWin(resident), []
                p._iface = kwin
                p._start_script = lambda number: reached.append(bool(kwin.paths.get(number)))
                p.guard(0.2, 0.8, "")
                while not reached[-1] and p._guard_timer.isActive():
                    p._retry_guard()
                self.assertTrue(reached[-1])
                self.assertLessEqual(len(reached), 1 + len(resident))
                p._on_receipt({"kind": "guard", "ok": True, "attached": True})
                self.assertEqual(len(kwin.scripts), len(resident) + 1, "only the answering copy stays loaded")

    def test_confirmed_guard_stops_retrying_and_repeats_a_missed_place(self):
        p = self.make()
        p.guard(0.2, 0.8, "")
        p._on_receipt({"kind": "guard", "ok": True, "attached": False})
        self.assertFalse(p._guard_timer.isActive())
        p.place(0.6, 0.6, "")
        p._on_receipt({"kind": "place", "ok": False, "matches": 0})
        before = len([c for c in p._iface.calls if c[0] == "loadScript"])
        p._on_receipt({"kind": "guard", "ok": True, "attached": True})
        self.assertEqual(len([c for c in p._iface.calls if c[0] == "loadScript"]), before + 1)
        p._on_receipt({"kind": "guard", "ok": True, "attached": True})
        self.assertEqual(len([c for c in p._iface.calls if c[0] == "loadScript"]), before + 1)


if __name__ == "__main__":
    unittest.main()
