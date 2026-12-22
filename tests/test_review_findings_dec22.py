"""22 Aralık bağımsız güvenlik incelemesinin düşük önemli üç bulgusu."""
import unittest
from types import SimpleNamespace

from yaver_linux.agent.boundaries import _POSTING_RE
from yaver_linux.agent.continuation import _NOT_OWN_BROWSER_RE, _OWN_BROWSER_RE
from yaver_linux.learning.places import clean_address, named_site, site_name


class Findings(unittest.TestCase):
    def test_a_browser_that_must_not_be_used_is_not_asked_for(self):
        for text, asked in (("Tarayıcıyı açmadan şu sitedeki fiyatı bul", False), ("Brave'i kullanma, fiyatı bul", False),
                            ("Tarayıcımda aç ve ilk konuyu söyle", True), ("Sayfayı Brave'de aç", True)):
            self.assertEqual(bool(_OWN_BROWSER_RE.search(text)) and not _NOT_OWN_BROWSER_RE.search(text), asked, text)

    def test_a_subdomain_cannot_borrow_a_known_name(self):
        for url, name in (("https://reddit.evil.com/r/linux", "evil"), ("https://old.reddit.com/r/x", "reddit"),
                          ("https://www.turkhackteam.org/forumlar/", "turkhackteam"), ("https://forum.donanimhaber.com.tr/x", "donanimhaber")):
            self.assertEqual(site_name(url), name, url)
        self.assertFalse(named_site("Reddit'te aç", "https://reddit.evil.com/r/linux"))

    def test_addresses_of_people_are_not_kept(self):
        for path in ("/user/ad_soyad", "/u/birisi/yazilar", "/members/ad.123", "/@birisi"):
            self.assertEqual(clean_address("https://ornek.com" + path), "", path)
        self.assertTrue(clean_address("https://www.reddit.com/r/LinuxTurkey"))

    def test_a_subject_is_not_a_post(self):
        for text, posting in (("Bu konu için görsel üret", False), ("Bana gelen mesajı özetle", False), ("Techolay'da konu aç", True),
                              ("Reddit gönderisi hazırla", True), ("Yeni bir konu hazırla, görsel de ekle", True)):
            self.assertEqual(bool(_POSTING_RE.search(text)), posting, text)


if __name__ == "__main__":
    unittest.main()
