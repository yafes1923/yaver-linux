"""An unexpected dialog is closed without giving up unsaved work (synthetic controls)."""
from types import SimpleNamespace
import unittest
from unittest import mock

from yaver_linux.agent import interaction


LAYER = next(v for v in vars(interaction).values() if isinstance(v, type) and hasattr(v, "dismiss_unexpected_dialog"))


class DismissTests(unittest.TestCase):
    def press(self, text, *names):
        pressed = []
        controls = [SimpleNamespace(name=text, role="label", actions=[], bus_name="b", path="/0")]
        controls += [SimpleNamespace(name=n, role="push button", actions=["press"], bus_name="b", path=f"/{i}") for i, n in enumerate(names, 1)]
        fake = SimpleNamespace(_wait_for_app=lambda *_a, **_k: {"name": "Kate"}, atspi=SimpleNamespace(
            discover_for_app=lambda *_a, **_k: controls, do_action=lambda b, *_a, **_k: pressed.append(b.name) or True,
            _get_role=lambda *_a: ""))
        with mock.patch.object(interaction, "require_normal_user"):
            result = LAYER.dismiss_unexpected_dialog(fake, "kate")
        self.assertEqual(result["ok"], bool(pressed))
        return pressed

    def test_unsaved_work_is_never_given_up(self):
        self.assertEqual(self.press("Değişiklikler kaydedilsin mi?", "Kaydet", "Kaydetme", "İptal"), ["İptal"])
        self.assertEqual(self.press("Değişiklikler kaydedilsin mi?", "Evet", "Hayır"), [])
        self.assertEqual(self.press("Save changes?", "Save", "Don't Save", "Close"), [])
        self.assertEqual(self.press("Belge değişti", "Discard", "Save"), [])
        self.assertEqual(self.press("Yazdıkların kaybolacak", "Tamam"), [])
        self.assertEqual(self.press("Your changes will be lost", "Close", "Cancel"), ["Cancel"])

    def test_plain_dialogs_still_close(self):
        self.assertEqual(self.press("Yeni sürüm var", "Kur", "Hayır"), ["Hayır"])
        self.assertEqual(self.press("Bağlantı kesildi", "Tamam"), ["Tamam"])
        self.assertEqual(self.press("Dosya biçimlendirilsin mi?", "Tamam", "&Vazgeç"), ["&Vazgeç"])
        self.assertEqual(self.press("Kalıcı silinecek", "Tamam", "Ayrıntılar"), [])


if __name__ == "__main__":
    unittest.main()
