"""Native KDE Plasma desktop notifications with Yaver logo, <=2-line summaries, and click routing.

Design rules:
- Always uses KDE's native `org.freedesktop.Notifications` infrastructure via `notify-send` 0.8+
  (no custom notification overlay, exact D-Bus urgency bytes, native KDE Notification History).
- Always attaches the Yaver logo (`assets/yaver-linux.svg`) and `desktop-entry=yaver-linux`.
- Enforces short, modern, human-readable Turkish messages: concise title + at most 2 lines.
- Keeps raw API errors, tracebacks, and long exception chains out of desktop toasts (they stay in
  İşlem Kayıtları / Görev Geçmişi), while NEVER falsely presenting failed operations as successful.
- When running inside the Yaver GUI, registers a clickable `default=Ayrıntıları aç` action and
  routes clicks back into Yaver (activating the window and opening the exact target page/detail),
  while cleanly terminating any waiting helper process on full quit.
"""
from __future__ import annotations

import ctypes
import fcntl
import json
import signal
import tempfile
from contextlib import contextmanager
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
from typing import Any, Callable

_PR_SET_PDEATHSIG = 1

# Routine chat turns and intermediate tool notifications stay inside the Yaver UI;
# only high-signal security/guardian alerts, interactive approvals, scheduled automations,
# reminders, briefings, and component updates reach the KDE Plasma notification tray.
_SUPPRESSED_NOTIFICATION_CATEGORIES = frozenset({
    "chat_routine",
    "intermediate",
    "jarvis.chat_routine",
    "jarvis.intermediate",
    "yaver.chat_routine",
    "yaver.intermediate",
})
_HIGH_SIGNAL_NOTIFICATION_CATEGORIES = frozenset({
    "jarvis.security",
    "jarvis.guardian",
    "jarvis.approval",
    "yaver.automation",
    "yaver.reminder",
    "jarvis.updates",
    "jarvis.briefing",
    "jarvis.logs",
})
_NOTIFY_ACTION_WAIT_TIMEOUT_S = 90.0


def _set_parent_death_signal() -> None:
    """Bind child `notify-send` helper lifetime to the parent Yaver process on Linux."""
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(_PR_SET_PDEATHSIG, signal.SIGTERM)
    except Exception:
        pass


def notification_category_allowed(category: str, *, urgency: str = "normal") -> bool:
    """Return False for routine chat / intermediate tool notifications; preserve high-signal alerts."""
    cat = str(category or "").strip().casefold()
    if cat in _SUPPRESSED_NOTIFICATION_CATEGORIES:
        return False
    if urgency == "critical":
        return True
    if not cat or cat in _HIGH_SIGNAL_NOTIFICATION_CATEGORIES:
        return True
    if cat.startswith(("chat_", "intermediate", "yaver.chat", "jarvis.chat", "yaver.intermediate", "jarvis.intermediate")):
        return False
    return True

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ICON_CANDIDATES = (
    _REPO_ROOT / "assets" / "yaver-linux.png",
    Path("/usr/share/icons/hicolor/256x256/apps/yaver-linux.png"),
    Path("/usr/share/pixmaps/yaver-linux.png"),
    _REPO_ROOT / "assets" / "yaver-linux.svg",
)

_TITLE_PREFIX_RE = re.compile(
    r"^(?:Yaver(?:\s+Linux)?\s*(?:Görev|Hatırlatıcı|Guardian)?\s*[:—–-]\s*)+",
    re.I,
)
_TECHNICAL_ERROR_RE = re.compile(
    r"(?i)(?:traceback|policyerror|runtimeerror|valueerror|typeerror|oserror|connectionerror|"
    r"timeouterror|http\s*[45]\d\d|status\s+code\s+[45]\d\d|errno\s+\d+|"
    r"serper.*anahtar|brave.*anahtar|exa.*anahtar|searxng|urllib|sslerror|jsondecodeerror|"
    r"kwriteconfig|dbuserror|subprocess\.calledprocesserror|exception:|"
    r"guard_gate|paused_workload|missing_dependency|unsupported_capability|infrastructure_defect)"
)
_URL_RE = re.compile(r"https?://\S+")
_TECH_LINE_RE = re.compile(
    r"(?i)\bPID\b|\bUID\b|(?<![\w])~?/[\w.\-]+/[\w.\-/]*|\b[0-9a-f]{12,}\b|sha-?256|"
    r"\.(?:service|timer|socket|desktop|so|py|sh|json|kwl|conf|sqlite3?|db|log)\b|"
    # any file name (name.ext) and the process/target labels of access findings
    r"\b[\w\-]+\.[A-Za-z][A-Za-z0-9]{1,7}\b|\b(?:Süreç|Açan|Hedef)\s*:"
)
_ABS_PATH_RE = re.compile(r"(?<![\w:/])~?/(?:[^\s/]+/)+[^\s/]*")
_HASH_RE = re.compile(r"\b[0-9a-f]{12,}\b", re.I)
_CLICK_HINT = "Ayrıntılar için tıklayın."
_LINE = 96


def _fit_line(text: str) -> str:
    """One toast line: whole sentences when they fit, never a cut in the middle of a word."""
    text = " ".join(str(text or "").split())
    if len(text) <= _LINE:
        return text
    sentences = re.split(r"(?<=[.!?;])\s+", text)
    if len(sentences[0]) <= _LINE:
        return sentences[0]
    return _truncate_clean(text, _LINE)


def _wrap_two_lines(text: str) -> list[str]:
    text = " ".join(str(text or "").split())
    if len(text) > 2 * _LINE:
        kept = ""
        for sentence in re.split(r"(?<=[.!?;])\s+", text):
            if len((kept + " " + sentence).strip()) > 2 * _LINE - 4:
                break
            kept = (kept + " " + sentence).strip()
        text = kept or _truncate_clean(text, 2 * _LINE - 4)
    lines, cur = [], ""
    for word in text.split(" "):
        if cur and len(cur) + 1 + len(word) > _LINE:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    lines.append(cur)
    if len(lines) > 2:
        lines = [lines[0], _truncate_clean(" ".join(lines[1:]), _LINE)]
    return lines

_ROUTER_LOCK = threading.RLock()
_ACTIVE_ROUTER: Any = None


def jarvis_icon_path() -> str:
    for p in _ICON_CANDIDATES:
        if p.is_file():
            return str(p)
    return "yaver-linux"


def _truncate_clean(text: str, limit: int) -> str:
    clean = " ".join(str(text or "").split()).strip()
    if len(clean) <= limit:
        return clean
    cut = clean[: max(8, limit - 1)].rsplit(" ", 1)[0].rstrip(" ·,;-:")
    return (cut or clean[: limit - 1]) + "…"


def format_concise_notification(
    title: str,
    body: str,
    *,
    category: str = "yaver.automation",
    failed: bool = False,
) -> tuple[str, str]:
    """Return `(short_title, max_2_line_body)` free of raw API/exception walls."""
    raw_title = _TITLE_PREFIX_RE.sub("", " ".join(str(title or "").split())).strip()
    if not raw_title:
        raw_title = {
            "jarvis.guardian": "Sistem sağlığı",
            "jarvis.security": "Güvenlik",
            "jarvis.approval": "Onay gerekiyor",
            "jarvis.updates": "Bileşen güncellemesi",
        }.get(category, "Yaver")
    short_title = _truncate_clean(raw_title, 60)

    raw_body = str(body or "").strip()
    if failed or _TECHNICAL_ERROR_RE.search(raw_body):
        low = raw_body.casefold()
        if any(k in low for k in ("serper", "brave", "exa", "searxng", "arama", "kaynak", "ağ", "bağlantı", "çevrimdışı", "timeout", "http")):
            line1 = "Araştırma kaynaklarına ulaşılamadı."
        elif "kota" in low or "quota" in low or "limit" in low:
            line1 = "Sağlayıcı kotası nedeniyle ertelendi."
        elif "güncelle" in low or "update" in low:
            line1 = "Güncelleme tamamlanamadı."
        elif "onay" in low or "reddedildi" in low:
            line1 = "İşlem onaylanmadığı için durduruldu."
        else:
            line1 = "Görev tamamlanamadı."
        return short_title, f"{line1}\nAyrıntılar İşlem Kayıtlarında."

    raw_lines = [ln.strip(" •-*`") for ln in raw_body.splitlines() if ln.strip()]
    cleaned_lines: list[str] = []
    for ln in raw_lines:
        ln = _URL_RE.sub("", ln)
        ln = re.sub(r"\s+", " ", ln).strip(" ·,;-")
        if ln:
            cleaned_lines.append(ln)
    if not cleaned_lines:
        return short_title, "İşlem tamamlandı."
    if category in ("yaver.automation", "yaver.reminder"):
        # An automation's result is the owner's own information and the whole point of the toast: keep every
        # line (a file or site name in it is the answer, e.g. "Dosya mevcut: rapor.pdf"), shortening only
        # absolute paths to their file name and dropping long hashes. Dropping such lines left only
        # "Yeni bir olay kaydedildi", so the owner had to open Yaver to learn what happened (2026-12-19).
        cleaned_lines = [
            ln for ln in (
                re.sub(r"\s+", " ", _HASH_RE.sub("", _ABS_PATH_RE.sub(lambda m: m.group(0).rstrip("/").rsplit("/", 1)[-1], ln))).strip(" ·,;-")
                for ln in cleaned_lines
            ) if ln
        ]
        if not cleaned_lines:
            return short_title, "İşlem tamamlandı."
        if len(cleaned_lines) > 1:
            return short_title, f"{_fit_line(cleaned_lines[0])}\n{_fit_line(cleaned_lines[1])}"
        return short_title, "\n".join(_wrap_two_lines(cleaned_lines[0]))
    # PIDs, paths, unit/desktop files and hashes belong to the event detail, not to the toast.
    plain = [ln for ln in cleaned_lines if not _TECH_LINE_RE.search(ln)]
    had_tech = len(plain) != len(cleaned_lines)
    first = plain[0] if plain else "Yeni bir olay kaydedildi."
    second = _CLICK_HINT if had_tech else (plain[1] if len(plain) > 1 else "")
    if second:
        return short_title, f"{_fit_line(first)}\n{_fit_line(second)}"
    return short_title, "\n".join(_wrap_two_lines(first))


def route_for_category(category: str, *, route_page: str = "", detail_id: str = "") -> dict[str, str]:
    if route_page:
        return {"page": route_page, "detail_id": str(detail_id or ""), "category": category}
    mapping = {
        "jarvis.security": "security",
        "jarvis.guardian": "health",
        "yaver.automation": "automation",
        "yaver.reminder": "automation",
        "jarvis.approval": "overview",
        "jarvis.updates": "settings",
        "jarvis.logs": "logs",
    }
    return {"page": mapping.get(category, "overview"), "detail_id": str(detail_id or ""), "category": category}


def register_notification_router(router: Any) -> None:
    global _ACTIVE_ROUTER
    with _ROUTER_LOCK:
        _ACTIVE_ROUTER = router


def unregister_notification_router(router: Any = None) -> None:
    global _ACTIVE_ROUTER
    with _ROUTER_LOCK:
        if router is None or _ACTIVE_ROUTER is router:
            _ACTIVE_ROUTER = None


def desktop_side_effects_allowed() -> bool:
    """False inside automated test runs: a test's synthetic finding (e.g. a fake PID touching the
    password store) must never become a real notification or spoken alert on the owner's desktop.
    Detection, persistence and lifecycle logic are unaffected; only the physical delivery is skipped."""
    no_flag = os.environ.get("YAVER_NO_DESKTOP_SIDE_EFFECTS", "").strip().casefold()
    if no_flag in ("1", "on", "yes", "true"):
        return False
    flag = os.environ.get("YAVER_DESKTOP_SIDE_EFFECTS", "").strip().casefold()
    if flag in ("1", "on", "yes", "true"):
        return True
    if flag in ("0", "off", "no", "false") or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return False
    import sys
    spec = getattr(sys.modules.get("__main__"), "__spec__", None)
    main_name = str(getattr(spec, "name", "") or "")
    if main_name.split(".")[0] in ("unittest", "pytest") or os.environ.get("PYTEST_CURRENT_TEST") or Path(sys.argv[0]).name == "run_tests.py":
        return False
    return True


# --- Notification identity: a notification tied to a state (a Guardian issue) is replaced while the state
# changes and withdrawn once it ends, instead of a stale critical toast staying on screen. The id map lives in
# the session runtime directory, shared by the GUI and the Guardian daemon, and is never written elsewhere.
_IDS_LOCK = threading.Lock()
_IDS_MAX = 200


def _ids_path() -> Path | None:
    base = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if not base or not os.path.isdir(base):
        return None
    folder = Path(base) / "yaver-linux"
    if profile := os.environ.get("YAVER_ISOLATED_PROFILE"):
        from .desktop_startup import profile_id
        folder = folder / profile_id(Path(profile))
    return folder / "notification-ids.json"


def _notification_session() -> str:
    """Notification IDs belong to one D-Bus instance AND one service owner."""
    gdbus = shutil.which("gdbus")
    if not gdbus:
        return ""
    def query(method, *args):
        result = subprocess.run(
            [gdbus, "call", "--session", "--dest", "org.freedesktop.DBus",
             "--object-path", "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus." + method, *args],
            capture_output=True, text=True, timeout=1.0, check=True)
        return result.stdout.strip().strip("(),' ")
    try:
        bus = query("GetId")
        owner = query("GetNameOwner", "org.freedesktop.Notifications")
        if re.fullmatch(r"[a-fA-F0-9]{32}", bus) and re.fullmatch(r":\d+\.\d+", owner):
            return bus + "/" + owner
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


@contextmanager
def _notification_ids(session: str):
    """Serialize GUI and daemon writes. Unknown and pre-migration identities are never reused."""
    path = _ids_path()
    if not path or not session:
        yield {}
        return
    with _IDS_LOCK:
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock = path.with_suffix(".lock").open("a")
        except OSError:
            yield {}
            return
        with lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            ids = {}
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("session") == session and isinstance(data.get("ids"), dict):
                    ids = {k: v for k, v in data["ids"].items() if type(v) is int and 0 < v < 2**32}
            except (OSError, ValueError):
                pass
            previous = ids.copy()
            yield ids
            if ids != previous:
                try:
                    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
                        json.dump({"session": session, "ids": dict(list(ids.items())[-_IDS_MAX:])}, tmp)
                        tmp.close()
                        os.replace(tmp.name, path)
                except OSError:
                    pass


def remember_notification_id(key: str, notification_id: int, *, session: str | None = None) -> None:
    if not key or not 0 < notification_id < 2**32:
        return
    current = _notification_session()
    if not current or (session is not None and current != session):
        return
    with _notification_ids(current) as ids:
        for old_key in [k for k, v in ids.items() if v == notification_id]:
            del ids[old_key]
        ids[key] = notification_id


def notification_id_for(key: str, *, session: str | None = None) -> int:
    with _notification_ids(session if session is not None else _notification_session()) as ids:
        return ids.get(key, 0) if key else 0


def _close_notification_id(notification_id: int, session: str) -> bool:
    gdbus = shutil.which("gdbus")
    if not gdbus or notification_id <= 0 or not session or _notification_session() != session:
        return False
    try:
        # Address the unique connection. A newly started service cannot receive this call.
        r = subprocess.run(
            [gdbus, "call", "--session", "--dest", session.split("/")[-1],
             "--object-path", "/org/freedesktop/Notifications",
             "--method", "org.freedesktop.Notifications.CloseNotification", str(int(notification_id))],
            capture_output=True, timeout=3.0, check=False,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def close_desktop_notification(key: str) -> bool:
    if not key or not desktop_side_effects_allowed():
        return False
    session = _notification_session()
    with _notification_ids(session) as ids:
        nid = ids.pop(key, 0)
    return _close_notification_id(nid, session) if nid else False


def reconcile_keyed_notifications(prefix: str, live_keys: set[str]) -> list[str]:
    path = _ids_path()
    if not desktop_side_effects_allowed() or not path or not path.is_file():
        return []
    session = _notification_session()
    with _notification_ids(session) as ids:
        stale = [k for k in ids if k.startswith(prefix) and k not in live_keys]
        closing = {k: ids.pop(k) for k in stale}
    for nid in closing.values():
        _close_notification_id(nid, session)
    return stale


def _notify_cmd_keyed(cmd: list[str], replace_key: str, session: str | None = None) -> list[str]:
    """Insert -p (print id) and, when this key already has a notification, -r (replace it in place)."""
    if not replace_key:
        return cmd
    extra = ["-p"]
    prev = notification_id_for(replace_key, session=session)
    if prev:
        extra += ["-r", str(prev)]
    return cmd[:1] + extra + cmd[1:]


def notifications_inhibited() -> bool:
    """True while KDE Plasma suppresses popups (Do Not Disturb or an app inhibition).

    The notification still reaches the history; the owner's choice is never changed, only reported so
    Yaver does not claim a popup was shown."""
    gdbus = shutil.which("gdbus")
    if not gdbus:
        return False
    try:
        r = subprocess.run(
            [gdbus, "call", "--session", "--dest", "org.freedesktop.Notifications",
             "--object-path", "/org/freedesktop/Notifications", "--method", "org.freedesktop.DBus.Properties.Get",
             "org.freedesktop.Notifications", "Inhibited"],
            capture_output=True, text=True, timeout=1.0, check=False,
        )
        return r.returncode == 0 and "true" in r.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def send_desktop_notification(
    title: str,
    body: str,
    *,
    urgency: str = "normal",
    app_name: str = "Yaver Linux",
    category: str = "yaver.automation",
    route_page: str = "",
    detail_id: str = "",
    failed: bool = False,
    replace_key: str = "",
) -> bool:
    """Send a concise native KDE desktop notification (clickable router when GUI is active, direct fallback otherwise).

    `replace_key` ties the notification to a state: a later one with the same key replaces it, and
    close_desktop_notification / reconcile_keyed_notifications withdraw it when the state ends."""
    urg = urgency if urgency in ("low", "normal", "critical") else "normal"
    if not notification_category_allowed(category, urgency=urg):
        return False
    short_title, short_body = format_concise_notification(title, body, category=category, failed=failed)
    route = route_for_category(category, route_page=route_page, detail_id=detail_id)

    with _ROUTER_LOCK:
        router = _ACTIVE_ROUTER
    if router is not None:
        try:
            if router.send(
                short_title,
                short_body,
                urgency=urg,
                app_name=app_name,
                category=category,
                route=route,
                replace_key=replace_key,
            ):
                return True
        except Exception:
            pass

    if not desktop_side_effects_allowed():
        return False
    icon = jarvis_icon_path()
    if shutil.which("notify-send"):
        try:
            session = _notification_session() if replace_key else ""
            r = subprocess.run(
                _notify_cmd_keyed([
                    "notify-send",
                    "-a", app_name,
                    "-i", icon,
                    "-n", icon,
                    "-u", urg,
                    "-c", category,
                    "-h", "string:desktop-entry:yaver-linux",
                    short_title,
                    short_body,
                ], replace_key, session),
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
                preexec_fn=_set_parent_death_signal,
            )
            if r.returncode == 0:
                if replace_key:
                    first = (r.stdout or "").strip().splitlines()[:1]
                    if first and first[0].isdigit():
                        remember_notification_id(replace_key, int(first[0]), session=session)
                return True
        except Exception:
            pass
    return False


def create_qt_notification_router(
    on_activated: Callable[[str, str], None],
    *,
    parent: Any = None,
) -> Any:
    """Create a Qt-thread-safe clickable KDE notification router using `notify-send --action`."""
    from PySide6.QtCore import QObject, Qt, Signal, Slot

    class QtDesktopNotificationRouter(QObject):
        _activatedRequested = Signal(str, str)

        def __init__(self, callback: Callable[[str, str], None], parent_obj: QObject | None = None) -> None:
            super().__init__(parent_obj)
            self._callback = callback
            self._lock = threading.RLock()
            self._procs: list[subprocess.Popen] = []
            self._closed = False
            self._activatedRequested.connect(self._deliver_on_gui_thread, Qt.ConnectionType.QueuedConnection)

        def _prune_procs(self) -> None:
            self._procs = [p for p in self._procs if p.poll() is None]
            # Keep bounded watcher count (at most 6 concurrent waiting toasts)
            while len(self._procs) >= 6:
                old = self._procs.pop(0)
                try:
                    old.terminate()
                except OSError:
                    pass

        def send(
            self,
            title: str,
            body: str,
            *,
            urgency: str = "normal",
            app_name: str = "Yaver Linux",
            category: str = "yaver.automation",
            route: dict[str, str] | None = None,
            replace_key: str = "",
        ) -> bool:
            if self._closed or not desktop_side_effects_allowed():
                return False
            if not notification_category_allowed(category, urgency=urgency):
                return False
            notify_bin = shutil.which("notify-send")
            if not notify_bin:
                return False
            icon = jarvis_icon_path()
            session = _notification_session() if replace_key else ""
            cmd = _notify_cmd_keyed([
                notify_bin,
                "-a", app_name,
                "-i", icon,
                "-n", icon,
                "-u", urgency,
                "-c", category,
                "-h", "string:desktop-entry:yaver-linux",
                "-A", "default=Ayrıntıları aç",
                title,
                body,
            ], replace_key, session)
            route_copy = dict(route or {"page": "overview", "detail_id": ""})
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    preexec_fn=_set_parent_death_signal,
                )
            except OSError:
                return False
            with self._lock:
                self._prune_procs()
                self._procs.append(proc)

            def _wait_action() -> None:
                try:
                    if replace_key and proc.stdout is not None:
                        # With -p the id comes first, while the notification is still waiting for a click.
                        first = proc.stdout.readline().strip()
                        if first.isdigit():
                            remember_notification_id(replace_key, int(first), session=session)
                    out, _ = proc.communicate(timeout=_NOTIFY_ACTION_WAIT_TIMEOUT_S)
                    if not self._closed and (out or "").strip().splitlines()[-1:] == ["default"]:
                        self._activatedRequested.emit(
                            str(route_copy.get("page") or "overview"),
                            str(route_copy.get("detail_id") or ""),
                        )
                except subprocess.TimeoutExpired:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.0)
                    except Exception:
                        try:
                            proc.kill()
                        except OSError:
                            pass
                except Exception:
                    pass
                finally:
                    with self._lock:
                        if proc in self._procs:
                            self._procs.remove(proc)

            threading.Thread(target=_wait_action, daemon=True, name="jarvis-notify-click").start()
            return True

        @Slot(str, str)
        def _deliver_on_gui_thread(self, page: str, detail_id: str) -> None:
            if self._closed:
                return
            try:
                self._callback(page, detail_id)
            except Exception:
                pass

        def close(self) -> None:
            self._closed = True
            unregister_notification_router(self)
            with self._lock:
                procs = list(self._procs)
                self._procs.clear()
            for p in procs:
                try:
                    if p.poll() is None:
                        p.terminate()
                except OSError:
                    pass

    router = QtDesktopNotificationRouter(on_activated, parent)
    register_notification_router(router)
    return router
