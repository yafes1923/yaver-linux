import json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6.QtCore import QCoreApplication
from yaver_linux.actions.workflow import *
from yaver_linux.actions.store import TaskStore

class Adapter:
 simulated=True
 def __init__(self):self.calls=[];self.pending=[];self.ctx={'application':'whatsapp','window':'window-1','revision':'1','recipient':'person-1'};self.selected=None
 def supported(self,plan):return True
 def context(self):return dict(self.ctx)
 def perform(self,step,plan,callback):self.calls.append(step.kind);self.pending.append(callback)
 def reply(self,**result):self.pending.pop(0)(result)
 def cancel(self):pass
 def choose(self,person):self.selected=person

class WorkflowTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.store=TaskStore(Path(self.temp.name)/'tasks.sqlite3');self.adapter=Adapter();self.present=True
  self.engine=WorkflowEngine(self.adapter,self.store,lambda:self.present)
 def tearDown(self):self.engine.cancel();self.store.close();self.temp.cleanup()
 def prepare(self,effect='send'):
  plan=make_workflow('Test görev','whatsapp',[Step('launch','Aç'),Step('observe','Doğrula'),Step(effect,'Etki'),Step('verify','Sonucu doğrula')],Mode.ROOT)
  self.engine.prepare(plan);self.engine.start(Mode.ROOT,True);return plan
 def ready(self,effect='send'):
  plan=self.prepare(effect);self.adapter.reply(ok=True);self.adapter.reply(context=self.adapter.ctx);return plan
 def test_steps_advance_only_after_verified_callbacks_and_effect_approval(self):
  plan=self.ready();self.assertEqual(self.engine.state,'Onay bekliyor');self.assertEqual(self.adapter.calls,['launch','observe'])
  self.engine.approve(plan.id,Mode.ROOT);self.engine.approve(plan.id,Mode.ROOT)
  self.assertEqual(self.adapter.calls.count('send'),1);self.adapter.reply(ok=True);self.adapter.reply(verified=True)
  self.assertEqual(self.engine.state,'Tamamlandı')
 def test_failed_step_blocks_all_following_steps(self):
  self.prepare();self.adapter.reply(error=True);self.assertEqual(self.adapter.calls,['launch']);self.assertEqual(self.engine.state,'Başarısız')
 def test_unexpected_window_and_lock_cancel_prevent_effect(self):
  plan=self.ready();self.adapter.ctx['window']='wrong';self.engine.approve(plan.id,Mode.ROOT)
  self.assertNotIn('send',self.adapter.calls);self.assertEqual(self.engine.state,'Başarısız')
 def test_timeout_after_send_never_retries_or_reports_success(self):
  plan=self.ready();self.engine.approve(plan.id,Mode.ROOT);self.engine.timer.timeout.emit()
  self.assertEqual(self.adapter.calls.count('send'),1);self.assertEqual(self.engine.state,'Başarısız')
  self.adapter.reply(ok=True);self.assertEqual(self.engine.state,'Başarısız')
 def test_cancel_drops_late_reply_and_restart_has_no_plan(self):
  self.prepare();self.engine.cancel();self.adapter.reply(ok=True);self.assertEqual(self.adapter.calls,['launch'])
  other=WorkflowEngine(self.adapter,self.store,lambda:True);self.assertIsNone(other.plan)
 def test_advice_and_oversized_or_shell_plan_never_run(self):
  with self.assertRaises(PolicyError):make_workflow('bad','system',[Step('shell','no')],Mode.ROOT)
  with self.assertRaises(PolicyError):make_workflow('long','system',[Step('observe','read')]*13,Mode.ROOT)
  plan=make_workflow('read','system',[Step('observe','read')],Mode.ADVICE);self.engine.prepare(plan)
  with self.assertRaises(PolicyError):self.engine.start(Mode.ADVICE,True)
  self.assertFalse(self.adapter.calls)
 def test_real_effects_fail_closed_and_fence_survives_restart(self):
  plan=self.ready();self.adapter.simulated=False;self.engine.approve(plan.id,Mode.ROOT);self.assertNotIn('send',self.adapter.calls)
  self.assertTrue(self.store.fence('attempt'));other=TaskStore(Path(self.temp.name)/'tasks.sqlite3')
  try:self.assertFalse(other.fence('attempt'))
  finally:other.close()
 def test_presence_loss_between_steps_prevents_next_action(self):
  self.prepare();self.present=False;self.adapter.reply(ok=True)
  self.assertEqual(self.adapter.calls,['launch']);self.assertEqual(self.engine.state,'Başarısız')
 def test_expired_task_and_changed_review_never_reach_effect(self):
  plan=self.ready();self.engine.review['text']='değişti';self.engine.approve(plan.id,Mode.ROOT)
  self.assertNotIn('send',self.adapter.calls)
  plan=self.ready();self.engine.deadline=self.engine.clock()-1;self.engine.approve(plan.id,Mode.ROOT)
  self.assertNotIn('send',self.adapter.calls);self.assertFalse(self.engine.timer.isActive())
 def test_adapter_cleanup_exception_cannot_keep_approval_or_late_callback_alive(self):
  plan=self.ready();self.engine.approve(plan.id,Mode.ROOT)
  self.adapter.cancel=lambda:(_ for _ in ()).throw(RuntimeError('fixture failure'))
  self.engine.cancel();self.adapter.reply(ok=True)
  self.assertEqual(self.engine.state,'İptal edildi');self.assertIsNone(self.engine.approval)
  self.assertFalse(self.engine.timer.isActive());self.assertNotIn('verify',self.adapter.calls)
 def test_store_failure_stops_before_adapter_execution(self):
  self.store.save=lambda *args:(_ for _ in ()).throw(ValueError('fixture failure'))
  plan=make_workflow('test','whatsapp',[Step('launch','Aç')],Mode.ROOT)
  self.engine.prepare(plan)
  self.assertEqual(self.engine.state,'Başarısız');self.assertFalse(self.adapter.calls)
  self.assertFalse(self.engine.timer.isActive())
