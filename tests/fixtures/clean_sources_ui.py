"""Actual QML/controller/history, fixture network responses; optional native UI."""
import os,sys,tempfile,traceback,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
if os.environ.get('YAVER_REAL_UI')!='1':os.environ.update(QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QTimer,QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtQml import QQmlApplicationEngine
from shiboken6 import delete,isValid
from unittest.mock import patch
from yaver_linux.controller import Controller
QQuickStyle.setStyle('Basic');app=QGuiApplication([])
temp=tempfile.TemporaryDirectory(prefix='jarvis-clean-sources-')
with patch('yaver_linux.audio.conversation.discover_models',return_value={}):b=Controller(Path(temp.name))
b.preferences.values['spokenReplies']=False;b._authenticated=True
b.provider.reset_conversation=lambda:True
b.provider.send=lambda *a,**k:(_ for _ in ()).throw(AssertionError('No model calls allowed'))
b.network.worker.submit=lambda *a,**k:True
engine=QQmlApplicationEngine();engine.rootContext().setContextProperty('backend',b);engine.load(QUrl.fromLocalFile(str(ROOT/'src/yaver_linux/ui/Main.qml')))
window=engine.rootObjects()[0]
content=window.contentItem()
stage=0;conversation=''
def walk(item):
    if not isValid(item):return
    yield item
    for child in item.childItems():yield from walk(child)
def visible():return [x for x in walk(content) if isValid(x) and x.isVisible()]
def check_clean():
    nodes=visible()
    assert not any(x.objectName() in ('sourceLink','sourceDetails','inlineSourceLink','toggleSources','searchProviderDetails') for x in nodes)
    texts=[x.property('text') for x in nodes if x.objectName()=='messageText']
    assert texts and all('[1]' not in t and 'https://' not in t and 'Brave LLM Context' not in t for t in texts),(texts,[x.objectName() for x in nodes if x.objectName()],b.messages)
def answer(name):
    query=name+' en güncel sürümü nedir?'
    assert b.sendMessage(query)
    url={'Brave':'https://brave.com/latest/','Python':'https://www.python.org/downloads/'}[name]
    b.network.worker.result.emit(dict(text=name+' kararlı sürümü 5 Kasım 2026 tarihinde yayımlandı. [1]',sources=[{'title':name,'url':url,'published':'2026-11-05','crawled':'2026-11-08T10:00:00+03:00','retrieved':'2026-11-08T11:00:00+03:00'}],provider='Brave LLM Context',**b.network._request_context))
def step():
    global stage,conversation
    try:
        if not b.memory.ready or b.memory.busy or b.busy:QTimer.singleShot(30,step);return
        if stage==0:b.memory.configure(True,True,True)
        elif stage==1:conversation=b._conversation_id;answer('Brave')
        elif stage==2:
            check_clean()
            output=os.environ.get('YAVER_UI_OUTPUT')
            if output:window.grabWindow().save(output.replace('.png','-clean.png'))
            assert b.sendMessage('Bunu nereden öğrendin?')
        elif stage==3:
            details=[x.property('text') for x in visible() if x.objectName()=='sourceDetails'];assert len(details)==1 and 'brave.com' in details[0]
            answer('Python')
        elif stage==4:
            assert not b.messages[-1].get('showSources');check_clean()
            b.sendMessage('İlk cevabın kaynaklarını göster')
        elif stage==5:
            details=[x.property('text') for x in visible() if x.objectName()=='sourceDetails'];assert len(details)==1 and 'brave.com' in details[0]
            b.clearConversation();b.sendMessage('Kaynakları göster');assert b.messages==[]
            b.openConversation(conversation)
        elif stage==6:
            assert len(b.messages)==4;check_clean();b.sendMessage('2. cevabın kaynaklarını göster')
        else:
            details=[x.property('text') for x in visible() if x.objectName()=='sourceDetails'];assert len(details)==1 and 'python.org' in details[0] and 'Tarama:' in details[0]
            output=os.environ.get('YAVER_UI_OUTPUT')
            if output:window.grabWindow().save(output)
            print('PASS '+app.platformName()+': clean default, requested real stored links, older answer, new chat isolation, history reopen with crawled date; fixture network only',flush=True)
            app.exit(0);return
        stage+=1;QTimer.singleShot(100,step)
    except Exception:traceback.print_exc();app.exit(1)
QTimer.singleShot(100,step);QTimer.singleShot(12000,lambda:app.exit(2))
code=app.exec();delete(engine);b.close();temp.cleanup();raise SystemExit(code)
