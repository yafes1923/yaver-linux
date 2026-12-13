"""Native QML memory acceptance on temporary data; opt-in existing-account probe.

No credentials or chat payloads are printed. Live mode sends one minimal turn
through the existing ChatGPT subscription, never a separately billed API.
"""
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import traceback
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
if os.environ.get('YAVER_REAL_UI')!='1':
    os.environ.update(QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QTimer,QUrl,QMetaObject,Q_ARG
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete,isValid
from yaver_linux.controller import Controller

QQuickStyle.setStyle('Basic')
app=QGuiApplication([])
app.setQuitOnLastWindowClosed(False)
temp=tempfile.TemporaryDirectory(prefix='jarvis-memory-model-ui-')
directory=Path(temp.name)
live=os.environ.get('YAVER_LIVE_MODEL')=='1'
output=Path(os.environ.get('YAVER_UI_DIR','/tmp/jarvis-memory-model-ui'))
output.mkdir(parents=True,exist_ok=True)
results={'platform':app.platformName(),'live_model':live,'checks':[],'requests':[]}
b=engine=window=content=None
stage=0

def start():
    global b,engine,window,content
    with patch('yaver_linux.audio.conversation.discover_models',return_value={}):
        b=Controller(directory,memory_directory=directory/'personal')
    b.preferences.values['spokenReplies']=False
    engine=QQmlApplicationEngine()
    engine.rootContext().setContextProperty('backend',b)
    engine.load(QUrl.fromLocalFile(str(ROOT/'src/yaver_linux/ui/Main.qml')))
    window=engine.rootObjects()[0]
    content=window.contentItem()

def walk(node):
    if not isValid(node):return
    yield node
    for child in node.childItems():yield from walk(child)

def item(name):
    nodes=[x for x in walk(content) if isValid(x) and x.objectName()==name]
    assert nodes,name
    return next((x for x in nodes if x.isVisible()),nodes[0])

def click(name):
    node=item(name)
    assert node.property('enabled'),name
    assert QMetaObject.invokeMethod(node,'clicked'),name

def message(text):
    window.setProperty('page',0)
    item('messageComposer').setProperty('text',text)
    click('sendMessageButton')

def database_count():
    db=sqlite3.connect('file:'+str(directory/'personal/memory.sqlite3')+'?mode=ro',uri=True)
    try:return db.execute('SELECT count(*) FROM memories').fetchone()[0]
    finally:db.close()

def select_model():
    combo=item('chatModelSelector')
    index=next(i for i,m in enumerate(b.models) if m['id']=='gpt-6.1-sol')
    combo.setProperty('currentIndex',index)
    assert QMetaObject.invokeMethod(combo,'activated',Q_ARG(int,index))
    assert b.selectedModel=='gpt-6.1-sol'
    assert combo.property('currentValue')=='gpt-6.1-sol'
    results['checks'].append('qml_model_selection')

def finish(code):
    results['stage']=stage
    (output/'result.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
    print(json.dumps(results,ensure_ascii=False),flush=True)
    app.exit(code)

def step():
    global stage
    try:
        if not b.memory.ready or b.memory.busy or b.busy:
            QTimer.singleShot(40,step);return
        if stage==0:message('Teknolojiyle ilgileniyorum ve Linux kullanıyorum')
        elif stage==1:
            assert b.memory.memoryCount==database_count()==2
            assert 'kaydettim' in b.messages[-1]['text']
            results['checks'].append('automatic_save_confirmed_sqlite')
            message('Bunu hatırla')
        elif stage==2:
            assert b.memory.memoryCount==2
            results['checks'].append('explicit_reference_deduplicated')
            message('Bunu hatırla: KDE Plasma kullanıyorum')
        elif stage==3:
            assert b.memory.memoryCount==database_count()==3
            message('Benim hakkımda ne biliyorsun?')
        elif stage==4:
            assert 'Linux' in b.messages[-1]['text'] and 'KDE Plasma' in b.messages[-1]['text']
            results['checks'].append('recall_saved_notes_only')
            window.grabWindow().save(str(output/'memory-chat.png'))
            delete(engine);b.close();start()
        elif stage==5:
            assert b.memory.memoryCount==database_count()==3
            results['checks'].append('controller_window_restart_persistence')
            window.setProperty('page',window.property('settingsIndex'))
            item('settingsPage').setProperty('currentCategory',0)
            item('generalMemoryCard').setProperty('expanded',True)
        elif stage==6:
            assert item('memoryList').property('count')==3
            click('editMemory')
            assert item('memoryEditor').property('memoryId')
            item('memoryEditor').setProperty('text','Kısa yanıtları tercih ediyorum')
            click('saveMemory')
        elif stage==7:
            assert any(r['text']=='Kısa yanıtları tercih ediyorum' for r in b.memory.memories)
            results['checks'].append('qml_edit_saved')
            window.grabWindow().save(str(output/'memory-settings.png'))
            click('deleteMemory')
        elif stage==8:
            assert b.memory.memoryCount==3
            click('confirmDeleteMemory')
        elif stage==9:
            assert b.memory.memoryCount==database_count()==2
            results['checks'].append('qml_single_delete_confirmed_sqlite')
            click('clearAllMemories')
        elif stage==10:
            assert b.memory.memoryCount==2
            click('confirmClearMemories')
        elif stage==11:
            assert b.memory.memoryCount==database_count()==0
            assert item('emptyMemory').isVisible()
            assert b.memory.historyCount>0
            results['checks'].append('qml_clear_confirmed_sqlite_history_preserved')
            message('Benim hakkımda ne biliyorsun?')
        elif stage==12:
            assert 'kayıtlı kalıcı hafıza notu yok' in b.messages[-1]['text']
            if live:
                b.preferences.set(rememberSession=True)
                b.connectCodex()
            else:
                b._authenticated=True
                b._models_changed([{'id':'other','name':'Other','default':True},{'id':'gpt-6.1-sol','name':'GPT-6.1-Sol','default':False}])
        elif stage==13:
            if not b.authenticated or not b.models:
                QTimer.singleShot(100,step);return
            assert any(m['id']=='gpt-6.1-sol' for m in b.models),'Selected model unavailable; no substitution allowed'
            window.setProperty('page',window.property('settingsIndex'))
            item('settingsPage').setProperty('currentCategory',1)
        elif stage==14:
            select_model()
            item('accountDetails').setProperty('checked',True)
            if live:
                original=b.provider._request
                def audited(method,params,*args,**kwargs):
                    if method in ('thread/start','turn/start'):
                        results['requests'].append({'method':method,'model':params.get('model'),'allowProviderModelFallback':params.get('allowProviderModelFallback')})
                    return original(method,params,*args,**kwargs)
                b.provider._request=audited
                b.provider.completed.connect(lambda status:results.update(turn_status=status))
                message('Kısaca merhaba de.')
        else:
            if live:
                results.update(requested_model=b.provider.requested_model,configured_model=b.provider.configured_model,
                               model_provider=b.provider.model_provider,routed_model=b.provider.routed_model)
                assert results.get('turn_status')=='completed',results.get('turn_status','No completed turn')
                assert b.provider.configured_model=='gpt-6.1-sol'
                assert all(r['model']=='gpt-6.1-sol' for r in results['requests'])
                assert len(results['requests'])==2
                results['checks'].append('live_selected_model_completed_request')
            window.setProperty('page',window.property('settingsIndex'))
            item('settingsPage').setProperty('currentCategory',1)
            assert 'Brave LLM Context yalnız internet' in item('modelDiagnostics').property('text')
            assert 'protokol ayrı yanıt modeli' in item('modelDiagnostics').property('text')
            window.grabWindow().save(str(output/'model-settings.png'))
            results['checks'].append('qml_model_diagnostics_separate_research_provider')
            finish(0);return
        stage+=1
        QTimer.singleShot(160,step)
    except Exception:
        results['failed']=True
        traceback.print_exc()
        finish(1)

start()
QTimer.singleShot(100,step)
QTimer.singleShot(75000 if live else 18000,lambda:finish(2))
code=app.exec()
delete(engine);b.close();temp.cleanup()
raise SystemExit(code)
