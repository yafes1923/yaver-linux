"""A door to the login store for a sandboxed provider program, and to nothing else on the session bus.

The whole bus would let a program inside the sandbox start programs outside of it. The proxy ends together with Yaver."""
from __future__ import annotations

import os
from pathlib import Path
import select
import shutil
import subprocess
import tempfile
import threading


class SecretBus:
    def __init__(self):
        self._lock = threading.Lock()
        self._proxy: subprocess.Popen | None = None
        self._folder: tempfile.TemporaryDirectory | None = None
        self._alive = -1  # our end of the pipe: closed with this process, and then the proxy stops

    @staticmethod
    def _program() -> str:
        from ..session import _yaver_root
        local = _yaver_root() / ".tools/bin/xdg-dbus-proxy"
        return shutil.which("xdg-dbus-proxy") or (str(local) if local.is_file() else "")

    def socket(self) -> Path | None:
        """None: there is no proxy, so the sandbox gets no bus at all."""
        with self._lock:
            if self._proxy is not None and self._proxy.poll() is None:
                return Path(self._folder.name) / "bus"
            self._close()
            program, address = self._program(), os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
            if not program or not address.startswith("unix:"):
                return None
            self._folder = tempfile.TemporaryDirectory(prefix="yaver-gizli-")
            path = Path(self._folder.name) / "bus"
            self._alive, theirs = os.pipe()
            try:
                self._proxy = subprocess.Popen(
                    [program, f"--fd={theirs}", address, str(path), "--filter", "--talk=org.freedesktop.secrets"],
                    pass_fds=[theirs], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass
            finally:
                os.close(theirs)
            ready = self._proxy is not None and bool(select.select([self._alive], [], [], 3.0)[0]) and os.read(self._alive, 1) != b""
            if ready and path.exists():
                return path
            self._close()
            return None

    def _close(self) -> None:
        if self._alive >= 0:
            os.close(self._alive)
            self._alive = -1
        if self._proxy is not None:
            self._proxy.terminate()
            try:
                self._proxy.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self._proxy.kill()
            self._proxy = None
        if self._folder is not None:
            self._folder.cleanup()
            self._folder = None

    def close(self) -> None:
        with self._lock:
            self._close()


SECRET_BUS = SecretBus()
