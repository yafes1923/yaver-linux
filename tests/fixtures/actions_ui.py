"""Actual QML/Controller, simulated desktop launch and read worker. No user apps."""
import json,os,sys,tempfile,traceback
from pathlib import Path
from unittest.mock import Mock,patch
ROOT=Path(__file__).resolve().parents[2];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
os.environ.update(PYTHONPATH=str(ROOT/'src'),QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QTimer,QUrl,QMetaObject,QObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from yaver_linux.controller import Controller
from yaver_linux.actions.controller import ActionService
from test_voice import FakeJob

QQuickStyle.setStyle('Basic');app=QGuiApplication([])
with tempfile.TemporaryDirectory() as runtime:
 os.environ['QML_DISK_CACHE_PATH']=runtime
 with patch('yaver_linux.audio.conversation.discover_models',return_value={}):backend=Controller(Path(runtime),auto_connect=False)
 backend.preferences.values['spokenReplies']=False
 backend.actions.close();job=FakeJob();registry=Mock();registry.resolve.return_value=json.dumps({'program':'/fixture/steam','fingerprint':'one'})
 launcher=Mock(return_value='Simüle uygulama başlatma isteği gönderildi')
 backend._actions=ActionService(Path(runtime)/'actions',backend,worker=job,registry=registry,launcher=launcher,presence=lambda:True)
 backend.actions.changed.connect(backend.stateChanged)
 engine=QQmlApplicationEngine();engine.rootContext().setContextProperty('backend',backend)
 engine.load(QUrl.fromLocalFile(str(ROOT/'src/yaver_linux/ui/Main.qml')));assert engine.rootObjects();window=engine.rootObjects()[0]
 report={}
 def control(name):return window.findChild(QQuickItem,name)
 def click(name):assert QMetaObject.invokeMethod(control(name),'clicked')
 def check():
  try:
   window.setProperty('page',0)
   assert window.property('settingsIndex')==list(window.property('pageKeys').toVariant()).index('settings') and control('tasksPage') is None and control('chatTaskActionCard') is not None
   assert backend.sendMessage("Steam'i aç")
   assert not job.requests and not control('executeAction').isEnabled()
   assert backend.messages[-1]['sources']==[] and backend.messages[-1]['images']==[]
   backend.setMode('Root');backend.actions.propose('Disk kullanımını göster');click('executeAction')
   assert backend.actions.busy and control('cancelAction').isEnabled()
   job.result.emit({'id':backend.actions.plan.id,'text':'Fixture disk sonucu'})
   assert backend.actions.output=='Fixture disk sonucu'
   backend.actions.propose('Disk kullanımını göster');click('executeAction');click('cancelAction')
   assert backend.actions.history[0]['state']=='İptal edildi'
   backend.actions.setDesktopAllowed(True);backend.actions.propose("Steam'i aç");click('approveAction')
   dialog=window.findChild(QObject,'actionConsent');assert dialog.property('visible');launcher.assert_not_called()
   QMetaObject.invokeMethod(dialog,'reject');assert backend.actions.history[0]['state']=='Reddedildi'
   backend.actions.propose("Steam'i aç");click('approveAction');backend.actions.propose("Brave'i aç")
   QMetaObject.invokeMethod(dialog,'accept');launcher.assert_not_called()
   click('approveAction');QMetaObject.invokeMethod(dialog,'accept');assert launcher.call_count==1
   backend.setMode('Root');backend.actions.propose('Snapshot 2 geri yükle')
   assert backend.actions.preview['riskNumber']==3 and not backend.actions.canExecute
   assert 'rollback' in control('actionCommand').property('text')
   assert not control('approveAction').isVisible()
   report.update(qml_loaded=True,advice_no_execution=True,read_complete_and_cancel=True,approval_reject=True,
                 stale_dialog_rejected=True,simulated_launch_once=True,root_restore_blocked=True,backup_menu_absent=True)
   out=ROOT/'.dev/control-phase';out.mkdir(parents=True,exist_ok=True);window.grabWindow().save(str(out/'tasks.png'))
   app.exit(0)
  except Exception:traceback.print_exc();app.exit(1)
 QTimer.singleShot(300,check);QTimer.singleShot(6000,lambda:app.exit(2));code=app.exec()
 delete(engine);backend.close();print(json.dumps(report));raise SystemExit(code)
