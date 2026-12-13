"""Natural research routes and source specificity; no real API calls."""
import unittest
from unittest.mock import Mock
from yaver_linux.intents import network_intent
from yaver_linux.network.relevance import search_query,relevant,relevance_score

class ResearchLanguageTests(unittest.TestCase):
    def test_natural_ascii_and_current_event_requests_route_to_search(self):
        for query in ('pythonun en guncel surumu kac resmi siteden bakarmisin',
                      "Türkiye'de son günlerde fon kriziyle ilgili neler yaşandı? Kaynaklarıyla anlat.",
                      'linux kernelin son stabil sürümünü bul resmi linki de ver',
                      'bugun teknolojide neler olmus bi arastirsana',
                      'internetten araştır ve kaynaklarıyla anlat'):
            with self.subTest(query=query):self.assertEqual(network_intent(query)[0],'search')
    def test_specific_fund_crisis_news_is_not_replaced_by_general_turkey_news(self):
        query="Türkiye'deki fon kriziyle ilgili son haberleri araştır kaynaklarıyla anlat"
        self.assertIn('fon',search_query(query).casefold())
        self.assertFalse(relevant(query,{'url':'https://example.org/spor','title':'Türkiye son dakika futbol haberi','text':'Son gelişmeler ve lig sonuçları.'}))
        self.assertTrue(relevant(query,{'url':'https://example.org/fon','title':'Fon krizi ve tasfiye','text':'Portföy şirketleri ve fon tasfiyeleri hakkında güncel haber.'}))
    def test_named_artificial_analysis_source_is_the_official_site(self):
        query="Artificial Analysis sitesinde güncel yapay zekâ model sıralamasını araştır."
        self.assertIn('site:artificialanalysis.ai',search_query(query))
        self.assertFalse(relevant(query,{'url':'https://ranking.example.org/ai','title':'Artificial Analysis model ranking','text':'Third party copy.'}))
        self.assertTrue(relevant(query,{'url':'https://artificialanalysis.ai/leaderboards/models','title':'LLM leaderboard','text':'Artificial Analysis Intelligence Index'}))

    def test_generic_relevance_ranks_new_topics_without_domain_or_question_rules(self):
        cases=(
            ('petrol niye pahalandı',
             {'title':'Petrol fiyatları son haftada yükseldi','snippet':'Ham petrol arzı ve OPEC kararları etkili oldu.'},
             {'title':'Sürücü belgesi yenileme tarihi uzatıldı','snippet':'Petrol istasyonlarında işlem yoğunluğu.'}),
            ('amd mi intel mi',
             {'title':'AMD ve Intel masaüstü işlemcileri karşılaştırması','snippet':'İşlemci performansı ve güç tüketimi.'},
             {'title':'Intel fabrikalarında yeni iş ilanları','snippet':'AMD hisseleri piyasada işlem gördü.'}),
            ('ssd neden yavaşlar',
             {'title':'SSD yavaşlamasının yaygın nedenleri','snippet':'Doluluk, sıcaklık ve bağlantı sorunları.'},
             {'title':'Yavaş internet bağlantısı nasıl düzeltilir','snippet':'SSD indirme hızını etkileyebilir.'}),
        )
        for query,relevant_hit,weak_hit in cases:
            with self.subTest(query=query):
                self.assertGreater(relevance_score(query,relevant_hit),relevance_score(query,weak_hit))
    def test_ascii_no_web_and_local_commands_remain_local(self):
        for query in ('internete cikmadan python hakkinda anlat','sistemi guncelle','selam nasılsın?'):
            self.assertIsNone(network_intent(query),query)

    def test_undated_official_live_ranking_is_read_directly_not_taken_from_old_index(self):
        from yaver_linux.network.web import research
        query='Artificial Analysis model sıralamasını araştır'
        url='https://artificialanalysis.ai/leaderboards/models'
        hit={'url':url,'title':'Old indexed leaderboard','text':'Old model leads','snippet':'old','from_llm_context':True,'published':''}
        reader=Mock(return_value={'url':url,'title':'LLM Leaderboard','text':'Artificial Analysis Intelligence Index: NewModel leads with 65 points.',
                                  'published':'','retrieved':'2026-11-10T00:10:00+03:00','snippet_only':False,'untrusted':True})
        result=research(query,'',api=lambda *_:[hit],reader=reader)
        reader.assert_called_once_with(url)
        self.assertEqual(len(result['evidence']),1)
        self.assertIn('NewModel',result['evidence'][0]['text'])
        self.assertIn('doğrudan',result['sources'][0]['verification'])
        reader.side_effect=ValueError('robots.txt bu erişime izin vermiyor.')
        blocked=research(query,'',api=lambda *_:[hit],reader=reader)
        self.assertFalse(blocked['evidence'])
        self.assertIn('doğrulanamadı',blocked['text'])

    def test_missing_key_never_contacts_api_and_errors_do_not_echo_secrets(self):
        from yaver_linux.network.brave import BraveSearch
        store=Mock();store.get.return_value=None;connection=Mock()
        with self.assertRaisesRegex(ValueError,'anahtarı eklenmedi'):
            BraveSearch(store,connection).llm_context('Linux kernel')
        connection.assert_not_called()

    def test_source_request_is_explicit_and_survives_ascii_typing(self):
        from yaver_linux.intents import requested_sources
        for q in ('resmî kaynağını göster','kaynaklarıyla anlat','resmi linki de ver','kaynaklarini yaz','resmi siteden bakarmisin'):
            self.assertTrue(requested_sources(q),q)
        self.assertFalse(requested_sources('Python güncel sürümü nedir?'))
