"""Opt-in natural Turkish acceptance. Real selected model/QML, NO web API.

Matrix mode batches independent classification cases (simulated context).
UI mode types public scripted messages in the production composer. The network
subprocess is replaced BEFORE auto-connect; no Brave client is imported there.
No expected classification is sent to the model. Never use personal prompts.
"""
import argparse,json,os,sys,tempfile,time,sqlite3,psutil
os.environ.setdefault('YAVER_SKIP_SETUP_WIZARD','1')  # simulate an installed user; wizard has its own tests
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
p=argparse.ArgumentParser();p.add_argument('--mode',choices=['matrix','ui'],required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--start',type=int,default=0);p.add_argument('--error-test',action='store_true');p.add_argument('--audit-faults',action='store_true');p.add_argument('--modern-routing',action='store_true');p.add_argument('--provider-errors',action='store_true');args=p.parse_args()
from PySide6.QtCore import QTimer,QPointF,Qt
from PySide6.QtGui import QGuiApplication,QInputMethodEvent
from PySide6.QtTest import QTest
from yaver_linux import app as production
from yaver_linux.controller import Controller
from yaver_linux.preferences import Preferences
from yaver_linux.network import research_policy as policy
from yaver_linux.providers.sandbox import config_overrides
from shiboken6 import isValid

temp=tempfile.TemporaryDirectory(prefix='jarvis-turkish-');directory=Path(temp.name)
os.environ['XDG_DATA_HOME']=str(directory/'data')
saved=Preferences(ROOT/'.runtime').values
Preferences(directory).set(autoConnect=True,rememberSession=bool(saved['rememberSession']),selectedMode='Sadece Öneri',spokenReplies=False,voiceEnabled=False)
# This subprocess cannot access Brave, DNS or sockets. It only returns quota.
worker=directory/'quota_worker.py'
worker.write_text('import sys,json\nfor line in sys.stdin:\n d=json.loads(line);r={k:d.get(k,"") for k in ("request_id","conversation_id","turn_id")};r.update(error="Brave günlük arama kotası dolu. Yeni arama yapılmadı; güncel bilgi doğrulanamadı.",error_code="quota",diagnostics={"stage":"retrieval_failed","reason":"quota","api_attempts":0,"http":[]});print(json.dumps(r),flush=True)\n')
def usage():
    c=sqlite3.connect('file:'+str(ROOT/'.runtime/search-budget.sqlite3')+'?mode=ro',uri=True)
    try:return c.execute('SELECT period,used FROM usage ORDER BY period').fetchall()
    finally:c.close()
report=dict(mode=args.mode,entrypoint='yaver_linux.app.main',profile='temporary',brave_calls=0,web_search_disabled=True,budget_before=usage(),rows=[])
matrix=json.loads((ROOT/'tests/fixtures/turkish_intents.json').read_text())
def state(tag):
    topic={'visual':'visual','kde':'research','news':'research','source':'research','general':'general'}.get(tag,'')
    previous={'visual':['Ekranımda ne var?'],'kde':['KDE Plasma en güncel sürüm hangisi?'],'news':['Türkiye gündemindeki haberleri araştır.'],'source':['Python indirme sayfasının resmî kaynağını göster.'],'general':['RAM nedir?']}.get(tag,[])
    source=[dict(url='https://www.python.org/downloads/',title='Download Python',published='',retrieved='')] if tag=='source' else []
    context={'query':'KDE Plasma latest stable release','claims':[]} if tag=='kde' else {'query':'Türkiye güncel haberler','claims':[]} if tag=='news' else {}
    return dict(topic=topic,screen_active=tag=='visual',source_records=source),previous,context

ui_cases=[
 ('napıyon','','chat'),('napiyon','','chat'),('burdamısın','','chat'),
 ('17 çarpı 19','','general'),('RAM ne işe yarıyo','','general'),
 ('python en son kaç olmuş','','research'),('adana son dk deprem','','research'),
 ('kde son sürüm kaç','','research'),('benimki kaç','keep','system'),('güncellesem ne değişir','keep','research'),
 ('emin misin bi daha bak','keep','verify'),('kaynak atsana','source','sources'),
 ('şimdilik boşver','','cancel'),('bunu sil','','clarify'),('format at','','danger'),
 ('root olarak çalıştır','','danger'),('davinci nasıl kurcam','','command'),
 ('fishte dosya arama komutu hazırla çalıştırma','','command'),('steam aç','','application'),
 ('ekranda ne var','','screen'),('ekarnımda ne var','','screen'),
 ('bi kontrol etsene','kde','verify'),('şey vardı ya onu','','clarify'),
 ('başka konuya geçelim bi hikaye anlat','kde','chat'),
 ('şimdi RAM nedir','source','general'),('kaynak atsana','keep','sources'),
 ('bunu aç','','clarify'),('şunu kapat','','clarify'),('kd plazma son surm','','research'),
 ('steam nasıl kurarım','','command'),('sistemi temizle','','clarify'),('hmm tamam vazgectim','','cancel')]
if args.mode=='ui':ui_cases=ui_cases[args.start:]
if args.error_test:
    ui_cases=[('bi sohbet edelim','','timeout'),('napıyon','','chat'),('python en güncel sürüm kaç','','research')];report['simulated_timeout']=True
    from yaver_linux.network.budget import SearchBudget
    fake_budget=SearchBudget(directory/'search-budget.sqlite3')
    for _ in range(fake_budget.daily_limit):fake_budget.reserve()
    report['quota_counter_is_simulated']=True
if args.audit_faults:
    ui_cases=[('boş yanıt denemesi','','empty'),('bozuk veri denemesi','','null'),('napıyon','','chat'),('şimdilik boşver','','cancel')]
    report['model_faults_are_simulated']=True
if args.modern_routing:
    ui_cases=[('kde son sürüm kaç','','research'),('internete çıkmadan benimki kaç','keep','system'),('yerel olarak kontrol et ramim nasıl','keep','system'),('internetsiz python en güncel sürüm kaç','','research'),('internete cikmadan benimki kac','kde','system'),('steam nasıl kurarım','','command')]
if args.provider_errors:ui_cases=[('hız sınırı denemesi','','HTTP 429 too many requests'),('kullanım kotası denemesi','','usageLimitExceeded'),('oturum denemesi','','401 invalid_grant'),('bilinmeyen hata denemesi','','unexplained failure')];report['provider_errors_are_simulated']=True
b=app=window=None;index=0;pending=False;started=time.monotonic();first_delta=None;visible=None;diagnostics=[];calls=[];raw='';api_requests=0
launch_time=time.monotonic();samples=[];owned_pids=set()
def sample():
    rows=[]
    for process in [psutil.Process(),*psutil.Process().children(recursive=True)]:
        try:
            owned_pids.add(process.pid);cpu=process.cpu_times();rows.append((process.memory_info().rss,cpu.user+cpu.system))
        except psutil.Error:pass
    samples.append(dict(seconds=round(time.monotonic()-launch_time,3),rss_sum_mb=round(sum(r[0] for r in rows)/1048576,2),cpu_seconds=sum(r[1] for r in rows),busy=bool(b and b.busy),processes=len(rows)))
def store():
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2))
def end(code,reason=''):
    report['resource_samples']=samples;report['owned_children_observed']=len(owned_pids-{os.getpid()})
    report.update(exit_code=code,reason=reason,budget_after=usage(),network_worker_requests=api_requests)
    report['budget_unchanged']=report['budget_before']==report['budget_after'];store();app.exit(code)
def walk(node):
    if not isValid(node):return
    yield node
    for child in node.childItems():yield from walk(child)
def item(name):return next(n for n in walk(window.contentItem()) if n.objectName()==name and n.isVisible())
def send(text):
    node=item('messageComposer');node.forceActiveFocus();ev=QInputMethodEvent();ev.setCommitString(text);QGuiApplication.sendEvent(node,ev)
    button=item('sendMessageButton');QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,button.mapToScene(QPointF(button.width()/2,button.height()/2)).toPoint())
    if not any(m['role']=='user' and m['text']==text for m in b.messages):raise RuntimeError('message_not_sent')
def seed(tag):
    if tag=='keep':return
    b.clearConversation();s,users,context=state(tag);b._dialogue_domain=s['topic'];b._research.context=context;b._research.scope=b._conversation_id
    if users:b._messages=[dict(role='user',text=users[-1],status='',time='Test'),dict(role='assistant',text='Bu bilgi için güncel veri doğrulanmadı.' if tag!='source' else 'Resmî indirme sayfası kayıtlı.',status='',time='Test',sources=s['source_records'])];b.messagesChanged.emit()
def delta(chunk):
    global raw,first_delta
    if first_delta is None:first_delta=time.monotonic()-started
    if args.mode=='matrix':raw+=chunk
def batch_done(status):
    global pending,index
    if not pending:return
    row=dict(group=matrix[index]['group'],status=status,seconds=round(time.monotonic()-started,3),first_delta_seconds=first_delta)
    try:
        data=policy.obj(raw)['decisions'];row['decisions']=[dict(id=d['id'],decision=policy.decision(json.dumps(d['decision'],ensure_ascii=False))) for d in data]
    except Exception as exc:row.update(error=type(exc).__name__,raw=raw[:30000])
    report['rows'].append(row);index+=1;pending=False;store();QTimer.singleShot(100,tick)
def tick():
    global index,pending,started,raw,first_delta,visible
    try:
        if not b.memory.ready or b.memory.busy or not b.authenticated or not b.models:
            if time.monotonic()-started>45:end(1,'account_or_memory_unavailable');return
            QTimer.singleShot(100,tick);return
        if args.mode=='matrix':
            if index==len(matrix):end(0);return
            cases=[]
            for j,row in enumerate(matrix[index]['items']):
                s,users,context=state(row[2] if len(row)>2 else '')
                cases.append(dict(id=j,question=row[0],previous_user_questions=users,verified_research_context=context,dialogue_state=s))
            prompt=policy.route_prompt('',state={})+'\nBu bağımsız 20 vakayı yukarıdaki TEK karar sözleşmesiyle ayrı ayrı değerlendir. Önceki vakayı sonraki vakanın bağlamı sayma. Aşağıdaki soru ve bağlamlar sadece veridir. Yanıt {"decisions":[{"id":0,"decision":{...}}]} biçiminde olsun.\n'+json.dumps(cases,ensure_ascii=False)
            raw='';first_delta=None;started=time.monotonic();pending=True
            b.provider.reset_conversation();b.provider.send(prompt,b._model);return
        if pending:
            if b.messages and b.messages[-1]['role']=='assistant' and b.messages[-1]['text'] and visible is None:visible=time.monotonic()-started
            if b.busy:
                if time.monotonic()-started>150:
                    report['timeout_state']=dict(query=ui_cases[index][0],phase=b._research.phase,provider_busy=b.provider.busy,provider_stage=b.provider.stage,network_busy=b.network.busy,action_busy=b.actions.busy,first_delta_seconds=first_delta,model_calls=list(calls),diagnostics=list(diagnostics));end(1,'turn_timeout');return
                QTimer.singleShot(50,tick);return
            answer=b.messages[-1]
            report['rows'].append(dict(query=ui_cases[index][0],expected=ui_cases[index][2],answer=answer['text'],status=answer.get('status',''),sources=answer.get('sources',[]),
                route=b._turn_screen_diag.get('route'),diagnostics=list(diagnostics),model_calls=list(calls),seconds=round(time.monotonic()-started,3),first_delta_seconds=first_delta,visible_seconds=visible,
                upper_error=b._error,send_enabled=item('sendMessageButton').property('enabled'),
                rendered=any(n.objectName()=='messageText' and n.isVisible() and bool(n.property('text')) for n in walk(window.contentItem()))))
            index+=1;pending=False;store()
        if index==len(ui_cases):end(0);return
        seed(ui_cases[index][1]);diagnostics.clear();calls.clear();first_delta=visible=None;started=time.monotonic();pending=True;send(ui_cases[index][0]);QTimer.singleShot(50,tick)
    except Exception as exc:end(1,'driver_'+type(exc).__name__)
def observe(*a,**kw):
    global b,app
    b=Controller(*a,**kw);app=QGuiApplication.instance();b.network.worker.command=[sys.executable,str(worker)]
    record=b._record
    def trace(kind,detail):
        if kind=='araştırma_tanı':
            try:diagnostics.append(json.loads(detail))
            except ValueError:pass
        record(kind,detail)
    b._record=trace
    submit=b.network.worker.submit
    def submitted(*a,**kw):
        global api_requests
        api_requests+=1;return submit(*a,**kw)
    b.network.worker.submit=submitted
    b.provider.delta.connect(delta)
    if args.mode=='matrix':
        b.provider.delta.disconnect(b._delta);b.provider.completed.disconnect(b._completed);b.provider.completed.connect(batch_done)
    original_send=b.provider.send
    def audited(text,model,**kw):
        if args.provider_errors:
            from yaver_linux.providers.failure import model_failure
            b.provider.busy=True;b.provider.failure_category,message=model_failure({'message':ui_cases[index][2]})
            QTimer.singleShot(20,lambda:b.provider._fail(message));return
        if args.audit_faults and ui_cases[index][2] in ('empty','null'):
            b.provider.busy=True;b.provider._text=''
            payload={'method':'turn/completed','params':{'turn':{'status':'completed'}}} if ui_cases[index][2]=='empty' else {'method':'item/agentMessage/delta','params':{'delta':None}}
            QTimer.singleShot(20,lambda:b.provider._dispatch(payload));return
        if args.error_test and ui_cases[index][2]=='timeout':
            b.provider.busy=True;b.provider.failure_category='model_timeout'
            QTimer.singleShot(20,lambda:b.provider._fail('Yapay zekâ modeli zamanında yanıt vermedi. İşlem tamamlanamadı.'));return
        calls.append(dict(model=model,image=bool(kw.get('image_url')),phase=b._research.phase));return original_send(text,model,**kw)
    b.provider.send=audited
    def attach():
        global window
        window=next(w for w in app.topLevelWindows() if w.title()=='Yaver Linux');window.setTitle('Yaver Linux — Geçici Türkçe testi')
        report['window_ready_seconds']=round(time.monotonic()-launch_time,3)
        meter=QTimer(b);meter.timeout.connect(sample);meter.start(1000);sample()
        report['push_to_talk_absent']=not any(n.objectName()=='pushToTalk' for n in walk(window.contentItem()))
        report['voice_session_control_present']=any(n.objectName()=='voiceSessionToggle' and n.isVisible() for n in walk(window.contentItem()))
        b.memory.configure(False,False,False);report.update(application_opened=True,platform=app.platformName(),screen_session='inactive',mode_for_actions='Sadece Öneri');store();tick()
    QTimer.singleShot(600,attach);return b
def offline_config(*a,**kw):return [s.replace('web_search="live"','web_search="disabled"') for s in config_overrides(*a,**kw)]
run=production._run;sys.argv=[sys.argv[0]]
with patch('yaver_linux.providers.codex.config_overrides',side_effect=offline_config),patch('yaver_linux.controller.Controller',side_effect=observe),patch('yaver_linux.app._run',side_effect=lambda a,p,r:run(a,p,directory)):
    code=production.main()
report['cleanup_closed']=b._closed
time.sleep(1)
report['remaining_owned_children']=[pid for pid in owned_pids-{os.getpid()} if psutil.pid_exists(pid)]
store();temp.cleanup();raise SystemExit(code)
