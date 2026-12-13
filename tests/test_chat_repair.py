import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from datetime import datetime
from html.parser import HTMLParser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QSignalSpy
from yaver_linux.message_model import MessageModel
from yaver_linux.presentation import message_html, message_sources
from yaver_linux.network.web import PageParser, research


class ChatPresentationTests(unittest.TestCase):
    def test_markdown_is_formatted_without_loading_model_html_or_images(self):
        html = message_html('## Başlık\n\n**Kalın** ve *vurgu*.\n\n- Bir\n- İki\n\n'
                            '[Belge](https://docs.example.org/a) ![Resim](https://example.org/pixel.png)\n'
                            '<img src="file:///private"><script>do_not_run()</script>\n\n```sh\nprintf "$HOME"\n```')
        self.assertIn('<b>Kalın</b>', html)
        self.assertIn('<ul', html)
        self.assertIn('<li>Bir</li>', html)
        self.assertNotIn('**', html)
        self.assertNotIn('[Belge]', html)
        self.assertNotIn('href=', html)
        self.assertNotIn('<img', html)
        self.assertNotIn('<script', html)
        self.assertIn('&lt;img', html)
        self.assertIn('printf &quot;$HOME&quot;', html)

    def test_source_appendix_and_links_are_hidden_until_explicitly_requested(self):
        text = 'Yanıt [1]. [Açıklama](https://docs.example.org/a)\n\n**Kaynaklar ve tarihler**\n- https://docs.example.org/a'
        hidden = message_html(text)
        shown = message_html(text, True)
        self.assertNotIn('https://', hidden)
        self.assertNotIn('[1]', hidden)
        self.assertNotIn('Kaynaklar ve tarihler', hidden)
        self.assertIn('href="https://docs.example.org/a"', shown)
        self.assertNotIn('href=', message_html('[Zararlı](javascript:alert(1))', True))
        sources = message_sources({'text': text + '\n```sh\nhttps://ignored.example.org\n```',
                                   'sources': [{'url':'https://docs.example.org/a','title':'Belge','published':'2026-11-02'}]})
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]['published'], '2026-11-02')

    def test_streamed_rows_are_updated_in_place_and_snapshots_do_not_alias(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        model = MessageModel()
        resets, changes = QSignalSpy(model.modelReset), QSignalSpy(model.dataChanged)
        rows = [{'role':'user','text':'İlk'}, {'role':'assistant','text':''}]
        model.sync(rows)
        rows[1]['text'] = 'Akış yanıtı'
        self.assertEqual(model.data(model.index(1),model.MessageRole)['text'], '')
        model.sync(rows)
        rows.extend([{'role':'user','text':'İkinci'}, {'role':'assistant','text':''}])
        model.sync(rows)
        self.assertEqual(model.rowCount(), 4)
        self.assertEqual(resets.count(), 0)
        self.assertEqual(changes.count(), 1)
        model.sync([])
        self.assertEqual(model.rowCount(), 0)


class NewsEvidenceTests(unittest.TestCase):
    def test_modification_date_never_replaces_publication_and_jsonld_is_data(self):
        parser = PageParser()
        parser.feed('<meta property="article:published_time" content="2026-01-01">'
                    '<meta property="article:modified_time" content="2026-11-01">')
        self.assertEqual(parser.published, '2026-01-01')
        self.assertEqual(parser.modified, '2026-11-01')
        parser = PageParser()
        parser.feed('<script type="application/ld+json">' + json.dumps({'@graph': [
            {'@type':'NewsArticle','datePublished':'2026-01-02','dateModified':'2026-10-01'}]}) + '</script><p>Haber içeriği</p>')
        self.assertEqual(parser.published, '2026-01-02')
        self.assertTrue(parser.article)
        self.assertNotIn('datePublished', ''.join(parser.parts))

    def test_homepage_cannot_verify_news_and_does_not_hide_direct_same_host_article(self):
        today = datetime.now().astimezone().date().isoformat()
        hits = [{'url':url,'title':'Haber','snippet':'Arama özeti','published':today} for url in (
            'https://news.example.org/', 'https://news.example.org/teknoloji', 'https://news.example.org/ozel-bilim-haberi')]
        calls = []
        def read(url):
            calls.append(url)
            return {'url':url,'title':'Bilim haberi','text':'Haber içeriği','published':today,
                    'retrieved':today,'snippet_only':False,'untrusted':True}
        result = research('Bugünkü bilim haberleri','https://search.example.org/search',True,api=lambda *_:hits,reader=read)
        self.assertEqual(calls, [hits[-1]['url']])
        self.assertEqual(result['sources'][0]['url'], hits[-1]['url'])
        self.assertEqual(len(result['evidence']), 1)

    def test_snippet_date_or_recent_update_never_makes_old_or_undated_news_current(self):
        today = datetime.now().astimezone().date().isoformat()
        hits = [{'url':'https://news.example.org/konu','title':'Haber','snippet':'İddiaya göre ...','published':today}]
        for page in ({'published':'','modified':today}, {'published':'2020-01-01','modified':today}):
            with self.subTest(page=page):
                result = research('Bugünkü teknoloji haberleri','https://search.example.org/search',True,
                    api=lambda *_:hits,reader=lambda url:dict(page,url=url,title='Haber',text='İçerik',retrieved=today,snippet_only=False))
                self.assertEqual(result['evidence'], [])
                self.assertIn('Güncel haber doğrulanamadı', result['text'])
        def blocked(url): raise ValueError('robots kısıtı')
        result = research('Bugünkü teknoloji haberleri','https://search.example.org/search',True,api=lambda *_:hits,reader=blocked)
        self.assertEqual(result['sources'][0]['published'], '')
        self.assertEqual(result['evidence'], [])


class ChatSessionRegressionTests(unittest.TestCase):
    def test_five_messages_and_ui_sources_in_one_gui_session(self):
        for scenario in ('chat', 'source', 'error'):
            with self.subTest(scenario=scenario):
                env = dict(os.environ, QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', PYTHONPATH=str(ROOT/'src'))
                result = subprocess.run([sys.executable, str(ROOT/'tests/fixtures/chat_session.py'), scenario],
                    cwd=ROOT, env=env, capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stdout+'\n'+result.stderr)
                self.assertIn('PASS five consecutive messages', result.stdout)
                self.assertEqual(result.stderr, '')
