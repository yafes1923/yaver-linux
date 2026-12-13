import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QCoreApplication, QUrl
from yaver_linux.audio.models import stt_files, local_model_path
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.preferences import Preferences
from test_voice import FakeAudio, FakeJob


class VoiceModelPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def assets(self, root):
        model = root / '.models/faster-whisper-base'
        model.mkdir(parents=True)
        for name in ('model.bin','config.json','tokenizer.json','vocabulary.txt'):
            (model/name).write_bytes(b'fixture')
        piper = root/'.models/voice.onnx'
        piper.write_bytes(b'fixture')
        Path(str(piper)+'.json').write_text(json.dumps({'language':{'code':'tr_TR'}}))
        return model,piper

    def test_text_vocabulary_is_supported_but_missing_tokenizer_still_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            model,_ = self.assets(Path(directory))
            self.assertEqual(stt_files(str(model)), model)
            (model/'tokenizer.json').unlink()
            with self.assertRaisesRegex(ValueError, 'tokenizer.json'):
                stt_files(str(model))

    def test_only_known_missing_legacy_path_is_repaired_without_changing_piper(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model,piper = self.assets(root)
            prefs = Preferences(root/'runtime')
            prefs.set(sttModel=str(root/'faster-whisper-base'),ttsModel=str(piper),speechRate=1.1,volume=.4)
            before = dict(prefs.values)
            voice = VoiceConversation(prefs,audio=FakeAudio(),stt=FakeJob(),tts=FakeJob(),project_models=root/'.models')
            try:
                with patch('yaver_linux.audio.conversation.importlib.util.find_spec',return_value=object()):
                    voice.checkModels()
                self.assertEqual(voice.sttModel, str(model))
                self.assertTrue(voice.canRecord)
                self.assertTrue(voice.canPreview)
                self.assertEqual({k:v for k,v in before.items() if k!='sttModel'},
                                 {k:v for k,v in prefs.values.items() if k!='sttModel'})
                self.assertEqual(Preferences(root/'runtime').values['sttModel'],str(model))
            finally:
                voice.close()
            prefs.set(sttModel=str(root/'custom-missing-base'))
            voice = VoiceConversation(prefs,audio=FakeAudio(),stt=FakeJob(),tts=FakeJob(),project_models=root/'.models')
            try:
                self.assertEqual(voice.sttModel,str(root/'custom-missing-base'))
            finally:
                voice.close()

    def test_saved_file_url_is_normalized_and_survives_reopen(self):
        with tempfile.TemporaryDirectory(prefix='voice paths ') as directory:
            root = Path(directory)
            model,piper = self.assets(root)
            prefs = Preferences(root/'runtime')
            prefs.set(sttModel=str(model),ttsModel=str(piper))
            voice = VoiceConversation(prefs,audio=FakeAudio(),stt=FakeJob(),tts=FakeJob(),project_models=root/'.models')
            try:
                voice.configure(QUrl.fromLocalFile(str(model)).toString(),str(piper),.95,.8,True)
                self.assertEqual(Preferences(root/'runtime').values['sttModel'],str(model))
                self.assertEqual(voice.ttsModel,str(piper))
                voice.configure('https://models.example.org/base',str(piper),.95,.8,True)
                self.assertEqual(voice.sttModel,str(model))
                self.assertIn('bu cihazdaki',voice.setupStatus)
            finally:
                voice.close()
