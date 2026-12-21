"""Regression tests covering disk chat context, app/game launching, app icon packaging, web extraction, and separate history clearing."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]

from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest

from yaver_linux.actions.catalog import recognize
from yaver_linux.actions.controller import ActionService
from yaver_linux.actions.desktop import application_intent
from yaver_linux.actions.readonly import execute
from yaver_linux.actions.steam import SteamLibrary, game_intent
from yaver_linux.controller import Controller
from yaver_linux.memory_store import MemoryError, MemoryStore, is_trivial_note, remember_intent
from yaver_linux.network.relevance import relevant, search_query, subject
from yaver_linux.network.web import publication_date, read_page, research
from yaver_linux.security import Mode
from yaver_linux.system_info import disk_inventory
from test_voice import FakeJob


class DailyCompletionFixesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def wait(self, predicate, timeout=5.0):
        import time
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(predicate())

    # --- Area 1: System & Disk Info + Chat Integration ---

    def test_disk_inventory_prefers_root_mount_before_bind_mounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            disk = root / 'nvme0n1'
            (disk / 'device').mkdir(parents=True)
            (disk / 'queue').mkdir(parents=True)
            (disk / 'size').write_text('2000000')
            (disk / 'device/model').write_text('KINGSTON SNV3')
            (disk / 'queue/rotational').write_text('0')
            mounts = [
                N(device='/dev/nvme0n1p2', fstype='btrfs', mountpoint='/bin'),
                N(device='/dev/nvme0n1p2', fstype='btrfs', mountpoint='/usr'),
                N(device='/dev/nvme0n1p2', fstype='btrfs', mountpoint='/'),
            ]
            stats = N(used=25 * 2**30, total=100 * 2**30, percent=25.0)
            with patch('yaver_linux.system_info.psutil.disk_partitions', return_value=mounts), \
                 patch('yaver_linux.system_info.psutil.disk_usage', return_value=stats):
                info = disk_inventory(root)
            self.assertEqual(len(info), 1)
            self.assertEqual(info[0]['type'], 'NVMe SSD')
            self.assertEqual(info[0]['model'], 'KINGSTON SNV3')
            self.assertTrue(info[0]['usage'].startswith('/: '))

    def test_disk_query_recognition_and_non_disk_exclusions(self):
        for q in ('Hangi diski kullanıyorum?', 'Diskim kaç GB?', 'Ne kadar boş alanım var?', 'Diskimin markası nedir?'):
            self.assertEqual(recognize(q), ('disk.usage', {}), q)
        for q in ('En iyi SSD hangisi?', 'NVMe SSD fiyatı ne kadar?', 'NVMe vs SATA SSD farkı ne?'):
            self.assertNotEqual(recognize(q), ('disk.usage', {}), q)
        for q in ('SSD neden yavaşlar?', 'SSD nasıl çalışır?', 'NVMe neden ısınıyor?'):
            self.assertNotEqual(recognize(q), ('disk.usage', {}), q)
        for q in ('Benim SSD nasıl?', 'Diskim kaç GB?', 'Diskimin markası nedir?', 'Bu bilgisayarın disk doluluğu ne?'):
            self.assertEqual(recognize(q), ('disk.usage', {}), q)

    def test_chat_context_injects_fresh_disk_report_only_when_shared(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = Controller(Path(tmp), auto_connect=False)
            try:
                self.wait(lambda: b.memory.ready)
                b.memory.configure(False, False, False)
                self.wait(lambda: not b.memory.busy)
                b._authenticated = True
                b._metrics = {'available': True, 'timestamp': '15:00', 'cpu': 12.0, 'ram': 40.0, 'disk': 26.8,
                              'gpu': {'usage': 5.0}, 'cpuTemp': 44.0, 'inventory': {'software': {'id': 'cachyos'}}}
                live = {'text': 'Sistem depolaması · NVMe SSD (SNV3): toplam 927.5 GiB, kullanılan 254.8 GiB (%27.5), boş 672.7 GiB.'}
                with patch('yaver_linux.actions.disks.disk_report', return_value=live) as dr, \
                     patch.object(b.provider, 'send') as send:
                    b.setShareMetrics(False)
                    self.assertTrue(b.sendMessage('Linux masaüstünde kısa bir bilgi ver'))
                    self.wait(lambda: send.called)
                    dr.assert_not_called()
                    outgoing = send.call_args.args[0]
                    self.assertIn('terminal komutu çalıştırmasını isteme', outgoing)
                    self.assertNotIn('927.5 GiB', outgoing)
                    b._completed('completed')

                    send.reset_mock()
                    b.setShareMetrics(True)
                    self.assertTrue(b.sendMessage('Sistemimdeki son durum nasıl görünüyor?'))
                    self.wait(lambda: send.called)
                    dr.assert_called_once()
                    outgoing2 = send.call_args.args[0]
                    self.assertIn('NVMe SSD (SNV3)', outgoing2)
                    self.assertIn('927.5 GiB', outgoing2)
                    b._completed('completed')
            finally:
                b.close()

    # --- Area 2: App & Game Launching + Security Modes ---

    def test_game_and_app_polite_variants_and_steam_resolve_fallback(self):
        self.assertEqual(game_intent("Steam'den Sekiro'yu aç"), ('steam.play', {'game': 'sekiro'}))
        self.assertEqual(game_intent("Steam'den CS2 açar mısın lütfen?"), ('steam.play', {'game': '730'}))
        self.assertEqual(game_intent("Steam'den 730'u açabilir misin?"), ('steam.play', {'game': '730'}))
        self.assertIsNone(game_intent("1. Steam'den CS2 aç"))
        self.assertEqual(application_intent("Brave tarayıcısını açar mısın?"), ('desktop.open', {'app': 'brave'}))
        self.assertEqual(recognize("YouTube'u açar mısın"), ('browser.youtube', {}))
        self.assertEqual(recognize("YouTube'a git"), ('browser.youtube', {}))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            apps = root / 'steamapps'
            (apps / 'common/Hades').mkdir(parents=True)
            (apps / 'common/Hades/Hades').write_text('fixture')
            (apps / 'appmanifest_1145360.acf').write_text('"AppState" { "appid" "1145360" "StateFlags" "4" "name" "Hades" "installdir" "Hades" }')
            lib = SteamLibrary([root])
            self.assertEqual(application_intent('Hadesi aç'), ('desktop.open', {'app': 'hadesi'}))
            self.assertEqual(lib.matches('hadesi')[0]['appid'], '1145360')

            desktop = Mock()
            desktop.match.return_value = ([], True)  # Fuzzy-only desktop match must still fall back to Steam!
            desktop.resolve.return_value = json.dumps({'id': 'steam.desktop', 'name': 'Steam', 'program': '/usr/bin/steam'})
            with patch('yaver_linux.actions.desktop.DesktopRegistry', return_value=desktop), \
                 patch('yaver_linux.actions.steam.SteamLibrary', return_value=lib):
                resolved = execute('desktop.resolve', {'app': 'hadesi'})
            self.assertIn('target', resolved)
            self.assertEqual(json.loads(resolved['target'])['game']['appid'], '1145360')

    def test_safe_auto_open_actions_describe_naturally_and_honor_evet_ac(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = Mock()
            reg.resolve.return_value = json.dumps({'id': 'brave.desktop', 'name': 'Brave', 'program': '/fixture/brave'})
            s = ActionService(root / 'runtime', worker=FakeJob(), registry=reg, launcher=Mock(return_value='Brave açıldı.'), presence=lambda: False)
            try:
                s.set_mode(Mode.ROOT)
                s.setAutoOpenAllowed(False)
                s.propose("YouTube'u aç")
                text = s.describe()
                self.assertIn('doğrudan açılması için izin', text)
                self.assertNotIn('Komut/uygulama önizlemesi', text)
            finally:
                s.close()

        target = json.dumps({'id': 'brave.desktop', 'name': 'Brave', 'program': '/fixture/brave'})
        with tempfile.TemporaryDirectory() as tmp:
            b = Controller(Path(tmp), auto_connect=False)
            b.preferences.values['spokenReplies'] = False
            b.setMode('Root')
            b.setAutoOpenApps(False)
            try:
                with patch.object(b.actions.registry, 'resolve', return_value=target), \
                     patch.object(b.actions, 'presence', return_value=True), \
                     patch.object(b.actions, 'launcher', return_value='Brave açıldı.') as launch:
                    self.assertTrue(b.sendMessage("YouTube'u aç"))
                    launch.assert_not_called()
                    self.assertTrue(b.sendMessage('Evet aç'))
                    launch.assert_called_once()
                    self.assertEqual(b.actions.state, 'Tamamlandı')
            finally:
                b.close()

    # --- Area 3: App Icon & Desktop Entry ---

    def test_desktop_installer(self):
        spec = importlib.util.spec_from_file_location('install_desktop_entry', ROOT / 'tools/install_desktop_entry.py')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as tmp:
            data_home = Path(tmp) / 'share'
            desktop_dst, icon_dst = mod.install_user_desktop(data_home=data_home, exec_path=Path('/usr/bin/python3'))
            self.assertTrue(desktop_dst.is_file())
            self.assertTrue(icon_dst.is_file())
            self.assertEqual(desktop_dst.stat().st_mode & 0o777, 0o600)
            self.assertEqual(icon_dst.stat().st_mode & 0o777, 0o600)
            self.assertGreater(icon_dst.stat().st_size, 100)
            text = desktop_dst.read_text(encoding='utf-8')
            self.assertIn('StartupWMClass=yaver-linux', text)
            self.assertIn('Icon=yaver-linux\n', text)  # tema adı (mutlak yol değil)
            self.assertIn('Exec="/usr/bin/python3" -m yaver_linux', text)

    # --- Area 4: Web Search Date Parsing, Multi-Post CachyOS, YouTube Subscribers & Inline Links ---

    def test_publication_dates_and_nav_time_filtering(self):
        self.assertEqual(publication_date('Wed, 15 Oct 2025 12:30:00 GMT'), '2025-10-15')
        self.assertEqual(publication_date('Sat Oct 18 2025 09:00:00 GMT+0000 (Coordinated Universal Time)'), '2025-10-18')
        self.assertEqual(publication_date('2099-01-01'), '')

        html = (
            '<html><body><nav><time datetime="2024-01-01">Old nav</time></nav>'
            '<article><time>2025-11-01</time><time datetime="2025-11-01T10:00:00Z"></time>'
            '<p>' + ('CachyOS release announcement details ' * 8) + '</p></article></body></html>'
        )
        def fetch(url):
            if url.endswith('/robots.txt'):
                return 404, {}, b''
            return 200, {'content-type': 'text/html'}, html.encode()

        page = read_page('https://cachyos.org/blog/2511-release/', fetch)
        self.assertEqual(page['published'], '2025-11-01')

    def test_cachyos_prefix_query_apple_exclusion_and_same_domain_newest_release(self):
        q = 'En güncel CachyOS sürümü nedir?'
        self.assertEqual(subject(q), ['cachyos'])
        self.assertEqual(search_query(q), 'CachyOS release site:cachyos.org/blog/')
        self.assertFalse(relevant(q, {'title': 'Apple iOS CachyOS guide', 'url': 'https://apple.com/ios', 'snippet': 'CachyOS'}))

        hits = [
            {'title': 'Blog Category', 'url': 'https://cachyos.org/blog/', 'snippet': 'CachyOS blog'},
            {'title': 'CachyOS October 2025 Release', 'url': 'https://cachyos.org/blog/2510-release/', 'snippet': 'CachyOS release'},
            {'title': 'CachyOS November 2025 Release', 'url': 'https://cachyos.org/blog/2511-release/', 'snippet': 'CachyOS release'},
        ]
        pages = {
            'https://cachyos.org/blog/': {'url': hits[0]['url'], 'title': 'Blog Category', 'text': 'CachyOS blog', 'published': '', 'retrieved': 'today', 'snippet_only': False},
            'https://cachyos.org/blog/2510-release/': {'url': hits[1]['url'], 'title': hits[1]['title'], 'text': 'CachyOS October release', 'published': '2025-10-15', 'retrieved': 'today', 'snippet_only': False},
            'https://cachyos.org/blog/2511-release/': {'url': hits[2]['url'], 'title': hits[2]['title'], 'text': 'CachyOS November release', 'published': '2025-11-05', 'retrieved': 'today', 'snippet_only': False},
        }
        res = research(q, '', api=lambda *_: hits, reader=lambda u: pages[u])
        self.assertTrue(res['evidence'])
        self.assertEqual(res['evidence'][0]['published'], '2025-11-05')
        self.assertEqual(res['evidence'][0]['url'], 'https://cachyos.org/blog/2511-release/')

    def test_youtube_channel_metadata_extraction_and_subscriber_verification(self):
        yt_html = (
            '<html><head><title>Yusuf İpek - YouTube</title>'
            '<meta property="og:title" content="Yusuf İpek">'
            '<meta name="description" content="Linux ve teknoloji kanalı">'
            '<script>var ytInitialData = {"header":{"c4TabbedHeaderRenderer":{"subscriberCountText":{"simpleText":"245 B abone"}}}};</script>'
            '</head><body><p>' + ('Yusuf Ipek YouTube channel video list ' * 5) + '</p></body></html>'
        )
        def fetch(url):
            if url.endswith('/robots.txt'):
                return 200, {'content-type': 'text/plain'}, b'User-agent: *\nAllow: /\n'
            return 200, {'content-type': 'text/html'}, yt_html.encode()

        page = read_page('https://www.youtube.com/@YusufIpek', fetch)
        self.assertTrue(page['untrusted'])
        self.assertIn('245 B abone', page['text'])
        res = research(
            "Yusuf İpek'in YouTube'da kaç abonesi var?", '',
            api=lambda *_: [{'title': 'Yusuf İpek - YouTube', 'url': 'https://www.youtube.com/@YusufIpek', 'snippet': 'Yusuf İpek kanalı'}],
            reader=lambda _: page,
        )
        self.assertEqual(len(res['evidence']), 1)
        self.assertIn('245 B abone', res['text'])

    # --- Area 5: Trivial Notes Rejection & Conversation History Bulk Delete ---

    def test_trivial_greetings_and_commands_rejected_from_permanent_memory(self):
        for phrase in ('Merhaba', 'Selam Yaver', 'Nasılsın', 'Teşekkürler', 'Steam aç', 'Disk kullanımını göster'):
            self.assertTrue(is_trivial_note(phrase), phrase)
        self.assertIsNone(remember_intent('Hatırla: Merhaba'))
        self.assertIsNone(remember_intent('Selam Yaver, unutma'))
        self.assertEqual(remember_intent('Yaver, CachyOS kullandığımı hatırla.'), 'CachyOS kullandığımı')

        with tempfile.TemporaryDirectory() as tmp:
            personal = Path(tmp) / 'personal'
            b = Controller(Path(tmp), memory_directory=personal, auto_connect=False)
            b.preferences.values['spokenReplies'] = False
            try:
                self.wait(lambda: b.memory.ready)
                b.memory.configure(True, True, False)
                self.wait(lambda: not b.memory.busy)
                self.assertTrue(b.sendMessage('Hatırla: Merhaba'))
                self.wait(lambda: not b.busy and not b.memory.busy)
                self.assertIn('kaydedilmez', b.messages[-1]['text'])
                self.assertEqual(b.memory.memoryCount, 0)
                store = MemoryStore(personal)
                try:
                    with self.assertRaises(MemoryError):
                        store.save_memory('Selam')
                finally:
                    store.close()
            finally:
                b.close()

    def test_clear_conversations_chat_flow_cancel_empty_and_preserves_memories(self):
        with tempfile.TemporaryDirectory() as tmp:
            personal = Path(tmp) / 'personal'
            b = Controller(Path(tmp), memory_directory=personal, auto_connect=False)
            b.preferences.values['spokenReplies'] = False
            try:
                self.wait(lambda: b.memory.ready)
                b.memory.configure(True, True, True)
                self.wait(lambda: not b.memory.busy)

                # Empty history does not create a fake row on query.
                self.assertTrue(b.sendMessage('Bütün konuşma geçmişini sil'))
                self.wait(lambda: not b.busy and not b.memory.busy)
                self.assertIn('Zaten kayıtlı konuşma geçmişi yok', b.messages[-1]['text'])
                self.assertEqual(b.memory.historyCount, 0)

                # Save 1 permanent note and 2 conversations.
                b.memory.saveMemory('', 'KDE Wayland kullanıyorum')
                b.memory.request({'op': 'append', 'conversation': 'c1', 'messages': [{'role': 'user', 'text': 'Selam', 'source': 'typed'}, {'role': 'assistant', 'text': 'Merhaba', 'source': 'typed'}]})
                b.memory.request({'op': 'append', 'conversation': 'c2', 'messages': [{'role': 'user', 'text': 'Hava nasıl', 'source': 'typed'}, {'role': 'assistant', 'text': 'Açık', 'source': 'typed'}]})
                self.wait(lambda: not b.memory.busy)
                self.assertEqual(b.memory.historyCount, 2)
                self.assertEqual(b.memory.memoryCount, 1)

                # Ask to clear history -> cancel with Hayır -> DB untouched.
                self.assertTrue(b.sendMessage('Bütün konuşma geçmişini sil'))
                self.wait(lambda: not b.busy and not b.memory.busy)
                self.assertIn('Toplam 2 kayıtlı konuşma geçmişi', b.messages[-1]['text'])
                self.assertTrue(b.sendMessage('Hayır'))
                self.wait(lambda: not b.busy and not b.memory.busy)
                self.assertIn('iptal edildi', b.messages[-1]['text'])
                self.assertEqual(b.memory.historyCount, 2)

                # Ask again -> confirm with Evet sil -> DB 0 convs & 0 msgs, note preserved.
                self.assertTrue(b.sendMessage('Bütün konuşma geçmişini sil'))
                self.wait(lambda: not b.busy and not b.memory.busy)
                self.assertTrue(b.sendMessage('Evet sil'))
                self.wait(lambda: not b.busy and not b.memory.busy)
                self.assertIn('veritabanında doğrulandı', b.messages[-1]['text'])
                self.assertEqual(b.memory.historyCount, 0)
                self.assertEqual(b.memory.conversations, [])
                self.assertEqual(b.memory.memoryCount, 1)
                self.assertEqual(b._live_context, [])

                store = MemoryStore(personal)
                try:
                    self.assertEqual(store.history_scope()['count'], 0)
                    self.assertEqual(store.history_scope()['messages'], 0)
                    self.assertEqual(len(store.memories()), 1)
                finally:
                    store.close()
            finally:
                b.close()

    def test_actual_history_delete_button_dialog_and_app_icon_ui(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / 'tests/fixtures/clear_history_ui.py')],
            cwd=ROOT, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, '')


if __name__ == '__main__':
    unittest.main()
