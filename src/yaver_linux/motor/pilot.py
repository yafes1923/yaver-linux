"""Where the new engine meets a chat turn. It gets the turn first when it is switched on and the request is about the screen;
what it does not finish goes on in the first engine within the same turn, which is told what was already done."""
from __future__ import annotations

from collections.abc import Callable
import logging
import re
import threading

from .brain import ResponsesBrain
from .desk import GateDesk
from .engine import Engine, Result
from .ways import Ways

# Work on something that is open on the screen. A wrong yes costs one short model call (`pass`), a wrong no costs nothing new.
_PLACE = re.compile(r"\b(?:ekran|pencere|sekme|sayfa|site|forum|taray[ıi]c[ıi]|brave|firefox|chrome|uygulama|program|men[üu]|d[üu][ğg]me|"
                    r"buton|form|kutu|liste|video|youtube|hesap makine|kate|dolphin|konsole|ayarlar)\w*", re.I)
_WORK = re.compile(r"\b(?:a[çc]|t[ıi]kla|bas|yaz|gir|git|ge[çc]|kayd[ıi]r|ara|bul|doldur|se[çc]|haz[ıi]rla|[öo]nizle|kapat|oku|bak|izle|"
                   r"oynat|i[şs]aretle|kald[ıi]r|de[ğg]i[şs]tir|hesapla|topla|[çc][ıi]kar|[çc]arp|b[öo]l|yap|ekle|sil|d[üu]zelt|"
                   r"g[öo]nder|payla[şs]|durdur|ba[şs]lat|d[öo]n|ilerle|g[öo]ster)\w*", re.I)


def wants(request: str, goes_on: bool = False) -> bool:
    """goes_on: the turn before this one worked on the screen, so "open the second one" needs no word for the place."""
    text = str(request or "")
    return 4 < len(text) < 3000 and bool((goes_on or _PLACE.search(text)) and _WORK.search(text))


class Pilot:
    """One turn. Called on the provider's worker thread, before its first model request."""

    def __init__(self, runtime, request, token: int):
        self.runtime, self.request, self.token = runtime, request, token
        self.result: Result | None = None

    def __call__(self, provider, model: str, cancel: threading.Event, recorded: Callable[[dict], None]) -> Result:
        backend = self.runtime._agent.desktop_backend
        brain = ResponsesBrain(provider, model, "low", cancel, recorded=recorded)
        threading.Thread(target=self._warm, args=(brain,), daemon=True).start()
        desk = GateDesk(backend, self.runtime.mcp, self.token, cancel)
        try:
            engine = Engine(desk, brain, say=self.runtime.events._statusQueued.emit, earlier=self.request.earlier,
                            ways=self._ways())
            try:
                self.result = engine.run(self.request.raw_user_query or self.request.user_text)
            except Exception as exc:  # what was done stays done: the first engine must hear of it
                logging.getLogger(__name__).warning("motor v2: %s: %s", type(exc).__name__, exc)
                self.result = engine.result
                self.result.status, self.result.text = "failed", "Yeni kontrol motoru durdu."
            self.runtime.motor_chat = self.request.conversation_id if self.result.steps else ""
            if self.result.status in ("done", "ask") and self.result.steps:
                desk.observed(engine.runner.look() if engine.runner.stale else engine.runner.world)
            return self.result
        finally:
            brain.stop()

    def _ways(self) -> Ways | None:
        if not getattr(self.runtime._agent, "learning_allowed", lambda: True)():
            return None
        if getattr(self.runtime, "motor_ways", None) is None:
            self.runtime.motor_ways = Ways()
        return self.runtime.motor_ways

    @staticmethod
    def _warm(brain: ResponsesBrain) -> None:
        try:
            brain.warm()
        except OSError:
            pass  # the request itself reports it


def pilot_for(runtime, request, token: int) -> Pilot | None:
    from ..security import Mode
    agent = runtime._agent
    if getattr(agent, "control_engine", lambda: "v1")() != "v2" or request.mode is not Mode.ROOT:
        return None
    if not request.allow_screen_tools or request.scope != "chat" or (request.image_urls and not request.own_picture):
        return None
    if getattr(getattr(agent, "desktop_backend", None), "portal_session", None) is None:
        return None
    goes_on = bool(request.conversation_id) and getattr(runtime, "motor_chat", "") == request.conversation_id
    return Pilot(runtime, request, token) if wants(request.raw_user_query or request.user_text, goes_on) else None


def handover(result: Result) -> str:
    """What the first engine must know to go on."""
    if not result.steps:
        return ""
    return ("[BU TURDA ZATEN YAPILAN ADIMLAR — ekran bu adımlardan sonraki durumda, tekrarlama]\n" + "\n".join(result.steps[-14:])
            + (f"\nTakılınan yer: {result.text}" if result.text else ""))
