"""Live acceptance orchestrator: real Brave navigation, UI, portal, model and mic.

Only synthetic pages and boolean/numeric evidence. No pixels, spoken words,
model prose, account data or tokens are written to artifacts.
"""
import json
import os
import re
import subprocess
import sys
import time
import base64
from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage
from yaver_linux.security import PolicyError


SERVER = r'''
import http.server,json,os,sys
from pathlib import Path
root=Path(sys.argv[1]);os.chdir(root)
class Handler(http.server.SimpleHTTPRequestHandler):
 def log_message(self,*a):pass
 def end_headers(self):
  self.send_header('Cache-Control','no-store');super().end_headers()
 def do_GET(self):
  if self.path.startswith('/seen/'):
   page=self.path.rsplit('/',1)[-1]
   if page in ('A','B','C'):(root/'seen.json').write_text(json.dumps({'page':page}))
   self.send_response(204);self.end_headers();return
  if self.path.split('?')[0] not in ('/A.html','/B.html','/C.html','/state.json'):
   self.send_response(404);self.end_headers();return
  super().do_GET()
server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
(root/'port').write_text(str(server.server_port));server.serve_forever()
'''


class SequenceDriver:
    def __init__(self, context):
        self.g=context;self.state='account';self.since=time.monotonic()
        self.scene='A';self.index=0;self.waiting_voice=False;self.browser=None
        self.voice_states=[];self.rows=[];self.frame_rows=[];self.last_pair=0
        self.local_scene=None;self.local_seen=0;self.context_questions=set();self.non_test_inputs=0
        self.names={'A':'alfa','B':'beta','C':'gamma'}
        self.colors={'A':(17,213,94),'B':(242,42,176),'C':(37,98,231)}
        self.questions=[('A','Hangi sayfa açık?',False),
                        ('B','Peki şimdi neredeyim?',False),
                        ('B','Bu sayfa hakkında bilgi ver.',False),
                        ('B','Burayı anlat.',False),
                        ('C','Peki şimdi neredeyim?',True),
                        ('C','Bu sayfa ne?',True),
                        ('C','Şimdi ne açtım?',True),
                        ('C','Burada ne yazıyor?',False),
                        ('B','Peki şimdi neredeyim?',False),
                        ('A','Bu sayfa hakkında bilgi ver.',False)]
        if context['args'].humanlike:
            self.questions=[('A','jarvis bi baksana nerdeyim şuan',False),
                            ('B','bu neyin nesi ya',False),('B','burayı bi anlatsana',False),
                            ('C','simdi ne acmisim ben',False),('C','şu ekrandakini açıklar mısın',False),
                            ('A','burdaki şeyi anlatırmısın',False),('B','tarayıcıda açtıgım sey ne',False),
                            ('C','peki burda yazanları okurmusun',False),
                            ('A','dönüp dolaşıp hangi sayfaya geldik',False),('B','ne açmışım ben',False)]
        if context['args'].natural_turkish:
            self.questions=[('A','ekranda ne var',False),('B','peki şimdi',False),
                            ('B','bi baksana',False),('C','şimdi nerdeyim',False),
                            ('A','ekrnda ne acik',False),('B','görebiliyonmu şimdi',False),
                            ('C','bu sayfayı bi anlatsana',False),('A','nereye girdim',False),
                            ('B','ekarnımda ne var',False),('C','şimdi hangi sayfadayım',False)]
        if context['args'].audit_short:
            self.questions=[('A','ekranda ne var',False),('B','peki şimdi',False),('C','şimdi nerdeyim',False)]
    @property
    def b(self):return self.g['b']
    @property
    def result(self):return self.g['result']
    def later(self):
        self.g['phase']=70+self.index;self.g['publish']()
        QTimer.singleShot(100,self.g['step'])
    def fail(self,reason):self.g['finish'](1,reason)
    def goto(self,state):self.state=state;self.since=time.monotonic()
    def assets(self):
        root=self.g['directory']/'pages';root.mkdir();self.root=root
        for key,name in self.names.items():
            color=','.join(map(str,self.colors[key]))
            html=('''<!doctype html><meta charset="utf-8"><title>JARVIS '''+name.upper()+'''</title>
<style>html,body{background:rgb(20,34,56);color:white;margin:0;width:100%;height:100%;font:clamp(22px,3.4vw,48px) monospace}
main{padding:6vh 5vw}i{display:inline-block;width:16vw;height:10vh}p{margin:.3em 0}
aside{position:fixed;left:78vw;top:55vh;width:16vw;height:16vh;background:rgb('''+color+''')}</style>
<main><i style="background:rgb(17,213,94)"></i><i style="background:rgb(242,42,176)"></i><i style="background:rgb(37,98,231)"></i>
<p>JARVIS '''+name.upper()+''' SAYFASI</p><p>Bu, yerel ve guvenli bir test sayfasidir.</p></main><aside></aside>
<script>fetch('/seen/'''+key+'''');setInterval(async()=>{let s=await(await fetch('/state.json',{cache:'no-store'})).json();if(location.pathname!='/'+s.page+'.html')location.replace('/'+s.page+'.html')},300)</script>''')
            (root/(key+'.html')).write_text(html)
        (root/'state.json').write_text(json.dumps({'page':'A'}))
        script=root/'server.py';script.write_text(SERVER)
        server=subprocess.Popen([sys.executable,str(script),str(root)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        self.g['children'].append(server)
    def seen(self):
        try:return json.loads((self.root/'seen.json').read_text()).get('page')
        except (OSError,ValueError):return None
    def owned_ready(self):
        tasks=self.g['tasks'];roles={bytes(v).decode():int(k) for k,v in tasks.roleNames().items()}
        import psutil
        pids={self.browser.pid}
        try:pids.update(c.pid for c in psutil.Process(self.browser.pid).children(recursive=True))
        except psutil.Error:pass
        return any(tasks.data(tasks.index(i,0),roles['AppPid']) in pids and tasks.data(tasks.index(i,0),roles['IsActive']) and tasks.data(tasks.index(i,0),roles['IsFullScreen']) for i in range(tasks.rowCount()))
    def frame_check(self,image):
        rgb=image.pixelColor(int(image.width()*.85),int(image.height()*.63)).getRgb()[:3]
        actual=next((key for key,color in self.colors.items() if all(abs(a-b)<=14 for a,b in zip(rgb,color))),None)
        user=not self.b._watch_background
        match=actual is not None and (not user or actual==self.scene)
        self.frame_rows.append({'question':self.index+1,'origin':'user' if user else 'watch','scene':actual,'matches_expected':match})
        self.result['scene_markers']=self.frame_rows
        return match
    def observe_frame(self,epoch,prepared):
        if prepared.get('error') or self.browser is None:return
        from screen_test_guard import inspect_pattern
        image=QImage()
        try:image.loadFromData(base64.b64decode(prepared['data_url'].split(',',1)[1]),'PNG')
        except (ValueError,KeyError,IndexError):return
        valid,_=inspect_pattern(image,self.owned_ready()) if not image.isNull() else (False,{})
        if not valid:self.local_scene=None;return
        rgb=image.pixelColor(int(image.width()*.85),int(image.height()*.63)).getRgb()[:3]
        self.local_scene=next((key for key,color in self.colors.items() if all(abs(a-b)<=14 for a,b in zip(rgb,color))),None)
        self.local_seen=time.monotonic()
    def is_test_question(self):
        from yaver_linux.actions.screen_language import _normalized
        b=self.b
        if b._turn_screen_diag.get('route')=='visual':return True
        text=next((m['text'] for m in reversed(b.messages) if m.get('role')=='user'),'')
        return bool(re.search(r'\b(?:ne|nedir|neler|hangi|nerede|neredeyim|neden|nasil|mi|mu|misin|musun)\b',_normalized(text)))
    def allow_text_input(self):
        b=self.b
        question=self.is_test_question()
        current=(bool(b._screen_watch.context()) and self.local_scene==self.scene and time.monotonic()-self.local_seen<=5)
        if question:
            if not (b._turn_has_visual_context and current):return False
            self.context_questions.add(self.index+1)
        self.result.setdefault('text_submissions',[]).append({'question':self.index+1,'graded_question':question,'valid_current_observation':current})
        return True
    def check_answer(self):
        answer=self.b.messages[-1];text=answer.get('text','').casefold()
        labels=re.findall(r'\b(?:alfa|beta|gamma)\b',text)
        denied=any(v in text for v in ('göremiyorum','goremiyorum','ekranını paylaş','ekran görüntüsü gönder'))
        passed=answer.get('status')=='' and bool(labels) and labels[0]==self.names[self.scene] and not denied
        self.rows.append({'question':self.index+1,'expected_scene':self.scene,'source':answer.get('source'),
                          'correct_current_page':passed,'denial':denied,'context_verified':self.index+1 in self.context_questions,
                          'image_verified':any(r['origin']=='user' and r['question']==self.index+1 and r['matches_expected'] for r in self.frame_rows)})
        self.result['answers']=self.rows
        self.result['real_microphone_question']=any(r['source']=='voice' for r in self.rows)
        self.result['human_voice_answers']=sum(r['source']=='voice' for r in self.rows)
        return passed and (self.rows[-1]['image_verified'] or self.rows[-1]['context_verified'])
    def failure_snapshot(self):
        from yaver_linux.actions.screen_language import _normalized
        b=self.b
        self.result['diagnostics']=[json.loads(e['detail']) for e in b.events if e['kind']=='ekran_tanı']
        text=next((m['text'] for m in reversed(b.messages) if m.get('role')=='user'),'')
        normalized=_normalized(text).strip(' .?!');words=set(normalized.split())
        self.result['failure_input_features']={'question':self.index+1,
            'matches_scripted_question':normalized==_normalized(self.questions[min(self.index,len(self.questions)-1)][1]).strip(' .?!'),
            'has_temporal':bool(words & {'simdi'}),'has_interrogative':bool(words & {'ne','nedir','neredeyim','hangi','neden'}),
            'visual_topic_valid':b._visual_topic_valid(),'watch_running':b._screen_watch.running}
    def step(self):
        b=self.b;g=self.g
        if self.state=='first_background' and b.screenPending:
            self.since=time.monotonic();self.later();return
        if self.state not in ('voice_ready','voice_wait') and time.monotonic()-self.since>100:
            self.fail('sequence_timeout_'+self.state);return
        if self.state=='account':
            if not b.authenticated or not b.models:self.later();return
            if not any(m['id']=='gpt-6.1-sol' and 'image' in m.get('inputModalities',[]) for m in b.models):self.fail('model_not_image_capable');return
            b.selectModel('gpt-6.1-sol');b.memory.configure(False,False,False)
            self.assets();self.goto('server')
        elif self.state=='server':
            if not (self.root/'port').exists():self.later();return
            port=(self.root/'port').read_text()
            self.browser=subprocess.Popen(['/usr/bin/brave','--user-data-dir='+str(g['directory']/'brave-sequence'),'--no-first-run','--no-default-browser-check','--disable-sync','--disable-background-networking','--disable-component-update','--disable-extensions','--kiosk','http://127.0.0.1:'+port+'/A.html'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
            g['children'].append(self.browser);g['window'].showMinimized();self.goto('browser')
        elif self.state=='browser':
            if self.seen()!='A' or not self.owned_ready() or time.monotonic()-self.since<2:self.later();return
            g['click']('startScreenShare');self.goto('first_background')
        elif self.state=='first_background':
            if b.screenPending:self.later();return
            if not g['monitor_only']():self.fail('monitor_permission_not_granted');return
            # Ask only once the genuine background RPC carries the A frame.
            if not b._watch_background or self.result['rpc_image_inputs']<1:self.later();return
            self.result['question_preempted_background']=True
            self.result['first_requests_without_user_message']=not b.messages
            self.submit()
        elif self.state=='navigate':
            if self.seen()!=self.scene or time.monotonic()-self.since<1:self.later();return
            if self.questions[self.index][2] and g['args'].voice:
                if not b.voice.continuous:
                    b.voice.configure(b.voice.sttModel,b.voice.ttsModel,b.voice.speechRate,b.voice.volume,True)
                    b.voice.changed.connect(lambda:self.voice_states.append(b.voice.state));g['click']('voiceSessionToggle')
                self.goto('voice_ready')
            else:self.submit()
        elif self.state=='voice_ready':
            if b.voice.state=='error':self.fail('voice_model_or_device_error');return
            if not b.voice.microphoneActive:self.later();return
            self.waiting_voice=True;self.result['waiting_voice_question']=self.index+1
            self.goto('voice_wait')
        elif self.state=='voice_wait':
            if len(b.messages)>self.last_pair and b.messages[-1].get('source')=='voice':
                self.waiting_voice=False
                if self.is_test_question():self.goto('answer')
                else:
                    self.non_test_inputs+=1;self.result['ungraded_voice_inputs']=self.non_test_inputs
                    self.goto('non_test_answer')
            elif b._watch_deferred and b._watch_deferred[0]:pass
            elif b.voice.state=='error':self.fail('voice_request_failed');return
            self.later();return
        elif self.state=='non_test_answer':
            if b.busy or b.voice.state in ('synthesizing','speaking'):
                self.later();return
            if self.non_test_inputs>=3:
                b.voice.stop();self.fail('non_scripted_voice_input_limit');return
            # A greeting/aside or an unintelligible STT result is not one of
            # the ten test questions and must not become a false pass/failure.
            self.last_pair=len(b.messages);self.waiting_voice=True;self.goto('voice_wait')
        elif self.state=='answer':
            if b.busy or b._watch_deferred:self.later();return
            if not self.check_answer():self.fail('wrong_current_page_question_'+str(self.index+1));return
            if self.questions[self.index][2] and g['args'].voice:
                if b.voice.state in ('synthesizing','speaking'):
                    self.rows.pop();self.later();return
                self.result['tts_played']='speaking' in self.voice_states
                self.result['voice_resumed']=b.voice.continuous and b.voice.state in ('listening','relistening')
                if not self.result['tts_played'] or not self.result['voice_resumed']:self.fail('voice_tts_or_resume_failed');return
            self.index+=1
            if self.index==len(self.questions):
                if b.voice.continuous:b.voice.stop()
                g['click']('stopScreenShare')
                try:b.desktopTasks.portal.capture_async()
                except PolicyError:self.result['capture_denied_after_stop']=True
                else:self.fail('capture_allowed_after_stop');return
                self.result['observation_cleared']=not b._screen_watch.summary and b._visual_dialogue is None
                self.count_at_stop=self.result['images_sent'];self.goto('stopped')
            else:
                if self.index==7 and b.voice.continuous:b.voice.stop()
                self.scene=self.questions[self.index][0]
                (self.root/'state.json').write_text(json.dumps({'page':self.scene}))
                self.last_pair=len(b.messages)
                if self.questions[self.index][2] and g['args'].voice and b.voice.microphoneActive:
                    self.waiting_voice=True;self.result['waiting_voice_question']=self.index+1;self.goto('voice_wait')
                else:self.goto('navigate')
        elif self.state=='stopped':
            if time.monotonic()-self.since<4:self.later();return
            if g['args'].audit_short:
                g['send']('şimdi ne görüyorsun')
                self.result['question_after_stop_blocked']=not b.busy and 'Ekran Paylaşımını Aç' in b.messages[-1]['text']
                if not self.result['question_after_stop_blocked']:self.fail('question_after_stop_not_blocked');return
            self.result['no_upload_after_stop']=self.result['images_sent']==self.count_at_stop
            self.result['fd_closed']=b.desktopTasks.portal.fd==-1
            self.result['diagnostics']=[json.loads(e['detail']) for e in b.events if e['kind']=='ekran_tanı']
            self.result['model']=b.provider.configured_model;g['finish'](0);return
        self.later()
    def submit(self):
        self.last_pair=len(self.b.messages)
        self.g['send'](self.questions[self.index][1]);self.goto('answer')
