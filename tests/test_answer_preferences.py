import sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication
from yaver_linux.answer_policy import math_answer,response_instructions
from yaver_linux.controller import Controller
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.preferences import Preferences
from test_voice import FakeAudio,FakeJob


class AnswerPreferenceTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def test_small_arithmetic_is_exact_and_not_a_shell_or_python_evaluator(self):
  for query,answer in [('2 artı 2 kaç eder?','4.'),('Hesapla: (12-2)/4','2,5.'),('0,1+0,2','0,3.'),('8/0','Sıfıra bölme yapılamaz.')]:
   self.assertEqual(math_answer(query),answer)
  for query in ['__import__("os").system("id")','2**99999999999999','[1,2][0]','2 dolar kaç TL?','1+'*100,'2026-11-03']:
   self.assertIsNone(math_answer(query))
 def test_typed_and_voice_lengths_are_independent_and_detail_request_overrides(self):
  values={'voiceResponseLength':'short','textResponseLength':'detailed'}
  self.assertIn('Sesli tercih kısa',response_instructions(True,values,'Linux nedir?'))
  self.assertIn('Yazılı tercih ayrıntılı',response_instructions(False,values,'Linux nedir?'))
  self.assertIn('ayrıntılı sesli',response_instructions(True,values,'Ayrıntılı anlat'))
  self.assertIn('netleştirme',response_instructions(True,values,'Soru'))
 def test_math_date_have_no_provider_network_or_images_and_work_without_login(self):
  with tempfile.TemporaryDirectory() as root:
   backend=Controller(Path(root),auto_connect=False)
   try:
    with patch.object(backend.provider,'send') as model,patch.object(backend.network.worker,'submit') as network,patch.object(backend.voice,'reply'):
     for query in ('2+2 kaç eder?','Bugün ayın kaçı?'):
      self.assertTrue(backend.sendMessage(query));self.assertEqual(backend.messages[-1]['images'],[])
     model.assert_not_called();network.assert_not_called()
   finally:backend.close()
 def test_response_preferences_persist_without_changing_engine_or_model(self):
  with tempfile.TemporaryDirectory() as root:
   prefs=Preferences(root);voice=VoiceConversation(prefs,audio=FakeAudio(),stt=FakeJob(),tts=FakeJob())
   try:
    before=dict(prefs.values);voice.configureAnswers('detailed','short')
    expected=dict(before,voiceResponseLength='detailed',textResponseLength='short')
    self.assertEqual(prefs.values,expected);self.assertEqual(Preferences(root).values,expected)
    voice._speak('Bir cümle. '*6)
    self.assertGreater(voice.tts.requests[-1]['text'].count('cümle'),3)
   finally:voice.close()
