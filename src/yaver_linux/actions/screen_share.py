"""Permission-bound Wayland ScreenCast & unified RemoteDesktop portal sessions.

Behavior:
- Root mode + explicit screen sharing: initiates ONE unified KDE RemoteDesktop + ScreenCast
  portal session (single KDE consent dialog when supported) granting both observation and
  ordinary physical mouse/keyboard desktop control, with graceful fallback to observation-only
  ScreenCast if the compositor does not support unified RemoteDesktop.
- Advice mode + explicit screen sharing: observation-only ScreenCast session (never requests
  input devices).
- Single-monitor auto-selection via ScreenCast `types=1, multiple=False` + `persist_mode=2`
  restore token where supported by KDE; multi-monitor detection prompts the user to pick.
- No artificial 2-minute expiration: session stays active while explicitly shared until
  stopped, revoked, locked, mode-switched (input disabled immediately on Root -> Advice),
  or closed. Switching Advice -> Root NEVER silently escalates an observation-only session.
"""
import base64
from contextlib import contextmanager
import logging
import os
import re
import subprocess
import threading
import time
import uuid
from PySide6.QtCore import QThread, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtQuick import QQuickImageProvider

from .portal import LivePipeWireStream, PipeWireFrameReader, PortalSession, QtPortalTransport, prepare_vision_image, prepare_vision_png, unpack_dbus
from ..security import Mode, PolicyError

logger = logging.getLogger(__name__)


def detect_connected_monitors() -> list[dict]:
    """Discover connected monitors using Qt Wayland screens (enriched with kscreen-doctor when available)."""
    monitors: list[dict] = []
    app = QGuiApplication.instance()
    if isinstance(app, QGuiApplication):
        primary = app.primaryScreen()
        for idx, scr in enumerate(app.screens()):
            geo = scr.geometry()
            monitors.append({
                "index": idx + 1,
                "name": str(scr.name() or f"Ekran-{idx + 1}"),
                "width": int(geo.width()),
                "height": int(geo.height()),
                "refresh_hz": round(float(scr.refreshRate() or 0.0), 1),
                "primary": bool(primary is not None and scr == primary),
            })
    if monitors:
        return monitors
    # Fallback read-only probe via kscreen-doctor -o
    try:
        proc = subprocess.run(
            ["/usr/bin/kscreen-doctor", "-o"],
            capture_output=True, text=True, timeout=3, check=False,
        )
        if proc.returncode == 0:
            clean = re.sub(r"\x1b\[[0-9;]*m", "", proc.stdout)
            cur = None
            for line in clean.splitlines():
                m = re.match(r"^\s*Output:\s+\d+\s+(\S+)", line)
                if m:
                    if cur and cur.get("enabled") and cur.get("connected"):
                        monitors.append(cur)
                    cur = {"index": len(monitors) + 1, "name": m[1], "width": 0, "height": 0, "refresh_hz": 0.0, "primary": False, "enabled": False, "connected": False}
                    continue
                if cur is None:
                    continue
                s = line.strip()
                if s == "enabled":
                    cur["enabled"] = True
                elif s == "connected":
                    cur["connected"] = True
                elif s == "priority 1":
                    cur["primary"] = True
                elif s.startswith("Geometry:"):
                    gm = re.search(r"(\d+)x(\d+)", s)
                    if gm:
                        cur["width"] = int(gm[1])
                        cur["height"] = int(gm[2])
            if cur and cur.get("enabled") and cur.get("connected"):
                monitors.append(cur)
            for item in monitors:
                item.pop("enabled", None)
                item.pop("connected", None)
    except Exception:
        pass
    return monitors


def screen_session_available():
    """Same-user Wayland session; portal independently verifies screen lock."""
    import stat
    from pathlib import Path
    app = QGuiApplication.instance()
    if os.geteuid() == 0 or not isinstance(app, QGuiApplication) or app.platformName() != 'wayland':
        return False
    directory = Path(os.environ.get('XDG_RUNTIME_DIR', '/nonexistent'))
    display = os.environ.get('WAYLAND_DISPLAY', '')
    try:
        info = directory.stat()
        return (
            info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o700
            and bool(re.fullmatch(r'[\w-]+', display))
            and (directory / display).is_socket()
        )
    except OSError:
        return False


class FramePreviewProvider(QQuickImageProvider):
    """An opaque QML URL prevents image bytes from appearing in Qt errors."""
    def __init__(self):
        super().__init__(QQuickImageProvider.ImageType.Image)
        self.lock = threading.RLock()
        self.token = ''
        self.image = QImage()

    def set_frame(self, token, data_url):
        image = QImage()
        fmt = 'JPG' if isinstance(data_url, str) and data_url.startswith('data:image/jpeg;base64,') else 'PNG'
        image.loadFromData(base64.b64decode(data_url.split(',', 1)[1]), fmt)
        if image.isNull():
            raise PolicyError('Önizleme görüntüsü çözümlenemedi.')
        with self.lock:
            self.token = token
            self.image = image

    def clear(self):
        with self.lock:
            self.token = ''
            self.image = QImage()

    def requestImage(self, ident, size, requestedSize):
        with self.lock:
            image = self.image.copy() if ident == self.token else QImage()
        if size is not None:
            size.setWidth(image.width())
            size.setHeight(image.height())
        return image


BACKEND = 'org.freedesktop.impl.portal.desktop.kde'


class ScreenCastTransport(QtPortalTransport):
    """ScreenCast and unified RemoteDesktop transport with separate restore records."""

    def __init__(self, parent=None, restore_store=None):
        super().__init__(parent)
        from PySide6.QtDBus import QDBusServiceWatcher

        self.restore_store = restore_store
        self.portal_version = 0
        self.restore_attempted = False
        self._active_restore_record = None
        self._backend_owner = ''
        self._portal_watcher = QDBusServiceWatcher(
            self.SERVICE, self.bus, QDBusServiceWatcher.WatchForOwnerChange, self,
        )
        self._portal_watcher.serviceOwnerChanged.connect(self._portal_owner_changed)
        self.lost_callback = None
        self.owner_closed_callback = None
        self._backend_watcher = QDBusServiceWatcher(BACKEND, self.bus, QDBusServiceWatcher.WatchForOwnerChange, self)
        self._backend_watcher.serviceOwnerChanged.connect(self._backend_owner_changed)

    def _backend_owner_changed(self, _service, old_owner, new_owner):
        """KDE's part of the portal ended or crashed. The session is dead with it, but nobody sends "Closed": without this every
        look at the screen waited half a minute for frames that never came (2026-12-22)."""
        if old_owner and old_owner != new_owner and old_owner == self._backend_owner and self.lost_callback:
            self.lost_callback()

    def _portal_owner_changed(self, _service, old_owner, new_owner):
        if old_owner and old_owner != new_owner and self.lock_callback:
            self.lock_callback()

    @Slot()
    def closed(self):
        # The owner ended the session in KDE. Do not let the next task silently reopen that authorization.
        if not getattr(self, '_internal_close', False):
            from .screen_restore import closed_by_owner
            if closed_by_owner(self.bus, self._backend_owner):
                if self._active_restore_record is not None:
                    self._active_restore_record.forget()
                if self.owner_closed_callback:
                    self.owner_closed_callback()
        super().closed()

    def close(self):
        self._active_restore_record = None
        super().close()

    def begin(self, callback, locked, *, request_control: bool = False):
        if request_control:
            return self._begin_unified(callback, locked)
        return self._begin_screencast_only(callback, locked)

    def _persistence_store(self):
        from .screen_restore import ensure_portal_app_registered, portal_app_registered
        if self.restore_store is None:
            return None
        if portal_app_registered(self.bus) or ensure_portal_app_registered(self.bus):
            return self.restore_store
        return None

    def _save_restore(self, store, data, *, combined=False):
        """Keep the rotated capability even if the subsequent PipeWire connection fails."""
        if store is None:
            return False
        streams = unpack_dbus(data.get('streams', []))
        if (not isinstance(streams, (list, tuple)) or len(streams) != 1
                or not isinstance(streams[0], (list, tuple)) or len(streams[0]) != 2
                or not isinstance(streams[0][1], dict) or streams[0][1].get('source_type') not in (1, None)):
            return False
        devices = unpack_dbus(data.get('devices', 0))
        devices_int = devices if type(devices) == int else 0
        if combined and devices_int != 3:
            return False
        if not combined and devices_int != 0:
            return False
        record = store.remote_desktop() if combined else store
        if record.save(unpack_dbus(data.get('restore_token', ''))):
            from .screen_restore import portal_backend_owner
            self._active_restore_record = record
            self._backend_owner = portal_backend_owner(self.bus) or ''
            return True
        return False

    def _begin_screencast_only(self, callback, locked, *, unified_fallback: bool = False):
        from PySide6.QtDBus import QDBusMessage, QDBusObjectPath, QDBusPendingCallWatcher
        self.close()
        self.restore_attempted = False
        self.lock_callback = locked
        self.locked = True
        self.bus.connect('org.freedesktop.ScreenSaver', '/ScreenSaver', 'org.freedesktop.ScreenSaver', 'ActiveChanged', self, '1lock_changed(bool)')
        message = QDBusMessage.createMethodCall('org.freedesktop.ScreenSaver', '/ScreenSaver', 'org.freedesktop.ScreenSaver', 'GetActive')
        watcher = QDBusPendingCallWatcher(self.bus.asyncCall(message, 3000), self)
        epoch = self.epoch
        store = None

        def lock_known(*_):
            reply = watcher.reply()
            watcher.deleteLater()
            if epoch != self.epoch:
                return
            if reply.type() == QDBusMessage.MessageType.ErrorMessage or reply.arguments() != [False]:
                callback({'error': True})
                return
            self.locked = False
            self.request(self.SCREEN, 'CreateSession', [], {'session_handle_token': 'yaver_' + uuid.uuid4().hex}, created)

        def created(data):
            if data.get('error'):
                callback(data)
                return
            handle = data.get('session_handle')
            self.session = handle.path() if hasattr(handle, 'path') else str(handle or '')
            if not self.session.startswith('/org/freedesktop/portal/desktop/session/'):
                callback({'error': True})
                return
            self.bus.connect(self.SERVICE, self.session, 'org.freedesktop.portal.Session', 'Closed', self, '1closed()')
            self.call('org.freedesktop.DBus.Properties', 'Get', [self.SCREEN, 'version'], version_known)

        def version_known(values):
            from .screen_restore import source_options
            nonlocal store
            version = unpack_dbus(values[0]) if values else 0
            self.portal_version = version if type(version) == int else 0
            store = self._persistence_store() if self.portal_version >= 4 else None
            # Peek instead of unlinking pre-Start so a pre-Start error/cancellation never destroys a valid token.
            token = store.peek() if store else ''
            self.restore_attempted = bool(token)
            self.request(self.SCREEN, 'SelectSources', [QDBusObjectPath(self.session)],
                         source_options(self.portal_version if store else 0, token), sources)

        def sources(data):
            if data.get('error'):
                callback(data)
                return
            self.request(self.SCREEN, 'Start', [QDBusObjectPath(self.session), ''], {}, started)

        def started(data):
            if data.get('error'):
                # If restoration was attempted and rejected by KDE, consume the stale single-use token.
                if self.restore_attempted and store is not None:
                    store.forget()
                callback(data)
                return

            restore_available = self._save_restore(store, data)
            if not restore_available and self.restore_attempted and store is not None:
                store.forget()

            def opened(values):
                if not values or not hasattr(values[0], 'fileDescriptor'):
                    callback({'error': True})
                    return
                try:
                    self.fd = os.dup(values[0].fileDescriptor())
                except OSError:
                    callback({'error': True})
                    return
                callback({
                    'session': self.session,
                    'streams': unpack_dbus(data.get('streams', [])),
                    'fd': self.fd,
                    'locked': self.locked,
                    'restore_available': restore_available,
                    'devices': 0,
                    'unified_control': False,
                    'unified_fallback': unified_fallback,
                })

            self.call(self.SCREEN, 'OpenPipeWireRemote', [QDBusObjectPath(self.session), {}], opened)

        watcher.finished.connect(lock_known)

    def _begin_unified(self, callback, locked):
        """Request ONE unified KDE RemoteDesktop + ScreenCast portal session (single consent dialog)."""
        from PySide6.QtDBus import QDBusMessage, QDBusObjectPath, QDBusPendingCallWatcher
        self.close()
        self.restore_attempted = False
        self.lock_callback = locked
        self.locked = True
        self.bus.connect('org.freedesktop.ScreenSaver', '/ScreenSaver', 'org.freedesktop.ScreenSaver', 'ActiveChanged', self, '1lock_changed(bool)')
        message = QDBusMessage.createMethodCall('org.freedesktop.ScreenSaver', '/ScreenSaver', 'org.freedesktop.ScreenSaver', 'GetActive')
        watcher = QDBusPendingCallWatcher(self.bus.asyncCall(message, 3000), self)
        epoch = self.epoch
        store = None

        def lock_known(*_):
            reply = watcher.reply()
            watcher.deleteLater()
            if epoch != self.epoch:
                return
            if reply.type() == QDBusMessage.MessageType.ErrorMessage or reply.arguments() != [False]:
                callback({'error': True})
                return
            self.locked = False
            self.request(self.REMOTE, 'CreateSession', [], {'session_handle_token': 'yaver_u_' + uuid.uuid4().hex}, created)

        def created(data):
            if data.get('error'):
                if data.get('cancelled'):
                    callback(data)
                    return
                # Graceful fallback to observation-only ScreenCast if RemoteDesktop portal is unavailable
                self._begin_screencast_only(callback, locked, unified_fallback=True)
                return
            handle = data.get('session_handle')
            self.session = handle.path() if hasattr(handle, 'path') else str(handle or '')
            if not self.session.startswith('/org/freedesktop/portal/desktop/session/'):
                self._begin_screencast_only(callback, locked, unified_fallback=True)
                return
            self.bus.connect(self.SERVICE, self.session, 'org.freedesktop.portal.Session', 'Closed', self, '1closed()')
            self.call('org.freedesktop.DBus.Properties', 'Get', [self.REMOTE, 'version'], rd_version_known)

        def rd_version_known(values):
            from .screen_restore import remote_device_options
            nonlocal store
            rd_ver = unpack_dbus(values[0]) if values else 0
            rd_ver = rd_ver if type(rd_ver) == int else 0
            store = self._persistence_store() if rd_ver >= 2 else None
            # Peek instead of unlinking pre-Start so a pre-Start failure never destroys a valid restore token.
            dev_opts = remote_device_options(rd_ver if store else 0, store, consume=False)
            self.restore_attempted = 'restore_token' in dev_opts
            self.request(self.REMOTE, 'SelectDevices', [QDBusObjectPath(self.session)], dev_opts, devices_selected)

        def devices_selected(data):
            if data.get('error'):
                if data.get('cancelled'):
                    callback(data)
                    return
                self._begin_screencast_only(callback, locked, unified_fallback=True)
                return
            self.call('org.freedesktop.DBus.Properties', 'Get', [self.SCREEN, 'version'], sc_version_known)

        def sc_version_known(values):
            version = unpack_dbus(values[0]) if values else 0
            self.portal_version = version if type(version) == int else 0
            # types=1 (Monitor only), multiple=False -> single monitor auto-focused without window clutter
            sc_opts = {'types': 1, 'multiple': False}
            self.request(self.SCREEN, 'SelectSources', [QDBusObjectPath(self.session)], sc_opts, sources_selected)

        def sources_selected(data):
            if data.get('error'):
                callback(data)
                return
            self.request(self.REMOTE, 'Start', [QDBusObjectPath(self.session), ''], {}, started)

        def started(data):
            if data.get('error'):
                if self.restore_attempted and store is not None:
                    store.remote_desktop().forget()
                callback(data)
                return

            restore_available = self._save_restore(store, data, combined=True)
            if not restore_available and self.restore_attempted and store is not None:
                store.remote_desktop().forget()

            def opened(values):
                if not values or not hasattr(values[0], 'fileDescriptor'):
                    callback({'error': True})
                    return
                try:
                    self.fd = os.dup(values[0].fileDescriptor())
                except OSError:
                    callback({'error': True})
                    return
                devices = unpack_dbus(data.get('devices', 0))
                devices_int = devices if type(devices) == int else 0
                callback({
                    'session': self.session,
                    'streams': unpack_dbus(data.get('streams', [])),
                    'fd': self.fd,
                    'locked': self.locked,
                    'restore_available': restore_available,
                    'devices': devices_int,
                    'unified_control': bool(devices_int & 3),
                    'remote_desktop': True,
                    'bus': self.bus,
                })

            self.call(self.SCREEN, 'OpenPipeWireRemote', [QDBusObjectPath(self.session), {}], opened)

        watcher.finished.connect(lock_known)


# 4 fps made every frame request wait for the next 250 ms slot. Measured 2026-12-20 at 12 fps: still screen
# 225 -> 1 ms, changing screen 142 -> 46 ms, for ~6 % of one core while frames are read (idle: paused).
LIVE_FPS = 12


@contextmanager
def _exclusive_live_consumer(live_stream, *, timeout: float = 1.5):
    """Tek aktif PipeWire tüketicisi değişmezi: one-shot okuma süresince sürekli tüketiciyi kilitleyip serbest bırak."""
    if live_stream is None:
        yield True
        return
    exclusive = getattr(live_stream, 'exclusive_consumer', None)
    if callable(exclusive):
        with exclusive(timeout=timeout) as acquired:
            yield bool(acquired)
        return
    if getattr(live_stream, 'has_active_consumer', False):
        suspend = getattr(live_stream, 'suspend_continuous', None)
        yield bool(callable(suspend) and suspend(timeout=timeout))
        return
    yield True


class FrameJob(QThread):
    result = Signal(int, dict)

    def __init__(self, epoch, fd, stream, reader, parent, live_stream=None, paint=None):
        super().__init__(parent)
        self.paint = paint or (lambda frame: frame)
        self.epoch = epoch
        self.fd = os.dup(fd)
        self.stream = stream
        self.reader = reader
        self.live_stream = live_stream
        self.cancelled = threading.Event()

    def run(self):
        result = {}
        try:
            if self.cancelled.is_set():
                return
            frame = None
            frame_meta = {}
            if self.live_stream is not None and self.live_stream.running:
                live = self.live_stream.latest_frame(max_age_s=0.9, wait_timeout_s=0.35, cancel=self.cancelled)
                if live is not None:
                    seq, ts_mono, raw_bytes = live
                    frame = raw_bytes
                    import time as _t
                    frame_meta = {
                        'stream_mode': 'continuous_pipewire_buffer',
                        'frame_seq': seq,
                        'frame_age_ms': round(max(0.0, (_t.monotonic() - ts_mono) * 1000.0), 1),
                    }
            if frame is None:
                # Tek aktif PipeWire tüketicisi değişmezi: canlı akış açıkken eşzamanlı one-shot okuma açma.
                with _exclusive_live_consumer(self.live_stream, timeout=1.5) as can_oneshot:
                    if not can_oneshot:
                        raise PolicyError('Canlı PipeWire akışı meşgul; ikinci tüketici açılmadı.')
                    serial = self.stream[1].get('pipewire-serial')
                    frame = self.reader.read(self.fd, self.stream[0], serial=serial, cancel=self.cancelled)
                    frame_meta = {'stream_mode': 'oneshot_pipewire', 'frame_age_ms': 0.0}
            if not self.cancelled.is_set():
                # Validate frame health (detect black/blank/corrupt frames) and retry once via fresh oneshot read
                from ..agent.visual_perception import analyze_frame_health
                health = analyze_frame_health(frame)
                if not health.get('healthy', True) and frame_meta.get('stream_mode') == 'continuous_pipewire_buffer':
                    try:
                        with _exclusive_live_consumer(self.live_stream, timeout=1.5) as can_retry:
                            if can_retry:
                                serial = self.stream[1].get('pipewire-serial')
                                retry_frame = self.reader.read(self.fd, self.stream[0], serial=serial, cancel=self.cancelled)
                                retry_health = analyze_frame_health(retry_frame)
                                if retry_health.get('healthy', False):
                                    frame = retry_frame
                                    health = retry_health
                                    frame_meta = {'stream_mode': 'oneshot_recovery', 'frame_age_ms': 0.0}
                    except Exception:
                        pass
                prepared = prepare_vision_image(self.paint(frame), detail='balanced')
                result = dict(prepared, **frame_meta)
                result['frame_health'] = health
                result['_raw_frame'] = frame
        except Exception:
            result = {'error': 'Ekran karesi alınamadı. PipeWire bağlantısını ve paylaşımı kontrol et.'}
        finally:
            os.close(self.fd)
            self.fd = -1
        if not self.cancelled.is_set():
            self.result.emit(self.epoch, result)


class ScreenShareSession(PortalSession):
    captured = Signal(int, dict)
    paint_secrets = None  # paints password fields over in a picture that goes to a model; set by the agent, called in the job's thread
    controlChanged = Signal(bool, str, int, object)
    visionReadyChanged = Signal()
    _warmReady = Signal(int, bool, str)

    def __init__(self, *args, restore_store=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.restore_store = restore_store
        self.restore_available = False
        self.jobs = []
        self.status = 'Ekran paylaşımı kapalı'
        self.control_active = False
        self.control_devices = 0
        self.observation_only = True
        self.unified_session = False
        self.control_revoked = False
        self._requested_mode = Mode.ADVICE
        self._selected_monitor = ''
        self._live_stream = None
        self.frame_verified = False
        self.stream_health = 'inactive'
        self.last_frame_ts = 0.0
        self.last_frame_error = ''
        self.last_recovery_detail = ''
        self._restored_at = float('-inf')
        self._recover_lock = threading.Lock()
        self._warmReady.connect(self._on_warm_ready)

    def has_saved_restore_token(self, mode=Mode.ROOT) -> bool:
        """Non-destructively report whether this profile holds a saved KDE Portal restore token."""
        if self.restore_store is None:
            return False
        rec = self.restore_store.remote_desktop() if mode == Mode.ROOT else self.restore_store
        return bool(rec.has_valid_token())

    def request(self, mode, gesture=False, *, monitor_name: str = ''):
        if not gesture or not self.presence():
            raise PolicyError('Ekran paylaşımı yalnızca etkin yerel Wayland oturumunda açık kullanıcı isteğiyle başlatılabilir.')
        if self.restore_store is not None and not self.restore_store.acquire_lease():
            raise PolicyError('Bu profilin KDE ekran/denetim izni başka bir Yaver sürecinde kullanımda; '
                              'tek kullanımlık izin anahtarı tükenmesin diye ikinci paylaşım başlatılmadı.')
        if self.transport is None:
            self.transport = ScreenCastTransport(self, self.restore_store)
            self.transport.lost_callback = self._backend_lost
            self.transport.owner_closed_callback = self._stopped_by_owner
        monitor = str(monitor_name or '')
        same_scope = mode == self._requested_mode and (not monitor or monitor == self._selected_monitor)
        if same_scope and not self.control_revoked:
            if self.pending:
                return
            if self.active and not self.locked and (mode == Mode.ADVICE or self.control_active):
                return

        # Stop before setting the new scope. stop() clears control flags and detaches input.
        self.stop()
        self._requested_mode = mode
        self._selected_monitor = monitor
        self.control_active = False
        self.control_devices = 0
        self.control_revoked = False
        self.unified_session = (mode == Mode.ROOT)
        self.observation_only = (mode == Mode.ADVICE)

        self.pending = True
        self.generation += 1
        epoch = self.generation
        self.status = (
            'Ekran paylaşımı ve masaüstü kontrolü için KDE izni bekleniyor…'
            if mode == Mode.ROOT
            else 'Yalnız gözlem amaçlı ekran paylaşımı için KDE izni bekleniyor…'
        )
        self.changed.emit()
        try:
            # Support both custom mock transports (2-arg begin) and production ScreenCastTransport (with request_control)
            try:
                self.transport.begin(
                    lambda data: self._opened(epoch, data),
                    lambda: self.set_locked(True),
                    request_control=(mode == Mode.ROOT),
                )
            except TypeError:
                self.transport.begin(
                    lambda data: self._opened(epoch, data),
                    lambda: self.set_locked(True),
                )
        except Exception:
            self.stop()
            self.status = 'Portal taşıyıcısı başlatılamadı; izin/kontrol açılmadı.'
            self.changed.emit()
            return
        if self.pending:
            # Never auto-timeout waiting for human portal confirmation.
            self.timer.stop()
            self.status = 'Ekran paylaşımı izni bekleniyor'
            self.changed.emit()

    def _backend_lost(self):
        """End the dead session and, once, take it up again with the permission the owner saved. Without one nothing is asked here."""
        if not (self.active or self.pending):
            return
        mode, monitor, now = self._requested_mode, self._selected_monitor, time.monotonic()
        again = (self.active and not self.locked and not self.control_revoked and now - self._restored_at > 60
                 and self.has_saved_restore_token(mode))
        self.stop()
        self.status = 'KDE ekran paylaşımı hizmeti yeniden başladı' + ('; kayıtlı izinle yeniden bağlanılıyor…' if again else '.')
        self.changed.emit()
        logger.warning('KDE portal arka ucu yeniden başladı; ekran oturumu kapatıldı (yeniden bağlanma: %s).', again)
        if again:
            self._restored_at, epoch = now, self.generation
            QTimer.singleShot(800, lambda: self._take_up_again(epoch, mode, monitor))

    def _take_up_again(self, epoch, mode, monitor):
        if self.generation == epoch and not (self.active or self.pending or self.control_revoked):
            try:
                self.request(mode, True, monitor_name=monitor)
            except PolicyError as exc:
                logger.warning('Ekran oturumu yeniden açılamadı: %s', exc)

    def _stopped_by_owner(self):
        """Ended or refused in KDE's own window: as binding for this task as Yaver's stop button."""
        self.control_revoked = True

    def _opened(self, epoch, data):
        if epoch != self.generation or not self.pending:
            return
        if not isinstance(data, dict) or data.get('error'):
            self.stop()
            if isinstance(data, dict) and data.get('cancelled'):
                self._stopped_by_owner()
            self.status = 'Ekran paylaşımı izni reddedildi veya portal bağlantısı kurulamadı.'
            self.changed.emit()
            return
        streams = unpack_dbus(data.get('streams', []))
        fd = data.get('fd', -1)
        valid = (
            isinstance(streams, (list, tuple)) and len(streams) == 1
            and isinstance(streams[0], (list, tuple)) and len(streams[0]) == 2
            and type(streams[0][0]) is int and streams[0][0] > 0
            and isinstance(streams[0][1], dict) and type(fd) is int and fd >= 0
            and not data.get('locked', True)
        )
        try:
            if valid:
                os.fstat(fd)
        except OSError:
            valid = False
        if not valid:
            self.stop()
            self.status = 'Portalın ekran kaynağı doğrulanamadı; paylaşım kapalı.'
            self.changed.emit()
            return
        self.handle = data.get('session', '')
        if not self.handle.startswith('/org/freedesktop/portal/desktop/session/'):
            self.stop()
            return
        self.streams = streams
        self.fd = fd
        self.pending = False
        self.active = True
        self.locked = False
        self.frame_verified = False
        self.stream_health = 'warming'
        self.last_frame_error = ''
        self.timer.stop()
        # Start continuous local RAM-only PipeWire frame stream for instant live visual awareness
        # whenever using the real PipeWireFrameReader (never interferes with unit-test mock readers).
        if isinstance(self.frames, PipeWireFrameReader) and getattr(self.frames, 'runner', None) is None:
            try:
                self._live_stream = LivePipeWireStream(
                    self.fd,
                    self.streams[0][0],
                    serial=self.streams[0][1].get('pipewire-serial'),
                    fps=LIVE_FPS,
                    binary=self.frames.binary,
                )
            except Exception:
                self._live_stream = None
            self._start_warm_probe(epoch)
        else:
            # Mock / unit-test reader: mark frame_verified cleanly once active without spawning external PipeWire
            self.frame_verified = True
            self.stream_health = 'healthy'
            self.last_frame_ts = self.clock()
            self.visionReadyChanged.emit()

        devices = unpack_dbus(data.get('devices', 0))
        devices_int = devices if type(devices) == int else 0
        source_type = streams[0][1].get('source_type')
        self.restore_available = bool(data.get('restore_available'))
        if self.restore_store and 'restore_available' not in data:
            # Custom transports may still hand the session the original response.
            token = data.get('restore_token', '')
            if data.get('remote_desktop'):
                if self._requested_mode == Mode.ROOT and devices_int == 3 and source_type in (1, None):
                    self.restore_available = self.restore_store.remote_desktop().save(token)
            elif source_type == 1 and not devices_int:
                self.restore_available = self.restore_store.save(token)
        # Physical control is ONLY granted when explicitly requested in Root mode AND compositor granted devices!
        if self._requested_mode == Mode.ROOT and not self.control_revoked and bool(data.get('unified_control')) and (devices_int & 3):
            self.control_active = True
            self.control_devices = devices_int
            self.observation_only = False
            self.unified_session = True
            self.status = f"Ekran paylaşımı aktif · {self.source_label()} · Fiziksel kontrol açık"
            self.controlChanged.emit(True, self.handle, devices_int, data.get('bus'))
        else:
            self.control_active = False
            self.control_devices = 0
            self.observation_only = True
            self.unified_session = False
            suffix = 'Yalnız gözlem (fiziksel kontrol kapalı)'
            if data.get('unified_fallback'):
                suffix = 'Yalnız gözlem (birleşik RemoteDesktop desteklenmedi)'
            self.status = f"Ekran paylaşımı aktif · {self.source_label()} · {suffix}"
            self.controlChanged.emit(False, '', 0, None)
        if self.restore_available:
            self.status += ' · Kalıcı KDE izni kaydedildi'
        self.changed.emit()

    def _start_warm_probe(self, epoch: int) -> None:
        """Verify first valid non-black PipeWire frame locally in RAM (zero AI calls / zero tokens)."""
        if self.fd < 0 or not self.streams:
            return
        try:
            dup_fd = os.dup(self.fd)
        except OSError:
            self._warmReady.emit(epoch, False, 'PipeWire dosya tanıtıcısı açılamadı.')
            return
        stream_node = self.streams[0][0]
        serial = self.streams[0][1].get('pipewire-serial')
        live_ref = self._live_stream
        reader = self.frames

        def _probe():
            ok = False
            err = ''
            try:
                raw = None
                if live_ref is not None and live_ref.running:
                    got = live_ref.latest_frame(max_age_s=2.0, wait_timeout_s=1.8)
                    if got is not None:
                        raw = got[2]
                if raw is None:
                    with _exclusive_live_consumer(live_ref, timeout=1.5) as can_oneshot:
                        if can_oneshot:
                            raw = reader.read(dup_fd, stream_node, serial=serial)
                if raw:
                    from ..agent.visual_perception import analyze_frame_health
                    h = analyze_frame_health(raw)
                    if h.get('healthy', True):
                        ok = True
                    else:
                        err = f"İlk ekran karesi boş/siyah ({h.get('issue', 'black')}); taze kare bekleniyor."
                else:
                    err = 'İlk ekran karesi alınamadı.'
            except Exception as exc:
                err = str(exc) or 'PipeWire ilk kare doğrulaması başarısız.'
            finally:
                try:
                    os.close(dup_fd)
                except OSError:
                    pass
            self._warmReady.emit(epoch, ok, err)

        threading.Thread(target=_probe, daemon=True, name='yaver-vision-warm').start()

    @Slot(int, bool, str)
    def _on_warm_ready(self, epoch: int, ok: bool, err: str) -> None:
        if not self.active or epoch != self.generation or self.locked:
            return
        if ok:
            self.frame_verified = True
            self.stream_health = 'healthy'
            self.last_frame_ts = self.clock()
            self.last_frame_error = ''
        else:
            self.frame_verified = False
            self.stream_health = 'stale' if 'siyah' in err or 'boş' in err else 'recovering'
            self.last_frame_error = err
        self.visionReadyChanged.emit()
        self.changed.emit()

    def mark_frame_verified(self, healthy: bool, error: str = '') -> None:
        if not self.active:
            return
        if healthy:
            self.frame_verified = True
            self.stream_health = 'healthy'
            self.last_frame_ts = self.clock()
            self.last_frame_error = ''
        else:
            self.frame_verified = False
            self.stream_health = 'black' if ('black' in error or 'siyah' in error or 'blank' in error) else 'broken'
            self.last_frame_error = error
        self.visionReadyChanged.emit()

    def _reopen_pipewire_fd(self) -> tuple[int, str]:
        """Aktif Portal oturumu üzerinden yeni izin penceresi açmadan ScreenCast.OpenPipeWireRemote ile taze fd al."""
        if not self.handle or not str(self.handle).startswith('/org/freedesktop/portal/desktop/session/'):
            return -1, 'geçerli aktif Portal oturum yolu yok'
        if self.transport is None or not hasattr(self.transport, 'reopen_pipewire_remote'):
            return -1, 'Portal taşıyıcısı OpenPipeWireRemote yenilemesini desteklemiyor'
        try:
            new_fd = int(self.transport.reopen_pipewire_remote(self.handle))
        except Exception as exc:
            return -1, f'OpenPipeWireRemote çağrısı hata verdi: {exc}'
        if new_fd < 0:
            err = str(getattr(self.transport, 'last_error', '') or 'OpenPipeWireRemote geçerli fd döndürmedi')
            return -1, err
        try:
            os.fstat(new_fd)
        except OSError as exc:
            try:
                os.close(new_fd)
            except OSError:
                pass
            return -1, f'OpenPipeWireRemote dönen fd doğrulanamadı: {exc}'
        return new_fd, ''

    def recover_stream(self) -> bool:
        """Attempt bounded local PipeWire stream recovery preserving valid Portal permissions."""
        with self._recover_lock:
            return self._recover_stream_locked()

    def _recover_stream_locked(self) -> bool:
        if not self.active or self.locked or not self.streams:
            self.frame_verified = False
            self.stream_health = 'broken'
            self.last_recovery_detail = 'inactive_or_locked_session'
            self.last_frame_error = 'Etkin PipeWire oturumu bulunamadı; yeniden izin gerekiyor.'
            self.visionReadyChanged.emit()
            return False
        self.stream_health = 'recovering'
        self.last_recovery_detail = ''
        self.visionReadyChanged.emit()
        live = getattr(self, '_live_stream', None)

        # 1) Mevcut aktif Portal oturumu (self.handle) üzerinden YENİ izin penceresi açmadan
        #    ScreenCast.OpenPipeWireRemote ile taze PipeWire fd yenile.
        new_fd, reopen_err = self._reopen_pipewire_fd()
        if new_fd >= 0:
            if live is not None:
                try:
                    live.stop()
                except Exception:
                    pass
                self._live_stream = None
                live = None
            old_fd = self.fd
            self.fd = new_fd
            if self.transport is not None and hasattr(self.transport, 'fd') and getattr(self.transport, 'fd', -1) == old_fd:
                self.transport.fd = new_fd
            if old_fd >= 0 and old_fd != new_fd:
                try:
                    os.close(old_fd)
                except OSError:
                    pass
            self.last_recovery_detail = 'open_pipewire_remote_fd_refreshed'
            logger.info(
                'PipeWire akışı aktif Portal oturumu (%s) üzerinden OpenPipeWireRemote ile taze fd (%d) alınarak yenilendi.',
                self.handle,
                new_fd,
            )
            if isinstance(self.frames, PipeWireFrameReader) and getattr(self.frames, 'runner', None) is None:
                try:
                    self._live_stream = LivePipeWireStream(
                        self.fd,
                        self.streams[0][0],
                        serial=self.streams[0][1].get('pipewire-serial'),
                        fps=LIVE_FPS,
                        binary=self.frames.binary,
                    )
                    got = self._live_stream.latest_frame(max_age_s=1.5, wait_timeout_s=1.4)
                    if got is not None:
                        from ..agent.visual_perception import analyze_frame_health
                        if analyze_frame_health(got[2]).get('healthy', True):
                            self.mark_frame_verified(True)
                            return True
                    # Statik masaüstünde sürekli akış ilk kareyi henüz göndermediyse tekil tüketici altında 1 kez doğrula.
                    with _exclusive_live_consumer(self._live_stream, timeout=1.5) as can_probe:
                        if can_probe:
                            try:
                                probe_raw = self.frames.read(
                                    self.fd,
                                    self.streams[0][0],
                                    serial=self.streams[0][1].get('pipewire-serial'),
                                )
                                from ..agent.visual_perception import analyze_frame_health
                                if probe_raw and analyze_frame_health(probe_raw).get('healthy', True):
                                    self.last_recovery_detail = 'open_pipewire_remote_fd_refreshed -> oneshot_verified'
                                    self.mark_frame_verified(True)
                                    return True
                            except Exception:
                                pass
                    self.mark_frame_verified(
                        False,
                        'OpenPipeWireRemote ile taze PipeWire bağlantısı alındı ancak sağlıklı kare okunamadı.',
                    )
                    return False
                except Exception as exc:
                    logger.warning('Yeni PipeWire fd ile LivePipeWireStream başlatılamadı: %s', exc)
                    self.mark_frame_verified(
                        False,
                        f'OpenPipeWireRemote sonrası canlı akış başlatılamadı: {exc}',
                    )
                    return False
            self.mark_frame_verified(True)
            return True

        # 2) OpenPipeWireRemote başarısızsa açıkça logla ve mevcut fd üzerinde os.fstat yedeğine düş.
        logger.warning(
            'OpenPipeWireRemote ile taze PipeWire fd yenilenemedi (%s); mevcut fd (os.fstat) yedeğine düşülüyor.',
            reopen_err,
        )
        self.last_recovery_detail = f'open_pipewire_remote_failed_fallback_fstat: {reopen_err}'
        if self.fd < 0:
            self.frame_verified = False
            self.stream_health = 'broken'
            self.last_frame_error = f'PipeWire bağlantısı koptu ({reopen_err}); yeniden ekran paylaşımı izni gerekiyor.'
            self.visionReadyChanged.emit()
            return False
        try:
            os.fstat(self.fd)
        except OSError:
            self.frame_verified = False
            self.stream_health = 'broken'
            self.last_frame_error = f'PipeWire bağlantısı koptu ({reopen_err}); yeniden ekran paylaşımı izni gerekiyor.'
            self.visionReadyChanged.emit()
            return False
        if live is not None:
            try:
                if live.recover():
                    got = live.latest_frame(max_age_s=1.5, wait_timeout_s=1.2)
                    if got is not None:
                        from ..agent.visual_perception import analyze_frame_health
                        if analyze_frame_health(got[2]).get('healthy', True):
                            self.last_recovery_detail += ' -> live_recover_ok'
                            self.mark_frame_verified(True)
                            return True
            except Exception:
                pass
        # Fallback: restart LivePipeWireStream fresh on existing valid Portal fd
        if isinstance(self.frames, PipeWireFrameReader) and getattr(self.frames, 'runner', None) is None:
            try:
                if live is not None:
                    live.stop()
                self._live_stream = LivePipeWireStream(
                    self.fd,
                    self.streams[0][0],
                    serial=self.streams[0][1].get('pipewire-serial'),
                    fps=LIVE_FPS,
                    binary=self.frames.binary,
                )
                got = self._live_stream.latest_frame(max_age_s=1.5, wait_timeout_s=1.4)
                if got is not None:
                    from ..agent.visual_perception import analyze_frame_health
                    if analyze_frame_health(got[2]).get('healthy', True):
                        self.last_recovery_detail += ' -> fresh_stream_ok'
                        self.mark_frame_verified(True)
                        return True
            except Exception:
                pass
        self.mark_frame_verified(
            False,
            f'PipeWire akışı kurtarılamadı ({reopen_err}); yeniden ekran paylaşımı izni gerekebilir.',
        )
        return False

    def lift_user_revocation(self) -> bool:
        """A new owner instruction in Root mode ends the previous turn's "Kontrolü durdur" decision.

        The stop stays binding for the rest of the turn in which it was pressed; it no longer outlives that
        task for the whole process lifetime (which turned every later desktop step into an approval card).
        """
        if not self.control_revoked:
            return False
        self.control_revoked = False
        try:
            self.changed.emit()
        except Exception:
            pass
        return True

    def disable_control(self, reason: str = 'Fiziksel kontrol durduruldu', *, user_initiated: bool = True) -> None:
        """Immediately disable physical control while preserving observation-only screen share if active.

        Only an explicit user stop marks the control as revoked (a later agent start is then refused until the
        user restarts sharing from the UI). A mode change to Advice disables control the same way but must not
        leave a sticky "user stopped" flag behind: on a fresh profile that starts in Advice, the flag otherwise
        blocked the first Root-mode screen share with a false "Kullanıcı masaüstü kontrolünü durdurdu" (2026-12-12).
        """
        was_active = self.control_active
        self.control_active = False
        self.control_devices = 0
        self.observation_only = True
        if user_initiated:
            self.control_revoked = True
        if self.active:
            self.status = f"Ekran paylaşımı aktif · {self.source_label()} · Yalnız gözlem ({reason})"
        if was_active:
            self.controlChanged.emit(False, '', 0, None)
        self.changed.emit()

    def _guard(self, target, require_focus=True):
        if target is not None or require_focus or not self.active or self.locked or self.fd < 0:
            raise PolicyError('Etkin ekran paylaşımı yok; yeni görüntü alınmadı.')

    def source_label(self):
        if not self.streams:
            return ''
        props = self.streams[0][1]
        if props.get('source_type') == 2:
            return 'Seçilen pencere'
        return f"Seçilen ekran ({self._selected_monitor})" if self._selected_monitor else 'Seçilen ekran'

    def live_frame_seq(self) -> int:
        stream = getattr(self, '_live_stream', None)
        return int(stream.seq) if stream is not None else 0

    def settled_frame(self, *, wait_timeout_s: float = 0.06, cancel=None):
        """The buffered frame if the shared screen is still and it is current; None otherwise."""
        stream = getattr(self, '_live_stream', None)
        if not self.active or self.locked or self.fd < 0 or stream is None:
            return None
        return stream.settled_frame(wait_timeout_s=wait_timeout_s, cancel=cancel)

    def latest_frame(self, *, max_age_s: float = 1.0, wait_after_seq: int | None = None, wait_timeout_s: float = 0.45, cancel=None):
        """Return (seq, ts_mono, raw_bytes) from the continuous local PipeWire buffer if running."""
        if not self.active or self.locked or self.fd < 0:
            return None
        stream = getattr(self, '_live_stream', None)
        if stream is None:
            return None
        return stream.latest_frame(
            max_age_s=max_age_s,
            wait_after_seq=wait_after_seq,
            wait_timeout_s=wait_timeout_s,
            cancel=cancel,
        )

    def exclusive_pipewire_consumer(self, *, timeout: float = 1.5):
        """One-shot PipeWire okuması için tekil tüketici bağlamı (canlı akış açıksa durdurup kilitler)."""
        return _exclusive_live_consumer(getattr(self, '_live_stream', None), timeout=timeout)

    def frame_snapshot(self):
        """Pin the current PipeWire stream before a background read."""
        self._guard(None, require_focus=False)
        stream, metadata = self.streams[0]
        return os.dup(self.fd), stream, metadata.get('pipewire-serial'), self.generation

    def capture_async(self):
        self._guard(None, require_focus=False)
        if self.jobs:
            raise PolicyError('Önceki ekran karesi isteği henüz tamamlanmadı.')
        job = FrameJob(self.generation, self.fd, self.streams[0], self.frames, self, live_stream=getattr(self, '_live_stream', None),
                       paint=self.paint_secrets)
        self.jobs.append(job)
        job.result.connect(self._frame_ready)
        job.finished.connect(lambda: self._reap(job))
        job.start()
        return self.generation

    def _frame_ready(self, epoch, result):
        if self.active and epoch == self.generation and not self.locked:
            self.captured.emit(epoch, result)

    def _reap(self, job):
        if job in self.jobs:
            self.jobs.remove(job)
        job.deleteLater()

    def pointer(self, *args):
        raise PolicyError('Ekran paylaşımı fare kontrolü sağlamaz.')

    def key(self, *args):
        raise PolicyError('Ekran paylaşımı klavye kontrolü sağlamaz.')

    @Slot()
    def stop(self):
        live = getattr(self, '_live_stream', None)
        self._live_stream = None
        if live is not None:
            try:
                live.stop()
            except Exception:
                pass
        for job in getattr(self, 'jobs', []):
            job.cancelled.set()
        was_control = getattr(self, 'control_active', False)
        self.control_active = False
        self.control_devices = 0
        self.observation_only = True
        self.unified_session = False
        self.frame_verified = False
        self.stream_health = 'inactive'
        self.last_frame_ts = 0.0
        self.last_frame_error = ''
        self.last_recovery_detail = ''
        super().stop()
        if was_control:
            self.controlChanged.emit(False, '', 0, None)
        self.status = 'Ekran paylaşımı durduruldu'
        self.visionReadyChanged.emit()
        self.changed.emit()

    def close(self):
        self.stop()
        for job in list(self.jobs):
            job.wait(10000)
            if job in self.jobs:
                self.jobs.remove(job)
