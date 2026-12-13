"""Opt-in live research through production app.main/QML and real providers.

Only public scripted questions/answers. Existing keyring is used; no secret
is printed, replaced or copied. Real calls use the existing usage ledger.
"""
import argparse,json,os,sys,tempfile,time,re,sqlite3
os.environ.setdefault('YAVER_SKIP_SETUP_WIZARD','1')  # simulate an installed user; wizard has its own tests
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
p=argparse.ArgumentParser();p.add_argument('--questions',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--simulate-error',action='store_true');p.add_argument('--audit',action='store_true');p.add_argument('--daily-cap',type=int,default=42);p.add_argument('--max-calls',type=int,default=32);p.add_argument('--single-pass',action='store_true');p.add_argument('--resume',action='store_true');p.add_argument('--screenshots',type=Path);p.add_argument('--lab-evidence',type=Path);args=p.parse_args()
if args.single_pass and args.simulate_error:p.error('Single-pass acceptance requires real providers')
if args.lab_evidence and args.simulate_error:p.error('Real saved evidence cannot be combined with simulated errors')
questions=json.loads(args.questions.read_text())
questions=[{'text':q} if isinstance(q,str) else q for q in questions]
def usage():
    c=sqlite3.connect('file:'+str(ROOT/'.runtime/search-budget.sqlite3')+'?mode=ro',uri=True)
    try:return c.execute("SELECT coalesce(sum(used),0) FROM usage WHERE period LIKE 'month:%'").fetchone()[0]
    finally:c.close()
initial_usage=usage();diagnostics=[]
def safe_public(text):
    # Scripted public responses only; redact the entire value, not the 800-char
    # event-log prefix. Never use this fixture for personal queries.
    text=re.sub(r'(?:sk-[\w-]{8,}|eyJ[\w-]+\.[\w-]+\.[\w-]+)','[gizlendi]',text)
    text=re.sub(r'(?i)(bearer\s+)\S+',r'\1[gizlendi]',text)
    return re.sub(r'/home/[^/\s]+','/home/[kullanıcı]',text)[:14000]
from PySide6.QtCore import QTimer,QPointF,Qt
from PySide6.QtGui import QGuiApplication,QInputMethodEvent
from PySide6.QtTest import QTest
from yaver_linux import app as production
from yaver_linux.controller import Controller
from yaver_linux.preferences import Preferences
from yaver_linux.security import redact
from shiboken6 import isValid

temp=tempfile.TemporaryDirectory(prefix='jarvis-research-live-');directory=Path(temp.name)
os.environ['XDG_DATA_HOME']=str(directory/'data')
saved=Preferences(ROOT/'.runtime').values
Preferences(directory).set(autoConnect=True,rememberSession=bool(saved['rememberSession']),selectedMode='Sadece Öneri',spokenReplies=False,
    voiceEnabled=False,searchProvider=saved['searchProvider'],braveConfigured=bool(saved['braveConfigured']),searchEndpoint=saved['searchEndpoint'])
app=b=window=None;index=0;pending=False;began=time.monotonic();network_result=None
public_phases=[]
report={'entrypoint':'yaver_linux.app.main','profile':'temporary','questions':[],'saved_key_configured':bool(saved['braveConfigured']),'simulated_network_failure':args.simulate_error}
if args.lab_evidence:report.update(retrieval_mode='previously_fetched_real_Brave_data',new_brave_calls_in_ui=0)
def shared_budget():
    from yaver_linux.network.budget_status import snapshot
    return snapshot(ROOT/'.runtime/search-budget.sqlite3')
def sync_budget():
    # Only the live worker charges the original ledger. The temporary profile's
    # preflight/panel see a read-only snapshot of the same real counters.
    source=sqlite3.connect((ROOT/'.runtime/search-budget.sqlite3').as_uri()+'?mode=ro',uri=True)
    target=sqlite3.connect(directory/'search-budget.sqlite3')
    try:source.backup(target)
    finally:target.close();source.close()
    (directory/'search-budget.sqlite3').chmod(0o600)
if args.single_pass:
    sync_budget();report.update(single_pass=True,budget_before=shared_budget(),requested=[q['text'] for q in questions])
    if args.output.exists():
        if not args.resume:raise SystemExit('Existing live results protected; use --resume')
        old=json.loads(args.output.read_text())
        if old.get('requested')!=report['requested']:raise SystemExit('Question list changed; refusing replay')
        report=old;index=len(report['questions'])
        if report.get('in_flight') and not (report['questions'] and report['questions'][-1]['query']==report['in_flight']['query']):
            report['questions'].append(dict(query=report['in_flight']['query'],interrupted=True,status='Doğrulanamadı',reason='previous_run_interrupted_no_replay'))
            index+=1
        report.pop('in_flight',None)
        report.pop('exit_code',None);report.pop('reason',None)
        if index>=len(questions):
            temp.cleanup();print('All questions already recorded; no GUI, model or Brave replay.');raise SystemExit(0)
def walk(node):
    if not isValid(node):return
    yield node
    for child in node.childItems():yield from walk(child)
def item(name):return next(n for n in walk(window.contentItem()) if n.objectName()==name and n.isVisible())
def send(text):
    node=item('messageComposer');node.forceActiveFocus();event=QInputMethodEvent();event.setCommitString(text);QGuiApplication.sendEvent(node,event)
    button=item('sendMessageButton')
    QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,button.mapToScene(QPointF(button.width()/2,button.height()/2)).toPoint())
    if (not b.messages or len(b.messages)<2 or b.messages[-2]['text']!=text) and not any(m.get('showSources') for m in b.messages):raise RuntimeError('ui_message_not_submitted')
def store():
    args.output.parent.mkdir(parents=True,exist_ok=True)
    pending_file=args.output.with_suffix('.tmp');pending_file.write_text(json.dumps(report,ensure_ascii=False,indent=2));pending_file.replace(args.output)
def end(code,reason=''):
    report.update(exit_code=code,reason=reason,budget_reservations=usage()-initial_usage)
    if args.single_pass:report['budget_after']=shared_budget()
    if args.lab_evidence and index==len(questions):
        try:
            node=item('nav_settings');QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,node.mapToScene(QPointF(node.width()/2,node.height()/2)).toPoint());QTest.qWait(150)
            report['settings_opened']=window.property('page')==window.property('settingsIndex')
            if args.screenshots:window.grabWindow().save(str(args.screenshots/'settings.png'))
        except Exception:report['settings_opened']=False
    store();app.exit(code)
def tick():
    global index,pending,began,network_result
    try:
        if not b.memory.ready or b.memory.busy:QTimer.singleShot(100,tick);return
        if not b.authenticated or not b.models:
            if time.monotonic()-began>40:end(1,'account_or_model_unavailable');return
            QTimer.singleShot(100,tick);return
        if pending:
            if b.busy:
                if time.monotonic()-began>195:
                    row={'query':questions[index]['text'],'timeout':True,'diagnostics':list(diagnostics)}
                    if args.single_pass:
                        row.update(budget_reservations=usage()-report['in_flight']['usage'],budget_before=report['in_flight']['budget'],budget_after=shared_budget(),brave_http_attempts=sum(len(d.get('http',[])) for d in diagnostics));report.pop('in_flight',None)
                    report['questions'].append(row);b.cancelResponse();end(1,'research_timeout');return
                QTimer.singleShot(100,tick);return
            answer=b.messages[-1]
            report['questions'].append({'query':questions[index]['text'],'answer':safe_public(answer['text']) if args.audit else redact(answer['text'])[:12000],'status':answer.get('status',''),
                'answer_characters':len(answer['text']),'answer_record_is_excerpt':len(answer['text'])>(14000 if args.audit else 800),
                'sources':answer.get('sources',[]),'source_cards_visible':bool(answer.get('showSources')),
                'source_links_rendered':sum(n.objectName()=='sourceLink' and n.isVisible() and bool(n.property('enabled')) for n in walk(window.contentItem())),
                'network_result':network_result,'route':b._turn_screen_diag.get('route'),
                'rendered':any(n.objectName()=='messageText' and n.isVisible() and bool(n.property('text')) for n in walk(window.contentItem())),
                'elapsed':round(time.monotonic()-began,2),'diagnostics':list(diagnostics),'model_phases':list(public_phases),'research_verified':bool(answer.get('researchVerified'))})
            if args.lab_evidence:report['questions'][-1]['model_info']={k:getattr(b.provider,k,'') for k in ('requested_model','configured_model','model_provider','routed_model')}
            if args.single_pass:
                row=report['questions'][-1];trace=[d for d in diagnostics if isinstance(d.get('http'),list)]
                row.update(budget_reservations=usage()-report['in_flight']['usage'],budget_before=report['in_flight']['budget'],budget_after=shared_budget(),
                           brave_http_attempts=sum(len(d['http']) for d in trace),brave_http_responses=sum(sum(e.get('status') is not None for e in d['http']) for d in trace),
                           error_category=b.network.errorCategory,mode=b.mode)
                if args.screenshots:
                    args.screenshots.mkdir(parents=True,exist_ok=True);capture=args.screenshots/f'question-{index+1:02d}.png';window.grabWindow().save(str(capture));row['screenshot']=str(capture)
                report.pop('in_flight',None)
            index+=1;pending=False;store()
            if index==len(questions):end(0);return
            if args.single_pass and (b.network.errorCategory in ('quota','quota_daily','quota_monthly') or any(d.get('reason')=='model_quota' for d in diagnostics)):
                end(2,'quota_exhausted');return
        network_result=None;diagnostics.clear();public_phases.clear()
        if not args.lab_evidence and usage()-initial_usage>=args.max_calls:end(2,'live_budget_reached');return
        if args.single_pass:
            balance=shared_budget()
            if not balance['known']:end(2,'budget_unknown');return
            if balance['state']!='available' and not args.lab_evidence:end(2,'quota_exhausted');return
            sync_budget();report['in_flight']={'index':index,'query':questions[index]['text'],'usage':usage(),'budget':balance};store()
        if questions[index].get('new_chat'):
            button=next(n for n in walk(window.contentItem()) if n.isVisible() and n.property('text')=='Yeni sohbet')
            QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,button.mapToScene(QPointF(button.width()/2,button.height()/2)).toPoint())
        if args.lab_evidence:(directory/'question-index.json').write_text(json.dumps({'index':index}))
        send(questions[index]['text']);pending=True;began=time.monotonic()
        QTimer.singleShot(100,tick)
    except Exception as exc:end(1,'driver_'+type(exc).__name__)
def received(result):
    global network_result
    network_result={'provider':result.get('provider'),'evidence_count':len(result.get('evidence',[])),
        'source_count':len(result.get('sources',[])),'cached':result.get('cached',False),
        'evidence':[dict(url=p.get('url'),text=safe_public(p.get('text','')),published=p.get('published'),provenance=p.get('provenance')) for p in result.get('evidence',[])] if args.audit else [],'resolved_query':result.get('query',''),'plan':result.get('research_plan',{}),'diagnostics':result.get('diagnostics',{}),'warning':redact(result.get('warning','')),'result_text':redact(result.get('text',''))[:1000],'sources':result.get('sources',[])}
def failed(message):
    global network_result
    network_result={'error':redact(message)}
def observe(*a,**kw):
    global b,app
    b=Controller(*a,**kw);app=QGuiApplication.instance()
    original_record=b._record
    def record(kind,detail):
        if kind=='araştırma_tanı':
            try:diagnostics.append(json.loads(detail))
            except ValueError:pass
        original_record(kind,detail)
    b._record=record
    completed=b._research.completed
    def complete(status):
        if args.audit and b._research.phase:public_phases.append(dict(phase=b._research.phase,status=status,output=safe_public(b._research.buffer)))
        return completed(status)
    b._research.completed=complete
    # Charge every real Brave attempt to the existing app ledger; do not reset
    # or bypass its daily/monthly limits by creating a fresh test profile.
    b.network.worker.command=[sys.executable,'-m','yaver_linux.network.worker','--budget',str(ROOT/'.runtime/search-budget.sqlite3'),'--daily-cap',str(args.daily_cap)]
    if args.lab_evidence:
        # Independent experiment only: real saved HTTP evidence, real model,
        # production QML. There is no Brave/network fallback in this worker.
        b.network.worker.command=[sys.executable,str(ROOT/'tools/brave_research_lab.py'),'cached-worker','--evidence',str(args.lab_evidence.resolve()),'--question-index',str(directory/'question-index.json')]
        # Cached evidence spends no Brave quota; the shared ledger is not edited.
        b._research.quota_available=lambda:True
        import importlib.util
        from yaver_linux.network import research_policy as policy
        spec=importlib.util.spec_from_file_location('brave_ui_lab',ROOT/'tools/brave_research_lab.py')
        lab=importlib.util.module_from_spec(spec);spec.loader.exec_module(lab)
        # These policies exist only in this temporary experiment process.
        policy.curate=lab.lab_curate
        policy.grounded=lambda raw,pages:(lambda v:(v['lexically_supported'],v['rejected']))(lab.check_claims(policy.obj(raw),pages))
        original_prompt=policy.evidence_prompt
        policy.evidence_prompt=lambda query,pages,plan=None:original_prompt(query,pages,plan)+'\nDeney: En çok 3 kısa ana iddia. Kısmi yanıt verebilirsin; ikincil kaynağa dayalı iddiayı kaynağa atfet, resmî teyit dememelisin. Her iddiaya event_status: unknown|planned|completed ve yalnız alıntıda açık olay tarihi varsa saat dilimli event_at ekle. Yayın tarihini olay tarihi yerine koyma. Olay tarihini bilmiyorsan event_at boş olsun. En son olduğu doğrulanmıyorsa bunu uncertainty alanında belirt.'
        original_render=policy.render
        policy.render=lambda claims,pages:original_render(claims,pages)+(' Bu yanıt okunan kaynaklarla sınırlıdır; en güncel olma ve tam kapsam ayrıca doğrulanmadı.' if claims and getattr(b,'_lab_uncertainty',False) else '')
        previous_complete=b._research.completed
        def lab_complete(status):
            if b._research.phase=='draft':
                try:b._lab_uncertainty=bool(policy.obj(b._research.buffer).get('uncertainty'))
                except ValueError:b._lab_uncertainty=True
            return previous_complete(status)
        b._research.completed=lab_complete
    if args.simulate_error:
        fixture=directory/'failure_worker.py'
        fixture.write_text('import sys,json\nfor line in sys.stdin:\n d=json.loads(line);r={k:d.get(k,\"\") for k in (\"request_id\",\"conversation_id\",\"turn_id\")};r[\"error\"]=\"Brave Search anahtarı geçersiz veya reddedildi (HTTP 401).\";r[\"error_code\"]=\"auth\";r[\"diagnostics\"]={\"stage\":\"retrieval_failed\",\"reason\":\"auth\",\"http\":[{\"status\":401}]};print(json.dumps(r),flush=True)\n')
        b.network.worker.command=[sys.executable,str(fixture)]
    b.network.answer.connect(received);b.network.failed.connect(failed)
    def attach():
        global window
        window=next(w for w in app.topLevelWindows() if w.title()=='Yaver Linux')
        window.setTitle('Yaver Linux — Geçici araştırma testi');window.resize(1420,940);report.update(platform=app.platformName(),application_opened=True);store()
        b.memory.configure(False,False,False);tick()
    QTimer.singleShot(600,attach);return b
run=production._run;sys.argv=[sys.argv[0]]
with patch('yaver_linux.controller.Controller',side_effect=observe),patch('yaver_linux.app._run',side_effect=lambda a,p,r:run(a,p,directory)):
    code=production.main()
report['cleanup_closed']=b._closed;store();temp.cleanup();raise SystemExit(code)
