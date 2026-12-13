import concurrent.futures
from datetime import datetime,timedelta,timezone
import sys,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication,QProcess
from yaver_linux.network.budget import SearchBudget
from yaver_linux.network.search import SearchBroker
from yaver_linux.network.controller import NetworkTools
from yaver_linux.preferences import Preferences


class BudgetTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'usage.sqlite3'
  self.now=datetime(2026,11,3,tzinfo=timezone.utc)
 def tearDown(self):self.tmp.cleanup()
 def budget(self):
  b=SearchBudget(self.path,lambda:self.now);b.daily_limit=2;b.monthly_limit=3;return b
 def test_daily_and_monthly_reservations_survive_restart(self):
  self.budget().reserve();self.budget().reserve()
  with self.assertRaisesRegex(ValueError,'günlük'):self.budget().reserve()
  self.now+=timedelta(days=1);self.budget().reserve();self.now+=timedelta(days=1)
  with self.assertRaisesRegex(ValueError,'aylık'):self.budget().reserve()
  self.now=datetime(2026,12,1,tzinfo=timezone.utc);self.budget().reserve()
 def test_atomic_reservation_cannot_oversubscribe_across_connections(self):
  self.budget().reserve()
  def attempt(_):
   try:self.budget().reserve();return True
   except ValueError:return False
  with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:result=list(pool.map(attempt,range(6)))
  self.assertEqual(sum(result),1)
 def test_corrupt_or_symlinked_ledger_prevents_request_without_deleting_data(self):
  self.path.write_bytes(b'corrupt user fixture');original=self.path.read_bytes();self.path.chmod(0o600)
  with self.assertRaises(ValueError):self.budget().reserve()
  self.assertEqual(self.path.read_bytes(),original)
  link=Path(self.tmp.name)/'link.sqlite3';link.symlink_to(self.path)
  with self.assertRaises(ValueError):SearchBudget(link).reserve()
  self.assertEqual(self.path.read_bytes(),original)
 def test_cache_and_force_respect_budget_and_only_configured_fallback(self):
  brave,searx=Mock(),Mock();brave.search.return_value={'provider':'Brave Search','hits':[],'images':[]}
  budget=self.budget();broker=SearchBroker(brave,searx,budget=budget)
  broker.search('Linux',configured=True);broker.search('Linux',configured=True)
  broker.search('Linux',configured=True,force=True)
  with self.assertRaisesRegex(ValueError,'günlük'):broker.search('KDE',configured=True,force=True)
  self.assertEqual(brave.search.call_count,2);searx.search.assert_not_called()
 def test_force_cannot_bypass_provider_error_cooldown(self):
  brave=Mock();brave.search.side_effect=ValueError('Brave Search kullanım sınırı')
  broker=SearchBroker(brave=brave,clock=lambda:0,budget=self.budget())
  for _ in range(2):
   with self.assertRaises(ValueError):broker.search('Linux',configured=True,force=True)
  self.assertEqual(brave.search.call_count,1)
 def test_missing_key_never_creates_ledger_or_calls_provider(self):
  brave=Mock();broker=SearchBroker(brave=brave,budget=self.budget())
  with self.assertRaises(ValueError):broker.search('Linux')
  self.assertFalse(self.path.exists());brave.search.assert_not_called()


class NetworkUiSafetyTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def test_keyless_connection_test_is_explicit_and_never_starts_worker(self):
  with tempfile.TemporaryDirectory() as root:
   tools=NetworkTools(preferences=Preferences(root))
   try:
    tools.checkSearch();self.assertIn('anahtarı eklenmedi',tools.status)
    self.assertEqual(tools.worker.process.state(),QProcess.ProcessState.NotRunning)
    self.assertIn(str(Path(root)/'search-budget.sqlite3'),tools.worker.command)
   finally:tools.cancel()
 def test_failed_preferences_write_keeps_last_saved_values_in_memory(self):
  with tempfile.TemporaryDirectory() as root:
   preferences=Preferences(root);preferences.set(searchProvider='searxng');before=dict(preferences.values)
   with patch('yaver_linux.preferences.os.open',side_effect=OSError('denied')):
    with self.assertRaises(OSError):preferences.set(searchProvider='brave')
   self.assertEqual(preferences.values,before)
   self.assertEqual(Preferences(root).values['searchProvider'],'searxng')
