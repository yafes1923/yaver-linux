"""Production single-step QML controls with a fake portal; no real permission."""
import json,os,sys,tempfile
os.environ.setdefault('YAVER_SKIP_SETUP_WIZARD','1')  # simulate an installed user; wizard has its own tests
from pathlib import Path
from unittest.mock import Mock,patch
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
if os.environ.get('YAVER_REAL_UI')!='1':os.environ.update(QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QTimer,QPointF,Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from yaver_linux import app as production
from yaver_linux.controller import Controller
from shiboken6 import isValid
temp=tempfile.TemporaryDirectory(prefix='jarvis-screen-consent-')
os.environ['XDG_DATA_HOME']=str(Path(temp.name)/'data')
b=app=window=None;stage=0;report={}
def walk(node):
 if not isValid(node):return
 yield node
 for child in node.childItems():yield from walk(child)
def item(name):return next(n for n in walk(window.contentItem()) if n.objectName()==name and n.isVisible())
def click(name):
 node=item(name);point=node.mapToScene(QPointF(node.width()/2,node.height()/2)).toPoint()
 QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,point)
def step():
 global stage,window
 try:
  if not b.memory.ready:QTimer.singleShot(50,step);return
  if stage==0:
   window=next(w for w in app.topLevelWindows() if w.title()=='Yaver Linux')
   b.setMode('Root');b.desktopTasks.portal.presence=lambda:True
   b.desktopTasks.portal.transport=Mock()
   assert 'bulut' in item('screenShareTool').property('sharingHelp')
   assert not any(n.objectName() in ('screenShareConsent','approveVisionSend') for n in walk(window.contentItem()))
   click('startScreenShare');assert b.screenPending
  elif stage==1:
   b.desktopTasks.portal.transport.begin.assert_called_once()
   assert not b.visionPending and not b.screenAutoAnalyze
   window.setProperty('page',window.property('settingsIndex'))
  elif stage==2:
   assert not any(n.objectName()=='stopScreenShare' and n.isVisible() for n in walk(window.contentItem()))
   assert b.screenPending
   window.setProperty('page',0)
   QTest.qWait(80)
   click('stopScreenShare');assert not b.screenPending and b._screen_auto_epoch is None
   window.setProperty('page',list(window.property('pageKeys').toVariant()).index('logs'))
  elif stage==3:
   assert not any(n.objectName() in ('requestPortal','startScreenShare') and n.isVisible() for n in walk(window.contentItem()))
   window.setProperty('page',0)
   QTest.qWait(80)
   click('startScreenShare');assert b.screenPending
  else:
   click('stopScreenShare');assert b._screen_auto_epoch is None
   report.update(one_step_start=True,cloud_notice=True,no_confirmation_dialog=True,stop_available_in_chat=True,permission_revoked=True)
   print(json.dumps(report));app.exit(0);return
  stage+=1;QTimer.singleShot(150,step)
 except Exception as error:print(type(error).__name__);app.exit(1)
def observe(*args,**kwargs):
 global b,app
 kwargs['auto_connect']=False;b=Controller(*args,**kwargs);app=QGuiApplication.instance()
 QTimer.singleShot(500,step);QTimer.singleShot(8000,lambda:app.exit(2));return b
run=production._run;sys.argv=[sys.argv[0]]
with patch('yaver_linux.controller.Controller',side_effect=observe),patch('yaver_linux.app._run',side_effect=lambda args,project,runtime:run(args,project,Path(temp.name))),patch('yaver_linux.audio.conversation.discover_models',return_value={}):code=production.main()
temp.cleanup();raise SystemExit(code)
