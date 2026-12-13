"""Real QML and parser, fake read-worker responses and launch. Never user apps."""
import os,sys,json,tempfile,traceback
from pathlib import Path
from unittest.mock import Mock,patch
root=Path(__file__).resolve().parents[2];sys.path.insert(0,str(root/'src'))
os.environ.update(QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QTimer,QUrl,QMetaObject,QObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from yaver_linux.controller import Controller
from yaver_linux.actions.desktop import DesktopRegistry
QQuickStyle.setStyle('Basic');app=QGuiApplication([])
with tempfile.TemporaryDirectory() as tmp:
 runtime=Path(tmp);apps=runtime/'apps';apps.mkdir();binary=runtime/'bin';binary.mkdir()
 for ident,program in [('one.desktop','paint'),('two.desktop','paint2')]:
  p=binary/program;p.write_text('fixture');p.chmod(0o700)
  (apps/ident).write_text('[Desktop Entry]\nType=Application\nName=Renk\nExec='+program+' --new-window %U\n')
 with patch('yaver_linux.audio.conversation.discover_models',return_value={}):b=Controller(runtime/'runtime',auto_connect=False)
 b.preferences.values['spokenReplies']=False;b.actions.registry=DesktopRegistry(apps,binary,os.getuid());launcher=Mock(return_value='Başlatma isteği gönderildi; pencere henüz doğrulanmadı.');b.actions.launcher=launcher;b.actions.presence=lambda:True
 def submit(data,**_):
  def result():
   try:value=b.actions.registry.resolution(data['params']['app']);b.actions.worker.result.emit(dict(value,id=data['id']))
   except Exception:b.actions.worker.failed.emit('Fixture çözümleme başarısız.')
  QTimer.singleShot(10,result);return True
 b.actions.worker.submit=submit
 engine=QQmlApplicationEngine();engine.rootContext().setContextProperty('backend',b);engine.load(QUrl.fromLocalFile(str(root/'src/yaver_linux/ui/Main.qml')));window=engine.rootObjects()[0]
 def item(name,kind=QQuickItem):return window.findChild(kind,name)
 def click(name):assert QMetaObject.invokeMethod(item(name),'clicked')
 def protect(fn):
  def run():
   try:fn()
   except Exception:traceback.print_exc();app.exit(1)
  return run
 def begin():
  window.setProperty('page',0);b.setMode('Root');b.setAutoOpenApps(True);b.actions.setDesktopAllowed(True);assert b.sendMessage('Renk aç');QTimer.singleShot(60,protect(select))
 def select():
  assert len(b.actions.applicationChoices)==2;assert item('applicationChoice').isVisible();launcher.assert_not_called()
  item('applicationChoice').setProperty('currentIndex',1);click('chooseApplication');QTimer.singleShot(60,protect(approve))
 def approve():
  assert b.actions.plan.params['app']=='two.desktop';assert launcher.call_count==1
  assert launcher.call_count==1;assert 'pencere henüz doğrulanmadı' in b.messages[-1]['text'];b.actions.approve();assert launcher.call_count==1
  b.setMode('Sadece Öneri');assert not b.actions.desktopAllowed
  print('QML uygulama seçimi / ayrı onay / tek başlatma simülasyonu geçti.');app.exit(0)
 QTimer.singleShot(350,protect(begin));QTimer.singleShot(6000,lambda:app.exit(2));code=app.exec();delete(engine);b.close();raise SystemExit(code)
