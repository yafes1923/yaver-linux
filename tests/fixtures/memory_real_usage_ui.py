"""Exact reported messages in production QML, two independent application processes.

Only a caller-created temporary directory is permitted. The UI is driven with
Qt mouse/key events. No account, internet, real memory or package operations.
"""
import argparse
import json
import os
os.environ.setdefault('YAVER_SKIP_SETUP_WIZARD','1')  # simulate an installed user; wizard has its own tests
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import traceback

ROOT=Path(__file__).resolve().parents[2]
FIRST='Teknolojiyle ilgileniyorum ve CachyOS KDE Plasma kullanıyorum.'
RECALL='Benim hakkımda neler hatırlıyorsun?'
FISH='Bundan sonra Linux komutlarını fish kabuğuna uygun ver. Bunu hatırla.'
EXPECTED={'İlgi alanı: Teknoloji.','İşletim sistemi: CachyOS (Linux).','Masaüstü ortamı: KDE Plasma.'}
FISH_NOTE='Komut tercihi: Linux komutları fish kabuğuna uygun verilsin.'
p=argparse.ArgumentParser()
p.add_argument('--phase',choices=('write','reopen'))
p.add_argument('--directory',type=Path)
p.add_argument('--output',type=Path,default=ROOT/'.dev/memory-root-fix/ui')
args=p.parse_args()
args.output.mkdir(parents=True,exist_ok=True)
if not args.phase:
    results=[]
    with tempfile.TemporaryDirectory(prefix='jarvis-memory-acceptance-') as tmp:
        for phase in ('write','reopen'):
            run=subprocess.run([sys.executable,__file__,'--phase',phase,'--directory',tmp,'--output',str(args.output)],
                               stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=35)
            (args.output/(phase+'.log')).write_text(run.stdout)
            result=json.loads((args.output/(phase+'.json')).read_text()) if (args.output/(phase+'.json')).exists() else {}
            results.append({'phase':phase,'exit_code':run.returncode,'result':result})
            if run.returncode:break
    success=len(results)==2 and all(r['exit_code']==0 for r in results)
    (args.output/'result.json').write_text(json.dumps({'passed':success,'phases':results},ensure_ascii=False,indent=2))
    print(json.dumps({'passed':success,'phases':results},ensure_ascii=False),flush=True)
    raise SystemExit(0 if success else 1)

# Never accept the user's personal directory as a test store.
directory=args.directory.resolve()
assert directory.parent==Path(tempfile.gettempdir()).resolve() and directory.name.startswith('jarvis-memory-acceptance-')
sys.path.insert(0,str(ROOT/'src'))
if os.environ.get('YAVER_REAL_UI')!='1':
    os.environ.update(QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QTimer,QPointF,Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from shiboken6 import isValid
from unittest.mock import patch
from yaver_linux.controller import Controller
from yaver_linux import app as production_app

os.environ['XDG_DATA_HOME']=str(directory/'data')
personal=directory/'data/yaver-linux'
app=b=window=content=None
result={'phase':args.phase,'checks':[],'process_id':os.getpid(),
        'entrypoint':'yaver_linux.app.main','profile':'isolated temporary runtime and XDG_DATA_HOME'}
stage=0

def walk(node):
    if not isValid(node):return
    yield node
    for child in node.childItems():yield from walk(child)

def item(name):
    nodes=[x for x in walk(content) if isValid(x) and x.objectName()==name and x.isVisible()]
    assert nodes,name
    return nodes[0]

def click(name):
    node=item(name)
    assert node.property('enabled'),name
    center=QPointF(node.width()/2,node.height()/2)
    point=node.mapToScene(center).toPoint()
    # A short, filtered memory list can itself fit, while its containing
    # settings page is still scrolled above the row. Check every viewport.
    parent=node.parentItem()
    while parent is not None:
        if parent.property('contentY') is not None:
            target_y=node.mapToItem(parent,center).y()
            if not 0<=target_y<parent.height():
                scroll_y=parent.property('contentY')+target_y-parent.height()/2
                limit=max(0,parent.property('contentHeight')-parent.height())
                parent.setProperty('contentY',max(0,min(limit,scroll_y)))
                QTest.qWait(80)
                point=node.mapToScene(center).toPoint()
        parent=parent.parentItem()
    assert 0<=point.x()<window.width() and 0<=point.y()<window.height(),(name,point)
    QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,point)

def message(text):
    item('messageComposer').setProperty('text',text)
    click('sendMessageButton')
    assert b.messages[-2]['text']==text

def texts():return {row['text'] for row in b.memory.memories}

def db_texts():
    db=sqlite3.connect('file:'+str(personal/'memory.sqlite3')+'?mode=ro',uri=True)
    try:return {r[0] for r in db.execute('SELECT text FROM memories')}
    finally:db.close()

def finish(code):
    result['stage']=stage
    (args.output/(args.phase+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps(result,ensure_ascii=False),flush=True)
    app.exit(code)

def step():
    global stage
    try:
        if not b.memory.ready or b.memory.busy or b.busy:
            QTimer.singleShot(35,step);return
        if args.phase=='write':
            if stage==0:message(FIRST)
            elif stage==1:
                assert texts()==db_texts()==EXPECTED
                assert 'kaydettim' in b.messages[-1]['text']
                result['checks'].append('exact_first_message_three_structured_sqlite_notes')
                message(RECALL)
            elif stage==2:
                assert all(fact in b.messages[-1]['text'] for fact in EXPECTED)
                assert 'fish' not in b.messages[-1]['text']
                result['checks'].append('exact_second_message_recalls_saved_notes_only')
                message(FISH)
            elif stage==3:
                assert texts()==db_texts()==EXPECTED|{FISH_NOTE}
                assert '. Bunu' not in str(texts())
                assert FISH_NOTE in b.messages[-1]['text']
                result['checks'].append('exact_third_message_complete_fish_preference')
                window.grabWindow().save(str(args.output/'chat.png'))
                window.setProperty('page',window.property('settingsIndex'))
                item('settingsCategory').setProperty('currentIndex',0)
                item('generalMemoryCard').setProperty('expanded',True)
            else:
                assert item('memoryList').property('count')==4
                assert not item('memoryEditor').property('text')
                window.grabWindow().save(str(args.output/'settings-before-close.png'))
                result['checks'].append('settings_lists_four_real_notes')
                finish(0);return
        else:
            if stage==0:
                assert texts()==db_texts()==EXPECTED|{FISH_NOTE}
                result['checks'].append('fresh_application_process_preserved_all_four_notes')
                window.setProperty('page',window.property('settingsIndex'))
                item('settingsCategory').setProperty('currentIndex',0)
                item('generalMemoryCard').setProperty('expanded',True)
            elif stage==1:
                field=item('memorySearch');field.setProperty('text','fish');field.forceActiveFocus()
                QTest.keyClick(window,Qt.Key_Return)
            elif stage==2:
                assert texts()=={FISH_NOTE}
                result['checks'].append('real_ui_search')
                click('editMemory')
                assert item('memoryEditor').property('memoryId')
                item('memoryEditor').setProperty('text','Komut tercihi: Linux komutları zsh kabuğuna uygun verilsin.')
                click('saveMemory')
            elif stage==3:
                assert 'Komut tercihi: Linux komutları zsh kabuğuna uygun verilsin.' in db_texts()
                assert FISH_NOTE not in db_texts()
                result['checks'].append('real_ui_edit_persisted_sqlite')
                # Search again after the editor deliberately clears the old filter.
                field=item('memorySearch');field.setProperty('text','zsh');field.forceActiveFocus()
                QTest.keyClick(window,Qt.Key_Return)
            elif stage==4:
                assert len(b.memory.memories)==1
                click('deleteMemory')
            elif stage==5:
                assert len(db_texts())==4
                click('confirmDeleteMemory')
            elif stage==6:
                assert db_texts()==EXPECTED
                assert b.memory.historyCount>0
                result['checks'].append('real_ui_delete_confirmed_sqlite_history_preserved')
                window.setProperty('page',0)
            elif stage==7:message(RECALL)
            else:
                assert all(fact in b.messages[-1]['text'] for fact in EXPECTED)
                assert 'fish' not in b.messages[-1]['text'] and 'zsh' not in b.messages[-1]['text']
                assert db_texts()==EXPECTED
                window.grabWindow().save(str(args.output/'recall-after-delete.png'))
                result['checks'].append('deleted_preference_not_recreated_from_history')
                finish(0);return
        stage+=1
        QTimer.singleShot(250,step)
    except Exception:
        traceback.print_exc();result['failed']=True;finish(1)

def attach_window():
    global window,content
    windows=[w for w in app.topLevelWindows() if w.title()=='Yaver Linux' and w.isVisible()]
    assert len(windows)==1
    window=windows[0];content=window.contentItem()
    result.update(platform=app.platformName(),application_window_opened=True)
    step()

def observe_controller(*positional,**keywords):
    global app,b
    assert Path(positional[0])==directory
    assert keywords['memory_directory']==personal
    b=Controller(*positional,**keywords)
    b.preferences.values['spokenReplies']=False
    # Answers remain entirely in the production local memory path.
    b.provider.send=lambda *a,**k:(_ for _ in ()).throw(AssertionError('Unexpected model call'))
    app=QGuiApplication.instance()
    QTimer.singleShot(300,attach_window)
    QTimer.singleShot(25000,lambda:finish(2))
    return b

run=production_app._run
# Only redirect storage and observe the real controller. App main, normal-user
# guard, Qt application, QML loading and shutdown all use production code.
sys.argv=[sys.argv[0]]
with patch('yaver_linux.controller.Controller',side_effect=observe_controller), \
     patch('yaver_linux.app._run',side_effect=lambda options,project,runtime:run(options,project,directory)), \
     patch('yaver_linux.audio.conversation.discover_models',return_value={}):
    code=production_app.main()
raise SystemExit(code)
