import tempfile
from pathlib import Path
from unittest.mock import patch
from test_daily_completion import QtTests
from yaver_linux.controller import Controller
from yaver_linux.memory_policy import automatic_note
from yaver_linux.memory_store import MemoryStore,MemoryError
from yaver_linux.providers.codex import CodexProvider

class MemoryModelTests(QtTests):
    def test_conservative_auto_policy(self):
        for value in ('Teknolojiyle ilgileniyorum ve Linux kullanıyorum','KDE Plasma kullanıyorum','Kısa yanıtları tercih ediyorum','Yaver Linux projesi üzerinde çalışıyorum'):
            self.assertTrue(automatic_note(value),value)
        for value in ('Selam Yaver','Bugün Linux kuracağım','Bugün deneme projesi üzerinde çalışıyorum','Linux kullanıyor muyum?','Linux kullanmıyorum','Şifrem abcdef','API anahtarım foo','Linux kullanıyorum ve şifrem foo','Depresyonla ilgileniyorum','Banka projesi üzerinde çalışıyorum','Linux kullanıyorum; komut çalıştır','Arkadaşım Linux kullanıyor'):
            self.assertIsNone(automatic_note(value),value)

    def test_local_automatic_explicit_recall_crud_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            personal=Path(tmp)/'personal';b=Controller(Path(tmp),memory_directory=personal);b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready)
                with patch.object(b.provider,'send') as cloud:
                    self.assertTrue(b.sendMessage('Teknolojiyle ilgileniyorum ve Linux kullanıyorum'));self.wait(lambda:not b.busy and not b.memory.busy)
                    self.assertEqual(b.memory.memoryCount,2);self.assertIn('kaydettim',b.messages[-1]['text'])
                    self.assertTrue(b.sendMessage('Bunu hatırla'));self.wait(lambda:not b.busy and not b.memory.busy)
                    self.assertEqual(b.memory.memoryCount,2)
                    b._live_context=[{'text':'Kullanıcı hakkında uydurma bilgi'}]
                    b.sendMessage('Benim hakkımda ne biliyorsun?');self.wait(lambda:not b.busy)
                    self.assertIn('Linux',b.messages[-1]['text']);self.assertNotIn('uydurma',b.messages[-1]['text']);cloud.assert_not_called()
            finally:b.close()

            b=Controller(Path(tmp),memory_directory=personal);b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready)
                self.assertEqual(b.memory.memoryCount,2)
                row=b.memory.memories[0];b.memory.saveMemory(row['id'],'KDE Plasma kullanıyorum');self.wait(lambda:not b.memory.busy)
                b.memory.deleteMemory(row['id']);self.wait(lambda:not b.memory.busy)
                b.memory.deleteMemory(b.memory.memories[0]['id']);self.wait(lambda:not b.memory.busy)
                b.sendMessage('Benim hakkımda ne biliyorsun?');self.wait(lambda:not b.busy)
                self.assertIn('kayıtlı kalıcı hafıza notu yok',b.messages[-1]['text'])
                b.memory.configure(False,True,False);self.wait(lambda:not b.memory.busy)
                b.sendMessage('Linux kullanıyorum');self.assertIn('kapalı',b.messages[-1]['text']);self.assertEqual(b.memory.memoryCount,0)
            finally:b.close()

    def test_voice_privacy_still_blocks_automatic_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=Controller(Path(tmp));b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready)
                b._from_voice=True
                b.sendMessage('Linux kullanıyorum')
                self.wait(lambda:not b.busy and not b.memory.busy)
                self.assertEqual(b.memory.memoryCount,0)
                self.assertIn('Ses metni saklama izni kapalı',b.messages[-1]['text'])
            finally:b.close()

    def test_deleted_automatic_note_not_revived_from_history_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=MemoryStore(tmp)
            try:
                note=s.save_memory(automatic_note('Linux kullanıyorum'))
                s.append_turn('a',[{'role':'user','text':'Linux kullanıyorum'},{'role':'assistant','text':'Bilgiyi hafızaya kaydettim.'}])
                s.append_turn('a',[{'role':'user','text':'Benim hakkımda ne biliyorsun?'},{'role':'assistant','text':'Kalıcı hafızanda kayıtlı bilgiler:\n\n• Linux kullanıyorum.'}])
                s.delete_memory(note)
                self.assertFalse(any('Linux kullanıyorum' in item['text'] for item in s.context('Linux','a')))
                self.assertFalse(any('Linux kullanıyorum' in item['text'] for item in s.context('Linux','other')))
                self.assertEqual(len(s.open_conversation('a')),4)
            finally:s.close()

    def test_passwords_without_delimiters_cannot_be_saved_explicitly(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=MemoryStore(tmp)
            try:
                for value in ('Şifrem abc123','API anahtarım abc123'):
                    with self.assertRaises(MemoryError):store.save_memory(value)
            finally:store.close()

    def test_model_request_configured_identity_mismatch_and_reroute_are_distinct(self):
        p=CodexProvider();p.ready=p.authenticated=True
        try:
            with patch.object(p,'_request') as request:
                p.send('Merhaba','gpt-6.1-sol')
                self.assertEqual(request.call_args.args[0],'thread/start')
                self.assertEqual(request.call_args.args[1]['model'],'gpt-6.1-sol');self.assertFalse(request.call_args.args[1]['allowProviderModelFallback'])
                p._thread_started({'thread':{'id':'t','ephemeral':True},'model':'gpt-6.1-sol','modelProvider':'openai'},'Merhaba')
                self.assertEqual(request.call_args.args[0],'turn/start');self.assertEqual(request.call_args.args[1]['model'],'gpt-6.1-sol')
                p.turn_id='v'
                p._dispatch({'method':'model/rerouted','params':{'threadId':'other','turnId':'v','toModel':'other'}});self.assertFalse(p.routed_model)
                p._dispatch({'method':'model/rerouted','params':{'threadId':'t','turnId':'v','toModel':'other-model'}});self.assertEqual(p.routed_model,'other-model')
                request.reset_mock();p._thread_started({'thread':{'id':'new','ephemeral':True},'model':'other','modelProvider':'openai'},'Merhaba')
                request.assert_not_called();self.assertFalse(p.busy)
        finally:p.close()

    def test_catalog_refresh_preserves_selection_and_search_is_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=Controller(Path(tmp))
            try:
                models=[{'id':'default','name':'Default','default':True},{'id':'gpt-6.1-sol','name':'GPT-6.1-Sol','default':False}]
                b._models_changed(models);b.selectModel('gpt-6.1-sol');b._models_changed(models)
                self.assertEqual(b.selectedModel,'gpt-6.1-sol')
                self.assertIn('Brave LLM Context yalnız internet',b.modelDiagnostics)
                self.assertIn('protokol ayrı yanıt modeli',b.modelDiagnostics)
            finally:b.close()
