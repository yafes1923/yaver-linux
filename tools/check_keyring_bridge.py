"""Verify the compiled D-Bus filter on a private bus; never use the user's keyring."""
import os
from pathlib import Path
import subprocess
import tempfile
import time
from PySide6.QtCore import QCoreApplication
from PySide6.QtDBus import QDBusConnection, QDBusMessage, QDBus


def main():
    app = QCoreApplication([])
    project = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='jarvis-private-bus-') as directory:
        bus = subprocess.Popen(['dbus-daemon','--session','--nofork','--print-address=1',
                                '--address=unix:path=' + directory + '/upstream'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        proxy = None
        try:
            address = bus.stdout.readline().strip()
            if not address:
                raise RuntimeError('Private test bus could not start')
            upstream = QDBusConnection.connectToBus(address, 'jarvis-test-upstream')
            assert upstream.isConnected()
            assert upstream.registerService('org.freedesktop.secrets')
            assert upstream.registerService('org.jarvis.BlockedFixture')
            target = Path(directory) / 'filtered'
            proxy = subprocess.Popen([str(project/'.tools/bin/xdg-dbus-proxy'),address,str(target),'--filter','--talk=org.freedesktop.secrets'],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            deadline=time.monotonic()+3
            while not target.exists() and time.monotonic()<deadline:
                time.sleep(.02)
            downstream=QDBusConnection.connectToBus('unix:path='+str(target),'jarvis-test-downstream')
            assert downstream.isConnected()
            def owner(name):
                message=QDBusMessage.createMethodCall('org.freedesktop.DBus','/org/freedesktop/DBus','org.freedesktop.DBus','GetNameOwner')
                message.setArguments([name])
                return downstream.call(message,QDBus.CallMode.Block,2000)
            allowed=owner('org.freedesktop.secrets')
            blocked=owner('org.jarvis.BlockedFixture')
            assert allowed.type() == QDBusMessage.MessageType.ReplyMessage
            assert blocked.type() == QDBusMessage.MessageType.ErrorMessage
            print('PASS: Secret Service visible; unrelated service denied on private fixture bus')
            QDBusConnection.disconnectFromBus('jarvis-test-downstream')
            QDBusConnection.disconnectFromBus('jarvis-test-upstream')
        finally:
            for process in (proxy,bus):
                if process:
                    process.terminate()
                    try: process.wait(timeout=3)
                    except subprocess.TimeoutExpired: process.kill(); process.wait()


if __name__ == '__main__': main()
