"""Independent fault probes. No network, personal profile or privileged action."""
import json,tempfile,unittest,socket
from pathlib import Path
from unittest.mock import patch,Mock
from datetime import datetime,timezone
from PySide6.QtCore import QCoreApplication
from yaver_linux.providers.codex import CodexProvider
from yaver_linux.actions.screen_watch import ScreenWatch
from yaver_linux.actions.catalog import make_plan,Approvals,parameters
from yaver_linux.security import Mode,PolicyError
from yaver_linux.network.web import safe_url
from yaver_linux.network.services import PinnedHTTPS
from yaver_linux.network.research_policy import decision,curate
from yaver_linux.presentation import source_reply_index,message_sources
from yaver_linux.memory_policy import extract_facts
from yaver_linux.network.budget import SearchBudget
from yaver_linux.message_model import MessageModel
class ProjectAudit(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def provider(self):
  p=CodexProvider();self.addCleanup(p.close);p.busy=True;p.thread_id='new';p.turn_id='new-turn';return p
 def test_empty_model_success_must_fail(self):
  p=self.provider();out=[];p.completed.connect(out.append);p._dispatch({'method':'turn/completed','params':{'threadId':'new','turn':{'status':'completed'}}});self.assertEqual(out,['failed'])
 def test_null_delta_is_bounded_failure(self):
  p=self.provider();p._dispatch({'method':'item/agentMessage/delta','params':{'threadId':'new','delta':None}});self.assertFalse(p.busy)
 def test_null_completed_item_is_bounded_failure(self):
  p=self.provider();p._dispatch({'method':'item/completed','params':{'threadId':'new','item':{'type':'agentMessage','text':None}}});self.assertFalse(p.busy)
 def test_duplicate_completion_is_ignored(self):
  p=self.provider();p.busy=False;out=[];p.completed.connect(out.append);p._dispatch({'method':'turn/completed','params':{'threadId':'new','turn':{'status':'failed'}}});self.assertEqual(out,[])
 def test_screen_restart_releases_old_inflight_flag(self):
  portal=Mock();portal.generation=1;w=ScreenWatch(portal,lambda:False,lambda:False);self.addCleanup(w.stop);w.sending=True;w.stop();w.start();self.assertFalse(w.sending)
 def test_late_thread_delta_does_not_change_current_answer(self):
  p=self.provider();p._dispatch({'method':'item/agentMessage/delta','params':{'threadId':'old','delta':'OLD'}});self.assertEqual(p._text,'')
 def test_late_turn_delta_does_not_change_current_answer(self):
  p=self.provider();p._dispatch({'method':'item/agentMessage/delta','params':{'threadId':'new','turnId':'old-turn','delta':'OLD'}});self.assertEqual(p._text,'')
 def test_nested_old_turn_completion_cannot_end_current_turn(self):
  p=self.provider();p._text='NEW';out=[];p.completed.connect(out.append)
  p._dispatch({'method':'turn/completed','params':{'threadId':'new','turn':{'id':'old-turn','status':'completed'}}})
  self.assertTrue(p.busy);self.assertEqual(out,[])
 def test_busy_provider_does_not_start_second_request(self):
  p=self.provider();p.ready=p.authenticated=True
  with patch.object(p,'_request') as req:p.send('second','fixture');req.assert_not_called()
 def test_shell_package_parameter_is_rejected(self):
  with self.assertRaises(PolicyError):parameters('package.install',{'package':'steam; echo injected'})
 def test_extra_parameter_cannot_hide_shell(self):
  with self.assertRaises(PolicyError):parameters('desktop.open',{'app':'steam','command':'rm'})
 def test_advice_cannot_issue_snapshot_approval(self):
  p=make_plan('snapshot.restore',{'snapshot':'17'},Mode.ROOT)
  with self.assertRaises(PolicyError):Approvals().issue(p,Mode.ADVICE)
 def test_snapshot_token_is_single_use(self):
  p=make_plan('snapshot.restore',{'snapshot':'17'},Mode.ROOT);a=Approvals();t=a.issue(p,Mode.ROOT);a.consume(t,p,Mode.ROOT)
  with self.assertRaises(PolicyError):a.consume(t,p,Mode.ROOT)
 def test_changed_target_invalidates_approval(self):
  a=Approvals();p=make_plan('snapshot.restore',{'snapshot':'17'},Mode.ROOT);t=a.issue(p,Mode.ROOT)
  with self.assertRaises(PolicyError):a.consume(t,make_plan('snapshot.restore',{'snapshot':'18'},Mode.ROOT),Mode.ROOT)
 def test_expired_approval_is_rejected(self):
  now=[0];a=Approvals(lambda:now[0]);p=make_plan('snapshot.restore',{'snapshot':'17'},Mode.ROOT);t=a.issue(p,Mode.ROOT);now[0]=61
  with self.assertRaises(PolicyError):a.consume(t,p,Mode.ROOT)
 def test_private_ip_dns_cannot_be_connected(self):
  c=PinnedHTTPS('public.example')
  with patch('socket.getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]),patch('socket.create_connection') as connect:
   with self.assertRaises(ValueError):c.connect()
   connect.assert_not_called()
 def test_mixed_public_private_dns_is_blocked(self):
  c=PinnedHTTPS('public.example')
  with patch('socket.getaddrinfo',return_value=[(2,1,6,'',('8.8.8.8',443)),(2,1,6,'',('10.0.0.1',443))]):
   with self.assertRaises(ValueError):c.connect()
 def test_credential_url_is_blocked(self):
  with self.assertRaises(ValueError):safe_url('https://user:password@example.org/')
 def test_file_url_is_blocked(self):
  with self.assertRaises(ValueError):safe_url('file:///etc/passwd')
 def test_api_key_query_url_is_blocked(self):
  with self.assertRaises(ValueError):safe_url('https://example.org/?api_key=fixture')
 def test_model_cannot_choose_arbitrary_executable(self):
  with self.assertRaises(ValueError):decision(json.dumps({'route':'proposal','action':'shell','params':{},'execution_requested':True}))
 def test_oversized_model_contract_is_rejected(self):
  with self.assertRaisesRegex(ValueError,'contract_size'):decision(json.dumps({'route':'local','answer':'x'*40001}))
 def test_topic_change_does_not_reuse_old_sources(self):
  rows=[{'role':'user'},{'role':'assistant','sources':[{'url':'https://python.org/'}]},{'role':'user'},{'role':'assistant'}];self.assertEqual(source_reply_index(rows),-1)
 def test_model_auth_link_is_not_source_evidence(self):
  self.assertEqual(message_sources({'text':'https://example.org/','sources':[]}),[])
 def test_sensitive_statement_is_not_automatic_fact(self):
  self.assertFalse(extract_facts('Linux kullanıyorum API anahtarım sk-fixtureprivate99999').facts)
 def test_new_month_does_not_require_resetting_old_ledger(self):
  b=SearchBudget(clock=lambda:datetime(2027,1,1,tzinfo=timezone.utc));b.counts={'month:2026-12':500,'day:2026-12-31':50};b.preflight();self.assertEqual(len(b.counts),2)
 def test_message_snapshot_does_not_alias_ui_rows(self):
  m=MessageModel();data=[{'role':'assistant','text':'first'}];m.sync(data);data[0]['text']='corrupt';self.assertEqual(m.data(m.index(0),m.MessageRole)['text'],'first')
