"""Black-box unit and contract tests for zero-LLM local desktop fast paths."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import time
import unittest
from unittest.mock import MagicMock, patch

from yaver_linux.agent.local_fast_path import (
    DesktopFastPathRoute,
    SCROLL_AGAIN_S,
    app_in_front,
    classify_desktop_fast_path,
    execute_desktop_fast_path,
)
from yaver_linux.security import Mode


class _FakePortal:
    def __init__(self, *, active: bool = False, locked: bool = False, control_active: bool = False) -> None:
        self.active = active
        self.locked = locked
        self.control_active = control_active


def _make_service(
    *,
    mode: Mode | None = Mode.ROOT,
    backend: object | None = None,
    desktop: object | None = None,
    kde: object | None = None,
) -> SimpleNamespace:
    if desktop is None and backend is not None:
        desktop = SimpleNamespace(desktop_backend=backend)
    return SimpleNamespace(mode=mode, desktop=desktop, kde_personalize=kde)


class LocalFastPathClassifyTests(unittest.TestCase):
    def test_desktop_status_queries_match_in_both_modes(self) -> None:
        queries = (
            "ekran paylaşımı açık mı",
            "ekran paylaşım durumu ne",
            "ekran paylaşılıyor mu",
            "masaüstü kontrolü açık mı",
            "fiziksel kontrol durumu nedir",
            "portal kontrol aktif mi",
            "hangi moddayız",
            "yaver aktif mod ne",
            "tam yetki açık mı",
        )
        for text in queries:
            for root in (False, True):
                with self.subTest(text=text, root=root):
                    route = classify_desktop_fast_path(text, mode_is_root=root)
                    self.assertEqual(route, DesktopFastPathRoute(kind="desktop_status"))

    def test_natural_turkish_window_queries_match_in_both_modes(self) -> None:
        list_cases = (
            "açık pencereler neler",
            "şu an açık uygulamalar hangileri",
            "masaüstünde çalışan olan pencereleri listele",
            "hangi pencereler açık",
            "hangi uygulamalar açık",
            "pencere listesi göster",
            "bilgisayarda açık uygulamalar var mı",
        )
        for text in list_cases:
            for root in (False, True):
                with self.subTest(kind="list_windows", text=text, root=root):
                    route = classify_desktop_fast_path(text, mode_is_root=root)
                    self.assertIsNotNone(route)
                    self.assertEqual(route.kind, "list_windows")

        focused_cases = (
            "aktif pencere hangisi",
            "şu an odaktaki uygulama ne",
            "şuanda odaktaki uygulama ne",
            "öndeki pencereyi göster",
            "ön plandaki pencere kim",
            "hangi pencere odakta",
            "hangi uygulama ön planda",
        )
        for text in focused_cases:
            for root in (False, True):
                with self.subTest(kind="focused_window", text=text, root=root):
                    route = classify_desktop_fast_path(text, mode_is_root=root)
                    self.assertIsNotNone(route)
                    self.assertEqual(route.kind, "focused_window")

    def test_kde_inspect_boundaries(self) -> None:
        r_plain = classify_desktop_fast_path("KDE tema ve panel düzenini göster", mode_is_root=False)
        self.assertEqual(r_plain, DesktopFastPathRoute(kind="kde_inspect", include_windows=False))

        r_wins = classify_desktop_fast_path("Plasma ayarlarını ve açık pencereleri incele", mode_is_root=False)
        self.assertEqual(r_wins, DesktopFastPathRoute(kind="kde_inspect", include_windows=True))

        r_readonly = classify_desktop_fast_path(
            "KDE temasını değiştirmeden ayarları göster", mode_is_root=True
        )
        self.assertEqual(r_readonly, DesktopFastPathRoute(kind="kde_inspect", include_windows=False))

        rejected = (
            "KDE temasını değiştir",
            "Plasma panel ekle",
            "KDE Plasma yeni sürüm yenilikleri neler",
            "Plasma tema önerir misin",
            "KDE ayarları nasıl yapılıyor",
        )
        for text in rejected:
            with self.subTest(rejected=text):
                self.assertIsNone(classify_desktop_fast_path(text, mode_is_root=True))

    def test_mode_root_vs_suggest_separation(self) -> None:
        mutating_inputs = (
            ("KCalc aç", "app_launch", "kcalc"),
            ("Dolphin başlat", "app_launch", "dolphin"),
            ("Kate'i kapat", "app_close", "kate"),
            ("Brave uygulamasını öne getir", "app_focus", "brave"),
            ("Firefox odakla", "app_focus", "firefox"),
        )
        for text, expected_kind, expected_target in mutating_inputs:
            with self.subTest(text=text):
                self.assertIsNone(classify_desktop_fast_path(text, mode_is_root=False))
                route = classify_desktop_fast_path(text, mode_is_root=True)
                self.assertIsNotNone(route)
                self.assertEqual(route.kind, expected_kind)
                self.assertEqual(route.target, expected_target)

        # Portal scroll, scroll_again and browser keys require BOTH mode_is_root and desktop_control_active
        portal_inputs = (
            ("aşağı kaydır", "portal_scroll"),
            ("biraz yukarı kaydır", "portal_scroll"),
            ("hızlı sağa kaydır", "portal_scroll"),
            ("biraz daha aşağı in", "scroll_again"),
            ("sonraki sekmeye geç", "browser_key"),
            ("bu sayfayı yenile", "browser_key"),
        )
        for text, expected_kind in portal_inputs:
            with self.subTest(portal=text):
                self.assertIsNone(classify_desktop_fast_path(text, mode_is_root=False, desktop_control_active=True))
                self.assertIsNone(classify_desktop_fast_path(text, mode_is_root=True, desktop_control_active=False))
                route = classify_desktop_fast_path(text, mode_is_root=True, desktop_control_active=True)
                self.assertIsNotNone(route)
                self.assertEqual(route.kind, expected_kind)

    def test_open_place_respects_root_mode(self) -> None:
        with patch("yaver_linux.actions.catalog.known_place", return_value="/tmp/Downloads") as kp:
            self.assertIsNone(classify_desktop_fast_path("İndirilenler klasörünü aç", mode_is_root=False))
            kp.assert_not_called()
            route = classify_desktop_fast_path("İndirilenler klasörünü aç", mode_is_root=True)
            self.assertEqual(route, DesktopFastPathRoute(kind="open_place", target="/tmp/Downloads"))

    def test_compound_multisegment_ambiguous_research_context_return_none(self) -> None:
        must_defer = (
            "",
            "   ",
            None,
            "/durum",
            "https://github.com aç",
            "http://localhost:8080 aç",
            "a " * 140,
            "KCalc aç, sonra kapat",
            "KCalc aç; Kate aç",
            "KCalc aç. Devam et",
            "KCalc aç? Sonra hesapla",
            "KCalc aç! Hemen kapat",
            "KCalc ve Kate aç",
            "KCalc açıp sonucu kontrol et",
            "yeni bir metin belgesi indir",
            "masaüstündeki tüm dosyaları sil",
            "bunu araştır ve raporla",
            "bu çok uzun sekiz kelimelik garip bir uygulama aç",
            "ekranı aç",
            "dosyayı aç",
            "pencereyi kapat",
            "mikrofonu aç",
            "tam yetkiyi aç",
            "onu kapat",
            "biraz daha",  # without root + active desktop control
        )
        for text in must_defer:
            with self.subTest(text=text):
                self.assertIsNone(
                    classify_desktop_fast_path(text, mode_is_root=True, desktop_control_active=False)  # type: ignore[arg-type]
                )


class LocalFastPathExecuteTests(unittest.TestCase):
    def test_resolve_app_failure_falls_back_to_none_without_executing(self) -> None:
        for resolve_outcome in (None, {"ok": False, "error": "bulunamadı"}, RuntimeError("boom")):
            desktop = MagicMock()
            if isinstance(resolve_outcome, Exception):
                desktop.resolve_app.side_effect = resolve_outcome
            else:
                desktop.resolve_app.return_value = resolve_outcome

            svc = _make_service(desktop=desktop)
            for kind in ("app_launch", "app_focus", "app_close"):
                with self.subTest(resolve=resolve_outcome, kind=kind):
                    res = execute_desktop_fast_path(DesktopFastPathRoute(kind=kind, target="olmayanapp"), svc)
                    self.assertIsNone(res)
            desktop.launch_app.assert_not_called()
            desktop.focus_app.assert_not_called()
            desktop.close_app.assert_not_called()

    def test_app_actions_preserve_guard_flags_and_keep_opened_windows(self) -> None:
        desktop = MagicMock()
        desktop.resolve_app.return_value = {"ok": True, "app_id": "org.kde.kcalc"}
        desktop.launch_app.return_value = {"ok": True, "summary": "KCalc başlatıldı. Pencere doğrulandı."}
        svc = _make_service(desktop=desktop)

        out = execute_desktop_fast_path(DesktopFastPathRoute(kind="app_launch", target="kcalc"), svc)
        self.assertIsNotNone(out)
        full, spoken, meta = out
        self.assertIn("KCalc başlatıldı", full)
        self.assertEqual(spoken, "KCalc başlatıldı.")
        self.assertEqual(meta["capability"], "desktop.launch_app")
        self.assertTrue(meta["fast_path"])
        desktop.keep_opened_windows.assert_called_once_with("desktop.launch_app")

        # Unprotected failure falls back to AI provider
        desktop.close_app.return_value = {"ok": False, "error": "bulunamadı"}
        self.assertIsNone(execute_desktop_fast_path(DesktopFastPathRoute(kind="app_close", target="kcalc"), svc))

        # Protected / unsaved / confirmation guard returns summary with ok=False instead of falling back
        desktop.close_app.return_value = {
            "ok": False,
            "unsaved": True,
            "summary": "Kaydedilmemiş değişiklikler var; kapatma onayı gerekiyor.",
        }
        guarded = execute_desktop_fast_path(DesktopFastPathRoute(kind="app_close", target="kcalc"), svc)
        self.assertIsNotNone(guarded)
        self.assertIn("Kaydedilmemiş", guarded[0])
        self.assertFalse(guarded[2]["ok"])

    def test_desktop_status_execution(self) -> None:
        backend = SimpleNamespace(portal_session=_FakePortal(active=True, locked=False, control_active=True))
        res_root = execute_desktop_fast_path(
            DesktopFastPathRoute(kind="desktop_status"), _make_service(mode=Mode.ROOT, backend=backend)
        )
        self.assertIsNotNone(res_root)
        self.assertIn("Tam Yetki", res_root[0])
        self.assertIn("ekran paylaşımı **açık**", res_root[0])
        self.assertIn("fiziksel masaüstü kontrolü **açık**", res_root[0])

        backend_obs = SimpleNamespace(portal_session=_FakePortal(active=True, locked=False, control_active=False))
        res_adv = execute_desktop_fast_path(
            DesktopFastPathRoute(kind="desktop_status"), _make_service(mode=Mode.ADVICE, backend=backend_obs)
        )
        self.assertIsNotNone(res_adv)
        self.assertIn("Yalnız Öneri", res_adv[0])
        self.assertIn("yalnız gözlem", res_adv[0])

        # Missing both portal and mode returns None
        self.assertIsNone(
            execute_desktop_fast_path(DesktopFastPathRoute(kind="desktop_status"), _make_service(mode=None, backend=None))
        )

    def test_list_windows_and_focused_window_execution(self) -> None:
        backend = MagicMock()
        backend.list_windows.return_value = {
            "ok": True,
            "windows": [
                {"title": "Gizli", "app_id": "hidden", "hidden": True},
                {"title": "Brave", "app_id": "brave-browser", "focused": True},
                {"title": "Dolphin", "app_id": "org.kde.dolphin", "focused": False},
            ],
        }
        backend.focused_window.return_value = {
            "ok": True,
            "window": {"title": "Brave", "app_id": "brave-browser", "pid": 4242},
        }
        svc = _make_service(backend=backend)

        lw = execute_desktop_fast_path(DesktopFastPathRoute(kind="list_windows"), svc)
        self.assertIsNotNone(lw)
        self.assertIn("2 açık pencere", lw[0])
        self.assertNotIn("Gizli", lw[0])
        self.assertIn("odakta", lw[0])

        fw = execute_desktop_fast_path(DesktopFastPathRoute(kind="focused_window"), svc)
        self.assertIsNotNone(fw)
        self.assertIn("Brave", fw[0])
        self.assertIn("4242", fw[0])

        backend.list_windows.return_value = {"ok": False}
        backend.focused_window.return_value = {"ok": False}
        self.assertIsNone(execute_desktop_fast_path(DesktopFastPathRoute(kind="list_windows"), svc))
        self.assertIsNone(execute_desktop_fast_path(DesktopFastPathRoute(kind="focused_window"), svc))

    def test_kde_inspect_and_open_place_execution(self) -> None:
        kde = MagicMock()
        kde.inspect_desktop.return_value = {
            "ok": True,
            "look_and_feel": "org.kde.breezedark.desktop",
            "panels": [{"location": "bottom", "height": 44, "widgets": ["a", "b"]}],
        }
        backend = MagicMock()
        backend.list_windows.return_value = {"ok": True, "windows": [{"title": "Kate", "focused": True}]}
        desktop = MagicMock(desktop_backend=backend)
        desktop.open_path.return_value = {"ok": True, "verified": True}
        svc = _make_service(desktop=desktop, kde=kde)

        ki = execute_desktop_fast_path(DesktopFastPathRoute(kind="kde_inspect", include_windows=True), svc)
        self.assertIsNotNone(ki)
        self.assertIn("breezedark", ki[0])
        self.assertIn("Panel 1", ki[0])
        self.assertIn("Kate", ki[0])

        op = execute_desktop_fast_path(DesktopFastPathRoute(kind="open_place", target="/home/user/Downloads"), svc)
        self.assertIsNotNone(op)
        desktop.open_path.assert_called_once_with("/home/user/Downloads", root_override=Path.home())
        desktop.keep_opened_windows.assert_called_with("desktop.open_path")
        self.assertIn("Downloads", op[0])

    def test_scroll_again_and_browser_key_guards(self) -> None:
        backend = MagicMock()
        backend._quick_screen_sig.return_value = (b"sig-before", 0.0)
        backend.list_windows.return_value = {
            "ok": True,
            "windows": [{"window_id": "w1", "app_id": "brave-browser", "focused": True, "pid": 999999}],
        }
        backend.portal_scroll.return_value = {"ok": True, "verified": True}
        backend.portal_press_key.return_value = {"ok": True, "input_sent": True}
        svc = _make_service(backend=backend)

        # Fresh scroll_again uses stored direction
        backend._fast_scroll = (time.monotonic(), "down")
        sa = execute_desktop_fast_path(DesktopFastPathRoute(kind="scroll_again", params={"direction": ""}), svc)
        self.assertIsNotNone(sa)
        backend.portal_scroll.assert_called_with(direction="down", intensity="normal")

        # Expired scroll_again falls back to None
        backend._fast_scroll = (time.monotonic() - (SCROLL_AGAIN_S + 5.0), "down")
        self.assertIsNone(
            execute_desktop_fast_path(DesktopFastPathRoute(kind="scroll_again", params={"direction": ""}), svc)
        )

        # F5 in frontmost browser succeeds without needing visible pixel delta
        bk = execute_desktop_fast_path(
            DesktopFastPathRoute(kind="browser_key", params={"key": "f5", "done": "Sayfayı yeniledim."}), svc
        )
        self.assertIsNotNone(bk)
        self.assertIn("yenileme", bk[0])

        # Non-browser in front -> browser_key returns None
        backend.list_windows.return_value = {
            "ok": True,
            "windows": [{"window_id": "w2", "app_id": "org.kde.kate", "focused": True, "pid": 999999}],
        }
        self.assertIsNone(
            execute_desktop_fast_path(
                DesktopFastPathRoute(kind="browser_key", params={"key": "ctrl+t", "done": "Yeni sekme açtım."}), svc
            )
        )

    def test_app_in_front_skips_yaver_and_plasmashell(self) -> None:
        import os

        backend = MagicMock()
        backend.list_windows.return_value = {
            "ok": True,
            "windows": [
                {"window_id": "y", "app_id": "yaver-linux", "pid": os.getpid(), "focused": True, "stacking": 99},
                {"window_id": "p", "app_id": "plasmashell", "pid": 100, "focused": False, "stacking": 50},
                {"window_id": "m", "app_id": "firefox", "pid": 200, "minimized": True, "focused": False, "stacking": 40},
                {"window_id": "k", "app_id": "org.kde.kate", "pid": 300, "focused": False, "stacking": 10},
            ],
        }
        front = app_in_front(backend)
        self.assertEqual(front.get("window_id"), "k")


if __name__ == "__main__":
    unittest.main()
