"""A button that calls a function Qt does not know fails silently for the user ("Yenile" on the tasks page did)."""
import re
import unittest
from pathlib import Path

from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.automation_bridge import AutomationBridge
from yaver_linux.controller import Controller
from yaver_linux.learning.qt_bridge import LearningCenterBridge

UI = Path(__file__).resolve().parent.parent / "src/yaver_linux/ui"


def known(cls):
    meta = cls.staticMetaObject
    names = {bytes(meta.method(i).name()).decode() for i in range(meta.methodCount())}
    return names | {meta.property(i).name() for i in range(meta.propertyCount())}


class QmlCallsExistTest(unittest.TestCase):
    def test_every_function_the_interface_calls_is_known_to_qt(self):
        source = "\n".join(p.read_text(encoding="utf-8") for p in sorted(UI.glob("*.qml")))
        for prefix, cls in (("backend.automation", AutomationBridge), ("backend.voice", VoiceConversation),
                            ("backend", Controller), ("lrn", LearningCenterBridge)):
            called = set(re.findall(rf"(?<![\w.]){re.escape(prefix)}\.(\w+)\(", source))
            with self.subTest(prefix=prefix):
                self.assertTrue(called)
                self.assertEqual(sorted(called - known(cls)), [])


if __name__ == "__main__":
    unittest.main()
