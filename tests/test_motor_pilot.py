import threading
import types
import unittest
from unittest import mock

from yaver_linux.security import Mode
from yaver_linux.motor.engine import Result
from yaver_linux.motor.pilot import handover, pilot_for, wants


def turn(**more):
    values = dict(mode=Mode.ROOT, allow_screen_tools=True, scope="chat", image_urls=(), recovery_context="", earlier=(), own_picture=False,
                  raw_user_query="Açık forum sayfasında Donanım bölümünü aç", user_text="")
    return types.SimpleNamespace(**{**values, **more})


def runtime(engine="v2", active=True):
    session = types.SimpleNamespace(active=active, control_active=active)
    agent = types.SimpleNamespace(control_engine=lambda: engine, desktop_backend=types.SimpleNamespace(portal_session=session))
    return types.SimpleNamespace(_agent=agent)


class RouteTest(unittest.TestCase):
    def test_only_work_on_the_screen(self):
        for text in ("Brave'deki sayfada ilk konuyu aç", "Öndeki pencerede formu doldur ama gönderme", "YouTube'da son videoyu oynat"):
            self.assertTrue(wants(text), text)
        for text in ("Merhaba", "Bugün hava nasıl?", "Yarın saat 9'da toplantım var", ""):
            self.assertFalse(wants(text), text)

    def test_it_needs_the_setting_the_mode_and_the_permission(self):
        self.assertIsNotNone(pilot_for(runtime(), turn(), 1))
        self.assertIsNone(pilot_for(runtime("v1"), turn(), 1))
        self.assertIsNone(pilot_for(runtime(active=False), turn(), 1))
        for more in ({"mode": Mode.ADVICE}, {"allow_screen_tools": False}, {"scope": "attachment"}, {"image_urls": ("data:x",)}):
            self.assertIsNone(pilot_for(runtime(), turn(**more), 1), more)

    def test_a_later_turn_of_a_chat_and_yavers_own_picture_are_no_obstacle(self):
        for more in ({"recovery_context": "[önceki turlar]"}, {"image_urls": ("data:x",), "own_picture": True}):
            self.assertIsNotNone(pilot_for(runtime(), turn(**more), 1), more)

    def test_what_was_done_is_handed_over(self):
        self.assertEqual(handover(Result("pass", "")), "")
        text = handover(Result("failed", "düğme yok", steps=["click 4 -> ekran değişti"]))
        self.assertIn("click 4", text)
        self.assertIn("düğme yok", text)


class TurnTest(unittest.TestCase):
    def fly(self, result, cancelled=False):
        from yaver_linux.providers.openai_api import OpenAIProvider
        me = mock.Mock()
        cancel = threading.Event()
        if cancelled:
            cancel.set()
        pilot = mock.Mock(side_effect=result) if isinstance(result, Exception) else mock.Mock(return_value=result)
        messages = [{"role": "user", "content": "istek"}]
        return OpenAIProvider._fly(me, pilot, 7, "m", messages, cancel), me, messages

    def test_an_answer_ends_the_turn(self):
        ended, me, _ = self.fly(Result("done", "Tamam."))
        self.assertTrue(ended)
        me._chunkReceived.emit.assert_called_once_with(7, "Tamam.")
        me._turnFinished.emit.assert_called_once_with(7, "completed")

    def test_the_first_engine_goes_on_with_the_steps(self):
        ended, me, messages = self.fly(Result("failed", "yok", steps=["click 1 -> ekran değişti"]))
        self.assertFalse(ended)
        self.assertIn("click 1", messages[0]["content"])
        me._turnFinished.emit.assert_not_called()

    def test_a_fault_leaves_the_turn_to_the_first_engine(self):
        with self.assertLogs("yaver_linux.providers.openai_api", "WARNING"):
            self.assertFalse(self.fly(RuntimeError("x"))[0])

    def test_a_cancelled_turn_says_nothing(self):
        ended, me, _ = self.fly(Result("stopped", "durdu"), cancelled=True)
        self.assertTrue(ended)
        me._chunkReceived.emit.assert_not_called()
        me._turnFinished.emit.assert_called_once_with(7, "interrupted")


if __name__ == "__main__":
    unittest.main()
