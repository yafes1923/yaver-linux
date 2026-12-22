"""KDE Portal file dialogs (2026-12-05, real desktop):

- xdg-desktop-portal-kde draws both the browser's/Flatpak's file chooser and the consent
  dialogs (screen sharing, remote control, device access...). Yaver blocked the whole
  process, so an ordinary "Dosya Aç"/"Farklı Kaydet" window was treated as a security window.
- KWin keeps every portal window out of screen casts and the portal exposes no AT-SPI tree,
  so the model could not see the dialog either.

Ordinary file dialogs become controllable through a narrow, verified path; consent dialogs stay
protected (fail closed for any portal-owned title)."""
from __future__ import annotations

import unittest

from yaver_linux.agent.portal_dialogs import (
    classify_portal_window,
    input_block_reason,
    is_portal_app,
    sensitive_upload_reason,
)

PORTAL = "org.freedesktop.impl.portal.desktop.kde"


class ClassifyPortalWindowTests(unittest.TestCase):
    def test_caller_titled_file_choosers_are_file_dialogs(self):
        for title in ("Yüklenecek dosyayı seçin", "Farklı Kaydet", "Open File", "Dosya Aç", "Dosyayı Kaydet",
                      "Klasör Seç", "File Upload", "Yaver test dosya seçici"):
            self.assertEqual(classify_portal_window(PORTAL, title), "file_dialog", title)

    def test_consent_and_portal_owned_dialogs_stay_protected(self):
        for title in ("Uzaktan Denetim İstendi", "Remote control requested", "Ekran Paylaşımı İstendi",
                      "Screen Sharing Requested", "Aygıt Erişimi İstendi", "Giriş Yakalama İstendi",
                      "Uygulama Seç", "Choose Application", "Arka Plan Etkinliği",
                      "Brave ile Kullanıcı Bilgisi Paylaş?", "Web Uygulaması Başlatıcısı Oluştur?",
                      "Ekran Görüntüsü İstendi", "Kısayolları Ekle", ""):
            self.assertEqual(classify_portal_window(PORTAL, title), "protected", title)

    def test_title_with_credential_words_is_protected(self):
        self.assertEqual(classify_portal_window(PORTAL, "Parola dosyasını seçin"), "protected")

    def test_non_portal_windows_are_not_classified(self):
        self.assertIsNone(classify_portal_window("brave-browser", "Dosya Aç"))
        self.assertTrue(is_portal_app("xdg-desktop-portal-kde"))
        self.assertFalse(is_portal_app("org.kde.dolphin"))


class InputBlockReasonTests(unittest.TestCase):
    def test_file_dialog_accepts_input(self):
        self.assertIsNone(input_block_reason(PORTAL, "Farklı Kaydet"))

    def test_consent_dialog_and_auth_windows_are_blocked(self):
        self.assertTrue(input_block_reason(PORTAL, "Uzaktan Denetim İstendi"))
        self.assertTrue(input_block_reason("org.kde.polkit-kde-authentication-agent-1", "Kimlik Doğrulama Gerekli"))
        self.assertTrue(input_block_reason("org.keepassxc.KeePassXC", "Veritabanı"))
        self.assertTrue(input_block_reason("kwalletd6", ""))

    def test_ordinary_window_is_not_blocked(self):
        self.assertIsNone(input_block_reason("brave-browser", "Yeni konu aç | Forum - Brave"))


class SensitiveUploadTests(unittest.TestCase):
    def test_credential_stores_and_keys_are_refused(self):
        for p in ("/home/u/Belgeler/kasa.kdbx", "/home/u/id_ed25519", "/home/u/Belgeler/Cookies",
                  "/home/u/Belgeler/logins.json", "/home/u/Belgeler/key4.db", "/home/u/yedek/wallet.dat",
                  "/home/u/Masaüstü/sertifika.pem", "/home/u/Belgeler/.env", "/home/u/Belgeler/parolalar.txt"):
            self.assertTrue(sensitive_upload_reason(p), p)

    def test_ordinary_media_and_documents_pass(self):
        for p in ("/home/u/Resimler/kapak görseli.png", "/home/u/Belgeler/rehber.pdf", "/home/u/İndirilenler/tanıtım.mp4"):
            self.assertIsNone(sensitive_upload_reason(p), p)



class PortalInputGuardTests(unittest.TestCase):
    def _portal(self, focused):
        from unittest.mock import MagicMock
        from yaver_linux.agent.portal_input import WaylandPortalInputController
        portal = WaylandPortalInputController()
        portal._active = True
        portal._session_handle = "/org/freedesktop/portal/desktop/session/u/s1"
        portal._bus = MagicMock()
        portal.focused_target = lambda app: focused
        portal.self_input_block_reason = lambda: ""
        return portal

    def test_file_dialog_receives_input(self):
        portal = self._portal({"pid": 1537, "app_id": PORTAL, "title": "Farklı Kaydet"})
        self.assertEqual(portal._guard_target(PORTAL)["title"], "Farklı Kaydet")

    def test_consent_dialog_with_title_is_refused(self):
        from yaver_linux.security import PolicyError
        for title in ("Uzaktan Denetim İstendi", "Ekran Paylaşımı İstendi", "Uygulama Seç"):
            portal = self._portal({"pid": 1537, "app_id": PORTAL, "title": title})
            with self.assertRaises(PolicyError):
                portal._guard_target(PORTAL)

    def test_portal_target_without_focus_verifier_is_refused(self):
        from yaver_linux.security import PolicyError
        portal = self._portal({})
        portal.focused_target = None
        with self.assertRaises(PolicyError):
            portal._guard_target(PORTAL)


class FileDialogSelectValidationTests(unittest.TestCase):
    """Validation happens before any window lookup or input."""

    def _backend(self, dialogs):
        from unittest.mock import MagicMock
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        b = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        b.open_file_dialogs = MagicMock(return_value=dialogs)
        b.activate_window = MagicMock(return_value={"ok": True})
        b._run_portal_input = MagicMock(return_value={"ok": True})
        return b

    def test_sensitive_or_missing_files_send_no_input(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "kasa.kdbx"; key.write_text("x")
            b = self._backend([{"window_id": 1, "app_id": PORTAL, "title": "Dosya Aç", "focused": True}])
            r = b.file_dialog_select(path=str(key), mode="open")
            self.assertFalse(r["ok"]); self.assertTrue(r.get("blocked_by_policy"))
            r = b.file_dialog_select(path=str(Path(d) / "yok.png"), mode="open")
            self.assertFalse(r["ok"])
            existing = Path(d) / "var.png"; existing.write_text("x")
            r = b.file_dialog_select(path=str(existing), mode="save")
            self.assertFalse(r["ok"])
            b._run_portal_input.assert_not_called()

    def test_no_open_dialog_explains_the_next_step(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            img = Path(d) / "görsel.png"; img.write_bytes(b"\x89PNG")
            b = self._backend([])
            r = b.file_dialog_select(path=str(img), mode="open")
            self.assertFalse(r["ok"])
            self.assertIn("Açık bir KDE dosya penceresi yok", r["error"])
            b._run_portal_input.assert_not_called()

    def test_open_dialog_closed_after_answer_is_verified(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as d:
            img = Path(d) / "görsel.png"; img.write_bytes(b"\x89PNG")
            dlg = {"window_id": 7, "app_id": PORTAL, "title": "Dosya yükle", "focused": True}
            b = self._backend([dlg])
            b.open_file_dialogs = MagicMock(side_effect=[[dlg], []])
            b._sleep_cancelable = lambda s, c: True
            r = b.file_dialog_select(path=str(img), mode="open")
            self.assertTrue(r["ok"]); self.assertTrue(r["verified"])
            b.activate_window.assert_called_once()

    def test_several_files_are_checked_one_by_one_and_quoted(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as d:
            names = [Path(d) / "bir.png", Path(d) / "iki uç.png"]
            for f in names:
                f.write_bytes(b"\x89PNG")
            secret = Path(d) / "kasa.kdbx"; secret.write_text("x")
            dlg = {"window_id": 7, "app_id": PORTAL, "title": "Dosya yükle", "focused": True}
            b = self._backend([dlg])
            r = b.file_dialog_select(paths=[str(names[0]), str(secret)])
            self.assertTrue(r.get("blocked_by_policy")); b._run_portal_input.assert_not_called()
            self.assertFalse(b.file_dialog_select(paths=[str(f) for f in names], mode="folder")["ok"])
            self.assertFalse(b.file_dialog_select()["ok"])
            b.open_file_dialogs = MagicMock(side_effect=[[dlg], []])
            b._sleep_cancelable = lambda s, c: True
            r = b.file_dialog_select(paths=[str(f) for f in names])
            self.assertTrue(r["verified"]); self.assertEqual(r["selected_count"], 2)
            self.assertEqual(b._run_portal_input.call_args.kwargs["text"], f'"{names[0]}" "{names[1]}"')
            self.assertTrue(b._run_portal_input.call_args.kwargs["file_dialog"])


class FreeInputIntoFileDialogTests(unittest.TestCase):
    """22 Aralık: a path typed with type_text chose files for upload without the outgoing-file check."""

    def _backend(self, title="Dosya Aç", app=PORTAL):
        from unittest.mock import MagicMock
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        window = {"window_id": 7, "app_id": app, "title": title, "focused": True, "pid": 4}
        b = DesktopBackendAdapter()
        b.portal_input = MagicMock(active=True, presence_marker=None)
        b.portal_session = None
        b._let_owner_finish = lambda c: None
        b._guard_input_target = lambda **k: ""
        b._ensure_target_focused = lambda *a, **k: window
        b.focused_target = lambda *a, **k: window
        b._input_allowed = lambda: True
        return b

    def test_text_return_and_click_are_refused(self):
        b, sent = self._backend(), []
        for r in (b._run_portal_input(lambda p: sent.append(1), app_id=PORTAL, text="/home/x/a.png"),
                  b.portal_press_key(key="Return", app_id=PORTAL, window_id=7)):
            self.assertFalse(r["ok"]); self.assertIs(r["input_sent"], False)
            self.assertIn("file_dialog_select", r["error"])
        self.assertEqual(sent, [])

    def test_escape_the_checked_tool_and_other_windows_still_work(self):
        sent = []
        b = self._backend()
        b._run_portal_input(lambda p: sent.append("select"), app_id=PORTAL, file_dialog=True)
        b.portal_press_key(key="Escape", app_id=PORTAL, window_id=7)
        self.assertTrue(b.portal_input.send_shortcut.called)
        b = self._backend("Belge - KWrite", "org.kde.kwrite")
        b._run_portal_input(lambda p: sent.append("kwrite"), app_id="org.kde.kwrite")
        self.assertEqual(sent, ["select", "kwrite"])


class OutgoingSelectionTests(unittest.TestCase):
    def test_the_receiving_app_decides_whether_a_file_leaves(self):
        from yaver_linux.agent.boundaries import _outgoing_files
        task = "Bunları açar mısın"  # says nothing about sharing
        p = {"path": "/a/1.png", "paths": ["/a/1.png", "/b/2.png"]}
        self.assertEqual(_outgoing_files("desktop.file_dialog_select", p, task, sends=True), ["/a/1.png", "/b/2.png"])
        self.assertEqual(_outgoing_files("desktop.file_dialog_select", p, task), [])
        self.assertEqual(_outgoing_files("desktop.file_dialog_select", {**p, "mode": "save"}, task, sends=True), [])
        paste = {"path": "/a/1.png", "app_id": "brave-browser"}
        self.assertEqual(_outgoing_files("desktop.paste_image", paste, task), ["/a/1.png"])
        self.assertEqual(_outgoing_files("desktop.paste_image", {**paste, "app_id": "org.kde.kwrite"}, task), [])

    def test_the_backend_names_the_app_behind_the_dialog(self):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        b = DesktopBackendAdapter()
        read = lambda: b.read_click_target("desktop.file_dialog_select", {})["sends"]
        for app, sends in (("brave-browser", True), ("org.kde.kwrite", False)):
            b._last_target_app = app
            self.assertIs(read(), sends)
        b._last_target_app = PORTAL
        b.list_windows = lambda **k: {"ok": True, "windows": [{"app_id": "org.kde.kate"}, {"app_id": "firefox"}]}
        self.assertTrue(read())
        b.list_windows = lambda **k: {"ok": True, "windows": [{"app_id": "org.kde.kate"}]}
        self.assertFalse(read())

    def test_one_foreign_file_in_the_selection_asks(self):
        from types import SimpleNamespace
        from yaver_linux.agent.boundaries import find_boundary
        import os, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            shots = Path(os.path.realpath(d)) / "docs" / "screenshots"; shots.mkdir(parents=True)
            other = Path(os.path.realpath(d)) / "ozel.png"; other.write_bytes(b"x")
            good = [shots / "a.png", shots / "b.png"]
            for f in good:
                f.write_bytes(b"x")
            task = "Reddit gönderisi hazırla; docs/screenshots klasöründen 2 ekran görüntüsü olsun"
            ask = lambda files: find_boundary("desktop.file_dialog_select", {"paths": [str(f) for f in files]},
                                              spec=None, verdict=SimpleNamespace(decision="allow"), instruction=task,
                                              seen={"sends": True})
            self.assertIsNone(ask(good))
            self.assertEqual(ask([good[0], other]).kind, "data_transfer")


if __name__ == "__main__":
    unittest.main()
