"""Modelsiz kısa masaüstü işleri (2026-12-22): hesap makinesinde bir çarpma 17 sn, bir sekmeye tıklama 15 sn sürüyordu."""
import unittest
from unittest import mock

from yaver_linux.agent.quick_tasks import QuickTasks, parse_quick_task
from yaver_linux.security import PolicyError


class ParseTests(unittest.TestCase):
    def test_natural_forms(self):
        for text, want in {
            "Hesap makinesini aç ve 45 çarpı 12 işlemini yap.": {"kind": "calculate", "keys": "45*12", "result": "540"},
            "hesap makinesini açıp 1250 / 8 hesapla": {"kind": "calculate", "keys": "1250/8", "result": "156,25"},
            "Hesap makinesinde 2 + 3 çarpı 4 kaç eder?": {"kind": "calculate", "keys": "2+3*4", "result": "14"},
            "Pull requests sekmesine tıkla": {"kind": "click", "name": "Pull requests", "control": "sekme"},
            "“Önizleme” düğmesine basar mısın": {"kind": "click", "name": "Önizleme", "control": "dugme"},
            "ekrandaki Ayarlar menüsüne tıkla": {"kind": "click", "name": "Ayarlar", "control": "menu"},
            "Videoyu durdur": {"kind": "media", "action": "pause"},
            "videoyu devam ettir": {"kind": "media", "action": "play"},
            "videoyu 30 saniye ileri sar": {"kind": "media", "action": "seek", "seconds": 30},
            "2 dakika geri sar": {"kind": "media", "action": "seek", "seconds": -120},
            "ileri sar": {"kind": "media", "action": "seek", "seconds": 10},
            "sonraki şarkıya geç": {"kind": "media", "action": "next"},
            "Bu pencereyi küçült": {"kind": "window", "action": "minimize"},
            "pencereyi eski haline getir": {"kind": "window", "action": "restore"},
            "Kate'i aç ve \"Alışveriş: süt, ekmek\" yaz": {"kind": "type_in_new", "app": "Kate", "text": "Alışveriş: süt, ekmek"},
        }.items():
            self.assertEqual(parse_quick_task(text), want, text)

    def test_anything_open_to_interpretation_goes_to_the_model(self):
        for text in (
            "Hesap makinesini aç", "hesap makinesini aç ve 5 bölü 0 yap", "hesap makinesini aç ve maaşımın yüzde 18'ini hesapla",
            "Kate'i aç ve kısa bir şiir yaz", "ilk sekmeye tıkla", "sonraki sekmeye geç", "uygun düğmeye tıkla",
            "Pull requests sekmesine tıkla ve ilkini oku", "video hakkında bilgi ver", "videoyu durdurmadan sesi kıs",
            "Bu pencereyi neden küçültemiyorum?", "Issues sekmesine tıklarsam ne olur?",
        ):
            self.assertIsNone(parse_quick_task(text), text)

    def test_risky_buttons_are_never_quick(self):
        for name in ("Gönder", "Konu oluştur", "Yayınla", "Satın al", "Sil", "Hesabı sil", "Giriş yap", "Oturum aç", "Fork",
                     "Merge pull request", "İzin ver", "Onayla", "Post reply", "Delete", "Ödeme yap", "Dosyayı yükle", "Sepete ekle"):
            self.assertIsNone(parse_quick_task(f"{name} düğmesine tıkla"), name)


class ClickTests(unittest.TestCase):
    def setUp(self):
        self.b = mock.MagicMock()
        self.b.portal_input._stream_position = (0, 0)
        self.b._quick_screen_sig.return_value = (None, None)
        self.b.read_click_target.return_value = {"label": "Kod", "editor": False}
        self.b.portal_click.return_value = {"ok": True, "state_changed": True}
        self.q = QuickTasks(mock.MagicMock(desktop_backend=self.b), mock.MagicMock())
        p = mock.patch("yaver_linux.agent.local_fast_path.app_in_front",
                       return_value={"window_id": 7, "app_id": "brave-browser", "focused": True})
        p.start()
        self.addCleanup(p.stop)

    def click(self):
        return self.q.run({"kind": "click", "name": "Kod"}, instruction="Kod sekmesine tıkla")

    def test_clicks_the_one_visible_match(self):
        self.b.locate_text.return_value = {"ok": True, "rect": [100, 200, 40, 20]}
        self.assertTrue(self.click()["verified"])
        self.assertEqual((self.b.portal_click.call_args.kwargs["x"], self.b.portal_click.call_args.kwargs["y"]), (120, 210))

    def test_ambiguous_or_missing_name_is_not_clicked(self):
        for why in ("“Kod” ekranda görünmüyor.", "“Kod” ekranda 2 yerde var."):
            self.b.locate_text.return_value = {"ok": False, "error": why}
            with self.assertRaises(PolicyError):
                self.click()
        self.b.portal_click.assert_not_called()

    def test_a_publishing_control_under_the_point_is_not_clicked(self):
        self.b.locate_text.return_value = {"ok": True, "rect": [100, 200, 40, 20]}
        self.b.read_click_target.return_value = {"label": "Yayınla", "editor": True}
        with self.assertRaises(PolicyError):
            self.click()
        self.b.portal_click.assert_not_called()

    def test_typing_never_goes_into_an_app_that_was_already_open(self):
        self.q.desktop.resolve_app.return_value = {"ok": True}
        self.q.desktop.is_running.return_value = {"running": True}
        with self.assertRaises(PolicyError):
            self.q.run({"kind": "type_in_new", "app": "Kate", "text": "x y"})
        self.b.portal_type_text.assert_not_called()


class QuickClickBoundaryTests(unittest.TestCase):
    def test_a_button_that_may_send_or_buy_is_never_pressed_without_the_model(self):
        """Review finding: "Post düğmesine tıkla" on a social page would have been pressed without a card."""
        for name in ("Post", "Submit", "Share", "Comment", "Öde", "Tamam", "Evet", "Create", "Tweet", "Continue", "Kaydı bitir"):
            for word in ("düğmesine", "butonuna"):
                with self.subTest(name=name, word=word):
                    self.assertIsNone(parse_quick_task(f"{name} {word} tıkla"))
        self.assertIsNone(parse_quick_task("Post sekmesine tıkla"))
        self.assertIsNone(parse_quick_task("hesap makinesini aç 99999999999 * 99999999999 hesapla"))
        for text in ("Yenile düğmesine tıkla", "Issues sekmesine tıkla"):
            self.assertIsNotNone(parse_quick_task(text), text)


class TypeTextWindowTests(unittest.TestCase):
    def test_type_text_takes_the_window_the_other_input_tools_take(self):
        """The model writes a whole post, names the window like everywhere else, and must not write it all again."""
        from unittest.mock import patch
        from yaver_linux.agent.registry import CapabilityRegistry
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter

        adapter = DesktopBackendAdapter()
        registry = CapabilityRegistry()
        adapter.register_capabilities(registry)
        for name in ("type_text", "scroll", "click", "hover", "press_key", "paste_image"):
            self.assertIn("window_id", registry.get(f"desktop.{name}").input_schema["properties"], name)
        with patch.object(adapter, "_run_portal_input", return_value={"ok": True}) as run:
            adapter.portal_type_text(text="merhaba", app_id="brave-browser", window_id=42)
        self.assertEqual(run.call_args.kwargs["window_id"], 42)


class DocumentPicturePathTests(unittest.TestCase):
    def test_full_path_inside_the_workspace_is_the_same_picture_and_outside_stays_refused(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import MagicMock, patch
        from yaver_linux.agent import documents
        from yaver_linux.security import PolicyError

        service = next(v for v in vars(documents).values() if isinstance(v, type) and hasattr(v, "_document_markdown"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            obj = service.__new__(service)
            obj.files = MagicMock()
            with patch.object(service, "_encode_safe_image_data_uri", return_value=("data:,", 1, 1)):
                obj._document_markdown("t", f"![a]({root}/alt/a.png)", root)
                self.assertEqual(obj.files.resolve_safe_path.call_args.args[0], "alt/a.png")
                for outside in ("/etc/a.png", f"{root}/../a.png", "~/../a.png"):
                    with self.subTest(outside), self.assertRaises(PolicyError):
                        obj._document_markdown("t", f"![a]({outside})", root)


if __name__ == "__main__":
    unittest.main()
