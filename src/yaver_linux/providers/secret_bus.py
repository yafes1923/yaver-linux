"""A door to its own login for a sandboxed provider program, and to nothing else on the session bus.

The whole bus would let a program inside the sandbox start programs outside of it. The whole login store would hand it every
password of the owner: that service knows no owners of entries. So the program may look for entries (it gets addresses, no
contents) and store its own, but read, change and delete only the one that holds its login. The proxy ends together with Yaver."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import tempfile
import threading


_NAME, _ROOT, _API = "org.freedesktop.secrets", "/org/freedesktop/secrets", "org.freedesktop.Secret"
# What `agy` itself asks the store for: up to 1.6.6 (seen on a private bus with an empty home, 2026-12-25) and since 1.6.7.
# Whole names only: the service name alone could also match an entry of another program.
_LOGINS = tuple({"service": "gemini", "username": name} for name in ("antigravity", "antigravity-unified"))
_ITEM = re.compile(rf"{_ROOT}/collection/\w+/\w+")
_OPEN = (f"{_API}.Service.OpenSession@{_ROOT}", f"{_API}.Service.Unlock@{_ROOT}", f"org.freedesktop.DBus.Properties.Get@{_ROOT}",
         *(f"{_API}.Collection.{call}@{_ROOT}/{place}/*" for call in ("SearchItems", "CreateItem") for place in ("collection", "aliases")),
         f"{_API}.Session.Close@{_ROOT}/session/*", f"{_API}.Prompt.*@{_ROOT}/prompt/*")


def rules(items: tuple[str, ...]) -> list[str]:
    own = [f"{_API}.Item.{call}@{item}" for item in items for call in ("GetSecret", "SetSecret", "Delete")]
    return ["--filter", *(f"--call={_NAME}={rule}" for rule in (*_OPEN, *own)), f"--broadcast={_NAME}={_API}.Prompt.Completed@{_ROOT}/prompt/*"]


def login_items(address: str) -> tuple[str, ...]:
    """Where the program's login stands in the store. Asks for addresses only; without an answer nothing can be read."""
    busctl = Path("/usr/bin/busctl")
    if not busctl.is_file():
        return ()
    items: set[str] = set()
    for login in _LOGINS:
        pairs = [text for pair in login.items() for text in pair]
        try:
            answer = subprocess.run([str(busctl), f"--address={address}", "--json=short", "--timeout=3", "call", _NAME, _ROOT, f"{_API}.Service",
                                     "SearchItems", "a{ss}", str(len(login)), *pairs], capture_output=True, text=True, timeout=5, check=False)
            found = json.loads(answer.stdout)["data"] if answer.returncode == 0 else []
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            continue
        items.update(item for part in (found if isinstance(found, list) else []) if isinstance(part, list)
                     for item in part if isinstance(item, str) and _ITEM.fullmatch(item))
    return tuple(sorted(items))


class SecretBus:
    def __init__(self):
        self._items: tuple[str, ...] = ()
        self._former: list[tuple] = []  # doors still used by programs that started before the login moved
        self._lock = threading.Lock()
        self._proxy: subprocess.Popen | None = None
        self._folder: tempfile.TemporaryDirectory | None = None
        self._alive = -1  # our end of the pipe: closed with this process, and then the proxy stops

    @staticmethod
    def _program() -> str:
        from ..paths import project_root
        local = project_root() / ".tools/bin/xdg-dbus-proxy"
        return shutil.which("xdg-dbus-proxy") or (str(local) if local.is_file() else "")

    def socket(self) -> Path | None:
        """None: there is no proxy, so the sandbox gets no bus at all."""
        with self._lock:
            program, address = self._program(), os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
            alive = self._proxy is not None and self._proxy.poll() is None
            if not program or not address.startswith("unix:"):
                if not alive:
                    self._close()
                return Path(self._folder.name) / "bus" if alive else None
            items = login_items(address)
            if alive and (items == self._items or not items):
                return Path(self._folder.name) / "bus"
            if alive:  # signed in since: the entry is new, and the running program keeps the door it has
                self._former.append((self._proxy, self._folder, self._alive))
                self._proxy, self._folder, self._alive = None, None, -1
            self._close()
            self._items = items
            self._folder = tempfile.TemporaryDirectory(prefix="yaver-gizli-")
            path = Path(self._folder.name) / "bus"
            self._alive, theirs = os.pipe()
            try:
                self._proxy = subprocess.Popen(
                    [program, f"--fd={theirs}", address, str(path), *rules(items)],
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
            while self._former:
                self._proxy, self._folder, self._alive = self._former.pop()
                self._close()


SECRET_BUS = SecretBus()
