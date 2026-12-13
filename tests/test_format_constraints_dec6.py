"""Dec 6 real forums: the first turn asked for "büyük renkli kalın başlıklar, görseller, tablo, kod
bloğu, kaynak linkleri"; the follow-up "Aynı konuda techolay'da da konu aç, yine gönderme" produced
white headings and no code block, because presentation requirements were never durable constraints."""
from __future__ import annotations

import unittest

from yaver_linux.agent.task_context import active_task_constraints, extract_user_constraints, is_task_continuation


FIRST = ("Linux'ta oyun performansını artırmak için detaylı bi rehber hazırla, forumda konu aç ama gönderme. "
         "Başlıklar büyük renkli kalın olsun, araya konuyla ilgili görseller koy, gerekirse tablo ve kod bloğu "
         "kullan, kaynak linkleri ekle.")
FOLLOW = "Güzel olmuş. Aynı konuda başka bir forumda da konu aç, yine gönderme. Görselleri dosya olarak yükle."


class FormatConstraintTests(unittest.TestCase):
    def test_open_browser_session_constraint_is_inherited_only_for_followups(self):
        request = "Normal Brave oturumumda mevcut taslağı aç."
        self.assertIn("browser:active_session_only", extract_user_constraints(request))
        self.assertIn("browser:active_session_only", active_task_constraints([request], "Devam et."))
        self.assertNotIn("browser:active_session_only", active_task_constraints([request], "Bugün hava nasıl?"))

    def test_presentation_requirements_become_constraints(self):
        c = extract_user_constraints(FIRST)
        for tag in ("format:headings_large", "format:headings_colored", "format:headings_bold",
                    "format:inline_images", "format:tables", "format:code_blocks", "format:source_links"):
            self.assertIn(tag, c)

    def test_follow_up_on_same_topic_is_a_continuation_and_inherits_format(self):
        self.assertTrue(is_task_continuation(FOLLOW))
        c = active_task_constraints([FIRST], FOLLOW)
        self.assertIn("format:headings_colored", c)
        self.assertIn("format:code_blocks", c)

    def test_unrelated_requests_get_no_format_tags(self):
        self.assertEqual([t for t in extract_user_constraints("Bugün hava nasıl?") if t.startswith("format:")], [])
        self.assertFalse(is_task_continuation("Yarın saat kaçta toplantı var?"))


if __name__ == "__main__":
    unittest.main()
