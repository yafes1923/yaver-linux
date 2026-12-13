"""Portal token rotation/storage and monitor-only selection; never host capture."""
import os,tempfile,unittest
from pathlib import Path
from yaver_linux.actions.screen_restore import ScreenRestoreStore,remote_device_options,source_options


class RestoreTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.store=ScreenRestoreStore(Path(self.tmp.name)/'screen')
 def test_opaque_token_is_private_single_use_and_rotated(self):
  self.assertTrue(self.store.save('opaque-first'))
  self.assertEqual(self.store.path.stat().st_mode&0o777,0o600)
  self.assertEqual(self.store.directory.stat().st_mode&0o777,0o700)
  self.assertEqual(self.store.take(),'opaque-first');self.assertEqual(self.store.take(),'')
  self.assertTrue(self.store.save('opaque-next'));self.assertEqual(self.store.take(),'opaque-next')
 def test_invalid_or_unsafe_storage_cannot_supply_permission(self):
  for token in ('',None,{'token':'wrong'},'bad\x00token','x'*4097):self.assertFalse(self.store.save(token))
  self.store.directory.mkdir(mode=0o700)
  other=Path(self.tmp.name)/'personal';other.write_text('untouched')
  self.store.path.symlink_to(other)
  self.assertEqual(self.store.take(),'');self.assertEqual(other.read_text(),'untouched')
  self.store.path.unlink();self.store.path.write_text('broken json');self.store.path.chmod(0o600)
  self.assertEqual(self.store.take(),'')
  self.store.path.write_text('{"version":1,"token":"public"}');self.store.path.chmod(0o644)
  self.assertEqual(self.store.take(),'')
 def test_restore_is_only_requested_when_portal_supports_it(self):
  self.assertEqual(source_options(3,'old-token'),{'types':1,'multiple':False})
  self.assertEqual(source_options(6),{'types':1,'multiple':False,'persist_mode':2})
  self.assertEqual(source_options(6,'opaque-token'),{'types':1,'multiple':False,'persist_mode':2,'restore_token':'opaque-token'})
 def test_storage_never_contains_hardware_or_screen_metadata(self):
  self.store.save('opaque-only')
  import json
  self.assertEqual(json.loads(self.store.path.read_text()),{'version':1,'token':'opaque-only'})
 def test_screen_and_remote_records_do_not_consume_each_other(self):
  self.assertTrue(self.store.save('screen-only'))
  self.assertTrue(self.store.remote_desktop().save('remote-only'))
  self.assertEqual(remote_device_options(1,self.store),{'types':3})
  self.assertEqual(remote_device_options(2,self.store),{'types':3,'persist_mode':2,'restore_token':'remote-only'})
  self.assertEqual(remote_device_options(2,self.store),{'types':3,'persist_mode':2})
  self.assertEqual(self.store.take(),'screen-only')
 def test_standalone_input_cannot_consume_a_combined_screen_permission(self):
  combined=self.store.remote_desktop()
  standalone=self.store.remote_desktop(input_only=True)
  self.assertTrue(combined.save('combined'))
  self.assertTrue(standalone.save('standalone'))
  self.assertEqual(remote_device_options(2,self.store,input_only=True)['restore_token'],'standalone')
  self.assertEqual(combined.take(),'combined')
 def test_forget_removes_only_the_selected_local_record(self):
  self.assertTrue(self.store.save('screen'))
  standalone=self.store.remote_desktop(input_only=True)
  self.assertTrue(standalone.save('standalone'))
  self.assertTrue(standalone.forget())
  self.assertEqual(standalone.take(),'')
  self.assertEqual(self.store.take(),'screen')
