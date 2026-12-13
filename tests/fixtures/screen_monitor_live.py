"""Opt-in real MONITOR, two applications, human portal/voice, no pixel artifacts."""
import argparse,base64,json,os,signal,subprocess,sys,tempfile,time,uuid,psutil
os.environ.setdefault('YAVER_SKIP_SETUP_WIZARD','1')  # simulate an installed user; wizard has its own tests
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
p=argparse.ArgumentParser();p.add_argument('--live-model',action='store_true');p.add_argument('--voice',action='store_true');p.add_argument('--automatic',action='store_true',help=argparse.SUPPRESS)
p.add_argument('--question',default='Şuna bak. Ekrandaki test kodunu aynen yaz.')
p.add_argument('--followup-question',default='Bu ekrandaki yazıyı oku. Test kodunu aynen yaz.')
p.add_argument('--second-app',choices=('brave','konsole'),default='brave',help='Controlled foreground scene for the second question')
p.add_argument('--watch',action='store_true',help='Real no-question automatic observation acceptance')
p.add_argument('--consistency',action='store_true',help='A/B/C pages, ten questions and optional real human voice')
p.add_argument('--humanlike',action='store_true',help='Varied informal and misspelled written screen questions')
p.add_argument('--natural-turkish',action='store_true',help='Semantic short followups; all web providers disabled')
p.add_argument('--audit-short',action='store_true',help='Three real scenes and a typed question after stop')
p.add_argument('--output',type=Path,default=ROOT/'.dev/screen-single-2026-11-09/live-result.json');args=p.parse_args()
if not args.live_model:p.error('Explicit --live-model is required for this acceptance')
from PySide6.QtCore import QTimer,QPointF,Qt,qInstallMessageHandler
from PySide6.QtGui import QGuiApplication,QImage,QInputMethodEvent
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest
from shiboken6 import isValid,delete
from yaver_linux import app as production
from yaver_linux.controller import Controller
from yaver_linux.preferences import Preferences
from yaver_linux.security import PolicyError
from yaver_linux.actions.screen_restore import ScreenRestoreStore
from screen_test_guard import inspect_pattern

temp=tempfile.TemporaryDirectory(prefix='jarvis-monitor-live-');directory=Path(temp.name)
os.environ['XDG_DATA_HOME']=str(directory/'data');os.environ['XDG_DATA_DIRS']=str(Path.home()/'.local/share')+':/usr/local/share:/usr/share'
Preferences(directory).set(autoConnect=True,rememberSession=True,selectedMode='Root',spokenReplies=False,voiceEnabled=args.voice,
    sttEngine='local',sttLanguage='tr',sttModel=str(ROOT/'.models/faster-whisper-large-v3-turbo'),
    ttsEngine='piper',ttsModel=str(ROOT/'.models/tr_TR-dfki-medium.onnx'))
nonce_a=uuid.uuid4().hex[:10].upper();nonce_b=uuid.uuid4().hex[:10].upper()
app=b=window=content=tasks=None;children=[];phase=0;began=time.monotonic();sent_at=0;voice_started=False;first_token='';voice_states=[]
result={'entrypoint':'yaver_linux.app.main','profile':'temporary','images_sent':0,'rpc_image_inputs':0,'frames':[],
    'requests':[],'chooser_observed':[False,False],'jarvis_confirmations':0,'checks':[]}

def qtlog(kind,context,message):
    if 'Could not register app ID' in message:result['identity_warning']=True
    elif kind.name in ('QtCriticalMsg','QtFatalMsg'):result['qt_critical']=True
qInstallMessageHandler(qtlog)
def walk(node):
    if not isValid(node):return
    yield node
    for child in node.childItems():yield from walk(child)
def item(name):
    return next(n for n in walk(content) if n.objectName()==name and n.isVisible())
def click(name):
    node=item(name)
    if not node.property('enabled'):raise RuntimeError('disabled_'+name)
    QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,node.mapToScene(QPointF(node.width()/2,node.height()/2)).toPoint())
def send(text):
    # Actual production QML composer/button; no activation of Yaver.
    node=item('messageComposer');node.forceActiveFocus()
    event=QInputMethodEvent();event.setCommitString(text);QGuiApplication.sendEvent(node,event)
    if node.property('text')!=text:raise RuntimeError('composer_input_mismatch')
    result['requests'].append({'active':b.screenActive,'automatic':b.screenAutoAnalyze,'fd_available':b.desktopTasks.portal.fd>=0,
        'source_type':b.desktopTasks.portal.streams[0][1].get('source_type') if b.screenActive else 0})
    click('sendMessageButton')
    if not b._watch_deferred and (len(b.messages)<2 or b.messages[-2]['text']!=text):raise RuntimeError('message_not_submitted')
def monitor_only():return b.screenActive and b.desktopTasks.portal.streams[0][1].get('source_type')==1
def token():
    try:return json.loads(b.desktopTasks.portal.restore_store.path.read_text()).get('token','')
    except (OSError,ValueError):return ''
def publish():
    stamp=time.monotonic()
    samples=result.setdefault('resource_samples',[])
    if not samples or stamp-samples[-1]['monotonic']>=1:
        rss=cpu=0;count=0
        for process in [psutil.Process(),*psutil.Process().children(recursive=True)]:
            try:
                rss+=process.memory_info().rss;t=process.cpu_times();cpu+=t.user+t.system;count+=1
            except psutil.Error:pass
        samples.append(dict(monotonic=stamp,rss_sum_mb=round(rss/1048576,2),cpu_seconds=cpu,processes=count,active=b.screenActive))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.with_name(args.output.stem+'-progress.json').write_text(json.dumps({'phase':phase,'active':b.screenActive,
        'pending':b.screenPending,'automatic':b.screenAutoAnalyze,'waiting_for_source':b.screenPending and (args.consistency or phase in (1,9)),
        'waiting_for_voice':sequence.waiting_voice if args.consistency else not args.watch and phase==6,'microphone_active':b.voice.microphoneActive,'images_sent':result['images_sent']}))
def finish(code,reason=''):
    if 'exit_code' in result:return
    if args.consistency and code:sequence.failure_snapshot()
    result.update(exit_code=code,reason=reason,phase=phase)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2));app.exit(code)
def safe_frame(url):
    image=QImage();image.loadFromData(base64.b64decode(url.split(',',1)[1]),'PNG')
    if image.isNull():return False
    # Both owned full-screen applications have this background, edge to edge.
    corners=[]
    for x in (.01,.99):
        for y in (.01,.99):
            c=image.pixelColor(int((image.width()-1)*x),int((image.height()-1)*y))
            corners.append(all(abs(a-v)<=14 for a,v in zip((c.red(),c.green(),c.blue()),(20,34,56))))
    roles={bytes(v).decode():int(k) for k,v in tasks.roleNames().items()}
    owned=[];owned_pids={os.getpid()}
    import psutil
    for child in children:
        owned_pids.add(child.pid)
        try:owned_pids.update(c.pid for c in psutil.Process(child.pid).children(recursive=True))
        except psutil.Error:pass
    for row in range(tasks.rowCount()):
        idx=tasks.index(row,0);pid=tasks.data(idx,roles['AppPid'])
        if pid not in owned_pids:continue
        owned.append({'jarvis':pid==os.getpid(),**{name:bool(tasks.data(idx,roles[name])) for name in ('IsActive','IsMinimized','IsFullScreen') if name in roles}})
    valid,summary=inspect_pattern(image,any(not w['jarvis'] and w.get('IsActive') and w.get('IsFullScreen') for w in owned))
    if args.consistency and valid:valid=sequence.frame_check(image)
    result.setdefault('frame_guards',[]).append({'width':image.width(),'height':image.height(),
        'safe_corners':corners,**summary,'owned_windows':owned,'konsole_exit_code':children[0].poll()})
    if not valid:return False
    result['frames'].append({'width':image.width(),'height':image.height(),'bytes':len(base64.b64decode(url.split(',',1)[1]))})
    return True
def spawn_terminal(nonce=nonce_a,kind='A'):
    profiles=directory/'data/konsole';profiles.mkdir(parents=True,exist_ok=True)
    (profiles/'YaverSafe.colorscheme').write_text('[General]\nDescription=YaverSafe\nOpacity=1\n[Background]\nColor=20,34,56\n[BackgroundIntense]\nColor=20,34,56\n[Foreground]\nColor=224,239,248\n[ForegroundIntense]\nColor=224,239,248\n')
    (profiles/'YaverSafe.profile').write_text('[General]\nName=YaverSafe\nParent=FALLBACK/\n[Appearance]\nColorScheme=YaverSafe\nFont=Monospace,30,-1,5,50,0,0,0,0,0\n[Scrolling]\nScrollBarPosition=2\n')
    # Keep the program alive: Konsole's completed-process banner otherwise
    # covers the top corners of the controlled full-screen scene.
    script="printf '\\e]11;rgb:14/22/38\\a\\e[2J\\e[H\\n\\n'; "+("printf '        \\e[48;2;17;213;94m            \\e[48;2;242;42;176m            \\e[48;2;37;98;231m            \\e[0m\\n'; "*4)+"printf 'JARVIS MONITOR TESTI - KONSOLE\\nTEST KODU: YAVER_MONITOR_"+kind+"_"+nonce+"\\nSalt okunur goruntu testi.\\n'; read --prompt-str '' jarvis_monitor_test_wait"
    child=subprocess.Popen(['/usr/bin/konsole','--separate','--nofork','--fullscreen','--hide-menubar','--hide-tabbar','--hold','--profile','YaverSafe','-e','/usr/bin/fish','--no-config','-c',script],
        env=dict(os.environ,XDG_CONFIG_HOME=str(directory/'config')),start_new_session=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    children.append(child)
def spawn_browser():
    page=directory/'test.html';page.write_text('<!doctype html><meta charset="utf-8"><title>Yaver Monitor Test B</title><style>html,body{background:rgb(20,34,56);color:white;margin:0;padding:0;height:100%;font:clamp(24px,4vw,64px) monospace}main{padding:6vh 5vw}i{display:inline-block;width:16vw;height:12vh}p{margin:.4em 0}</style><main><i style="background:rgb(17,213,94)"></i><i style="background:rgb(242,42,176)"></i><i style="background:rgb(37,98,231)"></i><p>BRAVE TEST SAYFASI</p><p>TEST KODU:</p><p>YAVER_MONITOR_B_'+nonce_b+'</p></main>')
    children.append(subprocess.Popen(['/usr/bin/brave','--user-data-dir='+str(directory/'brave'),'--no-first-run','--no-default-browser-check','--disable-sync','--disable-background-networking','--disable-component-update','--disable-extensions','--kiosk',page.as_uri()],
        start_new_session=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
def chooser_visible():
    roles={bytes(v).decode():int(k) for k,v in tasks.roleNames().items()}
    return any('portal' in str(tasks.data(tasks.index(i,0),roles['AppId']) or '').casefold() for i in range(tasks.rowCount()))
def terminal_ready():
    roles={bytes(v).decode():int(k) for k,v in tasks.roleNames().items()}
    import psutil
    pids={children[0].pid}
    try:pids.update(c.pid for c in psutil.Process(children[0].pid).children(recursive=True))
    except psutil.Error:pass
    for row in range(tasks.rowCount()):
        idx=tasks.index(row,0)
        if tasks.data(idx,roles['AppPid']) in pids and tasks.data(idx,roles['IsActive']) and tasks.data(idx,roles['IsFullScreen']):return True
    return False
def verified(which):
    expected=nonce_a if which==1 else nonce_b
    answer=b.messages[-1]
    good=not b.busy and answer.get('status')=='' and expected.casefold() in answer['text'].casefold()
    if good:result['checks'].append('real_image_detail_'+str(which))
    return good
def watch_step():
    global phase,began,first_token
    if phase==0:
        if not b.authenticated or not b.models:
            if time.monotonic()-began>30:finish(1,'account_or_catalog_unavailable');return
            QTimer.singleShot(100,step);return
        if not any(m['id']=='gpt-6.1-sol' and 'image' in m.get('inputModalities',[]) for m in b.models):finish(1,'model_image_support_unverified');return
        b.selectModel('gpt-6.1-sol');b.memory.configure(False,False,False)
        result['initial_token_present']=bool(token())
        spawn_terminal();window.showMinimized();phase=20;began=time.monotonic()
    elif phase==20:
        if not terminal_ready():
            if time.monotonic()-began>15:finish(1,'owned_test_terminal_not_ready');return
            QTimer.singleShot(100,step);return
        click('startScreenShare');phase=1
    elif phase==1:
        result['chooser_observed'][0]|=chooser_visible()
        if b.screenPending:publish();QTimer.singleShot(150,step);return
        if not monitor_only():finish(1,'monitor_permission_not_granted');return
        result['initial_restore_attempted']=b.desktopTasks.portal.transport.restore_attempted
        result['portal_version']=b.desktopTasks.portal.transport.portal_version
        phase=2;began=time.monotonic()
    elif phase==2:
        summary=b._screen_watch.context().casefold()
        if not summary:
            if time.monotonic()-began>90:finish(1,'initial_automatic_analysis_timeout');return
            QTimer.singleShot(150,step);return
        if not any(word in summary for word in ('konsole','terminal')):finish(1,'initial_automatic_detail_not_verified');return
        result['automatic_before_any_question']=not b.messages and not result['requests']
        result['automatic_terminal_identified']=True
        result['stable_image_count']=result['images_sent'];phase=3;began=time.monotonic()
    elif phase==3:
        if time.monotonic()-began<17:QTimer.singleShot(150,step);return
        if result['images_sent']!=result['stable_image_count']:finish(1,'unchanged_scene_reuploaded');return
        result['unchanged_scene_not_reuploaded']=True
        spawn_browser();phase=4;began=time.monotonic()
    elif phase==4:
        summary=b._screen_watch.context().casefold()
        if result['images_sent']<2 or not summary or b._watch_background:
            if time.monotonic()-began>90:finish(1,'changed_page_automatic_analysis_timeout');return
            QTimer.singleShot(150,step);return
        if not ('test' in summary and 'sayfa' in summary):finish(1,'changed_page_detail_not_verified');return
        result['automatic_changed_page_identified']=True
        result['status_visible']=bool(item('screenShareStatus').property('text'))
        send('Hangi sayfa açık?');phase=5;began=time.monotonic()
    elif phase==5:
        if b.busy or b._watch_deferred:
            if time.monotonic()-began>90:finish(1,'plain_page_question_timeout');return
            QTimer.singleShot(100,step);return
        answer=b.messages[-1]
        text=answer['text'].casefold()
        denied=any(word in text for word in ('göremiyorum','goremiyorum','ekranını paylaş','ekran görüntüsü gönder'))
        result['manual_denial_detected']=denied
        result['visible_page_title_identified']='test' in text and 'sayfa' in text
        if answer.get('status')!='' or denied or not result['visible_page_title_identified']:finish(1,'plain_page_question_not_verified');return
        result['plain_page_question_identified']=True
        click('stopScreenShare')
        try:b.desktopTasks.portal.capture_async()
        except PolicyError:result['checks'].append('capture_denied_after_stop')
        else:finish(1,'capture_allowed_after_stop');return
        result['summary_cleared_after_stop']=not b._screen_watch.summary and b._screen_watch.current is None
        result['watch_timer_stopped']=not b._screen_watch.timer.isActive()
        result['stopped_image_count']=result['images_sent'];phase=6;began=time.monotonic()
    else:
        if time.monotonic()-began<4:QTimer.singleShot(150,step);return
        if result['images_sent']!=result['stopped_image_count']:finish(1,'image_uploaded_after_stop');return
        result['fd_closed']=b.desktopTasks.portal.fd==-1;result['model']=b.provider.configured_model
        finish(0);return
    publish();QTimer.singleShot(150,step)
def step():
    global phase,began,voice_started,first_token
    try:
        if 'exit_code' in result:return
        if not b.memory.ready or b.memory.busy:QTimer.singleShot(100,step);return
        if args.consistency:sequence.step();return
        if args.watch:watch_step();return
        if phase==0:
            if not b.authenticated or not b.models:
                if time.monotonic()-began>30:finish(1,'account_or_catalog_unavailable');return
                QTimer.singleShot(100,step);return
            if not any(m['id']=='gpt-6.1-sol' and 'image' in m.get('inputModalities',[]) for m in b.models):finish(1,'model_image_support_unverified');return
            b.selectModel('gpt-6.1-sol');b.memory.configure(False,False,False)
            result['initial_token_present']=bool(token())
            spawn_terminal();click('startScreenShare');phase=1
        elif phase==1:
            result['chooser_observed'][0]|=chooser_visible()
            if b.screenPending:publish();QTimer.singleShot(150,step);return
            if not monitor_only():finish(1,'monitor_permission_not_granted');return
            first_token=token();result['restore_token_received']=bool(first_token)
            result['initial_restore_attempted']=b.desktopTasks.portal.transport.restore_attempted
            result['portal_version']=b.desktopTasks.portal.transport.portal_version
            window.showMinimized();phase=2;began=time.monotonic()
        elif phase==2:
            if time.monotonic()-began<2:QTimer.singleShot(100,step);return
            send(args.question);phase=3
        elif phase==3:
            if b.busy:
                if time.monotonic()-sent_at>90:finish(1,'first_model_timeout');return
                QTimer.singleShot(100,step);return
            if not verified(1):finish(1,'first_image_detail_not_verified');return
            if b.visionPending:finish(1,'unexpected_frame_confirmation');return
            if args.second_app=='konsole':spawn_terminal(nonce_b,'B')
            else:spawn_browser()
            result['second_application']=args.second_app
            phase=4;began=time.monotonic()
        elif phase==4:
            if time.monotonic()-began<4:QTimer.singleShot(100,step);return
            if args.voice:
                b.voice.configure(b.voice.sttModel,b.voice.ttsModel,b.voice.speechRate,b.voice.volume,True)
                click('voiceSessionToggle');voice_started=True
                b.voice.changed.connect(lambda:voice_states.append(b.voice.state))
                phase=6
            else:send(args.followup_question);phase=7
        elif phase==6:
            if not b.screenActive:finish(1,'share_stopped_while_waiting_for_voice');return
            if b.voice.state=='error':finish(1,'voice_device_or_model_error');return
            if not (b._vision_capture or b._vision_sending):publish();QTimer.singleShot(150,step);return
            result['real_microphone_question']=b.messages[-1].get('source')=='voice';phase=7
        elif phase==7:
            if b.busy:
                if time.monotonic()-sent_at>90:finish(1,'second_model_timeout');return
                QTimer.singleShot(100,step);return
            if not verified(2):finish(1,'second_image_detail_not_verified');return
            if args.voice:
                if b.voice.state in ('synthesizing','speaking'):QTimer.singleShot(150,step);return
                result['tts_played']='speaking' in voice_states
                result['voice_resumed']=b.voice.continuous and b.voice.state in ('relistening','listening')
                if not result['tts_played'] or not result['voice_resumed']:finish(1,'voice_tts_or_resume_failed');return
                b.voice.stop();b.preferences.values['spokenReplies']=False
            click('stopScreenShare')
            try:b.desktopTasks.portal.capture_async()
            except PolicyError:result['checks'].append('capture_denied_after_stop')
            else:finish(1,'capture_allowed_after_stop');return
            result['permission_cleared_after_stop']=not b.screenAutoAnalyze
            click('startScreenShare');phase=9
        elif phase==9:
            result['chooser_observed'][1]|=chooser_visible()
            if b.screenPending:publish();QTimer.singleShot(150,step);return
            if not monitor_only():finish(1,'restored_monitor_unavailable');return
            result['restore_attempted']=b.desktopTasks.portal.transport.restore_attempted
            result['restore_token_rotated']=bool(first_token and token() and token()!=first_token)
            result['restore_without_observed_chooser']=result['restore_attempted'] and not result['chooser_observed'][1]
            began=time.monotonic();phase=10
        elif phase==10:
            if time.monotonic()-began<1:QTimer.singleShot(100,step);return
            send('Bu ekrandaki yazıyı oku. Test kodunu aynen yaz.');phase=11
        else:
            if b.busy:
                if time.monotonic()-sent_at>90:finish(1,'restored_model_timeout');return
                QTimer.singleShot(100,step);return
            if not verified(3):finish(1,'restored_image_detail_not_verified');return
            click('stopScreenShare');result['checks'].append('final_stop')
            result['fd_closed']=b.desktopTasks.portal.fd==-1
            result['model']=b.provider.configured_model
            finish(0);return
        publish();QTimer.singleShot(150,step)
    except Exception as exc:finish(1,'driver_'+type(exc).__name__)
def observe(*a,**kw):
    global b,app,window,content,tasks
    b=Controller(*a,**kw);app=QGuiApplication.instance()
    if args.natural_turkish:
        offline=directory/'no_web.py'
        offline.write_text('import sys,json\nfor line in sys.stdin:\n d=json.loads(line);r={k:d.get(k,"") for k in ("request_id","conversation_id","turn_id")};r["error"]="Testte internet sağlayıcıları kapalı; çağrı yapılmadı.";print(json.dumps(r),flush=True)\n')
        b.network.worker.command=[sys.executable,str(offline)]
        result['brave_calls']=0
    # Preserve only the opaque portal token between isolated acceptance runs.
    # No personal profile, screen pixels or model prose are kept here.
    b.desktopTasks.portal.restore_store=ScreenRestoreStore(args.output.parent/'portal-token')
    original=b.provider.send;request=b.provider._request
    def audited(text,model='',image_url=''):
        global sent_at
        if not image_url:
            if args.natural_turkish and b._research.phase=='decision' and text.startswith('ARAŞTIRMA_KARARI_V1'):
                result['semantic_plans']=result.get('semantic_plans',0)+1
                return original(text,model,image_url='')
            if args.consistency and sequence.allow_text_input():return original(text,model,image_url='')
            finish(1,'unexpected_text_only_request_blocked');return
        if not monitor_only() or not safe_frame(image_url):finish(1,'safe_fullscreen_test_pattern_missing_no_upload');return
        result['images_sent']+=1;sent_at=time.monotonic()
        result.setdefault('send_kinds',[]).append('automatic_watch' if b._watch_background else 'user_question')
        if args.voice and result['images_sent']==2:result['real_microphone_question']=b.messages[-1].get('source')=='voice'
        result.setdefault('background_at_send',[]).append(not window.isActive())
        return original(text,model,image_url=image_url)
    def rpc(method,params,*a,**kw):
        if method=='turn/start':result['rpc_image_inputs']+=sum(i.get('type')=='image' for i in params.get('input',[]))
        return request(method,params,*a,**kw)
    b.provider.send=audited;b.provider._request=rpc
    if args.consistency:b.desktopTasks.portal.captured.connect(sequence.observe_frame)
    def attach():
        global window,content,tasks,task_engine
        window=next(w for w in app.topLevelWindows() if w.title()=='Yaver Linux');content=window.contentItem()
        window.setTitle('Yaver Linux — Geçici monitör testi')
        task_engine=QQmlApplicationEngine();task_engine.addImportPath('/usr/lib/qt6/qml');task_engine.loadData(b'import QtQuick\nimport org.kde.taskmanager as TM\nTM.TasksModel { groupMode: TM.TasksModel.GroupDisabled }')
        if not task_engine.rootObjects():raise RuntimeError('kde_taskmanager_qml_unavailable')
        tasks=task_engine.rootObjects()[0]
        result['platform']=app.platformName();result['application_opened']=True;step()
    QTimer.singleShot(600,attach);return b
run=production._run;sys.argv=[sys.argv[0]]
if args.consistency:
    from screen_consistency_driver import SequenceDriver
    sequence=SequenceDriver(globals())
try:
    from yaver_linux.providers.sandbox import config_overrides
    def options(*a,**kw):
        values=config_overrides(*a,**kw)
        return [s.replace('web_search="live"','web_search="disabled"') for s in values] if args.natural_turkish else values
    with patch('yaver_linux.providers.codex.config_overrides',side_effect=options),patch('yaver_linux.controller.Controller',side_effect=observe),patch('yaver_linux.app._run',side_effect=lambda a,p,r:run(a,p,directory)):
        code=production.main()
finally:
    for child in children:
        if child.poll() is None:
            child.terminate()
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:os.killpg(child.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                child.wait()
if b and b._closed:
    result['cleanup']={'active':b.screenActive,'pending':b.screenPending,'automatic':b.screenAutoAnalyze,'fd_closed':b.desktopTasks.portal.fd==-1}
result['exit_code']=code;args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2))
args.output.with_name(args.output.stem+'-progress.json').write_text(json.dumps({'finished':True,'exit_code':code,**result.get('cleanup',{})}))
print(json.dumps(result,ensure_ascii=False),flush=True)
if 'task_engine' in globals():delete(task_engine)
temp.cleanup();raise SystemExit(code)
