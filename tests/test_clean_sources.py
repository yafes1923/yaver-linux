import tempfile,subprocess,sys
from pathlib import Path
from unittest.mock import patch
from test_daily_completion import QtTests
from yaver_linux.controller import Controller
from yaver_linux.presentation import message_html,message_sources
from yaver_linux.memory_store import MemoryStore

def source(name):return {'title':name,'url':'https://example.org/'+name,'published':'2026-11-05','crawled':'2026-11-08T10:00:00+03:00','retrieved':'2026-11-08T11:00:00+03:00'}

class CleanSourcesTests(QtTests):
    def test_clean_body_keeps_essential_dates_and_uncertainty(self):
        raw='Brave LLM Context\nArama/veri kaynağı: Brave LLM Context\nBrave 5 Kasım 2026 tarihinde yayımlandı. [1]\nReferans kur tarihi: 2026-11-08.\nBilgi doğrulanamadı.\nKaynak: Frankfurter · Erişim: 2026-11-08\nTarama: 2026-11-08\n[Belge](https://example.org/a)'
        html=message_html(raw)
        for technical in ('Brave LLM Context','https://','[1]','Erişim:','Tarama:'):self.assertNotIn(technical,html)
        for needed in ('5 Kasım 2026','Referans kur tarihi: 2026-11-08','Bilgi doğrulanamadı'):self.assertIn(needed,html)
        self.assertIn('href=',message_html(raw,True))
        self.assertEqual(message_sources({'text':'https://invented.example.org','sources':[source('actual')]}),[source('actual')])
        self.assertEqual(message_sources({'text':'https://invented.example.org','sources':[]}),[])
        failed={'text':'Yeterli kanıt doğrulanamadı.','sources':[source('stale-candidate')],
                'researchOutcome':'insufficient','researchVerified':False}
        self.assertEqual(message_sources(failed),[])
        legacy_failed={'text':'Arama başarısız.','sources':[source('legacy-candidate')],'status':'Tamamlanamadı'}
        self.assertEqual(message_sources(legacy_failed),[])

    def test_source_phrases_select_latest_relevant_and_specific_older_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=Controller(Path(tmp))
            try:
                b._messages=[{'role':'user','text':'Brave sürümü?'},{'role':'assistant','text':'Brave yanıtı [1]','sources':[source('brave')]},{'role':'user','text':'Python sürümü?'},{'role':'assistant','text':'Python yanıtı [1]','sources':[source('python')]},{'role':'assistant','text':'Merhaba','sources':[]}]
                with patch.object(b.provider,'send') as cloud,patch.object(b.network,'search') as search:
                    for phrase in ('Kaynakları göster.','Bunu nereden öğrendin?','Hangi sitelerden baktın?','Linkleri ver.','Araştırma kaynaklarını yaz.'):
                        self.assertTrue(b.sendMessage(phrase));self.assertTrue(b.messages[3]['showSources']);self.assertFalse(b.messages[1]['showSources'])
                    for phrase in ('İlk cevabın kaynaklarını göster','1. yanıtın kaynaklarını göster','Brave hakkındaki cevabın kaynaklarını göster'):
                        b.sendMessage(phrase);self.assertTrue(b.messages[1]['showSources']);self.assertFalse(b.messages[3]['showSources'])
                    b._messages=[];b.messagesChanged.emit();b.sendMessage('Kaynakları göster');self.assertEqual(b.messages,[])
                    cloud.assert_not_called();search.assert_not_called()
            finally:b.close()

    def test_history_preserves_bound_sources_and_all_date_types_without_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=MemoryStore(Path(tmp));store.configure(True,True,True)
            for name in ('brave','python'):
                store.append_turn(name,[{'role':'user','text':name},{'role':'assistant','text':name+' [1]','sources':[source(name)]}])
            store.close();store=MemoryStore(Path(tmp))
            try:
                for name in ('brave','python'):
                    row=store.open_conversation(name)[-1];self.assertEqual(row['sources'],[source(name)]);self.assertNotIn('showSources',row)
            finally:store.close()

    def test_real_qml_source_visibility_and_new_questions(self):
        r=subprocess.run([sys.executable,str(Path(__file__).parent/'fixtures/clean_sources_ui.py')],capture_output=True,text=True,timeout=15)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
