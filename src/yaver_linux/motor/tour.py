"""A live tour of an application: its sections, where it is, and what was already told. The user may break in at any moment, so the
place is kept here between turns and not in anybody's conversation. Nothing in here knows a particular application."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import time

KEEP_S = 1200.0  # a tour nobody spoke about for so long is over
_ASKS_RE = re.compile(r"\b(?:tan[ıi]t(?:[ıi]r|[ıi]m\s+(?:yap|tur)|sana|ır mısın)?|gezdir\w*|tur\s+(?:at|yap)\w*|"
                      r"(?:ekran|canl[ıi]|g[öo]ster)\w*\s+(?:[üu]zerinde\w*\s+)?anlat\w*)\b", re.I)
_WRITES_RE = re.compile(r"\b(?:yaz[ıi]s?[ıi]?|metin|metni|konu|g[öo]nderi|payla[şs][ıi]m|mesaj|e-?posta|video|sunum|afi[şs]|taslak)\w*", re.I)
_ENOUGH_RE = re.compile(r"^\s*(?:(?:tamam|peki|yaver|art[ıi]k|te[şs]ekk[üu]r(?:ler|\s+ederim)|sa[ğg]\s*ol)[\s,.!]*)*"
                        r"(?:yeter(?:li|\s+bu\s+kadar)?|bu\s+kadar(?:\s+yeter)?|bitir(?:elim)?|kapat(?:al[ıi]m)?|dur(?:dur)?|b[ıi]rak|gerek\s+(?:yok|kalmad[ıi]))"
                        r"[\s,.!]*(?:(?:te[şs]ekk[üu]r(?:ler|\s+ederim)|sa[ğg]\s*ol|art[ıi]k|yaver|tan[ıi]t[ıi]m[ıi]?)[\s,.!]*)*$", re.I)
_ABOUT_RE = re.compile(r"\b(?:b[öo]l[üu]m|[öo]nceki|sonraki|di[ğg]er|s[ıi]radaki|devam|geri|ba[şs]tan|tekrar|yeniden|uygulamal[ıi]|g[öo]ster|anlat|"
                       r"d[üu][ğg]me|buton|men[üu]|simge|ikon|sekme|ekran|pencere|bura|[şs]ura|nedir|ne\s+i[şs]e|nas[ıi]l\s+(?:kullan|[çc]al[ıi][şs]|yap))\w*|"
                       r"\b(?:bu|bunu?n?|[şs]u|[şs]unu?n?|ileri|atla|ge[çc]|tamam|evet)\b", re.I)

_BACK_RE = re.compile(r"\b(?:b[öo]l[üu]m|tan[ıi]t[ıi]m|uygulamal[ıi]|ba[şs]tan\s+anlat|(?:yeniden|tekrar)\s+(?:anlat|g[öo]ster|tan[ıi]t))\w*", re.I)

HOW = """THIS IS A LIVE TOUR. You show the user an application on the screen and talk; they may break in at any moment. More steps for it:
parts "A | B | C"     its 3 to 7 sections in the order you will show them, from what is really on the screen; once, when you first see the window
part 2                from here on you are in section 2
show 14 "…"           frames that place on the screen and says the sentence; nothing is pressed. Also show "words on it" "…", or
                      show @x,y "…" on an attached picture. The tour waits until it was heard, so just write the next step
If a section needs a click to appear, write only `part` and that click, then wait for the new screen and show it there.
Each section has 2 to 4 `show` lines of one or two short, natural sentences, and at least one `part` line before them. Say what a
thing is for and when it helps, not where it stands. Only what the screen shows or what you know for certain about this program. If a
section lies behind a menu or another page, open it with click or key, and close it again before the next one.
Change, save, send or delete nothing. Only when the user asks for a demonstration ("uygulamalı göster") do a small harmless example
of the present section with the usual steps, say with show what happened, and put it back.
Go through the sections one after the other without asking, until the last one is shown; then `done` with one closing sentence.
What the user says during the tour comes first: a question is answered at once from the screen (with one `show` if the thing is
visible), then `done` with a short offer to go on; do not go on with the tour by yourself after an answer. "Next", "back", "again" or the
name of a section: go there with `part` and carry on from there. If their words have nothing to do with the tour: pass."""


def asks_for_tour(request: str) -> bool:
    text = str(request or "")
    return bool(_ASKS_RE.search(text)) and not _WRITES_RE.search(text)


@dataclass
class Tour:
    chat: str
    request: str
    parts: list[str] = field(default_factory=list)
    now: int = 0  # the present section, counted from 1; 0: not begun
    told: dict[int, list[str]] = field(default_factory=dict)
    window: int = 0  # where it was told last
    cut: str = ""  # the sentence the user broke into
    bare: bool = False  # the present section was entered in this turn and nothing of it was shown yet
    at: float = field(default_factory=time.monotonic)
    over: bool = False  # ended by the user

    @property
    def finished(self) -> bool:
        return bool(self.parts) and len(self.parts) in self.told and not self.cut

    def open_for(self, chat: str, words: str) -> bool:
        """Do these words belong to it? Only then may the screen be read for them. A wrong yes costs one short question, answered `pass`."""
        idle = time.monotonic() - self.at
        if self.over or chat != self.chat or idle > KEEP_S or len(words) > 400:
            return False
        if self.finished and idle > 180:  # everything was told a while ago: "evet" or "bu" speaks of something else by now
            return bool(_BACK_RE.search(words))
        if _ENOUGH_RE.match(words) or _ABOUT_RE.search(words):
            return True
        named = {w[:6] for part in self.parts for w in re.findall(r"\w{4,}", part.casefold())}
        return any(w[:6] in named for w in re.findall(r"\w{4,}", words.casefold()))

    @staticmethod
    def enough(words: str) -> bool:
        return bool(_ENOUGH_RE.match(words))

    def plan(self, text: str) -> None:
        if not self.parts:
            self.parts = [p.strip()[:60] for p in re.split(r"\s*\|\s*|\n", text) if p.strip()][:9]

    def enter(self, number: int) -> str:
        """The title of the section that begins, "" if the tour was there already."""
        if not 1 <= number <= len(self.parts):
            raise ValueError(f"{number}. bölüm yok; bölümler: 1-{len(self.parts)}" if self.parts else "önce parts ile bölümleri yaz")
        if number != self.now:
            self.leave()
        begins, self.now = number != self.now or bool(self.cut), number
        if begins:
            self.told[number], self.bare = [], True
        return self.parts[number - 1] if begins else ""

    def leave(self) -> None:
        if self.bare:
            raise ValueError(f"{self.now}. bölüm açıldı ama anlatılmadı; önce ekrandaki yerlerini show ile göster")

    def say(self, text: str) -> None:
        self.at, self.cut, self.bare = time.monotonic(), text, False
        self.told.setdefault(self.now, []).append(text)

    def heard(self) -> None:
        self.at, self.cut = time.monotonic(), ""

    def prompt(self) -> str:
        lines = [f"The tour was asked for with: {self.request[:300]}"]
        for number, title in enumerate(self.parts, 1):
            told = self.told.get(number) or []
            state = ("HERE NOW" if number == self.now else "shown" if told else "not shown yet")
            lines.append(f"{number}. {title} [{state}]" + "".join(f"\n   - {t[:200]}" for t in (told if number == self.now else [])))
        if self.cut:
            lines.append(f"The user broke in while this was being said: {self.cut[:200]}")
        return "\n".join(lines) if self.parts else lines[0] + "\nIt has not begun: no sections yet."


def reading_s(text: str) -> float:
    """How long a sentence stays when nobody speaks it."""
    return min(14.0, max(1.8, .8 + len(text) / 17))
