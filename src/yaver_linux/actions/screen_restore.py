"""Opaque portal capability storage, never screen contents or monitor names."""
import json,os,stat,uuid
from pathlib import Path
from .. import dbus_wait

# One process per profile may use the single-use KDE restore tokens. A second Controller on the
# same profile (diagnostics, fixtures) must not take them: a token sent once is gone for everyone.
_LEASES: dict[str, int] = {}
_PORTAL_SERVICE = 'org.freedesktop.portal.Desktop'
_APP_ID = 'yaver-linux'
_registered_owner = ''


def register_portal_app(parent=None):
    """Register the same Qt D-Bus peer that will present the restore token."""
    from PySide6.QtDBus import QDBusConnection, QDBusMessage, QDBusServiceWatcher
    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        return
    def register(*_):
        global _registered_owner
        if portal_app_registered(bus):
            return
        message = QDBusMessage.createMethodCall(
            _PORTAL_SERVICE, '/org/freedesktop/portal/desktop',
            'org.freedesktop.host.portal.Registry', 'Register')
        message.setArguments([_APP_ID, {}])
        reply = dbus_wait.call(bus, message, 2000)
        _registered_owner = _portal_owner(bus) if _identity_accepted(reply) else ''

    if parent is not None:
        watcher = QDBusServiceWatcher(_PORTAL_SERVICE, bus, QDBusServiceWatcher.WatchForRegistration, parent)
        watcher.serviceRegistered.connect(register)
    register()


def _portal_owner(bus):
    interface = bus.interface()
    if interface is None:
        return ''
    reply = interface.serviceOwner(_PORTAL_SERVICE)
    return reply.value() if reply.isValid() else ''


def portal_backend_owner(bus) -> str | None:
    """Unique bus name of the running KDE portal backend, '' when it is not running, None when the bus cannot say."""
    interface = bus.interface() if bus is not None else None
    if interface is None:
        return None
    reply = interface.serviceOwner('org.freedesktop.impl.portal.desktop.kde')
    if reply.isValid():
        return reply.value()
    return '' if reply.error().name() == 'org.freedesktop.DBus.Error.NameHasNoOwner' else None


def closed_by_owner(bus, backend_at_start: str) -> bool:
    """Whether a Closed signal is a revocation. A crashed, restarted or logged-out backend closes the session too;
    discarding the handle then would ask the owner again for a permission they never withdrew."""
    return not backend_at_start or portal_backend_owner(bus) in (None, backend_at_start)


def _identity_accepted(reply) -> bool:
    """True when this connection carries our application ID, whoever registered it.

    Qt registers the same connection itself, under desktopFileName, as soon as its event loop runs. The portal then
    refuses our own call; treating that as "no identity" hid a valid restore handle and asked the owner again.
    KDE still decides: it only restores a handle that belongs to the connection's real application ID.
    """
    from PySide6.QtDBus import QDBusMessage
    from PySide6.QtGui import QGuiApplication
    if reply.type() == QDBusMessage.MessageType.ReplyMessage:
        return True
    return 'already associated' in reply.errorMessage() and QGuiApplication.desktopFileName() == _APP_ID


def ensure_portal_app_registered(bus=None) -> bool:
    """Retry host.portal.Registry.Register('yaver-linux', {}) on demand if portal restarted."""
    global _registered_owner
    try:
        from PySide6.QtDBus import QDBusConnection, QDBusMessage
    except Exception:
        return False
    bus = bus or QDBusConnection.sessionBus()
    if bus is None or not bus.isConnected():
        return False
    if portal_app_registered(bus):
        return True
    try:
        message = QDBusMessage.createMethodCall(
            _PORTAL_SERVICE, '/org/freedesktop/portal/desktop',
            'org.freedesktop.host.portal.Registry', 'Register')
        message.setArguments([_APP_ID, {}])
        reply = dbus_wait.call(bus, message, 2000)
        _registered_owner = _portal_owner(bus) if _identity_accepted(reply) else ''
        return bool(_registered_owner)
    except Exception:
        return False


def portal_app_registered(bus):
    return bool(_registered_owner and _registered_owner == _portal_owner(bus))


class ScreenRestoreStore:
    def __init__(self, directory, *, remote_desktop=False, input_only=False):
        self.directory = Path(directory)
        name = 'input-only.json' if input_only else 'remote-desktop.json' if remote_desktop else 'screencast.json'
        self.path = self.directory / name

    def remote_desktop(self, *, input_only=False):
        return ScreenRestoreStore(self.directory, remote_desktop=True, input_only=input_only)

    def forget(self):
        """Discard only this profile's local handle. KDE retains authority over its own store."""
        if not self.acquire_lease():
            return False
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            return False
        return True
    def acquire_lease(self):
        """Hold the profile's portal-token lease for this process lifetime; False if another process holds it."""
        import fcntl
        key=str(self.directory.resolve()) if self.directory.exists() else str(self.directory.absolute())
        if key in _LEASES:return True
        try:
            if not self._private_directory():return False
            fd=os.open(self.directory/'owner.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
        except OSError:return False
        try:
            info = os.fstat(fd)
            if not self._private_file(info):
                os.close(fd)
                return False
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            os.close(fd);return False
        _LEASES[str(self.directory.resolve())]=fd
        return True
    def _private_directory(self):
        self.directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        info=self.directory.lstat()
        return stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid() and not stat.S_IMODE(info.st_mode)&0o077
    @staticmethod
    def _private_file(info):
        return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_nlink == 1 and not stat.S_IMODE(info.st_mode) & 0o077)
    @staticmethod
    def valid(token):return isinstance(token,str) and 0<len(token)<=4096 and all(ord(c)>=32 for c in token)
    def peek(self):
        """Read a valid saved restore token WITHOUT deleting it from disk."""
        if not self.acquire_lease():
            return ''
        try:
            if not self._private_directory():
                return ''
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not self._private_file(info) or info.st_size > 32768:
                    return ''
                value = json.loads(stream.read(32769))
            token = value.get('token') if isinstance(value, dict) and value.get('version') == 1 else None
            return token if self.valid(token) else ''
        except (OSError, ValueError):
            return ''

    def has_valid_token(self) -> bool:
        return bool(self.peek())

    def take(self):
        """Consume once, even if the portal later refuses or cancels restoration."""
        if not self.acquire_lease():return ''
        try:
            if not self._private_directory():return ''
            fd=os.open(self.path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
            with os.fdopen(fd,'rb') as stream:
                info=os.fstat(stream.fileno())
                if not self._private_file(info) or info.st_size>32768:return ''
                value=json.loads(stream.read(32769))
            self.path.unlink()
            token=value.get('token') if isinstance(value,dict) and value.get('version')==1 else None
            return token if self.valid(token) else ''
        except (OSError,ValueError):return ''
    def save(self,token):
        if not self.valid(token) or not self.acquire_lease():return False
        temporary=None
        try:
            if not self._private_directory():return False
            temporary=self.directory/('restore-'+uuid.uuid4().hex+'.tmp')
            fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            with os.fdopen(fd,'w') as stream:
                json.dump({'version':1,'token':token},stream)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(self.path);return True
        except OSError:return False
        finally:
            if temporary:
                try:temporary.unlink(missing_ok=True)
                except OSError:pass


def source_options(version,token=''):
    options={'types':1,'multiple':False}
    if version>=4:
        options['persist_mode']=2
        if ScreenRestoreStore.valid(token):options['restore_token']=token
    return options


def remote_device_options(version, store=None, *, input_only=False, consume: bool = True):
    options = {'types': 3}
    if version >= 2:
        options['persist_mode'] = 2
        if store:
            rec = store.remote_desktop(input_only=input_only)
            token = rec.take() if consume else rec.peek()
            if token:
                options['restore_token'] = token
    return options
