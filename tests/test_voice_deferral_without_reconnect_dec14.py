"""2026-12-14 sanal PipeWire uçtan uca ses testi: sağlayıcının Google oturumu açılışta kimlik doğrulama hatasıyla
kapanmışken "Yaver uyan, saat kaç?" sesli komutu görünmez `_deferred_voice_command` olarak bekletildi.
`_retry_auto_reconnect()` hiçbir bağlantı başlatmadığı için komut asla gönderilmedi ya da düşürülmedi: küre
sonsuza dek "düşünüyor" kaldı, kullanıcı ne sesli ne yazılı geri bildirim aldı. Ertelenen sesli komut ancak gerçekten
başlayan bir bağlantıyı bekleyebilir; aksi halde bağlantı gerektiği sesli olarak söylenir."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class VoiceDeferralWithoutReconnectTests(unittest.TestCase):
    def test_voice_command_is_answered_when_no_reconnect_starts(self):
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtGui import QGuiApplication
        from yaver_linux.controller import Controller

        _app = QCoreApplication.instance() or QGuiApplication([])
        with tempfile.TemporaryDirectory(prefix="yaver-voice-defer-") as td:
            ctrl = Controller(Path(td) / "rt", auto_connect=True, memory_directory=Path(td) / "mem")
            try:
                with patch("yaver_linux.controller.check_agy_availability", return_value=(True, "/usr/bin/agy")), \
                     patch.object(ctrl.acp_provider, "connect_service"):
                    ctrl.setChatProvider("antigravity_acp")
                    for _ in range(5):
                        QCoreApplication.processEvents()
                # Startup sign-in failed before any voice command arrived.
                ctrl.provider.failure_category = "auth"
                ctrl._provider_error("Google oturumu doğrulanamadı.")
                self.assertFalse(ctrl._authenticated)
                with patch.object(ctrl, "_retry_auto_reconnect"), \
                     patch.object(ctrl._voice, "reply") as reply:
                    ctrl._from_voice = True
                    try:
                        ctrl.sendMessage("Bana kış akşamı için kısa bir dörtlük yazar mısın?")
                    finally:
                        ctrl._from_voice = False
                self.assertIsNone(ctrl._deferred_voice_command)
                reply.assert_called_once()
                self.assertIn("bağlan", reply.call_args.args[0].lower())
                self.assertTrue(reply.call_args.kwargs.get("speak_failure"))
            finally:
                ctrl.close()


    def test_server_stage_after_failed_sign_in_is_not_a_connection_in_progress(self):
        """Live run: ACP keeps its server process ('server' stage) after the Google sign-in failed."""
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtGui import QGuiApplication
        from yaver_linux.controller import Controller

        _app = QCoreApplication.instance() or QGuiApplication([])
        with tempfile.TemporaryDirectory(prefix="yaver-voice-defer2-") as td:
            ctrl = Controller(Path(td) / "rt", auto_connect=True, memory_directory=Path(td) / "mem")
            try:
                with patch("yaver_linux.controller.check_agy_availability", return_value=(True, "/usr/bin/agy")), \
                     patch.object(ctrl.acp_provider, "connect_service"):
                    ctrl.setChatProvider("antigravity_acp")
                    for _ in range(5):
                        QCoreApplication.processEvents()
                ctrl.provider.failure_category = "auth"
                ctrl._provider_error("Google oturumu doğrulanamadı.")
                ctrl.acp_provider.stage = "server"
                ctrl._acp_connect_scheduled = False
                with patch.object(ctrl, "_retry_auto_reconnect"), \
                     patch.object(ctrl._voice, "reply") as reply:
                    ctrl._from_voice = True
                    try:
                        ctrl.sendMessage("Yarın için kısa bir yapılacaklar listesi önerir misin?")
                    finally:
                        ctrl._from_voice = False
                self.assertIsNone(ctrl._deferred_voice_command)
                reply.assert_called_once()
            finally:
                ctrl.acp_provider.stage = "closed"
                ctrl.close()

    def test_deferred_voice_command_has_a_bounded_wait(self):
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtGui import QGuiApplication
        from yaver_linux.controller import Controller

        _app = QCoreApplication.instance() or QGuiApplication([])
        with tempfile.TemporaryDirectory(prefix="yaver-voice-defer3-") as td:
            ctrl = Controller(Path(td) / "rt", auto_connect=True, memory_directory=Path(td) / "mem")
            try:
                ctrl._deferred_voice_command = ("soru", ctrl._conversation_id, ctrl.provider, ctrl._mode)
                with patch.object(ctrl._voice, "reply") as reply:
                    ctrl._expire_deferred_voice_command()
                self.assertIsNone(ctrl._deferred_voice_command)
                self.assertTrue(reply.call_args.kwargs.get("speak_failure"))
                self.assertTrue(ctrl._deferred_voice_timer.isSingleShot())
            finally:
                ctrl.close()


if __name__ == "__main__":
    unittest.main()
