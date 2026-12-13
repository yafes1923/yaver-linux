"""Playwright + matching Chromium as one verified, reversible update (Faz 6, 2026-12-13).

Before: the updater only knew the fixed pair 1.65.2 → 1.65.3 and refused any candidate whose browsers.json
differed, so Playwright 1.66.0 (Chromium 1255 → 1259) could never be installed. Versions now come from the
official PyPI record, the browser revision is installed next to the candidate driver, and rollback returns to
the untouched baseline driver and browser folder.
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from yaver_linux import playwright_updates as pu


def pypi(versions, *, host="files.pythonhosted.org", yanked=False):
    releases = {}
    for v in versions:
        releases[v] = [{"filename": pu.wheel_name(v), "yanked": yanked, "size": 1000,
                        "url": f"https://{host}/packages/{pu.wheel_name(v)}",
                        "digests": {"sha256": "a" * 64}}]
    stable = [v for v in versions if pu.VERSION_RE.fullmatch(v)]
    return json.dumps({"info": {"version": stable[-1] if stable else versions[-1]}, "releases": releases}).encode()


def manifest(rev):
    return [{"name": "chromium", "revision": rev, "browserVersion": f"1{rev}.0"},
            {"name": "ffmpeg", "revision": "1013"}]


class Fixture:
    """A fake baseline (1.65.3 / Chromium 1255) and candidate builders that write real files."""

    def __init__(self, root: Path, *, candidate_rev="1259"):
        self.root = root
        self.calls = []
        self.candidate_rev = candidate_rev
        self.fail_version = None
        self.baseline = root / "venv-site"
        (self.baseline / "playwright").mkdir(parents=True)
        (self.baseline / "playwright" / "driver.txt").write_text("1.65.3")
        (self.baseline / "playwright-1.65.3.dist-info").mkdir()
        (self.baseline / "playwright-1.65.3.dist-info" / "METADATA").write_text("Version: 1.65.3")

    def install_site(self, wheel, target):
        target.mkdir(parents=True)
        version = wheel.name.split("-")[1]
        (target / "playwright").mkdir()
        (target / "playwright" / "driver.txt").write_text(version)
        package = target / "playwright" / "driver" / "package"
        package.mkdir(parents=True)
        (package / "browsers.json").write_text(json.dumps({"browsers": manifest(self.candidate_rev)}))
        (target / f"playwright-{version}.dist-info").mkdir()
        self.calls.append(("site", version))

    def install_browsers(self, site, target):
        self.calls.append(("browsers", site.name, target.name))
        rev = pu.browser_manifest(site)[0]["revision"]
        chrome = target / f"chromium-{rev}" / "chrome-linux64"
        chrome.mkdir(parents=True)
        (chrome / "chrome").write_text("binary")

    def tester(self, site, browsers=None):
        version = (site / "playwright" / "driver.txt").read_text() if site else "1.65.3"
        if version == self.fail_version:
            return {"ok": False, "version": version}
        browser = "1255" if browsers is None else browsers.name.split("-")[-1]
        return {"ok": True, "version": version, "browser": browser, "render": "r" + browser}

    def updates(self):
        return pu.PlaywrightUpdates(
            self.root / "managed", tester=self.tester, requester=lambda url: pypi(["1.65.3", "1.66.0", "1.67.0a1"]),
            downloader=lambda entry, dest: dest.write_bytes(b"wheel"), site_installer=self.install_site,
            browser_installer=self.install_browsers,
            baseline=lambda: (self.baseline, "1.65.3", manifest("1255")))


class PlaywrightCoupledUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fx = Fixture(Path(self.tmp.name))
        self.updates = self.fx.updates()

    def tearDown(self):
        self.tmp.cleanup()

    def test_latest_stable_release_comes_from_the_official_record(self):
        entry = pu.latest_release(lambda url: pypi(["1.65.3", "1.66.0", "1.67.0a1"]))
        self.assertEqual(entry["version"], "1.66.0")
        self.assertEqual(entry["filename"], pu.wheel_name("1.66.0"))
        with self.assertRaises(ValueError):
            pu.latest_release(lambda url: pypi(["1.66.0"], host="evil.example"))
        with self.assertRaises(ValueError):
            pu.latest_release(lambda url: pypi(["1.66.0"], yanked=True))

    def test_new_browser_revision_is_installed_with_the_driver_and_rolled_back(self):
        result = self.updates.switch(idle=lambda: True, accept_tradeoff=True)
        self.assertEqual((result["old"], result["new"]), ("1.65.3", "1.66.0"))
        site, version = pu.read_active(self.updates.root)
        self.assertEqual((site.name, version), ("release-1.66.0", "1.66.0"))
        browsers = pu.active_browsers(self.updates.root)
        self.assertEqual(browsers.name, "browsers-1259")
        self.assertTrue((browsers / "chromium-1259/chrome-linux64/chrome").is_file())
        self.assertEqual(len([c for c in self.fx.calls if c[0] == "browsers"]), 1)
        restored = self.updates.switch(restore=True, idle=lambda: True)
        self.assertEqual(restored["new"], "1.65.3")
        self.assertIsNone(pu.active_browsers(self.updates.root))
        self.assertEqual(pu.read_active(self.updates.root)[1], "1.65.3")
        # The newer pair stays on disk, verified, so a later re-apply needs no download.
        self.assertTrue((self.updates.root / "browsers-1259").is_dir())

    def test_same_browser_revision_needs_no_browser_download(self):
        self.fx.candidate_rev = "1255"
        self.updates.switch(idle=lambda: True, accept_tradeoff=True)
        self.assertFalse([c for c in self.fx.calls if c[0] == "browsers"])
        self.assertIsNone(pu.active_browsers(self.updates.root))

    def test_failed_activation_returns_to_the_previous_pair(self):
        self.fx.fail_version = "1.66.0"
        with self.assertRaises(ValueError):
            self.updates.switch(idle=lambda: True, accept_tradeoff=True)
        self.assertEqual(self.updates.active_version(), "1.65.3")
        self.assertIsNone(pu.active_browsers(self.updates.root))

    def test_selector_outside_the_managed_layout_is_refused(self):
        self.updates.switch(idle=lambda: True, accept_tradeoff=True)
        marker = self.updates.marker
        row = json.loads(marker.read_text())
        for bad in ({"location": "release-../x", "version": "../x"},
                    {"location": "release-1.66.0", "version": "1.65.3"},
                    {"browsers": "../../.playwright-browsers"}):
            marker.write_text(json.dumps({**row, **bad}))
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pu.read_active(self.updates.root)
                pu.active_browsers(self.updates.root)

    def test_browser_tree_tampering_blocks_activation_check(self):
        self.updates.switch(idle=lambda: True, accept_tradeoff=True)
        (self.updates.root / "browsers-1259" / "chromium-1259" / "chrome-linux64" / "chrome").write_text("evil")
        with self.assertRaises(ValueError):
            self.updates.verify_startup(recover=False, idle=lambda: True)
        self.assertTrue(self.updates.verify_startup(recover=True, idle=lambda: True))
        self.assertEqual(pu.read_active(self.updates.root)[1], "1.65.3")


if __name__ == "__main__":
    unittest.main()
