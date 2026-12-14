"""2026-12-14: 50 konuşma sınırında en eski konuşma kalıcı olarak siliniyordu (canlı kabulde sahibin iki eski
konuşması bu yüzden düştü). Artık sınırı aşan konuşmalar arşivlenir: listede görünmez, aramada bulunur,
açılabilir ve yeni mesajla yeniden etkinleşir. Model bağlamına yalnız ilgili geçmiş girer."""
import tempfile
import unittest

from yaver_linux.memory_store import MemoryStore


def _turn(user, assistant):
    return [{'role': 'user', 'text': user}, {'role': 'assistant', 'text': assistant}]


class ConversationArchiveTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.store = MemoryStore(self.td.name)
        self.addCleanup(self.store.close)
        self.store.configure(enabled=True, history=True, voice=False)

    def _fill(self, n):
        for i in range(1, n + 1):
            self.assertTrue(self.store.append_turn(f'chat-{i:03d}', _turn(f'Mesaj {i}', f'Yanıt {i}')))

    def test_over_limit_archives_instead_of_deleting(self):
        self._fill(51)
        self.assertEqual(self.store.last_pruned, ['chat-001'])
        ids = [c['id'] for c in self.store.conversations()]
        self.assertEqual(len(ids), 50)
        self.assertNotIn('chat-001', ids)
        self.assertEqual(len(self.store.open_conversation('chat-001')), 2)
        scope = self.store.history_scope()
        self.assertEqual((scope['count'], scope['active'], scope['archived'], scope['messages']), (51, 50, 1, 102))

    def test_archived_conversation_is_searchable_and_marked(self):
        self._fill(51)
        found = self.store.conversations('Mesaj 1')
        hit = [c for c in found if c['id'] == 'chat-001']
        self.assertEqual(len(hit), 1)
        self.assertTrue(hit[0]['archived'])
        self.assertFalse([c for c in found if c['id'] == 'chat-011'][0]['archived'])

    def test_new_message_reactivates_archived_conversation(self):
        self._fill(51)
        self.assertTrue(self.store.append_turn('chat-001', _turn('Devam edelim', 'Tamam')))
        ids = [c['id'] for c in self.store.conversations()]
        self.assertIn('chat-001', ids)
        self.assertEqual(len(ids), 50)
        self.assertEqual(self.store.history_scope()['archived'], 1)
        self.assertEqual(len(self.store.open_conversation('chat-001')), 4)

    def test_archive_survives_restart_and_clear_removes_everything(self):
        self._fill(52)
        self.store.close()
        again = MemoryStore(self.td.name)
        try:
            self.assertEqual(again.history_scope()['archived'], 2)
            self.assertEqual(len(again.conversations()), 50)
            again.clear_conversations(again.history_scope()['revision'])
            self.assertEqual(again.history_scope()['count'], 0)
        finally:
            again.close()
        self.store = MemoryStore(self.td.name)

    def test_related_history_needs_more_than_one_shared_word(self):
        self.store.append_turn('eski-a', _turn('Steam ücretsiz oyun takibi kur', 'Steam takibi kuruldu'))
        self.store.append_turn('eski-b', _turn('Bugün hava nasıl olacak', 'Hava güneşli'))
        ctx = self.store.context('Steam ücretsiz oyun listesini göster', 'yeni')
        texts = ' '.join(str(i.get('text') or '') for i in (ctx.get('items') if isinstance(ctx, dict) else ctx) or []
                         if isinstance(i, dict) and i.get('type') == 'related_history')
        self.assertIn('Steam', texts)
        ctx2 = self.store.context('Oyun hava durumu uygulaması', 'yeni2')
        texts2 = ' '.join(str(i.get('text') or '') for i in (ctx2.get('items') if isinstance(ctx2, dict) else ctx2) or []
                          if isinstance(i, dict) and i.get('type') == 'related_history')
        self.assertNotIn('Hava güneşli', texts2)


if __name__ == '__main__':
    unittest.main()
