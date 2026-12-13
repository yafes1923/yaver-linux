import json,subprocess,sys,unittest
from pathlib import Path
class IntegrationsUiTests(unittest.TestCase):
 def test_settings_consent_shortcut_and_secret_fields_in_real_qml(self):
  root=Path(__file__).resolve().parents[1]
  result=subprocess.run([sys.executable,str(root/'tests/fixtures/integrations_ui.py')],cwd=root,capture_output=True,text=True,timeout=8)
  self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
  self.assertEqual(result.stderr,'')
  self.assertTrue(all(json.loads(result.stdout).values()))
