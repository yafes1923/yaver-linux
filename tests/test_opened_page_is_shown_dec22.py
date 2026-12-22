"""22 Aralık: sayfa açıldıktan sonra model aynı kareyi görmek için dört-beş ayrı çağrı yapıyordu (~13 sn)."""
import unittest
from types import SimpleNamespace
from unittest import mock

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.desktop_control import DesktopControlService

OPENED = {"ok": True, "verified": True, "summary": "Sayfa açıldı"}


class OpenedPage(unittest.TestCase):
    def show(self, params, result=OPENED, **backend):
        service = DesktopControlService.__new__(DesktopControlService)
        service.desktop_backend = SimpleNamespace(with_opened_page=mock.Mock(return_value={"image_data_url": "x"}, **backend))
        return service._show_opened(dict(result), params, None), service.desktop_backend.with_opened_page

    def test_only_when_asked_and_really_open(self):
        self.assertEqual(self.show({"capture_after": True})[0], {"image_data_url": "x"})
        for params, result in (({}, OPENED), ({"capture_after": True, "isolated": True}, OPENED),
                               ({"capture_after": True}, {"ok": False}), ({"capture_after": True}, {"ok": True, "verified": False})):
            shown, called = self.show(params, result)
            self.assertEqual(shown, result)
            called.assert_not_called()

    def test_a_failed_picture_does_not_hide_the_opened_page(self):
        self.assertEqual(self.show({"capture_after": True}, side_effect=RuntimeError)[0], OPENED)

    def test_no_screen_without_an_active_share(self):
        backend = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        backend.portal_session = SimpleNamespace(active=False)
        backend.capture_authorized_screen = mock.Mock(side_effect=AssertionError)
        self.assertEqual(backend.with_opened_page(OPENED), OPENED)
        backend.portal_session.active = True
        backend._settle_after_input = lambda cancel_event=None: False
        backend.capture_authorized_screen = mock.Mock(return_value={"ok": True, "image_data_url": "x", "fresh_image": True})
        shown = backend.with_opened_page(OPENED)
        self.assertEqual(shown["image_data_url"], "x")
        self.assertTrue(shown["summary"].startswith("Açılan sayfa bu yanıtta"))
        self.assertFalse(backend.capture_authorized_screen.call_args.kwargs["auto_recover"])


if __name__ == "__main__":
    unittest.main()
