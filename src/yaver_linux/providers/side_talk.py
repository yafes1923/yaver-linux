"""A second conversation on the connection a subscription provider already holds. Its answers go to one waiting worker thread and
never into the chat; whatever the other side asks for in it (shell, files, permissions) is refused."""
from __future__ import annotations

import queue
import threading
from typing import Any
import weakref

from PySide6.QtCore import QObject, Qt, Signal


LEFT_KEPT = 32


class SideTalk(QObject):
    _wanted = Signal(str, object, object)

    def __init__(self, provider):
        super().__init__(provider)
        self._provider = weakref.ref(provider)  # two Qt objects that hold each other are freed by whichever thread collects garbage
        self.acp = not hasattr(provider, "_threads")
        self._jobs: dict[int, queue.Queue] = {}
        self._talks: dict[str, queue.Queue] = {}  # session or thread id -> who listens
        self._open: set[str] = set()  # asked something and not answered yet
        self._lock = threading.Lock()
        self.spare: tuple[str, queue.Queue] | None = None  # (model, its answer): opened ahead, so the next question does not wait
        self._wanted.connect(self._send, Qt.ConnectionType.QueuedConnection)

    @property
    def provider(self):
        return self._provider()

    # ---- from the worker thread
    @property
    def alive(self) -> bool:
        provider = self.provider
        return bool(provider is not None and provider.ready and provider.authenticated)

    def ask(self, method: str, params: dict[str, Any]) -> queue.Queue:
        """The raw answer ({"result": …} or {"error": …}) arrives in this queue."""
        answer: queue.Queue = queue.Queue()
        self._hand_over(method, params, answer)
        return answer

    def tell(self, method: str, params: dict[str, Any]) -> None:
        self._hand_over(method, params, None)

    def _hand_over(self, method: str, params: dict[str, Any], answer: queue.Queue | None) -> None:
        try:
            self._wanted.emit(method, params, answer)
        except RuntimeError:  # Yaver is closing or changed the provider: Qt has already let go of this object
            if answer is not None:
                answer.put({"error": {"message": "connection closed"}})

    def listen(self, talk: str) -> queue.Queue:
        with self._lock:
            self._open.add(talk)
            return self._talks.setdefault(talk, queue.Queue())

    def leave(self, talk: str) -> None:
        """What still arrives for it is dropped."""
        with self._lock:
            self._talks.pop(talk, None)
            self._talks[talk] = queue.Queue(maxsize=1)
            for old in [t for t in self._talks if t not in self._open][:-LEFT_KEPT]:
                del self._talks[old]  # nothing arrives any more for one left so long ago
            self._open.discard(talk)

    # ---- on the provider's thread
    def _send(self, method: str, params: dict[str, Any], answer: queue.Queue | None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0"} if self.acp else {}
        if answer is not None:
            self.provider.sequence += 1
            message["id"] = self.provider.sequence
            self._jobs[message["id"]] = answer
        self.provider._write({**message, "method": method, "params": params})

    def takes(self, data: dict[str, Any]) -> bool:
        """True: this message belongs to the side conversation and the chat must not see it."""
        params = data.get("params") if isinstance(data.get("params"), dict) else {}
        if "method" not in data:
            answer = self._jobs.pop(data.get("id"), None)
            if answer is None:
                return False
            result = data.get("result") if isinstance(data.get("result"), dict) else {}
            if talk := str(result.get("sessionId") or (result.get("thread") or {}).get("id") or ""):
                with self._lock:
                    self._talks.setdefault(talk, queue.Queue())  # its first event may be the very next line
            answer.put(data)
            return True
        talk = str(params.get("sessionId") or params.get("threadId") or params.get("conversationId") or "")
        with self._lock:
            listener = self._talks.get(talk)
            if listener is None and not talk and "id" in data and self._open:
                listener = queue.Queue()  # it does not say whose it is, and the chat asks nothing meanwhile: refused below
        if listener is None:
            return False
        if "id" in data:
            refusal = ({"result": {"outcome": {"outcome": "cancelled"}}} if data["method"] == "session/request_permission"
                       else {"error": {"code": -32601, "message": "Yaver security gate: unauthorized server request denied."}})
            self.provider._write({**({"jsonrpc": "2.0"} if self.acp else {}), "id": data["id"], **refusal})
            return True
        try:
            listener.put_nowait(data)
        except queue.Full:
            pass
        return True

    def forget(self) -> None:
        """The connection is gone, and every conversation on it."""
        self._jobs.clear()
        self.spare = None
        with self._lock:
            self._talks.clear()
            self._open.clear()


def side_talk(provider) -> SideTalk:
    """Call on the provider's own thread."""
    if getattr(provider, "side", None) is None:
        provider.side = SideTalk(provider)
    return provider.side
