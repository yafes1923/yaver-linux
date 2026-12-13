"""Exact user-reported failures and profile updates, no real personal data."""
import tempfile
from pathlib import Path
from unittest.mock import patch
from test_daily_completion import QtTests
from yaver_linux.controller import Controller
from yaver_linux.memory_store import MemoryStore, remember_intent

FIRST='Teknolojiyle ilgileniyorum ve CachyOS KDE Plasma kullanıyorum.'
RECALL='Benim hakkımda neler hatırlıyorsun?'
FISH='Bundan sonra Linux komutlarını fish kabuğuna uygun ver. Bunu hatırla.'
EXPECTED={'İlgi alanı: Teknoloji.','İşletim sistemi: CachyOS (Linux).','Masaüstü ortamı: KDE Plasma.'}


class RealUsageMemoryTests(QtTests):
    def test_complete_remember_suffix(self):
        self.assertEqual(remember_intent(FISH),'Bundan sonra Linux komutlarını fish kabuğuna uygun ver')
        self.assertEqual(remember_intent('Linux kullanıyorum. Bunu hatırla.'),'Linux kullanıyorum')
        self.assertEqual(remember_intent('Bunu hatırla'),'Bunu')

    def test_equivalent_user_phrasings_share_fact_identity(self):
        from yaver_linux.memory_policy import extract_facts
        variants=(FIRST,'Ben teknolojiyle ilgileniyorum, CachyOS KDE Plasma kullanıyorum.',
                  "Teknolojiyle ilgileniyorum ve CachyOS'ta KDE Plasma kullanıyorum.",
                  'Teknolojiyle ilgileniyorum. İşletim sistemim CachyOS, masaüstü ortamım KDE Plasma.',
                  'Teknolojiyle ilgileniyorum ve CachyOS ve KDE Plasma kullanıyorum.')
        with tempfile.TemporaryDirectory() as tmp:
            s=MemoryStore(tmp)
            try:
                for text in variants:
                    with self.subTest(text=text):
                        self.assertEqual({f.text for f in extract_facts(text).facts},EXPECTED)
                        s.remember(text,automatic=True)
                        self.assertEqual({n['text'] for n in s.memories()},EXPECTED)
            finally:s.close()

    def test_shell_usage_and_command_preference_are_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=MemoryStore(tmp)
            try:
                s.remember('Terminal kabuğum fish',automatic=True)
                s.remember('Linux komutlarını bash kabuğuna uygun istiyorum',automatic=True)
                s.remember('Bundan sonra Linux komutlarını zsh kabuğuna uygun ver',automatic=True)
                self.assertEqual({n['text'] for n in s.memories()},
                    {'Terminal kabuğu: fish.','Komut tercihi: Linux komutları zsh kabuğuna uygun verilsin.'})
                self.assertTrue(any('zsh' in n['text'] for n in s.context('Dosyaları listelemeyi göster')))
                self.assertFalse(any('zsh' in n['text'] for n in s.context('Dünya tarihi hakkında konuşalım')))
                s.configure(False,True,False)
                self.assertEqual(s.context('Dosyaları listelemeyi göster'),[])
            finally:s.close()

    def test_exact_three_messages_are_local_separate_and_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=Controller(Path(tmp));b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready)
                with patch.object(b.provider,'send') as cloud:
                    for query in (FIRST,RECALL,FISH):
                        self.assertTrue(b.sendMessage(query));self.wait(lambda:not b.busy and not b.memory.busy)
                        if query==FIRST:self.assertEqual({n['text'] for n in b.memory.memories},EXPECTED)
                        if query==RECALL:
                            for fact in EXPECTED:self.assertIn(fact,b.messages[-1]['text'])
                            self.assertNotIn('fish',b.messages[-1]['text'])
                    cloud.assert_not_called()
                self.assertEqual(b.memory.memoryCount,4)
                self.assertIn('Komut tercihi: Linux komutları fish kabuğuna uygun verilsin.',{n['text'] for n in b.memory.memories})
                self.assertNotIn('. Bunu',str(b.memory.memories))
                b.sendMessage(FIRST);self.wait(lambda:not b.busy and not b.memory.busy)
                self.assertEqual(b.memory.memoryCount,4)
            finally:b.close()

    def test_scalar_update_and_ambiguous_values_do_not_accumulate_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=Controller(Path(tmp));b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready)
                for query in (FIRST,'Artık Ubuntu GNOME kullanıyorum.'):
                    b.sendMessage(query);self.wait(lambda:not b.busy and not b.memory.busy)
                texts={n['text'] for n in b.memory.memories}
                self.assertEqual(b.memory.memoryCount,3)
                self.assertIn('İşletim sistemi: Ubuntu (Linux).',texts)
                self.assertIn('Masaüstü ortamı: GNOME.',texts)
                self.assertFalse(any('CachyOS' in x or 'KDE' in x for x in texts))
                self.assertTrue(b.sendMessage('KDE Plasma veya GNOME kullanıyorum.'))
                self.wait(lambda:not b.busy and not b.memory.busy)
                self.assertEqual(texts,{n['text'] for n in b.memory.memories})
                self.assertIn('hangisini',b.messages[-1]['text'].casefold())
            finally:b.close()

    def test_disabled_sensitive_temporary_and_quoted_facts_are_not_automatic(self):
        from yaver_linux.memory_policy import automatic_note
        for text in ('Bugün CachyOS KDE Plasma deniyorum.','Linux kullanıyorum ve şifrem xyz.',
                     'Bir sitede "Linux kullanıyorum" yazıyor.','Asistan: Linux kullanıyorum.',
                     'Sağlık projesi üzerinde çalışıyorum.','KDE Plasma mı kullanıyorum?'):
            self.assertIsNone(automatic_note(text),text)
        with tempfile.TemporaryDirectory() as tmp:
            b=Controller(Path(tmp));b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready)
                b.memory.configure(False,True,False);self.wait(lambda:not b.memory.busy)
                b.sendMessage(FIRST)
                self.assertEqual(b.memory.memoryCount,0);self.assertIn('kapalı',b.messages[-1]['text'])
            finally:b.close()

    def test_restart_edit_delete_and_history_does_not_recreate_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=Controller(Path(tmp));b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready)
                b.sendMessage(FIRST);self.wait(lambda:not b.busy and not b.memory.busy)
                b.sendMessage(FISH);self.wait(lambda:not b.busy and not b.memory.busy)
                conversation=b.memory.conversations[0]['id']
            finally:b.close()

            b=Controller(Path(tmp));b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready)
                self.assertEqual(b.memory.memoryCount,4)
                row=next(x for x in b.memory.memories if x['text'].startswith('Komut tercihi:'))
                b.memory.saveMemory(row['id'],'Komut tercihi: Linux komutları zsh kabuğuna uygun verilsin.')
                self.wait(lambda:not b.memory.busy)
                b.memory.deleteMemory(row['id']);self.wait(lambda:not b.memory.busy)
                b.openConversation(conversation);self.wait(lambda:not b.busy and not b.memory.busy)
                b.sendMessage(RECALL);self.wait(lambda:not b.busy and not b.memory.busy)
                self.assertNotIn('fish',b.messages[-1]['text']);self.assertNotIn('zsh',b.messages[-1]['text'])
                s=MemoryStore(Path(tmp)/'personal')
                try:
                    self.assertFalse(any('fish' in x['text'] or 'zsh' in x['text'] for x in s.context('fish kabuğu',conversation)))
                    self.assertEqual(s.memory_scope()['count'],3)
                finally:s.close()
            finally:b.close()

    def test_profile_write_rolls_back_entire_batch_and_keeps_free_notes(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            s=MemoryStore(tmp)
            try:
                s.save_memory('Kullanıcının eski serbest notu')
                s.db.execute("CREATE TRIGGER reject_os BEFORE INSERT ON memories WHEN NEW.text LIKE 'İşletim sistemi:%' BEGIN SELECT RAISE(ABORT,'fixture'); END")
                with self.assertRaises(sqlite3.IntegrityError):s.remember(FIRST,automatic=True)
                self.assertEqual([n['text'] for n in s.memories()],['Kullanıcının eski serbest notu'])
            finally:s.close()

    def test_legacy_compound_update_retains_other_facts_and_linux_is_not_a_downgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=MemoryStore(tmp)
            try:
                s.save_memory(FIRST)
                free=s.save_memory('CachyOS kullanıyorum ve gelecekte belki başka bir sisteme geçerim')
                s.remember('Artık GNOME kullanıyorum',automatic=True)
                texts={n['text'] for n in s.memories()}
                self.assertIn('İlgi alanı: Teknoloji.',texts)
                self.assertIn('İşletim sistemi: CachyOS (Linux).',texts)
                self.assertIn('Masaüstü ortamı: GNOME.',texts)
                self.assertTrue(any(n['id']==free for n in s.memories()))
                s.remember('Linux kullanıyorum',automatic=True)
                self.assertEqual({n['text'] for n in s.memories()},texts)
            finally:s.close()
