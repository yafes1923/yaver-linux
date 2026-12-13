"""2026-12-13: skills applied to the owner's real turns were mostly unrelated (a THT forum guide got
photo/video-editor alternatives, a browser logout got the PipeWire audio guide). A single generic verb
("uygula", "aç", "incele", "çıkış") or a substring of an app name must not select a skill."""
import unittest

from yaver_linux.learning.bundled_skills import BundledSkillLibrary


class SkillRelevanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = BundledSkillLibrary()

    def slugs(self, q):
        return [s["slug"] for s in self.lib.match_for_query(q, limit=3)]

    def test_real_unrelated_turns_get_no_skill(self):
        for q in (
            "oturum açıktı neden bütün hesaplarımdan çıkış yapıldı incele",
            "denem yap doğrula x işaretrine basma mousu en sağ üste götür",
            "CachyOSNord uygula",
            "sen gir konuyu önizle paylaşma",
            "hazırladığımız rehberin altındaki resimler sil konu aralarına koy",
        ):
            self.assertEqual(self.slugs(q), [], q)

    def test_app_name_substring_is_not_a_match(self):
        self.assertNotIn("win_alt_video_audio_edit",
                         self.slugs("tht de proton sevisleri hakkında detaylı rehber hazırla"))

    def test_question_words_do_not_count(self):
        self.assertNotIn("linux_flatpak_vs_native_choice", self.slugs("steam kart düşürme için en iyi program hangisi"))

    def test_relevant_requests_still_match(self):
        self.assertEqual(self.slugs("ses gelmiyor hoparlörden")[0], "audio_pipewire_output_diag")
        self.assertIn("win_alt_photo_graphics", self.slugs("photoshop yerine linuxta ne kullanabilirim"))
        self.assertIn(self.slugs("diskim doldu yer aç")[0], ("sys_cleanup_inspect", "sys_disk_space_hogs"))
        self.assertIn("game_steam_library_check", self.slugs("steam kütüphanemdeki oyunları kontrol et"))


if __name__ == "__main__":
    unittest.main()
