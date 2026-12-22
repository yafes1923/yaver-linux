"""The model of a subscription (Codex app-server, Antigravity ACP) as the writer of programs: a fresh conversation without tools for
every question, on the connection Yaver already holds."""
from __future__ import annotations

from collections.abc import Iterator
import queue
import threading
import time
from typing import Any

from .brain import SYSTEM, BrainError, Call
from .program import PART_END

OPEN_S, SILENT_S = 20.0, 60.0


def _failure(message: str) -> BrainError:
    from ..providers.quota_state import classify_quota_text
    if classify_quota_text(message).kind == "quota":
        return BrainError("model_quota", "Abonelik kotası doldu.", message.strip())
    return BrainError("model_error", "Model yanıt veremedi.")


class SideBrain:
    def __init__(self, talk, model: str, cancel: threading.Event | None = None):
        self.talk, self.model = talk, model
        self.cancel = cancel or threading.Event()
        self.last = Call()
        self.fast, self.hard = "", False
        self._running = ("", "")  # talk id, turn id
        self._answer: queue.Queue = queue.Queue()

    def _opening(self, model: str) -> queue.Queue:
        if self.talk.acp:
            folder = getattr(self.talk.provider, "_workdir", None)
            return self.talk.ask("session/new", {"cwd": folder.name if folder else "/tmp", "mcpServers": []})
        return self.talk.ask("thread/start", {
            "cwd": "/workspace", "ephemeral": True, "sandbox": "read-only", "approvalPolicy": "on-request", "approvalsReviewer": "user",
            "dynamicTools": [], "selectedCapabilityRoots": [], "environments": [], "allowProviderModelFallback": False,
            "config": {"web_search": "disabled"}, "baseInstructions": SYSTEM, **({"model": model} if model else {})})

    def warm(self) -> None:
        model = self.fast or self.model
        if self.talk.spare is None or self.talk.spare[0] != model:
            opened = self._opening(model)
            self.talk.spare = model, self._with_model(opened, model) if self.talk.acp and model else opened

    def _with_model(self, opened: queue.Queue, model: str) -> queue.Queue:
        """The same answer, once the new conversation also has its model: that wait is over before the question comes."""
        ready: queue.Queue = queue.Queue()

        def work() -> None:
            try:
                data = opened.get(timeout=OPEN_S)
                result = data.get("result") or {}
                if (talk := result.get("sessionId")) and (result.get("models") or {}).get("currentModelId") != model:
                    chosen = self.talk.ask("session/set_model", {"sessionId": talk, "modelId": model}).get(timeout=OPEN_S)
                    data = chosen if "error" in chosen else {"result": {**result, "models": {"currentModelId": model}}}
                ready.put(data)
            except queue.Empty:
                pass  # the one who waits for it has a limit of its own
        threading.Thread(target=work, daemon=True).start()
        return ready

    def _wait(self, events: queue.Queue, seconds: float) -> dict[str, Any] | None:
        """None: stopped by the user."""
        until = time.monotonic() + seconds
        while not self.cancel.is_set():
            try:
                return events.get(timeout=.05)
            except queue.Empty:
                if not self.talk.alive:
                    raise BrainError("network", "Model bağlantısı kapandı.") from None
                if time.monotonic() > until:
                    raise BrainError("model_timeout", "Model zamanında yanıt vermedi.") from None
        return None

    def _result(self, answer: queue.Queue, seconds: float) -> dict[str, Any] | None:
        data = self._wait(answer, seconds)
        if data is not None and "error" in data:
            raise _failure(str((data["error"] or {}).get("message") or ""))
        return None if data is None else data.get("result") or {}

    def _open(self, model: str) -> str:
        spare, self.talk.spare = self.talk.spare, None
        opened = self._result(spare[1] if spare and spare[0] == model else self._opening(model), OPEN_S)
        if opened is None:
            return ""
        if self.talk.acp:
            talk = str(opened.get("sessionId") or "")
            if talk and model and (opened.get("models") or {}).get("currentModelId") != model:
                self._result(self.talk.ask("session/set_model", {"sessionId": talk, "modelId": model}), OPEN_S)
        else:
            thread = opened.get("thread") or {}
            talk = str(thread.get("id") or "") if thread.get("ephemeral") else ""
            if model and opened.get("model") not in (None, "", model):
                raise BrainError("model_error", "Sağlayıcı seçilenden farklı bir model açtı.")
        if not talk:
            raise BrainError("model_error", "Model oturumu açılamadı.")
        return talk

    def _put(self, talk: str, model: str, text: str, image) -> queue.Queue:
        if self.talk.acp:
            prompt: list[dict[str, Any]] = [{"type": "text", "text": f"{SYSTEM}\n\n{text}"}]
            if image:
                prompt.append({"type": "image", "mimeType": image[0], "data": image[1]})
            return self.talk.ask("session/prompt", {"sessionId": talk, "prompt": prompt})
        items: list[dict[str, Any]] = [{"type": "text", "text": text}]
        if image:
            items.append({"type": "image", "url": f"data:{image[0]};base64,{image[1]}"})
        return self.talk.ask("turn/start", {"threadId": talk, "input": items, "environments": [], "effort": "low",
                                            **({"model": model} if model else {})})

    def write(self, text: str, image: tuple[str, str] | None = None) -> Iterator[str]:
        model = self.model if self.hard or not self.fast else self.fast
        call = self.last = Call(model=model)
        started, talk, ended = time.monotonic(), "", False
        try:
            talk = self._open(model)
            if not talk or self.cancel.is_set():
                return
            events, answer = self.talk.listen(talk), self._put(talk, model, text, image)
            self._running, self._answer = (talk, ""), answer
            self.warm()  # the next question will need a fresh one
            until, held = time.monotonic() + SILENT_S, ""
            while not self.cancel.is_set():
                if not answer.empty():
                    done = self._result(answer, 1)  # ACP answers when the turn is over, Codex when it begins
                    if not self.talk.acp:
                        self._running = talk, str(((done or {}).get("turn") or {}).get("id") or "")
                    elif events.empty():
                        ended = True
                        break
                    else:
                        answer = queue.Queue()
                        answer.put({"result": done})
                try:
                    event = events.get(timeout=.03)
                except queue.Empty:
                    if not self.talk.alive:
                        raise BrainError("network", "Model bağlantısı kapandı.") from None
                    if time.monotonic() > until:
                        raise BrainError("model_timeout", "Model zamanında yanıt vermedi.") from None
                    continue
                until = time.monotonic() + SILENT_S
                part, ended = self._read(event, call)
                if part and self.talk.acp and (held or call.first_text_s is None):
                    held += part  # agy writes "quota reached" as if the model had said it
                    if held.lstrip().startswith("⚠") or not held.strip():
                        continue
                    part, held = held, ""
                if part:
                    if call.first_text_s is None and part != PART_END:
                        call.first_text_s = time.monotonic() - started
                    yield part
                if ended:
                    break
            if held.strip():
                raise _failure(held)
        finally:
            call.seconds = time.monotonic() - started
            if talk:
                if not ended:
                    self.stop()
                self.talk.leave(talk)
            self._running = "", ""

    def _read(self, event: dict[str, Any], call: Call) -> tuple[str, bool]:
        """The text in this event, and whether the answer is over."""
        method, params = str(event.get("method") or ""), event.get("params") or {}
        if method == "session/update":
            update = params.get("update") or {}
            if update.get("sessionUpdate") == "tool_call":
                raise BrainError("model_error", "Model bu oturumda izin verilmeyen bir araç kullanmaya çalıştı.")
            content = update.get("content") if update.get("sessionUpdate") == "agent_message_chunk" else None
            return (str(content.get("text") or "") if isinstance(content, dict) and content.get("type") == "text" else ""), False
        if method == "item/agentMessage/delta":
            return str(params.get("delta") or ""), False
        if method == "item/completed" and (params.get("item") or {}).get("type") == "agentMessage":
            return PART_END, False
        if method == "turn/started":
            self._running = self._running[0], str((params.get("turn") or {}).get("id") or self._running[1])
        elif method == "thread/tokenUsage/updated":
            last = (params.get("tokenUsage") or {}).get("last") or {}
            call.input_tokens, call.cached = int(last.get("inputTokens") or 0), int(last.get("cachedInputTokens") or 0)
            call.output_tokens = int(last.get("outputTokens") or 0)
        elif method == "error" and not params.get("willRetry"):
            raise _failure(str((params.get("error") or {}).get("message") or ""))
        elif method == "turn/completed":
            turn = params.get("turn") or {}
            if turn.get("status") == "failed":
                error = turn.get("error") or {}
                raise _failure(f"{error.get('codexErrorInfo') or ''} {error.get('message') or ''}")
            return "", True
        return "", False

    def stop(self) -> None:
        talk, turn = self._running
        self._running = "", ""
        if talk and self.talk.acp:
            self.talk.tell("session/cancel", {"sessionId": talk})
            return
        if talk and not turn:
            try:  # its number came with the answer to the question, which was not looked at yet
                turn = str(((self._answer.get(timeout=.3).get("result") or {}).get("turn") or {}).get("id") or "")
            except queue.Empty:
                pass
        if talk and turn:
            self.talk.ask("turn/interrupt", {"threadId": talk, "turnId": turn})
