"""Regression tests for the 4 general research root causes found in live testing:
1. Official technical documentation (ArchWiki/CachyOS Wiki/manpages/Proton) prioritized over machine-translated blogs
2. Opaque google.com/goto redirects and low-quality social/reel links filtered; Serper news uses /news endpoint
3. Conceptual/methodology how-to questions ("nasıl doğrulanır", "nasıl kaçınılır") NOT misclassified as release lookups
4. Anti-bot / JS challenge pages ("Client Challenge") rejected by read_page() instead of accepted as page_read
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from yaver_linux.network.relevance import is_release_query
from yaver_linux.network.serper import SerperSearch, parse_serper_results
from yaver_linux.network.web import _is_bot_challenge, read_page, research


class ResearchRootCauseFixesTests(unittest.TestCase):
    def test_official_docs_win_over_turkish_machine_translated_pages_for_general_queries(self):
        # Recorded B6 PipeWire hits: ArchWiki #1 vs Turkish iFixit Ubuntu guide
        hits = [
            {'url': 'https://wiki.archlinux.org/title/PipeWire/Troubleshooting', 'title': 'PipeWire/Troubleshooting', 'snippet': 'Official PipeWire audio diagnostics', 'rank': 1},
            {'url': 'https://tr.ifixit.com/Guide/Ubuntu+Linux+Ses+Sorununu+Giderme/187324', 'title': 'Ubuntu Linux Ses Sorununu Giderme', 'snippet': 'PipeWire ses sorunu yaşayan Linux kullanıcısı', 'rank': 9},
            {'url': 'https://pipewire.org/', 'title': 'PipeWire', 'snippet': 'PipeWire audio server', 'rank': 7},
        ]
        read_urls = []
        def fake_reader(url):
            read_urls.append(url)
            return {
                'url': url, 'title': 'ArchWiki', 'text': 'Check systemctl --user status pipewire wireplumber and wpctl status for audio troubleshooting.',
                'published': '', 'retrieved': '2026-11-22T12:50:00+03:00', 'provenance': 'page_read', 'snippet_only': False, 'untrusted': True,
            }
        res = research(
            'PipeWire ses sorunu yaşayan Linux kullanıcısı nereden teşhise başlamalı?',
            '',
            api=lambda *_: hits,
            reader=fake_reader,
            research_plan={'risk': 'general', 'time': 'none', 'query': 'PipeWire ses sorunu yaşayan Linux kullanıcısı nereden teşhise başlamalı?'},
        )
        self.assertTrue(read_urls)
        self.assertEqual(read_urls[0], 'https://wiki.archlinux.org/title/PipeWire/Troubleshooting')
        self.assertEqual(res['evidence'][0]['url'], 'https://wiki.archlinux.org/title/PipeWire/Troubleshooting')

    def test_serper_filters_google_goto_redirects_and_routes_news_to_news_endpoint(self):
        raw = {
            'organic': [
                {'title': 'Redirect', 'link': 'https://www.google.com/goto?url=CAES123', 'snippet': 'Noise', 'position': 1},
                {'title': 'Reel', 'link': 'https://www.instagram.com/reel/abc123/', 'snippet': 'Social', 'position': 2},
                {'title': 'Direct Article', 'link': 'https://www.aa.com.tr/tr/ekonomi/test/123', 'snippet': 'Direct Turkish news', 'date': '2026-11-22', 'position': 3},
            ],
            'credits': 1,
        }
        parsed = parse_serper_results(raw)
        urls = [h['url'] for h in parsed['hits']]
        self.assertNotIn('https://www.google.com/goto?url=CAES123', urls)
        self.assertIn('https://www.aa.com.tr/tr/ekonomi/test/123', urls)
        ig = next(h for h in parsed['hits'] if 'instagram.com' in h['url'])
        self.assertTrue(ig['low_quality_social'])

        # News queries route to POST /news
        called_paths = []
        class _FakeResp:
            status = 200
            def read(self, n=-1):
                return json.dumps({'news': [{'title': 'AA Haber', 'link': 'https://www.aa.com.tr/tr/gundem/1', 'snippet': 'Güncel haber', 'date': '2026-11-22', 'source': 'AA'}], 'credits': 1}).encode()
            def getheader(self, k, d=''):
                return 'application/json' if k.lower() == 'content-type' else d
        class _FakeConn:
            def request(self, method, path, body=None, headers=None):
                called_paths.append((method, path))
            def getresponse(self): return _FakeResp()
            def close(self): pass
        class _Store:
            def get(self, s): return 'serper-test-key-123456'
        client = SerperSearch(store=_Store(), connection_factory=lambda *a, **kw: _FakeConn())
        out = client.search('Türkiye ekonomi haberleri', kind='news', gl='tr', hl='tr', tbs='qdr:d')
        self.assertEqual(called_paths, [('POST', '/news')])
        self.assertEqual(out['hits'][0]['result_kind'], 'news')
        self.assertEqual(out['hits'][0]['published'], '2026-11-22')

    def test_conceptual_methodology_questions_are_not_misclassified_as_release_lookups(self):
        self.assertFalse(is_release_query("GitHub'da bir projenin en güncel kararlı sürümü nasıl doğrulanır?"))
        self.assertFalse(is_release_query('Bir yazılımın en güncel sürümünü araştırırken yanlış veya eski sonuçlardan nasıl kaçınılır?'))
        # Real software version lookups MUST remain True
        self.assertTrue(is_release_query("Firefox'un en son kararlı sürümü kaç?"))
        self.assertTrue(is_release_query("Blender'ın en son kararlı sürümü kaç?"))
        self.assertTrue(is_release_query("KDE Plasma'nın en son kararlı sürümü kaç?"))
        self.assertTrue(is_release_query("Linux çekirdeğinin en son kararlı sürümü nedir?"))

    def test_bot_challenge_pages_are_rejected_by_read_page(self):
        self.assertTrue(_is_bot_challenge('Client Challenge', "A required part of this site couldn't load. Please check your connection."))
        self.assertTrue(_is_bot_challenge('Just a moment...', 'Enable JavaScript and cookies to continue'))
        self.assertFalse(_is_bot_challenge('Firefox Release Notes', 'Firefox 160.0.1 stable release notes ' * 50))

        challenge_html = (
            b'<html><head><title>Client Challenge</title></head><body>'
            b'<p>A required part of this site couldn&#39;t load. This may be due to a browser extension, '
            b'network issues, or browser settings. Please check your connection, disable any ad blockers, '
            b'or try using a different browser.</p></body></html>'
        )
        with self.assertRaises(ValueError) as cm:
            read_page(
                'https://support.mozilla.org/tr/kb/firefox-surum-notlari',
                fetch=lambda url: (200, {'content-type': 'text/html; charset=utf-8'}, challenge_html),
            )
        self.assertIn('bot koruması', str(cm.exception))


if __name__ == '__main__':
    unittest.main()
