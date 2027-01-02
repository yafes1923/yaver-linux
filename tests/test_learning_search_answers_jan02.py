"""Jan 2 audit: what the user removed stays removed, failures are no proof, a slow search service does not stall the answer."""
from pathlib import Path
import json
import tempfile
import threading
import time
import unittest
from unittest import mock

from yaver_linux import answer_policy as A
from yaver_linux.learning.skills import SkillCompiler, usage_line
from yaver_linux.learning.store import LearningStore
from yaver_linux.rich_content import parse_rich_blocks


class RemovedStaysRemoved(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = LearningStore(Path(folder.name) / "learning.sqlite3")
        self.addCleanup(self.store.close)
        self.skills = SkillCompiler(self.store)

    def lesson(self, body, **more):
        return self.store.upsert_lesson(**{**dict(kind="working_method", scope_key="rapor_hazirlama", title_tr="Rapor hazırlama", lesson_tr=body,
                                                  source_origin="verified_outcome", status="active"), **more})

    def skill(self):
        return self.skills.create_candidate_skill(slug="rapor_yaz", title_tr="Rapor yaz", description_tr="Rapor hazırlar.",
                                                  steps_markdown="1. Dosyayı oku.\n2. Raporu yaz.", auto_activate=True)

    def test_a_deleted_lesson_does_not_return_in_other_words(self):
        first = self.lesson("Önce kaynak dosyaları oku, sonra raporu yaz.")
        self.assertTrue(first["ok"], first)
        self.assertTrue(self.store.delete_lesson(first["id"]))
        again = self.lesson("Raporu yazmadan önce bütün kaynakları sırayla incele.")
        self.assertTrue(again.get("tombstone_blocked"), again)
        self.assertTrue(self.lesson("Raporu iki sayfada tut.", source_origin="user_direct")["ok"])

    def test_a_switched_off_lesson_is_not_replaced_by_an_active_one(self):
        first = self.lesson("Önce kaynak dosyaları oku, sonra raporu yaz.")
        self.store.set_lesson_state(first["id"], status="disabled")
        self.assertFalse(self.lesson("Raporu yazmadan önce bütün kaynakları sırayla incele.", supersede_contradicting=True)["ok"])

    def test_one_removed_lesson_does_not_silence_the_whole_area(self):
        area = dict(kind="user_correction", scope_key="web:browser.open_url")
        for remove in (self.store.delete_lesson, self.store.permanently_delete_lesson, lambda i: self.store.set_lesson_state(i, status="disabled")):
            first = self.lesson("Haberleri açarken reklamlı siteleri kullanma.", source_origin="user_correction", **area)
            self.assertTrue(first["ok"], first)
            remove(first["id"])
            other = self.lesson("Videoları her zaman tam ekran aç.", source_origin="user_correction", **area)
            self.assertTrue(other["ok"], other)
            self.store._conn.execute("DELETE FROM learned_lessons"); self.store._conn.execute("DELETE FROM deleted_tombstones"); self.store._conn.commit()
        # Kullanıcının yeni sözü, sildiği konuda da dinlenir; kendiliğinden öğrenilen dinlenmez.
        first = self.lesson("Önce kaynak dosyaları oku, sonra raporu yaz.")
        self.store.delete_lesson(first["id"])
        self.assertFalse(self.lesson("Raporu yazmadan önce bütün kaynakları sırayla incele.")["ok"])
        self.assertTrue(self.lesson("Raporu iki sayfada tut.", source_origin="user_correction")["ok"])

    def test_a_deleted_skill_does_not_return(self):
        self.assertTrue(self.skill()["ok"])
        self.assertTrue(self.skills.delete_skill("rapor_yaz"))
        self.assertTrue(self.skill().get("tombstone_blocked"))

    def test_the_card_shows_rate_and_last_use(self):
        self.skill()
        for ok in (True, False):
            self.skills.record_skill_outcome("rapor_yaz", succeeded=ok)
        row = next(s for s in self.skills.list_skills() if s["slug"] == "rapor_yaz")
        self.assertRegex(usage_line(row), r"^Başarı %80 \(4/5 kullanım\) · Son kullanım \d\d\.\d\d\.\d{4} · Kaynak")

    def test_a_year_later_the_deletion_is_still_remembered_and_the_daily_run_keeps_the_limit(self):
        import time as t
        from yaver_linux.learning.maintenance import LearningMaintenanceEngine
        first = self.lesson("Önce kaynak dosyaları oku, sonra raporu yaz.")
        self.store.permanently_delete_lesson(first["id"])
        self.skill(); self.skills.delete_skill("rapor_yaz")
        care = LearningMaintenanceEngine(self.store)
        care._enforce_capacity(cadence="monthly", now_ts=t.time() + 400 * 86400)
        self.assertTrue(self.skill().get("tombstone_blocked"))
        self.assertTrue(self.lesson("Raporu yazmadan önce bütün kaynakları sırayla incele.").get("tombstone_blocked"))
        now = t.time()
        self.assertTrue(self.lesson("Uzun listelerde önce başlıkları karşılaştır.", scope_key="ornek")["ok"])
        with self.store._conn as c:
            # A copy of a real row for each, so that the test does not have to know every column.
            names = [r[1] for r in c.execute("PRAGMA table_info(learned_lessons)")]
            row = dict(zip(names, tuple(c.execute("SELECT * FROM learned_lessons WHERE status='active' LIMIT 1").fetchone())))
            for i in range(230):
                new = row | {"id": f"d{i}", "scope_key": f"konu{i}", "content_hash": f"h{i}"}
                c.execute(f"INSERT INTO learned_lessons({','.join(names)}) VALUES ({','.join('?' * len(names))})", [new[n] for n in names])
        care._enforce_capacity(cadence="daily", now_ts=now)
        self.assertEqual(self.store._conn.execute("SELECT COUNT(*) FROM learned_lessons WHERE status='active'").fetchone()[0], 200)


class SearchSwitchesOver(unittest.TestCase):
    def run_search(self, answers):
        from yaver_linux.agent import web_research as W
        service = W.WebResearchToolService()
        asked = []

        def search(_query, *, provider, **_):
            asked.append(provider)
            return answers[provider]()
        broker = mock.Mock(search=search)
        flags = dict(configured=False, serper_configured=True, exa_configured=True, exa_mode="lite", tavily_configured=True, tavily_mode="basic")
        with mock.patch.object(service, "_broker", broker), mock.patch.object(W, "HEDGE_AFTER_S", .3), \
                mock.patch.object(service, "_active_search_config", return_value=("auto", "", flags)), \
                mock.patch.object(service, "_manual_search_order", return_value=("serper", "tavily", "exa")):
            start = time.monotonic()
            out = service.web_search("Debian 13 kurulum rehberi")
            return out, asked, time.monotonic() - start

    @staticmethod
    def hits(name):
        return lambda: {"provider": name, "hits": [{"title": "Debian kurulum rehberi", "url": "https://www.debian.org/releases/", "snippet": "Debian 13 kurulum"}]}

    def test_a_silent_provider_gets_company(self):
        release = threading.Event()
        self.addCleanup(release.set)
        out, asked, took = self.run_search({"serper": lambda: release.wait(20) and {}, "tavily": self.hits("Tavily"), "exa": self.hits("Exa")})
        self.assertTrue(out["ok"], out)
        self.assertEqual(asked[:2], ["serper", "tavily"])
        self.assertLess(took, 5)

    def test_a_quick_answer_costs_one_request(self):
        out, asked, _ = self.run_search({n: self.hits(n) for n in ("serper", "tavily", "exa")})
        self.assertTrue(out["ok"])
        self.assertEqual(set(asked), {"serper"})


class AnswerShape(unittest.TestCase):
    def test_the_result_under_its_own_heading_stays_in_sight(self):
        filler = " ".join(f"Ölçüm {i} günlükte ayrıntılı olarak yer alıyor ve ayrıca değerlendirildi." for i in range(20))
        out = A.fold_review_answer(f"## Sonuç\nDisk dolmak üzere. Hemen yer açılmalı.\n\n## Bulgular\n{filler}\n\n## Ne yapmalı\n1. Önbelleği temizle.")
        body = out.split("```yaver-details")[0]
        self.assertIn("Disk dolmak üzere", body)
        self.assertNotIn("Ölçüm 7", body)

    def test_a_checkup_of_the_computer_gets_its_own_format(self):
        for text in ("Bilgisayarımı güvenlik ve sorunlar açısından incele", "sistemi genel olarak kontrol et", "Bilgisayarım yavaş, incele"):
            self.assertTrue(A.asks_computer_checkup(text), text)
        for text in ("bilgisayar fiyatlarını incele", "bu dosyadaki güvenlik sorunlarını incele", "bilgisayarı kapat", "sistem hatası nedir",
                     "projemin güvenlik sorunlarını sistemli incele"):
            self.assertFalse(A.asks_computer_checkup(text), text)
        self.assertIn("yaver-system", A.response_instructions(False, {}, "Bilgisayarımı güvenlik açısından incele"))
        self.assertNotIn("yaver-system", A.response_instructions(True, {}, "Bilgisayarımı güvenlik açısından incele"))

    def test_the_formats_told_to_the_model_are_the_ones_shown(self):
        for lang, payload in (("yaver-system", '{"title":"Kaynaklar","metrics":[{"label":"Bellek","value":1.9,"max":2.7,"unit":"GB"}]}'),
                              ("yaver-card", '{"title":"Yedek","tone":"success","summary":"Alındı","items":[{"label":"Boyut","value":"2 GB"}]}'),
                              ("yaver-chart", '{"type":"bar","title":"Disk","unit":"GB","items":[{"label":"Ev","value":9},{"label":"Sistem","value":11}]}')):
            json.loads(payload)
            self.assertEqual(parse_rich_blocks(f"```{lang}\n{payload}\n```")[0]["type"], lang.removeprefix("yaver-"))

    def test_questions_about_what_is_new_are_searched(self):
        from yaver_linux.intents import network_intent
        for text in ("GTA 6 çıktı mı?", "son depremler", "Son büyük deprem nerede oldu?", "İstanbul'da deprem mi oldu", "sınav sonuçları açıklandı mı", "yeni sezon çıktı mı"):
            self.assertEqual((network_intent(text) or ("",))[0], "search", text)
        for text in ("deprem nedir", "yazıcıdan çıktı mı alacağım", "ekrana bir şey çıktı mı", "oyun klasörünü aç"):
            self.assertNotEqual((network_intent(text) or ("",))[0], "search", text)

    def test_a_copied_weather_card_keeps_its_temperatures(self):
        from yaver_linux.controller import Controller
        card = {"location": "Ankara", "days": [{"day": "Bugün", "condition": "Kapalı", "tempMin": "0,6°", "tempMax": "9,6°"}]}
        text = Controller._format_structured_block_text("jarvis-weather", json.dumps(card))
        self.assertIn("- Bugün · Kapalı · 0,6 °C / 9,6 °C", text)


if __name__ == "__main__":
    unittest.main()
