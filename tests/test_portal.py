import sys,unittest
from pathlib import Path
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6.QtCore import QCoreApplication
from yaver_linux.actions.portal import PortalSession
from yaver_linux.security import Mode,PolicyError

class PortalTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def setUp(self):
  self.transport=Mock();self.focus=True;self.frames=Mock();self.frames.read.return_value=b'fixture-frame'
  self.portal=PortalSession(transport=self.transport,presence=lambda:True,focus=lambda target:self.focus and target=='whatsapp',frames=self.frames)
 def tearDown(self):self.portal.stop()
 def grant(self,**override):
  self.portal.request(Mode.ROOT,True);callback=self.transport.begin.call_args.args[0]
  callback(dict(session='/fixture/session',streams=[(42,{})],devices=3,locked=False,fd=9,**override))
 def test_advice_and_missing_gesture_never_request_portal(self):
  with self.assertRaises(PolicyError):self.portal.request(Mode.ADVICE,True)
  with self.assertRaises(PolicyError):self.portal.request(Mode.ROOT,False)
  self.transport.begin.assert_not_called()
 def test_denied_or_malformed_permission_is_not_screen_access(self):
  self.portal.request(Mode.ROOT,True);self.transport.begin.call_args.args[0]({'error':True});self.assertFalse(self.portal.active)
  self.portal.request(Mode.ROOT,True);self.transport.begin.call_args.args[0]({'session':'x','streams':'invalid','devices':3,'locked':False})
  self.assertFalse(self.portal.active)
 def test_granted_capture_remains_in_memory_and_input_has_focus_guard(self):
  self.grant();self.assertEqual(self.portal.capture('whatsapp'),b'fixture-frame')
  self.portal.pointer('whatsapp',20,40);self.portal.key('whatsapp',30,1)
  self.transport.pointer.assert_called_once();self.transport.key.assert_called_once()
 def test_wrong_focus_stops_without_sending_input(self):
  self.grant();self.focus=False
  with self.assertRaises(PolicyError):self.portal.key('whatsapp',30,1)
  self.transport.key.assert_not_called();self.assertFalse(self.portal.active)
 def test_lock_expiry_cancel_and_stale_grant_do_not_restart(self):
  self.grant();self.portal.set_locked(True);self.assertFalse(self.portal.active)
  self.portal.request(Mode.ROOT,True);old=self.transport.begin.call_args.args[0];self.portal.stop()
  old({'session':'x','streams':[(1,{})],'devices':3,'locked':False});self.assertFalse(self.portal.active)
  self.grant();self.portal.timer.timeout.emit();self.assertFalse(self.portal.active)
 def test_no_frame_reader_or_unverified_focus_is_explicitly_unsupported(self):
  self.grant();self.portal.frames=None
  with self.assertRaisesRegex(PolicyError,'okuyucu'):self.portal.capture('whatsapp')
  self.portal.focus=lambda target:False
  with self.assertRaises(PolicyError):self.portal.pointer('whatsapp',1,2)
 def test_transport_or_focus_exception_clears_session_without_input(self):
  self.grant();self.portal.focus=lambda target:(_ for _ in ()).throw(RuntimeError('fixture'))
  self.transport.close.side_effect=RuntimeError('bus disconnected')
  with self.assertRaises(PolicyError):self.portal.key('whatsapp',30,1)
  self.assertFalse(self.portal.active);self.assertFalse(self.portal.timer.isActive());self.assertEqual(self.portal.fd,-1)
  self.transport.key.assert_not_called()
 def test_begin_failure_and_input_failure_are_turkish_and_closed(self):
  self.transport.begin.side_effect=RuntimeError('bus disconnected');self.portal.request(Mode.ROOT,True)
  self.assertFalse(self.portal.pending);self.assertIn('başlatılamadı',self.portal.status)
  self.transport.begin.side_effect=None;self.grant();self.transport.key.side_effect=RuntimeError('bus disconnected')
  with self.assertRaisesRegex(PolicyError,'iletilemedi'):self.portal.key('whatsapp',30,1)
  self.assertFalse(self.portal.active)

class PortalWireTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def test_options_have_one_variant_layer_and_tokens_are_plain_strings(self):
  from yaver_linux.actions.portal import QtPortalTransport
  t=QtPortalTransport();t.bus=Mock();t.bus.baseService.return_value=':1.42';t.bus.connect.return_value=True;t.call=Mock()
  try:
   t.request(t.REMOTE,'CreateSession',[],{'session_handle_token':'fixture_token'},lambda _:None)
   options=t.call.call_args.args[2][-1]
   self.assertIsInstance(options['session_handle_token'],str);self.assertIsInstance(options['handle_token'],str)
  finally:t.close()
 def test_uint_properties_keep_required_native_dbus_type(self):
  from yaver_linux.actions.portal import PortalNumbers
  obj=PortalNumbers()
  for name,value in [('zero',0),('two',2),('three',3)]:
   prop=obj.metaObject().property(obj.metaObject().indexOfProperty(name))
   self.assertEqual(prop.typeName(),'uint');self.assertEqual(prop.read(obj),value)
 def test_response_exception_closes_control_instead_of_leaving_it_pending(self):
  from yaver_linux.actions.portal import QtPortalTransport,Response
  t=QtPortalTransport();t.disconnect_request=Mock();t.closed=Mock()
  def fail(_):raise ValueError('fixture')
  r=Response(t,'/fixture',fail);r.response(0,{})
  self.assertTrue(r.done);t.closed.assert_called_once();self.assertIn('güvenli',t.last_error);t.close()

 def test_unpack_dbus_decodes_portal_streams_signature(self):
  import subprocess,uuid
  from PySide6.QtCore import QEventLoop,QTimer,SLOT
  from PySide6.QtDBus import QDBusConnection,QDBusMessage
  from yaver_linux.actions.portal import QtPortalTransport,Response
  bus=QDBusConnection.sessionBus()
  if not bus.isConnected():self.skipTest('Session DBus unavailable')
  path='/org/freedesktop/portal/desktop/request/test_'+uuid.uuid4().hex
  t=QtPortalTransport();t.disconnect_request=Mock();received=[]
  loop=QEventLoop();QTimer.singleShot(2000,loop.quit)
  def got(data):received.append(data);loop.quit()
  r=Response(t,path,got)
  try:
   self.assertTrue(bus.connect('',path,'org.freedesktop.portal.Request','Response',r,SLOT('response(uint,QVariantMap)')))
   # Wait for the same bus connection to finish installing its signal match.
   ready=bus.interface().call('GetId')
   self.assertEqual(ready.type(),QDBusMessage.MessageType.ReplyMessage)
   subprocess.run(['gdbus','emit','--session','--object-path',path,'--signal','org.freedesktop.portal.Request.Response','uint32 0',"{'streams': <[(uint32 42, {'position': <(0, 0)>, 'size': <(1920, 1080)>, 'source_type': <uint32 2>})]>, 'devices': <uint32 3>, 'restore_token': <'tok'>}"],check=True,timeout=5)
   loop.exec()
   self.assertEqual(len(received),1)
   self.assertEqual(received[0]['devices'],3)
   self.assertEqual(received[0]['streams'],[(42,{'position':(0,0),'size':(1920,1080),'source_type':2})])
  finally:
   bus.disconnect('',path,'org.freedesktop.portal.Request','Response',r,SLOT('response(uint,QVariantMap)'));t.close()
 # Host root ownership can be mapped to another UID inside a sandbox.
 @patch('yaver_linux.actions.portal.Path.stat',return_value=Mock(st_mode=0o100755,st_uid=0))
 def test_pipewire_frame_reader_validates_png_and_closes_dup_fd(self,_binary_stat):
  import os
  from types import SimpleNamespace
  from yaver_linux.actions.portal import PipeWireFrameReader
  r,w=os.pipe()
  try:
   valid_png=b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x00IEND\xaeB`\x82'
   seen=[]
   def runner(cmd,**kw):
    seen.append((cmd,kw['pass_fds']))
    return SimpleNamespace(returncode=0,stdout=valid_png)
   reader=PipeWireFrameReader(runner=runner,binary=Path('/bin/sh'))
   self.assertEqual(reader.read(r,42),valid_png)
   self.assertEqual(len(seen),1)
   dup_fd=seen[0][1][0]
   with self.assertRaises(OSError):os.fstat(dup_fd)
   with self.assertRaises(PolicyError):reader.read(-1,42)
   with self.assertRaises(PolicyError):reader.read(r,0)
   bad_reader=PipeWireFrameReader(runner=lambda *a,**k:SimpleNamespace(returncode=1,stdout=valid_png),binary=Path('/bin/sh'))
   with self.assertRaises(PolicyError):bad_reader.read(r,42)
   corrupt_reader=PipeWireFrameReader(runner=lambda *a,**k:SimpleNamespace(returncode=0,stdout=b'not-a-png'),binary=Path('/bin/sh'))
   with self.assertRaises(PolicyError):corrupt_reader.read(r,42)
   _binary_stat.return_value=SimpleNamespace(st_mode=0o100755,st_uid=1000)
   with self.assertRaises(PolicyError):reader.read(r,42)
  finally:
   os.close(r);os.close(w)


class PortalShortcutTests(unittest.TestCase):
    def test_plus_shortcut_delivers_both_keys_and_releases_them(self):
        from PySide6.QtDBus import QDBusMessage
        from yaver_linux.agent.portal_input import WaylandPortalInputController

        controller = WaylandPortalInputController()
        controller._guard_target = Mock()
        bus = Mock()
        bus.call.return_value.type.return_value = QDBusMessage.MessageType.ReplyMessage
        controller._bus = bus
        controller._session_handle = "/org/freedesktop/portal/desktop/session/test"
        controller.send_shortcut("Ctrl++", target_app="fixture")
        symbols = [call.args[0].arguments()[2] for call in bus.call.call_args_list]
        self.assertEqual(symbols, [0xFFE3, 0xFFAB, 0xFFAB, 0xFFE3])
        with self.assertRaises(PolicyError):
            controller.send_shortcut("Ctrl++Alt+Delete", target_app="fixture")
        with self.assertRaises(PolicyError):
            controller.send_shortcut("Ctrl+Alt+Delete", target_app="fixture")
        self.assertEqual(bus.call.call_count, 4)
