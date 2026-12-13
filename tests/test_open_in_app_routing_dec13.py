"""'X'i Y'de aç' opens a resource X in app Y; it is not 'launch an app named X' (2026-12-13).

Real failure: "Türkhackteam Linux bölümünü Brave'de aç lütfen" became desktop.open(app="türkhackteam linux bölümünü
brave'de") and ended with "Bu adla kurulu uygulama bulamadım".
"""
import unittest

from yaver_linux.actions.catalog import recognize


class OpenInAppRoutingTests(unittest.TestCase):
    def test_resource_in_app_requests_go_to_the_agent(self):
        for text in ("Türkhackteam Linux bölümünü Brave'de aç lütfen", "youtube'u brave'de aç",
                     "rapor.pdf dosyasını okular'da aç", "Kate'de notlar.txt'yi aç",
                     "forumun Linux sayfasını tarayıcımda aç", "github sitesini firefox'ta aç"):
            intent = recognize(text)
            self.assertFalse(intent and intent[0] == "desktop.open", (text, intent))

    def test_plain_app_launch_still_uses_the_fast_path(self):
        for text, app in (("Brave'i aç", "brave"), ("Steam'i aç", "steam"), ("firefox'u aç", "firefox"),
                          ("kate aç", "kate"), ("Visual Studio Code aç", "visual studio code")):
            self.assertEqual(recognize(text), ("desktop.open", {"app": app}), text)


    def test_bare_domain_in_browser_opens_as_https(self):
        from yaver_linux.actions.catalog import parameters
        intent = recognize("Brave'de techolay.net aç")
        self.assertEqual(intent[0], "browser.open")
        self.assertEqual(parameters(*intent)["site"], "https://techolay.net/")
        self.assertEqual(parameters("browser.open", {"site": "www.turkhackteam.org/forumlar"})["site"],
                         "https://www.turkhackteam.org/forumlar")

    def test_unknown_phrase_target_is_left_to_the_agent_not_failed(self):
        for text in ("Brave'de türkhackteam linux bölümünü aç", "tarayıcıda steam turkey grubunu aç"):
            self.assertIsNone(recognize(text), text)

    def test_unsafe_targets_are_still_refused(self):
        from yaver_linux.actions.catalog import parameters
        for site in ("http://127.0.0.1:8080", "localhost", "file:///etc/passwd", "192.168.1.1"):
            with self.assertRaises(ValueError, msg=site):
                parameters("browser.open", {"site": site})


if __name__ == "__main__":
    unittest.main()
