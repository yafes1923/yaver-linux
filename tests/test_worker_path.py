import os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest
from yaver_linux.jobs import JsonWorker

class WorkerPathTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def test_real_worker_loads_current_package_without_external_pythonpath(self):
  results=[];errors=[]
  with patch.dict(os.environ,{},clear=False):
   os.environ.pop('PYTHONPATH',None);job=JsonWorker('yaver_linux.actions.worker')
  job.result.connect(results.append);job.failed.connect(errors.append)
  try:
   job.submit({'id':'path-regression','action':'system.metrics','params':{}},timeout=4000)
   for _ in range(450):
    if results or errors:break
    QTest.qWait(10)
   self.assertFalse(errors);self.assertTrue(results);self.assertIn('RAM',results[0]['text'])
  finally:job.cancel()
