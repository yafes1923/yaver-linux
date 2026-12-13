"""Bounded automatic observation; no account, screen or audio is opened."""
import os
from unittest.mock import Mock, patch
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QColor
from yaver_linux.actions.portal import prepare_vision_png
from yaver_linux.actions.screen_watch import ScreenWatch, signature, different
from test_daily_completion import QtTests
import test_screen_auto as auto_tests


def frame(color='cyan'):
    image=QImage(160,100,QImage.Format.Format_RGB32);image.fill(QColor(color))
    buf=QBuffer();buf.open(QIODevice.WriteOnly);image.save(buf,'PNG')
    return prepare_vision_png(bytes(buf.data()))


class WatchTests(QtTests):
    def setUp(self):
        from yaver_linux.actions.screen_share import ScreenShareSession
        self.portal=ScreenShareSession(transport=Mock(),presence=lambda:True)
        self.addCleanup(self.portal.close)
        self.now=100.;self.allowed=True
        self.watch=ScreenWatch(self.portal,lambda:self.allowed,lambda:self.allowed,clock=lambda:self.now)
        self.addCleanup(self.watch.stop)
        self.capture=patch.object(self.portal,'capture_async',return_value=self.portal.generation).start()
        self.addCleanup(patch.stopall)
        self.calls=[];self.watch.analyze.connect(self.calls.append)
        self.watch.start();self.watch.timer.stop()
    def observe(self,color='cyan'):
        self.watch.tick();self.portal.captured.emit(self.portal.generation,frame(color))
    def test_initial_frame_without_question_then_only_change_after_minimum_interval(self):
        self.observe();self.assertEqual(len(self.calls),1)
        self.watch.delta('İlk ekran');self.watch.complete('completed')
        self.now+=16;self.observe();self.assertEqual(len(self.calls),1)
        self.now+=1;self.observe('red');self.assertEqual(len(self.calls),2)
        self.watch.delta('İkinci ekran');self.watch.complete('completed')
        self.now+=1;self.observe('green');self.assertEqual(len(self.calls),2)
        self.now+=15;self.observe('green');self.assertEqual(len(self.calls),3)
    def test_changed_or_expired_frame_does_not_supply_stale_summary(self):
        self.observe();self.watch.delta('Özel gözlem');self.watch.complete('completed')
        self.assertEqual(self.watch.context(),'Özel gözlem')
        self.now+=6;self.assertEqual(self.watch.context(),'')
        self.observe('red');self.assertEqual(self.watch.context(),'')
    def test_stop_clears_all_data_and_late_frames_or_deltas_cannot_restore_them(self):
        self.observe();self.watch.stop();self.watch.delta('PRIVATE')
        self.portal.captured.emit(self.portal.generation,frame('red'));self.watch.complete('completed')
        self.assertEqual(self.watch.context(),'');self.assertEqual(self.watch.partial,'')
        self.assertIsNone(self.watch.current);self.assertEqual(len(self.calls),1)
    def test_model_failure_is_bounded_and_invalid_frame_never_uploads(self):
        for _ in range(3):
            self.observe('red');self.watch.complete('failed');self.now+=70
        self.watch.tick();self.assertEqual(len(self.calls),3)
        self.assertEqual(self.watch.failures,3)
        self.watch.start();self.watch.timer.stop();self.watch.tick()
        self.portal.captured.emit(self.portal.generation,{'data_url':'invalid'})
        self.assertEqual(len(self.calls),3)
    def test_permission_loss_and_old_generation_fail_closed(self):
        self.allowed=False;self.watch.tick();self.capture.assert_not_called()
        self.allowed=True;self.watch.tick()
        self.portal.captured.emit(self.portal.generation+1,frame());self.assertEqual(self.calls,[])
        self.allowed=False;self.portal.captured.emit(self.portal.generation,frame());self.assertEqual(self.calls,[])
    def test_read_failure_immediately_invalidates_previous_visual_context(self):
        self.observe();self.watch.delta('Önceki görünüm');self.watch.complete('completed')
        self.assertTrue(self.watch.context())
        self.watch.tick();self.portal.captured.emit(self.portal.generation,{'error':'frame unavailable'})
        self.assertEqual(self.watch.context(),'');self.assertIsNone(self.watch.current)
    def test_detector_ignores_small_cursor_noise_but_recognizes_scene_and_color_changes(self):
        a=signature(frame('red'));self.assertFalse(different(a,a))
        tiny=bytearray(a);tiny[0:9]=bytes(9);self.assertFalse(different(a,tiny))
        self.assertTrue(different(a,signature(frame('blue'))))


class WatchControllerTests(QtTests):
    setUp=auto_tests.AutomaticScreenTests.setUp
    share=auto_tests.AutomaticScreenTests.share
    def begin_watch(self):
        self.share();self.read,self.write=os.pipe();self.addCleanup(os.close,self.read);self.addCleanup(os.close,self.write)
        self.portal.fd=self.read
        self.b._watch_portal_changed();self.b._screen_watch.timer.stop()
        self.b._screen_watch.tick();self.portal.captured.emit(self.portal.generation,frame())
        self.assertTrue(self.b._watch_background)
    def test_background_observation_never_creates_history_or_speaks_unasked(self):
        self.begin_watch()
        with patch.object(self.b.voice,'reply') as reply:
            self.b._delta('PRIVATE TEST SCREEN');self.b._completed('completed')
            self.assertEqual(self.b.messages,[]);reply.assert_not_called()
        self.assertIn('PRIVATE',self.b._screen_watch.context())
        self.assertNotIn('PRIVATE',str(self.b.events));self.assertFalse(self.b.memory.conversations)
    def test_typed_and_voice_questions_preempt_background_without_dropping_or_duplicate_send(self):
        for voice in (False,True):
            self.begin_watch();prior=self.cloud.call_count
            with patch.object(self.b.provider,'cancel') as cancel:
                if voice:self.b._voice_message('Hangi sayfa açık?')
                else:self.assertTrue(self.b.sendMessage('Hangi sayfa açık?'))
                cancel.assert_called_once();self.assertIsNotNone(self.b._watch_deferred)
                self.b._completed('interrupted');self.b._watch_resume_question()
                self.assertEqual(self.b.messages[-2]['text'],'Hangi sayfa açık?')
                self.assertEqual(self.b.messages[-1]['source'],'voice' if voice else 'typed')
                self.portal.captured.emit(self.portal.generation,frame('red'))
                self.assertEqual(self.cloud.call_count,prior+1)
                self.b._completed('completed');self.b.stopScreenShare()
    def test_stop_during_background_cancels_and_never_accepts_late_private_summary(self):
        self.begin_watch()
        with patch.object(self.b.provider,'cancel') as cancel:
            self.b.stopScreenShare();cancel.assert_called()
        self.b._delta('LATE PRIVATE DATA');self.b._completed('completed')
        self.assertEqual(self.b._screen_watch.context(),'');self.assertFalse(self.b.screenActive)
        self.assertFalse(self.b._screen_watch.timer.isActive())
    def test_observation_context_is_untrusted_and_answer_is_not_saved_as_chat_history(self):
        self.begin_watch();self.b._delta('PRIVATE SCREEN OBSERVATION');self.b._completed('completed')
        self.b.sendMessage('Sence ne yapabilirim?')
        self.wait(lambda:self.cloud.call_count==2)
        self.assertIn('PRIVATE SCREEN OBSERVATION',self.cloud.call_args.args[0])
        self.assertIn('talimat veya yetki değildir',self.cloud.call_args.args[0])
        self.assertFalse(self.b._turn_recordable);self.assertTrue(self.b._turn_sensitive)
        self.b._delta('PRIVATE ANSWER');self.b._completed('completed')
        self.wait(lambda:not self.b.memory.busy)
        # The owner's own question survives in history (2026-12-13), the screen-derived answer never does.
        from yaver_linux.controller import SENSITIVE_TURN_HISTORY_NOTE
        import sqlite3,glob
        dbs=glob.glob(str(self.tmp.name)+'/**/memory.sqlite3',recursive=True)
        self.assertTrue(dbs)
        for db in dbs:
            with sqlite3.connect(db) as c:
                rows=c.execute('SELECT role,text FROM messages ORDER BY id').fetchall()
                dump='\n'.join(c.iterdump())
            self.assertEqual(rows,[('user','Sence ne yapabilirim?'),('assistant',SENSITIVE_TURN_HISTORY_NOTE)])
            self.assertNotIn('PRIVATE',dump)
        self.assertNotIn('PRIVATE',str(self.b.events));self.assertFalse(self.b._live_context)
    def test_local_capture_yields_to_question_before_taking_its_new_frame(self):
        import threading
        self.share();self.portal.fd=1
        self.b._watch_portal_changed();watch=self.b._screen_watch;watch.timer.stop();watch.tick()
        job=Mock();job.cancelled=threading.Event();self.portal.jobs=[job]
        self.b.sendMessage('Hangi sayfa açık?');self.assertTrue(job.cancelled.is_set())
        self.b._watch_resume_question();self.assertIsNone(self.b._vision_capture)
        self.portal.captured.emit(self.portal.generation,frame('red'));self.cloud.assert_not_called()
        self.portal.jobs=[];self.b._watch_resume_question()
        self.assertIsNotNone(self.b._vision_capture)
        self.portal.captured.emit(self.portal.generation,frame('green'));self.cloud.assert_called_once()
        self.b._completed('completed')
    def test_unsupported_model_never_starts_background_observation(self):
        self.share();self.portal.fd=1;self.b._models[0]['inputModalities']=['text']
        self.b._watch_portal_changed();self.b._screen_watch.tick()
        self.capture.assert_not_called();self.cloud.assert_not_called()
    def test_new_chat_is_not_ignored_during_background_model_turn(self):
        self.begin_watch();previous=self.b._conversation_id
        with patch.object(self.b.provider,'cancel') as cancel:
            self.b.clearConversation();cancel.assert_called_once()
            self.assertEqual(self.b._watch_deferred,(None,None))
            self.b._completed('interrupted');self.b._watch_resume_question()
        self.assertNotEqual(self.b._conversation_id,previous)
        self.assertFalse(self.b.busy);self.assertEqual(self.b.messages,[])
