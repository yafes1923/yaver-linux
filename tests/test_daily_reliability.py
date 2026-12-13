"""Phase 3.2 regressions. All writes use temporary personal data."""
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from test_daily_completion import QtTests
from test_voice import FakeAudio,FakeJob,tone
from yaver_linux.controller import Controller
from yaver_linux.actions.catalog import recognize
from yaver_linux.actions.desktop import DesktopRegistry
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.preferences import Preferences
from yaver_linux.memory_store import MemoryStore,MemoryError
from yaver_linux.actions.packages import PackageService

class ReliabilityTests(QtTests):
    def test_package_authorization_denial_and_cancel_are_distinct(self):
        for code,word in ((127,'reddedildi'),(126,'iptal'),(1,'doğrulanmadı')):
            service=PackageService(worker=FakeJob())
            try:
                service._busy=True;service._ended(code)
                self.assertIn(word,service.output);self.assertNotEqual(service.state,'Tamamlandı')
            finally:service.close()

    def test_greetings_are_history_only_never_implicit_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=Controller(Path(tmp),memory_directory=Path(tmp)/'personal');b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready)
                b.memory.configure(True,True,True);self.wait(lambda:not b.memory.busy)
                b._authenticated=True
                def answer(*args):
                    b._messages[b._assistant_index]['text']='Merhaba';b._completed('completed')
                with patch.object(b,'_deliver_model',side_effect=answer):
                    for greeting in ('Selam Yaver','Nasılsın?'):
                        self.assertTrue(b.sendMessage(greeting));self.wait(lambda:not b.busy and not b.memory.busy)
                self.assertEqual(b.memory.memoryCount,0);self.assertTrue(b.memory.conversations)
            finally:b.close()

    def test_user_brave_pwa_requires_installed_id_and_rejects_extra_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp);apps=home/'.local/share/applications';apps.mkdir(parents=True)
            binary=home/'bin/brave';binary.parent.mkdir();binary.write_text('fixture');binary.chmod(0o700)
            identity='a'*32;resource=home/'.config/BraveSoftware/Brave-Browser/Default/Web Applications/Manifest Resources'/identity;resource.mkdir(parents=True)
            desktop=apps/'brave-fixture.desktop'
            def write(extra=''):
                desktop.write_text('[Desktop Entry]\nType=Application\nName=WhatsApp Web\nExec='+str(binary)+' --profile-directory=Default --app-id='+identity+extra+'\n')
                desktop.chmod(0o600)
            write()
            with patch.object(Path,'home',return_value=home):
                registry=DesktopRegistry(apps,binary_root=binary.parent,owner=os.getuid())
                self.assertIn('target',registry.resolution('whatsapp'))
                self.assertNotIn('brave',registry.discover()[0]['aliases'])
                write(' --load-extension=/tmp/unsafe')
                self.assertFalse(registry.discover()[0]['launchable'])
                write();resource.rmdir();self.assertFalse(registry.discover()[0]['launchable'])

    def test_root_stays_selected_on_elapsed_timer_focus_loss_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=Controller(Path(tmp),memory_directory=Path(tmp)/'personal')
            try:
                b.setMode('Root');self.assertFalse(b.root_timeout.isActive())
                b.root_timeout.timeout.emit();b.reset_root()
                self.assertEqual(b.mode,'Root')
                self.assertEqual(Preferences(tmp).values['selectedMode'],'Root')
                b.setMode('Root');self.assertEqual(b.mode,'Root')
            finally:b.close()

    def test_shared_safe_normalization_and_diagnostics(self):
        for phrase in ('Steam aç','S. T. E. A. M. aç','stim aç'):
            self.assertEqual(recognize(phrase),('desktop.open',{'app':'steam'}))
        self.assertEqual(recognize('Dolfin aç'),('desktop.open',{'app':'dolphin'}))
        self.assertEqual(recognize('Sistemi tara'),('system.slowness',{}))
        self.assertEqual(recognize('RAM kullanımım nasıl?'),('system.metrics',{}))
        self.assertNotEqual(recognize('steam; rm aç'),('desktop.open',{'app':'steam'}))

    def test_voice_and_typed_use_same_resolver_and_yes_does_not_duplicate(self):
        for voice in (False,True):
            with tempfile.TemporaryDirectory() as tmp:
                b=Controller(Path(tmp),memory_directory=Path(tmp)/'personal');b.preferences.values['spokenReplies']=False;b.setMode('Root');b.setAutoOpenApps(True)
                try:
                    with patch.object(b.actions.worker,'submit',return_value=True) as submit,patch.object(b.actions.registry,'verify'),patch.object(b.actions,'presence',return_value=True),patch.object(b.actions,'launcher',return_value='İstek iletildi.') as launch:
                        b._voice_message('S. T. E. A. M. aç') if voice else b.sendMessage('Steam aç')
                        self.assertEqual(submit.call_args.args[0]['params'],{'app':'steam'})
                        b.actions.worker.result.emit({'id':b.actions.request_id,'target':json.dumps({'id':'steam.desktop','name':'Steam','program':'/fixture/steam'})})
                        self.assertTrue(b.sendMessage('Evet, aç'));launch.assert_called_once()
                        self.assertIn('tekrar başlatmadım',b.messages[-1]['text'])
                finally:b.close()

    def test_root_dolphin_followup_executes_only_the_pending_open_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=Controller(Path(tmp),memory_directory=Path(tmp)/'personal');b.preferences.values['spokenReplies']=False;b.setMode('Root');b.setAutoOpenApps(False)
            try:
                with patch.object(b.actions.worker,'submit',return_value=True),patch.object(b.actions.registry,'verify'),patch.object(b.actions,'presence',return_value=True),patch.object(b.actions,'launcher',return_value='İstek iletildi.') as launch:
                    b.sendMessage('Dolphin aç')
                    b.actions.worker.result.emit({'id':b.actions.request_id,'target':json.dumps({'id':'org.kde.dolphin.desktop','name':'Dolphin','program':'/fixture/dolphin'})})
                    launch.assert_not_called()
                    b.sendMessage('Evet aç');launch.assert_called_once()
                    self.assertFalse(b.busy)
            finally:b.close()

    def test_confirmed_bulk_delete_preserves_history_and_rejects_stale_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=MemoryStore(Path(tmp));store.configure(True,True,True)
            store.save_memory('Tercihim KDE');scope=store.memory_scope()
            store.save_memory('Yeni not')
            with self.assertRaises(MemoryError):store.clear_memories(scope['revision'])
            store.append_turn('fixture',[{'role':'user','text':'Selam Yaver','source':'typed'},{'role':'assistant','text':'Merhaba','source':'typed'}])
            store.clear_memories(store.memory_scope()['revision'])
            self.assertEqual(store.memories(),[]);self.assertEqual(len(store.conversations()),1);store.close()

    def test_bulk_delete_chat_requires_confirmation_and_refreshes_ui(self):
        with tempfile.TemporaryDirectory() as tmp:
            b=Controller(Path(tmp),memory_directory=Path(tmp)/'personal');b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready)
                b.memory.configure(True,True,True);self.wait(lambda:not b.memory.busy)
                b.memory.saveMemory('','KDE kullanıyorum');self.wait(lambda:not b.memory.busy)
                self.assertTrue(b.sendMessage('Bütün hafıza notlarını sil'))
                self.assertEqual(b.memory.memoryCount,1)
                self.assertIn('1 kalıcı',b.messages[-1]['text'])
                self.assertTrue(b.sendMessage('Evet sil'));self.wait(lambda:not b.busy)
                self.assertEqual(b.memory.memoryCount,0);self.assertEqual(b.memory.memories,[])
                self.assertIn('doğrulandı',b.messages[-1]['text'])
            finally:b.close()

    def test_voice_transient_device_recovery_is_bounded_without_replaying_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs=Preferences(tmp);prefs.set(spokenReplies=False)
            audio=FakeAudio();voice=VoiceConversation(prefs,audio=audio,stt=FakeJob(),tts=FakeJob())
            messages=[];voice.message.connect(messages.append)
            try:
                with patch.object(voice,'_preflight'):
                    voice.start(True);audio.pcm.emit(tone()+b'\0'*40000)
                    voice.stt.result.emit({'text':'Steam aç'});self.assertEqual(messages,['Steam aç'])
                    voice.reply('',False);self.wait(lambda:voice.microphoneActive)
                    self.assertTrue(voice.microphoneActive);self.assertEqual(voice.transcript,'Steam aç')
                    for _ in range(4):
                        voice._error('Ses aygıtı bağlantısı kesildi');voice.recovery_timer.stop();voice._recover_audio()
                        self.assertTrue(voice.microphoneActive)
                    voice._error('Ses aygıtı bağlantısı kesildi')
                    self.assertFalse(voice.recovery_timer.isActive());self.assertTrue(voice.canRetry)
                    self.assertEqual(messages,['Steam aç']);voice.stop();voice._recover_audio();self.assertFalse(voice.active)
            finally:voice.close()
