"""Waiting for a D-Bus answer without stopping the rest of the program.

Every blocking wait of PySide6 (QDBusConnection.call, QDBusInterface.call, waitForFinished) keeps Python's global lock
until the answer is there. The answer comes in on Qt's own D-Bus thread. That thread needs the same lock whenever it
drops a connection on which a living Python object is still registered: both then wait for ever, and the call's own
timeout never fires because it runs on the D-Bus thread too (hang of 2026-12-27).

The cure is close_bus(): it deletes the registered objects before the connection, so Qt's thread has nobody to ask.
Without it any Qt call that takes a lock can hang, not only a wait (seen in registerObject, 2026-12-27).
call() and finish() leave the global lock free while they wait. Alone they do not prevent the hang; they keep the
window and the other threads alive during a slow answer.
"""
from __future__ import annotations

import ctypes
from typing import Any

_wait = None


def _native_wait():
    """QDBusPendingCall::waitForFinished through ctypes, which releases the global lock; False when Qt lacks it."""
    global _wait
    if _wait is None:
        try:
            _wait = ctypes.CDLL("libQt6DBus.so.6")._ZN16QDBusPendingCall15waitForFinishedEv
            _wait.argtypes, _wait.restype = [ctypes.c_void_p], None
        except (OSError, AttributeError):
            _wait = False
    return _wait


def finish(pending) -> Any:
    """Wait for an asyncCall and return its reply message."""
    import shiboken6
    wait = _native_wait()
    if wait and shiboken6.isValid(pending):
        wait(shiboken6.getCppPointer(pending)[0])
    else:
        pending.waitForFinished()
    return pending.reply()


def call(bus, message, timeout: int = 25000) -> Any:
    """bus.call(message, timeout=timeout) that lets other Python threads run meanwhile."""
    from PySide6.QtDBus import QDBusConnection
    if not isinstance(bus, QDBusConnection):
        try:
            return bus.call(message, timeout=timeout)  # a stand-in for the bus
        except TypeError:
            return bus.call(message, timeout)
    return finish(bus.asyncCall(message, timeout))


class Remote:
    """The part of QDBusInterface that Yaver uses, without its blocking look at the object when it is made."""

    def __init__(self, bus, service: str, path: str, interface: str, timeout: int = 25000):
        self._bus, self._at, self._timeout = bus, (service, path, interface), timeout

    def call(self, method: str, *args) -> Any:
        from PySide6.QtDBus import QDBusMessage
        message = QDBusMessage.createMethodCall(*self._at, method)
        if args:
            message.setArguments(list(args))
        return call(self._bus, message, self._timeout)


def service_owner(bus, service: str, timeout: int = 2000) -> str:
    """Unique bus name behind a service, "" when nobody owns it."""
    from PySide6.QtDBus import QDBusConnection, QDBusMessage
    if not isinstance(bus, QDBusConnection) and hasattr(bus, "interface"):
        return str(bus.interface().serviceOwner(service).value() or "")
    reply = Remote(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", timeout).call("GetNameOwner", service)
    return str(reply.arguments()[0]) if reply.type() == QDBusMessage.MessageType.ReplyMessage and reply.arguments() else ""


def delete_receiver(receiver) -> None:
    """Delete an object registered on a bus, in its own thread, so that Qt's D-Bus thread never has to ask Python about it."""
    import shiboken6
    if receiver is not None and shiboken6.isValid(receiver):
        shiboken6.delete(receiver)


def close_bus(name: str, *receivers) -> None:
    """Drop a private connection; the objects registered on it go first."""
    from PySide6.QtDBus import QDBusConnection
    for receiver in receivers:
        delete_receiver(receiver)
    QDBusConnection.disconnectFromBus(name)
