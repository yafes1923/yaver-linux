"""User-local KDE entry and the live-source launcher; no personal installation."""
import importlib.util,os,subprocess,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

class DesktopLauncherTests(unittest.TestCase):
 def test_default_entry_uses_project_launcher_logo_and_stable_id(self):
  spec=importlib.util.spec_from_file_location('desktop_install',ROOT/'tools/install_desktop_entry.py')
  module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
  with tempfile.TemporaryDirectory() as tmp:
   desktop,icon=module.install_user_desktop(Path(tmp))
   fields=dict(line.split('=',1) for line in desktop.read_text().splitlines() if '=' in line)
   self.assertEqual(fields['Exec'],'"'+str(ROOT/'yaver')+'"')
   self.assertEqual(fields['Path'],str(ROOT))
   self.assertEqual(fields['Terminal'],'false');self.assertEqual(fields['StartupWMClass'],'yaver-linux')
   self.assertEqual(fields['Icon'],'yaver-linux');self.assertTrue(icon.is_file())
   self.assertEqual(desktop.name,'yaver-linux.desktop')
   result=subprocess.run(['/usr/bin/desktop-file-validate',str(desktop)],capture_output=True,text=True)
   self.assertEqual(result.returncode,0,result.stdout+result.stderr)
 def test_launcher_resolves_source_and_venv_from_a_foreign_directory(self):
  with tempfile.TemporaryDirectory() as tmp:
   project=Path(tmp)/'project with spaces';project.mkdir();(project/'src').mkdir()
   launcher=project/'yaver';launcher.write_bytes((ROOT/'yaver').read_bytes());launcher.chmod(0o700)
   binary=project/'.venv/bin';binary.mkdir(parents=True)
   fake=binary/'python';fake.write_text('#!/usr/bin/bash\nprintf "%s\\n" "$PYTHONPATH" "$@"\n');fake.chmod(0o700)
   result=subprocess.run([str(launcher),'--smoke-test'],cwd='/tmp',capture_output=True,text=True)
   self.assertEqual(result.returncode,0)
   self.assertEqual(result.stdout.splitlines(),[str(project/'src'),'-m','yaver_linux','--smoke-test'])
