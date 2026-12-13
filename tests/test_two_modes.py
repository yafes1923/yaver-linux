"""Two-mode migration must reduce privilege and preserve bound approvals."""
import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,Mock
from yaver_linux.security import Mode,PolicyError
from yaver_linux.preferences import Preferences
from yaver_linux.actions.catalog import make_plan,Approvals,execution_check
from yaver_linux.actions.package_policy import request_valid
from yaver_linux.actions.native_alpm import PackageError
from test_daily_completion import QtTests

class TwoModePolicy(unittest.TestCase):
 def test_exactly_two_modes_and_retired_token_is_not_a_privileged_mode(self):
  self.assertEqual([m.value for m in Mode],['Sadece Öneri','Root'])
  with self.assertRaises(ValueError):Mode('Temel')
 def test_old_settings_do_not_promote_or_copy_launch_permission(self):
  with tempfile.TemporaryDirectory() as d:
   path=Path(d)/'preferences.json';old={'selectedMode':'Temel','autoOpenApps':True,'addressName':'Test','reducedMotion':True};path.write_text(json.dumps(old));p=Preferences(d)
   self.assertEqual(p.values['selectedMode'],Mode.ADVICE.value);self.assertFalse(p.values['autoOpenApps']);self.assertEqual(p.values['addressName'],'Test');self.assertTrue(p.values['reducedMotion'])
   p.set(selectedMode=p.values['selectedMode']);self.assertEqual(Preferences(d).values['selectedMode'],Mode.ADVICE.value);self.assertEqual(json.loads(path.read_text())['selectedMode'],Mode.ADVICE.value)
 def test_root_and_separate_preferences_are_not_downgraded(self):
  with tempfile.TemporaryDirectory() as d:
   p=Preferences(d);p.set(selectedMode='Root',autoOpenApps=True,spokenReplies=False);p=Preferences(d)
   self.assertEqual(p.values['selectedMode'],'Root');self.assertTrue(p.values['autoOpenApps']);self.assertFalse(p.values['spokenReplies'])
 def test_retired_and_unknown_mode_writes_are_safe(self):
  with tempfile.TemporaryDirectory() as d:
   p=Preferences(d)
   for raw in ('Temel','administrator',''):
    p.set(selectedMode=raw,autoOpenApps=True);self.assertEqual(p.values['selectedMode'],Mode.ADVICE.value);self.assertFalse(p.values['autoOpenApps'])
 def test_legacy_package_request_cannot_run_in_new_worker(self):
  with self.assertRaises(PackageError):request_valid('install','discord','Temel')
 def test_advice_cannot_approve_root_plan_and_root_has_no_implicit_token(self):
  plan=make_plan('snapshot.restore',{'snapshot':'2'},Mode.ROOT);gate=Approvals()
  with self.assertRaises(PolicyError):gate.issue(plan,Mode.ADVICE)
  with self.assertRaises(PolicyError):gate.consume('implicit-root',plan,Mode.ROOT)
  token=gate.issue(plan,Mode.ROOT);gate.consume(token,plan,Mode.ROOT)
  with self.assertRaises(PolicyError):gate.consume(token,plan,Mode.ROOT)
  with self.assertRaises(PolicyError):execution_check(plan,Mode.ROOT)

class TwoModeController(QtTests):
 def test_retired_profile_persists_safe_mode_and_never_launches(self):
  from yaver_linux.controller import Controller
  with tempfile.TemporaryDirectory() as d:
   path=Path(d);(path/'preferences.json').write_text(json.dumps({'selectedMode':'Temel','autoOpenApps':True,'spokenReplies':False}))
   b=Controller(path,auto_connect=False)
   try:
    self.assertEqual(b.mode,Mode.ADVICE.value);self.assertFalse(b.actions.autoOpenAllowed);self.assertFalse(b.actions.desktopAllowed)
    self.assertEqual(Preferences(path).values['selectedMode'],Mode.ADVICE.value)
    with patch.object(b.actions.worker,'submit',return_value=True),patch.object(b.actions,'launcher') as launch:
     b.sendMessage('Dolphin aç');b.actions.worker.result.emit({'id':b.actions.request_id,'target':json.dumps({'id':'dolphin.desktop','name':'Dolphin','program':'/fixture/dolphin'})});launch.assert_not_called()
   finally:b.close()
 def test_root_retired_mode_request_cancels_permission_and_root_stays_manual(self):
  from yaver_linux.controller import Controller
  with tempfile.TemporaryDirectory() as d:
   b=Controller(Path(d),auto_connect=False)
   try:
    b.setMode('Root');self.assertTrue(b.actions.autoOpenAllowed)
    b.setAutoOpenApps(False);self.assertFalse(b.actions.autoOpenAllowed)
    b.setAutoOpenApps(True);self.assertTrue(b.actions.autoOpenAllowed)
    b.setMode('Temel');self.assertEqual(b.mode,Mode.ADVICE.value);self.assertFalse(b.actions.autoOpenAllowed)
   finally:b.close()
