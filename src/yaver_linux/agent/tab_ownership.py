"""Which browser tab in front is one Yaver opened, so that it closes its own and never the user's.

2026-12-22: after a finished search the model pressed a key that closed its tab; the user's private chat was behind it and
was read next. Nothing had checked whose tab a closing key would hit. The answer is "ours" only while every step since
the page was opened is accounted for; anything unclear counts as the user's tab."""
from __future__ import annotations

import re
import time

from .boundaries import FOLLOW_UP_MARK

BROWSER_RE = re.compile(r"(?i)brave|chrom|firefox|vivaldi|opera|microsoft-edge|librewolf|zen|falkon|epiphany|konqueror|waterfox|floorp")
_CLOSES_TAB = frozenset({"ctrl+w", "ctrl+f4"})
_CLOSES_ALL = frozenset({"ctrl+shift+w", "alt+f4", "ctrl+q", "ctrl+shift+q"})
_SWITCHES_RE = re.compile(r"(?:ctrl\+(?:shift\+)?(?:tab|pageup|pagedown|prior|next|pgup|pgdn|t|n)|(?:ctrl|alt)\+[0-9]|ctrl\+shift\+[ap])")
_ASKS_RE = re.compile(
    r"(?i)\b(?:sekme|tab|pencere|sayfa|taray[ıi]c[ıi]|browser|brave|firefox|chrom|site|video|forum|hepsini|bunu|onu|a[çc]t[ıi][ğg])\w*"
    r"[^.!?\n]{0,80}\b(?:kapat(?!ma(?:\b|y[ıi]n|dan)|m[ıi]yor)|sonland[ıi]r(?!ma))\w*")
# The user points at what is already open: then every tab may be the one that is meant.
_NAMES_OPEN_RE = re.compile(
    r"(?i)(?<!yeni )(?<!yeni bir )(?<!ayrı )(?<!ayrı bir )\bsekme|\btab(?:lar|da|daki|[ıi])?\b|\ba[çc][ıi]k\s+(?:olan\s+|duran\s+)?(?:sayfa|site|pencere|video|forum)|\b[öo]ndeki"
    r"|(?<!tam )\bekran(?![ıi]?\s+(?:kart|parla|koru|g[öo]r[üu]nt|payla|[çc][öo]z[üu]n|boyut|kapla|kilid))"
    r"|\bbu\s+(?:sayfa|site|video|yaz[ıi])|\b(?:sayfa|site|video|forum)\w*\s+a[çc][ıi]k\b|\bbakt[ıi][ğg][ıi]m")
_COUNT_RE = re.compile(r"^\(\d+\+?\)\s*")
_HOST_RE = re.compile(r"(?i)^(?:https?://)?((?:[^\W_][\w-]*\.)+[^\W\d_][\w-]+|localhost|\d{1,3}(?:\.\d{1,3}){3})(?::\d+)?(?:[/?#]|$)")
TAB_STRIP_PX = 46  # a click this close to the top edge of a browser window may switch or close a tab
ADDRESS_BAND = (40, 112)  # where the address stands below that edge, with or without a title bar; page text comes after it

NOT_OURS_TR = ("Öndeki sekmeyi Yaver açmadı veya kimin açtığı belli değil; kapatılmadı. Kullanıcı kapatmanı istemediyse açık bırak "
               "ve görevi bitir.")
OUTSIDE_TR = ("Önde bu göreve ait olmayan bir tarayıcı sekmesi var; içeriği okunmadı, görüntüsü alınmadı, girdi gönderilmedi. "
              "Göreve devam edeceksen sayfasını `desktop_open_url` ile aç; iş bittiyse yanıtı ver.")
STRIP_TR = ("Orada tarayıcının sekme şeridi var; tıklama kullanıcının bir sekmesini açabilir veya kapatabilir, gönderilmedi. Yeni sayfa "
            "için `desktop_open_url`, Yaver'in açtığı sekmeler arasında geçiş için ctrl+tab kullan.")
TREE_TR = ("Erişilebilirlik ağacı tarayıcının bütün pencerelerini gösterir; kullanıcının sekmeleri de okunacağı için kullanılmadı. Görevin "
           "sayfasını `desktop_capture_screen` veya `desktop_read_screen` ile oku.")
VEILED_TR = "(göreve ait olmayan tarayıcı sekmesi)"
CLOSED_TR = ("Yaver'in açtığı sekme kapandı (başlık değişti, doğrulandı). Şimdi önde kullanıcının kendi sayfası olabilir: istekte "
             "yoksa okuma, görüntüsünü alma; görev bittiyse yanıtı ver.")


def canonical(key: str) -> str:
    parts = [{"control": "ctrl"}.get(p, p) for p in re.sub(r"\s+", "", str(key or "").casefold()).replace("_", "").split("+")]
    order = {"ctrl": 0, "alt": 1, "shift": 2}
    return "+".join(sorted((p for p in parts if p in order), key=order.get) + [p for p in parts if p not in order])


def asks_to_close(request: str) -> bool:
    return bool(_ASKS_RE.search(str(request or "")))


def is_browser(window: dict) -> bool:
    return bool(BROWSER_RE.search(str(window.get("app_id") or window.get("wm_class") or "")))


def closes(key: str) -> str:
    k = canonical(key)
    return "tab" if k in _CLOSES_TAB else "all" if k in _CLOSES_ALL else ""


class OwnTab:
    SETTLE_S = 6.0  # a page Yaver opened or acted on gets its final title within this time

    def __init__(self) -> None:
        self._at: tuple[int, str] | None = None
        self._moved = 0.0
        self._by_input = False

    def opened(self, window_id, title: str) -> None:
        self._at = (window_id, str(title or "").strip()) if isinstance(window_id, int) and title else None
        self._moved, self._by_input = time.monotonic(), False

    def forget(self) -> None:
        self._at = None

    def acted(self, window: dict, *, key: str = "", click_y: float | None = None) -> None:
        """Yaver sent input to this window."""
        if self._at is None or window.get("window_id") != self._at[0]:
            return
        top = (window.get("bounds") or {}).get("y")
        if key and (closes(key) or _SWITCHES_RE.fullmatch(canonical(key))):
            self.forget()
        elif click_y is not None and (not isinstance(top, (int, float)) or click_y < top + TAB_STRIP_PX):
            self.forget()
        else:
            self._moved, self._by_input = time.monotonic(), True

    def seen(self, window_id, title: str) -> None:
        """A title that changes long after Yaver's last step was changed by someone else: maybe the user went to another tab.

        Right after opening, nothing notices the user at the keyboard yet: then the new title waits for its address."""
        title = str(title or "").strip()
        if self._at is None or window_id != self._at[0] or not title or title == self._at[1]:
            return
        if time.monotonic() - self._moved >= self.SETTLE_S:
            self._at = None
        elif self._by_input:
            self._at = (window_id, title)

    def confirmed(self, window_id, title: str) -> None:
        """The address bar shows the site that was just opened, so this is the page's final title."""
        if self._at is not None and self._at[0] == window_id and time.monotonic() - self._moved < self.SETTLE_S:
            self._at = (window_id, str(title or "").strip())

    def owns(self, window: dict) -> bool:
        return self._at is not None and self._at == (window.get("window_id"), str(window.get("title") or "").strip())


def names_open_tabs(request: str) -> bool:
    return bool(_NAMES_OPEN_RE.search(str(request or "")))


def host_in(lines: list[str]) -> str:
    """The site in a browser's address bar, from the words read there; "" when they name more than one."""
    found = {_site(m.group(1)) for line in lines if (m := _HOST_RE.match(re.sub(r"\s+", "", line)))}
    return found.pop() if len(found) == 1 else ""


def _site(host: str) -> str:
    host = str(host or "").casefold().removeprefix("www.").removeprefix("m.")
    try:
        return host.encode("idna").decode() if not host.isascii() else host
    except UnicodeError:
        return host


def in_tab_strip(window: dict, y: float) -> bool:
    """y in the same global coordinates as the window's bounds."""
    top = (window.get("bounds") or window.get("geometry") or {}).get("y")
    return is_browser(window) and (not isinstance(top, (int, float)) or y < top + TAB_STRIP_PX)


def switches(key: str) -> bool:
    return bool(_SWITCHES_RE.fullmatch(canonical(key)))


class TaskTabs(OwnTab):
    """The tabs that belong to the running request. Once Yaver works on a page it opened, only those are looked at or typed into.

    A tab belongs to it when its title was seen while it was provably Yaver's, or when its address bar shows a site Yaver
    opened for this request. What cannot be shown to belong stays unread; the model is told how to go on."""

    def __init__(self) -> None:
        super().__init__()
        self._request: str | None = None
        self._active = self._any = self.close_asked = False
        self._titles: set[tuple[int, str]] = set()
        self._sites: set[str] = set()

    def begin(self, request: str) -> None:
        # What is said while the task runs, or a "go on", is added to its text: still the same task, with the same limits.
        request = " ".join(str(request or "").split(FOLLOW_UP_MARK.strip())[0].split())[:1500]
        if request != self._request:
            self._request, self._active = request, False
            self._any, self.close_asked = names_open_tabs(request), asks_to_close(request)
            self._titles.clear()
            self._sites.clear()

    @property
    def names_open(self) -> bool:
        return self._any

    @property
    def limits(self) -> bool:
        return self._active and not self._any

    def page_opened(self, window_id, title: str, host: str, *, proven: bool = True) -> None:
        """proven: this very title came with the page. Otherwise it may be the user's tab, and its address decides."""
        self.opened(window_id, title)
        self._active = True
        self._sites.add(_site(host))
        if proven:
            self._note()
        elif self._at is not None:
            self._at = (window_id, "")

    def knows(self, window: dict) -> bool:
        return (window.get("window_id"), _COUNT_RE.sub("", str(window.get("title") or "").strip())) in self._titles

    def _note(self) -> None:
        if self._at is not None and self._at[1]:
            self._titles.add((self._at[0], _COUNT_RE.sub("", self._at[1])))

    def seen(self, window_id, title: str) -> None:
        super().seen(window_id, title)
        self._note()

    def outside(self, window: dict, read_address) -> bool:
        """read_address: gives the words of the window's address bar, read on this computer only."""
        if not self.limits or not is_browser(window) or self.knows(window):
            return False
        if host_in(read_address()) not in self._sites:
            return True
        self.confirmed(window.get("window_id"), window.get("title"))
        self._titles.add((window.get("window_id"), _COUNT_RE.sub("", str(window.get("title") or "").strip())))
        return False
