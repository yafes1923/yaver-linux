"""Unit tests for ready-agenda store, importance ranker, clean headlines, AA 2026 coding, weather, X trends, and language gate."""
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest

from yaver_linux.intents import network_intent as detect
from yaver_linux.network.artificial_analysis import (
    _parse_embedded_models,
    classify_ai_benchmark_query,
    direct_ai_benchmark_answer,
)
from yaver_linux.network.news_agenda import TZ
from yaver_linux.network.ready_agenda import (
    build_and_store_ready_agendas,
    clean_headline,
    clean_summary,
    score_event,
    serve_ready_agenda,
)
from yaver_linux.network.research_cache import ResearchCache, cached_forecast, weather_key
from yaver_linux.network import research_policy as policy
from yaver_linux.network.services import WEATHER_CODES, forecast, format_short_location
from yaver_linux.network.x_trends import enrich_trends_with_news, format_x_trends_answer
from yaver_linux.presentation import article_sources, headline_and_body


class TestReadyAgendaAndFixes(unittest.TestCase):
    def test_importance_scorer_weights_and_wire_dedup(self):
        now = datetime(2026, 11, 24, 21, 0, tzinfo=TZ)
        # Two copies citing AA wire must NOT count as 2 independent sources
        wire1 = {
            'url': 'https://www.ntv.com.tr/ekonomi/tcmb-faiz-karari',
            'title': 'Merkez Bankası politika faizini sabit tuttu',
            'text': 'Anadolu Ajansı (AA) haberine göre TCMB politika faizini sabit bıraktı ve enflasyon görünümünü paylaştı.',
            'published': (now - timedelta(hours=1)).isoformat(),
            'publisher_id': 'ntv',
            'publisher_name': 'NTV',
            'agency_origin': 'aa',
        }
        wire2 = {
            'url': 'https://www.sabah.com.tr/ekonomi/tcmb-faiz',
            'title': 'TCMB faiz kararını açıkladı',
            'text': '(AA) Merkez Bankası faiz kararını duyurdu.',
            'published': (now - timedelta(hours=1)).isoformat(),
            'publisher_id': 'sabah',
            'publisher_name': 'Sabah',
            'agency_origin': 'aa',
        }
        sc_wire = score_event([wire1, wire2], 'economy', now)
        self.assertEqual(sc_wire['independent_sources'], 1)
        self.assertGreater(sc_wire['total'], 55.0)

        # Two truly independent publishers get corroboration bonus (16/20)
        indep2 = {
            'url': 'https://www.bloomberght.com/tcmb-karar-123',
            'title': 'TCMB faiz kararı piyasalarda yankı buldu',
            'text': 'Bloomberg HT analizine göre Merkez Bankası metninde sıkı duruş korundu.',
            'published': (now - timedelta(hours=1)).isoformat(),
            'publisher_id': 'bloomberg',
            'publisher_name': 'Bloomberg HT',
            'agency_origin': '',
        }
        sc_indep = score_event([wire1, indep2], 'economy', now)
        self.assertEqual(sc_indep['independent_sources'], 2)
        self.assertGreater(sc_indep['corroboration'], sc_wire['corroboration'])

        # Tabloid/horoscope noise gets rejected
        noise = {
            'url': 'https://www.sabah.com.tr/magazin/burc-yorumlari',
            'title': 'Günlük burç yorumları: Bugün sizi neler bekliyor?',
            'text': 'Astroloji ve günlük burç yorumları yayınlandı.',
            'published': now.isoformat(),
            'publisher_id': 'sabah',
            'publisher_name': 'Sabah',
        }
        self.assertLess(score_event([noise], 'turkey', now)['total'], 0)

    def test_clean_headline_no_ellipsis_no_source_spam(self):
        h = clean_headline("SON DAKİKA: Euronews'e göre Ermenistan'da TRIPP projesi başlıyor... | Euronews")
        self.assertNotIn('...', h)
        self.assertNotIn('…', h)
        self.assertNotIn('Euronews', h)
        self.assertNotIn('SON DAKİKA', h)

        h2, b2 = headline_and_body(
            "Euronews'e göre Ermenistan Başbakanı Nikol Paşinyan, ABD destekli TRIPP bölgesel transit projesinin uygulama aşamasının başladığını duyurdu; haber bunu inşaat aşamasına geçiş olarak aktardı."
        )
        self.assertNotIn('…', h2)
        self.assertNotIn('...', h2)
        self.assertFalse(h2.startswith('Euronews'))
        self.assertTrue(len(b2) > 20)

    def test_ready_agenda_zero_model_window_isolation_and_followup(self):
        now = datetime(2026, 11, 24, 21, 0, tzinfo=TZ)
        with tempfile.TemporaryDirectory() as td:
            cache = ResearchCache(Path(td) / 'cache.sqlite3')
            topics = [
                ('Merkez Bankası politika faizini sabit tuttu', 'TCMB Para Politikası Kurulu enflasyon görünümünü koruyarak faiz kararını duyurdu. Piyasalarda dengeli tepki gözlendi.'),
                ('Borsa İstanbul BIST 100 endeksi günü yükselişle tamamladı', 'Bankacılık ve sanayi hisselerindeki alımlar işlem hacmini artırdı. Yabancı yatırımcı girişi hızlandı.'),
                ('Otomotiv ihracatı yılın on birinci ayında rekor kırdı', 'Avrupa pazarındaki talep artışı üretim rakamlarını yukarı taşıdı. Sektör temsilcileri yılı güçlü kapatmayı bekliyor.'),
                ('Hazine ve Maliye Bakanlığı yeni vergi düzenlemesini açıkladı', 'Kayıt dışı ekonomiyle mücadele kapsamında dijital denetim genişletiliyor. Yeni bütçe hedefleri Meclis gündeminde.'),
                ('Konut kredisi ve mevduat faizlerinde yeni dönem başladı', 'Bankacılık sektöründe kredi büyüme sınırları güncellendi. Tüketici finansman maliyetleri yakından izleniyor.'),
                ('Enerji ve petrol fiyatları küresel piyasalarda geriledi', 'Arz beklentilerindeki rahatlama akaryakıt ve enerji maliyetlerine yansıdı. Cari açık baskısı hafifledi.'),
                ('Turizm gelirleri ve ziyaretçi sayısı yeni zirveye ulaştı', 'Kültür ve Turizm Bakanlığı verilerine göre döviz girdisi arttı. Kış sezonu rezervasyonları yükseliyor.'),
                ('Sanayi üretimi ve istihdam verileri açıklandı', 'TÜİK tarafından paylaşılan verilere göre imalat sanayiinde toparlanma sürüyor. İşsizlik oranında gerileme kaydedildi.'),
            ]
            rows = [
                {
                    'url': f'https://www.aa.com.tr/tr/ekonomi/haber-{i}',
                    'title': ttl,
                    'text': txt,
                    'published': (now - timedelta(hours=i + 1)).isoformat(),
                    'retrieved': now.isoformat(),
                    'publisher_id': 'aa-ekonomi' if i % 2 == 0 else 'dunya',
                    'publisher_name': 'Anadolu Ajansı (Ekonomi)' if i % 2 == 0 else 'Dünya',
                }
                for i, (ttl, txt) in enumerate(topics)
            ]
            # Add an older 4-day-old article that should appear in 'week' but NOT in 'today'
            rows.append({
                'url': 'https://www.dunya.com/ekonomi/haftalik-rapor',
                'title': 'Dört gün önce yayımlanan ihracat ve büyüme raporu',
                'text': 'Türkiye ihracat verileri geçen hafta açıklandı ve sanayi üretimi değerlendirildi.',
                'published': (now - timedelta(days=4)).isoformat(),
                'retrieved': now.isoformat(),
                'publisher_id': 'dunya',
                'publisher_name': 'Dünya',
            })
            stats = build_and_store_ready_agendas(cache, {'economy': rows}, now)
            self.assertGreaterEqual(stats['economy:today'], 6)

            res1 = serve_ready_agenda(cache, {'news_scope': 'economy', 'time': 'today'}, {}, now=now)
            self.assertIsNotNone(res1)
            self.assertEqual(len(res1['items']), 6)
            self.assertNotIn('Dört gün önce', res1['text'])
            # Ordinal source lookup works directly on rendered ready agenda!
            msg = {'text': res1['text'], 'sources': res1['sources'], 'researchVerified': True}
            src2 = article_sources(msg, 2)
            self.assertTrue(len(src2) >= 1)

            # Follow-up "başka ne olmuş" returns unseen items without repetition
            seen_urls = [it['id'] for it in res1['items']]
            res2 = serve_ready_agenda(
                cache,
                {'news_scope': 'economy', 'time': 'today', '_agenda_continuation': True, '_agenda_previous_urls': seen_urls},
                {},
                now=now,
            )
            self.assertIsNotNone(res2)
            new_urls = {it['id'] for it in res2['items']}
            self.assertTrue(new_urls)
            self.assertFalse(new_urls & set(seen_urls))

    def test_x_trends_verified_matching_and_honest_unverified(self):
        raw = {
            'status': 'ok',
            'retrieved': '2026-11-24T21:00:00+03:00',
            'trends': [
                {'rank': 1, 'topic': 'Hikmet Çetin', 'volume': '18K'},
                {'rank': 2, 'topic': '#RastgeleEtiket999', 'volume': '5K'},
            ],
        }
        news = [{
            'headline': 'Eski TBMM Başkanı Hikmet Çetin hayatını kaybetti',
            'body': 'Eski TBMM Başkanı ve CHP Genel Başkanı Hikmet Çetin 89 yaşında İstanbul’da yaşamını yitirdi.',
            'publisher': 'BBC Türkçe',
            'published': '2026-11-24T17:20:00+03:00',
            'sources': [{'url': 'https://www.bbc.com/turkce/articles/1'}],
        }]
        enriched = enrich_trends_with_news(raw, news)
        self.assertTrue(enriched['trends'][0]['verified'])
        self.assertIn('Hikmet Çetin', enriched['trends'][0]['reason'])
        self.assertFalse(enriched['trends'][1]['verified'])
        text = format_x_trends_answer(enriched)
        self.assertIn('BBC Türkçe', text)
        self.assertIn('doğrulanamadı', text)

    def test_artificial_analysis_modern_coding_and_no_jargon(self):
        sample_html = (
            '{"id":"1","release":{"slug":"claude-fable-5-2","name":"Claude Fable 5.2"},'
            '"name":"Claude Fable 5.2 (Max, Default Fallback)","shortName":"Claude Fable 5.2 (max)",'
            '"deprecated":false,"modelCreatorName":"Anthropic","contextWindowTokens":1000000,'
            '"intelligenceIndex":64.6,"price1mInputTokens":8,"price1mOutputTokens":40,'
            '"outputSpeed":108.6,"timeToFirstToken":3.1,'
            '"scores":{"frontiercode-2-0":0.491,"terminalbench-4-0":0.616}}'
            '{"id":"2","release":{"slug":"claude-fable-5-2","name":"Claude Fable 5.2"},'
            '"name":"Claude Fable 5.2 (High, Default Fallback)","shortName":"Claude Fable 5.2 (high)",'
            '"deprecated":false,"modelCreatorName":"Anthropic","contextWindowTokens":1000000,'
            '"intelligenceIndex":61.8,"price1mInputTokens":8,"price1mOutputTokens":40,'
            '"outputSpeed":112.0,"timeToFirstToken":2.8,'
            '"scores":{"frontiercode-2-0":0.488,"terminalbench-4-0":0.596}}'
            '{"id":"3","release":{"slug":"gemini-4-carbon","name":"Gemini 4 Carbon"},'
            '"name":"Gemini 4 Carbon (High)","shortName":"Gemini 4 Carbon",'
            '"deprecated":false,"modelCreatorName":"Google","contextWindowTokens":1000000,'
            '"intelligenceIndex":60.0,"price1mInputTokens":2,"price1mOutputTokens":12,'
            '"outputSpeed":145.0,"timeToFirstToken":1.5,'
            '"scores":{"frontiercode-2-0":0.406,"terminalbench-4-0":0.652}}'
            '{"id":"4","release":{"slug":"gpt-5-3-codex","name":"GPT-5.3 Codex"},'
            '"name":"GPT-5.3 Codex","shortName":"GPT-5.3 Codex",'
            '"deprecated":false,"modelCreatorName":"OpenAI","contextWindowTokens":200000,'
            '"intelligenceIndex":45.0,"price1mInputTokens":2,"price1mOutputTokens":10,'
            '"scores":{"terminalbench-hard":0.53,"livecodebench":0.82}}'
        )
        parsed = _parse_embedded_models(sample_html)
        snap = {
            'models': list({v['model']: v for v in parsed.values()}.values()),
            'coding_agents': [{'agent': 'Claude Code', 'model': 'Claude Fable 5.2', 'display_accuracy': '79.0%', 'date': '2026-11-10'}],
            'retrieved': '2026-11-24T21:00:00+03:00',
        }
        ans = direct_ai_benchmark_answer('şu an kodlamada en iyi yapay zeka hangisi', snap)
        self.assertIsNotNone(ans)
        self.assertIn('Claude Fable 5.2', ans['text'])
        self.assertIn('Gemini 4 Carbon', ans['text'])
        self.assertNotIn('GPT-5.3 Codex', ans['text'])  # Legacy model must not hijack modern coding leaders!
        self.assertNotIn('Default Fallback', ans['text'])
        self.assertNotIn('null', ans['text'].lower())
        self.assertIn('Değerlendirme ve öneri', ans['text'])
        # Deduplicated release: Claude Fable 5.2 appears once in model table, not twice
        self.assertEqual(ans['text'].count('| **Claude Fable 5.2'), 1)

        # Pairwise comparison without the word "kodlama" also routes cleanly!
        intent = classify_ai_benchmark_query('gemini mi claude mu')
        self.assertIsNotNone(intent)
        self.assertEqual(intent['kind'], 'coding_models_compare')

    def test_weather_codes_short_location_tomorrow_and_cache(self):
        self.assertEqual(WEATHER_CODES[66], 'Hafif donan yağmur')
        self.assertEqual(WEATHER_CODES[85], 'Hafif kar sağanağı')
        self.assertEqual(format_short_location('Palandöken, Erzurum, Türkiye Cumhuriyeti'), 'Palandöken, Erzurum')
        self.assertEqual(format_short_location('İstanbul, İstanbul, Türkiye Cumhuriyeti'), 'İstanbul')

        # Intent routes "yarın hava nasıl" to 2 days
        self.assertEqual(detect('yarın hava nasıl'), ('weather', '', 2))
        self.assertEqual(detect('hava nasıl'), ('weather', '', 1))

        today_s = datetime.now().date().isoformat()
        tomorrow_s = (datetime.now().date() + timedelta(days=1)).isoformat()

        def fake_fetch(_host, _path, _params):
            return {
                'current': {'temperature_2m': 6.0, 'apparent_temperature': -4.2, 'weather_code': 3, 'wind_speed_10m': 55.2},
                'daily': {
                    'time': [today_s, tomorrow_s],
                    'temperature_2m_min': [1.1, -6.4],
                    'temperature_2m_max': [7.2, 5.8],
                    'precipitation_probability_max': [60, 100],
                    'weather_code': [66, 85],
                    'wind_speed_10m_max': [66.9, 61.8],
                },
            }

        place = {'name': 'Palandöken, Erzurum, Türkiye Cumhuriyeti', 'latitude': 39.889, 'longitude': 41.281}
        res = forecast(place, days=2, fetch=fake_fetch)
        self.assertTrue(res['text'].startswith('Palandöken, Erzurum\n'))
        self.assertIn('Şu an: 6,0 °C (hissedilen -4,2 °C), kapalı · Rüzgâr 55 km/sa', res['text'])
        self.assertIn('hafif donan yağmur', res['text'])
        self.assertIn('hafif kar sağanağı', res['text'])
        self.assertIn('%60', res['text'])
        self.assertNotIn('durum bilgisi yok', res['text'].lower())

        # 3-day cache serves both days=1 and days=2!
        with tempfile.TemporaryDirectory() as td:
            cache = ResearchCache(Path(td) / 'w.sqlite3')
            pub = {k: res[k] for k in ('sources', 'days', 'weather', 'details', 'current_line', 'current')}
            cache.put('weather', weather_key(place), dict(pub, text=res['text'], spoken_text=res['spoken_text']))
            hit2 = cached_forecast(cache, place, days=2)
            self.assertIsNotNone(hit2)
            self.assertEqual(len(hit2['weather']), 2)
            self.assertIn('hafif kar sağanağı', hit2['text'])

    def test_turkish_language_gate_blocks_finnish_and_chinese_prose(self):
        self.assertTrue(policy._has_foreign_prose('CachyOS on suorituskykyinen käyttöjärjestelmä pelaamiseen.'))
        self.assertTrue(policy._has_foreign_prose('CachyOS 提供最新的内核和优化。'))
        self.assertFalse(policy._has_foreign_prose('CachyOS, Arch Linux tabanlı performans odaklı bir dağıtımdır ve BORE zamanlayıcısını kullanır.'))
        self.assertFalse(policy._has_foreign_prose('Fedora Workstation, Wayland ve PipeWire desteği ile güncel Mesa sürücülerini sunar.'))

    def test_ai_models_schema_migration_rejects_legacy_olmo_zero_cache(self):
        """Reproduce the real user-profile bug: v0 cache with Olmo 3.1 (TBH=0.0, LCB=69.5) and GPT-5.3 Codex."""
        from yaver_linux.network.artificial_analysis import (
            AI_MODELS_SCHEMA_VERSION,
            ArtificialAnalysisAdapter,
            LEADERBOARD_URL,
            TBENCH_URL,
            _snapshot_is_current_schema,
        )
        from yaver_linux.network.source_catalog import TTLCache

        legacy_snapshot = {
            'mode': 'public_leaderboard',
            'retrieved': '2026-11-24T20:59:44+03:00',
            'models': [
                {'model': 'Olmo 3.1 32B Think', 'intelligence_index': 21.0, 'terminalbench_hard': 0.0, 'livecodebench': 69.5},
                {'model': 'GPT-5.3 Codex (Xhigh)', 'intelligence_index': 51.0, 'terminalbench_hard': 53.0, 'price_1m_blended_usd': '$4.81'},
            ],
        }
        # Legacy snapshot fails schema validation
        self.assertFalse(_snapshot_is_current_schema(legacy_snapshot))

        # Even if passed directly to direct_ai_benchmark_answer, legacy benchmarks MUST NOT appear as current leaders
        legacy_ans = direct_ai_benchmark_answer('şu an kodlamada en iyi yapay zeka hangisi', legacy_snapshot)
        self.assertIsNotNone(legacy_ans)
        self.assertNotIn('Olmo 3.1', legacy_ans['text'])
        self.assertNotIn('GPT-5.3 Codex', legacy_ans['text'])
        self.assertNotIn('Terminal-Bench Hard', legacy_ans['text'])
        self.assertIn('bulunamadı', legacy_ans['text'])

        # Non-destructive automatic migration when reading disk cache:
        fresh_html = (
            '<table><tr><th>Model</th><th>Intelligence Index</th><th>Cost per Task</th></tr>'
            '<tr><td>Claude Fable 5.2 (Max)</td><td>64.6</td><td>$12.00</td></tr>'
            '<tr><td>GPT-6.2 Astra (Xhigh)</td><td>61.6</td><td>$14.50</td></tr></table>'
            '{"id":"1","release":{"slug":"claude-fable-5-2","name":"Claude Fable 5.2"},'
            '"name":"Claude Fable 5.2 (Max)","shortName":"Claude Fable 5.2",'
            '"deprecated":false,"modelCreatorName":"Anthropic","contextWindowTokens":1000000,'
            '"intelligenceIndex":64.6,"price1mInputTokens":8,"price1mOutputTokens":40,'
            '"outputSpeed":111.4,"timeToFirstToken":3.1,'
            '"scores":{"frontiercode-2-0":0.491,"terminalbench-4-0":0.596}}'
            '{"id":"2","release":{"slug":"gpt-6-2-astra","name":"GPT-6.2 Astra"},'
            '"name":"GPT-6.2 Astra (Xhigh)","shortName":"GPT-6.2 Astra",'
            '"deprecated":false,"modelCreatorName":"OpenAI","contextWindowTokens":400000,'
            '"intelligenceIndex":61.6,"price1mInputTokens":8,"price1mOutputTokens":40,'
            '"outputSpeed":45.8,"timeToFirstToken":4.2,'
            '"scores":{"frontiercode-2-0":0.490,"terminalbench-4-0":0.641}}'
        )
        with tempfile.TemporaryDirectory() as td:
            cache = ResearchCache(Path(td) / 'migrate.sqlite3')
            cache.put('ai_models', 'snapshot', legacy_snapshot)
            cache.put('weather', 'keep_me', {'preserved': True})

            fetches = []
            def fake_reader(url):
                fetches.append(url)
                if url == LEADERBOARD_URL:
                    return {'url': url, 'text': fresh_html, 'retrieved': '2026-11-24T22:10:00+03:00'}
                return {'url': url, 'text': '', 'retrieved': '2026-11-24T22:10:00+03:00'}

            adapter = ArtificialAnalysisAdapter(cache=TTLCache(), doc_reader=fake_reader, secret_getter=lambda: '')
            migrated = adapter.fetch_snapshot(disk_cache=cache, force=False)
            self.assertEqual(migrated.get('schema_version'), AI_MODELS_SCHEMA_VERSION)
            self.assertIn(LEADERBOARD_URL, fetches)
            # Other cache records must be untouched (non-destructive!)
            kept, _ = cache.get('weather', 'keep_me')
            self.assertEqual(kept, {'preserved': True})
            # Second process reading same SQLite gets migrated schema cleanly from cache (0 new fetches)
            fetches.clear()
            adapter2 = ArtificialAnalysisAdapter(cache=TTLCache(), doc_reader=fake_reader, secret_getter=lambda: '')
            reloaded = adapter2.fetch_snapshot(disk_cache=cache, force=False)
            self.assertEqual(fetches, [])
            self.assertTrue(reloaded.get('cached'))
            self.assertEqual(reloaded.get('schema_version'), AI_MODELS_SCHEMA_VERSION)
            ans = direct_ai_benchmark_answer('şu an kodlamada en iyi yapay zeka hangisi', reloaded)
            self.assertIn('Claude Fable 5.2', ans['text'])
            self.assertIn('GPT-6.2 Astra', ans['text'])
            self.assertNotIn('Olmo 3.1', ans['text'])
            # Token pricing column must never contain '/görev' task costs!
            self.assertNotIn('/görev', ans['text'])

    def test_ready_link_must_support_the_lead_and_rolling_window_is_rechecked(self):
        from yaver_linux.network.ready_agenda import AGENDA_SCHEMA_VERSION, _corroborates_lead, _load_category_pool
        from yaver_linux.network.research_cache import ResearchCache

        now = datetime(2026, 11, 24, 22, 0, tzinfo=TZ)
        lead = dict(url='https://www.aa.com.tr/tr/dunya/visit', title='Andy Burnham, Galler Prensi William ile görüştü',
                    text='Prens William, Başbakan Andy Burnham ile Downing Street’te görüştü.')
        related = dict(url='https://www.france24.com/en/news/trade', title='Andy Burnham starts new trade talks',
                       text='The government has announced a trade policy review after Brexit.')
        self.assertFalse(_corroborates_lead(lead, related))
        with tempfile.TemporaryDirectory() as folder:
            cache = ResearchCache(Path(folder)/'research-cache.sqlite3')
            past = now - timedelta(hours=24,minutes=1)
            current = now - timedelta(hours=23,minutes=59)
            cache.put('agenda','world:24h',dict(
                schema_version=AGENDA_SCHEMA_VERSION, items=[
                    dict(id='past',published=past.isoformat()), dict(id='current',published=current.isoformat())
                ]))
            pool, _ = _load_category_pool(cache,'world','24h',now)
            self.assertEqual([item['id'] for item in pool['items']],['current'])

    def test_event_deduplication_and_summary_sanitization_and_rss_reconciliation(self):
        from yaver_linux.network.background_worker import _CATEGORY_PREFERENCE, category_sources
        from yaver_linux.network.ready_agenda import build_category_entries, events_overlap

        now = datetime(2026, 11, 24, 22, 0, tzinfo=TZ)
        # 1. Exact duplicate Hikmet Çetin (x3) and Claude Ship (x2) must collapse into 1 merged event each!
        tr_rows = [
            {
                'url': 'https://tr.euronews.com/2026/11/24/hikmet-cetin-vefat',
                'title': 'Eski Başbakan Yardımcısı ve CHP Genel Başkanı Hikmet Çetin vefat etti',
                'text': '24/11/2026 21:22© TRT HABER. Eski TBMM Başkanı Hikmet Çetin 89 yaşında İstanbulda yaşamını yitirdi.',
                'published': (now - timedelta(hours=1)).isoformat(),
                'retrieved': now.isoformat(),
                'publisher_id': 'euronews-tr',
                'publisher_name': 'Euronews Türkçe',
            },
            {
                'url': 'https://www.ntv.com.tr/turkiye/hikmet-cetin-89-yasinda',
                'title': 'Hikmet Çetin 89 yaşında hayatını kaybetti',
                'text': 'ANKARA (AA) - Türk siyasetinin önemli isimlerinden Hikmet Çetin tedavi gördüğü hastanede hayatını kaybetti.',
                'published': (now - timedelta(hours=1)).isoformat(),
                'retrieved': now.isoformat(),
                'publisher_id': 'ntv-tr',
                'publisher_name': 'NTV (Türkiye)',
            },
            {
                'url': 'https://www.sozcu.com.tr/hikmet-cetin-vefat-etti',
                'title': 'Türk siyasetinin acı kaybı: Eski TBMM Başkanı Hikmet Çetin vefat etti',
                'text': 'Haber Merkezi: Eski Dışişleri Bakanı ve TBMM Başkanı Hikmet Çetin yaşamını yitirdi.',
                'published': (now - timedelta(hours=1)).isoformat(),
                'retrieved': now.isoformat(),
                'publisher_id': 'sozcu',
                'publisher_name': 'Sözcü',
            },
        ]
        self.assertTrue(events_overlap(tr_rows[0], tr_rows[1]))
        self.assertTrue(events_overlap(tr_rows[0], tr_rows[2]))
        tr_entries = build_category_entries('turkey', tr_rows, None, now, period='today')
        self.assertEqual(len(tr_entries), 1)
        self.assertGreaterEqual(len(tr_entries[0]['sources']), 2)
        # Boilerplate copyright/timestamp/byline MUST be stripped completely
        self.assertNotIn('©', tr_entries[0]['body'])
        self.assertNotIn('TRT HABER', tr_entries[0]['body'])
        self.assertNotIn('24/11/2026', tr_entries[0]['body'])

        tech_rows = [
            {
                'url': 'https://shiftdelete.net/claude-ship-tanitildi',
                'title': 'Kod İncelemesi Yapıp Düzelten ve Onaylayan Claude Ship Tanıtıldı: Peki Nasıl Çalışıyor?',
                'text': 'Anthropic yazılım ekiplerinin kod inceleme süreçlerini hızlandıran Claude Ship aracını duyurdu.',
                'published': (now - timedelta(hours=2)).isoformat(),
                'retrieved': now.isoformat(),
                'publisher_id': 'shiftdelete',
                'publisher_name': 'ShiftDelete.Net',
            },
            {
                'url': 'https://www.webtekno.com/anthropic-claude-ship',
                'title': "Anthropic, kod değişikliklerini inceleyip onaylayan Claude Ship'i tanıttı",
                'text': 'Yeni kod inceleme aracı çekme isteklerini otomatik denetleyip güvenlik önerileri sunuyor.',
                'published': (now - timedelta(hours=2)).isoformat(),
                'retrieved': now.isoformat(),
                'publisher_id': 'webtekno',
                'publisher_name': 'Webtekno',
            },
        ]
        tech_entries = build_category_entries('technology', tech_rows, None, now, period='today')
        self.assertEqual(len(tech_entries), 1)
        self.assertEqual(len(tech_entries[0]['sources']), 2)

        # 2. RSS source catalog MUST have 0 duplicate URLs across categories (slots == unique URLs)
        all_urls = []
        for cat in _CATEGORY_PREFERENCE:
            srcs = category_sources(cat)
            self.assertEqual(len(srcs), len(_CATEGORY_PREFERENCE[cat]), f'missing feed in {cat}')
            all_urls.extend(s[2] for s in srcs)
        self.assertEqual(len(all_urls), len(set(all_urls)), 'Duplicate RSS URLs across categories!')
        self.assertEqual(len(all_urls), 88)


if __name__ == '__main__':
    unittest.main()
