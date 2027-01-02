"""The stage of the Yaver page: what the current request is doing, and its answer laid out as cards.

Two scenes. "live": one row per step that really started, and the window Yaver works in (page, command output or
screen picture). "answer": the finished reply cut into a headline, tiles, charts, files and sources. Nothing is made
up: a step without a reported result is never shown as done, a bar is drawn only for a percentage that is written in the value, and
every line of the reply is shown. Pictures stay in memory and go away with the scene."""
from __future__ import annotations

import re
import time
from typing import Any

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .message_model import MessageModel

WAITING = frozenset(("Yanıt bekleniyor", "Yanıtlanıyor", "streaming"))
FAILED = frozenset(("Tamamlanamadı",))
LEAVE_MS = 260          # the old scene fades before the new one comes in
MAX_STEPS = 60
STEP_STATUS = {"running": "in_progress", "done": "completed", "failed": "failed", "denied": "denied"}
MAX_OUTPUT = 6000
MAX_PICTURE = 6_000_000

_TOPIC_OF = {
    "web": "web", "browser": "web", "research": "web", "weather": "web",
    "files": "files", "archive": "files", "documents": "files", "convert": "files", "office": "files", "workspace": "files",
    "desktop": "desktop", "interaction": "desktop", "clipboard": "desktop", "kde": "desktop", "media": "desktop", "video": "desktop",
    "guardian": "security", "security": "security",
    "system": "system", "admin": "system", "packages": "system", "yaver": "system",
}
_GLYPH_OF = {"web": "globe", "files": "file", "desktop": "screen", "security": "shield", "system": "gauge"}

_TONE_MARKS = {
    "✅": "success", "✔": "success", "🟢": "success", "☑": "success",
    "⚠": "warning", "🟡": "warning", "🟠": "warning",
    "❌": "danger", "✖": "danger", "🔴": "danger", "🚨": "danger", "⛔": "danger",
    "ℹ": "info", "💡": "info", "🔵": "info",
}
_MARK = re.compile(r"^\s*([%s])\ufe0f?\s*" % "".join(_TONE_MARKS))
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_BULLET = re.compile(r"^(\s*)(?:[-*•]|(\d{1,2})[.)])\s+(.+)$")
# "**Disk:** dolu", "**Disk**: dolu", "**Disk** – dolu"
_TITLED = re.compile(r"^\*\*(.+?)\*\*\s*(?:[:–—-]\s*)?(.*)$", re.S)
_PERCENT = re.compile(r"(?<![\d.,])%\s?(\d{1,3}(?:[.,]\d+)?)(?![\d])|(?<![\d.,])(\d{1,3}(?:[.,]\d+)?)\s?%|yüzde\s(\d{1,3}(?:[.,]\d+)?)")
_MORE = re.compile(r"<details>\s*<summary>(.*?)</summary>(.*?)</details>", re.S | re.I)
_SENTENCE = re.compile(r"(?<=[.!?…])\s+(?=[A-ZÇĞİÖŞÜ0-9*\"“])")
MAX_HEADLINE = 180
MAX_TILE = 260


def topic_of(capability: str) -> str:
    return _TOPIC_OF.get(str(capability or "").partition(".")[0], "")


def _tone(text: str) -> tuple[str, str]:
    found = _MARK.match(text)
    return (_TONE_MARKS[found.group(1)], text[found.end():]) if found else ("", text)


def _heading_tone(title: str) -> str:
    low = title.replace("İ", "i").replace("I", "ı").lower()
    if "kritik" in low:
        return "danger"
    if "risk" in low or "uyarı" in low:
        return "warning"
    return ""


def percent_in(value: str) -> float:
    """The one percentage written in the value as 0..1; -1 when there is none or more than one."""
    found = _PERCENT.findall(value)
    if len(found) != 1:
        return -1.0
    number = float(next(part for part in found[0] if part).replace(",", "."))
    return number / 100 if 0 <= number <= 100 else -1.0


def _tile(text: str, number: str = "") -> dict[str, Any]:
    tone, text = _tone(text.strip())
    found = _TITLED.match(text)
    title, value = (found.group(1).strip().rstrip(":"), found.group(2).strip()) if found else ("", text)
    if not tone:
        tone, title = _tone(title)
    return {"title": title, "value": value, "tone": tone, "number": number, "ratio": percent_in(value)}


def _markdown_cards(text: str) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    prose: list[str] = []
    items: list[tuple[str, str]] = []  # (number, text) of the running list

    def end_prose() -> None:
        body = "\n".join(prose).strip()
        prose.clear()
        if body:
            cards.append({"kind": "prose", "text": body})

    def end_list() -> None:
        if not items:
            return
        # A list is laid out as tiles when every entry is short; a long or single one reads better as text.
        if len(items) > 1 and all("\n" not in t and len(t) <= MAX_TILE for _, t in items):
            cards.append({"kind": "tiles", "tiles": [_tile(t, n) for n, t in items]})
        else:
            cards.append({"kind": "prose", "text": "\n".join(f"{n + '.' if n else '-'} {t}" for n, t in items)})
        items.clear()

    for line in text.splitlines():
        heading, bullet = _HEADING.match(line), _BULLET.match(line)
        if heading:
            end_list(); end_prose()
            tone, title = _tone(heading.group(1))
            title = title.replace("**", "").strip()
            cards.append({"kind": "section", "title": title, "tone": tone or _heading_tone(title)})
        elif bullet and not (bullet.group(1) and items):
            end_prose()
            items.append((bullet.group(2) or "", bullet.group(3).strip()))
        elif items and line.strip() and line[:1] in (" ", "\t"):
            number, before = items[-1]
            items[-1] = (number, before + "\n  " + line.strip())  # nested or wrapped: kept under its entry
        elif not line.strip():
            if prose:
                prose.append("")
        else:
            end_list()
            prose.append(line)
    end_list(); end_prose()
    return cards


def _split_headline(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The opening sentence becomes the large line on top; the rest of that text stays below it."""
    if not cards or cards[0]["kind"] != "prose":
        return cards
    text = cards[0]["text"]
    first, _, rest = text.partition("\n")
    if first.lstrip()[:1] in ("-", ">", "|", "`", "<") or "](" in first or "`" in first:
        return cards
    parts = _SENTENCE.split(first.strip(), maxsplit=1)
    if len(parts[0]) > MAX_HEADLINE:
        return cards
    left = "\n".join(p for p in ((parts[1] if len(parts) > 1 else ""), rest.strip("\n")) if p.strip())
    tone, head = _tone(parts[0])
    if head.count("**") % 2:
        return cards
    out = [{"kind": "headline", "text": head.replace("**", ""), "tone": tone}]
    if left.strip():
        out.append({"kind": "prose", "text": left})
    return out + cards[1:]


def answer_cards(text: str, *, theme: str = "obsidian") -> list[dict[str, Any]]:
    """A finished reply as stage cards, in the order it was written."""
    from .rich_content import parse_rich_blocks

    more = [{"kind": "more", "title": re.sub(r"<[^>]+>", "", m.group(1)).strip() or "Ayrıntılar", "text": m.group(2).strip()}
            for m in _MORE.finditer(text) if m.group(2).strip()]
    text = _MORE.sub("", text)
    cards: list[dict[str, Any]] = []
    for block in parse_rich_blocks(text, show_sources=False, theme=theme):
        kind = block.get("type") or ("code" if block.get("code") else "markdown")
        if kind == "markdown":
            cards += _markdown_cards(str(block.get("text") or ""))
        elif kind in ("card", "system") and block.get("items"):
            head = {"kind": "section", "title": block.get("title") or "", "detail": block.get("subtitle") or "",
                    "badge": block.get("badge") or "", "tone": block.get("tone") or ""}
            if cards and cards[-1]["kind"] == "section":  # a heading right above: one line, not two
                above = cards.pop()
                head.update(title=above["title"], tone=above["tone"] or head["tone"],
                            detail=" · ".join(t for t in (head["title"], head["detail"]) if t and t != above["title"]))
            cards.append(head)
            cards.append({"kind": "tiles", "tiles": [
                {"title": i.get("label") or "", "value": i.get("value") or "", "detail": i.get("detail") or "", "number": "",
                 "tone": "" if i.get("tone") == "neutral" else i.get("tone") or "",
                 "ratio": i["ratio"] if "ratio" in i else percent_in(str(i.get("value") or ""))}
                for i in block["items"]]})
            if block.get("summary"):
                cards.append({"kind": "prose", "text": block["summary"]})
        else:
            cards.append({"kind": "block", "block": block})
    return _split_headline(cards) + more


def _message_cards(message: dict[str, Any], theme: str) -> list[dict[str, Any]]:
    text = str(message.get("shownText") or message.get("text") or "")
    cards = answer_cards(text, theme=theme)
    if message.get("status") in FAILED:
        cards = [dict(c, tone="danger") if i == 0 and c["kind"] == "headline" else c for i, c in enumerate(cards)]
    if message.get("weatherCard") and "-weather" not in text:
        cards.append({"kind": "block", "block": dict(message["weatherCard"], type="weather")})
    if message.get("disks"):
        cards.append({"kind": "disks", "disks": list(message["disks"])})
    for key in ("files", "images"):
        if message.get(key):
            cards.append({"kind": key, key: list(message[key])})
    return cards


def _message_topics(message: dict[str, Any]) -> list[str]:
    return [topic for topic, keys in (("web", ("sources", "searchProvider", "weatherCard", "weather")),
                                      ("files", ("files",)), ("system", ("disks",)))
            if any(message.get(k) for k in keys)]


def window_of(capability: str, data: dict[str, Any]) -> dict[str, Any] | None:
    """What a finished tool has to show as a window: a picture, a page or the output of a command."""
    picture = str(data.get("image_data_url") or "")
    if not picture.startswith("data:image/") or len(picture) > MAX_PICTURE:
        picture = ""
    area = str(capability or "").partition(".")[0]
    if area == "browser" and (picture or data.get("url")):
        return {"app": "browser", "title": str(data.get("title") or "")[:160], "address": str(data.get("url") or "")[:400],
                "image": picture, "text": ""}
    if data.get("command") and "output" in data:
        return {"app": "terminal", "title": "Terminal", "address": str(data["command"])[:400], "image": "",
                "text": str(data.get("output") or "")[-MAX_OUTPUT:], "exitCode": data.get("exit_code")}
    if picture:
        return {"app": "screen", "title": str(data.get("window_title") or data.get("title") or "Ekran")[:160], "address": "",
                "image": picture, "text": ""}
    return None


class Stage(QObject):
    """Follows the controller's messages and tool results; the page only draws what is here."""

    changed = Signal()
    ticked = Signal()
    _engineStep = Signal(str)  # the engine reports from its own thread

    def __init__(self, controller: Any, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._c = controller
        self._cards, self._steps = MessageModel(self), MessageModel(self)
        self._step_rows: list[dict[str, Any]] = []
        self._next: list[dict[str, Any]] = []
        self._scene, self._question, self._topics = "", "", []
        self._window: dict[str, Any] = {}
        self._leaving = False
        self._progress = ""
        self._place = self._where()
        self._began = 0.0
        self._running = False       # the request is being worked on; the chat follows its steps even when the stage is closed
        self._plan: list[dict[str, str]] = []
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self.ticked)
        self._swap = QTimer(self)
        self._swap.setSingleShot(True)
        self._swap.timeout.connect(self._enter)
        self._engineStep.connect(self._add_engine_step)
        controller.messagesChanged.connect(self._read)

    # --- following the conversation
    def _messages(self) -> list[dict[str, Any]]:
        return list(getattr(self._c, "messages", None) or [])

    def _where(self) -> tuple[str, int]:
        return (str(getattr(self._c, "_conversation_id", "") or ""), sum(m.get("role") == "user" for m in self._messages()))

    @Slot()
    def _read(self) -> None:
        place = self._where()
        if place != self._place:
            (chat, count), (old_chat, old_count) = place, self._place
            self._place = place
            asked = count == old_count + 1 if chat == old_chat else count == 1 and bool(getattr(self._c, "busy", False))
            if not asked:  # another conversation was opened, or messages were removed
                self._reset()
                return
            self._begin()
        messages = self._messages()
        last = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
        reply = next((m for m in reversed(messages[last + 1:]) if m.get("role") == "assistant"), None)
        if reply is None:
            return
        waiting = reply.get("status") in WAITING
        if waiting:
            self._run(True)
        elif str(reply.get("text") or "").strip() or not getattr(self._c, "busy", False):
            self._run(False)
        if self._scene:
            self._light(_message_topics(reply))
        if waiting:
            if self._scene == "answer":  # the same request goes on (another round, a continued task)
                self._show("live", [])
            self._note_progress(str(reply.get("progressText") or ""))
            return
        if self._scene and str(reply.get("text") or "").strip():
            self._finish(reply)

    def _run(self, on: bool) -> None:
        if on == self._running:
            return
        self._running = on
        if on:
            self._clock.start()
        else:
            self._clock.stop()
            for row in self._step_rows:
                if row["state"] == "running":
                    row["state"] = "unknown"
            self._steps.sync(self._step_rows)
        self.changed.emit()

    def _begin(self) -> None:
        user = next((m for m in reversed(self._messages()) if m.get("role") == "user"), {})
        self._question = str(user.get("text") or "").strip()[:300]
        self._step_rows, self._topics, self._window, self._progress, self._plan = [], [], {}, "", []
        self._began = time.monotonic()
        self._steps.sync([])
        self._show("live", [])

    def _reset(self) -> None:
        self._run(False)
        self._step_rows, self._progress, self._plan, self._began = [], "", [], 0.0
        self._steps.sync([])
        self._close()

    def _close(self) -> None:
        self._swap.stop()
        self._scene, self._question, self._topics, self._leaving = "", "", [], False
        self._window, self._next = {}, []
        self._cards.sync([])
        self.changed.emit()

    # --- steps
    def _note_progress(self, text: str) -> None:
        text = text.strip()
        if not text or text == self._progress or text.startswith(("Yanıt hazırlanıyor", "Onay bekleniyor")):
            return
        self._progress = text
        self._add_step(text, "running")

    def _add_step(self, title: str, state: str) -> None:
        for row in self._step_rows:
            if row["state"] == "running":
                row["state"] = "unknown"  # another one started and nothing was reported about this one
        self._step_rows = (self._step_rows + [{"title": title.strip(" .…"), "state": state, "detail": "", "glyph": "pulse",
                                               "ms": 0}])[-MAX_STEPS:]
        self._steps.sync(self._step_rows)
        self.changed.emit()

    def tool_executed(self, record: Any) -> None:
        """One finished tool call (`RuntimeToolRecord`)."""
        if not (self._scene or self._running):
            return
        name = str(getattr(record, "capability", "") or "")
        data = getattr(record, "data", None)
        data = data if isinstance(data, dict) else {}
        if name == "task.update_plan" and getattr(record, "ok", False) and isinstance(data.get("steps"), list):
            # The plan is shown itself; writing it down is not a step of the work.
            self._plan = [{"title": str(s.get("step") or "")[:160], "status": str(s.get("status") or "pending")}
                          for s in data["steps"] if isinstance(s, dict) and s.get("step")]
            self._step_rows = [r for r in self._step_rows if r["state"] != "running"]
            self._progress = ""
            self._steps.sync(self._step_rows)
            self.changed.emit()
            return
        topic = topic_of(name)
        state = "denied" if getattr(record, "denied", False) else "done" if getattr(record, "ok", False) else "failed"
        row = next((r for r in reversed(self._step_rows) if r["state"] == "running"), None)
        if row is None:
            self._add_step(str(getattr(record, "summary_tr", "") or name).splitlines()[0][:140], "running")
            row = self._step_rows[-1]
        row.update(state=state, ms=int(getattr(record, "elapsed_ms", 0) or 0), glyph=_GLYPH_OF.get(topic, "pulse"),
                   detail="" if state == "done" else str(getattr(record, "summary_tr", "") or "").splitlines()[0][:200]
                   if getattr(record, "summary_tr", "") else "")
        self._progress = ""
        self._steps.sync(self._step_rows)
        if not self._scene:
            self.changed.emit()
            return
        window = window_of(name, data)
        if window is not None:
            if window["app"] == self._window.get("app") == "browser" and not window["image"] and window["address"] == self._window["address"]:
                window["image"] = self._window["image"]  # the same page, read without a new picture
            self._window = window
        self._light([topic] if topic else [])
        self.changed.emit()

    def engine_step(self, step: dict[str, Any]) -> None:
        """A step of the desktop engine; called from the engine's reader thread."""
        from .agent.desktop_engine import format_step_turkish
        self._engineStep.emit(format_step_turkish(step))

    @Slot(str)
    def _add_engine_step(self, text: str) -> None:
        if text and (self._scene == "live" or self._running and not self._scene):
            if self._scene:
                self._light(["desktop"])
            self._add_step(text, "ran")  # the engine tells that a step ended, not whether it worked

    def _light(self, topics: list[str]) -> None:
        new = [t for t in topics if t not in self._topics]
        if new:
            self._topics = self._topics + new
            self.changed.emit()

    # --- scenes
    def _finish(self, reply: dict[str, Any]) -> None:
        cards = _message_cards(reply, str(getattr(self._c, "themeName", "") or "obsidian"))
        sources = []
        if hasattr(self._c, "messageSources"):
            sources = [{"title": str(s.get("title") or s.get("domain") or s.get("url") or ""), "domain": str(s.get("domain") or ""),
                        "url": str(s.get("url") or "")} for s in self._c.messageSources(reply) or [] if s.get("url")]
        if sources:
            cards.append({"kind": "sources", "sources": sources})
        if self._window:
            # Beside a short reply the window is the answer; after a long one it is the evidence and comes last.
            head = int(bool(cards) and cards[0]["kind"] == "headline")
            place = head if len(cards) - head - bool(sources) <= 1 else len(cards) - bool(sources)
            cards.insert(place, {"kind": "window", "window": dict(self._window)})
        self._show("answer", cards)

    def _show(self, scene: str, cards: list[dict[str, Any]]) -> None:
        if scene == self._scene and not self._leaving:
            self._cards.sync(cards)  # the same scene with newer content: what is there stays in place
            return
        first = not self._scene
        self._scene, self._next = scene, cards
        if first or bool(getattr(self._c, "reducedMotion", False)):
            self._enter()
            return
        self._leaving = True
        self._swap.start(LEAVE_MS)
        self.changed.emit()

    @Slot()
    def _enter(self) -> None:
        self._swap.stop()
        self._leaving = False
        self._cards.sync([])  # new delegates, so every card comes in
        self._cards.sync(self._next)
        self.changed.emit()

    @Slot()
    def dismiss(self) -> None:
        """Back to the resting page. A running task goes on; the next request opens the stage again."""
        if self._running:
            self._close()
        else:
            self._reset()

    @Property(bool, notify=changed)
    def running(self) -> bool: return self._running
    @Property(bool, notify=changed)
    def planned(self) -> bool: return bool(self._plan)
    @Property("QVariantList", notify=changed)
    def progress(self) -> list[dict[str, str]]:
        """The plan the model keeps, and without one the steps that really started; only a plan has a known length."""
        return self._plan or [{"title": r["title"], "status": STEP_STATUS.get(r["state"], "")} for r in self._step_rows]
    @Property(int, notify=ticked)
    def elapsedSeconds(self) -> int: return int(time.monotonic() - self._began) if self._running and self._began else -1
    @Property(bool, notify=changed)
    def active(self) -> bool: return bool(self._scene)
    @Property(str, notify=changed)
    def scene(self) -> str: return self._scene
    @Property(bool, notify=changed)
    def leaving(self) -> bool: return self._leaving
    @Property(str, notify=changed)
    def question(self) -> str: return self._question
    @Property("QVariantList", notify=changed)
    def topics(self) -> list[str]: return self._topics
    @Property("QVariantMap", notify=changed)
    def window(self) -> dict[str, Any]: return self._window
    @Property(int, notify=changed)
    def stepCount(self) -> int: return len(self._step_rows)
    @Property(QObject, constant=True)
    def cards(self) -> QObject: return self._cards
    @Property(QObject, constant=True)
    def steps(self) -> QObject: return self._steps
