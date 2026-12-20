"""Complete themes: read what a package really contains, install only to the user's folder, take back (2026-12-20)."""
import io
import json
import os
import re
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.agent import kde_themes as kt
from yaver_linux.security import PolicyError


def archive(files, links=()):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for name, text in files.items():
            info = tarfile.TarInfo(name)
            data = text.encode()
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
        for name, target in links:
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            t.addfile(info)
    return out.getvalue()


THEME = archive({
    "Gece/metadata.json": json.dumps({
        "KPackageStructure": "Plasma/LookAndFeel", "KPlugin": {"Id": "org.ornek.gece"},
        "X-KPackage-Dependencies": ["kns://colorschemes.knsrc/api.kde-look.org/11", "kns://aurorae.knsrc/api.kde-look.org/12",
                                    "kns://sddmtheme.knsrc/api.kde-look.org/13"]}),
    "Gece/contents/defaults": "[kdeglobals][General]\nColorScheme=Gece\n\n[kwinrc][org.kde.kdecoration2]\n"
                              "library=org.kde.kwin.aurorae\ntheme=__aurorae__svg__Gece\n"})
COLORS = archive({"Gece.colors": "[Colors:Window]\nBackgroundNormal=20,22,30\nForegroundNormal=240,240,240\n"})
DECORATION = archive({"Gece/decoration.svg": "<svg/>", "Gece/close.svg": "<svg/>", "Gece/Gecerc": "[Layout]\nTitleHeight=28\n",
                      "Gece/install.sh": "echo kurulum"})


class FakeKde:
    def __init__(self, home):
        self.home, self.keys, self.files = home, {}, {"g": THEME, "c": COLORS, "d": DECORATION}
        self.records, self.undo_store = [], self
        self.refuse = ""

    def record(self, **k):
        self.records.append(k)
        return "op-1"

    def _is_trusted_store_url(self, url):
        return url.startswith("https://store.kde.org/")

    def _effective_config_dir(self):
        return self.home / "config"

    def _kwin_reconfigure(self):
        return True

    def _list_color_schemes(self):
        return self.keys.get("ColorScheme", "BreezeDark"), [p.stem for p in (self.home / "data/color-schemes").glob("*.colors")]

    def _kread(self, _f, _g, key, default=""):
        return self.keys.get(key, default)

    def _kread_exact(self, _f, _g, key):
        return key in self.keys, self.keys.get(key, "")

    def _user_kconfig_has_key(self, _f, _g, key):
        return key in self.keys

    def _kwrite(self, _f, _g, key, value):
        self.keys[key] = value

    def _restore_kconfig(self, _f, _g, key, *, existed, value):
        self.keys.pop(key, None)
        if existed:
            self.keys[key] = value

    def _fetch_store_bytes(self, url, **_k):
        if m := re.search(r"/data/(\d+)$", url):
            name = {"10": "g", "11": "c", "12": "d"}[m[1]]
            return (f"<ocs><data><content><id>{m[1]}</id><name>Tema {m[1]}</name><downloadname1>{name}.tar.gz</downloadname1>"
                    f"<downloadlink1>https://store.kde.org/{name}</downloadlink1>"
                    "<previewpic1>https://store.kde.org/a.png</previewpic1></content></data></ocs>").encode()
        return self.files[url.rsplit("/", 1)[1]]

    def _run(self, argv, timeout=0):
        tool = Path(argv[0]).name
        if "--list-themes" in argv and tool != "kwin-applywindowdecoration":
            return 0, "", ""
        if "--list-themes" in argv:
            folder = self.home / "data/aurorae/themes"
            names = [p.name for p in folder.iterdir()] if folder.exists() else []
            mark = lambda n: " - current theme for this Plasma session" if self.keys.get("theme") == f"__aurorae__svg__{n}" else ""
            return 0, "\n".join(f" * {n} (theme name: __aurorae__svg__{n}{mark(n)})" for n in names), ""
        if tool == "plasma-apply-lookandfeel":
            self.keys["LookAndFeelPackage"] = argv[2]
            if self.refuse != "kwin-applywindowdecoration":
                self.keys["theme"] = "__aurorae__svg__Gece"  # the real tool writes the recipe's decoration at once
        if tool == "kwin-applywindowdecoration" and argv[1] == "Breeze":
            return 1, "", "bulunamadı"  # the real tool lists Breeze only under its translated name
        key = {"plasma-apply-colorscheme": "ColorScheme", "kwin-applywindowdecoration": "theme"}.get(tool)
        if key and tool != self.refuse:
            self.keys[key] = argv[1]
        return 0, "", ""


class ThemeStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.kde = FakeKde(self.home)
        self.store = kt.ThemeStore(self.kde)
        for p in (patch.dict(os.environ, {"XDG_DATA_HOME": str(self.home / "data")}), patch.object(kt.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)

    def files(self):
        data = self.home / "data"
        return [p for p in data.rglob("*") if p.is_file()] if data.exists() else []

    def test_inspection_reports_facts_from_the_packages_and_installs_nothing(self):
        theme = self.store.inspect(["10"])["themes"][0]
        colors = next(p for p in theme["parts"] if "colors" in p)["colors"]
        self.assertEqual((colors["pencere"], colors["tür"]), ("#14161e", "koyu"))
        bar = next(p for p in theme["parts"] if "title_bar" in p)["title_bar"]
        self.assertEqual((bar["başlık_yüksekliği_px"], bar["düğmeler"]), ("28", ["close"]))
        self.assertEqual(self.files(), [])

    def test_all_parts_are_installed_applied_checked_and_taken_back(self):
        self.kde.keys.update(ColorScheme="Benim", theme="Breeze")
        before = dict(self.kde.keys)
        got = self.store.install("10")
        self.assertTrue(got["verified"])
        self.assertEqual({r["kind"] for r in got["applied_parts"]}, {"global_theme", "color_scheme", "window_decoration"})
        self.assertEqual((self.kde.keys["ColorScheme"], self.kde.keys["theme"]), ("Gece", "__aurorae__svg__Gece"))
        names = {p.name for p in self.files()}
        self.assertIn("close.svg", names)
        self.assertNotIn("install.sh", names)
        self.store.undo(self.kde.records[-1]["before_state"])
        self.assertEqual(self.kde.keys, before)
        self.assertEqual(self.files(), [])

    def test_a_part_that_did_not_change_is_not_called_done(self):
        self.kde.refuse = "kwin-applywindowdecoration"
        got = self.store.install("10")
        self.assertFalse(got["ok"] or got["verified"])
        self.assertIn("etkin değil", got["summary"])

    def test_a_part_the_packages_do_not_contain_is_never_reported_as_active(self):
        self.kde.keys["theme"] = "Breeze"
        self.kde.files["d"] = archive({"Baska/decoration.svg": "<svg/>"})
        got = self.store.install("10")
        self.assertTrue(got["verified"])  # everything the theme really contains is active
        self.assertNotIn("window_decoration", {r["kind"] for r in got["applied_parts"]})
        self.assertEqual(self.kde.keys["theme"], "Breeze")
        self.assertIn("mağaza paketinde yok", got["summary"])

    def test_search_results_carry_measured_facts(self):
        line = self.store.fact_line(self.store.inspect(["10"])["themes"][0])
        self.assertIn("koyu (zemin parlaklığı %9)", line)
        self.assertIn("başlık çubuğu 28 px", line)

    def test_packages_without_a_top_folder_keep_their_own_name(self):
        for files, name, kind, want in (
                ({"metadata.json": '{"KPlugin": {"Id": "Yuvarlak"}}', "widgets/a.svg": "<svg/>"}, "stil-v2.tar.xz", "plasma_style", "Yuvarlak"),
                ({"decoration.svg": "<svg/>"}, "Gece-Koyu.tar.gz", "window_decoration", "Gece-Koyu")):
            kt.unpack(archive(files), name, folder := Path(tempfile.mkdtemp(dir=self.home)))
            with patch.object(kt, "unpack", lambda _d, _n, dest, f=folder: __import__("shutil").copytree(f, dest, dirs_exist_ok=True)):
                part = self.store._open({}, (name, "https://store.kde.org/d"), self.home)[0]
            self.assertEqual((part.kind, part.id), (kind, want))

    def test_only_the_wanted_part_is_installed_and_applied(self):
        got = self.store.install("10", only=["window_decoration"])
        self.assertEqual([r["kind"] for r in got["applied_parts"]], ["window_decoration"])
        self.assertNotIn("ColorScheme", self.kde.keys)

    def test_existing_user_folders_are_never_replaced_or_removed(self):
        mine = self.home / "data/aurorae/themes/Gece"
        mine.mkdir(parents=True)
        (mine / "benim.txt").write_text("x")
        self.store.install("10")
        self.store.undo(self.kde.records[-1]["before_state"])
        self.assertEqual([p.name for p in mine.iterdir()], ["benim.txt"])

    def test_unsafe_packages_are_refused_and_leave_nothing(self):
        for bad in (archive({"../kac.colors": "x"}), archive({"A/index.theme": "[Icon Theme]"}, [("A/l", "/etc/hostname")]),
                    archive({"A/decoration.svg": "\x7fELF"}), b"<html>"):
            self.kde.files["d"] = bad
            with self.assertRaises(PolicyError):
                kt.ThemeStore(self.kde).install("12")
            self.assertEqual(self.files(), [])


class StoreSearchTests(unittest.TestCase):
    def test_a_name_the_store_search_misses_is_found_in_the_catalogue(self):
        from yaver_linux.agent.kde_personalize import KdePersonalizationService
        kde = KdePersonalizationService.__new__(KdePersonalizationService)
        item = lambda i, n: f"<content><id>{i}</id><name>{n}</name></content>"

        def fetch(url):
            found = item(2, "Apple MacOS [WhiteSur-Dark]") if "pagesize=100" in url else ""
            return f"<ocs><data>{item(1, 'Sweet') if 'search=dark' in url else ''}{found}</data></ocs>".encode()
        kde._ocs_fetch_fn = fetch
        names = [r["name"] for r in kde._query_kde_store_ocs("WhiteSur Dark", category="global_theme")]
        self.assertEqual(names, ["Apple MacOS [WhiteSur-Dark]", "Sweet"])


class StoreLimitTests(unittest.TestCase):
    def test_a_rate_limit_is_retried_once_and_then_explained(self):
        from urllib.error import HTTPError
        from yaver_linux.agent import kde_personalize as kp
        kde = kp.KdePersonalizationService.__new__(kp.KdePersonalizationService)
        kde._ocs_fetch_fn = None
        good = io.BytesIO(b"paket")
        good.geturl = lambda: "https://files06.pling.com/a"
        limit = HTTPError("u", 429, "Too Many Requests", {}, None)
        with patch("yaver_linux.network.web.safe_url"), patch.object(kp.time, "sleep") as slept:
            with patch("urllib.request.urlopen", side_effect=[limit, good]):
                self.assertEqual(kde._fetch_store_bytes("https://files06.pling.com/a"), b"paket")
            self.assertEqual(slept.call_count, 1)
            with patch("urllib.request.urlopen", side_effect=[limit] * 9) as calls, self.assertRaisesRegex(PolicyError, "istek sınırı"):
                kde._fetch_store_bytes("https://files06.pling.com/a")
            self.assertEqual(calls.call_count, 3)

    def test_the_same_theme_is_not_downloaded_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            asked = []
            for _run in range(2):  # two separate application runs
                kde = FakeKde(Path(tmp))
                kde._store_cache_dir = Path(tmp) / "onbellek"
                real = kde._fetch_store_bytes
                kde._fetch_store_bytes = lambda url, **k: (asked.append(url), real(url).replace(b"</name>", b"</name><changed>2026-01-01</changed>") if "/data/" in url else real(url))[1]
                self.assertNotIn("error", kt.ThemeStore(kde).inspect(["10"])["themes"][0])
            self.assertEqual(len(asked), len(set(asked)))


class StoreRedirectTests(unittest.TestCase):
    def fetch(self, final):
        from yaver_linux.agent.kde_personalize import KdePersonalizationService
        kde = KdePersonalizationService.__new__(KdePersonalizationService)
        kde._ocs_fetch_fn = None
        reply = io.BytesIO(b"paket")
        reply.geturl = lambda: final
        with patch("urllib.request.urlopen", return_value=reply), patch("yaver_linux.network.web.safe_url"):
            return kde._fetch_store_bytes("https://files06.pling.com/a")

    def test_only_the_stores_own_file_server_may_answer(self):
        self.assertEqual(self.fetch("https://ocs-dl.fra1.cdn.digitaloceanspaces.com/a"), b"paket")
        for other in ("http://ocs-dl.fra1.cdn.digitaloceanspaces.com/a", "https://baska.fra1.cdn.digitaloceanspaces.com/a",
                      "https://ornek.invalid/a"):
            with self.assertRaises(PolicyError):
                self.fetch(other)


if __name__ == "__main__":
    unittest.main()
