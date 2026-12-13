"""Production QML motto acceptance; temporary profile, no accounts or network."""
import argparse,json,os,sys,tempfile,traceback
os.environ.setdefault('YAVER_SKIP_SETUP_WIZARD','1')  # simulate an installed user; wizard has its own tests
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--capture',type=Path);args=p.parse_args()
from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from shiboken6 import isValid
from yaver_linux import app as production
from yaver_linux.controller import Controller
from yaver_linux.preferences import Preferences
EXPECTED={'mottoTitle':"ATATÜRK'ÜN İZİNDE.",'mottoSubtitle':'Akıl ve bilim yolunda.','mottoTagline':'JARVIS LINUX • TÜRKÇE ASİSTAN'}
temp=tempfile.TemporaryDirectory(prefix='jarvis-motto-ui-');directory=Path(temp.name)
os.environ['XDG_DATA_HOME']=str(directory/'data')
Preferences(directory).set(autoConnect=False,voiceEnabled=False,spokenReplies=False)
report={'entrypoint':'yaver_linux.app.main','profile':'temporary','checks':[]};app=b=window=None;stage=0

def walk(node):
    if not isValid(node):return
    yield node
    for child in node.childItems():yield from walk(child)
def item(name):return next(n for n in walk(window.contentItem()) if n.objectName()==name)
def check():
    global stage
    try:
        if stage==0:
            window.resize(1420,940);stage=1;QTimer.singleShot(450,check);return
        if stage in (1,2):
            panel=item('sidebarMotto');assert panel.isVisible(),'motto_not_visible'
            for name,text in EXPECTED.items():
                node=item(name);assert node.property('text')==text
                assert node.isVisible() and node.property('lineCount')==1
                assert node.property('paintedWidth')<=node.width()+1,(name,node.property('paintedWidth'),node.width())
                assert not node.property('truncated'),name
            assert item('mottoTitle').property('font').bold()
            assert item('mottoTagline').property('color').name()=='#22d3ee'
            assert all(n.property('text') not in ('SENİN SİSTEMİN.\nSENİN KONTROLÜN.','Faz 3.2 · Günlük kullanım') for n in walk(panel) if n.metaObject().indexOfProperty('text')>=0)
            report['checks'].append({'width':window.width(),'height':window.height(),'visible':True,'texts':EXPECTED,'no_overflow':True})
            if stage==1:
                if args.capture:
                    args.capture.parent.mkdir(parents=True,exist_ok=True);assert window.grabWindow().save(str(args.capture))
                window.resize(760,940);stage=2;QTimer.singleShot(450,check);return
            window.resize(760,700);stage=3;QTimer.singleShot(450,check);return
        assert item('sidebarMotto').isVisible(),'compact_motto_not_visible'
        report['checks'].append({'width':window.width(),'height':window.height(),'compact_motto_visible':True})
        finish(0)
    except Exception:
        traceback.print_exc();finish(1)
def finish(code):report['exit_code']=code;app.exit(code)
def observe(*a,**kw):
    global app,b
    b=Controller(*a,**kw);app=QGuiApplication.instance()
    def attach():
        global window
        window=next(w for w in app.topLevelWindows() if w.title()=='Yaver Linux')
        report.update(platform=app.platformName(),application_opened=True,scale=window.devicePixelRatio());check()
    QTimer.singleShot(600,attach);return b
run=production._run;sys.argv=[sys.argv[0]]
with patch('yaver_linux.controller.Controller',side_effect=observe),patch('yaver_linux.app._run',side_effect=lambda a,p,r:run(a,p,directory)),patch('yaver_linux.audio.conversation.discover_models',return_value={}):
    code=production.main()
report['cleanup_closed']=b._closed;args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2));temp.cleanup();raise SystemExit(code)
