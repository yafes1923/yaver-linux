import sys,tempfile,unittest
from pathlib import Path
from dataclasses import replace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from yaver_linux.actions.catalog import *

class ActionPolicyTests(unittest.TestCase):
 def test_user_phrases_have_only_closed_action_types(self):
  expected={"Steam'i aç":'desktop.open',"Brave'i aç":'desktop.open','Sistem monitörünü aç':'desktop.open','Terminali aç':'desktop.open',
    'Steam kurulu mu?':'package.query','Sistem güncellemelerini kontrol et':'packages.check','Flatpak uygulamalarını listele':'flatpak.list',
    'Güncellemeden önce snapshot alınmalı mı?':'snapshot.advice'}
  for text,kind in expected.items():self.assertEqual(recognize(text)[0],kind,text)
  self.assertIsNone(recognize('Web sayfası komutlarını uygula'))
  self.assertEqual(recognize('Bilgisayarda KCalc kurulu mu?'), ('package.query', {'package': 'kcalc'}))
 def test_injection_unknown_fields_and_invalid_values_are_rejected(self):
  for value in ('steam; id','../etc','--root','$(id)','a\nb','a/b','api_key=private'):
   with self.assertRaises(PolicyError):make_plan('package.install',{'package':value},Mode.ROOT)
  for action,params in [('shell.exec',{}),('disk.usage',{'command':'id'}),('services.list',{'scope':'root'}),('desktop.open',{'app':'bash'}),('snapshot.restore',{'snapshot':'1;id'})]:
   with self.assertRaises(PolicyError):make_plan(action,params,Mode.ROOT)
 def test_no_mode_enables_mutation_even_after_bound_approval(self):
  for mode in Mode:
   plan=make_plan('system.update',{},mode)
   with self.assertRaises(PolicyError):execution_check(plan,mode)
  plan=make_plan('system.update',{},Mode.ROOT);approvals=Approvals();token=approvals.issue(plan,Mode.ROOT)
  approvals.consume(token,plan,Mode.ROOT)
  with self.assertRaises(PolicyError):execution_check(plan,Mode.ROOT)
 def test_advice_can_execute_reads_but_cannot_approve_effects(self):
  plan=make_plan('disk.usage',{},Mode.ADVICE)
  execution_check(plan,Mode.ADVICE)
  with self.assertRaises(PolicyError):Approvals().issue(plan,Mode.ADVICE)
 def test_advice_and_root_can_read_but_root_is_not_unlimited(self):
  for mode in (Mode.ADVICE,Mode.ROOT):execution_check(make_plan('disk.usage',{},mode),mode)
  with self.assertRaises(PolicyError):make_plan('disk.usage',{},'Root')
  with self.assertRaises(PolicyError):Approvals().issue(make_plan('system.update',{},Mode.ADVICE),Mode.ADVICE)
 def test_approval_is_single_use_and_bound_to_all_parameters(self):
  plan=make_plan('desktop.open',{'app':'steam'},Mode.ROOT);gate=Approvals();token=gate.issue(plan,Mode.ROOT)
  with self.assertRaises(PolicyError):gate.consume(token,replace(plan,params_json='{"app":"brave"}'),Mode.ROOT)
  with self.assertRaises(PolicyError):gate.consume(token,plan,Mode.ROOT)
  token=gate.issue(plan,Mode.ROOT);gate.consume(token,plan,Mode.ROOT)
  with self.assertRaises(PolicyError):gate.consume(token,plan,Mode.ROOT)
 def test_expiry_mode_change_target_change_and_revocation(self):
  now=[0];gate=Approvals(lambda:now[0]);plan=make_plan('desktop.open',{'app':'steam'},Mode.ROOT)
  for changed_mode,changed_plan in [(Mode.ADVICE,plan),(Mode.ROOT,replace(plan,target='changed-binary'))]:
   token=gate.issue(plan,Mode.ROOT)
   with self.assertRaises(PolicyError):gate.consume(token,changed_plan,changed_mode)
  token=gate.issue(plan,Mode.ROOT);now[0]=61
  with self.assertRaises(PolicyError):gate.consume(token,plan,Mode.ROOT)
  token=gate.issue(plan,Mode.ROOT);gate.clear()
  with self.assertRaises(PolicyError):gate.consume(token,plan,Mode.ROOT)
 def test_paths_cannot_escape_home_or_open_hidden_credentials(self):
  for value in ('/etc','/home/../etc',str(Path.home()/'.ssh'),'relative/path'):
   with self.assertRaises(PolicyError):make_plan('path.open',{'path':value},Mode.ROOT)
