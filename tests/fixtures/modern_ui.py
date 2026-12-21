"""Actual production QML, own-window captures, temporary profile, no web API."""
import argparse,json,os,sys,tempfile,time
os.environ.setdefault('YAVER_SKIP_SETUP_WIZARD','1')  # simulate an installed user; wizard has its own tests
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--exercise',action='store_true');args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
from PySide6.QtCore import QTimer,QPointF,Qt,QObject,QMetaObject
from PySide6.QtGui import QGuiApplication,QInputMethodEvent
from PySide6.QtTest import QTest
from yaver_linux import app as production
from yaver_linux.controller import Controller
from shiboken6 import isValid
runtime=tempfile.TemporaryDirectory(prefix='jarvis-modern-');directory=Path(runtime.name);os.environ['XDG_DATA_HOME']=str(directory/'data')
from yaver_linux.preferences import Preferences
Preferences(directory).set(spokenReplies=False,addressName='Enes')
if args.exercise:
 from yaver_linux.network.budget import SearchBudget
 quota=SearchBudget(directory/'search-budget.sqlite3')
 for _ in range(quota.daily_limit):quota.reserve()
report={'profile':'temporary','entrypoint':'yaver_linux.app.main','network':'disabled','checks':[],'captures':[]};backend=window=app=None
sizes=[(1420,940),(1270,850),(1100,780),(950,730),(800,700),(760,700)];index=0
PUBLIC=[dict(role='user',text='Selam Yaver, bugün bilgisayarımın durumu nasıl?',time='14:30',status=''),dict(role='assistant',text='Merhaba! Sistem durumunu yerel ölçümlerden kontrol edebilirim.\n\nİstersen RAM, işlemci veya disk kullanımından başlayabiliriz.',time='14:30',status=''),dict(role='user',text='Bir de şu komutu açıklar mısın?',time='14:31',status=''),dict(role='assistant',text='Bu komut geçerli klasörün içeriğini listeler:\n```fish\nls -lah\n```\nKomutu burada çalıştırmadım.',time='14:31',status='')]
def walk(n):
 if not isValid(n):return
 yield n
 for c in n.childItems():yield from walk(c)
def item(name):return next(n for n in walk(window.contentItem()) if n.objectName()==name and n.isVisible())
def click(n):QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,n.mapToScene(QPointF(n.width()/2,n.height()/2)).toPoint())
def check(name,passed):report['checks'].append(dict(name=name,passed=bool(passed)))
def send(text):
 composer=item('messageComposer');composer.forceActiveFocus();ev=QInputMethodEvent();ev.setCommitString(text);QGuiApplication.sendEvent(composer,ev);click(item('sendMessageButton'))
def finish(code=0):
 report['exit_code']=code;(args.output/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));app.exit(code)
def exercise():
 try:
  def exists(name):
   return any(n.objectName()==name and n.isVisible() for n in walk(window.contentItem()))
  check('orb_closed_by_default',not exists('jarvisOrb') and not backend.orbPanelOpen)
  before=item('chatPanel').width();click(item('toggleOrbPanel'));QTest.qWait(100)
  panel=item('jarvisIdentity');chat=item('chatPanel')
  check('panel_right_no_overlay',panel.mapToScene(QPointF()).x()>=chat.mapToScene(QPointF()).x()+chat.width()-1)
  check('chat_narrows',chat.width()<before)
  orb=item('jarvisOrb');phase=orb.property('phase');QTest.qWait(150);check('orb_animation',orb.property('phase')!=phase);check('no_false_listening',not backend.voice.microphoneActive and orb.property('voiceState')!='listening')
  capture('panel-open-narrow')
  from yaver_linux.preferences import Preferences
  check('open_preference_saved',Preferences(directory).values['orbPanelOpen'])
  click(item('toggleOrbPanel'));QTest.qWait(100)
  check('orb_unloaded_and_chat_widens',not exists('jarvisOrb') and abs(item('chatPanel').width()-before)<2)
  check('closed_preference_saved',not Preferences(directory).values['orbPanelOpen'])
  check('status_details_closed_by_default',not exists('braveBudgetStatus'))
  check('status_badge_excludes_brave_quota','50/50' not in item('researchStatusPanel').property('text'))
  click(item('researchStatusPanel'));QTest.qWait(100)
  check('budget_panel_matches_ledger','50/50' in item('braveBudgetStatus').property('text'))
  check('renewal_is_known','bilgisi yok' not in item('quotaRenewal').property('text'))
  backend.network.operation='weather';backend.network.error_code='rate_limit';backend.network._busy=True;backend.network.changed.emit();QTest.qWait(20)
  check('weather_error_is_not_brave','50/50' in item('braveBudgetStatus').property('text'))
  backend.network.operation='search';backend.network.changed.emit();QTest.qWait(20);check('research_activity_visible',item('researchActivityStatus').property('text')=='Araştırılıyor…')
  backend.network._busy=False;backend.network.changed.emit();QTest.qWait(20);check('brave_rate_limit_visible','hız sınırı' in item('researchActivityStatus').property('text'))
  backend.network.error_code='auth';backend.network.changed.emit();QTest.qWait(20);check('brave_auth_error_visible','Erişim doğrulanamadı'==item('researchActivityStatus').property('text'))
  backend.network.error_code='';backend.network.operation='';backend.network.changed.emit()
  backend._authenticated=False;backend.stateChanged.emit();QTest.qWait(20);check('model_disconnected_honest',item('modelConnectionStatus').property('text')=='Bağlantı kapalı');backend._authenticated=True;backend.stateChanged.emit()
  QTest.keyClick(window,Qt.Key_Escape);QTest.qWait(50)
  check('voice_control',bool(item('voiceSessionToggle')));check('screen_control',bool(item('startScreenShare')));check('no_push_to_talk',not any(n.objectName()=='pushToTalk' for n in walk(window.contentItem())))
  voice=backend.voice
  for continuous in (False,True):
   voice._state='speaking';voice._active=continuous;voice._continuous=continuous;voice.changed.emit();QTest.qWait(30)
   visible=[n.objectName() for n in walk(window.contentItem()) if n.isVisible() and n.property('text')=='Sesi durdur' and n.objectName()]
   check('one_stop_action_'+str(continuous),visible==['stopSpeech' if continuous else 'voiceSessionToggle'])
  voice._state='idle';voice._active=False;voice._continuous=False;voice.changed.emit()
  check('only_two_modes',item('modeSelector').property('count')==2)
  check('advice_bulb',item('modeSymbol').property('kind')=='bulb')
  backend._messages=[];backend.messagesChanged.emit();send('17 çarpı 19');check('composer_real_send',backend.messages[-1]['text']=='323.')
  composer=item('messageComposer');composer.forceActiveFocus();count=len(backend.messages);QTest.keyClick(window,Qt.Key_Return,Qt.ShiftModifier);check('shift_enter_newline','\n' in composer.property('text') and len(backend.messages)==count)
  composer.setProperty('text','2+2');QTest.keyClick(window,Qt.Key_Return);check('enter_sends',backend.messages[-1]['text']=='4.')
  box=item('modeSelector');box.setProperty('currentIndex',1);box.activated.emit(1)
  check('root_not_granted_before_confirmation',backend.mode=='Sadece Öneri')
  dialog=window.findChild(QObject,'rootModeDialog');QMetaObject.invokeMethod(dialog,'reject');QTest.qWait(20)
  check('root_rejection_keeps_advice',backend.mode=='Sadece Öneri' and box.property('currentIndex')==0)
  for mode in ('Root','Sadece Öneri'):
   box=item('modeSelector');box.setProperty('currentIndex',['Sadece Öneri','Root'].index(mode));box.activated.emit(box.property('currentIndex'))
   if mode=='Root':
    dialog=window.findChild(QObject,'rootModeDialog');check('root_dialog_visible',dialog.property('visible'));QMetaObject.invokeMethod(dialog,'accept')
   check('mode_'+mode,backend.mode==mode)
   check('mode_symbol_'+mode,item('modeSymbol').property('kind')==('shield' if mode=='Root' else 'bulb'))
  chat_menu_btn=item('chatActionsMenuButton');check('chat_actions_menu_button',bool(chat_menu_btn))
  click(chat_menu_btn);QTest.qWait(50)
  hist_item=window.findChild(QObject,'menuChatHistory');hist_item.triggered.emit();QTest.qWait(50)
  dialog=window.findChild(QObject,'savedConversations');check('history_popup',dialog.property('visible'));QMetaObject.invokeMethod(dialog,'close')
  new_item=window.findChild(QObject,'menuNewChat');new_item.triggered.emit();QTest.qWait(50);check('new_conversation',not backend.messages)
  check('empty_list_without_welcome_card',item('messageHistory').property('count')==0
        and not exists('emptyChatGreeting') and item('conversationTitle').property('text')=='Merhaba Enes')
  window.resize(1420,940);QTest.qWait(100);capture('empty');window.resize(800,700);QTest.qWait(100)
  backend._messages=PUBLIC.copy();backend.messagesChanged.emit()
  keys=list(window.property('pageKeys').toVariant())
  sections=list(window.property('sections').toVariant())
  nav=list(window.property('navigationItems').toVariant())
  labels=[entry.get('title', sections[keys.index(entry['key'])]) for entry in nav]
  check('sidebar_order',labels==['Genel Bakış','Yaver','Bilgisayarım','Güvenlik','Görevler','Öğrenme Merkezi','Bilgi Merkezi','Geçmiş','Ayarlar'])
  for key in ('overview','yaver','health','hardware','software','security','automation','learning','knowledge','logs'):
   click(item('nav_'+key))
   QTest.qWait(70)
   check('page_'+key,window.property('page')==keys.index(key))
  check('no_tasks_page_and_ops_in_logs',window.property('settingsIndex')==keys.index('settings') and not exists('tasksPage') and window.findChild(QObject,'automationPage') is not None and window.findChild(QObject,'learningCenterPage') is not None and window.findChild(QObject,'systemHealthPage') is not None and window.findChild(QObject,'securityPage') is not None and exists('operationsHistoryTab'))
  click(item('nav_overview'));QTest.qWait(50)
  QMetaObject.invokeMethod(item('messageHistory'),'positionViewAtEnd');QTest.qWait(100)
  click(item('copyCode'));check('copy_code',QGuiApplication.clipboard().text()=='ls -lah')
  backend._messages=[dict(role='assistant',time='Test',status='',text=('Uzun yanıt örneği. '*20+'\n')*80)];backend.messagesChanged.emit();QTest.qWait(100)
  history=item('messageHistory');history.setProperty('followTail',False);history.setProperty('contentY',history.property('originY')+40);QTest.qWait(50);position=history.property('contentY')-history.property('originY')
  backend._messages.append(dict(role='assistant',time='Test',status='',text='Yeni mesaj.'));backend.messagesChanged.emit();QTest.qWait(100)
  report['scroll_positions']=[position,history.property('contentY')-history.property('originY')];check('reading_position_preserved',abs(history.property('contentY')-history.property('originY')-position)<3)
  backend.clearConversation()
  send('Python en güncel sürüm kaç?')
  # The controlled model/network path is explicitly simulated, not live research.
  QTimer.singleShot(250,after_error)
 except Exception as e:report['error']=type(e).__name__;finish(1)
def after_error():
 check('error_visible','kota' in backend.messages[-1]['text'].lower());check('banner_matches_chat',backend.errorMessage==backend.messages[-1]['text']);capture('error')
 window.resize(1420,940);QTest.qWait(100);capture('error-1420x940');window.resize(800,700);QTest.qWait(100)
 backend._messages[-1]['text']='Brave günlük arama kotası doldu. '+('Ayrıntılı kontrollü hata açıklaması. '*70);backend._messages[-1]['status']='Tamamlanamadı';backend.messagesChanged.emit();QTest.qWait(100);capture('long-error')
 item('messageComposer').setProperty('text','Uzun taslak. '*200);QTest.qWait(100);capture('long-draft');item('messageComposer').setProperty('text','')
 finish(0 if all(x['passed'] for x in report['checks']) else 1)
def capture(label):
 panel=item('chatPanel');composer=item('composerFrame')
 banner=next(n for n in walk(window.contentItem()) if n.objectName()=='chatErrorBanner')
 last=backend.messages[-1] if backend.messages else {}
 duplicate=(last.get('role')=='assistant' and last.get('status')=='Tamamlanamadı' and last.get('text')==backend.errorMessage)
 check('error_visibility_'+label,banner.isVisible()==bool(backend.errorMessage and not duplicate))
 if banner.isVisible():
  pos=banner.mapToScene(QPointF(0,0));left=panel.mapToScene(QPointF(0,0)).x()
  check('banner_only_in_chat_'+label,pos.x()>=left and pos.x()+banner.width()<=left+panel.width()+1)
 point=composer.mapToScene(QPointF(0,0));check('composer_within_'+label,point.x()>=0 and point.y()+composer.height()<=window.height()+1)
 for name in ('voiceSessionToggle','startScreenShare','modeSelector'):
  node=item(name);pos=node.mapToScene(QPointF(0,0));check(name+'_within_'+label,pos.x()>=0 and pos.x()+node.width()<=window.width()+1)
 tools=item('conversationTools')
 names=('voiceSessionToggle','screenShareTool','modeSelector','toggleOrbPanel','researchStatusPanel','voiceSetup','retryVoice','stopSpeech')
 buttons=[node for node in tools.childItems() if node.isVisible() and node.objectName() in names]
 frames=[(node.x(),node.y(),node.width(),node.height()) for node in buttons]
 rows=len({y for _,y,_,_ in frames})
 check('controls_fit_'+label,all(x>=0 and x+w<=tools.width()+1 and y+h<=tools.height()+1 for x,y,w,h in frames))
 check('controls_separate_'+label,all(a[0]+a[2]<=b[0] or b[0]+b[2]<=a[0] or a[1]+a[3]<=b[1] or b[1]+b[3]<=a[1]
                                      for i,a in enumerate(frames) for b in frames[i+1:]))
 check('responsive_rows_'+label,rows==1 if window.width()>=1420 else 1<=rows<=2)
 report.setdefault('control_rows',{})[label]=rows
 path=args.output/(label+'.png');check('capture_'+label,window.grabWindow().save(str(path)));report['captures'].append(str(path))
def tick():
 global index
 try:
  if index<len(sizes):
   w,h=sizes[index];window.resize(w,h);index+=1;QTimer.singleShot(250,lambda:(capture(str(w)+'x'+str(h)),tick()));return
  if args.exercise:exercise()
  else:finish()
 except Exception as e:report['error']=type(e).__name__;finish(1)
def observe(*a,**kw):
 global backend,app
 backend=Controller(*a,**kw);app=QGuiApplication.instance();backend.memory.configure(False,False,False)
 backend._authenticated=True;backend._models=[{'id':'fixture','inputModalities':['text']}];backend._model='fixture'
 def reply(text,model='',**kw):
  def complete():
   if backend._research.phase:
    backend._delta(json.dumps({'route':'research','query':'Python latest stable release','risk':'release','time':'now',
                               'focus':{'need':'current_fact','dimensions':['son kararlı sürüm']}}));backend._completed('completed')
   else:backend._delta('Merhaba!');backend._completed('completed')
  QTimer.singleShot(10,complete)
 backend.provider.send=reply
 offline=directory/'network.py';offline.write_text('import sys,json\nfor line in sys.stdin:\n d=json.loads(line);print(json.dumps(dict(error="Brave günlük arama kotası doldu (50/50). Testte yeni arama yapılmadı.",**{k:d.get(k,"") for k in ("request_id","conversation_id","turn_id")})),flush=True)\n')
 backend.network.worker.command=[sys.executable,str(offline)]
 def attach():
  global window
  window=next(w for w in app.topLevelWindows() if w.title()=='Yaver Linux');report['platform']=app.platformName();report['scale']=window.devicePixelRatio();backend._messages=PUBLIC.copy();backend.messagesChanged.emit();tick()
 QTimer.singleShot(600,attach);return backend
run=production._run;sys.argv=[sys.argv[0],'--smoke-test']
# Stop the production smoke timer from ending the interaction sequence early.
shot=QTimer.singleShot
with patch('yaver_linux.controller.Controller',side_effect=observe),patch('yaver_linux.app._run',side_effect=lambda a,p,r:run(a,p,directory)),patch.object(QTimer,'singleShot',side_effect=lambda ms,cb:shot(30000 if ms==4000 else ms,cb)):
 code=production.main()
report['cleanup_closed']=backend._closed;(args.output/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));runtime.cleanup();raise SystemExit(code)
