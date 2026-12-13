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
 b._messages=[{'role':'assistant','text':'Palandöken\nBugün: 3–11°C','time':'12:00','status':'','weather':[{'summary':'Bugün: 3–11°C, parçalı bulutlu.'}],'sources':[{'title':'Open-Meteo','url':'https://open-meteo.com/en/docs'}],'showSources':False}];b.messagesChanged.emit()
 def check():
  try:
   root=engine.rootObjects()[0]
   def walk(item):
    yield item
    for c in item.childItems():yield from walk(c)
   items=list(walk(root.contentItem()));card=next(x for x in items if x.objectName()=='weatherCard')
   assert card.isVisible();text=next(x for x in items if x.objectName()=='forecastText');assert '3–11°C' in text.property('text')
   assert not any(x.isVisible() and x.objectName()=='sourceDetails' for x in items)
   print('QML hava kartı ve kapalı kaynak ayrıntıları doğrulandı.');app.exit(0)
  except Exception:
   import traceback;traceback.print_exc();app.exit(1)
 QTimer.singleShot(350,check);QTimer.singleShot(5000,lambda:app.exit(2));code=app.exec();delete(engine);b.close();raise SystemExit(code)
