import sys,unittest,tempfile
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication
from yaver_linux.actions.catalog import mode_permission,CATALOG
from yaver_linux.actions.controller import ActionService
from yaver_linux.security import Mode
from test_voice import FakeJob

class DesktopModesTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def test_advice_has_read_only_authority_for_catalog(self):
  for action in CATALOG:self.assertEqual(mode_permission(Mode.ADVICE,action),'read' if CATALOG[action][1]==0 and CATALOG[action][3] else 'guide')
 def test_basic_has_read_desktop_and_noncritical_planning(self):
  self.assertEqual(mode_permission(Mode.ROOT,'disk.usage'),'read')
  self.assertEqual(mode_permission(Mode.ROOT,'desktop.open'),'desktop')
  self.assertEqual(mode_permission(Mode.ROOT,'package.install'),'confirmed-plan')
  self.assertEqual(mode_permission(Mode.ROOT,'snapshot.restore'),'root-plan')
 def test_switch_to_advice_revokes_desktop_permission(self):
  with tempfile.TemporaryDirectory() as folder:
   service=ActionService(folder,worker=FakeJob(),presence=lambda:True)
   try:
    service.setDesktopAllowed(True);self.assertFalse(service.desktopAllowed)
    service.set_mode(Mode.ROOT);service.setDesktopAllowed(True);self.assertTrue(service.desktopAllowed)
    service.set_mode(Mode.ADVICE);self.assertFalse(service.desktopAllowed)
   finally:service.close()
