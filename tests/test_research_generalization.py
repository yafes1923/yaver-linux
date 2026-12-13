"""Generalization regression tests for Work Package A:
- Unseen & known software version lookups (official_for_plan + Turkish stems + GitHub/GitLab/Codeberg)
- Release crawl-window policy vs strict 24h live-price/news policy
- Provider-agnostic SearchBroker contract without breaking Brave/SearXNG
- Natural Turkish intents for software versions, troubleshooting, and offline opt-out
"""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from yaver_linux.intents import network_intent
from yaver_linux.network import research_policy as policy
from yaver_linux.network.search import SearchBroker, SearchProvider


class _StubSearchProvider:
    def __init__(self):
        self.calls = []

    def search(self, query, kind='web', recent=False, language='auto'):
        self.calls.append((query, kind, recent, language))
        return {'hits': [{'url': 'https://example.org/doc', 'title': 'Doc', 'snippet': 'info'}], 'provider': 'Stub'}


class ResearchGeneralizationTests(unittest.TestCase):
    def test_unseen_software_official_domains_and_repo_releases_are_accepted(self):
        cases = [
            ('Blenderın son sürümü kaç?', 'Blender latest stable release', 'https://www.blender.org/download/releases/'),
            ('Firefoxun güncel sürümü ne?', 'Firefox latest release', 'https://www.mozilla.org/en-US/firefox/releases/'),
            ("WhatsApp'ın son sürümü kaç?", 'WhatsApp latest version', 'https://www.whatsapp.com/download'),
            ('Obsidian son sürümü kaç?', 'Obsidian latest release', 'https://github.com/obsidianmd/obsidian-releases/releases'),
            ('Signal masaüstü son sürüm kaç?', 'Signal Desktop latest release', 'https://github.com/signalapp/Signal-Desktop/releases'),
            ('Neovim güncel sürümü nedir?', 'Neovim latest stable release', 'https://github.com/neovim/neovim/releases'),
            ('Godot son sürümü kaç?', 'Godot engine latest release', 'https://github.com/godotengine/godot/releases'),
            ('Inkscape son sürüm kaç?', 'Inkscape latest release', 'https://gitlab.com/inkscape/inkscape/-/releases'),
        ]
        for user_q, query, url in cases:
            plan = {'user_query': user_q, 'query': query, 'risk': 'release', 'time': 'now'}
            self.assertTrue(
                policy.primary(url) or policy.official_for_plan(url, plan),
                f'Expected official acceptance for {user_q} -> {url}',
            )

    def test_unrelated_github_or_seo_blog_remains_rejected_for_release_queries(self):
        plan = {'user_query': 'Blender son sürümü kaç?', 'query': 'Blender latest release', 'risk': 'release', 'time': 'now'}
        for bad_url in (
            'https://github.com/randomuser/my-notes/releases',
            'https://blendernews.example.com/latest',
            'https://www.softpedia.com/get/Multimedia/Graphic/Graphic-Editors/Blender.shtml',
            'https://medium.com/@someone/blender-release-review',
        ):
            self.assertFalse(policy.primary(bad_url) or policy.official_for_plan(bad_url, plan), bad_url)

    def test_release_crawl_window_allows_recent_official_release_while_live_price_stays_24h(self):
        now = datetime(2026, 11, 22, 11, 30, tzinfo=timezone.utc)
        three_days_ago = (now - timedelta(days=3)).isoformat()
        twenty_days_ago = (now - timedelta(days=20)).isoformat()
        page_3d = {
            'url': 'https://www.blender.org/download/releases/',
            'title': 'Blender Releases',
            'text': 'Blender 5.0 is the latest stable release available for Linux, Windows and macOS with updated Vulkan support.',
            'from_llm_context': True,
            'crawled': three_days_ago,
        }
        page_20d = dict(page_3d, crawled=twenty_days_ago)
        rel_plan = {'user_query': 'Blender son sürümü kaç?', 'query': 'Blender latest release', 'risk': 'release', 'time': 'now', 'focus': {'need': 'current_fact', 'dimensions': ['sürüm'], 'scope': 'Blender'}}
        accepted_3d, stats_3d = policy.curate({'evidence': [page_3d], 'results': [page_3d]}, rel_plan, now=now)
        self.assertEqual(len(accepted_3d), 1)
        self.assertNotIn('stale_index', stats_3d['rejected'])

        accepted_20d, stats_20d = policy.curate({'evidence': [page_20d], 'results': [page_20d]}, rel_plan, now=now)
        self.assertEqual(len(accepted_20d), 0)
        self.assertEqual(stats_20d['rejected'].get('stale_index'), 1)

        price_plan = {'user_query': 'Altın fiyatı kaç TL?', 'query': 'gold price', 'risk': 'price', 'time': 'now', 'focus': {'need': 'current_fact', 'dimensions': ['fiyat'], 'scope': ''}}
        accepted_price, stats_price = policy.curate({'evidence': [page_3d], 'results': [page_3d]}, price_plan, now=now)
        self.assertEqual(len(accepted_price), 0)
        self.assertEqual(stats_price['rejected'].get('stale_index'), 1)

    def test_turkish_release_and_offline_intents(self):
        for q in (
            'Blenderın son sürümü kaç?',
            'Firefox sürümü kaç?',
            'WhatsApp güncel sürümü nedir?',
            'Obsidian son sürüm çıktı mı?',
        ):
            self.assertEqual(network_intent(q)[0], 'search', q)
        # Explicit offline opt-out must never trigger network search
        self.assertIsNone(network_intent('İnternete çıkmadan Blender hakkında bilgi ver'))
        self.assertIsNone(network_intent('Arama yapmadan pacman nedir anlat'))

    def test_search_broker_provider_agnostic_registration_preserves_defaults(self):
        broker = SearchBroker()
        self.assertEqual(broker.available_providers(), ('auto', 'brave', 'searxng', 'exa', 'serper', 'tavily'))
        stub = _StubSearchProvider()
        self.assertIsInstance(stub, SearchProvider)
        broker.register_provider('stub_search', stub)
        self.assertIn('stub_search', broker.available_providers())
        res = broker.search('Blender latest release', provider='stub_search', planned=True)
        self.assertEqual(res['provider'], 'Stub')
        self.assertEqual(len(stub.calls), 1)
        with self.assertRaises(ValueError):
            broker.register_provider('brave', stub)


if __name__ == '__main__':
    unittest.main()
