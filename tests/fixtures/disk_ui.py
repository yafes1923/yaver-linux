import sys,os,tempfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path.cwd()/'src'));os.environ.update(QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtGui import QGuiApplication
from PySide6.QtCore import QTimer,QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from yaver_linux.controller import Controller
QQuickStyle.setStyle('Basic');app=QGuiApplication([])
with tempfile.TemporaryDirectory() as tmp:
 with patch('yaver_linux.audio.conversation.discover_models',return_value={}):b=Controller(Path(tmp),auto_connect=False)
 engine=QQmlApplicationEngine();engine.rootContext().setContextProperty('backend',b);engine.load(QUrl.fromLocalFile(str(Path('src/yaver_linux/ui/Main.qml').absolute())))
 b._messages=[{'role':'assistant','text':'Sistem depolaması','time':'12:00','status':'','disks':[{'title':'Sistem depolaması','totalGiB':927.5,'usedGiB':239.8,'freeGiB':687.8,'percent':25.9,'fstype':'btrfs','mountpoints':['/','/home'],'devices':['/dev/fixture']}],'sources':[]}];b.messagesChanged.emit()
 def check():
  try:
   root=engine.rootObjects()[0]
   def walk(item):
    yield item
    for c in item.childItems():yield from walk(c)
   items=list(walk(root.contentItem()));card=next(x for x in items if x.objectName()=='diskUsageCard')
   assert card.isVisible()
   progress=next(x for x in items if x.objectName()=='diskUsageProgress');assert abs(progress.property('value')-25.9)<.01
   details=next(x for x in items if x.objectName()=='diskMountDetails');assert not details.isVisible()
   from PySide6.QtCore import QMetaObject
   button=next(x for x in items if x.objectName()=='toggleDiskDetails');QMetaObject.invokeMethod(button,'clicked')
   assert details.isVisible() and '/home' in details.property('text')
   QMetaObject.invokeMethod(button,'clicked');assert not details.isVisible()
   out=Path('.dev/disk-policy');out.mkdir(parents=True,exist_ok=True);root.grabWindow().save(str(out/'disk-card.png'))
   print('Disk kartı, gerçek QML ilerleme çubuğu ve ayrıntılar doğrulandı.');app.exit(0)
  except Exception:
   import traceback;traceback.print_exc();app.exit(1)
 QTimer.singleShot(350,check);QTimer.singleShot(5000,lambda:app.exit(2));code=app.exec();delete(engine);b.close();raise SystemExit(code)
