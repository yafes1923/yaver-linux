"""KDE izin anahtarı: sahibin geri alması anahtarı siler, portal arka ucunun kaybolması silmez."""
import shutil
import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock

from yaver_linux.actions import screen_restore
from yaver_linux.actions.screen_share import ScreenCastTransport
from yaver_linux.agent.portal_input import WaylandPortalInputController


class _Record:
    def __init__(self):
        self.forgotten = 0

    def forget(self):
        self.forgotten += 1
        return True

    def remote_desktop(self, **_):
        return self


def _transport(started_with, record):
    stopped, told = [], []
    return SimpleNamespace(owner_closed_callback=lambda: told.append(1), told=told, bus=object(), _backend_owner=started_with, _active_restore_record=record,
                           lock_callback=lambda: stopped.append(1), stopped=stopped)


class TokenSurvivesBackendLossTests(unittest.TestCase):
    def _close(self, started_with, now):
        record = _Record()
        fake = _transport(started_with, record)
        with mock.patch.object(screen_restore, "portal_backend_owner", return_value=now), \
                mock.patch("yaver_linux.actions.portal.QtPortalTransport.closed", lambda self: self.lock_callback()), \
                mock.patch("yaver_linux.actions.screen_share.super", lambda *a: SimpleNamespace(
                    closed=fake.lock_callback), create=True):
            ScreenCastTransport.closed(fake)
        self.assertEqual(fake.stopped, [1])  # oturum her durumda biter
        self.assertEqual(len(fake.told), record.forgotten)  # sahibin kapatması görev boyunca da bağlar
        return record.forgotten

    def test_owner_revocation_forgets(self):
        self.assertEqual(self._close(":1.50", ":1.50"), 1)

    def test_the_owner_s_end_binds_also_where_nothing_was_to_be_remembered(self):
        for now, told in ((":1.50", [1]), ("", [])):
            fake = _transport(":1.50", None)
            with mock.patch.object(screen_restore, "portal_backend_owner", return_value=now), \
                    mock.patch("yaver_linux.actions.screen_share.super", lambda *a: SimpleNamespace(closed=fake.lock_callback), create=True):
                ScreenCastTransport.closed(fake)
            self.assertEqual((fake.told, fake.stopped), (told, [1]))

    def test_backend_gone_or_restarted_keeps(self):
        self.assertEqual(self._close(":1.50", ""), 0)
        self.assertEqual(self._close(":1.50", ":1.99"), 0)

    def test_unknown_backend_stays_conservative(self):
        self.assertEqual(self._close("", ""), 1)

    def test_input_only_session_follows_the_same_rule(self):
        for now, expected in ((":1.50", 1), ("", 0)):
            record = _Record()
            fake = SimpleNamespace(_active=True, _pending=False, _shared_session=False, restore_store=record, _bus=object(),
                                   _backend_owner=":1.50", stop=lambda: None, _status="",
                                   revoked=mock.Mock(), changed=mock.Mock())
            with mock.patch.object(screen_restore, "portal_backend_owner", return_value=now):
                WaylandPortalInputController.on_session_closed(fake)
            self.assertEqual(record.forgotten, expected)
            fake.revoked.emit.assert_called_once()


    def test_failed_lookup_counts_as_a_revocation(self):
        self.assertEqual(self._close(":1.50", None), 1)

    def test_a_stopped_session_does_not_lend_its_backend_to_the_next_one(self):
        from PySide6.QtCore import QCoreApplication
        app = QCoreApplication.instance() or QCoreApplication([])
        controller = WaylandPortalInputController()
        self.addCleanup(controller.close)
        controller._backend_owner = ":1.50"
        controller.stop()
        self.assertEqual(controller._backend_owner, "")
        del app


@unittest.skipUnless(shutil.which("dbus-daemon"), "dbus-daemon yok")
class PrivateBusTests(unittest.TestCase):
    """Real D-Bus daemon of its own; the desktop session bus and the running portal are not touched."""

    NAME = "org.freedesktop.impl.portal.desktop.kde"

    def setUp(self):
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtDBus import QDBusConnection
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self.daemon = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address"],
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(self.daemon.stdout.close)
        self.addCleanup(self.daemon.wait, 5)
        self.addCleanup(self.daemon.terminate)
        address = self.daemon.stdout.readline().strip()
        self.QDBusConnection = QDBusConnection
        self.client = self._connect(address, "istemci")
        self.address = address

    def _connect(self, address, name):
        name = f"yaver-test-{id(self)}-{name}"
        bus = self.QDBusConnection.connectToBus(address, name)
        self.assertTrue(bus.isConnected())
        self.addCleanup(self.QDBusConnection.disconnectFromBus, name)
        return bus

    def test_revocation_crash_and_restart_are_told_apart(self):
        first = self._connect(self.address, "arka-uc-1")
        self.assertTrue(first.registerService(self.NAME))
        started = screen_restore.portal_backend_owner(self.client)
        self.assertTrue(started.startswith(":"))
        self.assertTrue(screen_restore.closed_by_owner(self.client, started), "backend alive: the owner closed it")
        first.unregisterService(self.NAME)
        self.assertEqual(screen_restore.portal_backend_owner(self.client), "")
        self.assertFalse(screen_restore.closed_by_owner(self.client, started), "backend gone")
        second = self._connect(self.address, "arka-uc-2")
        self.assertTrue(second.registerService(self.NAME))
        self.assertFalse(screen_restore.closed_by_owner(self.client, started), "backend restarted")

    def test_a_restarted_backend_ends_the_session_and_takes_it_up_once(self):
        from PySide6.QtTest import QTest
        from yaver_linux.actions.screen_share import ScreenShareSession
        from yaver_linux.security import Mode
        first = self._connect(self.address, "arka-uc-1")
        self.assertTrue(first.registerService(self.NAME))
        session = ScreenShareSession()
        self.addCleanup(session.close)
        transport = ScreenCastTransport(session)
        transport._backend_watcher.setConnection(self.client)
        transport._backend_owner, transport.lost_callback = screen_restore.portal_backend_owner(self.client), session._backend_lost
        asked = []
        session.has_saved_restore_token = lambda _mode: True
        session.request = lambda mode, gesture, monitor_name="": asked.append((mode, monitor_name))
        session._requested_mode, session._selected_monitor = Mode.ROOT, "HDMI-A-1"
        for expected in (1, 1):  # a backend that keeps crashing is not asked again and again
            session.active, session.locked = True, False
            transport._backend_owner = screen_restore.portal_backend_owner(self.client)
            first.unregisterService(self.NAME)
            QTest.qWait(1000)
            self.assertFalse(session.active)
            self.assertEqual(asked, [(Mode.ROOT, "HDMI-A-1")] * expected)
            first.registerService(self.NAME)
            QTest.qWait(50)

    def test_without_a_saved_permission_nothing_is_asked(self):
        from PySide6.QtTest import QTest
        from yaver_linux.actions.screen_share import ScreenShareSession
        for change in ({"control_revoked": True}, {"has_saved_restore_token": lambda _mode: False}, {"locked": True}):
            session, asked = ScreenShareSession(), []
            self.addCleanup(session.close)
            session.has_saved_restore_token = lambda _mode: True
            session.request = lambda *_a, **_k: asked.append(1)
            session.active, session.locked = True, False
            for name, value in change.items():
                setattr(session, name, value)
            session._backend_lost()
            QTest.qWait(900)
            self.assertEqual((session.active, asked), (False, []), change)

    def test_unusable_bus_is_not_mistaken_for_a_crash(self):
        backend = self._connect(self.address, "arka-uc")
        backend.registerService(self.NAME)
        started = screen_restore.portal_backend_owner(self.client)
        self.daemon.terminate()
        self.daemon.wait(5)
        self.assertTrue(screen_restore.closed_by_owner(self.client, started))


if __name__ == "__main__":
    unittest.main()
