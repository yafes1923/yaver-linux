"""Regression tests for Linux research quality fixes found during live testing."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from yaver_linux.network import research_policy as policy
from yaver_linux.network.source_catalog import DEFAULT_CATALOG


class LinuxResearchQualityTests(unittest.TestCase):
    def test_news_deterministic_summary_does_not_chop_turkish_phrases_mid_sentence(self):
        plan = {
            'route': 'research',
            'risk': 'news',
            'time': 'week',
            'news_scope': 'linux',
            'focus': {'need': 'event_outcomes', 'dimensions': ['farklı gelişmeler'], 'scope': 'Linux'},
        }
        pages = [
            {'id': 'S1', 'url': 'https://www.phoronix.com/news/Debian-13.8-Released', 'title': 'Debian 13.8'},
            {'id': 'S2', 'url': 'https://www.omgubuntu.co.uk/2026/11/proton-lumo-ai-linux-desktop', 'title': 'Proton Lumo'},
            {'id': 'S3', 'url': 'https://lwn.net/Articles/1108817/', 'title': 'Vim Classic 8.3.1'},
        ]
        claims = [
            {'id': 'C1', 'text': 'Phoronix’e göre Debian 13.8, 21 Kasım’da güvenlik güncellemeleri ve hata düzeltmeleriyle yayımlandı.', 'support': [{'source': 'S1', 'quote': 'Debian 13.8'}]},
            {'id': 'C3', 'text': 'OMG! Ubuntu’ya göre Proton, Lumo yapay zekâ asistanının Linux masaüstü uygulamasını yayımladı.', 'support': [{'source': 'S2', 'quote': 'Proton Lumo'}]},
            {'id': 'C4', 'text': 'LWN’ye göre Vim Classic 8.3.1 yayımlandı; sürüm hata düzeltmeleri içeriyor ve Python 2 desteğini kaldırıyor.', 'support': [{'source': 'S3', 'quote': 'Vim Classic 8.3.1'}]},
        ]
        rendered_default = policy.render(claims, pages, plan=plan, query='Linux dünyasında bu hafta neler oldu?')
        self.assertNotIn('**Özet:**', rendered_default)
        rendered = policy.render(claims, pages, plan=plan, query='Linux dünyasında bu hafta neler oldu, kısaca özetle?')
        self.assertIn('**Özet:**', rendered)
        ozet = rendered.split('**Özet:**', 1)[1].strip()
        self.assertIn('Debian 13.8', ozet)
        self.assertIn('Proton Lumo', ozet)
        self.assertIn('Vim Classic 8.3.1', ozet)
        # No broken mid-phrase truncation
        self.assertNotIn('sürüm hata', ozet)
        self.assertNotIn('asistanının Linux', ozet)

    def test_technical_troubleshooting_omits_hollow_boilerplate_summary(self):
        plan = {
            'route': 'research',
            'risk': 'general',
            'time': 'none',
            'focus': {'need': 'explanation', 'dimensions': ['Olası nedenler', 'Teşhis adımları'], 'scope': 'CachyOS KDE Wayland Steam'},
        }
        pages = [
            {'id': 'S1', 'url': 'https://wiki.cachyos.org/gaming/', 'title': 'CachyOS Gaming'},
            {'id': 'S2', 'url': 'https://wiki.archlinux.org/title/Steam/Troubleshooting', 'title': 'Steam Troubleshooting'},
        ]
        claims = [
            {'id': 'C1', 'text': 'Steam’i terminalde `steam` komutuyla çalıştırıp hata çıktısını inceleyin.', 'support': [{'source': 'S2', 'quote': 'steam'}]},
            {'id': 'C2', 'text': 'Açılış günlükleri `~/.steam/steam/logs` klasöründe tutulur.', 'support': [{'source': 'S1', 'quote': 'logs'}]},
            {'id': 'C3', 'text': '32-bit grafik sürücüsü veya başlatıcı önbelleği sorunları kontrol edilebilir.', 'support': [{'source': 'S2', 'quote': 'driver'}]},
        ]
        rendered = policy.render(claims, pages, plan=plan, query='CachyOS KDE Wayland Steam açılmıyor')
        self.assertNotIn('temel bulgu bir araya getirildi', rendered)
        self.assertNotIn('**Özet:**', rendered)

    def test_curate_does_not_reject_evergreen_linux_troubleshooting_as_stale_index(self):
        now = datetime(2026, 11, 22, 0, 20, tzinfo=timezone.utc)
        old_crawl = (now - timedelta(days=15)).isoformat()
        ev = [{
            'url': 'https://wiki.archlinux.org/title/Steam/Troubleshooting',
            'title': 'Steam/Troubleshooting - ArchWiki',
            'text': 'Run steam from a terminal to inspect missing 32-bit Vulkan libraries, Wayland flags, and launcher cache issues on KDE Plasma.',
            'from_llm_context': True,
            'crawled': old_crawl,
        }]
        # Evergreen technical troubleshooting: must NOT be rejected as stale_index even if model set time='now'
        troubleshoot_plan = {
            'route': 'research',
            'risk': 'general',
            'time': 'now',
            'focus': {'need': 'explanation', 'dimensions': ['Olası nedenler', 'Teşhis adımları'], 'scope': ''},
        }
        accepted, stats = policy.curate({'evidence': ev, 'results': ev}, troubleshoot_plan, now=now)
        self.assertEqual(len(accepted), 1)
        self.assertNotIn('stale_index', stats['rejected'])

        # Live price/news query: MUST STILL reject stale_index (>24h crawl)
        live_plan = {
            'route': 'research',
            'risk': 'price',
            'time': 'now',
            'focus': {'need': 'current_fact', 'dimensions': ['fiyat'], 'scope': ''},
        }
        accepted_live, stats_live = policy.curate({'evidence': ev, 'results': ev}, live_plan, now=now)
        self.assertEqual(len(accepted_live), 0)
        self.assertEqual(stats_live['rejected'].get('stale_index'), 1)

    def test_catalog_contains_official_arch_and_cachyos_wikis(self):
        self.assertTrue(DEFAULT_CATALOG.has_host('https://wiki.archlinux.org/title/Steam'))
        self.assertTrue(DEFAULT_CATALOG.has_host('https://wiki.cachyos.org/configuration/gaming/'))


if __name__ == '__main__':
    unittest.main()
