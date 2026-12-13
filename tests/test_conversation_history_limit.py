"""Comprehensive tests for the 50-conversation history retention limit (with NO per-conversation message cap):
- 49, 50, and 51 conversation boundary scenarios
- 100+ messages inside a single conversation preserved verbatim on disk and on reopen
- Persistence across restart
- Active conversation protection (never evicted even if older than 50 others)
- Permanent cascade deletion of evicted conversation and all its messages from SQLite
- Long-term memories untouched by conversation pruning/deletion
- Empty new conversations (clearConversation) never evict stored chats
- Legacy >50 conversation databases safely pruned down to 50
- Corrupted database / read-only deletion failure rolls back atomically without partial writes or data loss
"""
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest

from yaver_linux.controller import Controller
from yaver_linux.memory_store import MemoryError, MemoryStore
from yaver_linux.presentation import message_html, message_sources


def _turn(user_text, assistant_text='Anlaşıldı.'):
    return [
        {'role': 'user', 'text': user_text, 'time': '12:00', 'status': '', 'source': 'typed', 'sources': []},
        {'role': 'assistant', 'text': assistant_text, 'time': '12:00', 'status': '', 'source': 'typed', 'sources': []},
    ]


def _wait(pred, timeout_ms=10000):
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline and not pred():
        QCoreApplication.processEvents()
        QTest.qWait(15)
    QCoreApplication.processEvents()
    return pred()


class ConversationHistory50LimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_wide_research_citations_stay_addressable_after_reopening_history(self):
        records = [dict(title=f'Kaynak {i}', url=f'https://news.example.org/article-{i}', provenance='page_read')
                   for i in range(1, 49)]
        turn = _turn('bu hafta dünyada ne olmuş', 'Son gelişme [Kaynak 48]')
        turn[1]['sources'] = records
        with tempfile.TemporaryDirectory() as folder:
            store = MemoryStore(folder)
            try:
                store.configure(enabled=True, history=True, voice=False)
                self.assertTrue(store.append_turn('wide-news', turn))
                reopened = store.open_conversation('wide-news')[1]
            finally:
                store.close()
        self.assertEqual(reopened['sources'], records)
        self.assertTrue(reopened['researchVerified'])
        self.assertEqual(message_sources(reopened), records)
        self.assertIn('href="https://news.example.org/article-48"',
                      message_html(reopened['text'], True, reopened['sources']))

    def test_49_50_51_conversations_evicts_oldest_from_disk_and_preserves_memories(self):
        with tempfile.TemporaryDirectory() as td:
            store = MemoryStore(td)
            try:
                store.configure(enabled=True, history=True, voice=False)
                mem_id = store.save_memory('CachyOS KDE Plasma kullanıyorum')

                # 1. 49 conversations -> all 49 kept
                for i in range(1, 50):
                    self.assertTrue(store.append_turn(f'chat-{i:03d}', _turn(f'Mesaj {i}', f'Yanıt {i}')))
                    self.assertEqual(store.last_pruned, [])
                self.assertEqual(store.history_scope()['count'], 49)

                # 2. 50th conversation -> all 50 kept, none evicted
                self.assertTrue(store.append_turn('chat-050', _turn('Mesaj 50', 'Yanıt 50')))
                self.assertEqual(store.last_pruned, [])
                self.assertEqual(store.history_scope()['count'], 50)
                self.assertEqual(len(store.conversations()), 50)

                # 3. 51st conversation -> oldest (chat-001) and ALL its messages permanently deleted from SQLite!
                self.assertTrue(store.append_turn('chat-051', _turn('Mesaj 51', 'Yanıt 51')))
                self.assertEqual(store.last_pruned, ['chat-001'])
                self.assertEqual(store.history_scope()['count'], 50)
                self.assertEqual(store.history_scope()['messages'], 100)  # 50 * 2 messages, 0 orphans!

                # Verify directly in SQLite that chat-001 and its messages are truly gone from disk
                self.assertIsNone(store.db.execute('SELECT id FROM conversations WHERE id=?', ('chat-001',)).fetchone())
                self.assertEqual(store.db.execute('SELECT count(*) FROM messages WHERE conversation=?', ('chat-001',)).fetchone()[0], 0)
                self.assertEqual(store.open_conversation('chat-001'), [])
                # Verify newest and 2nd oldest remain intact
                ids = [c['id'] for c in store.conversations()]
                self.assertIn('chat-051', ids)
                self.assertIn('chat-002', ids)
                self.assertNotIn('chat-001', ids)
                # Long-term memories MUST be completely untouched!
                mems = store.memories()
                self.assertEqual(len(mems), 1)
                self.assertEqual(mems[0]['id'], mem_id)
            finally:
                store.close()

            # 4. Restart persistence: fresh MemoryStore sees exact 50 conversations & 1 memory
            reopened = MemoryStore(td)
            try:
                self.assertEqual(reopened.history_scope()['count'], 50)
                self.assertEqual(len(reopened.conversations()), 50)
                self.assertEqual(reopened.open_conversation('chat-001'), [])
                self.assertEqual(len(reopened.open_conversation('chat-051')), 2)
                self.assertEqual(len(reopened.memories()), 1)
            finally:
                reopened.close()

    def test_single_conversation_supports_over_100_messages_without_truncation(self):
        with tempfile.TemporaryDirectory() as td:
            store = MemoryStore(td)
            try:
                store.configure(enabled=True, history=True, voice=False)
                # 65 turns = 130 messages in ONE conversation!
                for i in range(1, 66):
                    self.assertTrue(store.append_turn('long-chat', _turn(f'Soru #{i}', f'Cevap #{i}')))
                self.assertEqual(store.history_scope()['count'], 1)
                self.assertEqual(store.history_scope()['messages'], 130)
            finally:
                store.close()

            # Reopen after restart -> ALL 130 messages returned in exact chronological order!
            reopened = MemoryStore(td)
            try:
                msgs = reopened.open_conversation('long-chat')
                self.assertEqual(len(msgs), 130)
                self.assertEqual(msgs[0]['text'], 'Soru #1')
                self.assertEqual(msgs[1]['text'], 'Cevap #1')
                self.assertEqual(msgs[-2]['text'], 'Soru #65')
                self.assertEqual(msgs[-1]['text'], 'Cevap #65')
            finally:
                reopened.close()

    def test_active_conversation_is_never_evicted_even_when_oldest(self):
        with tempfile.TemporaryDirectory() as td:
            store = MemoryStore(td)
            try:
                store.configure(enabled=True, history=True, voice=False)
                # Create 50 conversations with explicit ascending timestamps
                for i in range(1, 51):
                    store.append_turn(f'c-{i:03d}', _turn(f'M{i}', f'A{i}'))
                    store.db.execute('UPDATE conversations SET updated=? WHERE id=?', (f'2026-11-22T10:00:{i:02d}+03:00', f'c-{i:03d}'))
                store.db.commit()

                # Suppose c-001 is the currently active conversation while a 51st chat c-051 is saved:
                # c-001 MUST be protected, so c-002 (oldest non-active) is evicted instead!
                store.append_turn('c-051', _turn('M51', 'A51'), active_id='c-001')
                self.assertEqual(store.last_pruned, ['c-002'])
                ids = {c['id'] for c in store.conversations()}
                self.assertEqual(len(ids), 50)
                self.assertIn('c-001', ids)
                self.assertIn('c-051', ids)
                self.assertNotIn('c-002', ids)
            finally:
                store.close()

    def test_legacy_db_with_over_50_conversations_prunes_safely_and_preserves_active(self):
        with tempfile.TemporaryDirectory() as td:
            store = MemoryStore(td)
            try:
                store.configure(enabled=True, history=True, voice=False)
                # Simulate a legacy database containing 58 conversations directly in SQLite
                with store.db:
                    for i in range(1, 59):
                        cid = f'legacy-{i:03d}'
                        store.db.execute('INSERT INTO conversations VALUES(?,?,?)', (cid, f'Eski {i}', f'2026-11-01T10:{i:02d}:00+03:00'))
                        store.db.execute(
                            'INSERT INTO messages(conversation,role,text,norm,stamp,status,source,sources) VALUES(?,?,?,?,?,?,?,?)',
                            (cid, 'user', f'Eski soru {i}', f'eski soru {i}', '10:00', '', 'typed', '[]'),
                        )
                self.assertEqual(store.history_scope()['count'], 58)
                pruned = store.prune_conversations(active_id='legacy-001')
                self.assertEqual(len(pruned), 8)
                self.assertNotIn('legacy-001', pruned)
                self.assertEqual(store.history_scope()['count'], 50)
                self.assertEqual(store.history_scope()['messages'], 50)
            finally:
                store.close()

    def test_empty_new_conversations_do_not_evict_existing_chats_and_delete_clears_context(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mem_dir = root / 'personal'
            store = MemoryStore(mem_dir)
            store.configure(enabled=False, history=True, voice=False)
            for i in range(1, 51):
                store.append_turn(f'chat-{i:03d}', _turn(f'Konu {i}', f'Yanıt {i}'))
            store.close()

            with patch('yaver_linux.audio.conversation.discover_models', return_value={}):
                c = Controller(root, auto_connect=False, memory_directory=mem_dir)
            try:
                self.assertTrue(_wait(lambda: c.memory.ready))
                self.assertEqual(c.memory.historyCount, 50)
                self.assertEqual(c.memory.maxConversations, 50)

                # Clicking "Yeni sohbet" repeatedly without sending a turn MUST NOT evict any stored chat!
                for _ in range(5):
                    c.clearConversation()
                QTest.qWait(50)
                self.assertEqual(c.memory.historyCount, 50)

                # Open chat-050, verify live context is populated, then delete it -> live context & temp refs cleared!
                self.assertTrue(_wait(lambda: not c.busy and not c.memory.busy))
                c.openConversation('chat-050')
                self.assertTrue(_wait(lambda: not c.busy and len(c.messages) == 2))
                self.assertTrue(len(c._live_context) > 0)
                c._action_messages['plan-old'] = ('chat-050', 1, 'turn-1')
                c._package_origin = ('chat-050', 1, 'turn-1')
                c.deleteConversation('chat-050')
                self.assertTrue(_wait(lambda: not c.memory.busy and c.memory.historyCount == 49))
                self.assertEqual(c._live_context, [])
                self.assertEqual(c.messages, [])
                self.assertNotIn('plan-old', c._action_messages)
                self.assertIsNone(c._package_origin)

                # Adding 2 more conversations (50th and 51st) prunes chat-001 and drops its stale action ref too
                c._action_messages['plan-evicted'] = ('chat-001', 1, 'turn-old')
                c._action_messages['plan-keep'] = ('chat-002', 1, 'turn-keep')
                c.memory.request({'op': 'append', 'conversation': 'chat-051', 'active_conversation': 'chat-051', 'messages': _turn('Q51', 'A51')})
                self.assertTrue(_wait(lambda: not c.memory.busy and c.memory.historyCount == 50))
                c.memory.request({'op': 'append', 'conversation': 'chat-052', 'active_conversation': 'chat-052', 'messages': _turn('Q52', 'A52')})
                self.assertTrue(_wait(lambda: not c.memory.busy and c.memory.historyCount == 50 and 'plan-evicted' not in c._action_messages))
                self.assertIn('plan-keep', c._action_messages)
                self.assertEqual(len(c.memory.conversations), 50)
                self.assertNotIn('chat-001', {row['id'] for row in c.memory.conversations})
            finally:
                c.close()

    def test_corrupted_db_and_write_failure_roll_back_cleanly_without_partial_state(self):
        # 1. Corrupted SQLite file is never wiped
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / 'memory.sqlite3'
            raw = b'corrupted-history-payload-keep-intact'
            db_path.write_bytes(raw)
            with self.assertRaises(sqlite3.DatabaseError):
                MemoryStore(td)
            self.assertEqual(db_path.read_bytes(), raw)

        # 2. Read-only / deletion failure during 51st append rolls back ENTIRE transaction atomically!
        with tempfile.TemporaryDirectory() as td:
            store = MemoryStore(td)
            try:
                store.configure(enabled=True, history=True, voice=False)
                for i in range(1, 51):
                    store.append_turn(f'chat-{i:03d}', _turn(f'Q{i}', f'A{i}'))
                store.db.execute('PRAGMA query_only=ON')
                with self.assertRaises(sqlite3.OperationalError):
                    store.append_turn('chat-051', _turn('Q51', 'A51'))
                store.db.execute('PRAGMA query_only=OFF')
                # Neither chat-051 nor partial deletion occurred!
                self.assertEqual(store.history_scope()['count'], 50)
                self.assertEqual(store.history_scope()['messages'], 100)
                self.assertIsNone(store.db.execute('SELECT id FROM conversations WHERE id=?', ('chat-051',)).fetchone())
                self.assertIsNotNone(store.db.execute('SELECT id FROM conversations WHERE id=?', ('chat-001',)).fetchone())
            finally:
                store.close()

    def test_memory_service_close_never_deadlocks_even_if_store_close_raises(self):
        from yaver_linux.memory import MemoryService
        with tempfile.TemporaryDirectory() as td:
            svc = MemoryService(td)
            self.assertTrue(_wait(lambda: svc.ready))
            orig_close = svc.worker.store.close
            def _boom():
                orig_close()
                raise sqlite3.ProgrammingError('simulated thread close error')
            svc.worker.store.close = _boom
            t0 = time.monotonic()
            svc.close()
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 2.5)
            self.assertFalse(svc.thread.isRunning())


if __name__ == '__main__':
    unittest.main()
