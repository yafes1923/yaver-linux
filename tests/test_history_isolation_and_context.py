"""Work Package D realistic conversation history, restart context continuity,
cross-conversation isolation, and corrupted record resilience tests.
"""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest

from yaver_linux.controller import Controller
from yaver_linux.memory_store import MemoryError, MemoryStore


def _wait(pred, timeout_ms=4000):
    elapsed = 0
    while elapsed < timeout_ms and not pred():
        QTest.qWait(20)
        elapsed += 20
    return pred()


class HistoryIsolationAndContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_multi_topic_conversation_preserves_order_and_context_across_restart_even_when_long_memory_off(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mem_dir = root / 'personal'
            store = MemoryStore(mem_dir)
            # History ON, long-term cross-chat memory OFF -> strict per-chat continuity & isolation
            store.configure(enabled=False, history=True, voice=False)
            turns = [
                ('Linux çekirdeği nedir?', 'Linux çekirdeği donanım ile yazılım arasında kaynak yönetimi yapan temel katmandır.'),
                ('Btrfs alt birimleri nasıl çalışır?', 'Btrfs alt birimleri aynı havuz içinde bağımsız bağlanabilen dosya ağaçlarıdır.'),
                ('İlk sorduğum konu ile bunun farkı ne?', 'İlki çekirdek katmanı, ikincisi ise dosya sistemi düzeyinde depolama düzenidir.'),
                ('İkincisini snapshot ile nasıl kullanırız?', 'Snapper kök alt biriminin salt okunur anlık görüntüsünü alabilir.'),
            ]
            for u, a in turns:
                store.append_turn('chat-alpha', [
                    {'role': 'user', 'text': u, 'time': '11:00', 'status': '', 'source': 'typed', 'sources': []},
                    {'role': 'assistant', 'text': a, 'time': '11:00', 'status': '', 'source': 'typed', 'sources': []},
                ])
            # Separate private chat B that MUST NEVER leak into chat A!
            store.append_turn('chat-beta', [
                {'role': 'user', 'text': 'Bütçe planım 42000 TL ve gizli proje adı Orion.', 'time': '11:05', 'status': '', 'source': 'typed', 'sources': []},
                {'role': 'assistant', 'text': 'Orion bütçe planını not ettim.', 'time': '11:05', 'status': '', 'source': 'typed', 'sources': []},
            ])
            store.close()

            # Simulate fresh app restart
            with patch('yaver_linux.audio.conversation.discover_models', return_value={}):
                c = Controller(root, auto_connect=False, memory_directory=mem_dir)
            try:
                self.assertTrue(_wait(lambda: c.memory.ready))
                self.assertFalse(c.memory.enabled)
                self.assertTrue(c.memory.historyEnabled)

                opened_signal = []
                c.conversationOpened.connect(lambda: opened_signal.append(True))
                c.openConversation('chat-alpha')
                self.assertTrue(_wait(lambda: not c.busy and len(c.messages) == 8))
                self.assertEqual(len(opened_signal), 1)
                # Message order preserved verbatim
                self.assertEqual(c.messages[0]['text'], 'Linux çekirdeği nedir?')
                self.assertEqual(c.messages[-1]['text'], 'Snapper kök alt biriminin salt okunur anlık görüntüsünü alabilir.')

                # Send an indirect follow-up referencing the reopened chat -> model payload MUST contain chat-alpha context and NEVER chat-beta!
                c._authenticated_changed(True)
                c._models_changed([{'id': 'gpt-6.1-terra', 'name': 'GPT-6.1-Terra', 'default': True, 'inputModalities': ['text']}])
                captured = []
                with patch.object(c.provider, 'reset_conversation', return_value=True), \
                     patch.object(c.provider, 'send', side_effect=lambda text, model='', **kw: captured.append(text)):
                    self.assertTrue(c.sendMessage('Peki bunun /boot ile ilişkisi nedir?'))
                    self.assertEqual(len(captured), 1)
                    # Note: _deliver_model routed through _research.start -> verify research payload or live_context directly
                    live_blob = json.dumps(c._live_context, ensure_ascii=False)
                    self.assertIn('Btrfs alt birimleri', live_blob)
                    self.assertIn('Snapper', live_blob)
                    self.assertNotIn('Orion', live_blob)
                    self.assertNotIn('42000', live_blob)
                    c.cancelResponse()
            finally:
                c.close()

    def test_corrupted_sources_json_raises_clean_memory_error_without_deleting_database(self):
        with tempfile.TemporaryDirectory() as td:
            mem_dir = Path(td) / 'personal'
            store = MemoryStore(mem_dir)
            store.append_turn('chat-bad', [
                {'role': 'user', 'text': 'Merhaba', 'time': '11:00', 'status': '', 'source': 'typed', 'sources': []},
                {'role': 'assistant', 'text': 'Selam', 'time': '11:00', 'status': '', 'source': 'typed', 'sources': []},
            ])
            # Corrupt sources JSON directly in SQLite
            store.db.execute("UPDATE messages SET sources = '{broken-json' WHERE conversation = 'chat-bad'")
            store.db.commit()
            with self.assertRaises(MemoryError) as ctx:
                store.open_conversation('chat-bad')
            self.assertIn('biçimi geçersiz', str(ctx.exception))
            # Database file was NEVER wiped or deleted
            self.assertEqual(store.db.execute('SELECT count(*) FROM conversations').fetchone()[0], 1)
            store.close()

    def test_deleted_memory_is_not_revived_in_live_context_when_reopening_old_conversation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mem_dir = root / 'personal'
            store = MemoryStore(mem_dir)
            store.configure(enabled=True, history=True, voice=False)
            store.append_turn('chat-mem', [
                {'role': 'user', 'text': 'Bunu hatırla: gizli kodum alfa-99', 'time': '11:00', 'status': '', 'source': 'typed', 'sources': []},
                {'role': 'assistant', 'text': 'Hafızaya kaydettim:\n\n• gizli kodum alfa-99', 'time': '11:00', 'status': '', 'source': 'typed', 'sources': []},
                ][:2])
            store.close()

            with patch('yaver_linux.audio.conversation.discover_models', return_value={}):
                c = Controller(root, auto_connect=False, memory_directory=mem_dir)
            try:
                self.assertTrue(_wait(lambda: c.memory.ready))
                c.openConversation('chat-mem')
                self.assertTrue(_wait(lambda: not c.busy and len(c.messages) == 2))
                # Live context MUST NOT contain remember_intent / memory confirmation copy!
                self.assertEqual(c._live_context, [])
            finally:
                c.close()


if __name__ == '__main__':
    unittest.main()
