"""The presentation panel reads the real ledger without reserving calls."""
import tempfile,sqlite3,unittest,json
from pathlib import Path
from datetime import datetime,timezone
from yaver_linux.network.budget_status import snapshot,BudgetStatus
from yaver_linux.network.budget import SearchBudget
from test_daily_completion import QtTests
class LedgerView(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.path=Path(self.temp.name)/'usage.sqlite3';self.now=datetime(2026,11,10,12,tzinfo=timezone.utc)
 def test_absent_is_unknown_not_fake_zero(self):
  self.assertFalse(snapshot(self.path,self.now)['known']);self.assertFalse(self.path.exists())
 def test_daily_limit_and_reset_are_read_only(self):
  b=SearchBudget(self.path,lambda:self.now)
  for _ in range(50):b.reserve()
  before=self.path.read_bytes();data=snapshot(self.path,self.now)
  self.assertEqual(data['state'],'daily_limit');self.assertEqual(data['daily'],'50/50');self.assertIn('11 Kasım 2026',data['renewal']);self.assertEqual(before,self.path.read_bytes())
 def test_monthly_limit_has_month_reset(self):
  b=SearchBudget(self.path,lambda:self.now);b.reserve();c=sqlite3.connect(self.path);c.execute("update usage set used=500 where period like 'month:%'");c.commit();c.close()
  d=snapshot(self.path,self.now);self.assertEqual(d['state'],'monthly_limit');self.assertIn('1 Aralık 2026',d['renewal'])
 def test_new_day_is_real_zero_for_existing_ledger(self):
  SearchBudget(self.path,lambda:self.now).reserve();self.assertEqual(snapshot(self.path,datetime(2026,11,11,tzinfo=timezone.utc))['daily'],'0/50')
 def test_corrupt_symlink_and_insecure_files_are_unknown(self):
  self.path.write_text('corrupt');self.path.chmod(0o600);self.assertFalse(snapshot(self.path)['known'])
  link=self.path.with_name('link');link.symlink_to(self.path);self.assertFalse(snapshot(link)['known'])
  self.path.chmod(0o666);self.assertFalse(snapshot(self.path)['known'])
class WatcherView(QtTests):
 def test_missing_start_then_file_creation_updates_without_polling(self):
  with tempfile.TemporaryDirectory() as d:
   path=Path(d)/'usage.sqlite3';view=BudgetStatus(path)
   try:
    self.assertFalse(view.status['known']);SearchBudget(path).reserve();self.wait(lambda:view.status['known']);self.assertEqual(view.status['daily'],'1/50');self.assertTrue(view.reset_timer.isSingleShot())
   finally:view.close();view.close()

 def test_removed_ledger_cannot_publish_inflight_snapshot(self):
  from threading import Event
  from unittest.mock import patch

  with tempfile.TemporaryDirectory() as directory:
   path = Path(directory) / 'usage.sqlite3'
   SearchBudget(path).reserve()
   started, release = Event(), Event()

   def delayed_read(path):
    data = snapshot(path)
    started.set()
    release.wait(5)
    return data

   with patch('yaver_linux.network.budget_status.snapshot', delayed_read):
    view = BudgetStatus(path)
    try:
     self.assertTrue(started.wait(2))
     path.unlink()
     view.refresh()
     release.set()
     self.wait(lambda: view.job is None)
     self.assertFalse(view.status['known'])
    finally:
     release.set()
     view.close()
