import json,subprocess,sys,unittest
from pathlib import Path

class ActionsUiTests(unittest.TestCase):
 def test_actual_qml_approval_cancel_and_restart_safe_controls(self):
  root=Path(__file__).resolve().parents[1]
  result=subprocess.run([sys.executable,str(root/'tests/fixtures/actions_ui.py')],capture_output=True,text=True,cwd=root,timeout=12)
  self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
  self.assertEqual(result.stderr,'')
  self.assertTrue(all(json.loads(result.stdout).values()))
