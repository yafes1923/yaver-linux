"""ScreenCast state, transport scope, async capture and private image lifecycle."""
import os,tempfile,threading,time
from pathlib import Path
from unittest.mock import Mock,patch
from PySide6.QtCore import QBuffer,QIODevice,QTimer
from PySide6.QtGui import QImage,QColor
from test_daily_completion import QtTests
from yaver_linux.controller import Controller
from yaver_linux.actions.screen_share import ScreenShareSession,ScreenCastTransport
from yaver_linux.actions.screen_restore import ScreenRestoreStore
from yaver_linux.actions.portal import prepare_vision_png,vision_intent
from yaver_linux.security import Mode,PolicyError


def png():
 image=QImage(160,100,QImage.Format.Format_RGB32);image.fill(QColor('cyan'))
 buffer=QBuffer();buffer.open(QIODevice.OpenModeFlag.WriteOnly);image.save(buffer,'PNG')
 return bytes(buffer.data())


class ScreenTests(QtTests):
 def test_source_selection_waits_for_user_without_automatic_timeout(self):
  session,fd,_=self.make_session()
  session.request(Mode.ROOT,True)
  self.assertTrue(session.pending);self.assertFalse(session.timer.isActive())
  self.grant(session,fd)
  self.assertTrue(session.active);self.assertFalse(session.timer.isActive())
 def make_session(self):
  reader=Mock();reader.read.return_value=png()
  session=ScreenShareSession(transport=Mock(),presence=lambda:True,frames=reader)
  self.addCleanup(session.close)
  read,write=os.pipe();self.addCleanup(os.close,write);self.addCleanup(os.close,read)
  return session,read,reader
 def grant(self,session,fd):
  session.request(Mode.ROOT,True)
  session._opened(session.generation,{'session':'/org/freedesktop/portal/desktop/session/test','streams':[(42,{'source_type':2})],'fd':fd,'locked':False})
 def test_denial_connection_failure_and_invalid_fd_fail_closed(self):
  session,fd,_=self.make_session()
  session.request(Mode.ROOT,True);session._opened(session.generation,{'error':True})
  self.assertFalse(session.active);self.assertIn('reddedildi',session.status)
  session.transport.begin.side_effect=RuntimeError('sensitive fixture')
  session.request(Mode.ROOT,True);self.assertFalse(session.active);self.assertNotIn('sensitive',session.status)
  session.transport.begin.side_effect=None
  self.grant(session,-1);self.assertFalse(session.active)
  with self.assertRaises(PolicyError):session.capture_async()
 def test_screen_grant_needs_no_devices_and_never_permits_input(self):
  session,fd,_=self.make_session();self.grant(session,fd)
  self.assertTrue(session.active);self.assertIn('pencere',session.status)
  with self.assertRaises(PolicyError):session.pointer(None,1,1)
  with self.assertRaises(PolicyError):session.key(None,20,1)
  session.stop();self.assertFalse(session.active)
  with self.assertRaises(PolicyError):session.capture_async()
 def test_root_restore_token_is_saved_only_for_the_original_remote_scope(self):
  session,fd,_=self.make_session()
  profile=tempfile.TemporaryDirectory()
  self.addCleanup(profile.cleanup)
  session.restore_store=ScreenRestoreStore(profile.name)
  session.restore_store.save('existing-screen')
  session.request(Mode.ROOT,True)
  session._opened(session.generation,{'session':'/org/freedesktop/portal/desktop/session/test',
      'streams':[(42,{})],'fd':fd,'locked':False,'devices':3,'unified_control':True,
      'remote_desktop':True,'restore_token':'new-remote'})
  self.assertTrue(session.control_active)
  self.assertTrue(session.restore_available)
  self.assertEqual(session.restore_store.remote_desktop().take(),'new-remote')
  self.assertEqual(session.restore_store.take(),'existing-screen')
 def test_portal_start_rotates_before_pipewire_and_external_close_forgets_only_that_scope(self):
  with tempfile.TemporaryDirectory() as profile:
   store=ScreenRestoreStore(profile)
   transport=ScreenCastTransport(restore_store=store)
   self.assertTrue(store.save('screen'))
   self.assertFalse(transport._save_restore(store,{'streams':[(42,{})], 'devices':1,
                                                   'restore_token':'incomplete'},combined=True))
   self.assertTrue(transport._save_restore(store,{'streams':[(42,{})], 'devices':3,
                                                  'restore_token':'rotated'},combined=True))
   self.assertTrue(store.remote_desktop().path.is_file())
   transport.closed()
   self.assertEqual(store.remote_desktop().take(),'')
   self.assertEqual(store.take(),'screen')
 def test_stale_grant_and_locked_session_cannot_capture(self):
  session,fd,_=self.make_session();session.request(Mode.ROOT,True);old=session.generation
  session.stop();session._opened(old,{'fd':fd});self.assertFalse(session.active)
  self.grant(session,fd);session.set_locked(True);self.assertFalse(session.active)
 def test_capture_does_not_block_qt_and_stop_discards_late_frame(self):
  session,fd,reader=self.make_session();self.grant(session,fd)
  release=threading.Event();started=threading.Event();results=[];ticks=[]
  def read(*args,**kwargs):
   started.set();release.wait();return png()
  reader.read.side_effect=read;session.captured.connect(lambda *args:results.append(args))
  session.capture_async();QTimer.singleShot(5,lambda:ticks.append(True))
  try:
   self.wait(lambda:started.is_set() and bool(ticks))
   session.stop()
  finally:
   release.set()
  self.wait(lambda:not session.jobs)
  self.assertEqual(results,[])
 def test_frame_failure_is_sanitized_and_close_joins_worker(self):
  session,fd,reader=self.make_session();self.grant(session,fd)
  reader.read.side_effect=RuntimeError('data:image/png;base64, PRIVATE SCREEN')
  results=[];session.captured.connect(lambda _,data:results.append(data))
  session.capture_async();self.wait(lambda:bool(results));session.close()
  self.assertIn('error',results[0]);self.assertNotIn('PRIVATE',str(results));self.assertFalse(session.jobs)
 def test_image_limits_and_intents(self):
  for text in ('Ekranımda ne görüyorsun?','Şu an ne görüyorsun?','Terminaldeki hata ne anlama geliyor?'):
   self.assertTrue(vision_intent(text),text)
  self.assertTrue(vision_intent('Bu hata nasıl çözülür?',sharing=True))
  self.assertIsNone(vision_intent('Bu hata nasıl çözülür?',sharing=False))
  for frame in (b'',b'not an image',b'\x89PNG\r\n\x1a\n'+bytes(20)+b'IEND\xaeB`\x82'):
   with self.assertRaises(PolicyError):prepare_vision_png(frame)
 def test_invalid_image_never_reaches_provider_and_metadata_is_removed(self):
  from yaver_linux.providers.codex import CodexProvider
  provider=CodexProvider();provider.ready=provider.authenticated=True
  try:
   with patch.object(provider,'_request') as request:
    for value in ('data:image/png;base64,not-png','https://example.org/image.png','data:image/png;base64,AAAA'):
     provider.send('Ekrana bak','image',image_url=value)
    request.assert_not_called()
  finally:provider.close()
  import base64
  image=QImage();image.loadFromData(png(),'PNG');image.setText('Comment','private-screen-metadata')
  buffer=QBuffer();buffer.open(QIODevice.OpenModeFlag.WriteOnly);image.save(buffer,'PNG')
  prepared=prepare_vision_png(bytes(buffer.data()))
  self.assertNotIn(b'private-screen-metadata',base64.b64decode(prepared['data_url'].split(',',1)[1]))
  from yaver_linux.actions.screen_share import FramePreviewProvider
  from PySide6.QtCore import QSize
  preview=FramePreviewProvider();preview.set_frame('opaque-id',prepared['data_url'])
  self.assertFalse(preview.requestImage('opaque-id',QSize(),QSize()).isNull())
  preview.clear();self.assertTrue(preview.requestImage('opaque-id',QSize(),QSize()).isNull())
 def test_stop_during_inference_cancels_and_discards_late_deltas(self):
  with tempfile.TemporaryDirectory() as tmp:
   b=Controller(Path(tmp));b.preferences.values['spokenReplies']=False
   try:
    self.wait(lambda:b.memory.ready)
    b.setMode('Root');b._authenticated=True;b._models=[{'id':'image','inputModalities':['image']}];b._model='image'
    b.desktopTasks.portal.active=True;b.desktopTasks.portal.generation=10;b._screen_auto_epoch=10
    with patch.object(b.desktopTasks.portal,'capture_async',return_value=10),patch.object(b.provider,'send'),patch.object(b.provider,'cancel') as cancel:
     b.sendMessage('Ekranımda ne var?');b.desktopTasks.portal.captured.emit(10,prepare_vision_png(png()))
     self.assertFalse(b.visionPending);self.assertTrue(b.busy)
     b.stopScreenShare();cancel.assert_called();self.assertTrue(b.busy)
     b._delta('PRIVATE LATE IMAGE DETAIL');self.assertNotIn('PRIVATE',b.messages[-1]['text'])
     b._completed('completed');self.assertFalse(b.busy);self.assertEqual(b.messages[-1]['status'],'Durduruldu')
   finally:b.close()
 def test_preview_invalidated_on_disconnect_mode_and_stop_without_storage(self):
  with tempfile.TemporaryDirectory() as tmp:
   b=Controller(Path(tmp));b.preferences.values['spokenReplies']=False
   try:
    self.wait(lambda:b.memory.ready)
    b.setMode('Root');b._authenticated=True;b._models=[{'id':'image','default':True,'inputModalities':['image','text']}];b._model='image'
    b.desktopTasks.portal.active=True;b.desktopTasks.portal.generation=10;b._screen_auto_epoch=10
    with patch.object(b.desktopTasks.portal,'capture_async',return_value=10),patch.object(b.provider,'send') as cloud:
     b.sendMessage('Ekranımda ne görüyorsun?');self.assertTrue(b.busy)
     b._authenticated_changed(False)
     b.desktopTasks.portal.captured.emit(10,prepare_vision_png(png()));self.assertFalse(b.visionPending)
     b._authenticated_changed(False);self.assertFalse(b.visionPending);cloud.assert_not_called()
     self.wait(lambda:not b.memory.busy)
     self.assertFalse(b.memory.conversations)
     self.assertNotIn('data:image',str(b.events))
   finally:b.close()
