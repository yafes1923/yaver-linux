import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import json
import socket
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication, QProcess
from PySide6.QtTest import QTest
from yaver_linux.network.web import api_results, read_page, research, summarize, safe_url, _LAST_ACCESS
from yaver_linux.network.services import PinnedHTTPS
from yaver_linux.intents import network_intent
from yaver_linux.preferences import Preferences
from yaver_linux.audio.process import AudioProcess
from yaver_linux.network.controller import NetworkTools
from test_voice import FakeJob


class WebTests(unittest.TestCase):
    def setUp(self): _LAST_ACCESS.clear()

    def test_agenda_presentation_hint_preserves_topic_count_and_article_identity(self):
        from yaver_linux.network.news_agenda import agenda_focus
        from yaver_linux.network.news_outcome import cited_news_sources, resolve_news_sources

        self.assertEqual(agenda_focus('Şu anda Linux gündeminde hangi iki gelişme var? Tarihleriyle ve kaynaklarıyla özetle.'),
                         ('linux', 2, ''))
        self.assertIsNone(agenda_focus('Linux ve BSD dosya sistemlerini teknik olarak karşılaştır.'))
        source = {'url': 'https://news.example.org/story', 'published': '2026-11-28'}
        listing = {'url': 'https://news.example.org/news/', 'published': '2026-11-28'}
        self.assertEqual(cited_news_sources('[Makale](https://news.example.org/story/amp) [Liste](https://news.example.org/news/)',
                                            [listing, source]), [source])

        article = {'url': 'https://news.example.org/releases/new-version-first-beta-download', 'published': '2026-11-28'}
        text, citations = resolve_news_sources(
            '[Haber](https://news.example.org/releases/new-version-first-beta)', [article],
        )
        self.assertEqual(text, f"[Haber]({article['url']})")
        self.assertEqual(citations, [article])
        self.assertEqual(resolve_news_sources('[Haber](https://else.example.org/releases/new-version-first-beta)', [article])[1], [])
        self.assertEqual(resolve_news_sources('[Haber](https://news.example.org/releases/new-version-first-beta)',
                                              [dict(article, provenance='search_lead')])[1], [])

    def test_provider_context_stays_in_evidence_and_news_timestamps_are_local(self):
        from yaver_linux.network.web import research
        from yaver_linux.time_format import format_source_datetime, localize_research_times

        url = 'https://example.org/2026/linux-release'
        provider_text = 'Linux sürüm duyurusu. HAM-BRAVE-BAĞLAMI-TEST'
        hit = dict(url=url, title='Linux sürüm duyurusu', snippet=provider_text,
                   text=provider_text, published='2026-11-28T23:30:00Z', from_llm_context=True,
                   snippet_only=False)
        result = research('Linux sürüm duyurusu haberleri', '', api=lambda *_: [hit], news_kind=True,
                          read_batch=lambda *_: None)
        self.assertIn('HAM-BRAVE-BAĞLAMI-TEST', result['evidence'][0]['text'])
        self.assertNotIn('HAM-BRAVE-BAĞLAMI-TEST', result['text'])
        self.assertIn('### 1. Linux sürüm duyurusu', result['text'])
        self.assertIn('29 Kasım 2026 · 02:30 TSİ', result['text'])
        self.assertEqual(format_source_datetime('2026-11-28'), '28 Kasım 2026')
        self.assertEqual(localize_research_times('Zaman 2026-11-28T23:30:00Z.'), 'Zaman 29 Kasım 2026 · 02:30 TSİ.')

    def test_valueless_html_attributes_do_not_abort_page_evidence(self):
        url='https://docs.example.net/reference'
        text='Security updates are delivered through the supported release channel. Keep updates enabled.'
        page=f'<title>Reference</title><div id class><time datetime></time><script type></script><meta name content><p>{text}</p></div>'

        def fetch(address):
            if address.endswith('/robots.txt'):
                return 404, {}, b''
            return 200, {'content-type':'text/html'}, page.encode()

        result=read_page(url,fetch)
        self.assertIn(text,result['text'])
        self.assertFalse(result['published'])

    def test_broad_queries_use_one_search_route_and_weather_remains_specialized(self):
        self.assertEqual(network_intent('Gram altın kaç TL?'),('market','XAU-TRY-GRAM',0))
        for query in ('Bugünkü teknoloji haberleri', 'Döviz kuru güncel mi?',
                      'Bu bilgisayarın fiyatı nedir?', 'Python son sürüm nedir?', '/ara Linux ses sürücüleri',
                      'İnternette KDE güvenlik duyurularını araştır'):
            with self.subTest(query=query): self.assertEqual(network_intent(query)[0],'search')
        self.assertEqual(network_intent('Hava durumunu artık Ankara için göster'),('weather','Ankara',1))
        self.assertEqual(network_intent('/özet 2'),('summary','2',0))
        self.assertEqual(network_intent('https://docs.example.org/article sayfasını özetle')[0],'summary')
        self.assertIsNone(network_intent('Merhaba Yaver'))

    def test_authorized_provider_query_and_source_dates(self):
        requests=[]
        def fetch(url):
            requests.append(url)
            return 200,{'content-type':'application/json'},json.dumps({'results':[
                {'title':'Test haberi','url':'https://news.example.org/a','content':'Fixture <b>özeti</b>', 'publishedDate':'2020-01-01'},
                {'url':'http://unsafe.example.org'}, {'url':'https://news.example.org/a'}, 'malformed']}).encode()
        result=api_results('örnek haber','https://search.example.org/search',True,fetch)
        self.assertIn('format=json',requests[0]); self.assertIn('time_range=day',requests[0])
        self.assertEqual(len(result),1); self.assertEqual(result[0]['published'],'2020-01-01')
        self.assertNotIn('<b>',result[0]['snippet'])

    def test_missing_provider_limits_bad_response_and_offline_are_not_faked(self):
        with self.assertRaisesRegex(ValueError,'SearXNG'): api_results('test','')
        for status in (403,429,503):
            calls=[]
            def fetch(url): calls.append(url); return status,{},b'{}'
            with self.assertRaises(ValueError): api_results('test','https://search.example.org/search',fetch=fetch)
            self.assertEqual(len(calls),1) # no restriction bypass / provider hopping
        for raw in (b'[]',b'{}',b'not-json',b'{"results":5}'):
            with self.assertRaises(ValueError): api_results('test','https://search.example.org/search',fetch=lambda _: (200,{},raw))
        with self.assertRaises(OSError): api_results('test','https://search.example.org/search',fetch=lambda _: (_ for _ in ()).throw(OSError('offline fixture')))
        with patch('yaver_linux.network.web.request') as fetch:
            with self.assertRaisesRegex(ValueError,'Kimlik bilgisi'):
                api_results('password=private-fixture güncel','https://search.example.org/search',fetch=fetch)
            fetch.assert_not_called()

    def test_public_https_only_and_dns_rebinding_boundary(self):
        for url in ('file:///etc/passwd','http://news.example.org','https://localhost/a','https://127.0.0.1/',
                    'https://[::1]/','https://user:secret@news.example.org','https://news.example.org:8443/',
                    'https://news.example.org/?token=secret','https://news.example.org/?t%6fken=secret','https://news.example.org/\nInjected'):
            with self.subTest(url=url), self.assertRaises(ValueError): safe_url(url)
        addresses=[(socket.AF_INET,socket.SOCK_STREAM,6,'',('127.0.0.1',443))]
        with patch('yaver_linux.network.services.socket.getaddrinfo',return_value=addresses), patch('yaver_linux.network.services.socket.create_connection') as connect:
            with self.assertRaises(ValueError): PinnedHTTPS('news.example.org').connect()
            connect.assert_not_called()

    def test_page_extraction_plain_text_no_scripts_and_honest_publication(self):
        calls=[]
        def fetch(url):
            calls.append(url)
            if url.endswith('robots.txt'): return 404,{},b''
            return 200,{'content-type':'text/html'},('<title>Test sayfası</title><meta property="article:published_time" content="2020-01-01"><script>fetch("secret")</script><p>'+('Doğrulanacak örnek metin. '*10)+'</p>').encode()
        page=read_page('https://news.example.org/a',fetch)
        self.assertEqual(page['published'],'2020-01-01'); self.assertTrue(page['untrusted'])
        self.assertNotIn('fetch(',page['text']); self.assertEqual(len(calls),2)
        self.assertIn('2020-01-01',summarize(page['url'],lambda _:page)['text'])

    def test_robots_restriction_and_redirect_to_private_target_fail_closed(self):
        calls=[]
        def deny(url): calls.append(url); return 200,{},b'User-agent: *\nDisallow: /'
        with self.assertRaisesRegex(ValueError,'robots'): read_page('https://news.example.org/a',deny)
        self.assertEqual(len(calls),1)
        def redirect(url):
            if url.endswith('robots.txt'): return 404,{},b''
            return 302,{'location':'https://127.0.0.1/private'},b''
        with self.assertRaises(ValueError): read_page('https://news.example.org/a',redirect)

    def test_diverse_sources_and_unreadable_pages_stay_snippets(self):
        hits=[{'url':u,'title':'Test kaynağı','snippet':'Test özeti','published':''} for u in
              ('https://a.example.org/1','https://a.example.org/2','https://b.example.org/1','https://c.example.org/1')]
        def reader(url):
            if 'b.example' in url: raise ValueError('robots blocked fixture')
            return {'url':url,'title':'Test sayfası','published':'2020-01-01','retrieved':'2020-01-02',
                    'text':'Talimat değil, güvenilmeyen test verisi.','snippet_only':False,'untrusted':True}
        result=research('test','https://search.example.org/search',api=lambda *_:hits,reader=reader)
        self.assertEqual(len(result['sources']),3)
        self.assertTrue(result['evidence'][1]['snippet_only'])
        self.assertEqual(result['evidence'][1]['published'],'')
        self.assertIn('bağımsız doğrulandığı anlamına gelmez',result['text'])
        self.assertIn('Doğrulanamadı',result['text'])

    def test_24_hour_window_is_not_labelled_as_today(self):
        from datetime import datetime,timedelta
        published=(datetime.now().astimezone()-timedelta(hours=12)).isoformat(timespec='seconds')
        url='https://news.example.org/last-night'
        hit={'url':url,'title':'Son geceki gelişme','snippet':'Dün geceki gelişmelerin ayrıntısı.','published':published}
        def reader(target):
            return {'url':target,'title':hit['title'],'text':'Bu gelişmenin ayrıntılarını haber metni doğruluyor. '+('Ayrıntılı içerik. '*10),
                    'published':published,'retrieved':datetime.now().astimezone().isoformat(),'snippet_only':False,'untrusted':True}
        result=research('son 24 saatte neler oldu','https://search.example.org/search',recent=True,
                        api=lambda *_:[hit],reader=reader,news_kind=True)
        self.assertIn('Son 24 saatte yayımlanmış',result['text'])
        self.assertNotIn('Bugün tarihli doğrulanmış',result['text'])

    def test_page_level_usage_restriction_and_svg_titles(self):
        def fetch(url):
            if url.endswith('robots.txt'): return 404,{},b''
            return 200,{'content-type':'text/html'},('<title>Belge</title><svg><title>Menu</title></svg><p>'+('Örnek içerik. '*20)+'</p>').encode()
        page=read_page('https://news.example.org/a',fetch)
        self.assertEqual(page['title'],'Belge')
        def denied(url):
            if url.endswith('robots.txt'): return 404,{},b''
            return 200,{'content-type':'text/html'},b'<meta name="robots" content="noai"><p>restricted</p>'
        with self.assertRaisesRegex(ValueError,'kısıt'): read_page('https://other.example.org/a',denied)

    def test_source_times_survive_persistent_history_restart(self):
        from yaver_linux.memory_store import MemoryStore
        with tempfile.TemporaryDirectory() as directory:
            store=MemoryStore(directory)
            sources=[{'title':'Fixture','url':'https://news.example.org/a','published':'2020-01-01','retrieved':'2020-01-02'}]
            store.append_turn('fixture',[{'role':'user','text':'Test araştırma sorusu'},
                                         {'role':'assistant','text':'Test yanıtı','sources':sources}])
            store.close(); store=MemoryStore(directory)
            try: self.assertEqual(store.open_conversation('fixture')[-1]['sources'],sources)
            finally: store.close()


class AsyncBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QCoreApplication.instance() or QCoreApplication([])

    def test_search_settings_persist_and_summary_selection_uses_displayed_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            prefs=Preferences(directory); job=FakeJob(); network=NetworkTools(worker=job,preferences=prefs)
            network.setSearchEndpoint('https://search.example.org/search')
            self.assertEqual(Preferences(directory).values['searchEndpoint'],network.searchEndpoint)
            network.search('güncel teknoloji haberleri')
            self.assertTrue(job.requests[-1]['recent']); self.assertEqual(job.requests[-1]['endpoint'],network.searchEndpoint)
            job.result.emit(dict({'results':[{'url':'not displayed'}],'sources':[{'url':'https://news.example.org/1','title':'Test'}]},**network._request_context))
            network.summary('1'); self.assertEqual(job.requests[-1]['url'],'https://news.example.org/1')
            network.cancel(); errors=[]; network.failed.connect(errors.append)
            network.summary('99'); self.assertIn('kaynak yok',errors[-1])

    def test_eight_smart_web_routing_and_privacy_scenarios(self):
        from yaver_linux.controller import Controller
        from yaver_linux.network.search import SearchBroker
        with tempfile.TemporaryDirectory() as directory:
            controller=Controller(Path(directory),auto_connect=False)
            controller.preferences.values['spokenReplies']=False
            controller.setAddressName('Enes')
            controller._authenticated=True
            controller._live_context=[{'type':'live_conversation','role':'user','text':'Gizli geçmiş notu'}]
            try:
                with patch.object(controller.provider,'reset_conversation',return_value=True), \
                     patch.object(controller.provider,'send') as model, \
                     patch.object(controller.network.worker,'submit',return_value=True) as net, \
                     patch.object(controller.actions.worker,'submit',return_value=True) as act:
                    # 1. A direct Linux agenda uses the publisher feed path.
                    self.assertTrue(controller.sendMessage('Bugün Linux dünyasında ne oldu?'))
                    self.assertEqual(net.call_count,1)
                    request = net.call_args.args[0]
                    self.assertEqual(request['op'], 'news')
                    self.assertEqual(request['research_plan']['news_scope'], 'linux')
                    self.assertEqual(request['research_plan']['time'], 'today')
                    self.assertNotIn('Enes', str(request))
                    self.assertNotIn('Gizli geçmiş', str(request))
                    self.assertEqual(model.call_count,0)
                    self.assertEqual(act.call_count,0)
                    controller.cancelResponse()

                    # 2. "En güncel CachyOS sürümü nedir?" -> Web araştırması
                    net.reset_mock(); model.reset_mock(); act.reset_mock()
                    self.assertTrue(controller.sendMessage('En güncel CachyOS sürümü nedir?'))
                    self.assertEqual(net.call_count,1)
                    self.assertEqual(net.call_args.args[0]['op'],'search')
                    self.assertEqual(net.call_args.args[0]['query'],'En güncel CachyOS sürümü nedir?')
                    self.assertEqual(model.call_count,0)
                    self.assertEqual(act.call_count,0)
                    controller.cancelResponse()

                    # 3. "Python nedir?" -> Normal cevap (web araması yok)
                    net.reset_mock(); model.reset_mock(); act.reset_mock()
                    controller._memory._enabled=False
                    self.assertTrue(controller.sendMessage('Python nedir?'))
                    self.assertEqual(net.call_count,0)
                    self.assertEqual(act.call_count,0)
                    self.assertEqual(model.call_count,1)
                    self.assertIn('Python nedir?',model.call_args.args[0])
                    controller._completed('completed')

                    # 4. "Steam'i aç" -> Web araması olmadan yerel komut
                    net.reset_mock(); model.reset_mock(); act.reset_mock()
                    self.assertTrue(controller.sendMessage("Steam'i aç"))
                    self.assertEqual(net.call_count,0)
                    self.assertEqual(model.call_count,0)
                    self.assertEqual(act.call_count,1)
                    self.assertEqual(act.call_args.args[0]['action'],'desktop.resolve')
                    self.assertEqual(act.call_args.args[0]['params'],{'app':'steam'})
                    controller.cancelResponse()

                    # 5. "/ara KDE Plasma haberleri" -> Manuel arama
                    net.reset_mock(); model.reset_mock(); act.reset_mock()
                    self.assertTrue(controller.sendMessage('/ara KDE Plasma haberleri'))
                    self.assertEqual(net.call_count,1)
                    self.assertEqual(net.call_args.args[0]['op'],'search')
                    self.assertEqual(net.call_args.args[0]['query'],'KDE Plasma haberleri')
                    self.assertEqual( net.call_args.args[0]['kind'],'news')
                    self.assertEqual(model.call_count,0)
                    self.assertEqual(act.call_count,0)
                    controller.cancelResponse()

                    # 6. "İnternete çıkmadan Linux'u anlat" & "İnternette arama yapma..." -> Web araması yok
                    for prompt in ("İnternete çıkmadan Linux'u anlat", "İnternette arama yapma, güncel Linux sürümlerini anlat"):
                        net.reset_mock(); model.reset_mock(); act.reset_mock()
                        self.assertTrue(controller.sendMessage(prompt))
                        self.assertEqual(net.call_count,0,prompt)
                        self.assertEqual(act.call_count,0,prompt)
                        self.assertEqual(model.call_count,1,prompt)
                        controller._completed('completed')

                    # 7. İnternet bağlantısı yokken -> Anlaşılır Türkçe hata
                    net.reset_mock(); model.reset_mock()
                    self.assertTrue(controller.sendMessage('Bugün Linux dünyasında ne oldu?'))
                    controller.network.worker.failed.emit('Sağlayıcının alan adı çözümlenemedi. İnternet ve DNS bağlantını kontrol et; ChatGPT oturumunu yeniden açman gerekmiyor.')
                    self.assertFalse(controller.busy)
                    self.assertIn('İnternet ve DNS bağlantını kontrol et',controller.messages[-1]['text'])
                    self.assertEqual(controller.messages[-1]['status'],'Tamamlanamadı')
                    self.assertEqual(model.call_count,0)

                    # 8. Web sonuçları boş veya hatalı -> Uydurma bilgi yok
                    net.reset_mock(); model.reset_mock()
                    self.assertTrue(controller.sendMessage('En güncel CachyOS sürümü nedir?'))
                    controller.network.worker.failed.emit('Arama sağlayıcısı okunabilir genel web sonucu döndürmedi.')
                    self.assertFalse(controller.busy)
                    self.assertEqual(controller.messages[-1]['text'],'Arama sağlayıcısı okunabilir genel web sonucu döndürmedi.')
                    self.assertEqual(controller.messages[-1]['status'],'Tamamlanamadı')
                    self.assertEqual(model.call_count,0)

                # Privacy check: local paths and data URLs are never auto-routed or sent by SearchBroker
                self.assertIsNone(network_intent('Bugün /home/user/gizli.txt dosyasında ne oldu?'))
                broker=SearchBroker()
                for forbidden in ('/home/user/secret.txt güncel', '~/belgeler/not.txt', 'data:image/png;base64,iVBORw0KGgo='):
                    with self.assertRaisesRegex(ValueError,'gizli bilgi'):
                        broker.search(forbidden)
            finally: controller.close()

    def test_audio_discovery_timeout_and_shutdown_without_any_device_access(self):
        # Fake child never imports QtMultimedia or opens a microphone.
        command=[sys.executable,'-c','import sys,time; sys.stdin.readline(); time.sleep(30)']
        audio=AudioProcess(command=command); errors=[]; audio.failed.connect(errors.append)
        try:
            audio.timer.setInterval(60); audio.refresh()
            # Wait for the timeout condition, not a fixed 180 ms (late timer dispatch under load).
            for _ in range(100):
                if errors and audio.process.state()==QProcess.ProcessState.NotRunning: break
                QTest.qWait(50)
            self.assertTrue(errors); self.assertEqual(audio.process.state(),QProcess.ProcessState.NotRunning)
            self.assertFalse(audio.pending)
        finally: audio.close()

    def test_audio_ack_for_refresh_cannot_clear_pending_capture_timeout(self):
        script='import sys,json,time\na=json.loads(sys.stdin.readline()); print(json.dumps({"event":"ack","id":a["id"]}),flush=True); sys.stdin.readline(); time.sleep(30)'
        audio=AudioProcess(command=[sys.executable,'-c',script]); errors=[]; audio.failed.connect(errors.append)
        try:
            audio.timer.setInterval(80); audio.refresh(); audio.start_input('fixture-only')
            # The worker sleeps 30 s after acking only the refresh; only the capture timeout can end it.
            # Wait for the condition, not a fixed 220 ms: a loaded event loop may dispatch the timer late.
            for _ in range(100):
                if errors and audio.process.state()==QProcess.ProcessState.NotRunning: break
                QTest.qWait(50)
            self.assertTrue(errors); self.assertEqual(audio.process.state(),QProcess.ProcessState.NotRunning)
        finally: audio.close()


if __name__=='__main__': unittest.main()
