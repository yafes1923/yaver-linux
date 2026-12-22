"""Focused tests for unified Guardian design standard across all QML pages, Limine detection, and Steam relevance fix."""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from yaver_linux.agent.automation import _extract_stems, _is_relevant, _prioritize_current_sources, _topic_terms
from yaver_linux.network import public_search
from yaver_linux.system_info import detect_environment


class UnifiedDesignAndFixesTests(unittest.TestCase):
    def test_limine_detected_when_boot_is_root_only_on_cachyos(self) -> None:
        # Simulate CachyOS where /boot is 0700 root:root (unreadable to unprivileged user),
        # so /boot/limine.conf returns False, while /etc/limine-entry-tool.conf and /usr/bin/limine exist.
        readable = {
            "/etc/limine-entry-tool.conf",
            "/etc/limine-snapper-sync.conf",
            "/etc/default/limine",
            "/usr/bin/limine",
            "/usr/bin/snapper",
            "/etc/snapper/configs",
        }
        part_root = mock.Mock(mountpoint="/", fstype="btrfs")
        part_boot = mock.Mock(mountpoint="/boot", fstype="vfat")
        env = detect_environment(partitions=[part_root, part_boot], exists=lambda p: p in readable)
        self.assertEqual(env["bootloader"], "Limine")
        self.assertEqual(env["rootFilesystem"], "btrfs")
        self.assertEqual(env["bootFilesystem"], "vfat")
        self.assertEqual(env["snapshotTool"], "Snapper")

        # Without /usr/bin/limine or boot config, must still honestly report Doğrulanamadı
        env_none = detect_environment(partitions=[part_root], exists=lambda _p: False)
        self.assertEqual(env_none["bootloader"], "Doğrulanamadı")

    def test_steam_free_games_rejects_unrelated_gta6_and_stale_articles(self) -> None:
        query = "Steam ücretsiz oyunlar bedava oyun kampanyası"
        goal = "Steam'de o anda ücretsiz edinilebilen oyunları araştır; oyun adlarını, ücretsiz olma koşullarını ve doğrulanmış bağlantıları bildir."
        keywords = ["Steam", "ücretsiz oyun"]
        kw_groups = [_extract_stems(k) for k in keywords if _extract_stems(k)]
        anchors = _topic_terms(*keywords)
        terms = _topic_terms(query, goal)

        steam_ok = {
            "title": "Steam Ücretsiz Promosyon: World of Warships — Starter Pack",
            "url": "https://store.steampowered.com/app/844890/",
            "snippet": "Steam resmî mağazasında şu anda ücretsiz kampanya kapsamında listelenen oyun.",
            "published": "2026-12-07T22:00:06+03:00",
            "provider": "Steam Resmî Mağaza API",
        }
        gta6_irrelevant = {
            "title": "Kick GTA 6 CANLI YAYIN İZLE: Kick GTA 6 kampanyası nedir, ücretsiz oyun nasıl alınır?",
            "url": "https://www.haberler.com/haber/kick-gta-6-canli-izle-kick-gta-6-kampanyasi-nedir-20439380-haberi/",
            "snippet": "Kick canlı yayınında GTA 6 kampanyası ve ücretsiz oyun çekilişi detayları.",
            "published": "2026-11-18T09:32:00+03:00",
            "provider": "Haberler.com",
        }
        stale_steam = {
            "title": "Steam'de 2 oyun ücretsiz olarak veriliyor",
            "url": "https://www.cumhuriyet.com.tr/bilim-teknoloji/steam-de-2-oyun-ucretsiz-olarak-veriliyor-2503259",
            "snippet": "Steam'de sınırlı süreli ücretsiz oyun kampanyası.",
            "published": "2026-05-12T18:15:00+03:00",
            "provider": "Cumhuriyet",
        }

        self.assertTrue(_is_relevant(steam_ok, anchors, terms, keyword_groups=kw_groups))
        # GTA 6 article must be REJECTED both with explicit keywords AND without keywords!
        self.assertFalse(_is_relevant(gta6_irrelevant, anchors, terms, keyword_groups=kw_groups))
        self.assertFalse(_is_relevant(gta6_irrelevant, set(), terms, keyword_groups=[]))

        # Stale May 2026 article must be dropped for "o anda ücretsiz edinilebilen" current-state goal!
        now = datetime(2026, 12, 7, 19, 0, tzinfo=timezone.utc)
        kept, dropped = _prioritize_current_sources([steam_ok, stale_steam], query, goal, now=now)
        self.assertEqual(dropped, 1)
        self.assertEqual([x["url"] for x in kept], [steam_ok["url"]])

    def test_public_search_does_not_dilute_official_steam_with_gta6_rss(self) -> None:
        official = [{
            "title": "Steam Ücretsiz Promosyon: Example Game",
            "url": "https://store.steampowered.com/app/12345/",
            "snippet": "Steam resmî ücretsiz promosyon",
            "provider": "Steam Resmî Mağaza API",
        }]
        noisy_rss = [{
            "title": "Kick GTA 6 CANLI YAYIN İZLE: ücretsiz oyun nasıl alınır?",
            "url": "https://www.haberler.com/haber/kick-gta-6/",
            "snippet": "Kick GTA 6 kampanyası",
            "provider": "Bing Haberler RSS",
        }]
        with mock.patch.object(public_search, "search_steam_store_official", return_value=official), \
             mock.patch.object(public_search, "search_bing_news_rss", return_value=noisy_rss), \
             mock.patch.object(public_search, "search_google_news_rss", return_value=[]), \
             mock.patch.object(public_search, "search_wikipedia_official", return_value=[]), \
             mock.patch.object(public_search, "safe_public_url", return_value=True):
            hits = public_search.search_public_web("Steam ücretsiz oyunlar", language="tr", limit=6)
        self.assertEqual([h["url"] for h in hits], ["https://store.steampowered.com/app/12345/"])

    def test_all_pages_and_setup_wizard_render_zero_qml_warnings_across_sizes(self) -> None:
        script = f"""
import os, sys, tempfile
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["YAVER_DESKTOP_SIDE_EFFECTS"] = "0"
os.environ["YAVER_SKIP_SETUP_WIZARD"] = "1"
from pathlib import Path
from PySide6.QtCore import QObject, QUrl, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

warnings = []
def handler(mode, ctx, msg):
    if any(k in msg for k in ("ReferenceError", "TypeError", "Unable to assign", "Binding loop", "is not a type")):
        warnings.append(msg)
qInstallMessageHandler(handler)

app = QGuiApplication(sys.argv)
tmp = Path(tempfile.mkdtemp(prefix="jarvis-all-pages-"))
from yaver_linux.controller import Controller
from yaver_linux.setup_wizard import SetupWizardBridge

ctrl = Controller(tmp, auto_connect=False)
wiz = SetupWizardBridge(ctrl.preferences, fresh_profile=False)
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("backend", ctrl)
engine.rootContext().setContextProperty("setupWizard", wiz)
ui_dir = Path({str(Path(__file__).resolve().parents[1] / "src/yaver_linux/ui")!r})
engine.load(QUrl.fromLocalFile(str(ui_dir / "Main.qml")))
assert engine.rootObjects(), f"Main.qml failed: {{warnings}}"
win = engine.rootObjects()[0]

# Visit all pages across 3 window widths + verify Atatürk corner & classic_blue option
page_count = len(win.property("pageKeys").toVariant())
for w, h in ((1420, 940), (980, 760), (760, 700)):
    win.setWidth(w); win.setHeight(h)
    for page_idx in range(page_count):
        win.setProperty("page", page_idx)
        for _ in range(4):
            app.processEvents()

# Verify key redesigned controls exist across pages
for name in (
    "sidebarMotto", "mottoTitle",
    "healthStatusCard", "healthOverviewMonitorSwitch", "guardianHealthScanButton",
    "securityStatusCard", "guardianOverviewAvSwitch", "guardianScanButton", "guardianUpdateAllBtn",
    "automationPage", "automationHeroCard", "automationTabTasks", "automationTabHistory", "automationSummaryRow",
    "systemUpdateCard", "systemUpdatePreview", "softwareBootCard",
    "hardwarePage", "cpuCard", "gpuCard", "ramCard", "storageCard", "thermalSummaryCard",
    "logsPage", "operationSummaryRow", "copyAllOperationsButton",
    "settingsPage",
):
    assert win.findChild(QObject, name) is not None, f"Missing control: {{name}}"
# The wizard takes memory only while it is needed.
import time
def wait_for(wanted):
    end = time.monotonic() + 5
    while time.monotonic() < end and not wanted():
        app.processEvents()
        time.sleep(0.01)
    return wanted()
def wizard():
    return win.findChild(QObject, "setupWizard")
assert wizard() is None, "a finished setup must not build the wizard"
for button in ("wizardPause", "wizardSkip"):
    wiz.reopen()
    assert wait_for(lambda: wizard() is not None and wizard().property("opened")), "Settings must open the wizard"
    wizard().findChild(QObject, button).clicked.emit()
    assert wait_for(lambda: wizard() is None), f"{{button}} must close the wizard and give its memory back"

# Narrow settings use the category selector. Turkish and ASCII searches lead to the same page.
settings_index = win.pageIndex("settings")
win.openPage("settings")
app.processEvents()
settings = win.findChild(QObject, "settingsPage")
search = win.findChild(QObject, "settingsSearchField")
compact = win.findChild(QObject, "settingsCompactCategory")
assert win.property("page") == settings_index == 9
assert compact.property("visible")

def visual_child(item, name):
    if item.objectName() == name:
        return item
    for child in item.childItems():
        found = visual_child(child, name)
        if found is not None:
            return found
    return None

for query in ("ÖĞRENME", "ogrenme cpu"):
    search.setProperty("text", query)
    app.processEvents()
    assert visual_child(settings, "settingsCategory8").property("visible")
    assert not visual_child(settings, "settingsCategory0").property("visible")
    search.accepted.emit()
    app.processEvents()
    assert settings.property("currentCategory") == 8
    assert search.property("text") == ""
search.setProperty("text", "eslesmeyen-terim")
app.processEvents()
assert not visual_child(settings, "settingsCategory8").property("visible")
search.setProperty("text", "")

# New menu order keeps the historic route positions, including notification activation.
for key, index in (("health", 2), ("hardware", 7), ("software", 6), ("logs", 8), ("knowledge", 10)):
    ctrl.notificationNavigateRequested.emit(key, "")
    app.processEvents()
    assert win.property("page") == index
assert win.findChild(QObject, "knowledgeHubSearchField").property("visible")
ctrl.notificationNavigateRequested.emit("settings", "updates")
app.processEvents()
assert settings.property("currentCategory") == 6

# Verify theme toggle (obsidian <-> classic_blue) still works with 0 warnings
ctrl.setThemeName("classic_blue")
for _ in range(4): app.processEvents()
ctrl.setThemeName("obsidian")
for _ in range(4): app.processEvents()

assert not warnings, f"QML warnings: {{warnings}}"
ctrl.close()
print("ALL_PAGES_QML_OK")
"""
        env = dict(os.environ)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=45, env=env, check=False)
        self.assertEqual(r.returncode, 0, f"STDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
        self.assertIn("ALL_PAGES_QML_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
