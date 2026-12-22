"""Fixed KWin window operations with read-back through the compositor's D-Bus API."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import uuid

from PySide6.QtCore import ClassInfo, QCoreApplication, QEventLoop, QObject, QTimer, Slot
from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

_KWIN = 'org.kde.KWin'
_SCRIPT = """
(() => {
    const pidMatches = workspace.windowList().filter(w => w.managed && !w.specialWindow
        && !w.deleted && !w.lockScreenOverlay && w.pid === request.pid);
    let matches = pidMatches.filter(w => w.caption === request.title || w.captionNormal === request.title);
    if (matches.length === 0 && request.action === 'focus' && pidMatches.length === 1) {
        matches = pidMatches;
    }
    const w = matches.length === 1 ? matches[0] : null;
    if (w === null) {
        send({matches: matches.length});
        return;
    }
    switch (request.action) {
    case 'focus':
        w.minimized = false;
        if (workspace.currentDesktop && w.desktops && w.desktops.length && w.desktops.indexOf(workspace.currentDesktop) === -1) {
            w.desktops = [workspace.currentDesktop];
        }
        if (typeof workspace.raiseWindow === 'function') {
            workspace.raiseWindow(w);
        }
        workspace.activeWindow = w;
        break;
    case 'maximize':
        if (w.maximizable && !w.fullScreen) { w.minimized = false; w.setMaximize(true, true); }
        break;
    case 'fullscreen':
        if (w.fullScreenable) { w.minimized = false; w.fullScreen = true; }
        break;
    case 'restore':
        w.minimized = false;
        w.fullScreen = false;
        w.setMaximize(false, false);
        break;
    case 'minimize':
        if (w.minimizable) w.minimized = true;
        break;
    case 'move':
        if (w.moveable && !w.fullScreen) {
            const g = w.frameGeometry;
            w.frameGeometry = {x: request.x, y: request.y, width: g.width, height: g.height};
        }
        break;
    case 'resize':
        if (w.resizeable && !w.fullScreen) {
            const g = w.frameGeometry;
            w.frameGeometry = {x: g.x, y: g.y, width: request.width, height: request.height};
        }
        break;
    }
    send({id: String(w.internalId), focused: workspace.activeWindow === w});
})();
"""


@ClassInfo(**{'D-Bus Interface': 'org.yaverlinux.WindowReceipt'})
class _WindowReceipt(QObject):
    def __init__(self, owner=''):
        super().__init__()
        self.owner = owner  # KWin's own address on the bus: nobody else may say how it went
        self.loop = QEventLoop()
        self.window_id = ''
        self.focused = False

    @Slot(str, QDBusMessage)
    def receive(self, payload, message):
        if not self.owner or message.service() != self.owner:
            return
        try:
            data = json.loads(payload)
            window_id = data.get('id', '')
        except (ValueError, AttributeError):
            window_id = ''
        if isinstance(window_id, str) and re.fullmatch(r'\{?[0-9a-fA-F-]{36}\}?', window_id):
            self.window_id = window_id
            self.focused = data.get('focused') is True
        self.loop.quit()


def change_window(action, window, dimensions, *, cancel_event=None):
    required = {"move": ("x", "y"), "resize": ("width", "height")}
    if (action not in {"maximize", "fullscreen", "restore", "minimize", "focus", *required}
            or set(dimensions) != set(required.get(action, ()))
            or any(type(value) is not int for value in dimensions.values())
            or not str(window.get("pid", "")).isdecimal()
            or not window.get("title")):
        return {'ok': False, 'verified': False, 'summary': 'Pencere kimliği veya işlem parametreleri geçersiz.'}
    if not QCoreApplication.instance() or os.environ.get('XDG_SESSION_TYPE') != 'wayland':
        return {'ok': False, 'verified': False, 'summary': 'Etkin KDE Wayland oturumu gerekli.'}
    if cancel_event and cancel_event.is_set():
        return {'ok': False, 'verified': False, 'summary': 'Pencere işlemi iptal edildi.'}
    name = 'jarviswindow' + uuid.uuid4().hex
    bus = QDBusConnection.connectToBus(QDBusConnection.BusType.SessionBus, name)
    callback = '/WindowReceipt'
    receipt = _WindowReceipt(bus.interface().serviceOwner(_KWIN).value() or '')
    scripting = QDBusInterface(_KWIN, '/Scripting', 'org.kde.kwin.Scripting', bus)
    screen_lock = QDBusInterface('org.freedesktop.ScreenSaver', '/ScreenSaver',
                                 'org.freedesktop.ScreenSaver', bus)
    for interface in (scripting, screen_lock):
        interface.setTimeout(1400)
    try:
        if screen_lock.call('GetActive').arguments() != [False]:
            return {'ok': False, 'verified': False, 'summary': 'Ekran kilidi durumu güvenli biçimde doğrulanamadı.'}
        if not bus.registerObject(callback, receipt, QDBusConnection.RegisterOption.ExportAllSlots):
            return {'ok': False, 'verified': False, 'summary': 'KWin pencere doğrulama kanalı açılamadı.'}
        request = dict(action=action, pid=int(window['pid']), title=window['title'], **dimensions)
        fixed_header = (
            'const request = ' + json.dumps(request, ensure_ascii=True) + ';\n'
            + 'function send(value) { callDBus(' + ','.join(map(json.dumps, (
                bus.baseService(), callback, 'org.yaverlinux.WindowReceipt', 'receive'
            ))) + ', JSON.stringify(value)); }\n'
        )
        with tempfile.TemporaryDirectory(prefix='jarvis-kwin-window-') as folder:
            script = Path(folder) / 'operation.js'
            script.write_text(fixed_header + _SCRIPT, encoding='utf-8')
            result = scripting.call('loadScript', str(script), name).arguments()
            if not result or not isinstance(result[0], int) or result[0] < 0:
                return {'ok': False, 'verified': False, 'summary': 'KWin yerel pencere işlemini yükleyemedi.'}
            script_iface = QDBusInterface(_KWIN, f'/Scripting/Script{result[0]}', 'org.kde.kwin.Script', bus)
            script_iface.setTimeout(1400)
            try:
                if cancel_event and cancel_event.is_set():
                    return {'ok': False, 'verified': False, 'summary': 'Pencere işlemi iptal edildi.'}
                script_iface.call('run')
                QTimer.singleShot(1200, receipt.loop.quit)
                if not receipt.window_id:
                    receipt.loop.exec()
                if receipt.window_id:
                    end = time.monotonic() + 1.5
                    while time.monotonic() < end and not (cancel_event and cancel_event.is_set()):
                        actual = _window_info(receipt.window_id)
                        state_matches = verified_state(action, actual, dimensions)
                        if action == "focus":
                            state_matches = receipt.focused and actual.get("minimized") is False
                        if state_matches:
                            keys = ('x', 'y', 'width', 'height', 'minimized', 'fullscreen',
                                    'maximizeHorizontal', 'maximizeVertical')
                            return {'ok': True, 'verified': True, 'backend': 'kwin_dbus',
                                    'window': {key: actual[key] for key in keys if key in actual},
                                    'summary': 'KWin hedef pencerenin yeni durumunu doğruladı.'}
                        time.sleep(.06)
                return {'ok': False, 'verified': False, 'summary': 'KWin hedef pencerenin istenen durumunu doğrulamadı.'}
            finally:
                scripting.call('unloadScript', name)
    finally:
        bus.unregisterObject(callback)
        QDBusConnection.disconnectFromBus(name)


def _window_info(window_id):
    try:
        reply = subprocess.run(
            ['/usr/bin/busctl', '--user', '--json=short', 'call', _KWIN, '/KWin',
             _KWIN, 'getWindowInfo', 's', window_id],
            capture_output=True, text=True, check=True, timeout=1,
        )
        values = json.loads(reply.stdout)['data'][0]
        return {key: item['data'] for key, item in values.items()}
    except (OSError, ValueError, KeyError, AttributeError, IndexError, subprocess.SubprocessError):
        return {}


def verified_state(action, actual, dimensions):
    if not actual:
        return False
    if action == 'maximize':
        return bool(actual.get('maximizeHorizontal') and actual.get('maximizeVertical') and not actual.get('minimized'))
    if action == 'fullscreen':
        return actual.get('fullscreen') is True and actual.get('minimized') is False
    if action == 'minimize':
        return actual.get('minimized') is True
    if action == 'restore':
        return (actual.get('minimized') is False and actual.get('fullscreen') is False
                and actual.get('maximizeHorizontal') in (False, 0) and actual.get('maximizeVertical') in (False, 0))
    return bool(dimensions) and all(actual.get(key) == val for key, val in dimensions.items())
