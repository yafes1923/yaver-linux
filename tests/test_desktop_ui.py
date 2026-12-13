import json,subprocess,sys,unittest
from pathlib import Path

class DesktopUiTests(unittest.TestCase):
 def test_fake_chat_recipient_message_confirmation_and_no_live_send(self):
  root=Path(__file__).resolve().parents[1]
  result=subprocess.run([sys.executable,str(root/'tests/fixtures/desktop_ui.py')],cwd=root,capture_output=True,text=True,timeout=12)
  self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
  self.assertEqual(result.stderr,'');self.assertTrue(all(json.loads(result.stdout).values()))
