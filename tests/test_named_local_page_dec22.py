"""22 Aralık: isteğinde yazdığı yerel sunucu ("http://127.0.0.1:8765/...") kullanıcının tarayıcısında açılmadı."""
import unittest
from types import SimpleNamespace
from unittest import mock

from yaver_linux.agent.desktop_control import DesktopControlService
from yaver_linux.agent.local_devices import loopback_pages_named, named_loopback_url
from yaver_linux.security import PolicyError


class NamedLocalPage(unittest.TestCase):
    def test_only_the_server_the_user_wrote(self):
        named = loopback_pages_named("Tarayıcımda http://127.0.0.1:8765/forums/donanim/ sayfasını aç, localhost:3000'e de bak")
        self.assertEqual(named, {("127.0.0.1", 8765), ("localhost", 3000)})
        for url in ("http://127.0.0.1:8765/forums/donanim/post-thread", "http://localhost:3000"):
            self.assertEqual(named_loopback_url(url, named), url)
        for url in ("http://127.0.0.1:9000/", "http://127.0.0.1/", "http://192.168.1.1/", "http://a:b@127.0.0.1:8765/", "http://127.0.0.1:8765@evil.com/",
                    "file:///etc/passwd", "http://127.0.0.1:8765.evil.com/", "javascript:alert(1)", "http://[::1]:8765/", "http://127.0.0.1:99999/"):
            self.assertEqual(named_loopback_url(url, named), "", url)

    def test_no_address_in_the_request_opens_nothing(self):
        for text in ("Yerel forumu aç", "", "evil-localhost:3000 yaz", "127.0.0.1.evil.com:80 aç", "user@localhost:22"):
            self.assertEqual(loopback_pages_named(text), frozenset(), text)

    def test_the_browser_gets_it_only_when_named(self):
        opened = []
        service = SimpleNamespace(named_loopback=frozenset(), _launch_validated_url=lambda url, **k: opened.append(url) or {"ok": True})
        with mock.patch("yaver_linux.agent.desktop_control.require_normal_user"):
            with self.assertRaises(PolicyError):
                DesktopControlService.open_url(service, "http://127.0.0.1:8765/a")
            service.named_loopback = loopback_pages_named("http://127.0.0.1:8765 aç")
            DesktopControlService.open_url(service, "http://127.0.0.1:8765/a")
            with self.assertRaises(PolicyError):
                DesktopControlService.open_url(service, "http://127.0.0.1:631/admin")
        self.assertEqual(opened, ["http://127.0.0.1:8765/a"])


if __name__ == "__main__":
    unittest.main()
