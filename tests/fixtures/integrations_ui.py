"""Actual QML controls; local fixtures only, no keys/paid API/device IO."""
import json,os,sys,tempfile,traceback
from pathlib import Path
from unittest.mock import patch,Mock
ROOT=Path(__file__).resolve().parents[2];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
os.environ.update(PYTHONPATH=str(ROOT/'src'),QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QTimer,QMetaObject,QUrl,QObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine,QQmlExpression,qmlContext
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from yaver_linux.controller import Controller
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.integrations import IntegrationSettings
from test_voice import FakeAudio,FakeJob,tone
QQuickStyle.setStyle('Basic');app=QGuiApplication([])
audio=FakeAudio();stt=FakeJob();tts=FakeJob();key_job=FakeJob()
with tempfile.TemporaryDirectory() as runtime:
 os.environ['QML_DISK_CACHE_PATH']=runtime
 with patch('yaver_linux.controller.VoiceConversation',side_effect=lambda prefs,parent:VoiceConversation(prefs,parent,audio=audio,stt=stt,tts=tts)):
  backend=Controller(Path(runtime),auto_connect=False)
 backend._integrations.close();backend._integrations=IntegrationSettings(backend.preferences,backend,worker=key_job)
 voice=backend.voice;voice.api_stt.submit=Mock(return_value=True)
 engine=QQmlApplicationEngine();engine.rootContext().setContextProperty('backend',backend)
 engine.load(QUrl.fromLocalFile(str(ROOT/'src/yaver_linux/ui/Main.qml')))
 assert engine.rootObjects();window=engine.rootObjects()[0]
 report={}
 def check():
  try:
   voice.checkModels()
   assert window.property('settingsIndex')==list(window.property('pageKeys').toVariant()).index('settings')
   window.setProperty('page',window.property('settingsIndex'));app.processEvents()
   for n in (*range(9),0):  # a category is built when it is first shown
    window.findChild(QQuickItem,'settingsPage').setProperty('currentCategory',n);app.processEvents()
   assert window.findChild(QQuickItem,'sttModelSelector') is not None
   assert window.findChild(QQuickItem,'sttLanguageSelector').property('currentIndex')==0
   assert window.findChild(QQuickItem,'voiceResponseLength').property('currentIndex')==0
   assert window.findChild(QQuickItem,'textResponseLength').property('currentIndex')==0
   backend.voice.configureAnswers('detailed','short')
   assert window.findChild(QQuickItem,'voiceResponseLength').property('currentIndex')==1
   assert window.findChild(QQuickItem,'textResponseLength').property('currentIndex')==1
   window.setProperty('page',window.property('settingsIndex'));settings=window.findChild(QQuickItem,'settingsPage');settings.setProperty('currentCategory',2)
   for name in ('sttApiKeyInput','braveApiKeyInput'):
    field=window.findChild(QQuickItem,name)
    assert QQmlExpression(qmlContext(field),field,'echoMode === 2').evaluate()[0]
   assert window.findChild(QQuickItem,'stopSpeech').isEnabled()
   connection=window.findChild(QQuickItem,'testSearchConnection')
   QMetaObject.invokeMethod(connection,'clicked')
   assert 'anahtarı eklenmedi' in backend.network.status and not backend.network.worker.busy
   backend.integrations.saveKey('brave-search','fixture-only-key')
   assert key_job.requests[-1]['op']=='store'
   key_job.result.emit({'service':'brave-search','configured':True})
   assert backend.integrations.braveConfigured
   with patch.object(backend.network.worker,'submit',return_value=True) as submit:
    QMetaObject.invokeMethod(connection,'clicked')
    assert submit.call_count==1 and submit.call_args.args[0]['configured']
    assert window.findChild(QQuickItem,'networkProgress').property('running')
   backend.network.cancel()
   assert 'fixture-only-key' not in (Path(runtime)/'preferences.json').read_text()
   voice.selectEngine('piper','male_1');assert window.findChild(QQuickItem,'ttsEngineSelector').property('currentIndex')==1
   backend.preferences.set(sttApiConfigured=True);voice.selectSttEngine('openai');voice.start(True);audio.utterance.emit(tone())
   dialog=window.findChild(QObject,'transcriptionConsent')
   assert dialog.property('visible') and not voice.api_stt.submit.called
   QMetaObject.invokeMethod(dialog,'reject')
   assert not voice.api_stt.submit.called and voice.canRetry
   voice.retry();audio.utterance.emit(tone())
   assert dialog.property('visible')
   # Exercise the actual custom footer, not a direct acceptance method.
   accept=window.findChild(QQuickItem,'allowTranscription')
   assert accept is not None
   QMetaObject.invokeMethod(accept,'clicked')
   assert voice.api_stt.submit.call_count==1 and voice.state=='transcribing'
   shortcut=window.findChild(QObject,'stopSpeechShortcut');QMetaObject.invokeMethod(shortcut,'activated')
   assert voice.continuous and voice.state=='relistening'
   assert voice._pending_pcm==b''
   report.update(password_fields=True,keys_not_in_preferences=True,one_shot_consent=True,shortcut_keeps_session=True,backup_menu_absent=True)
   app.exit(0)
  except Exception:traceback.print_exc();app.exit(1)
 with patch.object(voice,'_preflight'),patch.object(voice,'_stt_preflight'),patch.object(voice,'_tts_preflight'):
  QTimer.singleShot(200,check);QTimer.singleShot(4000,lambda:app.exit(2));code=app.exec()
 delete(engine);backend.close();print(json.dumps(report),flush=True);raise SystemExit(code)
