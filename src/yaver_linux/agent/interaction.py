"""High-speed native QtDBus AT-SPI & KDE Wayland reusable desktop interaction layer.

Performance architecture:
- Uses native in-process PySide6.QtDBus (thread-local persistent connection to org.a11y.Bus)
  instead of spawning /usr/bin/gdbus subprocesses per node (~30-50x faster: ~0.2ms/call vs ~9ms/call).
- Supports targeted tree traversal, short-lived button/display path caching keyed by AT-SPI
  bus_name (auto-invalidated on app exit or action failure), and detailed per-stage latency metrics.
- Provides application-independent semantic primitives: discover, click_control, set_text
  (EditableText), read_state, activate_menu, plus specialized KCalc calculation adapter.

Security invariants:
- Refuses password fields, Polkit/KWallet/sudo/authentication windows, and security prompts.
- Checks cancellation before every action step.
- Wraps all read screen/accessibility text in UntrustedContent(TrustBoundary.SCREEN_CONTENT).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid
from typing import Any

from .. import dbus_wait
from ..actions.portal import unpack_dbus
from ..security import PolicyError, require_normal_user
from .contracts import CapabilitySpec, RiskLevel, TrustBoundary, UntrustedContent
from .registry import CapabilityRegistry

BLOCKED_AUTH_APPS = frozenset({
    "polkit-kde-authentication-agent-1",
    "polkit-gnome-authentication-agent-1",
    "org.kde.polkit-kde-authentication-agent-1",
    "kwalletd6",
    "kwalletd5",
    "pinentry",
    "pinentry-qt",
    "pinentry-gtk",
    "kscreenlocker_greet",
    "sudo",
    "pkexec",
    "keepassxc",
    "bitwarden",
    # KDE Portal consent dialogs ("Uzaktan Denetim İstendi", screen share) are answered only by the user.
    "org.freedesktop.impl.portal.desktop.kde",
    "xdg-desktop-portal-kde",
})

BLOCKED_AUTH_TEXT_RE = re.compile(
    r"(?i)(?:parola|şifre|sifre|password|passphrase|pin\s*kodu|polkit|yetkilendirme|authentication|kimlik\s+doğrula|kwallet|\bsudo\b)"
)

_GDBUS = Path("/usr/bin/gdbus")


def _gdbus_call(
    dest: str,
    path: str,
    method: str,
    args: list[str] | None = None,
    *,
    bus_address: str | None = None,
    timeout_s: float = 2.0,
) -> tuple[bool, str]:
    if not _GDBUS.is_file():
        return False, "gdbus bulunamadı"
    cmd = [str(_GDBUS), "call", "--session", "--dest", dest, "--object-path", path, "--method", method]
    if args:
        cmd.extend(args)
    env = dict(os.environ)
    if bus_address:
        env["DBUS_SESSION_BUS_ADDRESS"] = bus_address
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, env=env, check=False)
        return proc.returncode == 0, (proc.stdout if proc.returncode == 0 else proc.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


_LIB_SEARCH_DIRS = (
    "/usr/lib/x86_64-linux-gnu",
    "/usr/lib/aarch64-linux-gnu",
    "/usr/lib",
    "/usr/lib64",
)


def _find_shared_library(soname: str) -> str:
    for directory in _LIB_SEARCH_DIRS:
        candidate = Path(directory) / soname
        if candidate.exists():
            return str(candidate)
    return ""


def probe_desktop_interaction_capabilities() -> dict[str, Any]:
    """Inspect live KDE Wayland desktop interaction interfaces without bypassing any permissions."""
    atspi_ok, atspi_out = _gdbus_call("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus.GetAddress", timeout_s=1.5)
    m_addr = re.search(r"'([^']+)'", atspi_out) if atspi_ok else None
    atspi_addr = m_addr.group(1) if m_addr else ""

    _, enabled_out = _gdbus_call(
        "org.a11y.Bus", "/org/a11y/bus", "org.freedesktop.DBus.Properties.Get",
        ["org.a11y.Status", "IsEnabled"], timeout_s=1.5,
    )
    atspi_global_enabled = "true" in enabled_out.lower()

    rd_ok, rd_out = _gdbus_call(
        "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
        "org.freedesktop.DBus.Properties.GetAll", ["org.freedesktop.portal.RemoteDesktop"], timeout_s=1.5,
    )
    sc_ok, sc_out = _gdbus_call(
        "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
        "org.freedesktop.DBus.Properties.GetAll", ["org.freedesktop.portal.ScreenCast"], timeout_s=1.5,
    )
    ic_ok, ic_out = _gdbus_call(
        "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
        "org.freedesktop.DBus.Properties.GetAll", ["org.freedesktop.portal.InputCapture"], timeout_s=1.5,
    )
    # Check ConnectToEIS support via introspection
    intro_ok, intro_xml = _gdbus_call(
        "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
        "org.freedesktop.DBus.Introspectable.Introspect", timeout_s=1.5,
    )
    eis_method = intro_ok and "ConnectToEIS" in intro_xml

    libei_path = _find_shared_library("libei.so.1")
    libeis_path = _find_shared_library("libeis.so.1")
    libei_present = bool(libei_path)
    libeis_present = bool(libeis_path)
    # ConnectToEIS permanently disables NotifyPointer*/NotifyKeyboard*; keep False until a verified libei client sender exists.
    eis_client_sender_ready = False
    kwin_ok, _ = _gdbus_call("org.kde.KWin", "/KWin", "org.freedesktop.DBus.Peer.Ping", timeout_s=1.5)
    kde_tasks = Path("/usr/lib/qt6/qml/org/kde/taskmanager").is_dir()

    return {
        "session_type": os.environ.get("XDG_SESSION_TYPE", ""),
        "desktop": os.environ.get("XDG_CURRENT_DESKTOP", ""),
        "atspi_bus_available": bool(atspi_addr),
        "atspi_transport": "qtdbus_native",
        "atspi_global_enabled": atspi_global_enabled,
        "remote_desktop_portal": rd_ok and "AvailableDeviceTypes" in rd_out,
        "remote_desktop_connect_to_eis": eis_method,
        "remote_desktop_requires_user_consent": True,
        "screencast_portal": sc_ok and "AvailableSourceTypes" in sc_out,
        "input_capture_portal": ic_ok and "SupportedCapabilities" in ic_out,
        "libei_library": libei_present,
        "libei_library_path": libei_path,
        "libeis_library": libeis_present,
        "libeis_library_path": libeis_path,
        "eis_client_sender_ready": eis_client_sender_ready,
        "eis_safe_to_connect": bool(libei_present and eis_client_sender_ready),
        "kwin_dbus": kwin_ok,
        "kde_tasks_model": kde_tasks,
    }


@dataclass(frozen=True)
class AccessibleElement:
    bus_name: str
    path: str
    name: str
    role: str
    description: str = ""
    text: str = ""
    actions: tuple[str, ...] = ()


def _tr_norm(s: str) -> str:
    return s.strip().replace("İ", "i").replace("I", "ı").casefold().replace("i\u0307", "i")


@dataclass(frozen=True)
class SemanticRef:
    """Stable semantic UI reference with structural fingerprint for stale-element detection."""
    ref_id: str
    element: AccessibleElement
    fingerprint: str

    @staticmethod
    def build(ref_id: str, elem: AccessibleElement) -> "SemanticRef":
        raw = f"{elem.bus_name}|{elem.path}|{elem.role}|{elem.name}".encode("utf-8", errors="replace")
        fp = hashlib.sha256(raw).hexdigest()[:16]
        return SemanticRef(ref_id=ref_id, element=elem, fingerprint=fp)


class AtSpiBridge:
    """High-speed thread-local QtDBus AT-SPI accessibility bridge (~0.2 ms per D-Bus call)."""

    refuse_app = None  # app name -> why its tree must not be read or pressed now, or ""

    def __init__(self) -> None:
        self._local = threading.local()
        self._addr_cache: str = ""
        self._addr_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        # Short-lived cache: bus_name -> (expires_monotonic, elements)
        self._tree_cache: dict[str, tuple[float, list[AccessibleElement]]] = {}
        # Stable @eN semantic refs & previous snapshot fingerprints per app (for AX diff & stale checks)
        self._ref_store: dict[str, SemanticRef] = {}
        self._prev_snapshots: dict[str, dict[str, str]] = {}

    def bus_address(self) -> str:
        with self._addr_lock:
            if self._addr_cache:
                return self._addr_cache
        try:
            from PySide6.QtDBus import QDBusConnection, QDBusMessage
            conn_name = f"jarvis-sess-{threading.get_ident()}"
            sess = QDBusConnection.connectToBus(QDBusConnection.BusType.SessionBus, conn_name)
            try:
                if sess.isConnected():
                    msg = QDBusMessage.createMethodCall("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress")
                    rep = dbus_wait.call(sess, msg, 1500)
                    if rep.type() == QDBusMessage.MessageType.ReplyMessage and rep.arguments():
                        addr = str(rep.arguments()[0] or "").strip()
                        if addr:
                            with self._addr_lock:
                                self._addr_cache = addr
                            return addr
            finally:
                QDBusConnection.disconnectFromBus(conn_name)
        except Exception:
            pass
        ok, out = _gdbus_call("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus.GetAddress", timeout_s=1.5)
        if ok:
            m = re.search(r"'([^']+)'", out)
            if m:
                with self._addr_lock:
                    self._addr_cache = m.group(1)
                return m.group(1)
        return ""

    def _get_bus(self):
        """Return a thread-local connected QDBusConnection to the AT-SPI bus."""
        from PySide6.QtDBus import QDBusConnection
        bus = getattr(self._local, "atspi_bus", None)
        if bus is not None and bus.isConnected():
            return bus
        addr = self.bus_address()
        if not addr:
            return None
        cname = f"jarvis-atspi-{threading.get_ident()}-{uuid.uuid4().hex[:6]}"
        bus = QDBusConnection.connectToBus(addr, cname)
        if not bus.isConnected():
            QDBusConnection.disconnectFromBus(cname)
            return None
        self._local.atspi_bus = bus
        self._local.atspi_cname = cname
        return bus

    def close_thread_connection(self) -> None:
        cname = getattr(self._local, "atspi_cname", None)
        if cname:
            try:
                from PySide6.QtDBus import QDBusConnection
                QDBusConnection.disconnectFromBus(cname)
            except Exception:
                pass
            self._local.atspi_bus = None
            self._local.atspi_cname = None

    def invalidate_cache(self, bus_name: str = "") -> None:
        with self._cache_lock:
            if bus_name:
                self._tree_cache.pop(bus_name, None)
            else:
                self._tree_cache.clear()

    def _call_qt(self, dest: str, path: str, iface: str, method: str, args: list[Any] | None = None, timeout_ms: int = 1200):
        from PySide6.QtDBus import QDBusMessage
        bus = self._get_bus()
        if bus is None:
            return False, None
        msg = QDBusMessage.createMethodCall(dest, path, iface, method)
        if args:
            msg.setArguments(args)
        rep = dbus_wait.call(bus, msg, timeout_ms)
        if rep.type() != QDBusMessage.MessageType.ReplyMessage:
            return False, None
        raw_args = rep.arguments()
        if not raw_args:
            return True, None
        return True, unpack_dbus(raw_args[0])

    def _get_prop(self, dest: str, path: str, iface: str, prop: str) -> Any:
        ok, val = self._call_qt(dest, path, "org.freedesktop.DBus.Properties", "Get", [iface, prop])
        return val if ok else ""

    def read_many(self, questions: list[tuple[str, str, str]], timeout_ms: int = 1200) -> list[Any]:
        """The answers to many (bus, path, what) in the time of about one: all are sent before the first answer is waited for.

        what: state | role | name | description | count | children | extents | text | long text | whole text | size | actions. A question without an answer gives None."""
        from PySide6.QtDBus import QDBusMessage
        from .portal_input import _dbus_uint32
        bus = self._get_bus()
        if bus is None:
            return [None] * len(questions)
        a11y, props = "org.a11y.atspi.Accessible", "org.freedesktop.DBus.Properties"
        ask = {"state": (a11y, "GetState", None), "role": (a11y, "GetRoleName", None), "children": (a11y, "GetChildren", None),
               "name": (props, "Get", [a11y, "Name"]), "description": (props, "Get", [a11y, "Description"]), "count": (props, "Get", [a11y, "ChildCount"]),
               "extents": ("org.a11y.atspi.Component", "GetExtents", [_dbus_uint32(1)]), "text": ("org.a11y.atspi.Text", "GetText", [0, 40]),
               "long text": ("org.a11y.atspi.Text", "GetText", [0, 1024]), "whole text": ("org.a11y.atspi.Text", "GetText", [0, -1]),
               "size": (props, "Get", ["org.a11y.atspi.Text", "CharacterCount"]), "actions": ("org.a11y.atspi.Action", "GetActions", None)}
        read = {"children": self._refs, "extents": self._box, "actions": self._action_names}
        sent = []
        for dest, path, what in questions:
            iface, method, args = ask[what]
            msg = QDBusMessage.createMethodCall(dest, path, iface, method)
            if args:
                msg.setArguments(args)
            sent.append(bus.asyncCall(msg, timeout=timeout_ms))
        out = []
        for (_dest, _path, what), call in zip(questions, sent):
            ok, value = self._answer(dbus_wait.finish(call))
            out.append(read.get(what, lambda v: v)(value) if ok else None)
        return out

    def _get_role(self, dest: str, path: str) -> str:
        ok, val = self._call_qt(dest, path, "org.a11y.atspi.Accessible", "GetRoleName")
        return str(val or "") if ok else ""

    def _get_children(self, dest: str, path: str) -> list[tuple[str, str]]:
        ok, val = self._call_qt(dest, path, "org.a11y.atspi.Accessible", "GetChildren")
        return self._refs(val) if ok else []

    @staticmethod
    def _refs(val: Any) -> list[tuple[str, str]]:
        refs: list[tuple[str, str]] = []
        for item in val if isinstance(val, (list, tuple)) else ():
            if isinstance(item, (list, tuple)) and len(item) == 2:
                b, p = str(item[0] or ""), str(item[1] or "")
                if b and p:
                    refs.append((b, p))
        return refs

    def _get_text(self, dest: str, path: str, max_len: int = 4096) -> str:
        ok, val = self._call_qt(dest, path, "org.a11y.atspi.Text", "GetText", [0, int(max_len)])
        return str(val or "") if ok else ""

    def _get_actions(self, dest: str, path: str) -> tuple[str, ...]:
        ok, val = self._call_qt(dest, path, "org.a11y.atspi.Action", "GetActions")
        return self._action_names(val) if ok else ()

    @staticmethod
    def _action_names(val: Any) -> tuple[str, ...]:
        out: list[str] = []
        for row in val if isinstance(val, (list, tuple)) else ():
            if isinstance(row, (list, tuple)) and row and row[0]:
                out.append(str(row[0]))
        return tuple(out)

    def _get_interfaces(self, dest: str, path: str) -> tuple[str, ...]:
        ok, val = self._call_qt(dest, path, "org.a11y.atspi.Accessible", "GetInterfaces")
        if not ok or not isinstance(val, (list, tuple)):
            return ()
        return tuple(str(x) for x in val if x)

    def get_extents(self, dest: str, path: str, *, coord_type: int = 1) -> dict[str, int] | None:
        """Read (x, y, width, height) of an AT-SPI Component (coord_type=1 window-relative, 0 screen)."""
        from .portal_input import _dbus_uint32
        ok, val = self._call_qt(dest, path, "org.a11y.atspi.Component", "GetExtents", [_dbus_uint32(int(coord_type))])
        return self._box(val) if ok else None

    @staticmethod
    def _box(val: Any) -> dict[str, int] | None:
        if isinstance(val, (list, tuple)) and len(val) == 4 and all(isinstance(n, (int, float)) for n in val):
            x, y, w, h = (int(val[0]), int(val[1]), int(val[2]), int(val[3]))
            if w > 0 and h > 0:
                return {"x": x, "y": y, "width": w, "height": h}
        return None

    def title_bar(self, top: dict[str, str], frame: tuple[int, int]) -> tuple[int, int]:
        """How far the inside of a window begins from the corner of its frame; positions in the tree count from the inside."""
        inside = self.get_extents(top["bus_name"], top["path"])
        if not inside or not 0 <= frame[0] - inside["width"] <= 40 or not 0 <= frame[1] - inside["height"] <= 90:
            return 0, 0
        side = (frame[0] - inside["width"]) // 2
        return side - inside["x"], frame[1] - inside["height"] - side - inside["y"]

    def _process_of(self, app: dict[str, str]) -> int:
        ok, owner = self._call_qt("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetConnectionUnixProcessID", [app["bus_name"]])
        owner = owner[0] if isinstance(owner, (list, tuple)) and owner else owner
        return owner if ok and type(owner) is int else 0

    def list_applications(self, *, cancel_event=None) -> list[dict[str, str]]:
        refs = self._get_children("org.a11y.atspi.Registry", "/org/a11y/atspi/accessible/root")
        apps: list[dict[str, str]] = []
        for bus_name, path in refs:
            if cancel_event and cancel_event.is_set():
                break
            name = str(self._get_prop(bus_name, path, "org.a11y.atspi.Accessible", "Name") or "")
            if name:
                apps.append({"bus_name": bus_name, "path": path, "name": name})
        return apps

    def _check_not_auth_app(self, app_name: str) -> None:
        norm = _tr_norm(app_name)
        if any(b in norm for b in BLOCKED_AUTH_APPS) or BLOCKED_AUTH_TEXT_RE.search(app_name):
            raise PolicyError(
                "Güvenlik politikası gereği kimlik doğrulama, Polkit, KWallet veya parola pencereleriyle otomatik etkileşim yasaktır."
            )

    def _check_element_safe(self, elem: AccessibleElement) -> None:
        role_low = elem.role.casefold()
        if "password" in role_low:
            raise PolicyError("Parola alanlarıyla otomatik etkileşim güvenlik nedeniyle engellendi.")
        combined = f"{elem.name} {elem.description}"
        if BLOCKED_AUTH_TEXT_RE.search(combined):
            raise PolicyError("Güvenlik/yetkilendirme onay ögesiyle otomatik etkileşim engellendi.")

    def find_application(self, app_query: str, *, cancel_event=None) -> dict[str, str] | None:
        self._check_not_auth_app(app_query)
        if self.refuse_app is not None and (why := self.refuse_app(app_query)):
            raise PolicyError(why)
        q = _tr_norm(app_query)
        # Strip reverse-DNS desktop IDs (e.g. "org.kde.kcalc.desktop" -> "kcalc", "org.kde.kwrite" -> "kwrite")
        q_clean = re.sub(r"\.desktop$", "", q)
        q_stem = q_clean.rsplit(".", 1)[-1] if "." in q_clean else q_clean
        aliases = {q, q_clean, q_stem}
        alias_groups = (
            {"kcalc", "k hesap", "hesap makinesi", "hesap makinasi", "calculator", "bilimsel hesap makinesi"},
            {"kate", "kate metin düzenleyici"},
            {"kwrite", "kwrite metin düzenleyici", "metin duzenleyici", "metin düzenleyici", "not defteri"},
            {"dolphin", "dosya yoneticisi", "dosya yöneticisi", "files"},
            {"ark", "arşiv yöneticisi", "arsiv yoneticisi", "archive manager"},
            {"gwenview", "resim görüntüleyici", "resim goruntuleyici", "image viewer"},
            {"spectacle", "ekran görüntüsü", "ekran goruntusu", "screenshot"},
            {"haruna", "haruna medya oynatıcı", "video oynatıcı"},
            {"filelight", "disk kullanım"},
            {"kinfocenter", "bilgi merkezi", "info center", "sistem bilgisi"},
            {"plasma-systemmonitor", "sistem izleyicisi", "system monitor"},
            {"systemsettings", "sistem ayarları", "sistem ayarlari", "system settings"},
            {"konsole", "uçbirim", "ucbirim", "terminal"},
            {"brave", "brave-browser", "brave web browser"},
        )
        for grp in alias_groups:
            if aliases & grp:
                aliases.update(grp)
        aliases = {a for a in aliases if a}
        apps = self.list_applications(cancel_event=cancel_event)
        # Pass 1: exact normalized match
        for app in apps:
            aname = _tr_norm(app["name"])
            astem = aname.rsplit(".", 1)[-1] if "." in aname else aname
            if aname in aliases or astem in aliases:
                self._check_not_auth_app(app["name"])
                return app
        # Pass 2: bidirectional stem substring match (e.g. "kwrite" in "kwrite" / "kcalc" in "org.kde.kcalc")
        for app in apps:
            aname = _tr_norm(app["name"])
            if any((a in aname or (len(aname) >= 4 and aname in a)) for a in aliases if len(a) >= 3):
                self._check_not_auth_app(app["name"])
                return app
        return None

    def discover_elements(
        self,
        app_query: str,
        *,
        max_depth: int = 10,
        max_nodes: int = 320,
        role_filter: str = "",
        use_cache: bool = True,
        cache_ttl_s: float = 12.0,
        cancel_event=None,
    ) -> list[AccessibleElement]:
        app = self.find_application(app_query, cancel_event=cancel_event)
        if app is None:
            return []
        return self.discover_for_app(
            app,
            max_depth=max_depth,
            max_nodes=max_nodes,
            role_filter=role_filter,
            use_cache=use_cache,
            cache_ttl_s=cache_ttl_s,
            cancel_event=cancel_event,
        )

    def find_toplevel(self, app: dict[str, str], title: str, *, cancel_event=None) -> dict[str, str] | None:
        if not title:
            return None
        matches = []
        for bus_name, path in self._get_children(app["bus_name"], app["path"]):
            if cancel_event and cancel_event.is_set():
                return None
            if self._get_role(bus_name, path).casefold() not in {"frame", "window", "dialog"}:
                continue
            name = self._get_prop(bus_name, path, "org.a11y.atspi.Accessible", "Name")
            if name == title:
                matches.append(dict(app, bus_name=bus_name, path=path))
        return matches[0] if len(matches) == 1 else None

    def discover_for_app(
        self,
        app: dict[str, str],
        *,
        max_depth: int = 10,
        max_nodes: int = 320,
        role_filter: str = "",
        use_cache: bool = True,
        cache_ttl_s: float = 12.0,
        skip_menus: bool = False,
        prioritize_visible: bool = True,
        cancel_event=None,
    ) -> list[AccessibleElement]:
        app_label = str(app.get("name") or "")
        if app_label:
            self._check_not_auth_app(app_label)
            if self.refuse_app is not None and (why := self.refuse_app(app_label)):
                raise PolicyError(why)
        bus_key = app["bus_name"]
        role_needle = role_filter.strip().casefold()
        now = time.monotonic()
        if use_cache and not skip_menus:
            with self._cache_lock:
                cached = self._tree_cache.get(bus_key)
                if cached and cached[0] > now:
                    all_elems = cached[1]
                    return [e for e in all_elems if not role_needle or role_needle in e.role.casefold()]

        elements: list[AccessibleElement] = []
        queue: deque[tuple[str, str, int]] = deque([(app["bus_name"], app["path"], 0)])
        deferred_menus: deque[tuple[str, str, int]] = deque()
        visited: set[tuple[str, str]] = set()
        action_roles = frozenset({
            "push button", "push button menu", "button menu", "toggle button", "check box", "radio button",
            "menu item", "page tab", "combo box", "tree item", "list item",
        })
        text_roles = frozenset({"text", "label", "entry", "spin button", "status bar", "document frame", "document text"})
        skip_roles = frozenset({"menu bar", "menu", "menu item", "tool bar"}) if skip_menus else frozenset()
        menu_container_roles = frozenset({"menu bar", "menu", "popup menu"})

        while (queue or deferred_menus) and len(visited) < max_nodes:
            if cancel_event and cancel_event.is_set():
                break
            bus_name, path, depth = queue.popleft() if queue else deferred_menus.popleft()
            if (bus_name, path) in visited:
                continue
            visited.add((bus_name, path))

            role = self._get_role(bus_name, path)
            role_low = role.casefold()
            if "password" in role_low or role_low in skip_roles:
                continue
            name = str(self._get_prop(bus_name, path, "org.a11y.atspi.Accessible", "Name") or "")
            desc = ""
            text = ""
            actions: tuple[str, ...] = ()
            if role_low in action_roles:
                desc = str(self._get_prop(bus_name, path, "org.a11y.atspi.Accessible", "Description") or "")
                actions = self._get_actions(bus_name, path)
            elif role_low in text_roles:
                text = self._get_text(bus_name, path, max_len=1024)

            elements.append(AccessibleElement(
                bus_name=bus_name,
                path=path,
                name=name,
                role=role,
                description=desc,
                text=text,
                actions=actions,
            ))

            if depth < max_depth:
                target_q = deferred_menus if (prioritize_visible and role_low in menu_container_roles) else queue
                for cb, cp in self._get_children(bus_name, path):
                    if (cb, cp) not in visited:
                        target_q.append((cb, cp, depth + 1))

        if use_cache and not skip_menus and elements and not (cancel_event and cancel_event.is_set()):
            with self._cache_lock:
                # Bounded cache: max 12 apps
                if len(self._tree_cache) >= 12:
                    oldest = min(self._tree_cache.items(), key=lambda kv: kv[1][0])[0]
                    self._tree_cache.pop(oldest, None)
                self._tree_cache[bus_key] = (time.monotonic() + cache_ttl_s, list(elements))

        return [e for e in elements if not role_needle or role_needle in e.role.casefold()]

    def read_direct_text(self, elem: AccessibleElement) -> str:
        """Fast targeted read of a single accessible node without rescanning the tree."""
        txt = self._get_text(elem.bus_name, elem.path, max_len=2048)
        if txt:
            return txt
        return str(self._get_prop(elem.bus_name, elem.path, "org.a11y.atspi.Accessible", "Name") or "")

    def do_action(self, elem: AccessibleElement, action_index: int = 0, *, cancel_event=None) -> bool:
        if cancel_event and cancel_event.is_set():
            raise PolicyError("Etkileşim iptal edildi.")
        self._check_element_safe(elem)
        ok, val = self._call_qt(elem.bus_name, elem.path, "org.a11y.atspi.Action", "DoAction", [int(action_index)])
        return bool(ok and (val is True or val is None))

    def set_editable_text(self, elem: AccessibleElement, text: str, *, replace_all: bool = False, cancel_event=None) -> tuple[bool, str]:
        """Safely insert/set text in a non-sensitive AT-SPI EditableText control (e.g. Kate/KWrite)."""
        if cancel_event and cancel_event.is_set():
            raise PolicyError("Metin girişi iptal edildi.")
        self._check_element_safe(elem)
        from ..safety_constitution import is_actual_secret_payload
        if is_actual_secret_payload(text):
            raise PolicyError("Güvenlik politikası gereği gerçek parola, anahtar veya kimlik verisi otomatik yazılmaz.")
        if len(text) > 8000:
            raise PolicyError("Otomatik metin girişi en fazla 8.000 karakter olabilir.")
        if replace_all:
            ok, val = self._call_qt(elem.bus_name, elem.path, "org.a11y.atspi.EditableText", "SetTextContents", [text])
            if ok and val is not False:
                return True, self._get_text(elem.bus_name, elem.path, max_len=4096)
        ok, val = self._call_qt(
            elem.bus_name, elem.path, "org.a11y.atspi.EditableText", "InsertText", [0, text, len(text)]
        )
        if ok and val is not False:
            return True, self._get_text(elem.bus_name, elem.path, max_len=4096)
        return False, ""

    def verify_ref_fresh(self, ref_id: str) -> tuple[bool, SemanticRef | None, str]:
        """Verify a cached @eN ref is still live and matches its structural fingerprint (stale-element guard)."""
        with self._cache_lock:
            ref = self._ref_store.get(ref_id)
        if ref is None:
            return False, None, f"Referans bulunamadı ({ref_id}); önce güncel arayüz taraması (snapshot) alınmalı."
        if self.refuse_app is not None and (why := self.refuse_app(next(
                (a["name"] for a in self.list_applications() if a.get("bus_name") == ref.element.bus_name), "brave"))):
            return False, ref, why
        live_role = self._get_role(ref.element.bus_name, ref.element.path)
        live_name = str(self._get_prop(ref.element.bus_name, ref.element.path, "org.a11y.atspi.Accessible", "Name") or "")
        if not live_role:
            return False, ref, f"Öge artık erişilebilir değil ({ref_id} bayatladı / stale)."
        live_fp = hashlib.sha256(
            f"{ref.element.bus_name}|{ref.element.path}|{live_role}|{live_name}".encode("utf-8", errors="replace")
        ).hexdigest()[:16]
        if live_fp != ref.fingerprint:
            return False, ref, (
                f"Arayüz değişti ({ref_id} bayatladı: beklenen '{ref.element.role}/{ref.element.name}', "
                f"görülen '{live_role}/{live_name}'); kör tıklama engellendi."
            )
        return True, ref, ""

    def build_interactive_snapshot(
        self,
        app: dict[str, str],
        *,
        max_nodes: int = 240,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Capture compact filtered interactive AT-SPI tree with @eN refs, Collection check, and AX diff."""
        t0 = time.monotonic()
        root_ifaces = self._get_interfaces(app["bus_name"], app["path"])
        collection_supported = "org.a11y.atspi.Collection" in root_ifaces
        elems = self.discover_for_app(
            app, max_depth=16, max_nodes=max_nodes, use_cache=False, skip_menus=True, cancel_event=cancel_event
        )
        interactive_roles = frozenset({
            "push button", "toggle button", "check box", "radio button",
            "text", "entry", "spin button", "combo box", "page tab", "link", "label", "dialog", "alert",
        })
        filtered = [
            e for e in elems
            if (e.actions or e.role.casefold() in interactive_roles) and (e.name or e.text)
        ]

        rows: list[dict[str, Any]] = []
        current_fps: dict[str, str] = {}
        new_refs: dict[str, SemanticRef] = {}
        for idx, e in enumerate(filtered[:80], start=1):
            ref_id = f"@e{idx}"
            sref = SemanticRef.build(ref_id, e)
            new_refs[ref_id] = sref
            current_fps[sref.fingerprint] = f"[{e.role}] {e.name or e.text[:60]}"
            rows.append({
                "ref": ref_id,
                "role": e.role,
                "name": e.name[:80],
                "text": e.text[:100],
                "actions": list(e.actions),
                "fingerprint": sref.fingerprint,
            })

        app_key = app["bus_name"]
        with self._cache_lock:
            prev_fps = self._prev_snapshots.get(app_key, {})
            self._prev_snapshots[app_key] = current_fps
            self._ref_store.update(new_refs)

        added = [v for k, v in current_fps.items() if k not in prev_fps]
        removed = [v for k, v in prev_fps.items() if k not in current_fps]
        elapsed_ms = int(round((time.monotonic() - t0) * 1000))
        return {
            "read_only": True,
            "authority_granted": False,
            "app": app["name"],
            "bus_name": app_key,
            "collection_supported": collection_supported,
            "total_nodes_visited": len(elems),
            "interactive_count": len(rows),
            "elements": rows,
            "ax_diff": {"added_count": len(added), "removed_count": len(removed), "added_sample": added[:8]},
            "elapsed_ms": elapsed_ms,
        }


def _parse_simple_arithmetic(expression: str) -> tuple[list[str], str]:
    """Parse a bounded safe binary arithmetic expression (e.g. '25 * 48') into KCalc tokens + expected value."""
    cleaned = (
        expression.strip()
        .replace("çarpı", "*").replace("carpi", "*").replace("x", "*").replace("×", "*")
        .replace("bölü", "/").replace("bolu", "/").replace("÷", "/")
        .replace("artı", "+").replace("arti", "+")
        .replace("eksi", "-")
    )
    m = re.fullmatch(r"(\d{1,9}(?:[.,]\d{1,4})?)\s*([+\-*/])\s*(\d{1,9}(?:[.,]\d{1,4})?)", cleaned)
    if not m:
        raise PolicyError("Hesaplama ifadesi desteklenen basit dört işlem biçiminde değil (ör. '25 * 48').")
    a_str = m.group(1).replace(",", ".")
    op = m.group(2)
    b_str = m.group(3).replace(",", ".")
    a = Decimal(a_str)
    b = Decimal(b_str)
    if op == "/" and b == 0:
        raise PolicyError("Sıfıra bölme yapılamaz.")
    result = a / b if op == "/" else {"+": a + b, "-": a - b, "*": a * b}[op]
    if result == result.to_integral_value():
        expected = str(int(result))
    else:
        expected = format(result.normalize(), "f")
    tokens = list(a_str) + [op] + list(b_str) + ["="]
    return tokens, expected


def _same_calculator_value(display: str, expected: str) -> bool:
    """Compare the whole numeric display, permitting meaningful decimal rounding."""
    from decimal import Decimal, InvalidOperation
    from PySide6.QtCore import QLocale

    locale = QLocale()
    value = display.strip().replace("−", "-")
    if locale.groupSeparator():
        value = value.replace(locale.groupSeparator(), "")
    value = value.replace("\u00a0", "").replace("\u202f", "").replace(locale.decimalPoint(), ".")
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?(?:[eE][+-]?[0-9]{1,2})?", value):
        return False
    try:
        observed, target = Decimal(value), Decimal(expected)
        if observed == target:
            return True
        return (target != target.to_integral_value() and len(observed.as_tuple().digits) >= 8
                and abs(observed - target) <= Decimal("0.5").scaleb(observed.as_tuple().exponent))
    except InvalidOperation:
        return False


class DesktopInteractionService:
    """Reusable KDE Wayland desktop interaction service combining fast QtDBus AT-SPI & Portal consent."""

    def __init__(self, *, atspi: AtSpiBridge | None = None, portal_session=None, portal_input=None) -> None:
        self.atspi = atspi or AtSpiBridge()
        self.portal_session = portal_session
        self.portal_input = portal_input
        self.portal_action_handler = None

    def inspect_capabilities(self) -> dict[str, Any]:
        info = probe_desktop_interaction_capabilities()
        apps = self.atspi.list_applications() if info["atspi_bus_available"] else []
        info["atspi_visible_apps"] = [a["name"] for a in apps[:20]]
        lines = [
            f"Masaüstü etkileşim yetenekleri ({info['desktop'] or 'Linux'} · {info['session_type'] or 'bilinmiyor'}):",
            f"• AT-SPI erişilebilirlik veri yolu: {'Mevcut (yerel QtDBus)' if info['atspi_bus_available'] else 'Yok'} "
            f"(küresel bayrak: {'açık' if info['atspi_global_enabled'] else 'kapalı'}, görünen uygulama: {len(apps)})",
            f"• XDG RemoteDesktop Portal: {'Destekleniyor' if info['remote_desktop_portal'] else 'Yok'}"
            + (" (ConnectToEIS/libei destekli; kullanıcı portal onayı gerekli)" if info["remote_desktop_connect_to_eis"] else " (kullanıcı portal onayı gerekli)"),
            f"• XDG ScreenCast Portal: {'Destekleniyor' if info['screencast_portal'] else 'Yok'}",
            f"• libei / libeis: {'Kurulu' if info['libei_library'] else 'Yok'}",
            f"• KDE Wayland pencere modeli (TasksModel): {'Mevcut' if info['kde_tasks_model'] else 'Yok'}",
        ]
        return {"ok": True, "verified": True, "capabilities": info, "summary": "\n".join(lines)}

    def _wait_for_app(self, app_query: str, *, cancel_event=None) -> dict[str, str] | None:
        for delay in (0.0, 0.06, 0.1, 0.14, 0.2, 0.25, 0.3):
            if cancel_event and cancel_event.is_set():
                return None
            if delay:
                time.sleep(delay)
            app = self.atspi.find_application(app_query, cancel_event=cancel_event)
            if app is not None:
                return app
        return None

    def discover_controls(self, app_query: str, *, role: str = "", cancel_event=None) -> dict[str, Any]:
        require_normal_user()
        t0 = time.monotonic()
        app = self._wait_for_app(app_query, cancel_event=cancel_event)
        elems = (
            self.atspi.discover_for_app(app, role_filter=role, use_cache=False, skip_menus=True, cancel_event=cancel_event)
            if app is not None
            else []
        )
        elapsed_ms = int(round((time.monotonic() - t0) * 1000))
        if not elems:
            return {
                "ok": False,
                "verified": False,
                "elements": [],
                "elapsed_ms": elapsed_ms,
                "error": (
                    f"'{app_query}' için AT-SPI erişilebilir arayüz ögesi bulunamadı. "
                    "Uygulama açık değil veya erişilebilirlik köprüsü bu süreçte etkin değil."
                ),
                "summary": f"'{app_query}' için AT-SPI üzerinden erişilebilir öge görülmedi.",
            }
        safe_rows = [
            {"name": e.name, "role": e.role, "text": e.text[:120], "actions": list(e.actions)}
            for e in elems
            if e.name or e.text
        ]
        lines = [f"• [{r['role']}] {r['name'] or r['text']}" for r in safe_rows[:25]]
        wrapped = UntrustedContent.wrap(
            TrustBoundary.SCREEN_CONTENT, "\n".join(lines), origin_label=f"atspi:{app_query}"
        )
        return {
            "ok": True,
            "verified": True,
            "elements": safe_rows[:60],
            "elapsed_ms": elapsed_ms,
            "untrusted": wrapped,
            "summary": f"'{app_query}' içinde {len(safe_rows)} erişilebilir öge keşfedildi ({elapsed_ms} ms):\n" + "\n".join(lines[:15]),
        }

    def _control(self, app_query: str, control_name: str, *, cancel_event=None):
        elems = self.atspi.discover_elements(app_query, cancel_event=cancel_event)
        needle = _tr_norm(control_name)
        target = next(
            (e for e in elems if e.actions and (_tr_norm(e.name) == needle or _tr_norm(e.description) == needle)),
            None,
        )
        if target is None:
            target = next(
                (e for e in elems if e.actions and len(needle) >= 3 and (needle in _tr_norm(e.name) or needle in _tr_norm(e.description))),
                None,
            )
        return target

    def click_control(self, app_query: str, control_name: str, *, cancel_event=None) -> dict[str, Any]:
        require_normal_user()
        if cancel_event and cancel_event.is_set():
            return {"ok": False, "error": "Etkileşim iptal edildi."}
        target = self._control(app_query, control_name, cancel_event=cancel_event)
        if target is None:
            return {
                "ok": False,
                "verified": False,
                "error": f"'{app_query}' içinde '{control_name}' adlı tıklanabilir erişilebilir kontrol bulunamadı.",
                "summary": f"'{control_name}' kontrolü bulunamadı.",
            }
        ok = self.atspi.do_action(target, 0, cancel_event=cancel_event)
        return {
            "ok": ok,
            "verified": ok,
            "require_verified": True,
            "control": target.name,
            "role": target.role,
            "summary": f"AT-SPI üzerinden '{target.name}' ({target.role}) kontrolüne tıklandı." if ok else "Tıklama eylemi doğrulanamadı.",
        }

    def control_behind(self, capability: str, params: dict[str, Any]) -> tuple[str, str]:
        """(name, app) of the control a click would press. A part of a name is enough to click ("Gönd"), so the call's own
        words do not show what it presses."""
        if capability == "interaction.click_ref":
            ref = self.atspi._ref_store.get(str(params.get("ref") or ""))
            return (ref.element.name or ref.element.description, "") if ref is not None else ("", "")
        app = str(params.get("app") or "")
        target = self._control(app, str(params.get("control") or ""))
        return (target.name or target.description if target is not None else str(params.get("control") or "")), app

    def enter_text(self, app_query: str, text: str, *, field_name: str = "", replace_all: bool = False, cancel_event=None) -> dict[str, Any]:
        """Application-independent safe text entry into non-sensitive accessible text widgets (e.g. Kate/KWrite)."""
        require_normal_user()
        if cancel_event and cancel_event.is_set():
            return {"ok": False, "error": "Metin girişi iptal edildi."}
        # Wait briefly if app was just launched
        app = None
        for delay in (0.0, 0.08, 0.12, 0.18, 0.25, 0.35, 0.45):
            if cancel_event and cancel_event.is_set():
                return {"ok": False, "error": "Metin girişi iptal edildi."}
            if delay:
                time.sleep(delay)
            app = self.atspi.find_application(app_query, cancel_event=cancel_event)
            if app is not None:
                break
        if app is None:
            return {
                "ok": False,
                "verified": False,
                "error": f"'{app_query}' AT-SPI erişilebilirlik veri yolunda bulunamadı.",
                "summary": f"'{app_query}' erişilebilirlik ağacında görünmediği için metin girilemedi.",
            }

        elems = self.atspi.discover_for_app(app, max_depth=22, max_nodes=450, use_cache=False, skip_menus=True, cancel_event=cancel_event)
        candidates = [
            e for e in elems
            if e.role.casefold() in ("text", "entry", "document frame", "document text")
            and "password" not in e.role.casefold()
        ]
        # Autonomous recovery for editor welcome/start pages (e.g. KDE KWrite/Kate "Hoş Geldiniz" -> "Yeni Dosya" / "New File")
        if not candidates:
            welcome_new_labels = {
                "yeni dosya", "new file", "yeni belge", "new document",
                "bos belge", "boş belge", "blank document", "create new file",
            }
            new_doc_btn = next(
                (
                    e for e in elems
                    if e.role.casefold() == "push button"
                    and e.actions
                    and _tr_norm(e.name) in welcome_new_labels
                ),
                None,
            )
            if new_doc_btn is not None:
                if self.atspi.do_action(new_doc_btn, 0, cancel_event=cancel_event):
                    time.sleep(0.35)
                    self.atspi.invalidate_cache(app["bus_name"])
                    elems = self.atspi.discover_for_app(
                        app, max_depth=22, max_nodes=450, use_cache=False, skip_menus=True, cancel_event=cancel_event
                    )
                    candidates = [
                        e for e in elems
                        if e.role.casefold() in ("text", "entry", "document frame", "document text")
                        and "password" not in e.role.casefold()
                    ]
        if field_name.strip():
            fn = _tr_norm(field_name)
            matched = [e for e in candidates if fn in _tr_norm(e.name) or fn in _tr_norm(e.description)]
            if matched:
                candidates = matched
        if not candidates:
            return {
                "ok": False,
                "verified": False,
                "error": f"'{app_query}' içinde düzenlenebilir güvenli metin alanı bulunamadı.",
                "summary": f"'{app_query}' penceresinde erişilebilir metin alanı bulunamadı.",
            }

        # Prefer named/non-empty EditableText controls (e.g. KWrite document editor over hidden search inputs)
        editable_candidates = [
            cand for cand in candidates
            if any("EditableText" in iface for iface in self.atspi._get_interfaces(cand.bus_name, cand.path))
        ]
        ordered = sorted(
            editable_candidates or [candidates[-1]],
            key=lambda c: (not bool(c.name.strip() or c.text.strip()), c.role.casefold() not in ("document text", "document frame", "text")),
        )
        ok, observed = False, ""
        target = ordered[0]
        for cand in ordered:
            target = cand
            ok, observed = self.atspi.set_editable_text(cand, text, replace_all=replace_all, cancel_event=cancel_event)
            if ok and text.strip()[:40] in (observed or ""):
                break
        verified = bool(ok and text.strip()[:40] in (observed or ""))
        if verified:
            return {
                "ok": True,
                "verified": True,
                "app": app["name"],
                "role": target.role,
                "observed_text": observed[:500],
                "summary": f"'{app['name']}' içine AT-SPI EditableText ile metin yazıldı ve ekranda doğrulandı ({len(text)} karakter).",
            }
        return {
            "ok": False,
            "verified": False,
            "app": app["name"],
            "observed_text": observed[:300],
            "error": f"'{app['name']}' metin alanına yazma doğrulaması başarısız oldu.",
            "summary": f"'{app['name']}' metin alanına yazma doğrulanamadı.",
        }

    def read_state(self, app_query: str, *, cancel_event=None) -> dict[str, Any]:
        require_normal_user()
        app = self._wait_for_app(app_query, cancel_event=cancel_event)
        elems = (
            self.atspi.discover_for_app(app, max_nodes=180, use_cache=False, skip_menus=True, cancel_event=cancel_event)
            if app is not None
            else []
        )
        if not elems:
            return {
                "ok": False,
                "verified": False,
                "error": f"'{app_query}' erişilebilir arayüz durumu okunamadı.",
                "summary": f"'{app_query}' AT-SPI üzerinde bulunamadı.",
            }
        texts = [
            e.text.strip() or e.name.strip()
            for e in elems
            if (e.text.strip() or e.name.strip()) and e.role.casefold() in ("label", "text", "entry", "frame", "status bar", "panel")
        ]
        deduped = list(dict.fromkeys(texts))[:20]
        wrapped = UntrustedContent.wrap(
            TrustBoundary.SCREEN_CONTENT, "\n".join(deduped), origin_label=f"atspi-state:{app_query}"
        )
        return {
            "ok": True,
            "verified": True,
            "texts": deduped,
            "untrusted": wrapped,
            "summary": f"'{app_query}' erişilebilir durum metinleri:\n" + "\n".join(f"• {t}" for t in deduped[:10]),
        }

    def calculate_in_kcalc(self, expression: str, *, cancel_event=None) -> dict[str, Any]:
        """High-speed semantic AT-SPI calculation in KCalc with per-stage timing metrics."""
        require_normal_user()
        t_start = time.monotonic()
        timings: dict[str, int] = {}
        tokens, expected = _parse_simple_arithmetic(expression)

        # Stage 1: AT-SPI app discovery with tight adaptive backoff (25ms -> 50ms -> 100ms)
        t_app = time.monotonic()
        app = None
        for delay in (0.0, 0.025, 0.035, 0.05, 0.075, 0.1, 0.12, 0.15, 0.2, 0.25, 0.3, 0.35):
            if cancel_event and cancel_event.is_set():
                return {"ok": False, "error": "Hesap makinesi etkileşimi iptal edildi."}
            if delay:
                time.sleep(delay)
            app = self.atspi.find_application("kcalc", cancel_event=cancel_event)
            if app is not None:
                break
        timings["atspi_app_discovery_ms"] = int(round((time.monotonic() - t_app) * 1000))

        if app is None:
            return {
                "ok": False,
                "verified": False,
                "expected_math": expected,
                "timings_ms": timings,
                "error": (
                    "KCalc (Hesap Makinesi) AT-SPI erişilebilirlik ağacında görünmedi; "
                    "tuş gönderimi sahtelenmedi."
                ),
                "summary": "Hesap makinesi AT-SPI üzerinden erişilebilir görünmediği için düğmelere tıklanamadı.",
            }

        # Stage 2: Fast native QtDBus tree discovery (with short-lived cache on warm KCalc!)
        t_tree = time.monotonic()
        elems = self.atspi.discover_for_app(app, max_depth=10, max_nodes=320, use_cache=True, cancel_event=cancel_event)
        buttons = [e for e in elems if e.role.casefold() in ("push button", "toggle button") and e.actions]
        if not buttons:
            # Cold KCalc window might still be populating widgets — one fresh retry after 120ms
            time.sleep(0.12)
            self.atspi.invalidate_cache(app["bus_name"])
            elems = self.atspi.discover_for_app(app, max_depth=10, max_nodes=320, use_cache=False, cancel_event=cancel_event)
            buttons = [e for e in elems if e.role.casefold() in ("push button", "toggle button") and e.actions]
        timings["tree_scan_ms"] = int(round((time.monotonic() - t_tree) * 1000))

        if not buttons:
            return {
                "ok": False,
                "verified": False,
                "expected_math": expected,
                "timings_ms": timings,
                "error": "KCalc penceresi bulundu ancak erişilebilir düğmeler okunamadı.",
                "summary": "KCalc düğmeleri AT-SPI üzerinden okunamadı.",
            }

        display_nodes = [e for e in elems if e.role.casefold() in ("text", "entry")]

        token_aliases = {
            "0": ("0", "sıfır", "sifir", "zero"),
            "1": ("1", "bir", "one"),
            "2": ("2", "iki", "two"),
            "3": ("3", "üç", "uc", "three"),
            "4": ("4", "dört", "dort", "four"),
            "5": ("5", "beş", "bes", "five"),
            "6": ("6", "altı", "alti", "six"),
            "7": ("7", "yedi", "seven"),
            "8": ("8", "sekiz", "eight"),
            "9": ("9", "dokuz", "nine"),
            "*": ("×", "*", "x", "çarp", "çarpma", "multiply"),
            "/": ("÷", "/", "böl", "bölme", "divide"),
            "+": ("+", "topla", "toplama", "plus"),
            "-": ("−", "-", "çıkar", "çıkarma", "minus"),
            "=": ("=", "eşittir", "esittir", "sonuç", "equals"),
            ".": (".", ",", "ondalık işareti", "ondalık", "decimal"),
            "AC": ("tümünü temizle", "ac", "clear all", "temizle"),
        }

        def find_btn(tok: str) -> AccessibleElement | None:
            candidates = {_tr_norm(tok)}
            candidates.update(_tr_norm(a) for a in token_aliases.get(tok, ()))
            for b in buttons:
                bn = _tr_norm(b.name)
                bd = _tr_norm(b.description)
                if bn in candidates or bd in candidates:
                    return b
            for b in buttons:
                bn = _tr_norm(b.name)
                if any(len(c) >= 3 and c in bn for c in candidates):
                    return b
            return None

        # Qt's accessibility action returns before the button's animated click.
        # Wait for each action to settle before sending the next key.
        t_click = time.monotonic()
        ac_btn = find_btn("AC")
        if ac_btn is not None:
            self.atspi.do_action(ac_btn, 0, cancel_event=cancel_event)
            if cancel_event and cancel_event.wait(0.12):
                return {"ok": False, "error": "Hesap makinesi etkileşimi iptal edildi."}
            if cancel_event is None:
                time.sleep(0.12)

        clicked: list[str] = []
        for tok in tokens:
            if cancel_event and cancel_event.is_set():
                return {"ok": False, "error": "Hesap makinesi etkileşimi iptal edildi."}
            btn = find_btn(tok)
            if btn is None:
                self.atspi.invalidate_cache(app["bus_name"])
                return {
                    "ok": False,
                    "verified": False,
                    "expected_math": expected,
                    "clicked": clicked,
                    "timings_ms": timings,
                    "error": f"KCalc içinde '{tok}' düğmesi AT-SPI üzerinden bulunamadı.",
                    "summary": f"KCalc'te '{tok}' düğmesi bulunamadı (tıklananlar: {' '.join(clicked)}).",
                }
            if not self.atspi.do_action(btn, 0, cancel_event=cancel_event):
                self.atspi.invalidate_cache(app["bus_name"])
                return {
                    "ok": False,
                    "verified": False,
                    "error": f"KCalc '{tok}' düğmesi tıklanamadı.",
                }
            clicked.append(btn.name or tok)
            if cancel_event and cancel_event.wait(0.12):
                return {"ok": False, "error": "Hesap makinesi etkileşimi iptal edildi."}
            if cancel_event is None:
                time.sleep(0.12)
        timings["clicks_ms"] = int(round((time.monotonic() - t_click) * 1000))

        # Stage 4: Fast targeted display verification (reads cached display widgets directly — NO full tree rescan!)
        t_ver = time.monotonic()
        matched_display = ""
        display_candidates: list[str] = []

        # Qt's accessibility DoAction can complete before the equals button's
        # animated click changes the reading. Read the display after it settles.
        for attempt_wait in (0.12, 0.06, 0.12):
            time.sleep(attempt_wait)
            display_candidates.clear()
            for node in display_nodes:
                val = self.atspi.read_direct_text(node).strip()
                if val and any(ch.isdigit() for ch in val):
                    display_candidates.append(val)
                    if _same_calculator_value(val, expected):
                        matched_display = val
                        break
            if matched_display:
                break
        timings["verify_ms"] = int(round((time.monotonic() - t_ver) * 1000))
        timings["total_ms"] = int(round((time.monotonic() - t_start) * 1000))

        if matched_display:
            return {
                "ok": True,
                "verified": True,
                "calc_result": expected,
                "display_text": matched_display,
                "clicked": clicked,
                "timings_ms": timings,
                "summary": (
                    f"KCalc üzerinde AT-SPI ile semantik olarak '{expression}' hesaplandı "
                    f"({len(clicked)} tuş, {timings['total_ms']} ms) ve ekranda **{matched_display}** sonucu doğrulandı."
                ),
            }
        return {
            "ok": False,
            "verified": False,
            "calc_result": expected,
            "clicked": clicked,
            "display_candidates": display_candidates[:8],
            "timings_ms": timings,
            "error": f"KCalc düğmeleri tıklandı ({' '.join(clicked)}) ancak ekranda beklenen '{expected}' sonucu doğrulanamadı.",
            "summary": (
                f"KCalc düğmeleri tıklandı ancak ekran metninde '{expected}' doğrulanamadı "
                f"(görülen metinler: {', '.join(display_candidates[:5]) or 'yok'})."
            ),
        }

    def snapshot_app(self, app_query: str, *, cancel_event=None) -> dict[str, Any]:
        """Take a compact, filtered AT-SPI snapshot with stable @eN refs and AX diff."""
        require_normal_user()
        app = self._wait_for_app(app_query, cancel_event=cancel_event)
        if app is None:
            return {
                "ok": False,
                "verified": False,
                "error": f"'{app_query}' AT-SPI erişilebilirlik veri yolunda bulunamadı.",
                "summary": f"'{app_query}' için anlık erişilebilirlik görüntüsü alınamadı.",
            }
        snap = self.atspi.build_interactive_snapshot(app, cancel_event=cancel_event)
        lines = [f"• {r['ref']} [{r['role']}] {r['name'] or r['text']}" for r in snap["elements"][:20]]
        wrapped = UntrustedContent.wrap(
            TrustBoundary.SCREEN_CONTENT, "\n".join(lines), origin_label=f"atspi-snapshot:{app['name']}"
        )
        return {
            "ok": True,
            "verified": True,
            **snap,
            "untrusted": wrapped,
            "summary": (
                f"'{app['name']}' etkileşimli anlık görünümü ({snap['interactive_count']} öge, "
                f"Collection={'destekli' if snap['collection_supported'] else 'yok'}, {snap['elapsed_ms']} ms):\n"
                + "\n".join(lines[:14])
            ),
        }

    def click_ref(self, ref_id: str, *, cancel_event=None) -> dict[str, Any]:
        """Click a previously snapshotted @eN ref after verifying it is NOT stale."""
        require_normal_user()
        fresh, sref, err = self.atspi.verify_ref_fresh(ref_id)
        if not fresh or sref is None:
            return {"ok": False, "verified": False, "stale": True, "error": err, "summary": err}
        ok = self.atspi.do_action(sref.element, 0, cancel_event=cancel_event)
        return {
            "ok": ok,
            "verified": ok,
            "require_verified": True,
            "ref": ref_id,
            "control": sref.element.name,
            "role": sref.element.role,
            "summary": f"'{ref_id}' ({sref.element.name or sref.element.role}) doğrulandı ve tıklandı." if ok else f"'{ref_id}' tıklanamadı.",
        }

    def dismiss_unexpected_dialog(self, app_query: str, *, cancel_event=None) -> dict[str, Any]:
        """Safely dismiss an unexpected non-auth dialog by its Cancel or Close button. Never by one that gives up the
        user's unsaved work ("Kaydetme", or "Hayır" where saving is asked), and by OK only when there is nothing else to press."""
        require_normal_user()
        app = self._wait_for_app(app_query, cancel_event=cancel_event)
        if app is None:
            return {"ok": False, "verified": False, "error": f"'{app_query}' AT-SPI üzerinde bulunamadı."}
        elems = self.atspi.discover_for_app(app, max_depth=10, max_nodes=200, use_cache=False, skip_menus=True, cancel_event=cancel_event)
        # Only a dialog: "İptal" in the window itself would break off a download or an installation.
        dialog = next((e for e in reversed(elems) if e.role.casefold() in ("dialog", "alert")), None)
        elems = self.atspi.discover_for_app({"bus_name": dialog.bus_name, "path": dialog.path}, max_depth=10, max_nodes=200, use_cache=False,
                                            skip_menus=True, cancel_event=cancel_event) if dialog else []
        buttons = [e for e in elems if e.actions and e.role.casefold() in ("push button", "button")]
        by_name = {}
        for b in buttons:
            by_name.setdefault(_tr_norm(b.name).replace("&", "").strip(" ."), b)
        # "Save changes?" is asked: only leaving the question open keeps the work.
        asks_to_save = any(re.search(r"kayde[dt]|kaybol|kaybed|sakla|geri yukle|geri yükle|kurtar|\bkoru|\bkeep|recover|restore|\bsav(?:e|ing)|discard|\blos[et]|unsaved", _tr_norm(str(e.name or ""))) for e in elems)
        # A form somebody filled in: closing it in any way loses what was typed. A question about a document has a button for that.
        filled = any(e.role.casefold() in ("text", "entry") and str(getattr(e, "text", "") or "").strip() for e in elems)
        order = ["iptal", "cancel", "vazgeç", "vazgec"]
        if filled and by_name.keys() & {"kaydet", "save", "uygula", "apply"} and not by_name.keys() & {"kaydetme", "don't save", "don’t save", "discard"}:
            order = []
        elif not asks_to_save:
            order += ["hayır", "hayir", "no", "kapat", "close"]
            if len(by_name) == 1:
                order += ["tamam", "ok"]
        target = next((by_name[name] for name in order if name in by_name), None)
        if target is None:
            return {
                "ok": False,
                "verified": False,
                "error": f"'{app['name']}' içinde güvenle kapatılacak bir diyalog düğmesi (İptal/Kapat) bulunamadı; kaydedilmemiş iş varsa ne yapılacağını kullanıcıya sor.",
                "summary": f"'{app['name']}' üzerinde bekleyen güvenli diyalog düğmesi görülmedi.",
            }
        ok = self.atspi.do_action(target, 0, cancel_event=cancel_event)
        dismissed = False
        if ok:
            # Verify the dialog button actually closed (up to 600ms)
            for _ in range(12):
                time.sleep(0.05)
                if not self.atspi._get_role(target.bus_name, target.path):
                    dismissed = True
                    break
        return {
            "ok": ok and dismissed,
            "verified": ok and dismissed,
            "control": target.name,
            "summary": (
                f"'{app['name']}' üzerindeki beklenmedik diyalog güvenli biçimde kapatıldı ('{target.name}')."
                if (ok and dismissed)
                else f"'{app['name']}' üzerindeki '{target.name}' düğmesine tıklandı ancak diyaloğun kapandığı doğrulanamadı."
            ),
        }

    def portal_input_action(self, kind: str, payload: dict[str, Any], *, cancel_event=None) -> dict[str, Any]:
        """Authorized RemoteDesktop portal keyboard/pointer/scroll gate; never bypasses portal consent."""
        if cancel_event and cancel_event.is_set():
            return {"ok": False, "error": "Girdi işlemi iptal edildi."}
        if kind == "type_text":
            text = str(payload.get("text", ""))
            from ..safety_constitution import is_actual_secret_payload
            if is_actual_secret_payload(text):
                raise PolicyError("Güvenlik nedeniyle gerçek parola, anahtar veya kimlik verisi otomatik yazılmaz.")
        if self.portal_action_handler is not None:
            return self.portal_action_handler(kind, payload, cancel_event=cancel_event)
        if self.portal_input is not None:
            return self.portal_input.execute_action(kind, payload, cancel_event=cancel_event)
        if self.portal_session is None or not getattr(self.portal_session, "active", False):
            return {
                "ok": False,
                "verified": False,
                "requires_portal_consent": True,
                "error": (
                    "KDE Wayland üzerinde klavye/fare veya kaydırma girdisi göndermek için aktif "
                    "XDG RemoteDesktop Portal kullanıcı izni gerekir. Portal onayı atlanmaz."
                ),
                "summary": (
                    "Bu etkileşim için fiziksel KDE RemoteDesktop Portal izni gerekli; "
                    "izin olmadan otomatik girdi gönderilmedi."
                ),
            }
        return {
            "ok": False,
            "verified": False,
            "requires_portal_consent": True,
            "error": "Mevcut oturum yalnızca ekran paylaşımı (ScreenCast) modundadır; uzaktan girdi etkin değil.",
            "summary": "Aktif oturumda girdi enjeksiyonu kapalı; portal kısıtı korundu.",
        }

    def register_capabilities(self, registry: CapabilityRegistry) -> None:
        specs = [
            CapabilitySpec(
                name="interaction.probe",
                title_tr="Masaüstü etkileşim yeteneklerini denetle",
                description_tr="AT-SPI, XDG Portal, libei ve KDE pencere köprüsünün canlı durumunu raporlar.",
                category="interaction",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.inspect_capabilities(),
                source="interaction",
            ),
            CapabilitySpec(
                name="interaction.discover",
                title_tr="Erişilebilir arayüz ögelerini keşfet",
                description_tr="AT-SPI üzerinden bir uygulamanın semantik düğme ve metin ögelerini keşfeder.",
                category="interaction",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["app"],
                    "properties": {
                        "app": {"type": "string", "minLength": 1, "maxLength": 120},
                        "role": {"type": "string", "maxLength": 60},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.discover_controls(
                    p["app"], role=p.get("role", ""), cancel_event=h.cancel_event
                ),
                source="interaction",
            ),
            CapabilitySpec(
                name="interaction.read_state",
                title_tr="Uygulama erişilebilir durumunu oku",
                description_tr="AT-SPI üzerinden uygulamanın görünür metin ve durum alanlarını okur.",
                category="interaction",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["app"],
                    "properties": {"app": {"type": "string", "minLength": 1, "maxLength": 120}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.read_state(p["app"], cancel_event=h.cancel_event),
                source="interaction",
            ),
            CapabilitySpec(
                name="interaction.click_control",
                title_tr="Erişilebilir kontrolü semantik tıkla",
                description_tr="AT-SPI Action arayüzü ile koordinatsız olarak belirtilen kontrolü etkinleştirir.",
                category="interaction",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["app", "control"],
                    "properties": {
                        "app": {"type": "string", "minLength": 1, "maxLength": 120},
                        "control": {"type": "string", "minLength": 1, "maxLength": 120},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.click_control(
                    p["app"], p["control"], cancel_event=h.cancel_event
                ),
                source="interaction",
            ),
            CapabilitySpec(
                name="interaction.set_text",
                title_tr="Erişilebilir metin alanına güvenli yazı yaz",
                description_tr="Parola dışı uygulamalarda (ör. Kate/KWrite) AT-SPI EditableText ile metin yazar ve doğrular.",
                category="interaction",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                timeout_s=15.0,
                input_schema={
                    "type": "object",
                    "required": ["app", "text"],
                    "properties": {
                        "app": {"type": "string", "minLength": 1, "maxLength": 120},
                        "text": {"type": "string", "minLength": 1, "maxLength": 8000},
                        "field_name": {"type": "string", "maxLength": 120},
                        "replace_all": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.enter_text(
                    p["app"],
                    p["text"],
                    field_name=str(p.get("field_name", "")),
                    replace_all=bool(p.get("replace_all", False)),
                    cancel_event=h.cancel_event,
                ),
                source="interaction",
            ),
            CapabilitySpec(
                name="interaction.kcalc_compute",
                title_tr="Hesap makinesinde semantik hesaplama yap",
                description_tr="KCalc üzerinde AT-SPI düğmelerine tıklayarak dört işlem yapar ve sonucu ekrandan doğrular.",
                category="interaction",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                timeout_s=15.0,
                input_schema={
                    "type": "object",
                    "required": ["expression"],
                    "properties": {"expression": {"type": "string", "minLength": 3, "maxLength": 60}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.calculate_in_kcalc(p["expression"], cancel_event=h.cancel_event),
                source="interaction",
            ),
            CapabilitySpec(
                name="interaction.portal_input",
                title_tr="Klavye/fare/kaydırma girdisi (Portal)",
                description_tr="Hedef uygulama (payload.target_app) için KDE portal izni gerekirse ister ve onay sonucu gelince sürer. shortcut için payload.combo kullan. Uygulama sonucunu yeniden oku.",
                category="interaction",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=False,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["kind"],
                    "properties": {
                        "kind": {"type": "string", "enum": ["type_text", "shortcut", "scroll", "pointer_move", "pointer_click"]},
                        "payload": {"type": "object", "additionalProperties": True},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.portal_input_action(
                    p["kind"], p.get("payload") or {}, cancel_event=h.cancel_event
                ),
                source="interaction",
            ),
            CapabilitySpec(
                name="interaction.snapshot",
                title_tr="Erişilebilir arayüz anlık görüntüsü al (@eN referanslı)",
                description_tr="Uygulamanın filtrelenmiş etkileşimli AT-SPI ağacını kararlı @eN referansları ve AX farkıyla çıkarır.",
                category="interaction",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["app"],
                    "properties": {"app": {"type": "string", "minLength": 1, "maxLength": 120}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.snapshot_app(p["app"], cancel_event=h.cancel_event),
                source="interaction",
            ),
            CapabilitySpec(
                name="interaction.click_ref",
                title_tr="Kararlı @eN arayüz ögesine tıkla (bayatlama korumalı)",
                description_tr="Önceki anlık görüntüdeki @eN ögesinin hâlâ geçerli olduğunu doğrulayıp tıklar.",
                category="interaction",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["ref"],
                    "properties": {"ref": {"type": "string", "minLength": 2, "maxLength": 20}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.click_ref(p["ref"], cancel_event=h.cancel_event),
                source="interaction",
            ),
            CapabilitySpec(
                name="interaction.dismiss_dialog",
                title_tr="Beklenmedik uygulama diyaloğunu güvenle kapat",
                description_tr="Kimlik penceresi dışındaki diyaloglarda İptal/Kapat/Kaydetme düğmesiyle güvenli kurtarma yapar.",
                category="interaction",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["app"],
                    "properties": {"app": {"type": "string", "minLength": 1, "maxLength": 120}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.dismiss_unexpected_dialog(p["app"], cancel_event=h.cancel_event),
                source="interaction",
            ),
        ]
        for spec in specs:
            registry.register(spec, replace=True)
