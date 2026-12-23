"""What the first message needs is loaded beforehand, off the UI thread, and never decides anything."""
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from yaver_linux import first_message
from yaver_linux.controller import Controller


class FirstMessageTest(unittest.TestCase):
    def test_every_named_module_exists_and_is_loaded(self):
        code = ("import sys; from yaver_linux import first_message as f; f.prepare(lambda: False, 0); "
                "print([m for m in f.MODULES if 'yaver_linux.' + m not in sys.modules])")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.stdout.strip(), done.stderr.strip()), ("[]", ""))

    def test_a_closing_app_stops_it(self):
        with patch.object(first_message, "import_module") as load:
            first_message.prepare(lambda: True)
            load.assert_not_called()

    def test_a_failure_stays_quiet(self):
        with patch.object(first_message, "import_module", side_effect=ImportError("yok")), self.assertLogs(first_message.__name__, "WARNING"):
            first_message.prepare(lambda: False)

    def test_it_runs_off_the_ui_thread_and_not_after_closing(self):
        ran = threading.Event()
        names = []
        with patch.object(first_message, "prepare", lambda closed: (names.append(threading.current_thread().name), ran.set())):
            Controller._prepare_first_message(SimpleNamespace(_closed=True))
            self.assertEqual(names, [])
            Controller._prepare_first_message(SimpleNamespace(_closed=False))
            self.assertTrue(ran.wait(5))
        self.assertEqual(names, ["yaver-first-message"])


if __name__ == "__main__":
    unittest.main()
