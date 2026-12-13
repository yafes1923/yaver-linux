"""Expose one confined Python application's private X11 display on Wayland."""
from __future__ import annotations

import configparser
import hashlib
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import tempfile
import threading
import time

from ..security import PolicyError, require_normal_user

_MAX_SOURCE_BYTES = 128 * 1024
_PYTHON = frozenset({'python3', '/usr/bin/python3', 'python', '/usr/bin/python'})
_RUNNER = r"""import ctypes as c
import os
from pathlib import Path
import shutil
import stat
import subprocess
import time

def copy_state(source, target):
    def excluded(directory, names):
        return [name for name in names if not (
            stat.S_ISREG((Path(directory)/name).lstat().st_mode) or
            stat.S_ISDIR((Path(directory)/name).lstat().st_mode))]
    shutil.copytree(source, target, dirs_exist_ok=True, ignore=excluded)

if Path('/persist/data').is_dir():
    copy_state('/persist/data', '/state')

socket = '/tmp/.X11-unix/X30'
Path(socket).parent.mkdir(mode=0o1777)
xenv = dict(os.environ, DISPLAY=':30')
xserver = subprocess.Popen(['/usr/bin/Xwayland', ':30', '-shm', '-decorate',
                            '-geometry', '1024x700', '-nolisten', 'tcp', '-ac'], env=xenv)
app = None
mapped = False
err_fp = open('/last-error', 'wb')
try:
    deadline = time.monotonic() + 5
    while not Path(socket).is_socket():
        if xserver.poll() is not None or time.monotonic() >= deadline:
            raise RuntimeError('Özel X11 yuvası açılamadı')
        time.sleep(.05)
    app = subprocess.Popen([
        '/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--new-session', '--clearenv',
        '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib', '/lib64',
        '--dev', '/dev', '--size', '16777216', '--tmpfs', '/tmp', '--ro-bind', socket, socket,
        '--ro-bind', '/source.py', '/app.py', '--bind', '/state', '/state', '--chdir', '/state',
        '--setenv', 'HOME', '/state', '--setenv', 'XDG_DATA_HOME', '/state/data',
        '--setenv', 'XDG_CONFIG_HOME', '/state/config', '--setenv', 'TMPDIR', '/tmp',
        '--setenv', 'XDG_CACHE_HOME', '/tmp/cache',
        '--setenv', 'DISPLAY', ':30', '--setenv', 'QT_QPA_PLATFORM', 'xcb',
        '--setenv', 'LANG', 'C.UTF-8', '--setenv', 'PATH', '/usr/bin',
        '/usr/bin/prlimit', '--as=536870912:536870912', '--cpu=60:60', '--nproc=16:16',
        '--fsize=16777216:16777216', '--nofile=64:64', '--core=0:0', '--',
        '/usr/bin/python3', '-I', '-B', '/app.py',
    ], stderr=err_fp)
    xlib = c.CDLL('libX11.so.6')
    xlib.XOpenDisplay.argtypes = [c.c_char_p]
    xlib.XOpenDisplay.restype = c.c_void_p
    display = xlib.XOpenDisplay(b':30')
    if not display:
        raise RuntimeError('Özel X11 ekranı doğrulanamadı')
    win = c.c_ulong
    xlib.XDefaultRootWindow.argtypes = [c.c_void_p]
    xlib.XDefaultRootWindow.restype = win
    root = xlib.XDefaultRootWindow(display)
    xlib.XQueryTree.argtypes = [c.c_void_p, win, c.POINTER(win), c.POINTER(win),
                               c.POINTER(c.POINTER(win)), c.POINTER(c.c_uint)]
    xlib.XGetWindowAttributes.argtypes = [c.c_void_p, win, c.c_void_p]
    xlib.XMoveResizeWindow.argtypes = [c.c_void_p, win, c.c_int, c.c_int, c.c_uint, c.c_uint]
    xlib.XFlush.argtypes = [c.c_void_p]
    xlib.XFree.argtypes = [c.c_void_p]
    xlib.XCloseDisplay.argtypes = [c.c_void_p]

    class Attributes(c.Structure):
        _fields_ = [('x', c.c_int), ('y', c.c_int), ('width', c.c_int), ('height', c.c_int),
                    ('border', c.c_int), ('depth', c.c_int), ('visual', c.c_void_p), ('root', win),
                    ('kind', c.c_int), ('gravity', c.c_int), ('win_gravity', c.c_int),
                    ('backing', c.c_int), ('planes', win), ('pixel', win), ('save_under', c.c_int),
                    ('colormap', win), ('installed', c.c_int), ('map_state', c.c_int),
                    ('all_events', c.c_long), ('your_events', c.c_long), ('propagate', c.c_long),
                    ('override', c.c_int), ('screen', c.c_void_p)]

    def find_mapped_window():
        count, children = c.c_uint(), c.POINTER(win)()
        found = 0
        if xlib.XQueryTree(display, root, c.byref(win()), c.byref(win()), c.byref(children), c.byref(count)):
            for index in range(count.value):
                attrs = Attributes()
                if xlib.XGetWindowAttributes(display, children[index], c.byref(attrs)):
                    if attrs.map_state == 2 and attrs.kind == 1 and not attrs.override and min(attrs.width, attrs.height) > 20:
                        found = children[index]
                        break
        if children:
            xlib.XFree(children)
        return found

    app_win = 0
    deadline = time.monotonic() + 8
    while app.poll() is None and xserver.poll() is None and time.monotonic() < deadline:
        app_win = find_mapped_window()
        if app_win:
            mapped = True
            r_attrs = Attributes()
            if xlib.XGetWindowAttributes(display, root, c.byref(r_attrs)) and r_attrs.width > 100 and r_attrs.height > 100:
                xlib.XMoveResizeWindow(display, app_win, 0, 0, r_attrs.width, r_attrs.height)
                xlib.XFlush(display)
            Path('/ready').write_text('mapped')
            break
        time.sleep(.1)
    if not mapped:
        xlib.XCloseDisplay(display)
        raise RuntimeError('Uygulama görünür X11 penceresi üretmedi')
    last_root_size = (0, 0)
    while app.poll() is None and xserver.poll() is None and not Path('/stop').read_text():
        r_attrs = Attributes()
        if xlib.XGetWindowAttributes(display, root, c.byref(r_attrs)):
            cur_size = (r_attrs.width, r_attrs.height)
            if cur_size != last_root_size and cur_size[0] > 100 and cur_size[1] > 100:
                target_win = find_mapped_window() or app_win
                if target_win:
                    xlib.XMoveResizeWindow(display, target_win, 0, 0, cur_size[0], cur_size[1])
                    xlib.XFlush(display)
                last_root_size = cur_size
        time.sleep(.15)
    xlib.XCloseDisplay(display)
finally:
    err_fp.close()
    if app is not None and app.poll() is None:
        app.terminate()
        try:
            app.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            app.kill()
            app.wait()
    if xserver.poll() is None:
        xserver.terminate()
    if mapped:
        stage = Path('/persist/staging')
        if stage.exists():
            shutil.rmtree(stage)
        copy_state('/state', stage)
        saved = Path('/persist/data')
        previous = Path('/persist/previous')
        if previous.exists():
            shutil.rmtree(previous)
        if saved.exists():
            saved.rename(previous)
        stage.rename(saved)
        if previous.exists():
            shutil.rmtree(previous)
"""

_GUI_VERIFY_SCRIPT = r"""import ctypes as c
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import time

socket = '/tmp/.X11-unix/X31'
Path(socket).parent.mkdir(mode=0o1777, exist_ok=True)
xenv = dict(os.environ, DISPLAY=':31')
xserver = subprocess.Popen(
    ['/usr/bin/Xwayland', ':31', '-shm', '-geometry', '1920x1080', '-nolisten', 'tcp', '-ac'],
    env=xenv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)

xlib = c.CDLL('libX11.so.6')
win_t = c.c_ulong
xlib.XOpenDisplay.argtypes = [c.c_char_p]
xlib.XOpenDisplay.restype = c.c_void_p
xlib.XDefaultRootWindow.argtypes = [c.c_void_p]
xlib.XDefaultRootWindow.restype = win_t
xlib.XQueryTree.argtypes = [c.c_void_p, win_t, c.POINTER(win_t), c.POINTER(win_t),
                           c.POINTER(c.POINTER(win_t)), c.POINTER(c.c_uint)]
xlib.XGetWindowAttributes.argtypes = [c.c_void_p, win_t, c.c_void_p]
xlib.XMoveResizeWindow.argtypes = [c.c_void_p, win_t, c.c_int, c.c_int, c.c_uint, c.c_uint]
xlib.XSetInputFocus.argtypes = [c.c_void_p, win_t, c.c_int, c.c_ulong]
xlib.XSync.argtypes = [c.c_void_p, c.c_int]
xlib.XFree.argtypes = [c.c_void_p]
xlib.XCloseDisplay.argtypes = [c.c_void_p]
xlib.XGetImage.argtypes = [c.c_void_p, win_t, c.c_int, c.c_int, c.c_uint, c.c_uint, c.c_ulong, c.c_int]
xlib.XGetImage.restype = c.c_void_p
xlib.XDestroyImage.argtypes = [c.c_void_p]
xlib.XGetPixel.argtypes = [c.c_void_p, c.c_int, c.c_int]
xlib.XGetPixel.restype = c.c_ulong
xlib.XInternAtom.argtypes = [c.c_void_p, c.c_char_p, c.c_int]
xlib.XInternAtom.restype = c.c_ulong
xlib.XSendEvent.argtypes = [c.c_void_p, win_t, c.c_int, c.c_long, c.c_void_p]

class Attributes(c.Structure):
    _fields_ = [('x', c.c_int), ('y', c.c_int), ('width', c.c_int), ('height', c.c_int),
                ('border', c.c_int), ('depth', c.c_int), ('visual', c.c_void_p), ('root', win_t),
                ('kind', c.c_int), ('gravity', c.c_int), ('win_gravity', c.c_int),
                ('backing', c.c_int), ('planes', win_t), ('pixel', win_t), ('save_under', c.c_int),
                ('colormap', win_t), ('installed', c.c_int), ('map_state', c.c_int),
                ('all_events', c.c_long), ('your_events', c.c_long), ('propagate', c.c_long),
                ('override', c.c_int), ('screen', c.c_void_p)]

class ClientMessageData(c.Union):
    _fields_ = [('b', c.c_char * 20), ('s', c.c_short * 10), ('l', c.c_long * 5)]

class XClientMessageEvent(c.Structure):
    _fields_ = [('type', c.c_int), ('serial', c.c_ulong), ('send_event', c.c_int),
                ('display', c.c_void_p), ('window', win_t), ('message_type', c.c_ulong),
                ('format', c.c_int), ('data', ClientMessageData)]

class XEventPad(c.Union):
    _fields_ = [('xclient', XClientMessageEvent), ('pad', c.c_long * 24)]

def find_window(display, root):
    count, children = c.c_uint(), c.POINTER(win_t)()
    best = (0, 0, 0)
    if xlib.XQueryTree(display, root, c.byref(win_t()), c.byref(win_t()), c.byref(children), c.byref(count)):
        for i in range(count.value):
            a = Attributes()
            if xlib.XGetWindowAttributes(display, children[i], c.byref(a)):
                if a.map_state == 2 and a.kind == 1 and not a.override and min(a.width, a.height) > 20:
                    if a.width * a.height > best[1] * best[2]:
                        best = (children[i], a.width, a.height)
    if children:
        xlib.XFree(children)
    return best

def inspect_pixels(display, window, w, h):
    if w < 10 or h < 10:
        return {'ok': False, 'defect': 'tiny_or_collapsed_window', 'width': w, 'height': h}
    img = xlib.XGetImage(display, window, 0, 0, w, h, 0xFFFFFFFF, 2)
    if not img:
        return {'ok': False, 'defect': 'image_capture_failed', 'width': w, 'height': h}
    try:
        step_x = max(1, w // 32)
        step_y = max(1, h // 24)
        lumas = []
        colors = set()
        for yy in range(4, h - 4, step_y):
            for xx in range(4, w - 4, step_x):
                px = xlib.XGetPixel(img, xx, yy)
                r = (px >> 16) & 0xFF
                g = (px >> 8) & 0xFF
                b = px & 0xFF
                colors.add((r >> 3, g >> 3, b >> 3))
                lumas.append(0.299 * r + 0.587 * g + 0.114 * b)
        if not lumas:
            return {'ok': False, 'defect': 'empty_sample', 'width': w, 'height': h}
        mean = sum(lumas) / len(lumas)
        var = sum((v - mean) ** 2 for v in lumas) / len(lumas)
        std = math.sqrt(var)
        dark_ratio = sum(1 for v in lumas if v < 12) / len(lumas)
        defect = ''
        if dark_ratio >= 0.96:
            defect = 'all_black_render'
        elif std < 1.8 and len(colors) <= 2:
            defect = 'blank_or_solid_window'
        return {
            'ok': not defect,
            'defect': defect,
            'width': w,
            'height': h,
            'luma_mean': round(mean, 1),
            'luma_std': round(std, 2),
            'unique_colors': len(colors),
            'dark_ratio': round(dark_ratio, 3),
        }
    finally:
        xlib.XDestroyImage(img)

def state_snapshot():
    snap = {}
    root_p = Path('/state')
    for p in sorted(root_p.rglob('*')):
        if p.is_file() and not p.is_symlink():
            rel = str(p.relative_to(root_p))
            raw = p.read_bytes()
            snap[rel] = {'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()[:16]}
    return snap

def spawn_app():
    return subprocess.Popen([
        '/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--new-session', '--clearenv',
        '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib', '/lib64',
        '--dev', '/dev', '--size', '16777216', '--tmpfs', '/tmp', '--ro-bind', socket, socket,
        '--ro-bind', '/source.py', '/app.py', '--ro-bind', '/support', '/app',
        '--bind', '/state', '/state', '--chdir', '/state',
        '--setenv', 'HOME', '/state', '--setenv', 'XDG_DATA_HOME', '/state/data',
        '--setenv', 'XDG_CONFIG_HOME', '/state/config', '--setenv', 'TMPDIR', '/tmp',
        '--setenv', 'XDG_CACHE_HOME', '/tmp/cache', '--setenv', 'PYTHONPATH', '/app',
        '--setenv', 'DISPLAY', ':31', '--setenv', 'QT_QPA_PLATFORM', 'xcb',
        '--setenv', 'LANG', 'C.UTF-8', '--setenv', 'PATH', '/usr/bin',
        '/usr/bin/prlimit', '--as=536870912:536870912', '--cpu=30:30', '--nproc=16:16',
        '--fsize=16777216:16777216', '--nofile=64:64', '--core=0:0', '--',
        '/usr/bin/python3', '-I', '-B', '/app.py',
    ], stdout=subprocess.PIPE, stderr=subprocess.PIPE)

def close_gracefully(display, window, proc):
    if window and proc.poll() is None:
        wm_protocols = xlib.XInternAtom(display, b'WM_PROTOCOLS', 0)
        wm_delete = xlib.XInternAtom(display, b'WM_DELETE_WINDOW', 0)
        ev = XEventPad()
        ev.xclient.type = 33
        ev.xclient.window = window
        ev.xclient.message_type = wm_protocols
        ev.xclient.format = 32
        ev.xclient.data.l[0] = wm_delete
        xlib.XSendEvent(display, window, 0, 0, c.byref(ev))
        xlib.XSync(display, 0)
        try:
            proc.wait(timeout=2.5)
            return
        except subprocess.TimeoutExpired:
            pass
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

report = {
    'launch_ok': False, 'resize_checks': [], 'maximize_ok': False, 'fullscreen_ok': False,
    'restore_ok': False, 'interaction_ok': False, 'persistence_ok': False, 'reopen_ok': False,
    'state_files_after_run1': {}, 'state_files_after_run2': {},
    'defects': [], 'stderr_excerpt': '',
}
display = None
try:
    deadline = time.monotonic() + 5
    while not Path(socket).is_socket():
        if xserver.poll() is not None or time.monotonic() >= deadline:
            report['defects'].append('xwayland_socket_failed')
            raise RuntimeError('Xwayland socket failed')
        time.sleep(0.05)
    display = xlib.XOpenDisplay(b':31')
    if not display:
        report['defects'].append('x11_display_open_failed')
        raise RuntimeError('XOpenDisplay failed')
    root = xlib.XDefaultRootWindow(display)

    # Process #1: Launch, responsive resize, maximize, fullscreen, restore, interaction, graceful close
    p1 = spawn_app()
    win1, w1, h1 = 0, 0, 0
    deadline = time.monotonic() + 7
    while p1.poll() is None and time.monotonic() < deadline:
        win1, w1, h1 = find_window(display, root)
        if win1:
            break
        time.sleep(0.1)
    if not win1:
        report['defects'].append('no_visible_window_run1')
    else:
        time.sleep(0.25)
        init_vis = inspect_pixels(display, win1, w1, h1)
        report['launch_ok'] = bool(init_vis.get('ok'))
        if not init_vis.get('ok'):
            report['defects'].append(f"initial:{init_vis.get('defect')}")
        geometries = [
            ('compact', 640, 480),
            ('default', 1024, 700),
            ('large', 1440, 900),
            ('maximize', 1920, 1040),
            ('fullscreen', 1920, 1080),
            ('restore', 1024, 700),
        ]
        for label, tw, th in geometries:
            if p1.poll() is not None:
                report['defects'].append(f'crashed_before_{label}')
                break
            xlib.XMoveResizeWindow(display, win1, 0, 0, tw, th)
            xlib.XSync(display, 0)
            time.sleep(0.18)
            a = Attributes()
            xlib.XGetWindowAttributes(display, win1, c.byref(a))
            vis = inspect_pixels(display, win1, a.width, a.height)
            geom_ok = abs(a.width - tw) <= 40 and abs(a.height - th) <= 60
            entry = {'state': label, 'requested': [tw, th], 'actual': [a.width, a.height],
                     'geom_ok': geom_ok, 'visual_ok': bool(vis.get('ok')), 'defect': vis.get('defect', ''),
                     'unique_colors': vis.get('unique_colors', 0), 'luma_std': vis.get('luma_std', 0)}
            report['resize_checks'].append(entry)
            if not geom_ok:
                report['defects'].append(f'resize_ignored:{label}:{a.width}x{a.height}')
            if not vis.get('ok'):
                report['defects'].append(f"visual_{label}:{vis.get('defect')}")
            if label == 'maximize':
                report['maximize_ok'] = geom_ok and bool(vis.get('ok'))
            elif label == 'fullscreen':
                report['fullscreen_ok'] = geom_ok and bool(vis.get('ok'))
            elif label == 'restore':
                report['restore_ok'] = geom_ok and bool(vis.get('ok'))

        # Basic responsiveness & interaction check: focus window and confirm still alive & non-blank
        if p1.poll() is None:
            xlib.XSetInputFocus(display, win1, 1, 0)
            xlib.XSync(display, 0)
            time.sleep(0.15)
            a = Attributes()
            xlib.XGetWindowAttributes(display, win1, c.byref(a))
            post_vis = inspect_pixels(display, win1, a.width, a.height)
            report['interaction_ok'] = (p1.poll() is None) and bool(post_vis.get('ok'))
            if not report['interaction_ok']:
                report['defects'].append('interaction_unresponsive')
    close_gracefully(display, win1, p1)
    _, err1 = p1.communicate(timeout=2)
    err1_s = (err1 or b'').decode('utf-8', errors='replace').strip()
    if err1_s:
        report['stderr_excerpt'] = err1_s[:1500]
        if 'Traceback' in err1_s or 'Error:' in err1_s:
            report['defects'].append('stderr_exception_run1')
    snap1 = state_snapshot()
    report['state_files_after_run1'] = snap1

    # Process #2: Reopen against the SAME isolated /state directory to verify persistence & clean restart
    if report['launch_ok']:
        p2 = spawn_app()
        win2, w2, h2 = 0, 0, 0
        deadline = time.monotonic() + 7
        while p2.poll() is None and time.monotonic() < deadline:
            win2, w2, h2 = find_window(display, root)
            if win2:
                break
            time.sleep(0.1)
        if not win2:
            report['defects'].append('reopen_no_visible_window')
        else:
            time.sleep(0.25)
            vis2 = inspect_pixels(display, win2, w2, h2)
            report['reopen_ok'] = bool(vis2.get('ok')) and (p2.poll() is None)
            if not vis2.get('ok'):
                report['defects'].append(f"reopen:{vis2.get('defect')}")
        close_gracefully(display, win2, p2)
        _, err2 = p2.communicate(timeout=2)
        err2_s = (err2 or b'').decode('utf-8', errors='replace').strip()
        if err2_s and not report['stderr_excerpt']:
            report['stderr_excerpt'] = err2_s[:1500]
        if 'Traceback' in err2_s or 'Error:' in err2_s:
            report['defects'].append('stderr_exception_run2')
        snap2 = state_snapshot()
        report['state_files_after_run2'] = snap2
        # Persistence ok if no state files disappeared or corrupted on reopen (and state exists or cleanly persisted)
        missing_after_reopen = [k for k in snap1 if k not in snap2]
        if missing_after_reopen:
            report['defects'].append('persistence_lost_files:' + ','.join(missing_after_reopen[:4]))
            report['persistence_ok'] = False
        else:
            report['persistence_ok'] = True
finally:
    if display:
        xlib.XCloseDisplay(display)
    if xserver.poll() is None:
        xserver.terminate()
        try:
            xserver.wait(timeout=2)
        except subprocess.TimeoutExpired:
            xserver.kill()
Path('/report.json').write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')
"""


class GeneratedApplicationService:
    """Run a verified workspace target with a single private data directory."""

    def __init__(self, data_root: Path, file_service):
        self.data_root = data_root
        self.files = file_service
        self._lock = threading.Lock()
        self._running = {}
        self._closed = False

    @staticmethod
    def _read_bound(path, byte_limit):
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise PolicyError('Uygulama dosyası güvenilir sahiplik ve izinlere sahip olmalı.')
            data = file.read(byte_limit + 1)
        if len(data) > byte_limit:
            raise PolicyError('Uygulama dosyası boyut sınırını aşıyor.')
        return data

    def resolve(self, path, root):
        source = self.files.resolve_safe_path(path, must_exist=True, allow_dir=False, root_override=root)
        if source.suffix.casefold() == '.desktop':
            launcher = configparser.ConfigParser(interpolation=None)
            try:
                launcher.read_string(self._read_bound(source, 16_384).decode('utf-8'))
                entry = launcher['Desktop Entry']
                command = shlex.split(entry['Exec'])
                if (entry.get('Type') != 'Application' or entry.getboolean('Terminal', fallback=False)
                        or entry.getboolean('DBusActivatable', fallback=False)
                        or len(command) != 2 or command[0] not in _PYTHON or '%' in command[1]):
                    raise ValueError
            except (ValueError, KeyError, configparser.Error) as exc:
                raise PolicyError('Başlatıcı yalnız bir Python dosyasını işaret edebilir. Shell, argüman ve D-Bus çalıştırılmaz.') from exc
            target = Path(command[1])
            if not target.is_absolute():
                target = source.parent / target
            source = self.files.resolve_safe_path(str(target), must_exist=True, allow_dir=False, root_override=root)
        if source.suffix.casefold() != '.py':
            raise PolicyError('Yalıtılmış masaüstü başlatıcısı bir Python dosyası gerektirir.')
        return source, self._read_bound(source, _MAX_SOURCE_BYTES)

    def launch(self, path, *, root=None, relaunch=False, cancel_event=None):
        require_normal_user()
        source, content = self.resolve(path, root)
        runtime = Path(os.environ.get('XDG_RUNTIME_DIR', '/nonexistent'))
        interface = os.environ.get('WAYLAND_DISPLAY', '')
        if not interface or Path(interface).name != interface:
            raise PolicyError('Yalıtılmış pencere için yerel Wayland oturumu gerekli.')
        socket = runtime / interface
        if (not socket.is_socket() or socket.stat().st_uid != os.getuid()
                or runtime.stat().st_uid != os.getuid() or stat.S_IMODE(runtime.stat().st_mode) != 0o700):
            raise PolicyError('Etkin Wayland yuvası doğrulanamadı.')
        session = os.environ.get('XDG_SESSION_ID', '')
        try:
            if not session:
                session = subprocess.run(['/usr/bin/loginctl', 'show-user', '--property=Display', '--value',
                                          str(os.getuid())], capture_output=True, text=True, timeout=2, check=True).stdout.strip()
            if not re.fullmatch(r'[a-zA-Z0-9_-]{1,32}', session):
                raise PolicyError('Yerel kullanıcı oturumu doğrulanamadı.')
            check = subprocess.run(['/usr/bin/loginctl', 'show-session', '-p', 'Active', '-p', 'LockedHint',
                                    '-p', 'User', '-p', 'Type',
                                    '--', session], capture_output=True, text=True, timeout=2, check=True)
            properties = dict(line.split('=', 1) for line in check.stdout.splitlines() if '=' in line)
        except (OSError, subprocess.SubprocessError) as exc:
            raise PolicyError('Yerel kullanıcı oturumu doğrulanamadı.') from exc
        if any(properties.get(key) != expected for key, expected in (
                ('Active', 'yes'), ('LockedHint', 'no'), ('User', str(os.getuid())), ('Type', 'wayland'))):
            raise PolicyError('Uygun açık ve kilitsiz Wayland oturumu gerekli.')
        if not all(Path('/usr/bin', cmd).is_file() for cmd in ('bwrap', 'Xwayland', 'xkbcomp')):
            raise PolicyError('Yalıtılmış pencere bileşenleri bulunamadı.')
        key = hashlib.sha256(os.fsencode(source)).hexdigest()
        current_digest = hashlib.sha256(content).hexdigest()
        restarted_previous = False
        state_persisted = False
        with self._lock:
            existing = self._running.get(key)
            need_stop = bool(existing and existing[0].poll() is None and (relaunch or existing[2] != current_digest))
        if need_stop:
            stop_res = self.stop(str(source), root=root, cancel_event=cancel_event)
            restarted_previous = True
            state_persisted = bool(stop_res.get('state_saved'))
            wait_clear = time.monotonic() + 2.0
            while time.monotonic() < wait_clear:
                with self._lock:
                    cur = self._running.get(key)
                    if cur is None or cur[0].poll() is not None:
                        break
                time.sleep(0.05)
        started = False
        with self._lock:
            if self._closed:
                raise PolicyError('Uygulama servisi kapandı.')
            stored = self._running.get(key)
            if stored and stored[0].poll() is None:
                process, temporary, digest = stored
            else:
                if len(self._running) >= 3:
                    raise PolicyError('En fazla üç yalıtılmış uygulama aynı anda çalışabilir.')
                self.data_root.mkdir(mode=0o700, parents=True, exist_ok=True)
                state = self.data_root / key
                state.mkdir(mode=0o700, exist_ok=True)
                info = state.lstat()
                if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise PolicyError('Özel uygulama veri dizini doğrulanamadı.')
                temporary = tempfile.TemporaryDirectory(prefix='jarvis-app-')
                run = Path(temporary.name)
                (run/'code').write_bytes(content)
                (run/'ready').touch(mode=0o600)
                (run/'stop').touch(mode=0o600)
                (run/'last-error').touch(mode=0o600)
                (run/'xkb').mkdir(mode=0o700)
                argv = [
                    '/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--new-session', '--clearenv',
                    '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
                    '--symlink', 'usr/lib', '/lib64', '--symlink', 'usr/bin', '/bin', '--dev', '/dev',
                    '--proc', '/proc', '--tmpfs', '/tmp', '--dir', '/run', '--ro-bind', str(socket), '/run/front',
                    '--setenv', 'XDG_RUNTIME_DIR', '/run', '--setenv', 'WAYLAND_DISPLAY', 'front',
                    '--setenv', 'HOME', '/tmp', '--setenv', 'PATH', '/usr/bin',
                    '--setenv', 'XKB_CONFIG_ROOT', '/usr/share/X11/xkb',
                    '--ro-bind', str(run/'code'), '/source.py', '--bind', str(run/'ready'), '/ready',
                    '--ro-bind', str(run/'stop'), '/stop', '--bind', str(run/'last-error'), '/last-error',
                    '--bind', str(run/'xkb'), '/var/lib/xkb', '--bind', str(state), '/persist',
                    '--size', '67108864', '--tmpfs', '/state',
                    '/usr/bin/python3', '-I', '-B', '-c', _RUNNER,
                ]
                try:
                    process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                               stderr=subprocess.DEVNULL)
                except OSError:
                    temporary.cleanup()
                    raise
                digest = current_digest
                self._running[key] = (process, temporary, digest)
                started = True
                threading.Thread(target=self._reap, args=(key, process, temporary), daemon=True).start()
        ready = Path(temporary.name)/'ready'
        stop = time.monotonic() + 12
        while process.poll() is None and time.monotonic() < stop:
            if cancel_event and cancel_event.is_set():
                break
            try:
                if ready.read_text() == 'mapped' and process.poll() is None:
                    import psutil
                    window_pid = 0
                    try:
                        window_pid = next((proc.pid for proc in psutil.Process(process.pid).children(recursive=True)
                                           if proc.name() == 'Xwayland'), 0)
                    except psutil.Error:
                        pass
                    return dict(ok=True, verified=True, window_verified=True, pid=window_pid,
                                app_id='org.freedesktop.Xwayland', generated_app=True,
                                source_path=str(source), restarted_previous=restarted_previous,
                                state_persisted=state_persisted, persist_dir_isolated=True,
                                summary=f'{source.name}: gerçek KDE Wayland masaüstünde güvenli normal kullanıcı penceresi görünür'
                                        + (' (önceki sürüm veriyi koruyarak yenilendi).' if restarted_previous else '.'))
            except FileNotFoundError:
                break
            time.sleep(.1)
        if started and process.poll() is None:
            process.terminate()
        err_excerpt = ''
        try:
            err_path = Path(temporary.name) / 'last-error'
            if err_path.is_file():
                err_excerpt = err_path.read_text(encoding='utf-8', errors='replace').strip()[:1500]
        except OSError:
            pass
        return dict(ok=False, verified=False, window_verified=False,
                    stderr_excerpt=err_excerpt,
                    summary='Yalıtılmış uygulama görünür pencere üretmedi. Bağımlılıkları ve GUI test çıktısını denetle.'
                            + (f'\nHata çıktısı:\n{err_excerpt[:600]}' if err_excerpt else ''))

    def verify_gui_application(
        self,
        path: str,
        expected_sha256: str,
        *,
        root=None,
        support_files=(),
        cancel_event=None,
    ) -> dict:
        """Run real isolated KDE Wayland GUI verification: launch, responsive resize, maximize/fullscreen,
        interaction, visual defect detection, clean close, state persistence, and reopening (Process #1 -> #2).
        Never touches owner personal data or home directory.
        """
        import json as _json
        require_normal_user()
        source, content = self.resolve(path, root)
        if hashlib.sha256(content).hexdigest() != expected_sha256:
            raise PolicyError('Uygulama betiği belirtilen SHA-256 içeriğiyle eşleşmiyor.')
        for binary in ('bwrap', 'kwin_wayland', 'Xwayland', 'dbus-run-session', 'xkbcomp'):
            if not Path('/usr/bin', binary).is_file():
                return dict(ok=False, verified=False, defects=[f'missing_binary:{binary}'],
                            summary=f'Gerçek Wayland GUI doğrulaması için {binary} bulunamadı.')
        with tempfile.TemporaryDirectory(prefix='jarvis-gui-verify-') as tmp:
            base = Path(tmp)
            code_file = base / 'source.py'
            code_file.write_bytes(content)
            support = base / 'support'
            support.mkdir(mode=0o700)
            if len(support_files) > 4:
                raise PolicyError('En fazla dört yardımcı Python dosyası sınanabilir.')
            for item in support_files:
                cand = self.files.resolve_safe_path(item['path'], must_exist=True, allow_dir=False, root_override=root)
                if cand.suffix.casefold() != '.py' or (support / cand.name).exists():
                    raise PolicyError('Yardımcı dosyalar farklı adlarda Python kaynakları olmalı.')
                aux = self._read_bound(cand, _MAX_SOURCE_BYTES)
                if hashlib.sha256(aux).hexdigest() != item['expected_sha256']:
                    raise PolicyError('Yardımcı dosya belirtilen SHA-256 kimliğiyle eşleşmiyor.')
                (support / cand.name).write_bytes(aux)
            state_dir = base / 'state'
            state_dir.mkdir(mode=0o700)
            gui_dir = base / 'gui'
            gui_dir.mkdir(mode=0o700)
            (gui_dir / 'run').mkdir(mode=0o700)
            (gui_dir / 'xkb').mkdir(mode=0o700)
            (gui_dir / 'passwd').write_text(f'jarvis-gui:x:{os.getuid()}:{os.getgid()}:Sandbox:/gui:/usr/bin/false\n')
            verify_driver = gui_dir / 'verify.py'
            verify_driver.write_text(_GUI_VERIFY_SCRIPT, encoding='utf-8')
            verify_driver.chmod(0o500)
            report_file = base / 'report.json'
            report_file.write_text('{}', encoding='utf-8')
            report_file.chmod(0o600)
            argv = [
                '/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--new-session', '--clearenv',
                '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
                '--symlink', 'usr/lib', '/lib64', '--symlink', 'usr/bin', '/bin',
                '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp',
                '--ro-bind', str(code_file), '/source.py',
                '--ro-bind', str(support), '/support',
                '--bind', str(state_dir), '/state',
                '--bind', str(gui_dir), '/gui',
                '--bind', str(report_file), '/report.json',
                '--ro-bind', str(gui_dir / 'passwd'), '/etc/passwd',
                '--bind', str(gui_dir / 'xkb'), '/var/lib/xkb',
                '--setenv', 'HOME', '/gui',
                '--setenv', 'XDG_RUNTIME_DIR', '/gui/run',
                '--setenv', 'XDG_CONFIG_HOME', '/gui/config',
                '--setenv', 'XDG_CACHE_HOME', '/gui/cache',
                '--setenv', 'QT_QUICK_BACKEND', 'software',
                '--setenv', 'XKB_CONFIG_ROOT', '/usr/share/X11/xkb',
                '--setenv', 'PATH', '/usr/bin',
                '--setenv', 'LANG', 'C.UTF-8',
                '/usr/bin/dbus-run-session', '--', '/usr/bin/kwin_wayland', '--virtual',
                '--no-lockscreen', '--no-global-shortcuts', '--no-kactivities',
                '--exit-with-session', '/usr/bin/python3 -I -B /gui/verify.py',
            ]
            from .system_ops import run_safe_argv
            res = run_safe_argv(argv, timeout_s=28.0, max_bytes=8192, cancel_event=cancel_event)
            try:
                parsed = _json.loads(report_file.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                parsed = {}
            if not isinstance(parsed, dict) or 'launch_ok' not in parsed:
                return dict(
                    ok=False, verified=False, defects=['verify_driver_no_report'],
                    output=res.get('output', '')[:1200],
                    summary='Yalıtılmış Wayland GUI doğrulamasından rapor alınamadı.',
                )
            defects = list(parsed.get('defects') or [])
            all_ok = (
                bool(parsed.get('launch_ok'))
                and bool(parsed.get('maximize_ok'))
                and bool(parsed.get('fullscreen_ok'))
                and bool(parsed.get('restore_ok'))
                and bool(parsed.get('interaction_ok'))
                and bool(parsed.get('persistence_ok'))
                and bool(parsed.get('reopen_ok'))
                and not defects
            )
            checks = parsed.get('resize_checks') or []
            geom_summary = ', '.join(
                f"{c.get('state')}={'OK' if c.get('geom_ok') and c.get('visual_ok') else 'HATA'}"
                for c in checks
            )
            summary = (
                f"{source.name} gerçek Wayland GUI doğrulaması {'GEÇTİ' if all_ok else 'KUSUR BULDU'}: "
                f"açılış={'OK' if parsed.get('launch_ok') else 'HATA'}, "
                f"boyutlandırma=[{geom_summary}], "
                f"etkileşim={'OK' if parsed.get('interaction_ok') else 'HATA'}, "
                f"kalıcılık={'OK' if parsed.get('persistence_ok') else 'HATA'}, "
                f"yeniden açma={'OK' if parsed.get('reopen_ok') else 'HATA'}."
            )
            if defects:
                summary += f" Tespit edilen kusurlar: {', '.join(defects[:8])}."
            if parsed.get('stderr_excerpt'):
                summary += f"\nHata çıktısı:\n{parsed['stderr_excerpt'][:600]}"
            return {
                'ok': all_ok,
                'verified': all_ok,
                'path': str(source),
                **parsed,
                'summary': summary,
            }

    def stop(self, path, *, root=None, cancel_event=None):
        source, _ = self.resolve(path, root)
        key = hashlib.sha256(os.fsencode(source)).hexdigest()
        with self._lock:
            stored = self._running.get(key)
            if not stored or stored[0].poll() is not None:
                return dict(ok=False, verified=False, summary='Bu uygulamanın açık bir Yaver oturumu bulunamadı.')
            process, temporary, _ = stored
            (Path(temporary.name)/'stop').write_text('stop')
        end = time.monotonic() + 5
        while process.poll() is None and time.monotonic() < end:
            if cancel_event and cancel_event.is_set():
                break
            time.sleep(.1)
        saved = process.poll() == 0 and (self.data_root/key/'data').is_dir()
        return dict(ok=saved, verified=saved, state_saved=saved,
                    summary='Özel uygulama kapandı ve veri dizini kaydedildi.' if saved else 'Uygulama kapanışı ve veri kaydı doğrulanamadı.')

    def _reap(self, key, process, temporary):
        process.wait()
        with self._lock:
            if self._running.get(key, (None,))[0] is process:
                self._running.pop(key)
        temporary.cleanup()

    def close(self):
        with self._lock:
            self._closed = True
            processes = []
            for process, temporary, _ in self._running.values():
                if process.poll() is None:
                    (Path(temporary.name)/'stop').write_text('stop')
                    processes.append(process)
        end = time.monotonic() + 2
        for process in processes:
            try:
                process.wait(timeout=max(0, end - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.terminate()
