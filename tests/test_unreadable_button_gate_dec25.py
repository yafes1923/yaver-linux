"""Unreadable or unlabeled buttons must never be clicked blindly under target_text."""
from __future__ import annotations

import unittest

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter, other_button


class UnreadableButtonGateTests(unittest.TestCase):
    def _backend(self, read_result=None, *, raises=False):
        b = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        b._judged = ("Yayınla", "Yayınla")
        b._hint_read = (0, 0, 0, "", 0.0)
        b.click_target = lambda p, **kw: {**p, "x": 100, "y": 200, "coordinate_space": "global"}
        if raises:
            b.read_click_target = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("OCR unreadable"))
        else:
            b.read_click_target = lambda *a, **k: dict(read_result)
        clicked = []
        b.portal_click = lambda **kw: (clicked.append(kw), {"ok": True, "verified": True})[1]
        b.visible_text = lambda **kw: ""
        return b, clicked

    def test_other_button_refuses_unreadable_or_empty_labels(self):
        self.assertTrue(other_button({"label": "", "editor": True, "unreadable": True}, "Yayınla"))
        self.assertTrue(other_button({"label": "", "editor": True, "unreadable": False}, "Yayınla"))
        self.assertTrue(other_button({"label": "Yayınla", "editor": True, "unreadable": True}, "Yayınla"))
        self.assertTrue(other_button({"label": "", "editor": False, "unreadable": True}, "Tamam"))
        # Legitimate single look-alike slip on a readable publish button remains allowed
        self.assertFalse(other_button({"label": "Yay1nla", "editor": True, "unreadable": False}, "Yayınla"))

    def test_click_once_refuses_blind_click_when_read_click_target_fails(self):
        b, clicked = self._backend(raises=True)
        res = b._click_once({"target_text": "Yayınla", "app_id": "brave-browser"}, None)
        self.assertFalse(res["ok"])
        self.assertEqual(clicked, [])

    def test_click_once_refuses_blind_click_when_button_is_unreadable_even_outside_editor(self):
        b, clicked = self._backend({"label": "", "editor": False, "unreadable": True})
        res = b._click_once({"target_text": "Gönder", "app_id": "brave-browser"}, None)
        self.assertFalse(res["ok"])
        self.assertEqual(clicked, [])

    def test_click_once_refuses_empty_label_on_publish_button(self):
        b, clicked = self._backend({"label": "", "button": "", "editor": True, "unreadable": False})
        res = b._click_once({"target_text": "Yayınla", "app_id": "brave-browser"}, None)
        self.assertFalse(res["ok"])
        self.assertEqual(clicked, [])


if __name__ == "__main__":
    unittest.main()
