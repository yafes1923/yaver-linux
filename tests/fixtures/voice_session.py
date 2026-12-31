"""Real QML, Controller, memory and Codex protocol; audio engines are fixtures."""
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
os.environ['PYTHONPATH']=str(ROOT/'src')
if os.environ.get('YAVER_REAL_UI')!='1':
    os.environ.update(QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QTimer,QUrl,QMetaObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine,qmlRegisterType
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from yaver_linux.controller import Controller
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.memory_store import MemoryStore
from yaver_linux.preferences import Preferences
from yaver_linux.ui.holographic_face import HolographicFaceItem
from test_voice import FakeAudio,FakeJob,tone

QQuickStyle.setStyle('Basic')
app=QGuiApplication([])
audio,stt,tts=FakeAudio(),FakeJob(),FakeJob()
report={'cycles':0,'states':[],'context_reused':False,'overlap':False}
with tempfile.TemporaryDirectory(prefix='jarvis-five-voice-') as runtime:
    os.environ['QML_DISK_CACHE_PATH']=runtime
    prefs=Preferences(runtime)
    prefs.set(sttModel='fixture-stt',ttsModel='fixture-tts',spokenReplies=True)
    with patch('yaver_linux.controller.VoiceConversation',side_effect=lambda prefs,parent:VoiceConversation(prefs,parent,audio=audio,stt=stt,tts=tts)):
        controller=Controller(Path(runtime))
    voice=controller.voice
    qmlRegisterType(HolographicFaceItem,'YaverUi',1,0,'HolographicFace')
    engine=QQmlApplicationEngine()
    engine.rootContext().setContextProperty('backend',controller)
    engine.load(QUrl.fromLocalFile(str(ROOT/'src/yaver_linux/ui/Main.qml')))
    window=engine.rootObjects()[0]
    stage={'configured':False,'started':False,'next':'utterance','inspected':False}
    prompts=['Yaver, denetimde lacivert temayı sevdiğimi hatırla.',
             'Lacivert tema tercihim neydi?', 'Bir cümleyle cevapla.', 'Bir önceki soruyu hatırla mı?', 'Teşekkür ederim.']
    original_send=controller.provider.send

    def send(text,model=''):
        if 'explicit_memory' in text and 'lacivert' in text:
            report['context_reused']=True
        return original_send(text,model)
    controller.provider.send=send

    def state_changed():
        report['states'].append(voice.state)
        if voice.state in ('transcribing','thinking','synthesizing','speaking','relistening','error') and voice.microphoneActive:
            report['overlap']=True
    voice.changed.connect(state_changed)

    def finish():
        assert len(controller.messages)==10
        assert all(message.get('source')=='voice' for message in controller.messages)
        assert len(controller.memory.memories)==1
        assert report['context_reused'] and not report['overlap']
        assert audio.started==6 and voice.continuous and voice.microphoneActive
        voice._error('Denetim: ses aygıtı bağlantısı koptu.')
        assert voice.continuous and voice.canRetry and not voice.microphoneActive
        QTimer.singleShot(60,check_retry)

    def check_retry():
        retry=window.findChild(QQuickItem,'retryVoice')
        ptt=window.findChild(QQuickItem,'pushToTalk')
        assert retry.isVisible() and retry.isEnabled()
        assert ptt is None
        voice.cancelPushToTalk()
        assert voice.continuous
        QMetaObject.invokeMethod(retry,'clicked')
        assert voice.microphoneActive and voice.continuous
        button=window.findChild(QQuickItem,'voiceSessionToggle')
        QMetaObject.invokeMethod(button,'clicked')
        assert not voice.active and not voice.microphoneActive
        # Even a stranded PTT playback must retain an enabled stop control.
        voice.pressToTalk()
        voice.stopInput.emit()
        voice._set('speaking','Denetim: bas-konuş bitiş olayı kayıp')
        assert button.isEnabled() and button.property('text') == 'Sesi durdur'
        assert ptt is None
        QMetaObject.invokeMethod(button,'clicked')
        assert not voice.active and not voice.microphoneActive
        assert button.isEnabled() and ptt is None
        app.exit(0)

    def tick():
        if not controller.memory.ready or controller.memory.busy: return
        if not stage['configured']:
            controller.memory.configure(True,True,True)
            stage['configured']=True
            return
        if not controller.authenticated: return
        if not stage['started']:
            voice.start(True); stage['started']=True
        if stage['inspected']: return
        if report['cycles']==5:
            if voice.state=='listening' and not controller.busy:
                stage['inspected']=True; finish()
            return
        if voice.state=='listening' and stage['next']=='utterance':
            audio.pcm.emit(tone()+b'\0'*42000)
            assert voice.state=='transcribing'
            stage['next']='transcript'
        elif voice.state=='transcribing' and stage['next']=='transcript':
            stt.result.emit({'text':prompts[report['cycles']]})
            stage['next']='synthesis'
        elif voice.state=='synthesizing' and stage['next']=='synthesis':
            assert not voice.microphoneActive
            tts.result.emit({'pcm':base64.b64encode(tone()).decode(),'sampleRate':16000})
            assert voice.state=='speaking' and not audio.recording
            stage['next']='playback'
        elif voice.state=='speaking' and stage['next']=='playback':
            audio.playbackDone.emit()
            report['cycles']+=1
            stage['next']='utterance'

    def safe_tick():
        try: tick()
        except Exception:
            traceback.print_exc(); app.exit(1)

    fixture=Path(__file__).with_name('chat_server.py')
    with patch('yaver_linux.providers.codex.find_binary',return_value=Path(sys.executable)), \
         patch('yaver_linux.providers.codex.sandbox_command',side_effect=lambda binary,args:[sys.executable,str(fixture),*args]), \
         patch.object(voice,'_preflight'),patch.object(voice,'_stt_preflight'),patch.object(voice,'_tts_preflight'):
        controller.connectCodex()
        timer=QTimer();timer.setInterval(20);timer.timeout.connect(safe_tick);timer.start()
        QTimer.singleShot(12000,lambda:app.exit(2))
        code=app.exec();timer.stop()
        delete(engine);controller.close()
    store=MemoryStore(Path(runtime)/'personal')
    try:
        report['memory_after_reopen']=any('lacivert' in item.get('text','') for item in store.context('lacivert tema','another-conversation'))
        report['archived_voice_messages']=len(store.open_conversation(controller._conversation_id))
        assert report['memory_after_reopen'] and report['archived_voice_messages']==10
    finally: store.close()
    assert not report['overlap']
    print(json.dumps(report,ensure_ascii=False),flush=True)
    raise SystemExit(code)
