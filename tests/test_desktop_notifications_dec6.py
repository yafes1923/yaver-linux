"""Tests for concise native KDE desktop notifications and click routing (Item 4)."""
from __future__ import annotations

from pathlib import Path
import unittest

from yaver_linux.desktop_notifications import (
    format_concise_notification,
    jarvis_icon_path,
    route_for_category,
)


class DesktopNotificationsTests(unittest.TestCase):
    def test_icon_exists(self):
        icon = jarvis_icon_path()
        self.assertTrue(Path(icon).is_file(), f"Yaver logo icon missing: {icon}")

    def test_strips_redundant_prefix_and_keeps_max_two_lines(self):
        t, b = format_concise_notification(
            "Yaver Görev: Steam ücretsiz oyun takibi",
            "2 yeni ücretsiz oyun bulundu.\nAyrıntılar Otomasyon ekranında.\nhttps://store.steampowered.com/extra-line",
            category="yaver.automation",
        )
        self.assertEqual(t, "Steam ücretsiz oyun takibi")
        lines = b.splitlines()
        self.assertLessEqual(len(lines), 2)
        self.assertNotIn("https://", b)
        self.assertIn("2 yeni ücretsiz oyun bulundu.", lines[0])

    def test_technical_api_error_never_leaks_and_never_pretends_success(self):
        t, b = format_concise_notification(
            "Yaver Görev: Steam ücretsiz oyun takibi",
            "Serper, Brave Search ve Exa anahtarları bulunamadı; SearXNG HTTP 403 TimeoutError: https://searx.example/search",
            category="yaver.automation",
            failed=True,
        )
        self.assertEqual(t, "Steam ücretsiz oyun takibi")
        self.assertNotIn("Serper", b)
        self.assertNotIn("HTTP 403", b)
        self.assertNotIn("TimeoutError", b)
        self.assertIn("ulaşılamadı", b)
        self.assertIn("İşlem Kayıtlarında", b)
        self.assertLessEqual(len(b.splitlines()), 2)

    def test_category_click_routing(self):
        self.assertEqual(route_for_category("jarvis.security")["page"], "security")
        self.assertEqual(route_for_category("jarvis.guardian")["page"], "health")
        self.assertEqual(route_for_category("yaver.automation")["page"], "automation")
        self.assertEqual(route_for_category("jarvis.updates", detail_id="updates")["page"], "settings")
        self.assertEqual(route_for_category("jarvis.approval")["page"], "overview")

    def test_qt_router_activation_routes_page_and_detail(self):
        from PySide6.QtCore import QCoreApplication
        from yaver_linux.desktop_notifications import create_qt_notification_router

        app = QCoreApplication.instance() or QCoreApplication([])
        routed: list[tuple[str, str]] = []
        router = create_qt_notification_router(lambda page, detail: routed.append((page, detail)))
        try:
            router._deliver_on_gui_thread("security", "realtime_cookie_access")
            router._deliver_on_gui_thread("automation", "auto-123")
            self.assertEqual(routed, [("security", "realtime_cookie_access"), ("automation", "auto-123")])
        finally:
            router.close()


if __name__ == "__main__":
    unittest.main()
