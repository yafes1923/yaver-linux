"""Real keyless price through QML -> Controller -> network worker. No Codex/audio."""
import json,os,sys,tempfile,traceback
from pathlib import Path
from unittest.mock import Mock
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
os.environ.update(PYTHONPATH=str(ROOT/'src'),QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QTimer,QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from yaver_linux.controller import Controller
from yaver_linux.preferences import Preferences
QQuickStyle.setStyle('Basic');app=QGuiApplication([])
report={};done=False
with tempfile.TemporaryDirectory(prefix='jarvis-public-ui-') as runtime:
 os.environ['QML_DISK_CACHE_PATH']=runtime
 Preferences(runtime).set(spokenReplies=False,autoConnect=False)
 backend=Controller(Path(runtime),auto_connect=False)
 backend.provider.send=Mock(side_effect=AssertionError('Model generation is forbidden in this probe'))
 engine=QQmlApplicationEngine();engine.rootContext().setContextProperty('backend',backend)
 engine.load(QUrl.fromLocalFile(str(ROOT/'src/yaver_linux/ui/Main.qml')))
 assert engine.rootObjects()
 def begin():
  if not backend.memory.ready or backend.memory.busy:QTimer.singleShot(20,begin);return
  assert backend.sendMessage('Bitcoin fiyatı ne kadar?')
 def inspect():
  global done
  if done or backend.busy or len(backend.messages)<2:return
  done=True
  try:
   answer=backend.messages[-1]
   assert not answer['status'] and 'Coinbase' in answer['text'] and 'Veri zamanı:' in answer['text']
   assert answer['sources'][0]['data_time'] and not answer['sources'][0]['published']
   assert not backend.authenticated and not backend.provider.send.called
   assert not answer['showSources']
   backend.setSourcesVisible(1,True)
   report.update(success=True,provider='Coinbase Exchange',data_time=answer['sources'][0]['data_time'],
                 live_network=True,real_qml=True,codex_called=False,audio_opened=False,sources_toggle=True)
   def finish():
    engine.rootObjects()[0].grabWindow().save(str(ROOT/'.dev/nightly-2026-11-03/market-chat.png'))
    app.exit(0)
   QTimer.singleShot(250,finish)
  except Exception:traceback.print_exc();app.exit(1)
 backend.stateChanged.connect(inspect)
 QTimer.singleShot(0,begin);QTimer.singleShot(20000,lambda:app.exit(2));code=app.exec()
 delete(engine);backend.close()
 report['exit_code']=code
 (ROOT/'.dev/nightly-2026-11-03/market-ui-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
 print(json.dumps(report,ensure_ascii=False));raise SystemExit(code)
