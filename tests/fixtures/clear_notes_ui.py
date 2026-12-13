"""Real UI bulk-delete, isolated SQLite only. Set YAVER_REAL_UI=1 for Wayland."""
import os,sys,tempfile,traceback
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
if os.environ.get('YAVER_REAL_UI')!='1':os.environ.update(QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QTimer,QUrl,QObject,QMetaObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickItem
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from unittest.mock import patch
from yaver_linux.controller import Controller
from yaver_linux.memory_store import MemoryStore
QQuickStyle.setStyle('Basic');app=QGuiApplication([])
temporary=tempfile.TemporaryDirectory(prefix='jarvis-note-delete-test-');personal=Path(temporary.name)/'personal'
with patch('yaver_linux.audio.conversation.discover_models',return_value={}):b=Controller(Path(temporary.name),memory_directory=personal)
b.preferences.values['spokenReplies']=False
engine=QQmlApplicationEngine();engine.rootContext().setContextProperty('backend',b);engine.load(QUrl.fromLocalFile(str(ROOT/'src/yaver_linux/ui/Main.qml')))
stage=0
def step():
    global stage
    try:
        if not b.memory.ready or b.memory.busy:QTimer.singleShot(30,step);return
        window=engine.rootObjects()[0]
        def item(name,kind=QQuickItem):
            value=window.findChild(kind,name);assert value is not None,name;return value
        if stage==0:
            b.memory.configure(True,True,True);stage=1
        elif stage==1:
            b.memory.saveMemory('','Geçici test notu')
            b.memory.request({'op':'append','conversation':'fixture','messages':[{'role':'user','text':'Merhaba','source':'typed'},{'role':'assistant','text':'Selam','source':'typed'}]});stage=2
        elif stage==2:
            window.setProperty('page',window.property('settingsIndex'));item('settingsPage').setProperty('currentCategory',0);item('generalMemoryCard').setProperty('expanded',True)
            assert b.memory.memoryCount==1
            QMetaObject.invokeMethod(item('clearAllMemories'),'clicked');stage=3
        elif stage==3:
            assert b.memory.memoryCount==1 # opening is not deletion
            dialog=item('eraseAllMemoryDialog',QObject);assert dialog.property('visible')
            assert dialog.property('reviewedCount')==1
            QMetaObject.invokeMethod(item('confirmClearMemories'),'clicked');stage=4
        elif stage==4:
            assert b.memory.memoryCount==0 and b.memory.memories==[]
            store=MemoryStore(personal)
            try:assert store.memory_scope()['count']==0 and len(store.conversations())==1
            finally:store.close()
            b.memory.refresh();stage=5
        else:
            assert b.memory.memories==[];assert item('emptyMemory').isVisible()
            print('PASS: '+app.platformName()+'; confirmed UI deletion; SQLite empty; history preserved; refresh empty',flush=True)
            app.exit(0);return
        QTimer.singleShot(70,step)
    except Exception:traceback.print_exc();app.exit(1)
QTimer.singleShot(100,step);QTimer.singleShot(12000,lambda:app.exit(2))
code=app.exec();delete(engine);b.close();temporary.cleanup();raise SystemExit(code)
