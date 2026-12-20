import json,os,sys,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest
from yaver_linux.jobs import JsonWorker

class JobCleanupTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def test_idle_worker_exits_and_next_request_restarts_it_without_a_duplicate_result(self):
  cmd=[sys.executable,'-u','-c',
       "import sys, json, os; [print(json.dumps({'pid':os.getpid(), 'value':json.loads(line)})) for line in sys.stdin]"]
  worker=JsonWorker('',command=cmd,idle_ms=80); seen=[]; failures=[]
  worker.result.connect(seen.append)
  worker.failed.connect(failures.append)
  try:
   for expected in (1,2):
    self.assertTrue(worker.submit({'turn':expected},timeout=2000))
    deadline=time.monotonic()+3
    while (len(seen)<expected or worker.process.processId()) and time.monotonic()<deadline:
     QTest.qWait(10)
    self.assertEqual(seen[-1]['value']['turn'], expected)
    self.assertEqual(worker.process.processId(),0)
   self.assertNotEqual(seen[0]['pid'],seen[1]['pid'])
   self.assertEqual(len(seen),2)
   self.assertEqual(failures,[])
  finally:
   worker.close()
 def test_cancellation_also_terminates_job_owned_grandchild(self):
  script="""import subprocess,sys,json
+child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
+sys.stdin.readline()
+print(json.dumps({'child':child.pid}),flush=True)
+sys.stdin.readline()
+""".replace('\n+','\n')
  worker=JsonWorker('',command=[sys.executable,'-c',script]);seen=[];worker.result.connect(seen.append)
  try:
   worker.submit({'op':'start'})
   deadline=time.monotonic()+3
   while not seen and time.monotonic()<deadline:QTest.qWait(20)
   self.assertTrue(seen)
   pid=seen[0]['child'];self.assertEqual(os.getpgid(pid),worker.process.processId())
   worker.cancel()
   path=Path('/proc')/str(pid)/'stat';deadline=time.monotonic()+2
   def running():
    # Z: ended, not yet collected; X: being collected right now. Neither is running.
    try:return path.read_text().split(') ',1)[1][0] not in 'ZX'
    except OSError:return False
   while running() and time.monotonic()<deadline:QTest.qWait(20)
   self.assertFalse(running())
  finally:worker.cancel()
