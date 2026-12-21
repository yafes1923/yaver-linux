"""Shared Computer Use install and per-session desktop input lease."""
from __future__ import annotations
from .paths import project_root as _yaver_root

import ast
import fcntl
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import threading
import time

_input_thread = threading.local()
_inproc_input_lock = threading.Lock()

PROJECT = _yaver_root()
INSTALL = PROJECT / ".tools" / "computer-use"
# Reviewed builds only. A digest is added after the published file, GitHub's asset digest and the release's own
# .sha256 file agree and the binary passes the sandbox probe. v0.7.72: 2026-12-19.
DIGESTS = {
    "v0.7.72": "282074f6f81ca77d4bc19516503a33d31baf269699e1703faa5f667163591b94",
    "v0.7.68": "133535be00516a8ed22dcbc552acc0958167a298d0ac6bed598dfee0e513895d",
    "v0.7.67": "f2014beec7390e7ad140b50cda54cfc556d3a057b93c7ef94f93fd1b2418daa4",
}


def binary_digest(path: Path) -> str:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or info.st_uid != os.getuid():
        raise ValueError("Computer Use ikilisinin sahibi veya izinleri geçersiz.")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def active_binary(root: Path = INSTALL) -> tuple[str, Path, str]:
    marker = root / "current"
    info = marker.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("Computer Use sürüm seçicisinin sahibi veya izinleri geçersiz.")
    version = marker.read_text(encoding="ascii").strip()
    if version not in DIGESTS:
        raise ValueError("Computer Use sürümü doğrulanmış sürüm listesinde yok.")
    if root.is_symlink() or (root / version).is_symlink():
        raise ValueError("Computer Use kurulum dizini simgesel bağlantı olamaz.")
    return version, root / version / "computer-use-linux", DIGESTS[version]


class DesktopInputLease:
    """Advisory lock shared by Yaver and its CLI launchers in one KDE seat."""

    def __init__(self, *, wait_seconds=0):
        self.fd: int | None = None
        self.wait_seconds = wait_seconds
        self._inproc_acquired = False

    def __enter__(self):
        if getattr(_input_thread, "active", False):
            return self
        # Enforce strict single-agent physical input ownership across both threads and processes.
        if not _inproc_input_lock.acquire(blocking=bool(self.wait_seconds), timeout=max(0.0, float(self.wait_seconds)) if self.wait_seconds else -1):
            raise BlockingIOError("Masaüstü girdisi şu anda başka bir ajan iş parçacığı tarafından kullanılıyor.")
        self._inproc_acquired = True
        try:
            runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
            info = runtime.stat()
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise PermissionError("Masaüstü oturumu çalışma dizini güvenilir değil.")
            fd = os.open(runtime / "jarvis-desktop-input.lock",
                         os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise PermissionError("Masaüstü girdi kilidi güvenilir değil.")
                deadline = time.monotonic() + self.wait_seconds
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError as exc:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            if not self.wait_seconds:
                                raise
                            raise BlockingIOError("Masaüstü girdi oturumunun bitmesi bekleniyor.") from exc
                        time.sleep(min(remaining, 0.05))
            except BaseException:
                os.close(fd)
                raise
            self.fd = fd
            _input_thread.active = True
            return self
        except BaseException:
            if self._inproc_acquired:
                self._inproc_acquired = False
                _inproc_input_lock.release()
            raise

    def __exit__(self, *_):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
            _input_thread.active = False
        if self._inproc_acquired:
            self._inproc_acquired = False
            _inproc_input_lock.release()


def qt_editable_matches(node: dict, identity: str, original: str) -> bool:
    """Compare a complete AT-SPI readback of the same editable object."""
    text = node.get("text") or {}
    content = text.get("content")
    eligible = bool(
        identity and node.get("object_ref") == identity and node.get("supports_editable_text")
        and "password" not in str(node.get("role", "")).lower()
        and isinstance(content, str) and not text.get("truncated")
    )
    if not eligible:
        return False
    expected = original.replace("\r\n", "\n").replace("\u2029", "\n")
    actual = content.replace("\u2029", "\n")
    if actual == expected:
        return True
    if (actual == expected.strip() and expected != expected.strip()
            and text.get("character_count") in (len(expected), len(expected.encode("utf-16-le")) // 2)):
        # Upstream compact trees trim the text sample. Read this same object
        # without trimming when its reported length can include the whitespace.
        raw = _read_atspi_text(identity)
        return raw is not None and raw.replace("\u2029", "\n") == expected
    return False


def _read_atspi_text(identity: str) -> str | None:
    match = re.fullmatch(r"(:\d+(?:\.\d+)+)(/org/a11y/atspi/accessible/[A-Za-z0-9_/]+)", identity)
    if not match:
        return None
    env = {key: os.environ[key] for key in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "LANG")
           if key in os.environ}

    def call(*args):
        output = subprocess.check_output(["/usr/bin/gdbus", "call", *args], timeout=2,
                                         stderr=subprocess.DEVNULL, text=True, env=env)
        value, = ast.literal_eval(output)
        return value if isinstance(value, str) else None

    try:
        address = call("--session", "--dest", "org.a11y.Bus", "--object-path", "/org/a11y/bus",
                       "--method", "org.a11y.Bus.GetAddress")
        if not address or not address.startswith("unix:"):
            return None
        return call("--address", address, "--dest", match[1], "--object-path", match[2],
                    "--method", "org.a11y.atspi.Text.GetText", "--", "0", "-1")
    except (OSError, ValueError, SyntaxError, subprocess.SubprocessError):
        return None


def editable_readback_query(value: str) -> str:
    return next((line.strip()[:72] for line in value.splitlines() if line.strip()), "")
