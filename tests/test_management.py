import sys,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from yaver_linux.actions.management import *

class ManagementTests(unittest.TestCase):
 def test_normal_vs_kernel_boot_driver_updates_and_version_binding(self):
  normal=parse_updates('brave 1.0 -> 1.1');critical=parse_updates('linux-cachyos 6.0 -> 6.1\nmesa 1.0 -> 2.0')
  self.assertEqual(normal.review()['risk'],2);self.assertEqual(critical.review()['risk'],3)
  self.assertNotEqual(normal.digest,parse_updates('brave 1.0 -> 1.2').digest)
 def test_no_live_update_or_advice_execution_even_with_confirmation(self):
  snapshot=parse_updates('brave 1 -> 2')
  with self.assertRaises(PolicyError):IsolatedUpdateExecutor().execute(snapshot,Mode.ROOT,snapshot.digest)
  with self.assertRaises(PolicyError):IsolatedUpdateExecutor().execute(snapshot,Mode.ADVICE,snapshot.digest)
 def test_lock_remains_and_changed_packages_require_new_approval(self):
  with tempfile.TemporaryDirectory() as root:
   lock=Path(root)/'db.lck';lock.write_text('fixture');snapshot=parse_updates('brave 1 -> 2')
   backend=Mock(simulated=True);backend.current.return_value=snapshot;executor=IsolatedUpdateExecutor(backend,lock)
   with self.assertRaises(PolicyError):executor.execute(snapshot,Mode.ROOT,snapshot.digest)
   self.assertEqual(lock.read_text(),'fixture');backend.apply.assert_not_called()
 def test_mock_update_verified_once_and_failure_has_no_rollback(self):
  with tempfile.TemporaryDirectory() as root:
   snapshot=parse_updates('brave 1 -> 2');backend=Mock(simulated=True);backend.current.return_value=snapshot;backend.verify.return_value=False
   executor=IsolatedUpdateExecutor(backend,Path(root)/'absent')
   with self.assertRaises(PolicyError):executor.execute(snapshot,Mode.ROOT,snapshot.digest)
   with self.assertRaises(PolicyError):executor.execute(snapshot,Mode.ROOT,snapshot.digest)
   self.assertEqual(backend.apply.call_count,1);backend.rollback.assert_not_called()
 def test_critical_update_in_advice_and_wrong_digest_are_rejected(self):
  snapshot=parse_updates('limine 1 -> 2');backend=Mock(simulated=True)
  with self.assertRaises(PolicyError):IsolatedUpdateExecutor(backend).execute(snapshot,Mode.ADVICE,snapshot.digest)
  with self.assertRaises(PolicyError):IsolatedUpdateExecutor(backend).execute(snapshot,Mode.ROOT,'wrong')
 def test_shutdown_is_only_simulated_requires_consent_and_can_cancel(self):
  now=[0];backend=Mock(simulated=True);timer=ShutdownSchedule(backend,lambda:now[0])
  with self.assertRaises(PolicyError):timer.confirm(30,Mode.ROOT)
  timer.confirm(30,Mode.ROOT,True);timer.cancel();now[0]=2000;timer.tick();backend.poweroff.assert_not_called()
  timer.confirm(1,Mode.ROOT,True);now[0]+=60;timer.tick();timer.tick();backend.poweroff.assert_called_once()
  with self.assertRaises(PolicyError):ShutdownSchedule().confirm(30,Mode.ROOT,True)
