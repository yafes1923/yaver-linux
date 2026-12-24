"""What the empty conversation shows: a greeting, and what really matters at this moment.

Three things are looked for, and only facts of this computer count: an active serious alert, work that is running now, and the chat
left last. Nothing is made up when there is none; the page then offers a few ways to begin. No model, no network, nothing stored.

What the user wrote (a chat's title, a task's name) is not shown while the screen is shared, and a chat's title can be hidden for good."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .audio.daily_greeting import _clean_user_name
from .time_format import MONTHS_TR, parse_local, turkey_now

SETTLE_MS = 150  # a scan reports many times a second; the page need not follow each one
CLOCK_MS = 5 * 60_000
_PACKAGE_WORK = {"update": "Sistem güncellemesi", "install": "Paket kurulumu", "remove": "Paket kaldırma"}


def greeting(now: datetime, name: str = "") -> str:
    hour = now.hour  # the same hours as the spoken greeting, which may be heard at the same moment
    words = "Günaydın" if 5 <= hour < 12 else "İyi günler" if 12 <= hour < 18 else "İyi akşamlar" if 18 <= hour < 23 else "İyi geceler"
    name = _clean_user_name(name)
    return f"{words} {name}" if name else words


def when(stamp: Any, now: datetime) -> str:
    then = parse_local(stamp)
    if then is None:
        return ""
    days = (now.date() - then.date()).days
    if days == 0:
        return f"Bugün {then:%H:%M}"
    if days == 1:
        return f"Dün {then:%H:%M}"
    return f"{then.day} {MONTHS_TR[then.month - 1]}" + (f" {then.year}" if then.year != now.year else "")


def _critical(issue: dict[str, Any]) -> bool:
    return bool(issue.get("critical_alert")) or issue.get("severity") == "critical"


def alert(issues: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """The one alert that comes first: critical before high, security before health, the newest before older ones."""
    active = [i for i in issues if str(i.get("status") or "active") == "active" and not i.get("false_positive")]
    serious = [i for i in active if _critical(i) or i.get("severity") == "high"]
    if not serious:
        return {}
    serious.sort(key=lambda i: str(i.get("last_seen") or ""), reverse=True)
    first = min(serious, key=lambda i: (not _critical(i), i.get("domain") != "security"))
    security, more = first.get("domain") == "security", len(active) - 1
    note = [("Güvenlik" if security else "Sistem sağlığı"), when(first.get("last_seen"), now), f"{more} uyarı daha" if more else ""]
    return {"critical": _critical(first), "title": " ".join(str(first.get("short_title") or first.get("title_tr") or "Dikkat isteyen bir durum var").split()),
            "note": " · ".join(filter(None, note)), "page": "security" if security else "health", "key": str(first.get("key") or "")}


def _share(done: Any, total: Any) -> float:
    """How much is done, or -1 when nobody knows."""
    return max(0.0, min(1.0, float(done or 0) / float(total))) if total else -1.0


def _number(n: Any) -> str:
    return f"{int(n or 0):,}".replace(",", ".")


def work(*, tasks: list[dict[str, Any]], scan: dict[str, Any], update: dict[str, Any], package: dict[str, Any], private: bool) -> dict[str, Any]:
    """What runs now. What waits for the user or was started by the user's own hand comes first."""
    found = []
    if package.get("busy"):
        percent = int(package.get("percent") or 0)
        found.append({"title": _PACKAGE_WORK.get(str(package.get("operation") or ""), "Paket işlemi"), "note": str(package.get("state") or ""),
                      "share": percent / 100 if percent > 0 else -1.0, "page": "software"})
    if scan.get("running"):
        done, total = scan.get("scanned") or 0, scan.get("total") or 0
        # The file being read is not named here: its name may be private.
        found.append({"title": "Güvenlik taraması", "note": f"{_number(total)} dosyadan {_number(done)} tanesi tarandı" if total else "Dosyalar hazırlanıyor",
                      "share": _share(done, total), "page": "security"})
    if update.get("running"):
        found.append({"title": "Güvenlik veritabanı güncellemesi", "note": str(update.get("stage_tr") or ""),
                      "share": _share(update.get("completed"), update.get("total")), "page": "security"})
    for task in tasks:
        if task.get("status") == "running":
            title = " ".join(str(task.get("title") or "").split())
            found.append({"title": title if title and not private else "Zamanlanmış görev", "note": "Zamanlanmış görev çalışıyor", "share": -1.0, "page": "automation"})
    if not found:
        return {}
    more = f"{len(found) - 1} iş daha sürüyor" if len(found) > 1 else ""
    return found[0] | {"note": " · ".join(filter(None, (found[0]["note"], more)))}


def last_chat(chat: dict[str, Any], now: datetime, *, sharing: bool, title_shown: bool) -> dict[str, Any]:
    if not chat.get("id"):
        return {}
    title = " ".join(str(chat.get("title") or "").split())
    hidden = "sharing" if sharing else "" if title_shown else "user"
    if len(str(chat.get("title") or "")) >= 80:
        title += "…"  # the store keeps the first 80 letters
    shown = "Başlık gizli" if hidden else title or "Başlıksız sohbet"
    return {"id": str(chat["id"]), "title": shown, "hidden": hidden, "note": when(chat.get("updated"), now) + (" · Ekran paylaşılıyor" if sharing else "")}


class Home(QObject):
    changed = Signal()

    def __init__(self, controller: Any, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._c, self._shown, self._now = controller, False, turkey_now
        self._state: dict[str, Any] = {"greeting": "", "alert": {}, "work": {}, "chat": {}}
        self._settle, self._clock = QTimer(self), QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(SETTLE_MS)
        self._settle.timeout.connect(self.refresh)
        self._clock.setInterval(CLOCK_MS)  # the greeting changes with the hour, and "today" with the day
        self._clock.timeout.connect(self.refresh)
        bridge, packages = controller.automation, controller.packages
        for signal in (bridge.changed, bridge.guardianChanged, bridge.scanProgressChanged, bridge.securityUpdateProgressChanged,
                       packages.progressChanged, controller.memory.changed, controller.stateChanged, controller.preferencesChanged):
            signal.connect(self._later)
        self.refresh()

    def _later(self) -> None:
        if self._shown and not self._settle.isActive():
            self._settle.start()

    @Slot(bool)
    def setShown(self, shown: bool) -> None:
        """Nothing is looked at while nobody sees the page."""
        self._shown = bool(shown)
        if self._shown:
            self._clock.start()
            self.refresh()
        else:
            self._clock.stop()
            self._settle.stop()

    def refresh(self) -> None:
        c, now = self._c, self._now()
        bridge, packages, memory = c.automation, c.packages, c.memory
        sharing = bool(c.screenActive or c.desktopControlActive)
        review = packages.review or {}
        state = {
            "greeting": greeting(now, c.addressName),
            "alert": alert(bridge.guardianIssuesActive, now),
            "work": work(tasks=bridge.tasks, scan=bridge.guardianScanProgress, update=bridge.guardianSecurityUpdateProgress,
                         package={"busy": packages.busy, "state": packages.state, "percent": packages.percent, "operation": review.get("operation")}, private=sharing),
            # With history off nothing of the past is shown, also not what is still stored from before.
            "chat": last_chat(memory.latestConversation if memory.historyEnabled else {}, now, sharing=sharing,
                              title_shown=bool(c.preferences.values["homeChatTitle"])),
        }
        if state != self._state:
            self._state = state
            self.changed.emit()

    @Property(str, notify=changed)
    def greeting(self) -> str: return self._state["greeting"]
    @Property("QVariantMap", notify=changed)
    def alert(self) -> dict: return self._state["alert"]
    @Property("QVariantMap", notify=changed)
    def work(self) -> dict: return self._state["work"]
    @Property("QVariantMap", notify=changed)
    def chat(self) -> dict: return self._state["chat"]

    @Slot(bool)
    def setChatTitleShown(self, shown: bool) -> None:
        self._c.preferences.set(homeChatTitle=bool(shown))
        self.refresh()

    @Slot(str)
    def open(self, what: str) -> None:
        """Go to where this is dealt with. It only shows a page or a stored chat; nothing is started, sent or approved."""
        if what == "chat" and self._state["chat"]:
            self._c.openConversation(self._state["chat"]["id"])
        elif what in ("alert", "work") and self._state[what]:
            self._c.notificationNavigateRequested.emit(self._state[what]["page"], self._state[what].get("key", ""))
