import hashlib,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6.QtCore import QCoreApplication
from yaver_linux.actions.messaging import *
from yaver_linux.actions.workflow import WorkflowEngine
from yaver_linux.actions.store import TaskStore
from yaver_linux.security import Mode

class FakeChat:
 available=True
 def __init__(self):self.person='';self.text='';self.sends=0;self.bad_receipt=False;self.ambiguous=False;self.window='one'
 def signed_in(self):return True
 def open(self):pass
 def proof(self):return dict(application='whatsapp',window=self.window,revision='1',recipient=self.person)
 def contacts(self,name):return [{'id':'person1','label':'Ahmet İş'}]+([{'id':'person2','label':'Ahmet Okul'}] if self.ambiguous else [])
 def select(self,identity):self.person=identity
 def draft(self,text):self.text=text
 def draft_text(self):return self.text
 def cancel(self):pass
 def send(self,key):
  self.sends+=1
  return dict(recipient=self.person,text_sha256=hashlib.sha256(self.text.encode()).hexdigest(),state='failed' if self.bad_receipt else 'sent')

class MessagingTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.store=TaskStore(Path(self.temp.name)/'tasks.sqlite3');self.chat=FakeChat();self.adapter=MessagingAdapter(self.chat,True)
  self.engine=WorkflowEngine(self.adapter,self.store,lambda:True)
  self.plan=message_plan(message_intent("WhatsApp'tan Ahmet'e yarın saat 8'de gel diye yaz."),Mode.ROOT)
 def tearDown(self):self.engine.cancel();self.store.close();self.temp.cleanup()
 def start(self):self.engine.prepare(self.plan);self.engine.start(Mode.ROOT,True)
 def test_turkish_parse_preserves_message_and_waits_for_recipient_text_confirmation(self):
  self.start();self.assertEqual(self.engine.state,'Onay bekliyor');self.assertEqual(self.chat.sends,0)
  self.assertEqual(self.engine.review['text'],"yarın saat 8'de gel")
  self.engine.approve(self.plan.id,Mode.ROOT);self.engine.approve(self.plan.id,Mode.ROOT)
  self.assertEqual(self.chat.sends,1);self.assertEqual(self.engine.state,'Tamamlandı')
 def test_multiple_ahmets_require_choice_and_correct_chat(self):
  self.chat.ambiguous=True;self.start();self.assertEqual(self.engine.state,'Seçim bekliyor')
  self.assertEqual(self.chat.sends,0);self.engine.choose(1)
  self.assertEqual(self.engine.review['recipient_id'],'person2')
  self.engine.approve(self.plan.id,Mode.ROOT);self.assertEqual(self.chat.person,'person2');self.assertEqual(self.chat.sends,1)
 def test_changed_recipient_text_or_window_invalidates_approval(self):
  self.start();self.chat.person='wrong';self.engine.approve(self.plan.id,Mode.ROOT);self.assertEqual(self.chat.sends,0)
 def test_failed_receipt_never_reports_success(self):
  self.chat.bad_receipt=True;self.start();self.engine.approve(self.plan.id,Mode.ROOT)
  self.assertEqual(self.engine.state,'Başarısız');self.assertEqual(self.chat.sends,1)
 def test_history_contains_no_recipient_or_body_and_effect_cannot_replay(self):
  self.start();self.engine.approve(self.plan.id,Mode.ROOT)
  self.assertNotIn("yarın saat",str(self.store.recent()));self.assertNotIn('person1',str(self.store.recent()))
  self.start();self.engine.approve(self.plan.id,Mode.ROOT);self.assertEqual(self.chat.sends,1)
 def test_actual_messaging_adapter_is_disabled_even_with_consent(self):
  self.adapter.simulated=False;self.start();self.engine.approve(self.plan.id,Mode.ADVICE);self.assertEqual(self.chat.sends,0)
 def test_changed_draft_is_rejected_at_send_boundary(self):
  self.start();self.chat.text='başka bir metin';self.engine.approve(self.plan.id,Mode.ROOT)
  self.assertEqual(self.chat.sends,0);self.assertEqual(self.engine.state,'Başarısız')
 def test_duplicate_contact_ids_are_rejected(self):
  self.chat.contacts=lambda name:[{'id':'same','label':'Ahmet İş'},{'id':'same','label':'Ahmet Okul'}]
  self.start();self.assertEqual(self.engine.state,'Başarısız');self.assertEqual(self.chat.sends,0)
 def test_mode_change_and_approval_expiry_require_new_plan(self):
  self.start();self.engine.approve(self.plan.id,Mode.ADVICE);self.assertEqual(self.chat.sends,0)
  self.start();self.engine.clock=lambda:10**15;self.engine.approve(self.plan.id,Mode.ROOT)
  self.assertEqual(self.engine.state,'Başarısız');self.assertEqual(self.chat.sends,0)
