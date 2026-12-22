"""Which browser tab in front is one Yaver opened, so that it closes its own and never the user's.

2026-12-22: after a finished search the model pressed a key that closed its tab; the user's private chat was behind it and
was read next. Nothing had checked whose tab a closing key would hit. The answer is "ours" only while every step since
the page was opened is accounted for; anything unclear counts as the user's tab."""
from __future__ import annotations

import re
import time

BROWSER_RE = re.compile(r"(?i)brave|chrom|firefox|vivaldi|opera|microsoft-edge|librewolf|zen|falkon|epiphany|konqueror|waterfox|floorp")
_CLOSES_TAB = frozenset({"ctrl+w", "ctrl+f4"})
_CLOSES_ALL = frozenset({"ctrl+shift+w", "alt+f4", "ctrl+q", "ctrl+shift+q"})
_SWITCHES_RE = re.compile(r"(?:ctrl\+(?:shift\+)?(?:tab|pageup|pagedown|prior|next|pgup|pgdn|t|n)|(?:ctrl|alt)\+[0-9]|ctrl\+shift\+[ap])")
_ASKS_RE = re.compile(
    r"(?i)\b(?:sekme|tab|pencere|sayfa|taray[ıi]c[ıi]|browser|brave|firefox|chrom|site|video|forum|hepsini|bunu|onu|a[çc]t[ıi][ğg])\w*"
    r"[^.!?\n]{0,80}\bkapat(?!ma(?:\b|y[ıi]n|dan)|m[ıi]yor)\w*")
TAB_STRIP_PX = 46  # a click this close to the top edge of a browser window may switch or close a tab

NOT_OURS_TR = ("Öndeki sekmeyi Yaver açmadı veya kimin açtığı belli değil; kapatılmadı. Kullanıcı kapatmanı istemediyse açık bırak "
               "ve görevi bitir.")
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

    def opened(self, window_id, title: str) -> None:
        self._at = (window_id, str(title or "").strip()) if isinstance(window_id, int) and title else None
        self._moved = time.monotonic()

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
            self._moved = time.monotonic()

    def seen(self, window_id, title: str) -> None:
        """A title that changes long after Yaver's last step was changed by someone else: maybe the user went to another tab."""
        title = str(title or "").strip()
        if self._at is None or window_id != self._at[0] or not title or title == self._at[1]:
            return
        self._at = (window_id, title) if time.monotonic() - self._moved < self.SETTLE_S else None

    def owns(self, window: dict) -> bool:
        return self._at is not None and self._at == (window.get("window_id"), str(window.get("title") or "").strip())
