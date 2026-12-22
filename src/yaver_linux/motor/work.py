"""The task in hand, kept between turns: what was asked, what the user said to it since, what was done, and where. A turn that belongs to
it goes on from there with a fresh look at the screen; no number and no place of the earlier screen is carried over."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import time

KEEP_S, DONE_S = 1200.0, 300.0
_GOES_ON_RE = re.compile(r"\b(?:devam|s[üu]rd[üu]r|kald[ıi][ğg][ıi]n\s+yer|(?:bir\s+)?[öo]nceki\s+(?:ad[ıi]m|sayfa|ekran|hal|yer|i[şs]|g[öo]rev)|geri\s+(?:al|d[öo]n|git|gel)|"
                         r"(?:tekrar|yeniden|bir\s+daha)\s+(?:dene|yap|a[çc])|ba[şs]tan)\w*", re.I)
_BACK_RE = re.compile(r"\b(?:(?:bir\s+)?[öo]nceki\s+(?:ad[ıi]m|sayfa|ekran|hal|yer)|geri\s+(?:al|d[öo]n))\w*", re.I)

HOW = """THE USER BROKE INTO THIS TASK. Their words come first:
- a question, also about something that has nothing to do with the task: answer it with say, from the screen or from what you know, and
  go on with the task in the same program
- a change: do it their way from here on; keep what is done unless they say otherwise
- "back", "undo": take back only the last step that changed something (ctrl+z, alt+Left, or its opposite), then done with what is there now
- "go on": continue behind the last step
- another job instead of this one: leave the task and do that; if that job needs no screen, only pass
What you say is in the chat at once: do not repeat it in done, and tell in done only what became of the task. Steps that ran are not repeated. The screen below is as it is now; the user may have changed it meanwhile."""


@dataclass
class Work:
    chat: str
    request: str
    said: list[str] = field(default_factory=list)  # what the user said to it later, in order
    told: list[str] = field(default_factory=list)  # answers given in between; they are in the chat already
    steps: list[str] = field(default_factory=list)  # filled while it runs
    refusals: list[str] = field(default_factory=list)
    window: int = 0
    desktop: tuple[dict, int] | None = None  # the windows and the one in front when it was last worked on
    state: str = "runs"  # runs | cut (words of the user came) | stopped | done
    at: float = field(default_factory=time.monotonic)

    def cut(self) -> None:
        """New words came while it ran."""
        if self.state == "runs":
            self.state, self.at = "cut", time.monotonic()

    def ended(self, status: str, taken: bool = False) -> None:
        """taken: the user took the mouse or the keyboard, most often to say something."""
        self.at = time.monotonic()
        if status == "stopped" and taken:
            self.state = "cut"
        elif self.state != "cut":
            self.state = "done" if status == "done" else "stopped"

    def open_for(self, chat: str, words: str) -> bool:
        """Do these words belong to it? Right after they cut it short every word does; later only what speaks of going on or back."""
        idle = time.monotonic() - self.at
        if chat != self.chat or not self.steps or len(words) > 2000:
            return False
        if self.state == "cut":
            return idle < 45 or bool(_GOES_ON_RE.search(words)) and idle < KEEP_S and len(words) < 400
        if self.state == "done":
            return idle < DONE_S and len(words) < 160 and bool(_BACK_RE.search(words))
        return self.state == "stopped" and idle < KEEP_S and len(words) < 400 and bool(_GOES_ON_RE.search(words))

    def goes_on(self, words: str) -> "Work":
        """The same task in a new turn."""
        self.said, self.state, self.at = [*self.said, words][-8:], "runs", time.monotonic()
        return self

    def prompt(self) -> str:
        lines = [HOW, f"THE TASK\n{self.request[:1500]}"]
        if self.said[:-1]:
            lines.append("WHAT THE USER SAID TO IT EARLIER\n" + "\n".join(f"- {w[:400]}" for w in self.said[:-1]))
        return "\n\n".join([*lines, f"THE USER SAYS NOW\n{self.said[-1]}"])
