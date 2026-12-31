"""Thin replaceable Desktop Backend adapter integrating pinned `agent-sh/computer-use-linux` over MCP.

Architectural & Security Design:
- Primary desktop backend: `agent-sh/computer-use-linux` (MIT, Rust; reviewed versions in computer_use.DIGESTS), pinned & SHA-256 verified
  selected by `.tools/computer-use/current`.
- Strictly portal-only & zero shell bypass:
  * Blocks `run_shell`, `js`, `js_reset`, `setup_accessibility`, `setup_window_targeting`, `complete_interaction`.
  * Forces `COMPUTER_USE_LINUX_FORCE_PORTAL_POINTER=1`, `COMPUTER_USE_LINUX_FORCE_PORTAL_KEYBOARD=1`,
    and `COMPUTER_USE_LINUX_PERSIST_REMOTE_DESKTOP=0` so `/dev/uinput` is never used to bypass KDE Wayland portal consent.
- Lazy on-demand startup (~5-10 ms, ~25 MiB RSS) with 60s automatic idle teardown (`0 MiB` permanent RAM).
- Automatic fallback to Yaver's native QtDBus `AtSpiBridge` + `KdeWindowBridge` + `psutil` when unavailable.
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import math
import os
import re
from contextlib import contextmanager, nullcontext
from pathlib import Path
import threading
import time
import unicodedata
from types import SimpleNamespace
from typing import Any

from ..security import PolicyError
from .control_presence import NEW_MESSAGE_TR, TAKEOVER_TR, ControlPresence, UserTakeover
from ..computer_use import DesktopInputLease, active_binary, editable_readback_query, qt_editable_matches
from .contracts import CapabilitySpec, RiskLevel, TrustBoundary, UntrustedContent
from .mcp_client import McpClientError, McpServerConfig, McpStdioClient
from .registry import CapabilityRegistry


BLOCKED_CUL_TOOLS = (
    "run_shell",
    "js",
    "js_reset",
    "setup_accessibility",
    "setup_window_targeting",
    "complete_interaction",
)

READONLY_CUL_TOOLS = (
    "doctor",
    "list_windows",
    "focused_window",
    "list_apps",
    "get_app_state",
    "get_tree_page",
    "screenshot",
)

PORTAL_SAFE_ENV_ALLOWLIST = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "XDG_RUNTIME_DIR",
    "WAYLAND_DISPLAY",
    "DBUS_SESSION_BUS_ADDRESS",
    "XDG_CURRENT_DESKTOP",
    "XDG_SESSION_TYPE",
    "DISPLAY",
)

PORTAL_SAFE_ENV_OVERRIDES = (
    ("COMPUTER_USE_LINUX_FORCE_PORTAL_POINTER", "1"),
    ("COMPUTER_USE_LINUX_FORCE_PORTAL_KEYBOARD", "1"),
    ("COMPUTER_USE_LINUX_PERSIST_REMOTE_DESKTOP", "0"),
    ("COMPUTER_USE_LINUX_NOTIFY_ON_COMPLETE", "0"),
)


def default_computer_use_linux_binary() -> Path:
    return active_binary()[1]


def verify_pinned_binary(path: Path, expected_sha256: str | None = None) -> tuple[bool, str]:
    """Verify the local pinned binary exists, is a regular non-world-writable executable, and matches SHA-256."""
    if not path.is_file() or path.is_symlink():
        return False, f"İkili bulunamadı: {path}"
    try:
        st = path.stat()
        if st.st_mode & 0o022 or st.st_uid != os.getuid():
            return False, "İkili dosyanın sahibi veya yazma izinleri geçersiz."
        if not os.access(path, os.X_OK):
            return False, "İkili çalıştırılabilir değil."
        if expected_sha256 is None:
            expected_sha256 = active_binary()[2]
        if expected_sha256:
            h = hashlib.sha256()
            with path.open("rb") as f:
                for chunk in iter(lambda: f.read(131072), b""):
                    h.update(chunk)
            actual = h.hexdigest()
            if actual != expected_sha256:
                return False, f"SHA-256 uyuşmazlığı: beklenen {expected_sha256[:12]}…, gerçek {actual[:12]}…"
        return True, "İkili SHA-256 özeti doğrulandı."
    except OSError as exc:
        return False, str(exc)


def _portal_window_note(window: dict[str, Any] | None) -> str:
    """KWin keeps KDE Portal windows out of screen casts: say what is really in front."""
    if not window:
        return ""
    from .portal_dialogs import classify_portal_window
    kind = classify_portal_window(str(window.get("app_id") or window.get("wm_class") or ""), str(window.get("title") or ""))
    if kind == "file_dialog":
        return (f"\nNOT: Odakta KDE dosya penceresi var ('{str(window.get('title') or '')[:80]}'); KDE bu pencereyi ekran "
                "paylaşımından gizler, bu karede görünmez. Tıklama/koordinat kullanma; desktop.file_dialog_select ile yolu ver.")
    if kind == "protected":
        return ("\nNOT: Odakta KDE izin penceresi var (ekran paylaşımında görünmez). Bunu yalnız kullanıcı yanıtlar; "
                "kullanıcıya bildir ve bekle.")
    return ""


def _without_protected_accessibility_nodes(value):
    if isinstance(value, list):
        return [node for item in value if (node := _without_protected_accessibility_nodes(item)) is not None]
    if isinstance(value, dict):
        role = str(value.get("role") or "").casefold()
        if "password" in role or value.get("is_password") is True:
            return None
        return {key: _without_protected_accessibility_nodes(item) for key, item in value.items()}
    return value


_HERE = threading.local()  # what this thread is doing: the task it serves, reading an address, switching tabs
_PRESS_ACTIONS = ("click", "press", "activate", "invoke", "jump", "toggle")

_ROLE_WORD_RE = re.compile(
    r"(?i)\s+(?:düğme|buton|sekme|bağlantı|menü|simge|kutu|alan|seçenek|button|tab|link|menu|icon|field)(?:si|su|sü|sı|i|ı|u|ü|yu|yü)?$")


def visible_name(name: str) -> str:
    """“Fork düğmesi” is written on the screen as “Fork”: the kind of control is not part of its text."""
    plain = str(name or "").strip().strip("“”\"'‘’").strip()
    return _ROLE_WORD_RE.sub("", plain).strip().strip("“”\"'‘’").strip() or plain


def _page_title(window: dict[str, Any]) -> str:
    """A page's title without the counters and marks that change while it stays open."""
    return re.sub(r"^\s*(?:\(\d+\+?\)|[*•●])\s*", "", str(window.get("title") or "")).strip()


_MIXED_UP = str.maketrans("0158|!", "oissii")


def _plain_word(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", str(text or "").casefold()) if not unicodedata.combining(ch)).replace("ı", "i")


def _misread(seen: str, judged: str) -> bool:
    """The same word with the reader's slips: look-alike signs, and one other letter in five. A letter more or less is another word:
    "Unpublish", "Yayımlama" and "Play" are not what "Publish", "Yayımla" and "Pay" were allowed for."""
    a, b = (_plain_word(t).translate(_MIXED_UP).replace("l", "i") for t in (seen, judged))
    return a == b or len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= len(b) // 5


def other_button(seen: dict[str, Any], judged: str) -> bool:
    """What stands there now is not the button that was judged under this name."""
    if not isinstance(seen, dict) or seen.get("unreadable"):
        return True
    from .boundaries import _pressed_boundary, _seen_boundary, visible_text
    raw_lbl = seen.get("button") if isinstance(seen.get("button"), str) and seen.get("button") else seen.get("label")
    real = visible_text(raw_lbl).strip()
    if not real:
        return True
    then = _seen_boundary({**seen, "label": judged, "unreadable": False}, "") or _pressed_boundary({"target_text": judged}, None, "")
    now = _seen_boundary(seen, "") or _pressed_boundary({}, seen, "")
    return then is None or (now is not None and then.kind != now.kind) or not _misread(real, judged)


def _plain_letters(text: Any) -> str:
    """Lower case without marks, one character for one: the recognizer reads "Yayımla" as "Yayimla" or "degil" for "değil"."""
    out = []
    for c in " ".join(str(text or "").split()):
        low = "i" if c in "ıİ" else c.lower()
        out.append((unicodedata.normalize("NFKD", low)[:1] or c) if len(low) == 1 else low[:1])
    return "".join(out)


def text_boxes(items: list[dict], name: str) -> list[tuple[float, float, float, float]]:
    """Boxes of the whole word(s) `name` inside recognised lines; lines that are only this text win."""
    wanted = _plain_letters(name)
    exact, inside, cut = [], [], []
    for item in items:
        points, line = item.get("box") or [], _plain_letters(item.get("text"))
        found = re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", line) if wanted else None
        if found is None and len(points) >= 4:
            # A narrow tab or button shows only the beginning of its name ("Fork KDE/kca").
            shown = line.rstrip(".… ")
            part = next((n for n in range(len(wanted) - 1, max(5, int(len(wanted) * 0.6)) - 1, -1)
                         if re.search(rf"(?<!\w){re.escape(wanted[:n])}$", shown)), 0)
            if part:
                xs, ys = [p[0] for p in points], [p[1] for p in points]
                x, w = min(xs), max(xs) - min(xs)
                start = len(shown) - part
                cut.append((x + w * start / len(line), min(ys), w * part / len(line), max(ys) - min(ys)))
        if found is None or len(points) < 4:
            continue
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        x, w = min(xs), max(xs) - min(xs)
        # One recognised line may hold several buttons: take the share of the line this text covers.
        box = (x + w * found.start() / len(line), min(ys), w * len(wanted) / len(line), max(ys) - min(ys))
        (exact if len(line) <= len(wanted) + 5 else inside).append(box)
    return exact or inside or cut


_SELF_INPUT_REFUSAL = ("Yaver'in kendi penceresine fiziksel girdi gönderilemez; onay, mod ve ayar değişiklikleri "
                       "yalnız kullanıcının kendi eylemidir.")



# Coordinates alone do not say what a click does. The model names the target so the safety constitution can
# hold consequential external actions (send, add friend, invite, publish) for Yaver's approval card.
_HOVER_SETTLE_MS = 1600  # total time a hover waits for a delayed card before reporting no change

_INPUT_PURPOSE_DESC_TR = (
    "Hedefin görünen adı ve amacı (ör. 'Arkadaş olarak ekle'). Gönder/ekle/davet/yayınla gibi dış işlemlerde "
    "zorunlu: Yaver onay kartı gösterir."
)

def _select_input_engine() -> str:
    """Limit automatic selection to the tested native KDE Wayland GUI."""
    override = os.environ.get("YAVER_INPUT_ENGINE")
    if override is not None:
        return override if override in ("v2", "v3") else "v1"
    if ("KDE" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
            or os.environ.get("XDG_SESSION_TYPE") != "wayland"):
        return "v1"
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance()
    # V3 (direct KWin model + PipeWire change channel) won the 2026-12-19 real KDE Wayland comparison.
    return "v3" if isinstance(app, QGuiApplication) and app.platformName() == "wayland" else "v1"


CURSOR_ELEMENT_BUDGET_S = 0.6


class _DeadlineEvent(threading.Event):
    """A cancel event that also fires by itself when a time budget is spent."""

    def __init__(self, seconds: float, parent=None) -> None:
        super().__init__()
        self._deadline = time.monotonic() + seconds
        self._parent = parent

    @property
    def expired(self) -> bool:
        return time.monotonic() >= self._deadline

    def is_set(self) -> bool:
        return super().is_set() or self.expired or bool(self._parent is not None and self._parent.is_set())

    def wait(self, timeout: float | None = None) -> bool:
        left = max(0.0, self._deadline - time.monotonic())
        super().wait(left if timeout is None else min(timeout, left))
        return self.is_set()


class DesktopBackendAdapter:
    # A human reads and answers the KDE consent dialog; never discard a slow approval.
    _portal_consent_wait_s: float = 120.0
    """Single replaceable desktop backend: `computer-use-linux` MCP primary + native QtDBus fallback."""

    def __init__(
        self,
        *,
        binary_path: Path | None = None,
        expected_sha256: str | None = None,
        idle_timeout_s: float = 60.0,
        atspi_bridge=None,
        window_bridge=None,
        portal_session=None,
        portal_input=None,
        enable_mcp: bool = True,
        gui_invoke=None,
        screen_start=None,
        screen_stop=None,
        screen_allowed=None,
        input_start=None,
        input_allowed=None,
        native_kwin: bool = False,
    ) -> None:
        self.input_engine = _select_input_engine()
        # Only the production composition root opts into direct KWin reads; adapters built
        # elsewhere (tests, tools) keep the MCP path whatever the engine name says.
        self._native_kwin = bool(native_kwin)
        self._focus_scope = threading.local()
        self._managed_binary = binary_path is None and expected_sha256 is None
        try:
            self.binary_version, managed_path, managed_digest = active_binary()
        except (ValueError, OSError):
            from ..computer_use import INSTALL
            self.binary_version, managed_path, managed_digest = "doğrulanamadı", INSTALL / "unavailable", ""
        self.binary_path = Path(binary_path) if binary_path is not None else managed_path
        if expected_sha256 is None:
            expected_sha256 = managed_digest
        self.expected_sha256 = expected_sha256
        self.idle_timeout_s = idle_timeout_s
        self.atspi_bridge = atspi_bridge
        self.window_bridge = window_bridge
        self.portal_session = portal_session
        if portal_session is not None and hasattr(type(portal_session), "capture_async"):
            portal_session.paint_secrets = self.paint_secrets  # its pictures go to a model without passing here
        self.portal_input = portal_input
        self.enable_mcp = enable_mcp
        self._on_gui = gui_invoke or (lambda fn: fn())
        self._screen_start = screen_start
        self._screen_stop = screen_stop
        self._screen_allowed = screen_allowed
        self._input_start = input_start
        self._input_allowed = input_allowed
        self._input_prompt_lock = threading.Lock()

        self._lock = threading.RLock()
        self._client: McpStdioClient | None = None
        self._binary_verified: bool | None = None
        self._verify_note: str = ""
        self._last_backend_used: str = "native_fallback"
        self._observer_invalidate_cb = None
        self._last_observed_epoch: int = 0
        self._last_observed_window_fp: str = ""
        self._last_capture_sig: bytes | None = None
        self._last_capture_scope = ""
        self._last_capture_size: tuple[int, int] | None = None
        self._last_capture_mono = 0.0
        self._last_raw_frame: dict[str, Any] | None = None
        self._decoded_snapshot_cache: OrderedDict[tuple[int, bytes], dict[str, Any]] = OrderedDict()
        self._decoded_snapshot_cache_max: int = 2
        self._last_prepared_capture: dict[str, Any] | None = None
        self._last_ocr_cache: dict[str, Any] | None = None
        self._region_ocr_cache: OrderedDict[tuple[int, tuple[int, int, int, int], str], dict[str, Any]] = OrderedDict()
        self._region_ocr_cache_max: int = 16
        self._last_awareness_snapshot: dict[str, Any] | None = None
        self._last_crop_transform: dict[str, Any] | None = None
        self._last_mutation_mono: float = 0.0
        self._last_target_app: str = ""
        self._entry_kind: str = ""  # field the caret is in, when known: search | title | message
        self._entry_click: dict[str, Any] | None = None
        self._entry_where: tuple[Any, str] = (None, "")
        self._typed_text: dict[int, str] = {}
        self._typed_pages: dict[int, tuple[str, float]] = {}
        self._typed_titles: dict[int, dict[str, bool]] = {}
        self.lookup_turn = False  # the current request only looks something up; set where the call is authorized
        self._last_target_window_id: int | None = None
        self._last_observed_window_title: dict[int, str] = {}
        self._last_focus_error: str = ""
        self._last_scroll_app: str = ""
        self._copy_mark: dict[str, Any] = {}  # fingerprint of the user's clipboard before Yaver's own copy; kept in memory only
        self._seen_elements: dict[str, dict[int, tuple[str, str]]] = {}  # snapshot -> index -> (object, name as read)
        self._tree_of: dict[str, Any] = {}
        self._seen_lines: dict[tuple[int, ...], str] = {}
        self._scroll_ticks_per_viewport: dict[str, float] = {}
        self._focused_cache: tuple[float, dict[str, Any]] | None = None
        self._desktop_control = None
        self._task_context_store = None
        self._conversation_id_getter = None
        self._recovery_restart_cooldown: dict[str, float] = {}
        self._yaver_showcase_navigator = None
        self._default_workspace_getter = None
        self.on_guide: Any = None  # (text) -> None: the controller also writes and speaks the step

    def set_invalidation_callback(self, cb) -> None:
        self._observer_invalidate_cb = cb

    @staticmethod
    def _is_multitab_browser(app_id: str) -> bool:
        low = str(app_id or "").casefold()
        return any(tok in low for tok in ("brave", "chromium", "chrome", "firefox", "vivaldi", "opera", "edge", "librewolf", "zen"))

    @staticmethod
    def _normalize_tab_title(title: str) -> str:
        s = str(title or "").strip()
        # Strip harmless unread badges "(3) ", dirty-editor markers "* " / "• ", or draft prefixes
        s = re.sub(r"^(?:\(\d+\+?\)\s*|[*•●]\s*|(?:\[?(?:taslak|draft)\]?\s*[-:|]\s*))+", "", s, flags=re.IGNORECASE).strip()
        s = re.sub(r"\s*[-–|]\s*(?:taslak kaydedildi|draft saved|otomatik kaydedildi)\s*$", "", s, flags=re.IGNORECASE).strip()
        return re.sub(r"\s+", " ", s).casefold()

    @staticmethod
    def _is_rich_editor_payload(text: str, html: str = "") -> bool:
        h = str(html or "").casefold()
        if h and any(tok in h for tok in ("style=", "<img", "<font", "<span", "<a ", "color:", "background")):
            return True
        t = str(text or "").casefold()
        if t and any(tok in t for tok in ("[color=", "[img]", "[url=", "[b]", "[size=", "![", "](http")):
            return True
        return False

    def _build_fallback_guidance(
        self,
        *,
        failed_method: str,
        app_id: str = "",
        window: dict[str, Any] | None = None,
        accessibility_off: bool = False,
        screen_sharing_active: bool = False,
        reason: str = "",
    ) -> dict[str, Any]:
        """Tekrarlayan başarısız denemeler yerine güvenli, genel alternatif yöntem zinciri üret."""
        win = window if isinstance(window, dict) else {}
        eff_app = str(app_id or win.get("app_id") or win.get("wm_class") or "").strip()
        is_browser = self._is_multitab_browser(eff_app) or bool(accessibility_off)
        sharing = bool(screen_sharing_active or getattr(self.portal_session, "active", False))

        if failed_method == "atspi":
            if is_browser:
                alts = [
                    "desktop.capture_screen" if sharing else "browser.aria_snapshot",
                    "browser.discover_elements",
                    "desktop.inspect_region",
                    "desktop.press_key",
                    "desktop.click",
                ]
                # Deduplicate preserving order
                alts = list(dict.fromkeys(alts))
                hint = (
                    "Tarayıcıda AT-SPI erişilebilirlik ağacı boş veya kapalı; aynı `desktop.get_app_state` "
                    "çağrısını tekrarlama. Güvenli alternatif yöntem zincirine geç: "
                    "(1) Sayfa DOM/ARIA okuması (`browser.aria_snapshot` / `browser.discover_elements`), "
                    "(2) Yetkili ekran görüntüsü + bölge/OCR incelemesi (`desktop.capture_screen` / `desktop.inspect_region`), "
                    "(3) Doğrulanmış pencere odağında klavye kısayolu veya taze koordinatlı tıklama (`desktop.press_key` / `desktop.click`)."
                )
            else:
                alts = ["desktop.capture_screen", "desktop.inspect_region", "desktop.press_key", "desktop.click"]
                hint = (
                    "Uygulamanın AT-SPI erişilebilirlik ağacı okunamadı; aynı `desktop.get_app_state` çağrısını "
                    "yineleme. Yetkili ekran görüntüsü/OCR (`desktop.capture_screen` / `desktop.inspect_region`) "
                    "veya doğrulanmış pencere odağında klavye/koordinat yoluyla ilerle."
                )
            return {
                "safe_alternatives": alts,
                "alternative_read_paths": alts[:3],
                "fallback_hint": hint,
            }

        if failed_method == "screen_capture":
            if is_browser:
                alts = ["desktop.get_app_state", "browser.aria_snapshot", "browser.read_content", "desktop.focused_window"]
            else:
                alts = ["desktop.get_app_state", "desktop.focused_window", "desktop.list_windows"]
            hint = (
                "PipeWire ekran karesi alınamadı; aynı `desktop.capture_screen` çağrısını sonsuz döngüde "
                "tekrarlama. "
                + (
                    "Paylaşım etkin görünüyor; önce `desktop.get_app_state` / `desktop.focused_window`"
                    + (" veya tarayıcı DOM/ARIA (`browser.aria_snapshot` / `browser.read_content`)" if is_browser else "")
                    + " ile devam et, ekran görüntüsü şartsa kullanıcıya tek seferlik paylaşımı yenilemesini öner."
                    if sharing
                    else "Önce erişilebilirlik/pencere bilgisiyle ilerle veya kullanıcıdan açık KDE ekran paylaşımı iste."
                )
            )
            return {
                "safe_alternatives": alts,
                "alternative_read_paths": alts[:3],
                "fallback_hint": hint,
            }

        if failed_method == "semantic_action":
            alts = (
                ["browser.click_element", "browser.fill_input", "desktop.capture_screen", "desktop.click", "desktop.press_key"]
                if is_browser
                else ["desktop.get_app_state", "desktop.capture_screen", "desktop.click", "desktop.press_key"]
            )
            hint = (
                "Semantik AT-SPI eylemi başarısız oldu; aynı çağrıyı yinelemek yerine "
                + ("tarayıcı DOM etkileşimi (`browser.click_element` / `browser.fill_input`), " if is_browser else "")
                + "güncel ekran görüntüsü + koordinatlı tıklama (`desktop.capture_screen` -> `desktop.click`) "
                "veya klavye kısayolu (`desktop.press_key`) yoluna geç."
            )
            return {"safe_alternatives": alts, "fallback_hint": hint}

        if failed_method == "editor_input":
            alts = (
                ["desktop.activate_window", "desktop.focused_window", "desktop.capture_screen", "desktop.press_key", "browser.aria_snapshot"]
                if is_browser
                else ["desktop.activate_window", "desktop.focused_window", "desktop.capture_screen", "desktop.press_key"]
            )
            hint = (
                "Editör girdisi veya odak doğrulaması başarısız oldu; aynı yazma/yapıştırma çağrısını "
                "tekrarlamadan önce hedef pencere ve sekme odağını doğrula (`desktop.focused_window` / "
                "`desktop.activate_window`), editör içine tıkla veya ekran görüntüsüyle metin alanının "
                "hazır olduğunu kontrol et."
            )
            if reason:
                hint = f"{reason} {hint}"
            return {"safe_alternatives": alts, "fallback_hint": hint}

        return {
            "safe_alternatives": ["desktop.focused_window", "desktop.get_app_state", "desktop.capture_screen"],
            "fallback_hint": "Aynı yöntemi tekrarlama; farklı bir güvenli gözlem veya etkileşim yöntemine geç.",
        }

    @staticmethod
    def _is_data_or_submit_key(key: str) -> bool:
        norm = re.sub(r"\s+", "", str(key or "").casefold())
        return norm in {
            "return", "enter", "kp_enter",
            "ctrl+v", "control+v", "ctrl+shift+v", "control+shift+v", "shift+insert",
            "ctrl+return", "ctrl+enter", "control+return", "control+enter",
        }

    def record_observed_window_title(self, win: dict[str, Any] | None) -> None:
        if not isinstance(win, dict):
            return
        wid = win.get("window_id")
        title = str(win.get("title") or "").strip()
        if isinstance(wid, int) and title:
            self._last_observed_window_title[wid] = title
            if len(self._last_observed_window_title) > 32:
                for old_k in list(self._last_observed_window_title.keys())[:-32]:
                    self._last_observed_window_title.pop(old_k, None)
            if self._own_tab is not None:
                self._own_tab.seen(wid, title)

    # Each conversation, and the automations together, has its own TaskTabs. Tools run on several threads at once, so which
    # task a thread serves and what it is in the middle of are kept per thread (see _HERE).
    _tasks: dict | None = None
    _chat_task = ""
    _switching_tab = property(lambda self: getattr(_HERE, "switching", False), lambda self, on: setattr(_HERE, "switching", on))
    _reading_address = property(lambda self: getattr(_HERE, "reading", False), lambda self, on: setattr(_HERE, "reading", on))

    @property
    def _own_tab(self):
        tasks = self._tasks or {}
        return tasks.get(getattr(_HERE, "task", None)) or tasks.get(self._chat_task)

    @property
    def close_tab_asked(self) -> bool:
        return self._own_tab is not None and self._own_tab.close_asked

    def task_request(self, request: str, conversation: str = "", *, chat: bool = True) -> None:
        """The user's words the coming calls serve; a new request starts with no tabs of its own."""
        from .tab_ownership import TaskTabs
        tasks = self._tasks = dict(self._tasks or {})
        _HERE.task = conversation if chat else "\0otomasyon"
        if chat:
            self._chat_task = conversation
        tasks[_HERE.task] = own = tasks.pop(_HERE.task, None) or TaskTabs()
        while len(tasks) > 8:
            tasks.pop(next(iter(tasks)))
        own.begin(request)

    def page_opened(self, window_id, title: str, host: str = "", *, proven: bool = True) -> None:
        if self._own_tab is None:
            self.task_request("", self._chat_task)
        self._own_tab.page_opened(window_id, title, host, proven=proven)

    def _tabs_limited(self) -> bool:
        return self._own_tab is not None and self._own_tab.limits and not self._reading_address

    def withheld_until_read(self, window: dict[str, Any]) -> bool:
        """"Go on" with a tab in front that is not known to be the task's: no picture goes along; the tools check its address."""
        from .tab_ownership import is_browser
        return self._tabs_limited() and is_browser(window) and not self._own_tab.knows(window)

    def browser_tree_refusal(self, app: str) -> str:
        """A browser's accessibility tree holds every window of it, so it is not read while a task is limited to its own tabs."""
        from .tab_ownership import BROWSER_RE, TREE_TR
        return TREE_TR if self._tabs_limited() and BROWSER_RE.search(str(app or "")) else ""

    def _veil_titles(self, result: dict[str, Any]) -> dict[str, Any]:
        """The answer the model gets, without the titles of tabs that are not the task's."""
        from .tab_ownership import VEILED_TR, is_browser
        if not self._tabs_limited():
            return result
        text, own = json.dumps(result, ensure_ascii=False), self._own_tab
        for w in [*(result.get("windows") or []), result.get("window"), result.get("window_under_cursor")]:
            title = str(w.get("title") or "") if isinstance(w, dict) else ""
            if title and is_browser(w) and not own.knows(w):
                text = text.replace(json.dumps(title, ensure_ascii=False)[1:-1], VEILED_TR)
        return json.loads(text)

    def _without_outside_windows(self, raw: bytes, logical_size, monitor_pos, front: dict[str, Any]) -> bytes | None:
        """The picture with the user's browser windows beside the task painted over; None when they cannot be told apart."""
        from .tab_ownership import is_browser
        listed, windows = self._list_windows_raw()
        if not listed:
            return None
        seen = sorted((w for w in windows if not (w.get("minimized") or w.get("hidden") or w.get("kwin_hidden"))
                       and w.get("on_this_desktop", True) and isinstance(w.get("bounds"), dict)), key=lambda w: w.get("stacking", -1))
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QRegion
        cover = QRegion()
        for w in seen:  # from the back to the front: what stands over a hidden window stays visible
            b = QRect(*(int(w["bounds"].get(k) or 0) for k in ("x", "y", "width", "height")))
            foreign = is_browser(w) and w.get("window_id") != front.get("window_id") and not self._own_tab.knows(w)
            cover = cover.united(QRegion(b)) if foreign else cover.subtracted(QRegion(b))
        if front.get("window_id") and isinstance(front.get("bounds"), dict):
            cover = cover.subtracted(QRegion(QRect(*(int(front["bounds"].get(k) or 0) for k in ("x", "y", "width", "height")))))
        size = logical_size or (0, 0)
        cover = cover.intersected(QRegion(QRect(*monitor_pos, *size))) if logical_size else cover
        if cover.isEmpty():
            return raw
        return self._painted(raw, [(r.x(), r.y(), r.width(), r.height()) for r in cover], logical_size, monitor_pos, 0xFF606060)

    def _painted(self, raw: bytes, places, logical_size, monitor_pos, colour: int) -> bytes | None:
        """The picture with these places of the desktop (x, y, width, height) painted over, in the format it had."""
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QImage, QPainter
        image = QImage.fromData(raw)
        if image.isNull() or not logical_size:
            return None
        kx, ky = image.width() / logical_size[0], image.height() / logical_size[1]
        painter = QPainter(image)
        for x, y, w, h in places:
            painter.fillRect(int((x - monitor_pos[0]) * kx), int((y - monitor_pos[1]) * ky), math.ceil(w * kx) + 1, math.ceil(h * ky) + 1, colour)
        painter.end()
        out = QBuffer()
        out.open(QIODevice.OpenModeFlag.WriteOnly)
        kind = "PNG" if raw.startswith(b"\x89PNG") else "BMP" if raw.startswith(b"BM") else "JPG"
        image.save(out, kind, 90 if kind == "JPG" else -1)
        return bytes(out.data())

    _secret_words: tuple[int, dict, list] = (0, {}, [])  # (window, its place, boxes on the desktop) of the secrets in the words read last

    def note_secrets(self, window: dict[str, Any], lines, *, more: bool = False) -> None:
        """lines: (x, y, width, height, text) on the desktop, as they were read. Only the places of the secrets among them are kept."""
        from .secret_areas import words_in
        number, places = int(window.get("window_id") or 0), words_in(lines)
        if more and self._secret_words[0] == number:
            places = [*self._secret_words[2], *places]
        self._secret_words = number, dict(window.get("bounds") or {}), places[-40:]

    def _secret_places(self, raw: bytes, logical_size, monitor_pos, cancel_event=None) -> list[tuple[int, int, int, int]]:
        """Password fields of every visible window by the program's own word, and secrets among the words read last in the front one."""
        from .secret_areas import fields_in, words_in
        front = (self.focused_window(cancel_event=cancel_event) or {}).get("window") or {}
        listed, windows = self._list_windows_raw()
        shown = [w for w in windows if not (w.get("minimized") or w.get("hidden") or w.get("kwin_hidden")) and w.get("on_this_desktop", True)
                 and isinstance(w.get("bounds"), dict) and "yaver" not in str(w.get("app_id") or "").casefold()] if listed else []
        shown.sort(key=lambda w: (w.get("window_id") != front.get("window_id"), -w.get("stacking", 0)))
        found, end = [], time.monotonic() + 1.0
        for window in shown[:6] or ([front] if front else []):
            if time.monotonic() > end:
                break
            try:
                found += fields_in(self.atspi_bridge, window, cancel_event)[0]
            except Exception:
                continue
        number, bounds, places = self._secret_words
        if places and number == front.get("window_id"):
            if bounds == front.get("bounds") and self._looks_as_read(raw, places, logical_size, monitor_pos):
                found += places
            else:  # a secret was read in this window and it has moved: only reading again says where to
                from .ocr import extract_text_from_png
                from PySide6.QtGui import QImage
                image = QImage.fromData(raw)
                kx, ky = image.width() / logical_size[0], image.height() / logical_size[1]
                lines = []
                for item in extract_text_from_png(raw, return_details=True).get("items") or []:
                    xs, ys = [q[0] for q in item.get("box") or [(0, 0)]], [q[1] for q in item.get("box") or [(0, 0)]]
                    lines.append((int(min(xs) / kx + monitor_pos[0]), int(min(ys) / ky + monitor_pos[1]), int((max(xs) - min(xs)) / kx),
                                  int((max(ys) - min(ys)) / ky), str(item.get("text") or "")))
                found += words_in(lines)
        return found

    def _looks_as_read(self, raw: bytes, places, logical_size, monitor_pos) -> bool:
        from PySide6.QtGui import QImage
        from .screen_diff import gray, same_place
        look, image = self._shown, QImage.fromData(raw)
        if look is None or image.isNull():
            return False
        now, (left, top), (sx, sy) = gray(image), look.origin, look.scale
        return now.shape == look.frame.shape and all(same_place(look.frame, now, int((x - left) * sx), int((y - top) * sy), int((x + w - left) * sx),
                                                                int((y + h - top) * sy)) for x, y, w, h in places)

    def _for_model(self, raw: bytes, logical_size, monitor_pos, *, cancel_event=None) -> bytes:
        """Every picture that is handed to a model passes here: password fields, card numbers and keys are painted black.
        The unpainted one is only compared and read in this process."""
        if not raw or not logical_size:
            return raw
        places = self._secret_places(raw, logical_size, monitor_pos or (0, 0), cancel_event)
        if not places:
            return raw
        painted = self._painted(raw, [(x - 3, y - 3, w + 6, h + 6) for x, y, w, h in places], logical_size, monitor_pos or (0, 0), 0xFF000000)
        if painted is None:
            raise PolicyError("Ekrandaki gizli alan karartılamadı; görüntü verilmedi.")
        return painted

    def paint_secrets(self, raw: bytes, *, cancel_event=None) -> bytes:
        """`_for_model` for a picture of the shared screen that did not come from `_acquire_authorized_raw_frame`."""
        size, at = getattr(self.portal_input, "_stream_size", None), getattr(self.portal_input, "_stream_position", None)
        streams = getattr(self.portal_session, "streams", None) or ()
        props = streams[0][1] if streams and isinstance(streams[0], (list, tuple)) and len(streams[0]) == 2 and isinstance(streams[0][1], dict) else {}
        size, at = size or props.get("logical_size") or props.get("size"), at or props.get("position") or (0, 0)
        return self._for_model(raw, tuple(size) if size else None, tuple(at), cancel_event=cancel_event)

    def _outside_now(self, raw: bytes, logical_size, monitor_pos, *, cancel_event=None) -> bytes | None:
        """Asked after a picture was taken: the tab in front may have changed while waiting for it. None: do not use it."""
        if not self._tabs_limited():
            return raw
        now = self.focused_window(cancel_event=cancel_event, fresh=True) or {}
        front = now.get("window") if now.get("ok") else None
        if not isinstance(front, dict) or self._outside_task(front):
            return None
        return self._without_outside_windows(raw, logical_size, monitor_pos or (0, 0), front)

    def _outside_task(self, window: dict[str, Any] | None) -> bool:
        """The front window shows a browser tab that is not part of the running request (see tab_ownership)."""
        tabs = self._own_tab
        if tabs is None or self._reading_address or not isinstance(window, dict):
            return False
        marker = getattr(self.portal_input, "presence_marker", None)
        if not (isinstance(marker, ControlPresence) and marker.taken_over):
            tabs.seen(window.get("window_id"), window.get("title"))  # a change while the user is at the keyboard is the user's
        return tabs.outside(window, lambda: self._address_words(window))

    ADDRESS_WAIT_S = 0.6

    def _address_words(self, window: dict[str, Any]) -> list[str]:
        """The address that belongs to this title. A browser tells its new title at once and paints the new address later: in between, the
        user's tab stands under the address of the task's page (2026-12-28). So it counts only when a later picture shows the same site."""
        from .tab_ownership import host_in
        before = self._address_look(window)
        for _ in range(2):
            if not host_in(before) or not self._sleep_cancelable(self.ADDRESS_WAIT_S, None):
                return []
            now = self._address_look(window)
            if host_in(now) == host_in(before):
                return now
            before = now
        return []

    def _address_look(self, window: dict[str, Any]) -> list[str]:
        """Only for the window in front: behind it the same place of the screen shows another window's address."""
        from .ocr import extract_text_from_png
        from .tab_ownership import ADDRESS_BAND

        def front():
            now = self.focused_window(fresh=True) or {}
            w = now.get("window") if now.get("ok") else None
            same = isinstance(w, dict) and (w.get("window_id"), w.get("title")) == (window.get("window_id"), window.get("title"))
            return w if same and not w.get("fullscreen") else None
        self._reading_address = True
        try:
            live = front()
            frame = self._acquire_authorized_raw_frame(fresh=True) if live else {}
            if not frame.get("ok") or front() is None:
                return []
            bounds, top = live.get("bounds") or live.get("geometry"), frame["monitor_pos"]
            snap = self._decode_frame_snapshot(frame["raw_bytes"], need_qimage=True)
            if not snap.get("ok") or snap.get("qimage") is None:
                return []
            image, size = snap["qimage"], frame.get("logical_size")
            k = image.width() / size[0] if size else 1.0
            left, right = (bounds["x"] - top[0]) * k, (bounds["x"] - top[0] + bounds["width"]) * k
            upper, lower = ((bounds["y"] - top[1] + n) * k for n in ADDRESS_BAND)
            left, upper, right, lower = max(0, int(left)), max(0, int(upper)), min(image.width(), int(right)), min(image.height(), int(lower))
            if right - left < 40 or lower - upper < 10:
                return []  # the reader takes the whole picture when it is given an empty box
            found = extract_text_from_png(frame["raw_bytes"], crop_box=(left, upper, right - left, lower - upper), return_details=True)
            return [str(i.get("text") or "") for i in (found.get("items") or [])]
        except Exception:
            return []  # not proven to belong to the task
        finally:
            self._reading_address = False

    def _note_click(self, window: dict[str, Any], y: float) -> None:
        """Right before a press at this height (global): it may not reach the user's tabs, and the tab's owner is kept up to date."""
        from .tab_ownership import STRIP_TR, in_tab_strip
        own = self._own_tab
        if own is None:
            return
        if in_tab_strip(window, y) and not own.close_asked and not own.names_open:
            raise PolicyError(STRIP_TR)
        own.acted(window, click_y=y)

    def _closes_someone_elses_tab(self, key: str, app: str, window_id: int | None) -> str:
        from .tab_ownership import NOT_OURS_TR, closes, is_browser
        what = closes(key)
        if not what or self.close_tab_asked:
            return ""
        window = self.focused_target(app, fresh=True, window_id=window_id) or {}
        if window and not is_browser(window):
            return ""
        return "" if what == "tab" and self._own_tab is not None and self._own_tab.owns(window) else NOT_OURS_TR

    def _tell_closed_tab(self, result: dict[str, Any], app: str, cancel_event) -> None:
        """The proof belongs in this answer: a model that has to look for it reads the user's page behind the tab."""
        from .tab_ownership import CLOSED_TR
        before = result.get("target_window") or {}
        for _ in range(6):
            if not self._sleep_cancelable(0.08, cancel_event):
                return
            after = self.focused_target(app, fresh=True) or {}
            if after.get("window_id") == before.get("window_id") and str(after.get("title") or "")[:120] != before.get("title"):
                result.update(verified=True, state_changed=True, summary=CLOSED_TR)
                return

    def record_observed_window(self, epoch: int, window_fingerprint: str) -> None:
        self._last_observed_epoch = int(epoch)
        self._last_observed_window_fp = str(window_fingerprint or "")

    def cache_raw_frame(
        self,
        raw_bytes: bytes,
        *,
        seq: int = 0,
        ts_mono: float | None = None,
        generation: int = 0,
        logical_size: tuple[int, int] | None = None,
        monitor_pos: tuple[int, int] = (0, 0),
        overview_size: tuple[int, int] | None = None,
        focused_window: dict[str, Any] | None = None,
    ) -> None:
        """Retain ONLY the single latest raw frame in RAM for instant native-resolution region crops."""
        if not raw_bytes or len(raw_bytes) > 12_000_000:
            return
        with self._lock:
            self._last_raw_frame = {
                "raw_bytes": bytes(raw_bytes),
                "seq": int(seq or 0),
                "ts_mono": float(ts_mono if ts_mono is not None else time.monotonic()),
                "generation": int(generation or 0),
                "logical_size": tuple(logical_size) if logical_size else None,
                "monitor_pos": (int(monitor_pos[0]), int(monitor_pos[1])) if monitor_pos else (0, 0),
                "overview_size": tuple(overview_size) if overview_size else None,
                "focused_window": dict(focused_window) if isinstance(focused_window, dict) else {},
            }
        self.record_observed_window_title(focused_window)

    @staticmethod
    def _quantize_ocr_region(
        region: tuple[int, int, int, int] | list[int] | None,
        *,
        step: int = 16,
    ) -> tuple[int, int, int, int]:
        if not region or len(region) != 4:
            return (0, 0, 0, 0)
        q = max(1, int(step))
        return (
            (int(region[0]) // q) * q,
            (int(region[1]) // q) * q,
            (int(region[2]) // q) * q,
            (int(region[3]) // q) * q,
        )

    def _region_ocr_cache_key(
        self,
        portal_generation: int,
        region: tuple[int, int, int, int] | list[int] | None,
        crop_bytes: bytes,
    ) -> tuple[int, tuple[int, int, int, int], str]:
        digest = hashlib.blake2s(bytes(crop_bytes), digest_size=16).hexdigest()
        return (int(portal_generation or 0), self._quantize_ocr_region(region), digest)

    def _lookup_region_ocr(
        self,
        portal_generation: int,
        region: tuple[int, int, int, int] | list[int] | None,
        crop_bytes: bytes,
    ) -> dict[str, Any] | None:
        if not crop_bytes:
            return None
        key = self._region_ocr_cache_key(portal_generation, region, crop_bytes)
        with self._lock:
            hit = self._region_ocr_cache.get(key)
            if hit is None:
                return None
            self._region_ocr_cache.move_to_end(key)
            return {
                "text": str(hit.get("text") or ""),
                "backend": str(hit.get("backend") or "rapidocr"),
                "duration_ms": 0,
                "cache_hit": True,
            }

    def _store_region_ocr(
        self,
        portal_generation: int,
        region: tuple[int, int, int, int] | list[int] | None,
        crop_bytes: bytes,
        *,
        text: str,
        backend: str = "rapidocr",
    ) -> None:
        if not crop_bytes:
            return
        key = self._region_ocr_cache_key(portal_generation, region, crop_bytes)
        with self._lock:
            self._region_ocr_cache[key] = {
                "text": str(text or ""),
                "backend": str(backend or "rapidocr"),
                "ts_mono": time.monotonic(),
            }
            self._region_ocr_cache.move_to_end(key)
            max_entries = max(1, int(getattr(self, "_region_ocr_cache_max", 16) or 16))
            while len(self._region_ocr_cache) > max_entries:
                self._region_ocr_cache.popitem(last=False)

    def _record_awareness_snapshot(
        self,
        *,
        generation: int,
        captured_mono: float,
        window_fp: str,
        detail: str,
        has_ocr: bool,
        payload: dict[str, Any],
    ) -> None:
        """Retain the latest verified prepared screen snapshot in RAM only (TTL <= 2.5s)."""
        if not isinstance(payload, dict) or not payload.get("ok") or not payload.get("screen_verified"):
            return
        if payload.get("is_stale") or not payload.get("image_data_url"):
            return
        now = time.monotonic()
        cap_m = float(captured_mono) if (
            isinstance(captured_mono, (int, float))
            and captured_mono > 0.0
            and abs(now - float(captured_mono)) < 86_400.0
            and (now < 100.0 or float(captured_mono) >= 100.0)
        ) else now
        with self._lock:
            self._last_awareness_snapshot = {
                "generation": int(generation or 0),
                "captured_mono": cap_m,
                "stored_mono": now,
                "window_fp": str(window_fp or ""),
                "detail": str(detail or "balanced"),
                "has_ocr": bool(has_ocr),
                "payload": dict(payload),
            }

    def get_cached_fresh_frame_if_unchanged(
        self,
        *,
        max_age_s: float = 2.5,
        expected_window_fp: str = "",
        require_ocr: bool = False,
        cancel_event=None,
    ) -> dict[str, Any] | None:
        """Reuse the RAM-only prepared screen snapshot when portal/window/mutation state is unchanged (TTL <= 2.5s)."""
        if self._screen_allowed is not None and not self._screen_allowed():
            self.clear_raw_frame_cache()
            return None
        portal = self.portal_session
        if portal is None or not getattr(portal, "active", False) or getattr(portal, "locked", False):
            self.clear_raw_frame_cache()
            return None
        portal_gen = int(getattr(portal, "generation", 0) or 0)
        with self._lock:
            snap = dict(self._last_awareness_snapshot) if isinstance(self._last_awareness_snapshot, dict) else None
            last_mut = float(self._last_mutation_mono or 0.0)
        if snap is None:
            return None
        if int(snap.get("generation") or 0) != portal_gen:
            with self._lock:
                self._last_awareness_snapshot = None
            return None
        ttl = min(2.5, max(0.0, float(max_age_s if max_age_s is not None else 2.5)))
        now = time.monotonic()
        cap_mono = float(snap.get("captured_mono") or 0.0)
        age = now - cap_mono
        if cap_mono <= 0.0 or age < 0.0 or age > ttl or cap_mono < last_mut:
            if cap_mono <= 0.0 or age > 2.5 or cap_mono < last_mut:
                with self._lock:
                    self._last_awareness_snapshot = None
            return None
        if require_ocr and not snap.get("has_ocr"):
            return None

        # Always re-verify active KWin window identity & sensitivity before reusing any frame.
        from .observation import compute_window_fingerprint
        from ..safety_constitution import is_sensitive_or_financial_window
        fw = self.focused_window(cancel_event=cancel_event, fresh=True)
        if not (isinstance(fw, dict) and fw.get("ok") and isinstance(fw.get("window"), dict) and fw["window"]):
            return None
        win = fw["window"]
        is_sens, _cat = is_sensitive_or_financial_window(
            str(win.get("title") or ""), f"{win.get('app_id') or ''} {win.get('wm_class') or ''}"
        )
        if is_sens:
            self.clear_raw_frame_cache()
            return None
        cur_fp = compute_window_fingerprint(win)
        snap_fp = str(snap.get("window_fp") or "")
        if not snap_fp or cur_fp != snap_fp:
            with self._lock:
                self._last_awareness_snapshot = None
            return None
        if expected_window_fp and cur_fp != str(expected_window_fp):
            return None

        reused = dict(snap["payload"])
        age_s = round(max(0.0, age), 3)
        reused["frame_age_s"] = age_s
        reused["frame_age_ms"] = round(age_s * 1000.0, 1)
        reused["captured_at"] = round(time.time() - age_s, 3)
        reused["is_stale"] = False
        reused["screen_verified"] = True
        reused["verified"] = True
        reused["reused_prepared_frame"] = True
        reused["reused_awareness_snapshot"] = True
        return reused

    def _decode_frame_snapshot(
        self,
        raw_bytes: bytes,
        *,
        need_qimage: bool = False,
        need_gray: bool = False,
        need_pil: bool = False,
    ) -> dict[str, Any]:
        """Single Frame Snapshot decoder: decode raw PNG/JPEG bytes once per frame and share QImage/gray/PIL."""
        if not raw_bytes:
            return {"ok": False}
        raw = bytes(raw_bytes) if isinstance(raw_bytes, bytearray) else raw_bytes
        if not isinstance(raw, bytes):
            return {"ok": False}
        key = (len(raw), hashlib.blake2b(raw, digest_size=16).digest())
        with self._lock:
            cache = getattr(self, "_decoded_snapshot_cache", None)
            if cache is None:
                cache = self._decoded_snapshot_cache = OrderedDict()
            existing = cache.get(key)
            if existing is not None:
                cache.move_to_end(key)
                qimage = existing.get("qimage")
                gray_arr = existing.get("gray")
                pil_rgb = existing.get("pil_rgb")
                size = existing.get("size")
            else:
                qimage = gray_arr = pil_rgb = size = None

        if need_qimage and qimage is None:
            from PySide6.QtGui import QImage
            img = QImage.fromData(raw)
            if img.isNull():
                return {"ok": False}
            qimage = img
            size = (img.width(), img.height())

        if need_pil and pil_rgb is None:
            import io
            from PIL import Image
            if qimage is not None:
                from PySide6.QtGui import QImage
                qrgb = qimage.convertToFormat(QImage.Format.Format_RGB888)
                w, h = qrgb.width(), qrgb.height()
                if not qrgb.isNull() and qrgb.bytesPerLine() == w * 3:
                    pil_rgb = Image.frombytes("RGB", (w, h), bytes(qrgb.constBits()))
                    size = (w, h)
            if pil_rgb is None:
                try:
                    with Image.open(io.BytesIO(raw)) as src:
                        pil_rgb = src.convert("RGB")
                        size = pil_rgb.size
                except Exception:
                    return {"ok": False}

        if need_gray and gray_arr is None:
            if qimage is not None:
                from .screen_diff import gray
                gray_arr = gray(qimage)
            elif pil_rgb is not None:
                import numpy as np
                gray_arr = np.asarray(pil_rgb.convert("L"), dtype=np.uint8)
            else:
                from PySide6.QtGui import QImage
                from .screen_diff import gray
                img = QImage.fromData(raw)
                if img.isNull():
                    return {"ok": False}
                qimage = img
                size = (img.width(), img.height())
                gray_arr = gray(img)

        if qimage is None and gray_arr is None and pil_rgb is None:
            return {"ok": False}

        with self._lock:
            cache = getattr(self, "_decoded_snapshot_cache", None)
            if cache is None:
                cache = self._decoded_snapshot_cache = OrderedDict()
            entry = cache.get(key)
            if entry is None:
                entry = {"qimage": qimage, "gray": gray_arr, "pil_rgb": pil_rgb, "size": size}
                cache[key] = entry
                max_entries = max(1, int(getattr(self, "_decoded_snapshot_cache_max", 2) or 2))
                while len(cache) > max_entries:
                    cache.popitem(last=False)
            else:
                if entry.get("qimage") is None and qimage is not None:
                    entry["qimage"] = qimage
                if entry.get("gray") is None and gray_arr is not None:
                    entry["gray"] = gray_arr
                if entry.get("pil_rgb") is None and pil_rgb is not None:
                    entry["pil_rgb"] = pil_rgb
                if entry.get("size") is None and size is not None:
                    entry["size"] = size
                cache.move_to_end(key)
            return {
                "ok": True,
                "qimage": entry["qimage"],
                "gray": entry["gray"],
                "pil_rgb": entry["pil_rgb"],
                "size": entry["size"],
            }

    def clear_raw_frame_cache(self) -> None:
        """Immediately wipe any cached raw frame, region OCR cache, awareness snapshot, and crop transform from RAM."""
        with self._lock:
            self._last_raw_frame = None
            if hasattr(self, "_decoded_snapshot_cache"):
                self._decoded_snapshot_cache.clear()
            self._look = self._shown = None
            self._last_prepared_capture = None
            self._last_ocr_cache = None
            self._region_ocr_cache.clear()
            self._last_awareness_snapshot = None
            self._last_crop_transform = None
            self._last_capture_sig = None
            self._last_capture_scope = ""
            if hasattr(self, "_seen_lines") and isinstance(self._seen_lines, dict):
                self._seen_lines.clear()

    def release_task_buffers(self, *, keep_raw_frame: bool = False) -> None:
        """Release transient per-task image, OCR, and element buffers at the end of a task/turn."""
        if not keep_raw_frame:
            self.clear_raw_frame_cache()
        with self._lock:
            if keep_raw_frame:
                if hasattr(self, "_decoded_snapshot_cache"):
                    self._decoded_snapshot_cache.clear()
                self._last_prepared_capture = None
                self._last_ocr_cache = None
                self._region_ocr_cache.clear()
                self._last_awareness_snapshot = None
                if hasattr(self, "_seen_lines") and isinstance(self._seen_lines, dict):
                    self._seen_lines.clear()
            if isinstance(getattr(self, "_tree_of", None), dict) and len(self._tree_of) > 8:
                self._tree_of = dict(list(self._tree_of.items())[-8:])
            if isinstance(getattr(self, "_seen_elements", None), dict) and len(self._seen_elements) > 4:
                self._seen_elements = dict(list(self._seen_elements.items())[-4:])
            if isinstance(getattr(self, "_last_observed_window_title", None), dict) and len(self._last_observed_window_title) > 32:
                self._last_observed_window_title = dict(list(self._last_observed_window_title.items())[-32:])

    def _notify_desktop_mutation(self, reason: str) -> None:
        with self._lock:
            self._focused_cache = None
            self._last_mutation_mono = time.monotonic()
            self._region_ocr_cache.clear()
            self._last_awareness_snapshot = None
        if callable(self._observer_invalidate_cb):
            try:
                self._observer_invalidate_cb(reason)
            except Exception:
                pass

    def validate_coordinates_fresh(
        self,
        *,
        expected_epoch: int | None = None,
        expected_window_fingerprint: str = "",
        cancel_event=None,
    ) -> tuple[bool, str]:
        """Reject stale pointer coordinates if observation epoch or focused window geometry/identity changed."""
        if expected_epoch is not None and self._last_observed_epoch and int(expected_epoch) != self._last_observed_epoch:
            return False, "Önceki gözlem sonrası masaüstü durumu değiştiği için bayat koordinatlar reddedildi; yeniden gözlem yap."
        if expected_window_fingerprint:
            from .observation import compute_window_fingerprint
            fw = self.focused_window(cancel_event=cancel_event, fresh=True)
            actual_fp = compute_window_fingerprint(fw.get("window") or {}) if fw.get("ok") else ""
            if actual_fp != expected_window_fingerprint:
                return False, "Hedef pencere kimliği veya düzeni yeniden doğrulanamadı; taze gözlem gerekli."
        return True, ""

    def build_mcp_config(self, *, enabled: bool = True) -> McpServerConfig:
        return McpServerConfig(
            name="computer_use_linux",
            command=str(self.binary_path.resolve()),
            args=("mcp",),
            enabled=enabled,
            read_only_tools=READONLY_CUL_TOOLS,
            blocked_tools=BLOCKED_CUL_TOOLS,
            default_risk=RiskLevel.MEDIUM,
            requires_approval=True,
            timeout_s=15.0,
            max_output_bytes=65536,
            env_allowlist=PORTAL_SAFE_ENV_ALLOWLIST,
            env_overrides=PORTAL_SAFE_ENV_OVERRIDES,
            idle_timeout_s=self.idle_timeout_s,
            description_tr=f"Native KDE/Wayland masaüstü arka ucu (computer-use-linux {self.binary_version}, portal-only, kabuk kapalı)",
        )

    def _is_mcp_ready_locked(self) -> bool:
        if not self.enable_mcp:
            return False
        if self._managed_binary:
            try:
                version, path, digest = active_binary()
            except (ValueError, OSError) as exc:
                self._verify_note = str(exc)
                return False
            if (version, path, digest) != (self.binary_version, self.binary_path, self.expected_sha256):
                if self._client is not None:
                    self._client.close()
                    self._client = None
                self.binary_version, self.binary_path, self.expected_sha256 = version, path, digest
                self._binary_verified = None
        if self._binary_verified is None:
            ok, note = verify_pinned_binary(self.binary_path, self.expected_sha256)
            self._binary_verified = ok
            self._verify_note = note
        return bool(self._binary_verified)

    def _ensure_client_locked(self, *, cancel_event=None) -> McpStdioClient | None:
        if not self._is_mcp_ready_locked():
            return None
        if self._client is not None and self._client.connected:
            return self._client
        if self._client is not None:
            self._client.close()
            self._client = None
        cfg = self.build_mcp_config(enabled=True)
        client = McpStdioClient(cfg)
        client.connect(cancel_event=cancel_event)
        client.list_tools(cancel_event=cancel_event)
        self._client = client
        return client

    @property
    def worker_pid(self) -> int:
        c = self._client
        if c is not None and c.connected and c._proc is not None:
            return int(c._proc.pid)
        return 0

    def backend_status(self) -> dict[str, Any]:
        with self._lock:
            ready = self._is_mcp_ready_locked()
            connected = bool(self._client and self._client.connected)
            pid = self.worker_pid
            note = self._verify_note
        return {
            "input_engine": self.input_engine,
            "primary_backend": "computer_use_linux_mcp" if ready else "native_qtdbus_fallback",
            "pinned_version": self.binary_version,
            "binary_path": str(self.binary_path),
            "binary_verified": ready,
            "verification_note": note,
            "mcp_connected": connected,
            "worker_pid": pid,
            "portal_only_enforced": True,
            "shell_tools_blocked": list(BLOCKED_CUL_TOOLS),
            "last_backend_used": self._last_backend_used,
        }

    def _call_mcp_json(self, tool_name: str, arguments: dict[str, Any], *, cancel_event=None) -> tuple[bool, dict[str, Any]]:
        guard = nullcontext() if tool_name in READONLY_CUL_TOOLS else DesktopInputLease()
        marker = getattr(getattr(self, "portal_input", None), "presence_marker", None)
        own = tool_name not in READONLY_CUL_TOOLS and isinstance(marker, ControlPresence)
        if own:
            marker.begin_input()
        try:
            return self._call_mcp_json_locked(tool_name, arguments, guard, cancel_event=cancel_event)
        finally:
            if own:
                marker.note_input()

    def _call_mcp_json_locked(self, tool_name: str, arguments: dict[str, Any], guard, *,
                              cancel_event=None) -> tuple[bool, dict[str, Any]]:
        with guard, self._lock:
            client = self._ensure_client_locked(cancel_event=cancel_event)
            if client is None:
                return False, {}
            if tool_name == "get_app_state":
                schema = next((entry["inputSchema"] for entry in client.tools if entry["name"] == tool_name), {})
                properties = schema.get("properties", {})
                if schema.get("additionalProperties") is False:
                    # These narrow the observation workload. Target and permission options are never dropped.
                    hints = {"tree_detail", "max_tree_bytes", "interactive_only"}
                    arguments = {k: v for k, v in arguments.items() if k not in hints or k in properties}
            res = client.call_tool(tool_name, arguments, cancel_event=cancel_event)
        self._last_backend_used = "computer_use_linux_mcp"
        if not res.get("ok"):
            return False, {"error": res.get("error", ""), "raw": res.get("text", "")}
        raw_txt = str(res.get("text") or "").strip()
        try:
            parsed = json.loads(raw_txt)
            if isinstance(parsed, dict):
                if res.get("image_data_url"):
                    parsed["_image_data_url"] = res["image_data_url"]
                return True, parsed
        except json.JSONDecodeError:
            pass
        return True, {"text": raw_txt, **({"_image_data_url": res["image_data_url"]} if res.get("image_data_url") else {})}

    def focused_window(self, *, cancel_event=None, fresh: bool = False) -> dict[str, Any]:
        scope = getattr(getattr(self, "_focus_scope", None), "current", None)
        if scope is not None:
            return scope.observe(lambda: self._read_focus(cancel_event=cancel_event, fresh=True))
        return self._read_focus(cancel_event=cancel_event, fresh=fresh)

    def _focus_after_input(self, cancel_event=None):
        """Use a new KWin receipt, or inspect the new target through MCP."""
        if cancel_event is not None and cancel_event.is_set():
            return {}
        scope = getattr(getattr(self, "_focus_scope", None), "current", None)
        if scope is not None:
            window = scope.unchanged_after_input()
            if window:
                return window
        if cancel_event is not None and cancel_event.is_set():
            return {}
        result = self._read_focus(cancel_event=cancel_event, fresh=True)
        return result.get("window", {}) if result.get("ok") else {}

    @property
    def native_windows(self) -> bool:
        """V3: KWin window model read directly over a persistent private connection."""
        return (getattr(self, "input_engine", "v1") == "v3" and getattr(self, "_native_kwin", False)
                and not (getattr(self, "_native_failed", False)
                         and time.monotonic() < getattr(self, "_native_retry_at", float("inf"))))

    def _native_snapshot(self):
        """Fresh KWin snapshot, or None when V3 must fall back to MCP. A locked session refuses."""
        from . import kwin_native
        try:
            snap = kwin_native.snapshot()
            self._native_failures, self._native_failed = 0, False
            return snap
        except kwin_native.LockedSession:
            return {"locked": True, "windows": [], "active": None}
        except (kwin_native.NativeUnavailable, TimeoutError, OSError, RuntimeError, ImportError):
            marker = getattr(self.portal_input, "presence_marker", None)
            if isinstance(marker, ControlPresence) and marker.sacrifice():
                return self._native_snapshot()  # the marker is paused briefly, so this retries once
            self._native_failures = getattr(self, "_native_failures", 0) + 1
            if self._native_failures >= 3:
                # The MCP fallback is ~10 times slower; a passing KWin fault must not keep it for the whole session.
                self._native_failed, self._native_retry_at = True, time.monotonic() + 15.0
            return None

    def _read_focus(self, *, cancel_event=None, fresh=False):
        cached = self._focused_cache
        now = time.monotonic()
        if not fresh and cached is not None and (now - cached[0]) <= 0.30:
            return dict(cached[1])
        t0 = now
        if self.native_windows:
            snap = self._native_snapshot()
            if snap is not None:
                fw = snap.get("active")
                if snap.get("locked") or not fw:
                    # Fail closed: a lock screen, no unique active normal window or a special surface.
                    return {"ok": False, "verified": False, "backend": "kwin_native", "window": {},
                            "summary": "Oturum kilitli veya doğrulanabilir aktif pencere yok."}
                elapsed = snap.get("duration_ms", 0)
                title = str(fw.get("title") or "")
                app = str(fw.get("app_id") or fw.get("wm_class") or "")
                res = {"ok": True, "verified": True, "backend": "kwin_native", "duration_ms": elapsed,
                       "window": dict(fw),
                       "summary": f"Aktif pencere: {title or app} (app_id: {app}, PID: {fw.get('pid')}, {elapsed} ms)"}
                self._last_backend_used = "kwin_native"
                self._focused_cache = (time.monotonic(), res)
                return dict(res)
        try:
            ok, data = self._call_mcp_json("focused_window", {}, cancel_event=cancel_event)
            if ok and isinstance(data.get("focused_window"), dict):
                fw = data["focused_window"]
                elapsed = int(round((time.monotonic() - t0) * 1000))
                title = str(fw.get("title") or "")
                app_id = str(fw.get("app_id") or fw.get("wm_class") or "")
                res = {
                    "ok": True,
                    "verified": True,
                    "backend": "computer_use_linux_mcp",
                    "duration_ms": elapsed,
                    "window": fw,
                    "summary": f"Aktif pencere: {title or app_id} (app_id: {app_id}, PID: {fw.get('pid')}, {elapsed} ms)",
                }
                self._focused_cache = (time.monotonic(), res)
                return dict(res)
        except Exception:
            pass
        self._last_backend_used = "native_qtdbus_fallback"
        return {
            "ok": False,
            "verified": False,
            "backend": "native_qtdbus_fallback",
            "window": {},
            "summary": "Aktif pencere KWin arka ucundan okunamadı.",
        }

    @staticmethod
    def _app_id_aliases(raw: str) -> set[str]:
        val = str(raw or "").strip().casefold().removesuffix(".desktop")
        if not val:
            return set()
        generic = {
            "org", "com", "net", "app", "kde", "xdg", "gtk", "qt", "qt6",
            "lib", "gnu", "desktop", "linux", "window", "bin",
        }
        out = {val}
        if "." in val:
            tail = val.rsplit(".", 1)[-1]
            if len(tail) >= 3 and tail not in generic:
                out.add(tail)
        if "-" in val:
            head = val.split("-", 1)[0]
            if len(head) >= 3 and head not in generic:
                out.add(head)
        for tok in list(out):
            compact = tok.replace("_", "").replace("-", "")
            if len(compact) >= 3 and compact not in generic:
                out.add(compact)
        if "onlyoffice" in val or "desktopeditors" in val:
            out.update({"onlyoffice", "desktopeditors", "onlyoffice-desktopeditors"})
        return {x for x in out if x}

    def focused_target(
        self,
        app_id: str,
        *,
        fresh: bool = True,
        window_id: int | None = None,
    ) -> dict[str, Any]:
        """Verify current KWin focus before delivering input to an approved application."""
        pinned = getattr(getattr(self, "_focus_scope", None), "window_id", None)
        if pinned is not None and window_id not in (None, pinned):
            return {}
        return self._match_focused_target(self.focused_window(fresh=fresh), app_id, pinned or window_id)

    def _match_focused_target(self, focus: dict, app_id: str, window_id: int | None) -> dict:
        from ..safety_constitution import is_sensitive_or_financial_window
        window = focus.get("window", {}) if focus.get("ok") else {}
        if not isinstance(window, dict) or not window:
            return {}
        if window.get("focused") is False or window.get("hidden") is True or window.get("minimized") is True:
            return {}
        if window_id is not None and str(window.get("window_id")) != str(window_id):
            return {}
        expected = self._app_id_aliases(app_id)
        names: set[str] = set()
        for k in ("app_id", "wm_class"):
            names.update(self._app_id_aliases(str(window.get(k) or "")))
        is_self = bool(expected & {"yaver", "yaverlinux", "yaver-linux"}) and (
            window.get("pid") == os.getpid() or "yaver" in str(window.get("title") or "").casefold()
        )
        if not is_self and (not expected or not (expected & names)):
            return {}
        if is_sensitive_or_financial_window(str(window.get("title") or ""), " ".join(names))[0]:
            return {}
        return window

    def _ensure_target_focused(
        self,
        app_id: str,
        *,
        window_id: int | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        """If target app is open but unfocused (e.g. Yaver chat stole focus), activate and verify focus.

        Refuses to guess between multiple ambiguous windows of the same application unless an exact
        `window_id` is supplied or matches the last explicitly focused window of that app.
        """
        self._last_focus_error = ""
        existing = self.focused_target(app_id, fresh=True, window_id=window_id)
        if existing and window_id is not None:
            return existing
        lw = self.list_windows(limit=40, cancel_event=cancel_event, internal=True)
        if existing and not lw.get("ok"):
            return existing
        if not lw.get("ok"):
            return {}
        expected = self._app_id_aliases(app_id)
        want_self = bool(expected & {"yaver", "yaverlinux", "yaver-linux"})
        from ..safety_constitution import is_sensitive_or_financial_window
        candidates: list[dict[str, Any]] = []
        for w in lw.get("windows") or []:
            if not isinstance(w, dict) or w.get("hidden") is True:
                continue
            wnames: set[str] = set()
            for k in ("app_id", "wm_class"):
                wnames.update(self._app_id_aliases(str(w.get(k) or "")))
            matched = bool(expected & wnames) or (
                want_self and (w.get("pid") == os.getpid() or "yaver" in str(w.get("title") or "").casefold())
            )
            if not matched:
                continue
            if is_sensitive_or_financial_window(str(w.get("title") or ""), " ".join(wnames))[0]:
                continue
            if window_id is not None and str(w.get("window_id")) != str(window_id):
                continue
            candidates.append(w)
        if existing:
            # A focused window of the right app is the target only when it is the app's only window or the one
            # this task explicitly targeted before; otherwise the owner's other window of the same app (e.g. their
            # own fish Konsole) would silently receive the agent's keys (2026-12-13, madde 7).
            if len(candidates) <= 1 or str(existing.get("window_id")) == str(self._last_target_window_id):
                return existing
            self._last_focus_error = (
                f"Aynı uygulamaya ({app_id}) ait {len(candidates)} açık pencere var; odaktaki pencerenin hedef "
                "olduğu doğrulanmadı. Yanlış pencereye girdi göndermemek için `window_id` belirt."
            )
            return {}
        if not candidates:
            return {}
        if len(candidates) > 1:
            if (
                self._last_target_window_id is not None
                and bool(expected & self._app_id_aliases(self._last_target_app))
            ):
                narrowed = [w for w in candidates if str(w.get("window_id")) == str(self._last_target_window_id)]
                if len(narrowed) == 1:
                    candidates = narrowed
        if len(candidates) != 1:
            self._last_focus_error = (
                f"Aynı uygulamaya ({app_id}) ait {len(candidates)} açık pencere var; "
                "yanlış pencereye girdi göndermemek için `window_id` belirt veya önce hedef pencereyi odakla."
            )
            return {}
        cand = candidates[0]
        target_wid = cand.get("window_id")
        self.activate_window(
            window_id=target_wid,
            pid=cand.get("pid") or None,
            app_id=str(cand.get("app_id") or cand.get("wm_class") or ""),
            title=str(cand.get("title") or "") if want_self else "",
            cancel_event=cancel_event,
        )
        deadline = time.monotonic() + 0.55
        while time.monotonic() < deadline:
            if cancel_event and cancel_event.is_set():
                return {}
            ft = self.focused_target(app_id, fresh=True, window_id=target_wid)
            if ft:
                return ft
            time.sleep(0.05)
        return self.focused_target(app_id, fresh=True, window_id=target_wid)

    def _list_windows_raw(self, *, cancel_event=None) -> tuple[bool, list]:
        """Window rows for internal input checks: native KWin under V3, else MCP."""
        if self.native_windows:
            snap = self._native_snapshot()
            if snap is not None:
                return (not snap.get("locked")), list(snap.get("windows") or [])
        ok, data = self._call_mcp_json("list_windows", {}, cancel_event=cancel_event)
        windows = data.get("windows") if ok else None
        return isinstance(windows, list), windows if isinstance(windows, list) else []

    def list_windows(self, *, limit: int = 25, cancel_event=None, internal: bool = False) -> dict[str, Any]:
        t0 = time.monotonic()
        why = ""
        try:
            if internal and self.native_windows:
                ok, rows = self._list_windows_raw(cancel_event=cancel_event)
                data = {"windows": rows, "_backend": "kwin_native"}
            else:
                try:
                    ok, data = self._call_mcp_json("list_windows", {}, cancel_event=cancel_event)
                except Exception as exc:
                    ok, data = False, {"error": f"{type(exc).__name__}: {exc}"}
                if not (ok and isinstance(data.get("windows"), list)) and self.native_windows:
                    why = str(data.get("error") or data.get("raw") or self._verify_note or "")
                    ok, rows = self._list_windows_raw(cancel_event=cancel_event)
                    data = {"windows": rows, "_backend": "kwin_native", "error": why}
            why = str(data.get("error") or "")
            if ok and isinstance(data.get("windows"), list):
                wins = data["windows"][: max(1, min(40, int(limit)))]
                from .portal_dialogs import classify_portal_window
                elapsed = int(round((time.monotonic() - t0) * 1000))
                lines = []
                for w in wins:
                    mark = "★ " if w.get("focused") else "• "
                    term = ""
                    if w.get("terminal_cwd") or w.get("terminal_command"):
                        term = f" [terminal: {w.get('terminal_command') or ''} @ {w.get('terminal_cwd') or ''}]"
                    kind = classify_portal_window(str(w.get("app_id") or w.get("wm_class") or ""), str(w.get("title") or ""))
                    if kind == "file_dialog":
                        term += " [KDE dosya penceresi: ekran görüntüsünde görünmez; desktop.file_dialog_select ile yanıtla]"
                    elif kind == "protected":
                        term += " [KDE izin penceresi: yalnız kullanıcı yanıtlar]"
                    lines.append(f"{mark}{w.get('title') or w.get('app_id')} ({w.get('app_id') or w.get('wm_class')}, PID {w.get('pid')}){term}")
                return {
                    "ok": True,
                    "verified": True,
                    "backend": data.get("_backend") or "computer_use_linux_mcp",
                    "duration_ms": elapsed,
                    "windows": wins,
                    "summary": f"Açık pencereler ({len(wins)}, {elapsed} ms):\n" + "\n".join(lines),
                }
        except Exception as exc:
            why = why or f"{type(exc).__name__}: {exc}"
        self._last_backend_used = "native_qtdbus_fallback"
        return {
            "ok": False,
            "verified": False,
            "backend": "native_qtdbus_fallback",
            "windows": [],
            "error": why[:300],
            "summary": "Pencere listesi alınamadı." + (f" Neden: {why[:160]}" if why else ""),
        }

    def list_accessible_apps(self, *, cancel_event=None) -> dict[str, Any]:
        try:
            ok, data = self._call_mcp_json("list_apps", {}, cancel_event=cancel_event)
            if ok and isinstance(data.get("accessible_apps"), list):
                apps = data["accessible_apps"]
                return {
                    "ok": True,
                    "verified": True,
                    "backend": "computer_use_linux_mcp",
                    "apps": apps,
                    "summary": f"AT-SPI erişilebilir uygulamalar ({len(apps)}): " + ", ".join(str(a.get("name", "")) for a in apps[:15]),
                }
        except Exception:
            pass
        if self.atspi_bridge is not None:
            self._last_backend_used = "native_qtdbus_fallback"
            apps = self.atspi_bridge.list_applications()
            return {
                "ok": True,
                "verified": True,
                "backend": "native_qtdbus_fallback",
                "apps": apps,
                "summary": f"AT-SPI (native QtDBus) uygulamalar ({len(apps)}): " + ", ".join(str(a.get("name", "")) for a in apps[:15]),
            }
        return {"ok": False, "verified": False, "backend": "none", "apps": [], "summary": "AT-SPI uygulamaları okunamadı."}

    def get_app_state(
        self,
        *,
        app_name: str = "",
        pid: int | None = None,
        window_id: int | None = None,
        include_screenshot: bool = False,
        interactive_only: bool = True,
        tree_detail: str = "compact",
        max_tree_bytes: int = 8192,
        cancel_event=None,
    ) -> dict[str, Any]:
        args: dict[str, Any] = {
            "include_screenshot": bool(include_screenshot),
            "interactive_only": bool(interactive_only),
            "tree_detail": str(tree_detail or "compact"),
            "max_tree_bytes": max(2048, min(16384, int(max_tree_bytes or 8192))),
        }
        if app_name:
            args["app_name_or_bundle_identifier"] = app_name
            if "." in app_name or "-" in app_name:
                args["app_id"] = app_name
        if pid is not None and pid > 0:
            args["pid"] = int(pid)
        if window_id is not None and window_id > 0:
            args["window_id"] = int(window_id)
        window_only = None
        try:
            ok, data = self._call_mcp_json("get_app_state", args, cancel_event=cancel_event)
            win_info = data.get("window_context") or data.get("window")
            has_tree = bool(data.get("accessibility_tree") or data.get("accessibility_tree_raw_count"))
            if (app_name and window_id is None and not win_info and not has_tree
                    and not (cancel_event and cancel_event.is_set())):
                aliases = self._app_id_aliases(app_name)
                windows = self.list_windows(limit=40, cancel_event=cancel_event).get("windows", [])
                matches = [
                    w for w in windows
                    if type(w.get("window_id")) is int
                    and (pid is None or w.get("pid") == pid)
                    and aliases & (self._app_id_aliases(w.get("app_id")) | self._app_id_aliases(w.get("wm_class")))
                ]
                if len(matches) == 1:
                    exact_args = {k: v for k, v in args.items() if k not in {"app_id", "app_name_or_bundle_identifier"}}
                    exact_args["window_id"] = matches[0]["window_id"]
                    ok, data = self._call_mcp_json("get_app_state", exact_args, cancel_event=cancel_event)
                    win_info = data.get("window_context") or data.get("window")
                    has_tree = bool(data.get("accessibility_tree") or data.get("accessibility_tree_raw_count"))
            has_accessibility = not data.get("accessibility_error") and has_tree
            if not isinstance(win_info, dict) and (refusal := self.browser_tree_refusal(app_name)):
                return {"ok": False, "verified": True, "outside_task": True, "error": refusal, "summary": refusal}
            if isinstance(win_info, dict):
                from ..safety_constitution import is_sensitive_or_financial_window
                protected, _ = is_sensitive_or_financial_window(
                    str(win_info.get("title") or ""), str(win_info.get("app_id") or win_info.get("wm_class") or ""),
                )
                if protected:
                    return {"ok": False, "verified": False, "blocked_by_policy": True,
                            "summary": "Hassas pencerenin içeriği okunmadı."}
                if self._outside_task(win_info):
                    from .tab_ownership import OUTSIDE_TR
                    return {"ok": False, "verified": True, "outside_task": True, "error": OUTSIDE_TR, "summary": OUTSIDE_TR}
            if ok and has_accessibility:
                data = _without_protected_accessibility_nodes(data)
                self._remember_elements(str(data.get("snapshot_id") or ""), data.get("accessibility_tree"))
                if isinstance(win_info, dict):
                    self._tree_of = {**dict(list(self._tree_of.items())[-8:]), str(data.get("snapshot_id") or ""): dict(win_info)}
                txt = json.dumps({k: v for k, v in data.items() if k != "_image_data_url"}, ensure_ascii=False)[:6000]
                wrapped = UntrustedContent.wrap(TrustBoundary.SCREEN_CONTENT, txt, origin_label="desktop:get_app_state", max_chars=6000)
                return {
                    "ok": True,
                    "verified": True,
                    "backend": "computer_use_linux_mcp",
                    "snapshot_id": data.get("snapshot_id", ""),
                    "state": data,
                    "image_data_url": data.get("_image_data_url", ""),
                    "untrusted": wrapped,
                    "summary": f"Uygulama durumu okundu ({app_name or pid or 'aktif'}):\n{wrapped.text[:1800]}",
                }
            if ok and not has_accessibility and isinstance(win_info, dict):
                from ..desktop_session_env import BROWSER_ACCESSIBILITY_OFF_HINT, chromium_accessibility_state
                a11y_state = chromium_accessibility_state(win_info.get("pid"))
                fb = self._build_fallback_guidance(
                    failed_method="atspi",
                    app_id=str(win_info.get("app_id") or win_info.get("wm_class") or app_name),
                    window=win_info,
                    accessibility_off=(a11y_state == "off"),
                )
                window_only = {
                    "ok": True,
                    "verified": True,
                    "backend": "computer_use_linux_mcp_window_only",
                    "snapshot_id": data.get("snapshot_id", ""),
                    "window_bounds": win_info.get("bounds") or {},
                    "accessibility_unavailable": True,
                    "accessibility_error": str(data.get("accessibility_error") or "AT-SPI ağacı boş.")[:200],
                    "state": {"window": win_info},
                    "image_data_url": data.get("_image_data_url", "") if include_screenshot else "",
                    **fb,
                    "summary": (
                        f"Pencere konumu okundu ({win_info.get('title') or app_name}); "
                        "AT-SPI denetimleri bulunamadı. " + fb["fallback_hint"]
                    ),
                }
                if a11y_state == "off":
                    window_only["browser_accessibility"] = "off"
                    window_only["summary"] += " " + BROWSER_ACCESSIBILITY_OFF_HINT
        except Exception:
            pass
        # Native KDE Wayland fallback: combine Yaver's QtDBus AtSpiBridge (window-relative extents)
        # with KWin window global logical bounds to provide exact physical mouse targets on any accessible app.
        native_app_name = app_name
        if window_only:
            window = window_only["state"]["window"]
            native_app_name = str(window.get("app_id") or window.get("wm_class") or app_name)
        if self.atspi_bridge is not None and native_app_name and not self.browser_tree_refusal(native_app_name):
            try:
                app_ref = self.atspi_bridge.find_application(native_app_name, cancel_event=cancel_event)
                if app_ref is not None:
                    win_bounds: dict[str, int] = {}
                    lw = self.list_windows(limit=40, cancel_event=cancel_event)
                    expected = self._app_id_aliases(native_app_name)
                    matching = []
                    for w in (lw.get("windows") or []):
                        wnames = self._app_id_aliases(str(w.get("app_id") or "")) | self._app_id_aliases(str(w.get("wm_class") or ""))
                        if expected & wnames and (pid is None or w.get("pid") == pid):
                            matching.append(w)
                    observed_id = window_only["state"]["window"].get("window_id") if window_only else None
                    target_id = window_id if window_id is not None else observed_id
                    targets = [w for w in matching if target_id is None or w.get("window_id") == target_id]
                    if len(targets) != 1:
                        return window_only or {"ok": False, "verified": False, "error": "Tekil hedef pencere doğrulanamadı."}
                    target = targets[0]
                    win_bounds = dict(target.get("bounds") or {})
                    if len(matching) > 1:
                        app_ref = self.atspi_bridge.find_toplevel(
                            app_ref, str(target.get("title") or ""), cancel_event=cancel_event,
                        )
                        if app_ref is None:
                            return window_only or {"ok": False, "verified": False, "error": "Hedef pencerenin AT-SPI kökü doğrulanamadı."}
                    elems = self.atspi_bridge.discover_for_app(
                        app_ref, max_nodes=160, use_cache=False, cancel_event=cancel_event,
                    )
                    controls: list[dict[str, Any]] = []
                    wx = int(win_bounds.get("x", 0)) if win_bounds else 0
                    wy = int(win_bounds.get("y", 0)) if win_bounds else 0
                    for el in elems:
                        if el.role.casefold() in ("push button", "toggle button", "menu item", "text", "entry", "label", "check box", "radio button", "combo box", "link", "spin button"):
                            ext = self.atspi_bridge.get_extents(el.bus_name, el.path, coord_type=1)
                            entry: dict[str, Any] = {
                                "role": el.role,
                                "name": el.name[:80],
                                "text": (el.text or "")[:120],
                            }
                            if ext:
                                entry["window_rect"] = ext
                                if win_bounds:
                                    cx = wx + ext["x"] + ext["width"] // 2
                                    cy = wy + ext["y"] + ext["height"] // 2
                                    entry["screen_center"] = {"x": cx, "y": cy}
                            controls.append(entry)
                            if len(controls) >= 80:
                                break
                    if not controls and window_only:
                        return window_only
                    payload = {
                        "app_name": app_ref["name"],
                        "window_bounds": win_bounds,
                        "controls": controls,
                        "control_count": len(controls),
                    }
                    txt = json.dumps(payload, ensure_ascii=False)[:6000]
                    wrapped = UntrustedContent.wrap(TrustBoundary.SCREEN_CONTENT, txt, origin_label="desktop:atspi_extents", max_chars=6000)
                    return {
                        "ok": True,
                        "verified": True,
                        "backend": "native_atspi_kwin",
                        "window_bounds": win_bounds,
                        "controls": controls,
                        "state": payload,
                        "image_data_url": window_only["image_data_url"] if window_only else "",
                        "untrusted": wrapped,
                        "summary": f"Uygulama arayüzü ve mantıksal ekran koordinatları okundu ({app_ref['name']}, {len(controls)} öge, pencere={win_bounds}).",
                    }
            except Exception as exc:
                if window_only:
                    return window_only
                return {"ok": False, "verified": False, "error": str(exc)[:240], "summary": f"Uygulama durumu alınamadı: {exc}"}
        if window_only:
            lines = self.visible_text(app_id=native_app_name, window_id=window_only["state"]["window"].get("window_id"), cancel_event=cancel_event)
            if lines:  # no accessibility tree, but the shared screen shows the window: give what it says instead of a list of other tools
                window_only["state"]["visible_text"] = lines
                window_only.pop("alternative_read_paths", None)
                window_only.pop("safe_alternatives", None)
                window_only.pop("fallback_hint", None)
                window_only["summary"] = (f"Pencere okundu ({window_only['state']['window'].get('title') or app_name}): görünen yazılar x,y ile "
                                          "yanıtta; yazıya desktop.click(target_text=…) ile tıkla.")
            return window_only
        fb = self._build_fallback_guidance(failed_method="atspi", app_id=app_name)
        return {
            "ok": False,
            "verified": False,
            "error": "Uygulama durumu okunamadı.",
            **fb,
            "summary": "Uygulama durumu okunamadı. " + fb["fallback_hint"],
        }

    def _remember_elements(self, snapshot_id: str, nodes) -> None:
        if not snapshot_id:
            return
        seen = self._seen_elements.pop(snapshot_id, {})
        for node in nodes or []:
            if isinstance(node, dict) and type(node.get("index")) is int and node.get("object_ref"):
                seen[node["index"]] = (str(node["object_ref"]), str(node.get("name") or ""))
        self._seen_elements[snapshot_id] = seen
        while len(self._seen_elements) > 8:
            self._seen_elements.pop(next(iter(self._seen_elements)))

    def _live_element(self, snapshot_id: str, element_index: int | None) -> tuple[str, str] | None:
        """(name when the tree was read, name now) of an element, or None when it cannot be compared."""
        known = self._seen_elements.get(snapshot_id or "", {}).get(element_index)
        if not known or self.atspi_bridge is None or "/" not in known[0]:
            return None
        bus, path = known[0].split("/", 1)
        try:
            now = self.atspi_bridge._get_prop(bus, "/" + path, "org.a11y.atspi.Accessible", "Name")
        except Exception:
            return None
        return " ".join(known[1].split()), " ".join(str(now or "").split())

    def _stale_element(self, snapshot_id: str, element_index: int | None) -> str:
        """Why an element number from an earlier reading must not be used any more, or "".

        The object behind a number stays the same while its label changes ("Önizle" becomes "Gönder"), so the number
        alone pressed the wrong button. Idea: Freefall (MIT), stale_target."""
        names = self._live_element(snapshot_id, element_index)
        if not names or not names[0] or names[0] == names[1]:
            return ""
        read, now = names
        if len(read) >= 60 and now.startswith(read.rstrip("….")):
            return ""  # the tree shortens long names
        return (f"Öğe ekran okunduğundan beri değişti (“{read[:60]}” → “{now[:60] or 'artık yok'}”); basılmadı. "
                "Arayüzü yeniden oku ve doğru öğeyi seç.")

    def get_tree_page(
        self,
        *,
        snapshot_id: str,
        query: str = "",
        role: str = "",
        interactive_only: bool = True,
        offset: int = 0,
        tree_detail: str = "compact",
        cancel_event=None,
    ) -> dict[str, Any]:
        """Paginate or search a previously captured AT-SPI snapshot via the selected computer-use-linux build."""
        sid = str(snapshot_id or "").strip()
        if not sid:
            return {"ok": False, "verified": False, "error": "snapshot_id gerekli."}
        if self._tabs_limited() and sid in self._tree_of and self._outside_task(self._tree_of[sid]):
            from .tab_ownership import OUTSIDE_TR
            return {"ok": False, "verified": True, "outside_task": True, "error": OUTSIDE_TR, "summary": OUTSIDE_TR}
        args: dict[str, Any] = {
            "snapshot_id": sid,
            "interactive_only": bool(interactive_only),
            "offset": max(0, int(offset or 0)),
            "tree_detail": str(tree_detail or "compact"),
        }
        if query:
            args["query"] = str(query)[:120]
        if role:
            args["role"] = str(role)[:60]
        try:
            ok, data = self._call_mcp_json("get_tree_page", args, cancel_event=cancel_event)
            if ok:
                data = _without_protected_accessibility_nodes(data)
                self._remember_elements(sid, data.get("nodes"))
                txt = json.dumps(data, ensure_ascii=False)[:5000]
                wrapped = UntrustedContent.wrap(TrustBoundary.SCREEN_CONTENT, txt, origin_label="desktop:get_tree_page", max_chars=5000)
                return {
                    "ok": True,
                    "verified": True,
                    "backend": "computer_use_linux_mcp",
                    "snapshot_id": sid,
                    "page": data,
                    "untrusted": wrapped,
                    "summary": f"AT-SPI sayfa sonucu ({query or role or 'tümü'}):\n{wrapped.text[:1600]}",
                }
            return {"ok": False, "verified": False, "error": str(data.get("error") or "AT-SPI sayfası okunamadı.")}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)[:240]}

    def activate_window(self, *, app_id: str = "", title: str = "", pid: int | None = None, window_id: int | None = None, cancel_event=None) -> dict[str, Any]:
        args: dict[str, Any] = {}
        if window_id is not None:
            args["window_id"] = int(window_id)
        if pid is not None:
            args["pid"] = int(pid)
        if app_id:
            args["app_id"] = app_id
        if title:
            args["title"] = title
        if not args:
            return {"ok": False, "verified": False, "error": "Hedef pencere belirtilmedi."}
        self.expect_reading()
        if (held := self._let_owner_finish(cancel_event)) is not None:
            return held
        def _focus_matches(obs: dict[str, Any]) -> bool:
            w_pid = obs.get("pid")
            w_wid = obs.get("window_id")
            w_app = str(obs.get("app_id") or obs.get("wm_class") or "").casefold()
            w_title = str(obs.get("title") or "").casefold()
            if obs.get("hidden") or obs.get("minimized") or obs.get("focused") is False:
                return False
            if window_id is not None and str(w_wid) != str(window_id):
                return False
            want_self = bool(app_id and (self._app_id_aliases(app_id) & {"yaver", "yaverlinux", "yaver-linux"}))
            app_ok = (not app_id) or bool(self._app_id_aliases(app_id) & self._app_id_aliases(w_app)) or (
                want_self and (str(w_pid) == str(os.getpid()) or "yaver" in w_title)
            )
            return (
                (pid is None or str(w_pid) == str(pid))
                and app_ok
                and (not title or title.casefold() in w_title)
            )

        def _verify_fresh_focus(attempts: int = 3) -> tuple[bool, dict[str, Any]]:
            observed: dict[str, Any] = {}
            for idx in range(attempts):
                fw = self.focused_window(cancel_event=cancel_event, fresh=True)
                if fw.get("ok") and isinstance(fw.get("window"), dict):
                    observed = fw["window"]
                    if _focus_matches(observed):
                        resolved_app = str(observed.get("app_id") or observed.get("wm_class") or app_id or "").strip()
                        if resolved_app and "yaver" not in resolved_app.casefold():
                            self._last_target_app = resolved_app
                            obs_wid = observed.get("window_id")
                            self._last_target_window_id = int(obs_wid) if isinstance(obs_wid, int) else None
                            self.record_observed_window_title(observed)
                        return True, observed
                if idx + 1 < attempts:
                    time.sleep(0.06)
            return False, observed

        backend_used = "computer_use_linux_mcp"
        ok = False
        data: dict[str, Any] = {}
        try:
            # A recent match is only a hint. Require a new KWin observation
            # before skipping activation, and only for an exact window.
            cached = self._focused_cache
            if (window_id is not None and cached and time.monotonic() - cached[0] <= 0.30
                    and _focus_matches(cached[1].get("window") or {})):
                matched, observed = _verify_fresh_focus(1)
                if matched:
                    return {
                        "ok": True, "verified": True, "focus_verified": True,
                        "observed_focused_window": observed, "backend": backend_used,
                        "data": {"already_focused": True},
                        "summary": "Hedef pencerenin zaten odakta olduğu doğrulandı.",
                    }
            native_done = False
            if self.native_windows:
                native_done, observed_focus = self._activate_native(_focus_matches, cancel_event)
                if native_done:
                    ok, data, backend_used, focus_verified = True, {"native": True}, "kwin_native", True
                    _verify_fresh_focus(1)  # records the target exactly as the MCP path does
            if not native_done:
                ok, data = self._call_mcp_json("activate_window", args, cancel_event=cancel_event)
            self._notify_desktop_mutation("activate_window")
            if not native_done:
                focus_verified = False
                observed_focus: dict[str, Any] = {}
            if ok and not native_done:
                focus_verified, observed_focus = _verify_fresh_focus(3)
            # Native KWin fallback whenever MCP fails OR did not achieve verified focus
            if not (ok and focus_verified):
                try:
                    from .kwin_window import change_window
                    lw = self.list_windows(limit=40, cancel_event=cancel_event)
                    cand = next((w for w in (lw.get("windows") or []) if _focus_matches(w)), None)
                    if cand is not None:
                        kw_res = change_window("focus", cand, {}, cancel_event=cancel_event)
                        if kw_res.get("ok"):
                            self._notify_desktop_mutation("activate_window")
                            ok = True
                            backend_used = "native_kwin_fallback"
                            focus_verified, observed_focus = _verify_fresh_focus(3)
                except Exception:
                    pass
            return {
                "ok": bool(ok and focus_verified),
                "verified": bool(ok and focus_verified),
                "focus_verified": focus_verified,
                "observed_focused_window": observed_focus,
                "backend": backend_used,
                "data": data,
                "summary": (
                    f"Pencere odaklandı ve aktif odak bağımsız doğrulandı: {title or app_id or pid or window_id}."
                    if (ok and focus_verified)
                    else f"Pencere odaklama isteği gönderildi ancak odak taze gözlemle doğrulanamadı ({title or app_id or pid or window_id})."
                    if ok
                    else f"Pencere odaklanamadı: {data.get('error', '')}"
                ),
            }
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)[:240]}

    def _activate_native(self, focus_matches, cancel_event=None) -> tuple[bool, dict[str, Any]]:
        """Activate exactly one matching KWin window and confirm with fresh snapshots (<=150 ms)."""
        from . import kwin_native
        snap = self._native_snapshot()
        if snap is None or snap.get("locked"):
            return False, {}
        cands = [w for w in snap.get("windows") or [] if focus_matches(dict(w, focused=True, hidden=False, minimized=False))]
        if len(cands) != 1:
            return False, {}
        try:
            if not kwin_native.activate(cands[0]["uuid"]):
                return False, {}
        except (kwin_native.NativeUnavailable, kwin_native.LockedSession, TimeoutError, RuntimeError):
            return False, {}
        deadline = time.monotonic() + 0.15
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return False, {}
            fw = self._read_focus(cancel_event=cancel_event, fresh=True)
            win = fw.get("window") if fw.get("ok") else None
            if isinstance(win, dict) and win.get("window_id") == cands[0]["window_id"] and focus_matches(win):
                return True, win
            if time.monotonic() >= deadline:
                return False, win or {}
            time.sleep(0.005)

    def _guard_input_target(
        self,
        *,
        app_id: str = "",
        text: str = "",
        check_focused: bool = True,
        check_game: bool = True,
        require_portal_input_active: bool = False,
        semantic: bool = False,
        focus_result: dict | None = None,
        cancel_event=None,
    ) -> str | None:
        """Fail-closed pre-flight security guard before semantic or physical input mutations."""
        from ..safety_constitution import is_sensitive_or_financial_window
        from .interaction import BLOCKED_AUTH_APPS, BLOCKED_AUTH_TEXT_RE
        from .portal_input import detect_active_fullscreen_game

        if require_portal_input_active and self.portal_input is not None and not getattr(self.portal_input, "active", False):
            return "Etkin KDE RemoteDesktop Portal fiziksel girdi yetkisi yok; önce Root modunda kullanıcı onayı gerekir."

        from .portal_dialogs import input_block_reason, is_portal_app

        low_app = (app_id or "").casefold()
        portal_target = bool(low_app) and is_portal_app(low_app)
        if portal_target:
            # A portal window is controllable only as a verified file dialog: the focused window's title decides.
            check_focused = True
        elif low_app and (any(b in low_app for b in BLOCKED_AUTH_APPS) or BLOCKED_AUTH_TEXT_RE.search(low_app)):
            return "Güvenlik/kimlik doğrulama penceresine (Polkit, KWallet, parola/sudo) girdi gönderilemez."
        sens_app, sens_cat = is_sensitive_or_financial_window("", app_id)
        if sens_app:
            return (
                "Kalıcı Güvenlik Anayasası: Ödeme/satın alma/bankacılık penceresine otonom girdi engellendi."
                if sens_cat == "financial_safety"
                else "Kalıcı Güvenlik Anayasası: Parola yöneticisi veya kimlik doğrulama penceresine girdi engellendi."
            )
        if text:
            import re as _re
            from ..memory_store import credential as _has_credential
            if _has_credential(text) or _re.search(
                r"(?i)(?:gh[pousr]_[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_-]{20,}|-----BEGIN\s+[A-Z ]*PRIVATE\s+KEY-----|\bsudo\s+(?:password|parola|şifre|sifre|-S)\b)",
                text,
            ):
                return "Parola veya hassas kimlik bilgisi içeren metin otomatik girdiyle gönderilemez."
        if check_game:
            game = detect_active_fullscreen_game()
            if game and game not in low_app:
                return f"Tam ekran oyun ({game}) etkinken fiziksel fare/klavye girdisi güvenlik nedeniyle ertelendi."
        if check_focused:
            fw = self.focused_window(cancel_event=cancel_event, fresh=True)
            if semantic:
                # Use this same fresh observation for both the self-input
                # prohibition and the sensitive-window checks below.
                observed = fw.get("window") if fw.get("ok") else None
                if not isinstance(observed, dict) or not observed:
                    return "Odak doğrulanamadı, erişilebilirlik girdisi durduruldu."
                own_ids = {"yaver", "yaverlinux", "yaver-linux"}
                actual = {str(observed.get(key) or "").casefold().removesuffix(".desktop")
                          for key in ("app_id", "wm_class")}
                # A hyphen prefix alone is ambiguous. Only disambiguate a
                # different process with an exact, non-self application ID.
                exact_external = (type(observed.get("pid")) is int and observed["pid"] > 0
                                  and low_app in actual and low_app not in own_ids)
                if (observed.get("pid") == os.getpid()
                        or any(name.rsplit(".", 1)[-1] in own_ids for name in actual)
                        or (self._app_id_aliases(app_id) & own_ids and not exact_external)):
                    return "Yaver'in kendi penceresine erişilebilirlik eylemi gönderilemez; onay ve ayarlar yalnız kullanıcıya aittir."
            if focus_result is not None:
                focus_result.update(fw)
            if portal_target and not (fw.get("ok") and isinstance(fw.get("window"), dict)):
                return "Odaktaki pencere doğrulanamadı; KDE dosya penceresine girdi gönderilmedi."
            if fw.get("ok") and isinstance(fw.get("window"), dict):
                w = fw["window"]
                w_title = str(w.get("title") or "")
                w_app = f"{w.get('app_id') or ''} {w.get('wm_class') or ''}".strip()
                f_blob = f"{w_app} {w_title}".casefold()
                if is_portal_app(w_app):
                    reason = input_block_reason(str(w.get("app_id") or w.get("wm_class") or ""), w_title)
                    if reason:
                        return "Odaktaki pencere: " + reason
                elif portal_target:
                    return "Hedef KDE dosya penceresi odakta değil; girdi durduruldu."
                elif any(b in f_blob for b in BLOCKED_AUTH_APPS) or BLOCKED_AUTH_TEXT_RE.search(f_blob):
                    return "Odaktaki pencere güvenlik/parola/yetkilendirme penceresi olduğu için girdi engellendi."
                sens_fw, sens_fw_cat = is_sensitive_or_financial_window(w_title, w_app)
                if sens_fw:
                    return (
                        "Kalıcı Güvenlik Anayasası: Odaktaki pencere ödeme/satın alma/bankacılık akışı olduğu için koordinat/klavye girdisi engellendi."
                        if sens_fw_cat == "financial_safety"
                        else "Kalıcı Güvenlik Anayasası: Odaktaki pencere parola/kimlik doğrulama penceresi olduğu için girdi engellendi."
                    )
                if not self._switching_tab and self._outside_task(w):
                    from .tab_ownership import OUTSIDE_TR
                    return OUTSIDE_TR
                if semantic and self._tabs_limited():
                    from .tab_ownership import BROWSER_RE, OUTSIDE_TR, is_browser
                    if BROWSER_RE.search(low_app) and not is_browser(w):
                        return OUTSIDE_TR  # the element is in a browser window behind; whose tab it shows is not known
                focused_app = w_app or low_app
            else:
                focused_app = ""
            if text:
                from ..safety_constitution import typed_text_execution_risk
                if typed_text_execution_risk(text, focused_app):
                    return ("Kalıcı Güvenlik Anayasası: Kimlik deposu yolu veya yıkıcı komut içeren metin bir terminale "
                            "ya da doğrulanamayan odağa yazılamaz; metin orada komut olarak çalışabilir.")
        elif text:
            from ..safety_constitution import typed_text_execution_risk
            if typed_text_execution_risk(text, low_app):
                return ("Kalıcı Güvenlik Anayasası: Kimlik deposu yolu veya yıkıcı komut içeren metin bir terminale "
                        "ya da doğrulanamayan odağa yazılamaz; metin orada komut olarak çalışabilir.")
        return None

    def doctor(self, *, cancel_event=None) -> dict[str, Any]:
        ok, data = self._call_mcp_json("doctor", {}, cancel_event=cancel_event)
        portal_caps = self.portal_input.capabilities() if self.portal_input is not None else {}
        return {
            "ok": ok,
            "verified": ok,
            "backend": "computer_use_linux_mcp",
            "doctor": data,
            "portal_input": portal_caps,
            "screen_sharing_active": bool(self.portal_session and getattr(self.portal_session, "active", False)),
            "summary": (
                f"Masaüstü kontrol tanılaması tamamlandı (portal-only zorunlu, kabuk kapalı; "
                f"ekran paylaşımı={'etkin' if (self.portal_session and getattr(self.portal_session, 'active', False)) else 'kapalı'}, "
                f"fiziksel portal girdisi={'etkin' if portal_caps.get('portal_input_active') else 'kapalı'})."
                if ok
                else f"Masaüstü kontrol tanılaması alınamadı: {data.get('error', '')}"
            ),
        }

    def can_reuse_control_share(self) -> bool:
        portal, pi = self.portal_session, self.portal_input
        return bool(
            portal and portal.active and not portal.pending and not portal.locked
            and portal.control_active and not portal.control_revoked and portal.handle
            and pi and pi.active and getattr(pi, "_shared_session", False)
            and getattr(pi, "_session_handle", None) == portal.handle
            and self._screen_allowed and self._screen_allowed()
            and self._input_allowed and self._input_allowed()
        )

    def _start_share_step(self, context, handle):
        if context.get("reuse_share_only"):
            # A prior step or the user may have closed the session since plan validation.
            if not self.can_reuse_control_share():
                raise PolicyError("Yetkili paylaşım sona erdi. Yeni paylaşım için açık izin gerekli.")
            return {"ok": True, "verified": True, "control_active": True, "summary": self.portal_session.status}
        return self.screen_share("start", cancel_event=handle.cancel_event)

    def screen_share(
        self,
        action: str,
        *,
        cancel_event=None,
        automatic=True,
        require_control: bool = False,
    ) -> dict[str, Any]:
        portal = self.portal_session
        if portal is None:
            raise PolicyError("KDE ekran paylaşımı kullanılamıyor.")
        self.expect_reading()
        if action == "status":
            return {"ok": True, "verified": True, "active": portal.active, "pending": portal.pending,
                    "input_active": bool(getattr(self.portal_input, "active", False)),
                    "control_active": bool(getattr(portal, "control_active", False)),
                    "observation_only": bool(getattr(portal, "observation_only", not getattr(portal, "control_active", False))),
                    "frame_verified": bool(getattr(portal, "frame_verified", False)),
                    "summary": portal.status}
        if action == "stop" and self._screen_stop:
            self.clear_raw_frame_cache()
            self._on_gui(self._screen_stop)
            return {"ok": not (portal.active or portal.pending), "verified": not (portal.active or portal.pending),
                    "summary": portal.status}
        if (action != "start" or not self._screen_start or not self._screen_allowed
                or not self._screen_allowed() or not self._input_allowed or not self._input_allowed()):
            raise PolicyError("Ekran paylaşımı bu modda veya gizlilik ayarları nedeniyle başlatılamadı.")
        if getattr(portal, "control_revoked", False):
            raise PolicyError("Kullanıcı masaüstü kontrolünü durdurdu. Paylaşımı yeniden Yaver arayüzünden başlatabilir.")
        # A repeated observation request never requires a broader device grant.
        is_obs_only = bool(
            portal.active
            and not getattr(portal, "control_active", False)
            and not bool(getattr(self.portal_input, "active", False) and getattr(self.portal_input, "_shared_session", False))
        )
        needs_control_upgrade = bool(
            is_obs_only and require_control
        )
        started = (not (portal.active or portal.pending)) or needs_control_upgrade
        if started:
            def _invoke_start():
                try:
                    self._screen_start(automatic, upgrade_to_control=needs_control_upgrade)
                except TypeError:
                    self._screen_start(automatic)
            self._on_gui(_invoke_start)
        # A repeated start while the same KDE dialog is still open must not stack another long wait.
        wait_s = float(self._portal_consent_wait_s) if started else min(5.0, float(self._portal_consent_wait_s))
        deadline = time.monotonic() + wait_s
        while portal.pending and time.monotonic() < deadline:
            if cancel_event and cancel_event.wait(0.1):
                break
            if cancel_event is None:
                time.sleep(0.1)
        if started and self._screen_stop and cancel_event is not None and cancel_event.is_set():
            self._on_gui(self._screen_stop)
            return {"ok": False, "verified": False, "authorization_required": True,
                    "summary": "İşlem iptal edildi; KDE ekran paylaşımı isteği kapatıldı."}
        if portal.pending:
            # Leave the owner's KDE dialog open: closing it here would discard a late
            # "Allow + remember" and its restore token. The share starts when the owner answers.
            return {"ok": False, "verified": False, "authorization_required": True, "pending": True,
                    "requires_portal_consent": True,
                    "do_not_retry": True,
                    "summary": ("KDE ekran paylaşımı ve kontrol izni penceresi hâlâ açık; sahibinin yanıtını bekliyor. "
                                "İzni yeniden isteme: aynı pencere geçerli. Onay verildikten sonra görev otomatik devam eder.")}
        if require_control and portal.active and getattr(portal, "control_active", False) and self.portal_input is not None:
            # Qt controlChanged sinyalinin portal_input.attach_shared_session() işlemini tamamlaması için kısa bekleme
            attach_deadline = time.monotonic() + 0.8
            while not self.portal_input.active and time.monotonic() < attach_deadline:
                time.sleep(0.02)
        if require_control:
            ctrl_ok = bool(portal.active and (getattr(portal, "control_active", False) or getattr(self.portal_input, "active", False)))
            return {
                "ok": ctrl_ok,
                "verified": ctrl_ok,
                "control_active": ctrl_ok,
                "requires_portal_consent": not ctrl_ok,
                "summary": portal.status,
            }
        return {"ok": portal.active, "verified": portal.active, "control_active": bool(getattr(portal, "control_active", False)), "summary": portal.status}

    @staticmethod
    def _sleep_cancelable(seconds: float, cancel_event=None) -> bool:
        """Wait up to `seconds` in 40ms slices; returns False if cancelled."""
        dur = max(0.0, min(3.5, float(seconds or 0.0)))
        if dur <= 0.0:
            return not (cancel_event is not None and cancel_event.is_set())
        deadline = time.monotonic() + dur
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                return False
            rem = deadline - time.monotonic()
            if cancel_event is not None:
                if cancel_event.wait(min(0.04, max(0.005, rem))):
                    return False
            else:
                time.sleep(min(0.04, max(0.005, rem)))
        return not (cancel_event is not None and cancel_event.is_set())

    def _read_oneshot_frame_guarded(self, portal, *, cancel_event=None, timeout: float = 1.5) -> tuple[bytes | None, bool]:
        """Tek aktif PipeWire tüketicisi değişmezi: canlı akış açıkken eşzamanlı 2. PipeWireFrameReader.read() açmaz.

        Dönüş: (raw_bytes, consumer_acquired). Canlı tüketici durdurulup kilitlenemezse (None, False) döner.
        """
        live_stream = getattr(portal, "_live_stream", None)
        exclusive_ctx = None
        if hasattr(portal, "exclusive_pipewire_consumer") and callable(portal.exclusive_pipewire_consumer):
            exclusive_ctx = portal.exclusive_pipewire_consumer(timeout=timeout)
        elif live_stream is not None and callable(getattr(live_stream, "exclusive_consumer", None)):
            exclusive_ctx = live_stream.exclusive_consumer(timeout=timeout)

        if exclusive_ctx is not None:
            with exclusive_ctx as acquired:
                if not acquired:
                    return None, False
                return self._perform_oneshot_read(portal, cancel_event=cancel_event), True

        if live_stream is not None and getattr(live_stream, "has_active_consumer", False):
            suspend = getattr(live_stream, "suspend_continuous", None)
            if not (callable(suspend) and suspend(timeout=timeout)):
                return None, False
        return self._perform_oneshot_read(portal, cancel_event=cancel_event), True

    def _perform_oneshot_read(self, portal, *, cancel_event=None) -> bytes:
        if hasattr(portal, "frame_snapshot"):
            fd, stream, serial, epoch = self._on_gui(portal.frame_snapshot)
            try:
                raw_img = portal.frames.read(fd, stream, serial=serial, cancel=cancel_event)
            finally:
                os.close(fd)
            if not portal.active or portal.generation != epoch or portal.locked:
                raise PolicyError("Ekran paylaşımı kare alınırken değişti; görüntü gönderilmedi.")
            return raw_img
        return portal.capture(target=None)

    def _acquire_authorized_raw_frame(
        self,
        *,
        fresh: bool = False,
        wait_ms: int = 0,
        wait_after_seq: int | None = None,
        wait_for_stable: bool = False,
        max_frame_age_s: float = 4.0,
        screen_settled: bool = False,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Acquire a validated raw frame from the active authorized KDE ScreenCast session."""
        from ..actions.portal import PipeWireFrameReadError

        if ((self._screen_allowed is not None and not self._screen_allowed())
                or self.portal_session is None or not getattr(self.portal_session, "active", False)):
            self.clear_raw_frame_cache()
            fw_now = self.focused_window(cancel_event=cancel_event, fresh=False)
            win_now = fw_now.get("window") if isinstance(fw_now, dict) and fw_now.get("ok") else {}
            fb = self._build_fallback_guidance(
                failed_method="screen_capture",
                window=win_now,
                screen_sharing_active=False,
            )
            return {
                "ok": False,
                "verified": False,
                "screen_verified": False,
                "is_stale": False,
                "captured_at": None,
                "frame_age_s": None,
                "authorization_required": True,
                **fb,
                "error": "Etkin kullanıcı onaylı KDE ekran paylaşımı oturumu yok; gizli ekran görüntüsü alınmadı.",
                "summary": "Ekran görüntüsü alınmadı: Önce Yaver arayüzünden KDE ekran paylaşımını başlatmalısın.",
            }
        # Refuse capture when a password manager, auth dialog, or payment window is focused
        from ..safety_constitution import is_sensitive_or_financial_window
        fw = self.focused_window(cancel_event=cancel_event, fresh=True)
        if self._tabs_limited() and not (fw.get("ok") and isinstance(fw.get("window"), dict)):
            from .tab_ownership import OUTSIDE_TR
            return {"ok": False, "verified": False, "screen_verified": False, "is_stale": False, "captured_at": None, "frame_age_s": None,
                    "error": "Öndeki pencere okunamadı.", "summary": "Öndeki pencere okunamadı; ekran görüntüsü alınmadı."}
        if fw.get("ok") and isinstance(fw.get("window"), dict):
            w = fw["window"]
            is_sens, sens_cat = is_sensitive_or_financial_window(
                str(w.get("title") or ""), f"{w.get('app_id') or ''} {w.get('wm_class') or ''}"
            )
            if is_sens:
                self.clear_raw_frame_cache()
                return {
                    "ok": False,
                    "verified": True,
                    "screen_verified": False,
                    "is_stale": False,
                    "captured_at": None,
                    "frame_age_s": None,
                    "blocked_by_policy": True,
                    "safe_alternatives": ["desktop.focused_window"],
                    "error": f"Kalıcı Güvenlik Anayasası ({sens_cat}): Hassas parola/yetkilendirme/ödeme penceresi odaktayken ekran görüntüsü alınmaz.",
                    "blocked_window_app": str(w.get("app_id") or w.get("wm_class") or "")[:80],
                    "blocks_only": "screen_capture",
                    "summary": (
                        f"Ekran görüntüsü alınmadı: öndeki pencere ({str(w.get('app_id') or w.get('wm_class') or 'bilinmiyor')[:80]}) "
                        "parola, kimlik doğrulama veya ödeme penceresi. Engel yalnız ekran görüntüsü için ve yalnız bu pencere "
                        "öndeyken geçerli; dosya, önizleme ve diğer bağımsız adımlara devam edilebilir."
                    ),
                }

            if self._outside_task(w):
                from .tab_ownership import OUTSIDE_TR
                self.clear_raw_frame_cache()
                return {"ok": False, "verified": True, "screen_verified": False, "is_stale": False, "captured_at": None,
                        "frame_age_s": None, "outside_task": True, "safe_alternatives": ["desktop.open_url"],
                        "error": OUTSIDE_TR, "summary": OUTSIDE_TR}

        if wait_ms and int(wait_ms) > 0:
            if not self._sleep_cancelable(min(3000, int(wait_ms)) / 1000.0, cancel_event):
                return {
                    "ok": False,
                    "verified": False,
                    "screen_verified": False,
                    "is_stale": False,
                    "captured_at": None,
                    "frame_age_s": None,
                    "cancelled": True,
                    "error": "Ekran karesi beklemesi iptal edildi.",
                    "summary": "Ekran karesi iptal edildi.",
                }

        portal = self.portal_session
        raw_img = None
        stream_mode = "oneshot_pipewire"
        frame_seq = 0
        frame_ts = time.monotonic()
        frame_age_ms = 0.0
        stale_refresh_attempted = False
        last_exc = None
        eff_max_age_s = max(0.2, float(max_frame_age_s or 4.0))

        eff_wait_seq = wait_after_seq
        # If fresh is requested (or a desktop mutation happened recently), prefer a newer live frame
        if fresh and eff_wait_seq is None and hasattr(portal, "live_frame_seq"):
            cur_seq = int(portal.live_frame_seq() or 0)
            if cur_seq > 0:
                eff_wait_seq = cur_seq

        live = None
        if (fresh and wait_after_seq is None and hasattr(portal, "settled_frame")
                and (screen_settled or time.monotonic() - self._last_mutation_mono > 0.6)):
            # Nothing was just sent and the screen is still: the buffered frame already is the current screen.
            live = portal.settled_frame(cancel=cancel_event, **({"wait_timeout_s": 0.15} if screen_settled else {}))
        proven_current = live is not None  # no newer frame than this one exists, whatever its number
        if live is None and hasattr(portal, "latest_frame"):
            live = portal.latest_frame(
                max_age_s=0.35 if fresh else min(0.9, eff_max_age_s),
                wait_after_seq=eff_wait_seq,
                wait_timeout_s=0.45 if (fresh or eff_wait_seq is not None) else 0.35,
                cancel=cancel_event,
            )
            # If waiting for a newer seq timed out on a static screen, grab the latest buffered frame cleanly
            # rather than spawning a competing second pipewiresrc consumer on the same KWin ScreenCast node.
            if live is None and not (cancel_event and cancel_event.is_set()):
                live = portal.latest_frame(
                    max_age_s=min(3.5, eff_max_age_s),
                    wait_after_seq=None,
                    wait_timeout_s=0.25,
                    cancel=cancel_event,
                )
        if live is not None:
            frame_seq, frame_ts, raw_img = live
            live_stream = getattr(portal, "_live_stream", None)
            stream_mode = "ondemand_pipewire_jpeg" if getattr(live_stream, "_adaptive_ondemand", False) else "continuous_pipewire_buffer"
            frame_age_ms = round(max(0.0, (time.monotonic() - frame_ts) * 1000.0), 1)

        if raw_img is None:
            for attempt in range(2):
                if cancel_event and cancel_event.is_set():
                    return {
                        "ok": False,
                        "verified": False,
                        "screen_verified": False,
                        "is_stale": False,
                        "captured_at": None,
                        "frame_age_s": None,
                        "cancelled": True,
                        "error": "Ekran karesi iptal edildi.",
                        "summary": "Ekran karesi iptal edildi.",
                    }
                try:
                    raw_cand, acquired = self._read_oneshot_frame_guarded(portal, cancel_event=cancel_event, timeout=1.5)
                    if not acquired:
                        raise PipeWireFrameReadError("Canlı PipeWire akışı meşgul; ikinci tüketici açılmadı.")
                    raw_img = raw_cand
                    stream_mode = "oneshot_pipewire"
                    frame_ts = time.monotonic()
                    frame_age_ms = 0.0
                    break
                except Exception as exc:
                    if isinstance(exc, PolicyError) and not isinstance(exc, PipeWireFrameReadError):
                        raise
                    last_exc = exc
                    if attempt == 0:
                        authorized_generation = getattr(portal, "generation", 0)
                        if hasattr(portal, "recover_stream"):
                            try:
                                portal.recover_stream()
                            except Exception:
                                pass
                        if (not portal.active or getattr(portal, "locked", False)
                                or getattr(portal, "generation", 0) != authorized_generation):
                            raise PolicyError("KDE ekran paylaşımı kare alınırken değişti; görüntü gönderilmedi.")
                        if not self._sleep_cancelable(0.2, cancel_event):
                            return {
                                "ok": False,
                                "verified": False,
                                "screen_verified": False,
                                "is_stale": False,
                                "captured_at": None,
                                "frame_age_s": None,
                                "cancelled": True,
                                "error": "Ekran karesi iptal edildi.",
                                "summary": "Ekran karesi iptal edildi.",
                            }
                        if hasattr(portal, "latest_frame"):
                            live = portal.latest_frame(max_age_s=min(0.9, eff_max_age_s), wait_timeout_s=0.35, cancel=cancel_event)
                            if live is not None:
                                if (not portal.active or getattr(portal, "locked", False)
                                        or getattr(portal, "generation", 0) != authorized_generation):
                                    raise PolicyError("KDE ekran paylaşımı kare alınırken değişti; görüntü gönderilmedi.")
                                frame_seq, frame_ts, raw_img = live
                                stream_mode = "continuous_pipewire_buffer"
                                frame_age_ms = round(max(0.0, (time.monotonic() - frame_ts) * 1000.0), 1)
                                break

        if raw_img is None:
            raise last_exc or RuntimeError("Ekran karesi alınamadı.")

        # Stale-frame detection & ONE safe refresh without violating the single PipeWire consumer invariant.
        # Only evaluate staleness against real monotonic timestamps from continuous PipeWire buffer
        # (freshly captured one-shot frames and synthetic small test timestamps are already current).
        now_m = time.monotonic()
        has_real_ts = (
            stream_mode == "continuous_pipewire_buffer"
            and isinstance(frame_ts, (int, float))
            and frame_ts > 0.0
            and now_m >= frame_ts
            and (now_m - frame_ts) < 86_400.0
            and (now_m < 100.0 or frame_ts >= 100.0)
        )
        cur_age_s = max(0.0, now_m - frame_ts) if has_real_ts else 0.0
        if has_real_ts and cur_age_s > eff_max_age_s and not (cancel_event and cancel_event.is_set()):
            stale_refresh_attempted = True
            if hasattr(portal, "latest_frame"):
                try:
                    refreshed = portal.latest_frame(
                        max_age_s=eff_max_age_s,
                        wait_after_seq=frame_seq if frame_seq > 0 else None,
                        wait_timeout_s=0.45,
                        cancel=cancel_event,
                    )
                except StopIteration:
                    refreshed = None
                if refreshed is not None:
                    r_seq, r_ts, r_raw = refreshed
                    if r_ts > frame_ts or (time.monotonic() - r_ts) <= eff_max_age_s:
                        frame_seq, frame_ts, raw_img = r_seq, r_ts, r_raw
                        cur_age_s = max(0.0, time.monotonic() - frame_ts)
            if cur_age_s > eff_max_age_s and hasattr(portal, "recover_stream") and not (cancel_event and cancel_event.is_set()):
                authorized_generation = getattr(portal, "generation", 0)
                try:
                    portal.recover_stream()
                except Exception:
                    pass
                if (not portal.active or getattr(portal, "locked", False)
                        or getattr(portal, "generation", 0) != authorized_generation):
                    raise PolicyError("KDE ekran paylaşımı bayat kare yenilenirken değişti; görüntü gönderilmedi.")
                if hasattr(portal, "latest_frame"):
                    try:
                        refreshed2 = portal.latest_frame(
                            max_age_s=eff_max_age_s,
                            wait_timeout_s=0.45,
                            cancel=cancel_event,
                        )
                    except StopIteration:
                        refreshed2 = None
                    if refreshed2 is not None:
                        r_seq, r_ts, r_raw = refreshed2
                        if r_ts > frame_ts or (time.monotonic() - r_ts) <= eff_max_age_s:
                            frame_seq, frame_ts, raw_img = r_seq, r_ts, r_raw
                            cur_age_s = max(0.0, time.monotonic() - frame_ts)
            frame_age_ms = round(max(0.0, cur_age_s * 1000.0), 1)

        # Bounded stability wait (max 2 samples, ~220ms apart) so newly loaded pages/profiles finish painting
        settled = True
        if wait_for_stable and hasattr(portal, "latest_frame"):
            from .visual_perception import frames_visual_diff
            prev_raw = raw_img
            prev_seq = frame_seq
            for _ in range(2):
                if not self._sleep_cancelable(0.22, cancel_event):
                    return {
                        "ok": False,
                        "verified": False,
                        "screen_verified": False,
                        "is_stale": False,
                        "captured_at": None,
                        "frame_age_s": None,
                        "cancelled": True,
                        "error": "Ekran beklemesi iptal edildi.",
                        "summary": "Ekran karesi iptal edildi.",
                    }
                nxt = portal.latest_frame(max_age_s=0.6, wait_after_seq=prev_seq if prev_seq > 0 else None, wait_timeout_s=0.30, cancel=cancel_event)
                if nxt is None:
                    settled = True
                    break
                n_seq, n_ts, n_raw = nxt
                delta = frames_visual_diff(prev_raw, n_raw)
                raw_img, frame_seq, frame_ts = n_raw, n_seq, n_ts
                frame_age_ms = round(max(0.0, (time.monotonic() - frame_ts) * 1000.0), 1)
                if 0.0 <= delta <= 1.2:
                    settled = True
                    break
                settled = False
                prev_raw, prev_seq = n_raw, n_seq

        frame_age_s = round(max(0.0, time.monotonic() - frame_ts), 3)
        frame_age_ms = round(frame_age_s * 1000.0, 1)
        is_stale = bool(frame_age_s > eff_max_age_s)
        captured_at = round(time.time() - frame_age_s, 3)
        screen_verified = bool(raw_img is not None and not is_stale)

        # Resolve logical monitor geometry & origin
        log_size = getattr(self.portal_input, "_stream_size", None) if self.portal_input is not None else None
        mon_pos = getattr(self.portal_input, "_stream_position", None) if self.portal_input is not None else None
        if log_size is None:
            streams = getattr(portal, "streams", ()) or ()
            props = streams[0][1] if streams and isinstance(streams[0], (list, tuple)) and len(streams[0]) == 2 and isinstance(streams[0][1], dict) else {}
            ls = props.get("logical_size") or props.get("size")
            if isinstance(ls, (list, tuple)) and len(ls) == 2:
                log_size = (int(ls[0]), int(ls[1]))
            if mon_pos is None and isinstance(props.get("position"), (list, tuple)) and len(props["position"]) == 2:
                mon_pos = (int(props["position"][0]), int(props["position"][1]))
        focused_info = fw.get("window") if (fw.get("ok") and isinstance(fw.get("window"), dict)) else {}
        if raw_img is not None and (raw_img := self._outside_now(raw_img, log_size, mon_pos, cancel_event=cancel_event)) is None:
            from .tab_ownership import OUTSIDE_TR
            self.clear_raw_frame_cache()
            return {"ok": False, "verified": True, "screen_verified": False, "is_stale": False, "captured_at": None, "frame_age_s": None,
                    "outside_task": True, "safe_alternatives": ["desktop.open_url"], "error": OUTSIDE_TR, "summary": OUTSIDE_TR}
        return {
            "ok": True,
            "raw_bytes": raw_img,
            "stream_mode": stream_mode,
            "frame_seq": frame_seq,
            "frame_ts": frame_ts,
            "captured_at": captured_at,
            "frame_age_s": frame_age_s,
            "frame_age_ms": frame_age_ms,
            "is_stale": is_stale,
            "screen_verified": screen_verified,
            "stale_refresh_attempted": stale_refresh_attempted,
            "fresh": (not is_stale) and (proven_current or eff_wait_seq is None or stream_mode == "oneshot_pipewire"
                                         or frame_seq > eff_wait_seq),
            "settled": settled,
            "logical_size": log_size,
            "monitor_pos": tuple(mon_pos) if mon_pos else (0, 0),
            "focused_info": focused_info,
            "generation": int(getattr(portal, "generation", 0) or 0),
        }

    def capture_authorized_screen(
        self,
        *,
        run_ocr: bool = False,
        fresh: bool = False,
        wait_ms: int = 0,
        wait_for_stable: bool = False,
        detail: str = "balanced",
        changed_only: bool = False,
        progress_tr: str = "",
        wait_after_seq: int | None = None,
        auto_recover: bool = True,
        max_frame_age_s: float = 4.0,
        screen_settled: bool = False,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Capture a live high-clarity overview frame strictly from an active user-authorized ScreenCast Portal session."""
        try:
            from ..actions.portal import prepare_vision_image
            from ..actions.screen_watch import signature as frame_signature, different as frames_different
            with self._lock:
                prev_raw_entry = dict(self._last_raw_frame) if isinstance(self._last_raw_frame, dict) else None
            acq = self._acquire_authorized_raw_frame(
                screen_settled=screen_settled,
                fresh=bool(fresh or screen_settled or (self._last_mutation_mono and (time.monotonic() - self._last_mutation_mono) < 1.5)),
                wait_ms=wait_ms,
                wait_after_seq=wait_after_seq,
                wait_for_stable=wait_for_stable,
                max_frame_age_s=max_frame_age_s,
                cancel_event=cancel_event,
            )
            if not acq.get("ok"):
                return acq
            raw_img = acq["raw_bytes"]
            log_size = acq["logical_size"]
            mon_pos = acq["monitor_pos"]
            focused_info = acq["focused_info"]

            # Aynı (generation, frame_seq, detail) karesi için gereksiz Pillow decode/encode tekrarını atla.
            cache_key = (int(acq.get("generation") or 0), int(acq.get("frame_seq") or 0), str(detail or "balanced"))
            with self._lock:
                cached_prep = dict(self._last_prepared_capture) if isinstance(self._last_prepared_capture, dict) else None
                cached_ocr = dict(self._last_ocr_cache) if isinstance(self._last_ocr_cache, dict) else None
            if (
                not changed_only
                and not run_ocr
                and cache_key[1] > 0
                and cached_prep is not None
                and cached_prep.get("_cache_key") == cache_key
            ):
                reused = dict(cached_prep["payload"])
                reused["captured_at"] = acq.get("captured_at")
                reused["frame_age_s"] = acq.get("frame_age_s")
                reused["frame_age_ms"] = acq["frame_age_ms"]
                reused["is_stale"] = bool(acq.get("is_stale", False))
                reused["screen_verified"] = bool(acq.get("screen_verified", not reused["is_stale"]))
                reused["stale_refresh_attempted"] = bool(acq.get("stale_refresh_attempted", False))
                reused["frame_changed_vs_previous"] = False
                reused["changed_region"] = {"changed": False}
                reused["reused_prepared_frame"] = True
                if reused["is_stale"]:
                    fb_stale = self._build_fallback_guidance(
                        failed_method="screen_capture",
                        window=focused_info,
                        screen_sharing_active=True,
                    )
                    reused["safe_alternatives"] = fb_stale["safe_alternatives"]
                    reused["fallback_hint"] = fb_stale["fallback_hint"]
                return reused

            # Detect blank/black/stale application views and perform ONE safe non-destructive repaint recovery
            from .visual_perception import analyze_frame_health
            view_health = analyze_frame_health(
                raw_img,
                window_bounds=focused_info.get("bounds") if isinstance(focused_info, dict) else None,
                logical_size=log_size,
                monitor_pos=mon_pos,
            )
            recovery_attempted = False
            recovery_succeeded = False
            recovery_method = ""
            resume_original_task = False
            suggested_recovery = ""
            if auto_recover and not view_health.get("healthy", True) and focused_info and not (cancel_event and cancel_event.is_set()):
                f_app = str(focused_info.get("app_id") or focused_info.get("wm_class") or "").strip()
                has_real_window = bool(focused_info.get("window_id") is not None or focused_info.get("pid"))
                if f_app and has_real_window and "jarvis" not in f_app.casefold():
                    recovery_attempted = True
                    recovery_method = "kwin_repaint"
                    nudged = False
                    try:
                        from .kwin_window import change_window
                        r1 = change_window("restore", focused_info, {}, cancel_event=cancel_event)
                        r2 = change_window("focus", focused_info, {}, cancel_event=cancel_event)
                        nudged = bool(r1.get("ok") or r2.get("ok"))
                    except Exception:
                        nudged = False
                    if nudged and self._sleep_cancelable(0.35, cancel_event):
                        acq2 = self._acquire_authorized_raw_frame(
                            fresh=True,
                            wait_after_seq=acq["frame_seq"] if acq["frame_seq"] > 0 else None,
                            cancel_event=cancel_event,
                        )
                        if acq2.get("ok"):
                            raw_img = acq2["raw_bytes"]
                            acq = acq2
                            focused_info = acq["focused_info"]
                            view_health = analyze_frame_health(
                                raw_img,
                                window_bounds=focused_info.get("bounds") if isinstance(focused_info, dict) else None,
                                logical_size=log_size,
                                monitor_pos=mon_pos,
                            )
                            recovery_succeeded = bool(view_health.get("healthy", False))
                            if recovery_succeeded:
                                resume_original_task = True
                    # Step 2: If KWin repaint did not fix a black/blank window and cooperative restart is authorized,
                    # safely restart the app (preserving unsaved-work/protected-app guards, max once per 90s per app),
                    # re-verify healthy render, record recovery context, and signal immediate resumption of original task!
                    if (
                        not recovery_succeeded
                        and self._desktop_control is not None
                        and callable(self._input_allowed)
                        and self._input_allowed()
                    ):
                        now_m = time.monotonic()
                        app_key = f_app.casefold()
                        last_rst = self._recovery_restart_cooldown.get(app_key, 0.0)
                        if (now_m - last_rst) >= 90.0:
                            self._recovery_restart_cooldown[app_key] = now_m
                            recovery_method = "cooperative_restart"
                            try:
                                rst = self._desktop_control.restart_app(
                                    f_app, cancel_event=cancel_event, verify_screen=False
                                )
                            except Exception:
                                rst = {"ok": False, "verified": False}
                            if rst.get("ok") and rst.get("verified") and self._sleep_cancelable(0.6, cancel_event):
                                acq3 = self._acquire_authorized_raw_frame(
                                    fresh=True,
                                    wait_after_seq=acq["frame_seq"] if acq["frame_seq"] > 0 else None,
                                    cancel_event=cancel_event,
                                )
                                if acq3.get("ok"):
                                    raw_img = acq3["raw_bytes"]
                                    acq = acq3
                                    focused_info = acq["focused_info"]
                                    view_health = analyze_frame_health(
                                        raw_img,
                                        window_bounds=focused_info.get("bounds") if isinstance(focused_info, dict) else None,
                                        logical_size=log_size,
                                        monitor_pos=mon_pos,
                                    )
                                    recovery_succeeded = bool(view_health.get("healthy", False))
                                    resume_original_task = recovery_succeeded
                    # Persist sanitized recovery outcome to TaskContextStore for follow-up continuity
                    if self._task_context_store is not None and callable(self._conversation_id_getter):
                        try:
                            cid = str(self._conversation_id_getter() or "").strip()
                            if cid:
                                doc = self._task_context_store.get_context(cid) or {}
                                objs = doc.get("objectives") or []
                                orig_task = str(objs[-1] or "") if objs else ""
                                self._task_context_store.record_recovery_event(
                                    cid,
                                    app_id=f_app,
                                    issue=str(view_health.get("issue") or "blank_view"),
                                    method=recovery_method,
                                    recovered=recovery_succeeded,
                                    original_task=orig_task,
                                    summary_tr=(
                                        f"{f_app} siyah/boş görünümü '{recovery_method}' ile kurtarıldı ve sağlıklı doğrulandı; özgün göreve devam edildi."
                                        if recovery_succeeded
                                        else f"{f_app} siyah/boş görünümü için '{recovery_method}' denendi ancak sağlıklı kare doğrulanamadı."
                                    ),
                                )
                        except Exception:
                            pass
                    if recovery_succeeded:
                        suggested_recovery = (
                            f"Odaktaki '{f_app}' penceresi siyah/boş tespit edildi; '{recovery_method}' kurtarması "
                            f"uygulandı ve sağlıklı yeni görüntü doğrulandı. Doğrudan kullanıcının özgün görevine devam et."
                        )
                    else:
                        suggested_recovery = (
                            f"Odaktaki '{f_app}' penceresi siyah/boş ({view_health.get('issue')}, "
                            f"dark_ratio={view_health.get('dark_ratio')}); '{recovery_method}' denendi ancak "
                            f"görüntü düzelmedi. Siyah ekrana tıklamaya devam etmek yerine durumu açıkça bildir veya "
                            f"uygun güvenlik sınırı içinde yeniden aç."
                        )

            given = self._for_model(raw_img, log_size, mon_pos, cancel_event=cancel_event)
            prepared = prepare_vision_image(given, detail=detail)
            data_url = prepared["data_url"]
            img_w = int(prepared.get("width", 0) or 0)
            img_h = int(prepared.get("height", 0) or 0)
            orig_w = int(prepared.get("original_width", img_w) or img_w)
            orig_h = int(prepared.get("original_height", img_h) or img_h)
            self._last_capture_size = (img_w, img_h) if img_w > 0 and img_h > 0 else None
            self._last_capture_mono = time.monotonic()

            # Retain single latest raw full-res frame in RAM for instant native-resolution region inspection
            self.cache_raw_frame(
                raw_img,
                seq=acq["frame_seq"],
                ts_mono=acq["frame_ts"],
                generation=acq["generation"],
                logical_size=log_size,
                monitor_pos=mon_pos,
                overview_size=(img_w, img_h),
                focused_window=focused_info,
            )

            # A small window can change without moving enough pixels in the full monitor thumbnail.
            from .observation import compute_window_fingerprint
            region = None
            bounds = focused_info.get("bounds") or {}
            if log_size and all(isinstance(bounds.get(key), (int, float)) for key in ("x", "y", "width", "height")):
                sx, sy = img_w / log_size[0], img_h / log_size[1]
                left, top = bounds["x"] - mon_pos[0], bounds["y"] - mon_pos[1]
                x0, y0 = max(0, round(left * sx)), max(0, round(top * sy))
                x1 = min(img_w, round((left + bounds["width"]) * sx))
                y1 = min(img_h, round((top + bounds["height"]) * sy))
                if x1 - x0 >= 48 and y1 - y0 >= 48:
                    region = (x0, y0, x1 - x0, y1 - y0)
            scope = compute_window_fingerprint(focused_info) if region else ""
            sig = frame_signature(prepared, region)
            prev_sig = self._last_capture_sig if self._last_capture_scope == scope else None
            frame_changed = frames_different(prev_sig, sig) if prev_sig is not None else True
            mean_delta = (
                round(sum(abs(a - b) for a, b in zip(prev_sig, sig)) / max(1, len(sig)), 2)
                if prev_sig is not None and len(prev_sig) == len(sig)
                else None
            )
            self._last_capture_sig = sig
            self._last_capture_scope = scope

            # Changed-region bounding box detection against previous raw frame (same generation).
            # changed_only=False ve yüksek GPU/oyun yükünde 2 tam ekran kareyi ek Pillow diff'ten geçirerek CPU/RAM yakma.
            changed_region: dict[str, Any] = {"changed": bool(frame_changed)}
            prev_raw_bytes = (
                prev_raw_entry.get("raw_bytes")
                if isinstance(prev_raw_entry, dict)
                and prev_raw_entry.get("generation") == acq["generation"]
                and isinstance(prev_raw_entry.get("raw_bytes"), (bytes, bytearray))
                else None
            )
            high_gpu_load = bool(getattr(getattr(self.portal_session, "_live_stream", None), "_adaptive_ondemand", False))
            if not high_gpu_load and not changed_only and prev_raw_bytes and frame_changed:
                try:
                    from ..actions.portal import _detect_high_gpu_or_gaming_load
                    high_gpu_load = _detect_high_gpu_or_gaming_load()
                except Exception:
                    high_gpu_load = False
            if prev_raw_bytes and frame_changed and (changed_only or not high_gpu_load):
                try:
                    from .visual_perception import detect_changed_bbox
                    bb = detect_changed_bbox(bytes(prev_raw_bytes), raw_img, pad_px=24)
                    if isinstance(bb, dict) and bb.get("changed"):
                        area_ratio = round(
                            (int(bb["width"]) * int(bb["height"])) / float(max(1, orig_w * orig_h)),
                            3,
                        )
                        changed_region = {**bb, "area_ratio": area_ratio}
                except Exception:
                    pass

            # Optional changed-region crop mode: when caller requests changed_only=True and <30% changed,
            # send ONLY the crisp localized crop instead of a full-screen frame to save vision tokens.
            crop_delivered = False
            if (
                changed_only
                and changed_region.get("changed")
                and float(changed_region.get("area_ratio", 1.0)) <= 0.30
                and int(changed_region.get("width", 0)) >= 32
                and int(changed_region.get("height", 0)) >= 32
            ):
                try:
                    from .visual_perception import inspect_region_from_frame
                    cropped = inspect_region_from_frame(
                        given,
                        region={
                            "x": float(changed_region["x"]),
                            "y": float(changed_region["y"]),
                            "width": float(changed_region["width"]),
                            "height": float(changed_region["height"]),
                        },
                        coordinate_space="original",
                        logical_size=log_size,
                        monitor_position=mon_pos,
                        zoom=1.25,
                        enhance="none",
                    )
                    if isinstance(cropped, dict) and (cropped.get("image_data_url") or cropped.get("data_url")):
                        data_url = str(cropped.get("image_data_url") or cropped.get("data_url"))
                        img_w = int(cropped.get("width") or img_w)
                        img_h = int(cropped.get("height") or img_h)
                        crop_delivered = True
                except Exception:
                    pass

            scale_x = round(log_size[0] / img_w, 4) if (log_size and img_w > 0) else round(orig_w / max(1, img_w), 4)
            scale_y = round(log_size[1] / img_h, 4) if (log_size and img_h > 0) else round(orig_h / max(1, img_h), 4)

            ocr_text = ""
            ocr_backend = "none"
            ocr_ms = 0
            ocr_cache_hit = False
            if run_ocr:
                portal_gen = int(acq.get("generation") or 0)
                full_region = (0, 0, orig_w, orig_h)
                ocr_key = (portal_gen, int(acq.get("frame_seq") or 0))
                reg_hit = self._lookup_region_ocr(portal_gen, full_region, raw_img)
                if reg_hit is not None:
                    ocr_text = str(reg_hit.get("text") or "")[:3000]
                    ocr_backend = str(reg_hit.get("backend") or "ocr_cache")
                    ocr_ms = 0
                    ocr_cache_hit = True
                elif ocr_key[1] > 0 and cached_ocr is not None and cached_ocr.get("_ocr_key") == ocr_key:
                    ocr_text = str(cached_ocr.get("text") or "")
                    ocr_backend = str(cached_ocr.get("backend") or "ocr_cache")
                    ocr_ms = 0
                    ocr_cache_hit = True
                else:
                    from .ocr import extract_text_from_png
                    ores = extract_text_from_png(given)
                    if ores.get("ok"):
                        ocr_text = str(ores.get("text") or "")[:3000]
                        ocr_backend = str(ores.get("backend") or "ocr")
                        ocr_ms = int(ores.get("duration_ms") or 0)
                        self._store_region_ocr(
                            portal_gen,
                            full_region,
                            raw_img,
                            text=ocr_text,
                            backend=ocr_backend,
                        )
                        if ocr_key[1] > 0:
                            with self._lock:
                                self._last_ocr_cache = {"_ocr_key": ocr_key, "text": ocr_text, "backend": ocr_backend}
            is_stale_frame = bool(acq.get("is_stale", False))
            screen_verified_flag = bool(acq.get("screen_verified", not is_stale_frame))
            stale_fb = (
                self._build_fallback_guidance(
                    failed_method="screen_capture",
                    window=focused_info,
                    screen_sharing_active=True,
                )
                if is_stale_frame
                else {}
            )
            payload = {
                "ok": True,
                "verified": screen_verified_flag,
                "screen_verified": screen_verified_flag,
                "captured_at": acq.get("captured_at"),
                "frame_age_s": acq.get("frame_age_s"),
                "is_stale": is_stale_frame,
                "stale_refresh_attempted": bool(acq.get("stale_refresh_attempted", False)),
                "source": "authorized_screencast_portal",
                "stream_mode": acq["stream_mode"],
                "frame_seq": acq["frame_seq"],
                "frame_age_ms": acq["frame_age_ms"],
                "frame_settled": acq["settled"],
                "fresh_image": bool(acq.get("fresh")) and not is_stale_frame,
                "frame_signature": hashlib.blake2s(data_url.encode("ascii"), digest_size=12).hexdigest(),
                "image_data_url": data_url,
                "image_format": prepared.get("format", "png"),
                "image_bytes": int(prepared.get("bytes") or 0),
                "prep_ms": float(prepared.get("prep_ms") or 0.0),
                "width": img_w,
                "height": img_h,
                "original_size": [orig_w, orig_h],
                "screen_logical_size": list(log_size) if log_size else [orig_w, orig_h],
                "monitor_position": list(mon_pos),
                "image_to_logical_scale": {"x": scale_x, "y": scale_y},
                "focused_window": {
                    "app_id": focused_info.get("app_id") or focused_info.get("wm_class") or "",
                    "title": str(focused_info.get("title") or "")[:120],
                    "bounds": focused_info.get("bounds") or {},
                } if focused_info else {},
                "frame_changed_vs_previous": frame_changed,
                "changed_region": changed_region,
                "changed_only_crop_delivered": crop_delivered,
                "mean_pixel_delta": mean_delta,
                "view_health": view_health,
                "blank_view_detected": not bool(view_health.get("healthy", True)),
                "recovery_attempted": recovery_attempted,
                "recovery_method": recovery_method,
                "recovery_succeeded": recovery_succeeded,
                "resume_original_task": resume_original_task,
                "suggested_recovery": suggested_recovery,
                "ocr_backend": ocr_backend,
                "ocr_duration_ms": ocr_ms,
                "ocr_cache_hit": ocr_cache_hit,
                "ocr_text": ocr_text,
                "ocr_is_text_only_not_full_visual_understanding": bool(run_ocr),
                "adaptive_zoom_available": True,
                **stale_fb,
                "summary": (
                    f"Yetkili KDE ekran paylaşımından {'BAYAT' if is_stale_frame else 'güncel'} kare alındı ({img_w}×{img_h}, ham {orig_w}×{orig_h}, {prepared.get('format','png')}, {int(prepared.get('bytes',0))//1024} KB"
                    + (f", kare yaşı {acq.get('frame_age_s')} sn" if acq.get("frame_age_s") is not None else "")
                    + (f", mantıksal ekran {log_size[0]}×{log_size[1]}, ölçek {scale_x}×{scale_y}" if log_size else "")
                    + (f", önceki kareye göre değişim={'EVET' if frame_changed else 'HAYIR'} (delta={mean_delta})" if mean_delta is not None else "")
                    + (f", odaktaki pencere: {focused_info.get('app_id') or focused_info.get('wm_class')} bounds={focused_info.get('bounds')}" if focused_info else "")
                    + ")."
                    + (
                        f" UYARI (Bayat Kare): Kare {acq.get('frame_age_s')} sn eski; güncel ekran doğrulanamadı (screen_verified=False). "
                        + str(stale_fb.get("fallback_hint") or "")
                        if is_stale_frame
                        else " Küçük sayı, rozet veya metin belirsizse desktop.inspect_region ile ilgili bölgeyi özgün çözünürlükte büyütüp OCR ile doğrulayabilirsin."
                    )
                    + (f"\nUYARI (Siyah/Boş Görünüm): {suggested_recovery}" if suggested_recovery else "")
                    + _portal_window_note(focused_info)
                    + (f"\nOCR metin çıkarımı ({ocr_backend}, {ocr_ms} ms):\n{ocr_text[:1000]}" if ocr_text else "")
                ),
            }
            if not changed_only and not run_ocr and cache_key[1] > 0:
                with self._lock:
                    self._last_prepared_capture = {"_cache_key": cache_key, "payload": dict(payload)}
            if not changed_only and screen_verified_flag and not is_stale_frame:
                win_fp_snap = compute_window_fingerprint(focused_info) if focused_info else ""
                self._record_awareness_snapshot(
                    generation=int(acq.get("generation") or 0),
                    captured_mono=float(acq.get("frame_ts") or time.monotonic()),
                    window_fp=win_fp_snap,
                    detail=str(detail or "balanced"),
                    has_ocr=bool(run_ocr),
                    payload=payload,
                )
            return payload
        except Exception as exc:
            sharing_active = bool(getattr(self.portal_session, "active", False))
            recovery_detail = str(getattr(self.portal_session, "last_recovery_detail", "") or "")
            fw_now = self.focused_window(cancel_event=cancel_event, fresh=False)
            win_now = fw_now.get("window") if isinstance(fw_now, dict) and fw_now.get("ok") else {}
            fb = self._build_fallback_guidance(
                failed_method="screen_capture",
                window=win_now,
                screen_sharing_active=sharing_active,
            )
            return {
                "ok": False,
                "verified": False,
                "screen_verified": False,
                "is_stale": False,
                "captured_at": None,
                "frame_age_s": None,
                "screen_sharing_active": sharing_active,
                "recovery_detail": recovery_detail,
                "do_not_retry_same_method": True,
                "error": str(exc)[:240],
                **fb,
                "summary": (
                    f"Yetkili ekran karesi alınamadı: {exc} "
                    + fb["fallback_hint"]
                ),
            }

    def inspect_screen_region(
        self,
        *,
        x: float | None = None,
        y: float | None = None,
        width: float | None = None,
        height: float | None = None,
        coordinate_space: str = "logical",
        preset: str = "",
        zoom: float = 2.5,
        enhance: str = "auto",
        fresh: bool = False,
        wait_ms: int = 0,
        run_ocr: bool = True,
        cross_check_ocr: bool = False,
        include_atspi: bool = False,
        progress_tr: str = "",
        cancel_event=None,
    ) -> dict[str, Any]:
        """Adaptively crop and magnify a specific screen region at ORIGINAL FULL RESOLUTION with local OCR/AT-SPI cross-verification."""
        t_start = time.monotonic()
        if ((self._screen_allowed is not None and not self._screen_allowed())
                or self.portal_session is None or not getattr(self.portal_session, "active", False)):
            self.clear_raw_frame_cache()
            return {
                "ok": False,
                "verified": False,
                "authorization_required": True,
                "error": "Etkin kullanıcı onaylı KDE ekran paylaşımı oturumu yok; bölge incelenemedi.",
                "summary": "Bölge incelemesi yapılamadı: Önce Yaver arayüzünden KDE ekran paylaşımını başlatmalısın.",
            }

        try:
            from .visual_perception import inspect_region_from_frame, verify_crop_with_ocr

            portal = self.portal_session
            portal_gen = int(getattr(portal, "generation", 0) or 0)
            now = time.monotonic()
            cached = None
            with self._lock:
                c = self._last_raw_frame
                if (
                    not fresh
                    and wait_ms <= 0
                    and c is not None
                    and c.get("generation") == portal_gen
                    and (now - float(c.get("ts_mono", 0.0))) <= 1.5
                    and float(c.get("ts_mono", 0.0)) >= self._last_mutation_mono
                ):
                    cached = dict(c)

            if cached is not None:
                # Still re-verify focused window is not sensitive before exposing any region!
                from .observation import compute_window_fingerprint
                from ..safety_constitution import is_sensitive_or_financial_window
                fw = self.focused_window(cancel_event=cancel_event, fresh=True)
                if fw.get("ok") and isinstance(fw.get("window"), dict):
                    w = fw["window"]
                    is_sens, sens_cat = is_sensitive_or_financial_window(
                        str(w.get("title") or ""), f"{w.get('app_id') or ''} {w.get('wm_class') or ''}"
                    )
                    if is_sens:
                        self.clear_raw_frame_cache()
                        return {
                            "ok": False,
                            "verified": True,
                            "blocked_by_policy": True,
                            "error": f"Kalıcı Güvenlik Anayasası ({sens_cat}): Hassas pencerede bölge incelemesi engellendi.",
                            "summary": "Hassas parola/kimlik doğrulama/ödeme penceresi açıkken bölge incelemesi yapılmadı.",
                        }
                    if compute_window_fingerprint(w) != compute_window_fingerprint(cached.get("focused_window") or {}):
                        cached = None
                else:
                    cached = None

            if cached is not None:
                raw_bytes = cached["raw_bytes"]
                log_size = cached.get("logical_size")
                mon_pos = cached.get("monitor_pos") or (0, 0)
                overview_size = cached.get("overview_size") or self._last_capture_size
                focused_info = cached.get("focused_window") or {}
                frame_source = "cached_native_frame"
                frame_age_ms = round(max(0.0, (time.monotonic() - float(cached.get("ts_mono", now))) * 1000.0), 1)
                frame_seq = int(cached.get("seq") or 0)
                frame_fresh = False
            else:
                acq = self._acquire_authorized_raw_frame(
                    fresh=True,
                    wait_ms=wait_ms,
                    cancel_event=cancel_event,
                )
                if not acq.get("ok"):
                    return acq
                raw_bytes = acq["raw_bytes"]
                log_size = acq["logical_size"]
                mon_pos = acq["monitor_pos"]
                overview_size = self._last_capture_size
                focused_info = acq["focused_info"]
                frame_source = acq["stream_mode"]
                frame_age_ms = acq["frame_age_ms"]
                frame_seq = acq["frame_seq"]
                frame_fresh = bool(acq.get("fresh"))
                self.cache_raw_frame(
                    raw_bytes,
                    seq=frame_seq,
                    ts_mono=acq["frame_ts"],
                    generation=acq["generation"],
                    logical_size=log_size,
                    monitor_pos=mon_pos,
                    overview_size=overview_size,
                    focused_window=focused_info,
                )

            region_arg = None
            if all(v is not None for v in (x, y, width, height)):
                region_arg = {"x": float(x), "y": float(y), "width": float(width), "height": float(height)}

            win_bounds = focused_info.get("bounds") if isinstance(focused_info, dict) else None
            inspected = inspect_region_from_frame(
                self._for_model(raw_bytes, log_size, mon_pos, cancel_event=cancel_event),
                region=region_arg,
                coordinate_space=coordinate_space,
                logical_size=log_size,
                overview_size=overview_size,
                monitor_position=mon_pos,
                window_bounds=win_bounds,
                preset=preset,
                zoom=zoom,
                enhance=enhance,
            )
            ocr_png = inspected.pop("_ocr_png", b"")
            ocr_alt_png = inspected.pop("_ocr_alt_png", b"")
            transform = inspected.get("crop_to_logical_transform") or {}
            with self._lock:
                self._last_crop_transform = dict(transform)

            ocr_info: dict[str, Any] = {
                "ok": False,
                "backend": "none",
                "backends_used": [],
                "agreement": "skipped",
                "average_confidence": 0.0,
                "items": [],
                "text": "",
                "raw_preview": "",
                "duration_ms": 0,
            }
            if run_ocr and ocr_png and not (cancel_event and cancel_event.is_set()):
                ocr_info = verify_crop_with_ocr(
                    ocr_png,
                    alt_png=ocr_alt_png or None,
                    transform=transform,
                    cross_check=bool(cross_check_ocr),
                )

            atspi_excerpt = ""
            if include_atspi and isinstance(focused_info, dict) and not (cancel_event and cancel_event.is_set()):
                pid = focused_info.get("pid")
                app_nm = str(focused_info.get("app_id") or focused_info.get("wm_class") or "")
                try:
                    st = self.get_app_state(app_name=app_nm, pid=int(pid) if pid else None, include_screenshot=False, cancel_event=cancel_event)
                    if st.get("ok"):
                        atspi_excerpt = str(st.get("summary") or "")[:1200]
                except Exception:
                    pass

            total_ms = round((time.monotonic() - t_start) * 1000.0, 1)
            lr = inspected["crop_region_logical"]
            summary_bits = [
                f"Ekran bölgesi özgün çözünürlükte incelendi (mantıksal {lr['x']},{lr['y']} {lr['width']}×{lr['height']} → "
                f"{inspected['width']}×{inspected['height']}, büyütme {inspected['magnification']}×, iyileştirme={inspected['enhancement_applied']}, "
                f"{inspected['bytes']//1024} KB, hazırlama={inspected['prep_ms']} ms)."
            ]
            if run_ocr:
                if ocr_info.get("raw_preview"):
                    summary_bits.append(
                        f"Yerel OCR ({', '.join(ocr_info.get('backends_used') or [ocr_info.get('backend', 'ocr')])}, "
                        f"uyum={ocr_info.get('agreement')}, güven={ocr_info.get('average_confidence')}, {ocr_info.get('duration_ms')} ms): "
                        f"{ocr_info['raw_preview'][:420]}"
                    )
                else:
                    summary_bits.append(f"Yerel OCR ({ocr_info.get('duration_ms')} ms) metin algılamadı; görsel kırpımı doğrudan incele.")
            if atspi_excerpt:
                summary_bits.append(f"AT-SPI özeti: {atspi_excerpt[:400]}")

            return {
                "ok": True,
                "verified": True,
                "source": frame_source,
                "frame_seq": frame_seq,
                "frame_age_ms": frame_age_ms,
                "fresh_image": frame_fresh,
                "image_data_url": inspected["data_url"],
                "crop_image_digest": hashlib.sha256(inspected["data_url"].encode("ascii")).hexdigest(),
                "image_format": inspected["format"],
                "image_bytes": inspected["bytes"],
                "width": inspected["width"],
                "height": inspected["height"],
                "original_frame_size": inspected["original_frame_size"],
                "crop_region_original_px": inspected["crop_region_original_px"],
                "crop_region_logical": inspected["crop_region_logical"],
                "magnification": inspected["magnification"],
                "enhancement_applied": inspected["enhancement_applied"],
                "crop_to_logical_transform": transform,
                "prep_ms": inspected["prep_ms"],
                "ocr_backend": ocr_info.get("backend", "none"),
                "ocr_backends_used": ocr_info.get("backends_used", []),
                "ocr_agreement": ocr_info.get("agreement", "skipped"),
                "ocr_average_confidence": ocr_info.get("average_confidence", 0.0),
                "ocr_duration_ms": ocr_info.get("duration_ms", 0),
                "ocr_items": ocr_info.get("items", [])[:25],
                "ocr_text": ocr_info.get("text", ""),
                "atspi_text": atspi_excerpt,
                "total_ms": total_ms,
                "summary": "\n".join(summary_bits),
            }
        except Exception as exc:
            return {
                "ok": False,
                "verified": False,
                "error": str(exc)[:240],
                "summary": f"Ekran bölgesi incelenemedi: {exc}",
            }

    def ocr_workspace_image(self, path: str, *, file_service=None) -> dict[str, Any]:
        if file_service is None:
            return {"ok": False, "verified": False, "error": "Dosya servisi bağlı değil."}
        target = file_service.resolve_safe_path(path, must_exist=True, allow_dir=False)
        raw = target.read_bytes()
        from .ocr import extract_text_from_png
        ores = extract_text_from_png(raw)
        if not ores.get("ok"):
            return {"ok": False, "verified": False, "error": ores.get("error", "OCR başarısız.")}
        txt = str(ores.get("text") or "")
        return {
            "ok": True,
            "verified": True,
            "backend": ores.get("backend", "rapidocr"),
            "duration_ms": ores.get("duration_ms", 0),
            "text": txt,
            "summary": f"OCR tamamlandı ({ores.get('backend')}, {ores.get('duration_ms', 0)} ms):\n{txt[:1500]}",
        }

    def set_window_state(self, *, action, app_id="", title="", pid=None, window_id=None, cancel_event=None, **dimensions):
        from ..safety_constitution import is_sensitive_or_financial_window
        from .kwin_window import change_window

        def matches(window):
            if not any((app_id, title, pid, window_id)):
                return bool(window.get("focused"))
            names = self._app_id_aliases(window.get("app_id")) | self._app_id_aliases(window.get("wm_class"))
            return (
                (not app_id or bool(names & self._app_id_aliases(app_id)))
                and (not title or title.casefold() == str(window.get("title", "")).casefold())
                and (pid is None or str(window.get("pid")) == str(pid))
                and (window_id is None or str(window.get("window_id")) == str(window_id))
            )

        windows = [w for w in self.list_windows(limit=40, cancel_event=cancel_event).get("windows", []) if matches(w)]
        if len(windows) != 1:
            return {"ok": False, "verified": False, "summary": "Tek bir pencere doğrulanamadı. Tam pencere başlığını belirt."}
        window = windows[0]
        identity = str(window.get("app_id") or window.get("wm_class") or "")
        if is_sensitive_or_financial_window(str(window.get("title") or ""), identity)[0]:
            return {"ok": False, "verified": False, "summary": "Korunan pencerenin durumu değiştirilemez."}
        result = change_window(action, window, dimensions, cancel_event=cancel_event)
        if action == "focus" and result.get("verified"):
            focused = self.focused_window(cancel_event=cancel_event, fresh=True).get("window") or {}
            target_id = window.get("window_id")
            same_window = (str(focused.get("window_id")) == str(target_id) if target_id is not None else
                           focused.get("pid") == window.get("pid") and focused.get("title") == window.get("title"))
            if not same_window:
                return {"ok": False, "verified": False, "summary": "Etkin pencere hedefle eşleşmedi."}
        if result.get("verified"):
            self._notify_desktop_mutation(action + "_window")
        return result

    def move_window(self, *, x: int, y: int, **target) -> dict[str, Any]:
        return self.set_window_state(action="move", x=x, y=y, **target)

    def resize_window(self, *, width: int, height: int, **target) -> dict[str, Any]:
        return self.set_window_state(action="resize", width=width, height=height, **target)

    def perform_semantic_action(
        self,
        *,
        action: str = "click",
        snapshot_id: str = "",
        element_index: int | None = None,
        app_id: str = "",
        name: str = "",
        role: str = "",
        cancel_event=None,
    ) -> dict[str, Any]:
        err = self._guard_input_target(app_id=app_id, check_focused=True, check_game=False, semantic=True, cancel_event=cancel_event)
        if err:
            return {"ok": False, "verified": False, "error": err, "summary": err}
        stale = self._stale_element(snapshot_id, element_index)
        if stale:
            return {"ok": False, "verified": False, "stale_target": True, "input_sent": False, "error": stale, "summary": stale}
        args: dict[str, Any] = {"action": str(action or "click")}
        if snapshot_id:
            args["snapshot_id"] = snapshot_id
        if element_index is not None:
            args["element_index"] = int(element_index)
        if app_id:
            args["app_id"] = app_id
        if name:
            args["name"] = name
        if role:
            args["role"] = role
        try:
            ok, data = self._call_mcp_json("perform_action", args, cancel_event=cancel_event)
            ok = ok and bool(data.get("ok", True))
            offered = "" if ok else re.search(r"available actions: ([^\"}\\]+)", json.dumps(data, ensure_ascii=False))
            if offered and args["action"].casefold() in _PRESS_ACTIONS:
                # Nothing was pressed: toolkits name the same thing differently (Qt says "Press", links say "Jump").
                own = next((a.strip() for a in offered[1].split(",") if a.strip().casefold() in _PRESS_ACTIONS), "")
                if own:
                    args = dict(args, action=own)
                    ok, data = self._call_mcp_json("perform_action", args, cancel_event=cancel_event)
                    ok = ok and bool(data.get("ok", True))
            if ok:
                self._notify_desktop_mutation(f"perform_semantic_action:{action}")
            out = {
                "ok": ok,
                "verified": ok and bool(data.get("verified", True)),
                "backend": "computer_use_linux_mcp",
                "data": data,
                "summary": f"Semantik eylem uygulandı ({action})." if ok else f"Semantik eylem başarısız: {data.get('error', '')}",
            }
            if not ok:
                out.update(self._build_fallback_guidance(failed_method="semantic_action", app_id=app_id))
            return out
        except Exception as exc:
            fb = self._build_fallback_guidance(failed_method="semantic_action", app_id=app_id)
            return {"ok": False, "verified": False, "error": str(exc)[:240], **fb, "summary": f"Semantik eylem başarısız: {exc}. {fb['fallback_hint']}"}

    def set_semantic_value(
        self,
        *,
        value: str,
        snapshot_id: str = "",
        element_index: int | None = None,
        app_id: str = "",
        name: str = "",
        role: str = "",
        cancel_event=None,
    ) -> dict[str, Any]:
        err = self._guard_input_target(app_id=app_id, text=value, check_focused=True, check_game=False, semantic=True, cancel_event=cancel_event)
        if err:
            return {"ok": False, "verified": False, "error": err, "summary": err}
        stale = self._stale_element(snapshot_id, element_index)
        if stale:
            return {"ok": False, "verified": False, "stale_target": True, "input_sent": False, "error": stale, "summary": stale}
        args: dict[str, Any] = {"value": str(value)}
        if snapshot_id:
            args["snapshot_id"] = snapshot_id
        if element_index is not None:
            args["element_index"] = int(element_index)
        if app_id:
            args["app_id"] = app_id
        if name:
            args["name"] = name
        if role:
            args["role"] = role
        try:
            with DesktopInputLease(), self._lock:
                identity = ""
                if ("\n" in value or "\u2029" in value) and snapshot_id and element_index is not None:
                    found, page = self._call_mcp_json("get_tree_page", {
                        "snapshot_id": snapshot_id, "within": element_index, "interactive_only": False,
                    }, cancel_event=cancel_event)
                    if found:
                        identity = next((n.get("object_ref") for n in page.get("nodes", [])
                                         if n.get("index") == element_index), "")
                if identity:
                    args.update(include_tree=True, max_tree_bytes=4096)
                ok, data = self._call_mcp_json("set_value", args, cancel_event=cancel_event)
                if identity and data.get("verified") is False and data.get("tree_scoped") and data.get("snapshot_id"):
                    query = editable_readback_query(value)
                    nodes = data.get("accessibility_tree", [])
                    selector = {"query": query} if query else {"within": element_index}
                    found, page = self._call_mcp_json("get_tree_page", {
                        "snapshot_id": data["snapshot_id"], **selector, "interactive_only": False,
                    }, cancel_event=cancel_event)
                    if found:
                        nodes = page.get("nodes", [])
                    if any(qt_editable_matches(node, identity, value) for node in nodes):
                        data.update(ok=True, verified=True, message="AT-SPI metni doğrulandı (Qt paragraf ayraçları eşdeğer).")
                ok = ok and bool(data.get("ok", True))
            ok = ok and bool(data.get("ok", True))
            if ok:
                self._notify_desktop_mutation("set_semantic_value")
            out = {
                "ok": ok,
                "verified": ok and bool(data.get("verified", True)),
                "backend": "computer_use_linux_mcp",
                "data": data,
                "summary": "Semantik metin alanı güncellendi." if ok else f"Semantik değer atanamadı: {data.get('message') or data.get('error', '')}",
            }
            if not ok:
                out.update(self._build_fallback_guidance(failed_method="semantic_action", app_id=app_id))
            return out
        except Exception as exc:
            fb = self._build_fallback_guidance(failed_method="semantic_action", app_id=app_id)
            return {"ok": False, "verified": False, "error": str(exc)[:240], **fb, "summary": f"Semantik değer atanamadı: {exc}. {fb['fallback_hint']}"}

    @contextmanager
    def _input_focus_scope(self, app_id, window_id, cancel_event):
        local = getattr(self, "_focus_scope", None)
        if local is None:
            yield
            return
        scope = None
        if self.input_engine == "v2":
            from .input_v2 import FocusScope
            scope = FocusScope(self, cancel_event, app_id, window_id)
        previous = getattr(local, "current", None), getattr(local, "window_id", None)
        local.current, local.window_id = scope, window_id
        try:
            yield
        finally:
            local.current, local.window_id = previous
            if scope:
                scope.close()

    def _let_owner_finish(self, cancel_event=None) -> dict[str, Any] | None:
        """None when the input may go; otherwise the answer that explains why it was not sent."""
        marker = getattr(self.portal_input, "presence_marker", None)
        if isinstance(marker, ControlPresence) and not marker.let_owner_finish(cancel_event):
            return {"ok": False, "verified": False, "input_sent": False, "error": NEW_MESSAGE_TR, "summary": NEW_MESSAGE_TR}
        return None

    def _run_portal_input(
        self, action, *, app_id: str, window_id: int | None = None, cancel_event=None, text: str = "", coordinates=False,
        expected_epoch=None, expected_fingerprint="", expected_title_contains: str = "", guard_tab_drift: bool = False,
        file_dialog: bool = False, precheck=None,
    ) -> dict[str, Any]:
        if (held := self._let_owner_finish(cancel_event)) is not None:
            return held
        try:
            with DesktopInputLease(), self._input_focus_scope(app_id, window_id, cancel_event):
                return self._dispatch_portal_input(
                    action, app_id=app_id, window_id=window_id, cancel_event=cancel_event, text=text, coordinates=coordinates,
                    expected_epoch=expected_epoch, expected_fingerprint=expected_fingerprint,
                    expected_title_contains=expected_title_contains, guard_tab_drift=guard_tab_drift,
                    file_dialog=file_dialog, precheck=precheck,
                )
        except OSError:
            return {"ok": False, "verified": False, "error": "Masaüstü girdisi başka bir istemciye ait veya güvenli kilit açılamadı."}

    def _dispatch_portal_input(
        self, action, *, app_id: str, window_id: int | None = None, cancel_event=None, text: str = "", coordinates=False,
        expected_epoch=None, expected_fingerprint="", expected_title_contains: str = "", guard_tab_drift: bool = False,
        file_dialog: bool = False, precheck=None,
    ) -> dict[str, Any]:
        """After Yaver approval, use the exact KDE session handle held by this process."""
        def failed(message):
            return {"ok": False, "verified": False, "error": message, "summary": message}

        portal = self.portal_input
        marker = getattr(portal, "presence_marker", None)
        if isinstance(marker, ControlPresence) and marker.taken_over:
            return {**failed(TAKEOVER_TR), "input_sent": False, "user_takeover": True}
        # Security-first: ALWAYS run focused-window / financial / auth guard before checking portal/app_id!
        blocked = self._guard_input_target(app_id=app_id, text=text, cancel_event=cancel_event)
        if blocked:
            return failed(blocked)
        if self._app_id_aliases(app_id) & {"yaver", "yaverlinux", "yaver-linux"}:
            return {
                **failed(_SELF_INPUT_REFUSAL),
                "input_sent": False,
                "alternative_tool": "desktop.navigate_yaver_showcase",
                "alternative_hint": (
                    "Yaver'in kendi arayüzünü tanıtım/gösterim için gezmek istiyorsan fiziksel tıklama yerine "
                    "salt-okunur `desktop.navigate_yaver_showcase(page=...)` aracını kullan."
                ),
            }
        if not app_id or portal is None:
            return failed("Fiziksel girdi için doğrulanabilir bir hedef uygulama belirt.")
        if self._input_allowed is not None and not self._input_allowed():
            return failed("Fiziksel girdi yalnızca Root modunda kullanılabilir.")
        if cancel_event and cancel_event.is_set():
            return failed("Fiziksel girdi iptal edildi.")
        if coordinates and not getattr(portal, "_shared_session", False):
            if getattr(self.portal_session, "control_revoked", False):
                return failed("Fiziksel kontrol kapatıldı; koordinat için yeni açık KDE izni gerekli.")
            shared = self.screen_share("start", cancel_event=cancel_event, automatic=False, require_control=True)
            if not shared.get("ok") or not getattr(portal, "_shared_session", False):
                return {
                    **failed(shared.get("summary") or "Koordinat için birleşik KDE ekran ve fiziksel kontrol izni gerekli."),
                    "requires_portal_consent": True,
                }
        # Reuse or automatically upgrade an observation-only ScreenCast session to unified RemoteDesktop control.
        if (not portal.active and self.portal_session is not None
                and not getattr(self.portal_session, "control_revoked", False)):
            try:
                shared = self.screen_share("start", cancel_event=cancel_event, automatic=False, require_control=True)
            except PolicyError as exc:
                return failed(str(exc))
            if not portal.active and not getattr(self.portal_session, "pending", False):
                return {**failed(shared.get("summary") or "Birleşik KDE izni alınamadı."), "do_not_retry": True}
        if not portal.active and getattr(self.portal_session, "pending", False):
            # One consent dialog at a time: never stack a separate RemoteDesktop prompt on top.
            return failed("KDE ekran paylaşımı ve denetim izni penceresi hâlâ açık; sahibinin onayı bekleniyor, "
                          "fiziksel girdi gönderilmedi.")
        if not portal.active:
            if getattr(self.portal_session, "control_revoked", False):
                return failed("Fiziksel kontrol durduruldu; etkinleştirmek için yeni açık kullanıcı izni gerekiyor.")
            if not self._input_start:
                return failed("Etkin KDE RemoteDesktop girdi izni yok.")
            if not self._input_prompt_lock.acquire(blocking=False):
                return failed("Önceki KDE RemoteDesktop izin isteği hâlâ sonuçlanmadı.")
            started = False
            try:
                if not portal.active and not portal.pending:
                    self._on_gui(self._input_start)
                    started = portal.pending
                deadline = time.monotonic() + 25
                while portal.pending and time.monotonic() < deadline:
                    if cancel_event and cancel_event.wait(0.1):
                        break
                    if cancel_event is None:
                        time.sleep(0.1)
                if cancel_event and cancel_event.is_set() and started:
                    self._on_gui(portal.stop)
                    return failed("Kullanıcı işlemi iptal etti; fiziksel girdi gönderilmedi.")
                if not portal.active:
                    if started and portal.pending:
                        self._on_gui(portal.stop)
                        return failed("KDE RemoteDesktop izni sonuçlanmadı; fiziksel girdi gönderilmedi.")
                    return failed(portal.status)
            finally:
                self._input_prompt_lock.release()
        if cancel_event and cancel_event.is_set():
            return failed("Fiziksel girdi iptal edildi.")
        # Best-effort auto-focus of target window when KWin backend has it open;
        # pointer/keyboard actions still enforce strict focused_target() inside action(portal).
        self._last_focus_error = ""
        if window_id is not None:
            focused_win = self._ensure_target_focused(app_id, window_id=window_id, cancel_event=cancel_event) or {"app_id": app_id}
        else:
            focused_win = self._ensure_target_focused(app_id, cancel_event=cancel_event) or {"app_id": app_id}
        # The final security guard already obtains a fresh focus snapshot.
        # Validate the exact target against that same observation before dispatch.
        focus_result = {}
        # V3: the process scan above ran moments ago under this same input lease.
        blocked = self._guard_input_target(app_id=app_id, text=text, cancel_event=cancel_event,
                                           focus_result=focus_result, check_game=not self.native_windows)
        if blocked:
            return failed(blocked)
        if self._last_focus_error:
            return {**failed(self._last_focus_error), "input_sent": False}
        if focus_result:
            verified_win = self._match_focused_target(focus_result, app_id, window_id)
        elif window_id is not None:
            verified_win = self.focused_target(app_id, fresh=True, window_id=window_id)
        else:
            verified_win = self.focused_target(app_id, fresh=True)
        if not verified_win:
            # Nothing was sent: these refusals change no state, so a later successful input replaces them.
            fw_now = self.focused_window(cancel_event=cancel_event, fresh=True)
            w_now = fw_now.get("window") if fw_now.get("ok") else None
            if isinstance(w_now, dict) and (w_now.get("pid") == os.getpid()
                                            or str(w_now.get("app_id") or "").casefold() == "yaver-linux"):
                return {
                    **failed(_SELF_INPUT_REFUSAL),
                    "input_sent": False,
                    "alternative_tool": "desktop.navigate_yaver_showcase",
                    "alternative_hint": (
                        "Odakta Yaver penceresi var; Yaver'in kendi sayfalarını tanıtmak için "
                        "`desktop.navigate_yaver_showcase(page=...)` kullan veya başka uygulamayı hedefle."
                    ),
                }
            fb_focus = self._build_fallback_guidance(failed_method="editor_input", app_id=app_id)
            return {
                **failed("Hedef uygulama şu anda odakta değil; yanlış pencereye girdi gönderilmedi."),
                "input_sent": False,
                **fb_focus,
            }
        self._last_target_app = app_id
        if isinstance(verified_win.get("window_id"), int):
            self._last_target_window_id = int(verified_win["window_id"])
        focused_win = verified_win
        cur_title = str(focused_win.get("title") or "").strip()
        if not file_dialog:
            # Typing a path here hands over a file without anyone having looked at which file it is.
            from .portal_dialogs import classify_portal_window
            if classify_portal_window(str(focused_win.get("app_id") or focused_win.get("wm_class") or ""), cur_title) == "file_dialog":
                return {
                    **failed("Açık dosya penceresine serbest yazı, tuş veya tıklama gönderilmez. Dosyayı `desktop.file_dialog_select` "
                             "ile seç (birden çok dosya için paths); vazgeçmek için Escape gönder."),
                    "input_sent": False,
                    "safe_alternatives": ["desktop.file_dialog_select"],
                }
        exp_sub = str(expected_title_contains or "").strip()
        if exp_sub and exp_sub.casefold() not in cur_title.casefold():
            fb_drift = self._build_fallback_guidance(failed_method="editor_input", app_id=app_id, window=focused_win)
            return {
                **failed(
                    f"Hedef sekme veya pencere başlığı uyuşmuyor (beklenen: '{exp_sub[:60]}', şu an odakta: '{cur_title[:80]}'); "
                    "yanlış sekmeye veya pencereye veri gönderilmedi."
                ),
                "input_sent": False,
                "focus_drift": True,
                "actual_title": cur_title[:120],
                **fb_drift,
            }
        if guard_tab_drift and self._is_multitab_browser(app_id) and isinstance(focused_win.get("window_id"), int):
            prev_title = self._last_observed_window_title.get(int(focused_win["window_id"]), "")
            if prev_title and cur_title and self._normalize_tab_title(prev_title) != self._normalize_tab_title(cur_title):
                fb_tab = self._build_fallback_guidance(failed_method="editor_input", app_id=app_id, window=focused_win)
                return {
                    **failed(
                        f"Hedef tarayıcı sekmesi değişti (beklenen: '{prev_title[:80]}', şu an odakta: '{cur_title[:80]}'); "
                        "yanlış sekmeye metin veya tuş gönderilmedi. Önce doğru sekmeye geçip tekrar gözlemle."
                    ),
                    "input_sent": False,
                    "tab_drift": True,
                    "expected_title": prev_title[:120],
                    "actual_title": cur_title[:120],
                    **fb_tab,
                }
        if coordinates:
            fresh, reason = self.validate_coordinates_fresh(
                expected_epoch=expected_epoch, expected_window_fingerprint=expected_fingerprint,
                cancel_event=cancel_event,
            )
            if not fresh:
                return {
                    **failed(reason), "stale_coordinates": True, "input_dispatched": False,
                    "safe_alternatives": ["desktop.get_app_state", "desktop.capture_screen"],
                }
        try:
            if not portal.active or (self._input_allowed is not None and not self._input_allowed()):
                return failed("KDE girdi izni sona erdi.")
            if precheck is not None and (why := precheck()):  # last: the right window and tab are proven by now
                if isinstance(why, dict):
                    return {**failed(why["error"]), "input_sent": False, **why}
                return {**failed(why), "input_sent": False, "blocked_by_policy": True,
                        "safe_alternatives": ["desktop.click", "desktop.capture_screen"]}
            if self.native_windows:
                self._mark_pre_input_frame()
            result = action(portal)
        except UserTakeover as exc:
            self._notify_desktop_mutation("portal_input")
            return {**failed(str(exc)), "user_takeover": True}
        except (PolicyError, OSError, RuntimeError) as exc:
            return failed(str(exc))
        if isinstance(result, dict):
            self._notify_desktop_mutation("portal_input")
            return result
        self._notify_desktop_mutation("portal_input")
        return {"ok": True, "verified": False, "backend": "kde_remotedesktop",
                "target_window": {
                    "app_id": focused_win.get("app_id") or focused_win.get("wm_class") or app_id,
                    "title": str(focused_win.get("title") or "")[:120],
                    "bounds": focused_win.get("bounds") or {},
                    "window_id": focused_win.get("window_id"),
                    "pid": focused_win.get("pid"),
                },
                "summary": "KDE girdiyi kabul etti. Uygulama sonucunu yeni durum gözlemiyle doğrula."}

    def portal_action(self, kind: str, payload: dict[str, Any], *, cancel_event=None):
        """Adapt the existing semantic interaction tool to the same approved portal session."""
        app_id = str(payload.get("target_app") or "")
        if kind == "shortcut":
            return self.portal_press_key(key=str(payload.get("combo") or ""), app_id=app_id, cancel_event=cancel_event)
        if kind == "type_text":
            return self.portal_type_text(text=str(payload.get("text") or ""), app_id=app_id, cancel_event=cancel_event)
        if kind in ("scroll", "pointer_scroll"):
            kind = "pointer_scroll"
        elif kind == "pointer_click":
            x, y = payload.get("x"), payload.get("y")
            if type(x) is not int or type(y) is not int:
                raise PolicyError("Tıklama için hedef pencere içindeki doğrulanabilir x ve y koordinatları gerekli.")
            return self.portal_click(x=x, y=y, button=str(payload.get("button") or "left"),
                                     app_id=app_id, cancel_event=cancel_event)
        elif kind != "pointer_move":
            raise PolicyError("Desteklenmeyen KDE girdi işlemi.")
        if kind == "pointer_scroll":
            steps = payload.get("steps", 1)
            axis = payload.get("axis", 0)
            if type(steps) is not int or not 1 <= abs(steps) <= 20 or axis not in (0, 1):
                raise PolicyError("Geçersiz kaydırma adımı veya ekseni.")
        return self._run_portal_input(
            lambda portal: portal.execute_action(kind, payload, cancel_event=cancel_event),
            app_id=app_id, cancel_event=cancel_event,
        )

    def _to_logical_xy(self, x: int, y: int, coordinate_space: str = "logical") -> tuple[int, int]:
        space = str(coordinate_space or "logical").strip().lower()
        if space == "global":
            position = getattr(self.portal_input, "_stream_position", None)
            if position is None:
                raise PolicyError("Küresel koordinat için izinli ekranın konumu gerekli.")
            return x - int(position[0]), y - int(position[1])
        if space == "crop":
            tf = self._last_crop_transform
            if isinstance(tf, dict) and "offset_x" in tf and "scale_x" in tf:
                position = getattr(self.portal_input, "_stream_position", None) or (0, 0)
                lx = float(tf["offset_x"]) + x * float(tf["scale_x"])
                ly = float(tf["offset_y"]) + y * float(tf["scale_y"])
                return round(lx - position[0]), round(ly - position[1])
            # Never fall back to raw numbers: crop pixels are not screen pixels.
            raise PolicyError("Kırpım koordinatı için önce desktop.inspect_region ile güncel bir bölge al.")
        if space == "image":
            log_size = getattr(self.portal_input, "_stream_size", None) if self.portal_input is not None else None
            cap_size = self._last_capture_size
            if log_size and cap_size and cap_size[0] > 0 and cap_size[1] > 0:
                return int(round(x * (log_size[0] / cap_size[0]))), int(round(y * (log_size[1] / cap_size[1])))
            raise PolicyError("Görüntü koordinatı için önce desktop.capture_screen ile güncel kare al.")
        return int(x), int(y)

    def _quick_screen_sig(self, *, cancel_event=None) -> tuple[bytes | None, dict[str, Any] | None]:
        """Capture a fast RAM-only screen frame + RGB signature for closed-loop post-action verification."""
        portal = self.portal_session
        if portal is None or not getattr(portal, "active", False) or getattr(portal, "locked", False):
            return None, None
        try:
            from ..actions.portal import prepare_vision_png
            from ..actions.screen_watch import signature as frame_signature
            live_stream = getattr(portal, "_live_stream", None)
            if callable(getattr(portal, "latest_frame", None)) and (live_stream is not None or not hasattr(portal, "frame_snapshot")):
                # The running stream already holds the screen. A second one-shot reader on the same node sometimes got no
                # frame and kept the interface waiting about 7 seconds (2026-12-20).
                epoch = portal.generation
                live = (portal.settled_frame(cancel=cancel_event) if callable(getattr(portal, "settled_frame", None)) else None) or portal.latest_frame(
                    max_age_s=3.5, wait_timeout_s=0.6, cancel=cancel_event)
                if live is None or not portal.active or portal.generation != epoch or portal.locked:
                    return None, None
                raw_png = live[2]
            else:
                raw_png, acquired = self._read_oneshot_frame_guarded(portal, cancel_event=cancel_event, timeout=1.0)
                if not acquired or raw_png is None:
                    return None, None
            prep = prepare_vision_png(raw_png)
            return frame_signature(prep), {**prep, "_raw": raw_png}
        except Exception:
            return None, None

    def _resolve_target_app(self, app_id: str = "") -> str:
        """Resolve an explicit, currently focused non-Yaver, or verified cached window app_id for portal input.

        Never redirects input blindly to Yaver itself, never bypasses a focused sensitive/auth/banking
        window, and never hijacks focus away from an actively focused normal window back to an older
        background cached app.
        """
        explicit = str(app_id or "").strip()
        if explicit:
            return explicit

        focused_cand = ""
        focused_wid: int | None = None
        focused_sensitive = False
        try:
            from ..safety_constitution import is_sensitive_or_financial_window
            fw = self.focused_window(fresh=True)
            if fw.get("ok") and isinstance(fw.get("window"), dict):
                win = fw["window"]
                cand = str(win.get("app_id") or win.get("wm_class") or "").strip()
                title = str(win.get("title") or "").strip()
                if cand and "yaver" not in cand.casefold() and "jarvis" not in cand.casefold() and win.get("pid") != os.getpid():
                    if is_sensitive_or_financial_window(title, cand)[0]:
                        focused_sensitive = True
                    else:
                        focused_cand = cand
                        wid_val = win.get("window_id")
                        focused_wid = int(wid_val) if isinstance(wid_val, int) else None
        except Exception:
            pass

        if focused_sensitive:
            return ""

        if focused_cand:
            self._last_target_app = focused_cand
            self._last_target_window_id = focused_wid
            return focused_cand

        cached = str(self._last_target_app or "").strip()
        if cached:
            # Yaver (or desktop) is focused; reuse cached app ONLY if it is still open.
            try:
                lw = self.list_windows(limit=40)
                if lw.get("ok") and isinstance(lw.get("windows"), list):
                    cached_aliases = self._app_id_aliases(cached)
                    still_open = any(
                        bool(cached_aliases & (
                            self._app_id_aliases(str(w.get("app_id") or ""))
                            | self._app_id_aliases(str(w.get("wm_class") or ""))
                        ))
                        for w in lw["windows"]
                        if isinstance(w, dict) and w.get("hidden") is not True
                    )
                    if still_open:
                        return cached
                    self._last_target_app = ""
                    self._last_target_window_id = None
                else:
                    return cached
            except Exception:
                return cached

        return ""

    def _change_stream(self):
        session = self.portal_session
        stream = getattr(session, "_live_stream", None) if session is not None else None
        return stream if stream is not None and getattr(stream, "change_size", None) else None

    def _mark_pre_input_frame(self) -> None:
        """Remember the change-channel frame shown right before an input as the wait baseline."""
        stream = self._change_stream()
        if stream is None:
            self._pre_input_change = None
            return
        try:
            latest = stream.latest_change(wait_timeout_s=0.0)
            if latest is None or time.monotonic() - latest[1] > 1.0:
                # A paused or just-woken stream: wait briefly for the current screen as baseline.
                woke = stream.latest_change(wait_after_seq=latest[0] if latest else None, wait_timeout_s=0.4)
                latest = woke or latest
        except Exception:
            latest = None
        self._pre_input_change = (time.monotonic(), getattr(self.portal_session, "generation", 0), latest)

    def _wait_change_fast(self, *, stream, region, logical_size, min_delta, settle_s, deadline,
                          still_authorized, cancel_event, quiet_s=0.04, settle_past_deadline=False):
        """Event-driven change wait on the damage-driven GRAY8 channel. Returns None to use the JPEG path.

        A whole-screen wait also accepts a small local change (menu, dialog, field): averaged over the full
        screen it stays below min_delta. quiet_s is how long the screen must stay still to count as settled.
        settle_past_deadline: the deadline limits only the detection; the settling then gets its own settle_s."""
        import numpy as np
        cw, ch = stream.change_size
        if region is not None:
            lw, lh = logical_size
            x0 = max(0, min(cw - 1, int(region[0] * cw / lw)))
            y0 = max(0, min(ch - 1, int(region[1] * ch / lh)))
            x1 = max(x0 + 1, min(cw, int(round((region[0] + region[2]) * cw / lw))))
            y1 = max(y0 + 1, min(ch, int(round((region[1] + region[3]) * ch / lh))))
        else:
            x0, y0, x1, y1 = 0, 0, cw, ch

        def view(raw):
            return np.frombuffer(raw, dtype=np.uint8).reshape(ch, cw)[y0:y1, x0:x1].astype(np.int16)

        def delta(a, b):
            diff = np.abs(a - b)
            mean = float(diff.mean())
            if region is None and mean < min_delta:
                h, w = (diff.shape[0] // 8) * 8, (diff.shape[1] // 8) * 8
                blocks = diff[:h, :w].reshape(h // 8, 8, w // 8, 8).mean(axis=(1, 3))
                if int((blocks >= 6.0).sum()) >= 4:  # a blinking caret touches at most 2 blocks
                    return float(min_delta)
            return mean

        generation = getattr(self.portal_session, "generation", 0)
        pre = getattr(self, "_pre_input_change", None)
        base = None
        if pre and pre[2] and pre[1] == generation and time.monotonic() - pre[0] <= 1.5:
            base = pre[2]
        if base is None:
            base = stream.latest_change(wait_timeout_s=0.25, cancel=cancel_event)
        if base is None:
            return None
        base_seq, _ts, base_raw = base
        ref = view(base_raw)
        seq = base_seq
        samples = 0
        changed = False
        best = 0.0
        latest = ref
        started = time.monotonic()
        detected_ms = settled_ms = None
        # The change may already be on screen: check the newest frame before waiting.
        nxt = stream.latest_change(wait_timeout_s=0.0)
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return {"cancelled": True}
            if not still_authorized():
                return {"unauthorized": True}
            if nxt is not None and nxt[0] > seq:
                seq = nxt[0]
                samples += 1
                latest = view(nxt[2])
                d = delta(ref, latest)
                if d >= min_delta:
                    changed, best = True, d
                    detected_ms = round((time.monotonic() - started) * 1000, 1)
                    settle_end = time.monotonic() + settle_s
                    if not settle_past_deadline:
                        settle_end = min(deadline, settle_end)
                    last_move = time.monotonic()
                    # Settled when nothing moves for quiet_s (default: ~2 frames, or two matching frames).
                    while time.monotonic() < min(settle_end, last_move + quiet_s):
                        nn = stream.latest_change(
                            wait_after_seq=seq, cancel=cancel_event,
                            wait_timeout_s=max(0.0, min(settle_end, last_move + quiet_s) - time.monotonic()))
                        if nn is None:
                            break
                        seq = nn[0]
                        samples += 1
                        cur = view(nn[2])
                        moving = delta(latest, cur)
                        latest = cur
                        if moving >= min_delta * 0.25:
                            last_move = time.monotonic()
                        elif quiet_s <= 0.04:
                            break
                    final = delta(ref, latest)
                    settled_ms = round((time.monotonic() - started) * 1000, 1)
                    if region is not None and final < min_delta:
                        changed, best = False, 0.0
                    else:
                        best = max(best, final)
                        break
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            nxt = stream.latest_change(wait_after_seq=seq, wait_timeout_s=min(0.05, rem), cancel=cancel_event)
        return {"changed": changed, "delta": round(best, 2), "samples": samples, "seq": seq,
                "detected_ms": detected_ms, "settled_ms": settled_ms}

    def show_user_step(self, *, message_tr: str, region: list[int] | None = None, target_name: str = "",
                       app_id: str = "", wait_s: float = 25.0, cancel_event=None) -> dict[str, Any]:
        """Frame a control on the real screen and tell the user what to do there. Sends no input.

        The wait ends as soon as the user acts. Its length is not the model's choice: it used to ask for 2 seconds."""
        from . import screen_guide
        text = " ".join(str(message_tr or "").split())[:240]
        target_name = visible_name(target_name)
        rows = self.list_windows(limit=40, cancel_event=cancel_event, internal=True).get("windows") or []
        window = next((w for w in rows if w.get("focused")), {})
        if app_id:
            names = self._app_id_aliases(app_id)
            window = next((w for w in rows if names & (
                self._app_id_aliases(w.get("app_id")) | self._app_id_aliases(w.get("wm_class")))), {})
            if not window:
                low_app = str(app_id).strip().casefold()
                window = next(
                    (w for w in rows if low_app and low_app in str(w.get("title") or "").casefold()
                     and w.get("pid") != os.getpid()),
                    {},
                )
        else:
            # The user has just written in the chat, so Yaver itself is often focused: the step is in the window behind it.
            def own(w):
                return w.get("pid") == os.getpid() or bool({"yaver", "yaverlinux", "yaver-linux"} & (
                    self._app_id_aliases(w.get("app_id")) | self._app_id_aliases(w.get("wm_class"))))
            if not window or own(window):
                window = max((w for w in rows if not own(w) and not w.get("minimized") and not w.get("hidden")),
                             key=lambda w: w.get("stacking", -1), default=window)
        failed = {"ok": False, "verified": False}
        from ..safety_constitution import is_sensitive_or_financial_window
        if window and is_sensitive_or_financial_window(
                str(window.get("title") or ""), str(window.get("app_id") or window.get("wm_class") or ""))[0]:
            return {**failed, "blocked_by_policy": True, "summary": "Hassas pencerenin üzerinde gösterim yapılmadı."}
        if window.get("window_id") and not window.get("focused"):
            self.activate_window(window_id=int(window["window_id"]), cancel_event=cancel_event)  # a covered target cannot be shown
        rect, checked = list(region or []), True
        if not rect and target_name and window:
            rect = self._find_control_rect(window, target_name, cancel_event)
            if not rect:  # many browsers and games expose no accessibility tree: read the shared screen instead
                seen = self._find_text_rects(window, target_name, cancel_event)
                if len(seen) > 1:
                    return {**failed, "error": "target_ambiguous", "candidates": seen[:5], "summary": (
                        f"“{target_name}” ekranda {len(seen)} yerde var: {self._describe_places(seen)}. Henüz bir şey gösterilmedi: "
                        "ekran görüntüsüne göre doğru olanı seç ve aracı şimdi o `region` ile yeniden çağır.")}
                rect = seen[0] if seen else []
        elif len(rect) == 4 and target_name and window:
            # A position read off a picture can be wrong: the text named in the step must really be there.
            seen = self._find_text_rects(window, target_name, cancel_event)
            checked = bool(seen)
            if seen and not any(rect[0] - 6 <= x + w / 2 <= rect[0] + rect[2] + 6 and rect[1] - 6 <= y + h / 2 <= rect[1] + rect[3] + 6
                                for x, y, w, h in seen):
                if len(seen) > 1:
                    return {**failed, "error": "target_mismatch", "candidates": seen[:5], "summary": (
                        f"Verilen yerde “{target_name}” yazmıyor. Yazının göründüğü yerler: {self._describe_places(seen)}. Doğru olanı seç ve aracı şimdi yeniden çağır.")}
                x, y, w, h = seen[0]
                rect = [max(0, x - 8), max(0, y - 6), w + 16, h + 12]
        if len(rect) != 4 or rect[2] < 4 or rect[3] < 4:
            return {**failed, "error": "target_not_found", "summary": (
                "Gösterilecek denetim adıyla bulunamadı. Ekrandan konumunu okuyup `region` olarak "
                "[x, y, genişlik, yükseklik] ver (desktop.click ile aynı koordinatlar).")}
        bounds = window.get("bounds") or {}
        if app_id and bounds and not (
                bounds["x"] <= rect[0] + rect[2] / 2 <= bounds["x"] + bounds["width"]
                and bounds["y"] <= rect[1] + rect[3] / 2 <= bounds["y"] + bounds["height"]):
            return {**failed, "error": "target_outside_window", "summary": "Gösterilecek alan bu pencerenin dışında kalıyor."}
        if callable(self.on_guide):
            self.on_guide(text)
        try:
            out = screen_guide.show_step(rect, text, wait_s=max(2.0, min(screen_guide.MAX_WAIT_S, float(wait_s))),
                                         cancel_event=cancel_event)
        except Exception as exc:
            return {**failed, "error": str(exc)[:200], "summary": "Adım ekranda gösterilemedi; yazıyla anlat."}
        done = {"acted_on_target": "Kullanıcı bir tuşa bastı veya tıkladı, doğru olup olmadığı bilinmiyor; ekranı şimdi oku: beklenen sonuç oluştuysa sıradakini göster ya da bittiğini söyle; oluşmadıysa ne olduğunu söyleyip düzeltmesini göster.",
                "acted_elsewhere": "Kullanıcı gösterilen yerin dışında bir tuşa bastı veya tıkladı; ekranı şimdi oku: beklenen sonuç oluştuysa sıradakini göster ya da bittiğini söyle; oluşmadıysa ne olduğunu söyleyip düzeltmesini göster.",
                "window_changed": "Pencere veya sayfa değişti, doğru yer olup olmadığı bilinmiyor; ekranı şimdi oku: beklenen sonuç oluştuysa sıradakini göster ya da bittiğini söyle; oluşmadıysa ne olduğunu söyleyip düzeltmesini göster."}.get(
                    out["user_action"], "Kullanıcı süre içinde bir işlem yapmadı; adımı onun adına yapma.")
        cursor_note = (
            f" (Son imleç konumu: {out['cursor_x']}, {out['cursor_y']})"
            if out.get("cursor_x") is not None and out.get("cursor_y") is not None
            else ""
        )
        return {"ok": out["shown"] and not out["cancelled"], "verified": out["shown"], **out, "region": rect,
                "message_tr": text, "target_name": target_name,
                "app_id": str(window.get("app_id") or window.get("wm_class") or app_id or ""),
                "summary": f"Adım ekranda gösterildi: “{text}”. {done}{cursor_note} Sonraki adımdan önce ekranı yeniden oku."
                + ("" if checked else f" “{target_name}” yazısı ekranda okunamadı; çerçevenin yeri doğrulanmadı, yerini sözle de tarif et.")
                if out["shown"] else "Gösterim ekranda doğrulanamadı; yazıyla anlat."}

    @staticmethod
    def _extract_a11y_rect(node: dict[str, Any], window_bounds: dict[str, Any] | None = None, cx: float = 0, cy: float = 0) -> dict[str, int] | None:
        def _parse(raw: Any) -> tuple[int, int, int, int] | None:
            if isinstance(raw, dict):
                vals = (raw.get("x"), raw.get("y"), raw.get("width", raw.get("w")), raw.get("height", raw.get("h")))
                if all(type(v) in (int, float) for v in vals):
                    return int(round(vals[0])), int(round(vals[1])), int(round(vals[2])), int(round(vals[3]))
            elif isinstance(raw, (list, tuple)) and len(raw) >= 4:
                if all(type(v) in (int, float) for v in raw[:4]):
                    return int(round(raw[0])), int(round(raw[1])), int(round(raw[2])), int(round(raw[3]))
            return None

        screen_raw = node.get("screen_bounds") or node.get("screen_rect")
        if screen_raw is not None:
            parsed = _parse(screen_raw)
            if parsed and parsed[2] > 0 and parsed[3] > 0:
                return {"x": parsed[0], "y": parsed[1], "width": parsed[2], "height": parsed[3]}
        raw = node.get("bounds") or node.get("rect") or node.get("extents")
        parsed = _parse(raw) if raw is not None else _parse(node)
        if not parsed or parsed[2] <= 0 or parsed[3] <= 0:
            return None
        x, y, w, h = parsed
        if x <= cx < x + w and y <= cy < y + h:
            return {"x": x, "y": y, "width": w, "height": h}
        if isinstance(window_bounds, dict):
            wx, wy = window_bounds.get("x"), window_bounds.get("y")
            if type(wx) in (int, float) and type(wy) in (int, float) and (wx != 0 or wy != 0):
                gx, gy = int(round(wx + x)), int(round(wy + y))
                if gx <= cx < gx + w and gy <= cy < gy + h:
                    return {"x": gx, "y": gy, "width": w, "height": h}
        return None

    @classmethod
    def _find_smallest_element_at_point(
        cls,
        tree: Any,
        cx: float,
        cy: float,
        *,
        window_bounds: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        best: tuple[int, dict[str, Any]] | None = None
        seen = 0

        def _walk(obj: Any) -> None:
            nonlocal best, seen
            if seen >= 2000:
                return
            if isinstance(obj, list):
                for item in obj:
                    _walk(item)
                return
            if not isinstance(obj, dict):
                return
            seen += 1
            rect = cls._extract_a11y_rect(obj, window_bounds=window_bounds, cx=cx, cy=cy)
            if rect is not None:
                role = str(obj.get("role") or obj.get("type") or "").strip()
                name = str(obj.get("name") or obj.get("title") or obj.get("label") or obj.get("text") or "").strip()
                if role or name:
                    area = rect["width"] * rect["height"]
                    if area > 0 and (best is None or area < best[0]):
                        best = (
                            area,
                            {
                                "name": name[:160],
                                "role": role[:64],
                                "bounds": rect,
                            },
                        )
            for child_key in ("children", "nodes", "elements", "controls", "items"):
                ch = obj.get(child_key)
                if isinstance(ch, (list, dict)):
                    _walk(ch)

        _walk(tree)
        return best[1] if best is not None else None

    def _find_cursor_element(
        self,
        win: dict[str, Any] | None,
        cx: int,
        cy: int,
        *,
        cancel_event=None,
        out_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        if not isinstance(win, dict):
            return None
        bounds = win.get("bounds") or {}
        # The name under the pointer is only a hint beside the screenshot, and screen questions gather it on the UI
        # thread. A crowded page (GitHub, 2026-12-22) took 14 s to scan: give up early and leave that window alone.
        slow = self.__dict__.setdefault("_slow_a11y_windows", {})
        key = (win.get("pid"), win.get("window_id"), str(win.get("title") or ""))
        budget = _DeadlineEvent(CURSOR_ELEMENT_BUDGET_S, cancel_event)
        if slow.get(key, 0.0) > time.monotonic():
            if out_meta is not None:
                out_meta.update(a11y_checked=True, accessibility_unavailable=True)
            return None
        parent_event, cancel_event = cancel_event, budget
        try:
            st = self.get_app_state(
                app_name=str(win.get("app_id") or win.get("wm_class") or ""),
                pid=win.get("pid") if type(win.get("pid")) is int and win.get("pid") > 0 else None,
                window_id=win.get("window_id") if type(win.get("window_id")) is int and win.get("window_id") > 0 else None,
                include_screenshot=False,
                interactive_only=True,
                tree_detail="compact",
                cancel_event=cancel_event,
            )
            if out_meta is not None:
                out_meta["a11y_checked"] = True
                if isinstance(st, dict):
                    out_meta["accessibility_unavailable"] = bool(st.get("accessibility_unavailable"))
                    if isinstance(st.get("safe_alternatives"), list):
                        out_meta["a11y_safe_alternatives"] = list(st["safe_alternatives"])
            if st.get("ok") and isinstance(st.get("state"), dict):
                state = st["state"]
                if out_meta is not None:
                    out_meta["a11y_state"] = state
                for part in ("accessibility_tree", "elements", "controls"):
                    if state.get(part):
                        found = self._find_smallest_element_at_point(
                            state[part], cx, cy, window_bounds=bounds,
                        )
                        if found is not None:
                            return found
        except Exception:
            pass
        if budget.expired and not (parent_event is not None and parent_event.is_set()):
            slow.clear()
            slow[key] = time.monotonic() + 120.0
            if out_meta is not None:
                out_meta.update(a11y_checked=True, accessibility_unavailable=True)
            return None
        if self.atspi_bridge is not None and bounds:
            try:
                t_a11y = time.monotonic()
                app_ref = self.atspi_bridge.find_application(
                    str(win.get("app_id") or win.get("wm_class") or ""), cancel_event=cancel_event,
                )
                if app_ref is not None:
                    top = self.atspi_bridge.find_toplevel(app_ref, str(win.get("title") or ""), cancel_event=cancel_event)
                    best: tuple[int, dict[str, Any]] | None = None
                    for el in self.atspi_bridge.discover_for_app(top or app_ref, max_nodes=140, use_cache=True, cancel_event=cancel_event):
                        if (time.monotonic() - t_a11y) > 0.14:
                            break
                        ext = self.atspi_bridge.get_extents(el.bus_name, el.path, coord_type=1)
                        if not ext or ext.get("width", 0) <= 0 or ext.get("height", 0) <= 0:
                            continue
                        gx, gy = int(bounds.get("x", 0) + ext["x"]), int(bounds.get("y", 0) + ext["y"])
                        gw, gh = int(ext["width"]), int(ext["height"])
                        if gx <= cx < gx + gw and gy <= cy < gy + gh:
                            area = gw * gh
                            if best is None or area < best[0]:
                                best = (
                                    area,
                                    {
                                        "name": str(el.name or el.text or "")[:160],
                                        "role": str(getattr(el, "role", "") or "")[:64],
                                        "bounds": {"x": gx, "y": gy, "width": gw, "height": gh},
                                    },
                                )
                    if best is not None:
                        return best[1]
            except Exception:
                pass
        return None

    def _crop_around_cursor(
        self,
        cx: int,
        cy: int,
        *,
        max_frame_age_s: float = 4.0,
        fresh: bool = False,
        run_ocr: bool = True,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Crop a compact 320x200 region around (cx, cy) ONLY when an authorized screen share is already active."""
        if ((self._screen_allowed is not None and not self._screen_allowed())
                or self.portal_session is None or not getattr(self.portal_session, "active", False)):
            return {}
        try:
            frame = self._acquire_authorized_raw_frame(
                fresh=fresh,
                max_frame_age_s=max_frame_age_s,
                cancel_event=cancel_event,
            )
        except Exception:
            return {}
        if not isinstance(frame, dict) or not frame.get("ok") or not frame.get("raw_bytes"):
            return {}
        if frame.get("frame_age_s") is not None:
            f_age_s = round(max(0.0, float(frame["frame_age_s"])), 3)
        elif frame.get("frame_ts") is not None:
            f_age_s = round(max(0.0, time.monotonic() - float(frame["frame_ts"])), 3)
        else:
            f_age_s = 0.0
        f_is_stale = bool(frame.get("is_stale", f_age_s > max(0.2, float(max_frame_age_s or 4.0))))
        f_captured_at = (
            float(frame["captured_at"])
            if frame.get("captured_at") is not None
            else round(time.time() - f_age_s, 3)
        )
        f_verified = bool(frame.get("screen_verified", not f_is_stale))
        try:
            import base64
            import io

            given = self._for_model(frame["raw_bytes"], frame.get("logical_size"), frame.get("monitor_pos"), cancel_event=cancel_event)
            snap = self._decode_frame_snapshot(given, need_pil=True)
            if not snap.get("ok") or snap.get("pil_rgb") is None:
                return {}
            img = snap["pil_rgb"]
            iw, ih = img.size
            if iw <= 0 or ih <= 0:
                return {}
            lsize = frame.get("logical_size") or (iw, ih)
            lw = max(1, int(lsize[0]))
            lh = max(1, int(lsize[1]))
            mpos = frame.get("monitor_pos") or (0, 0)
            mx, my = int(mpos[0]), int(mpos[1])
            rel_x, rel_y = cx - mx, cy - my
            if rel_x < 0 or rel_y < 0 or rel_x >= lw or rel_y >= lh:
                return {}
            box_w, box_h = min(320, lw), min(200, lh)
            lx0 = max(0, min(lw - box_w, rel_x - box_w // 2))
            ly0 = max(0, min(lh - box_h, rel_y - box_h // 2))
            sx, sy = iw / lw, ih / lh
            px0 = max(0, int(round(lx0 * sx)))
            py0 = max(0, int(round(ly0 * sy)))
            px1 = min(iw, max(px0 + 1, int(round((lx0 + box_w) * sx))))
            py1 = min(ih, max(py0 + 1, int(round((ly0 + box_h) * sy))))
            crop = img.crop((px0, py0, px1, py1))
            if crop.mode in ("RGBA", "LA", "P"):
                crop = crop.convert("RGB")
            crop_png = b""
            if run_ocr:
                png_buf = io.BytesIO()
                crop.save(png_buf, format="PNG")
                crop_png = png_buf.getvalue()
            jpg_buf = io.BytesIO()
            crop.save(jpg_buf, format="JPEG", quality=78)
            data_url = "data:image/jpeg;base64," + base64.b64encode(jpg_buf.getvalue()).decode("ascii")
        except Exception:
            return {}
        ocr_text = ""
        ocr_cache_hit = False
        ocr_duration_ms = 0
        if run_ocr and crop_png:
            portal_gen = int(frame.get("generation") or getattr(self.portal_session, "generation", 0) or 0)
            crop_region = (mx + lx0, my + ly0, box_w, box_h)
            reg_hit = self._lookup_region_ocr(portal_gen, crop_region, crop_png)
            if reg_hit is not None:
                ocr_text = " ".join(str(reg_hit.get("text") or "").split())[:300]
                ocr_cache_hit = True
                ocr_duration_ms = 0
            else:
                try:
                    from .ocr import extract_text_from_png
                    ores = extract_text_from_png(crop_png, return_details=True)
                    if isinstance(ores, dict):
                        ocr_text = " ".join(str(ores.get("text") or "").split())[:300]
                        ocr_duration_ms = int(ores.get("duration_ms") or 0)
                        if ores.get("ok", True):
                            self._store_region_ocr(
                                portal_gen,
                                crop_region,
                                crop_png,
                                text=ocr_text,
                                backend=str(ores.get("backend") or "rapidocr"),
                            )
                except Exception:
                    ocr_text = ""
        return {
            "crop_included": True,
            "crop_bounds": [mx + lx0, my + ly0, box_w, box_h],
            "crop_image_data_url": data_url,
            "ocr_text": ocr_text,
            "ocr_cache_hit": ocr_cache_hit,
            "ocr_duration_ms": ocr_duration_ms,
            "captured_at": f_captured_at,
            "frame_age_s": f_age_s,
            "is_stale": f_is_stale,
            "screen_verified": f_verified,
            "stale_refresh_attempted": bool(frame.get("stale_refresh_attempted", False)),
        }

    def get_cursor_context(
        self,
        *,
        include_crop: bool = True,
        max_frame_age_s: float = 4.0,
        fresh: bool = False,
        run_ocr: bool = True,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Read physical Wayland mouse pointer coordinates, window under cursor, AT-SPI element, and optional crop.

        Strictly read-only (zero physical input, never opens a new KDE Portal consent dialog)."""
        from . import kwin_native
        from ..safety_constitution import is_sensitive_or_financial_window

        try:
            pos = kwin_native.cursor_position()
        except kwin_native.LockedSession:
            fb = self._build_fallback_guidance(failed_method="screen_capture", screen_sharing_active=False)
            return {
                "ok": False,
                "verified": False,
                "screen_verified": False,
                "captured_at": None,
                "frame_age_s": None,
                "is_stale": False,
                "error": "session_locked",
                **fb,
                "summary": "Oturum kilitli olduğu için fare imleci konumu okunamadı.",
            }
        except (kwin_native.NativeUnavailable, TimeoutError, OSError, RuntimeError, ImportError) as exc:
            fb = self._build_fallback_guidance(failed_method="screen_capture", screen_sharing_active=bool(getattr(self.portal_session, "active", False)))
            return {
                "ok": False,
                "verified": False,
                "screen_verified": False,
                "captured_at": None,
                "frame_age_s": None,
                "is_stale": False,
                "error": str(exc)[:180],
                **fb,
                "summary": "KWin fiziksel fare imleci konumu okunamadı.",
            }

        cx, cy = int(pos["x"]), int(pos["y"])
        win = pos.get("window_under_cursor")
        active = pos.get("active_window")
        obs_epoch = round(time.time(), 3)

        if isinstance(win, dict):
            is_sens, _cat = is_sensitive_or_financial_window(
                str(win.get("title") or ""), f"{win.get('app_id') or ''} {win.get('wm_class') or ''}",
            )
            if is_sens:
                return {
                    "ok": True,
                    "verified": True,
                    "screen_verified": False,
                    "captured_at": obs_epoch,
                    "frame_age_s": None,
                    "is_stale": False,
                    "safe_alternatives": ["desktop.focused_window"],
                    "backend": "kwin_native",
                    "x": cx,
                    "y": cy,
                    "cursor": {"x": cx, "y": cy},
                    "window_under_cursor": {
                        "window_id": win.get("window_id"),
                        "app_id": win.get("app_id"),
                        "bounds": win.get("bounds"),
                        "relative_x": win.get("relative_x"),
                        "relative_y": win.get("relative_y"),
                        "sensitive": True,
                    },
                    "active_window": None,
                    "element_under_cursor": None,
                    "crop_included": False,
                    "ocr_text": "",
                    "blocked_by_policy": True,
                    "duration_ms": pos.get("duration_ms", 0.0),
                    "summary": f"Fare imleci ({cx}, {cy}) konumunda; altındaki pencere hassas/korumalı olduğu için içeriği okunmadı.",
                }

        a11y_meta: dict[str, Any] = {}
        element = self._find_cursor_element(win, cx, cy, cancel_event=cancel_event, out_meta=a11y_meta)
        crop_info = (
            self._crop_around_cursor(
                cx,
                cy,
                max_frame_age_s=max_frame_age_s,
                fresh=fresh,
                run_ocr=run_ocr,
                cancel_event=cancel_event,
            )
            if include_crop
            else {}
        )
        crop_included = bool(crop_info.get("crop_included", False))
        crop_is_stale = bool(crop_info.get("is_stale", False)) if crop_included else False
        crop_frame_age_s = crop_info.get("frame_age_s") if crop_included else None
        crop_captured_at = crop_info.get("captured_at") if crop_included else obs_epoch
        screen_verified = bool(crop_info.get("screen_verified", not crop_is_stale)) if crop_included else False

        bits = [f"Fiziksel fare imleci ({cx}, {cy}) konumunda."]
        if isinstance(win, dict):
            wlabel = str(win.get("title") or win.get("app_id") or "pencere")[:90]
            bits.append(
                f"Altındaki pencere: {wlabel} (app_id: {win.get('app_id') or '-'}, "
                f"pencere içi: {win.get('relative_x')}, {win.get('relative_y')})."
            )
        else:
            bits.append("İmleç altında yönetilen bir uygulama penceresi yok (masaüstü/panel).")
        if element is not None:
            bits.append(f"Erişilebilirlik öğesi: {element.get('role') or 'öğe'} “{element.get('name') or '-'}”.")
        if crop_info.get("ocr_text"):
            bits.append(f"İmleç çevresi metin: “{crop_info['ocr_text'][:180]}”.")
        if crop_is_stale:
            bits.append(f"UYARI: Ekran karesi bayat ({crop_frame_age_s} sn); güncel görüntü doğrulanamadı.")

        result: dict[str, Any] = {
            "ok": True,
            "verified": True,
            "screen_verified": screen_verified,
            "a11y_verified": element is not None,
            "window_verified": isinstance(win, dict) and bool(win),
            "captured_at": crop_captured_at,
            "frame_age_s": crop_frame_age_s,
            "is_stale": crop_is_stale,
            "backend": "kwin_native",
            "x": cx,
            "y": cy,
            "cursor": {"x": cx, "y": cy},
            "window_under_cursor": win,
            "active_window": active,
            "element_under_cursor": element,
            "a11y_checked": bool(a11y_meta.get("a11y_checked", False)),
            "accessibility_unavailable": bool(a11y_meta.get("accessibility_unavailable", False)),
            "a11y_state": a11y_meta.get("a11y_state"),
            "crop_included": crop_included,
            "ocr_text": str(crop_info.get("ocr_text") or ""),
            "duration_ms": pos.get("duration_ms", 0.0),
            "summary": " ".join(bits),
        }
        if not screen_verified:
            fb = self._build_fallback_guidance(
                failed_method="screen_capture",
                window=win if isinstance(win, dict) else (active if isinstance(active, dict) else {}),
                screen_sharing_active=bool(getattr(self.portal_session, "active", False)),
            )
            result["safe_alternatives"] = fb["safe_alternatives"]
            result["fallback_hint"] = fb["fallback_hint"]
        if crop_info.get("crop_bounds"):
            result["crop_bounds"] = crop_info["crop_bounds"]
        if crop_info.get("crop_image_data_url"):
            result["crop_image_data_url"] = crop_info["crop_image_data_url"]
        return result

    @staticmethod
    def _in_tab_strip(bounds: Any, y: float, screen: Any, monitor_pos: Any = None) -> bool:
        """Title bar and tabs of a normal window. A full screen page starts at the top edge, so it has no such strip."""
        if not isinstance(bounds, dict) or not bounds.get("height"):
            return False
        top = float(bounds.get("y") or 0) - float((monitor_pos or (0, 0))[1])
        return float(bounds["height"]) < float(screen[1]) and top <= y <= top + 40

    def read_click_target(self, capability: str, params: dict[str, Any]) -> dict[str, Any]:
        """The words under a click; in an app without web pages only the control itself is named (`_read_local_control`)."""
        from PySide6.QtGui import QImage
        from .boundaries import CHAT_APPS_RE, CHAT_PAGE_RE, EDITOR_PAGE_RE, SENDING_APPS_RE, enter_press, text_at_point
        from .ocr import extract_text_from_png

        if capability == "desktop.file_dialog_select":
            return {"sends": self._dialog_sends()}
        app = self._resolve_target_app(str(params.get("app_id") or ""))
        wid = params.get("window_id") if type(params.get("window_id")) is int else None
        window = self.focused_target(app, fresh=True, window_id=wid) or {}
        if not SENDING_APPS_RE.search(f"{app} {window.get('app_id') or ''} {window.get('wm_class') or ''}"):
            return self._read_local_control(capability, params, app, window)
        editor = bool(EDITOR_PAGE_RE.search(str(window.get("title") or "")))
        if capability == "desktop.press_key":
            press = enter_press(params.get("key") or params.get("keys"))
            if press == "plain" and (CHAT_APPS_RE.search(f"{app} {window.get('app_id') or ''}") or CHAT_PAGE_RE.search(
                    str(window.get("title") or ""))) and self._entry_field(window) not in ("search", "find"):
                return {"label": "Gönder", "editor": False}  # Enter sends the message there
            return {"label": "Gönder", "editor": editor} if press == "combo" else {}
        if capability == "desktop.perform_action":
            names = self._live_element(str(params.get("snapshot_id") or ""), params.get("element_index"))
            label = (names[1] or names[0]) if names else str(params.get("name") or params.get("target_id") or "")
            self._entry_kind, self._entry_click = "", None  # the caret may be in another field now
            return {"label": label, "editor": editor, "unreadable": not label}
        if str(params.get("button") or "left") != "left":
            return {}
        if params.get("target_text"):
            found = self.click_target(params)
            if "error" in found:  # the text may still appear before the click: judge it by the name that will be pressed
                return {"label": str(params["target_text"]), "editor": editor}
            params = found
        frame = self._acquire_authorized_raw_frame(fresh=True)
        snap = self._decode_frame_snapshot(frame["raw_bytes"], need_qimage=True) if frame.get("ok") else {}
        image = snap.get("qimage") if snap.get("ok") else None
        size = frame.get("logical_size")
        if image is None or image.isNull() or not size:
            return {"label": "", "editor": editor, "unreadable": True}
        lx, ly = self._to_logical_xy(int(params["x"]), int(params["y"]), str(params.get("coordinate_space") or "logical"))
        # Kept unread: only a later Enter needs to know which field this was, and by then its hint text is gone.
        self._entry_kind = ""
        self._entry_click = {"frame": frame["raw_bytes"], "x": lx * image.width() / size[0], "y": ly * image.height() / size[1],
                             "scale": image.width() / size[0], "window_id": window.get("window_id"), "title": str(window.get("title") or "")}
        if editor and self._in_tab_strip(window.get("bounds"), ly, size, frame.get("monitor_pos")):
            editor = False  # a tab is named after its page ("Konu aç | Forum"); switching to it sends nothing
        sx, sy = image.width() / size[0], image.height() / size[1]
        x0, y0 = max(0, int((lx - 130) * sx)), max(0, int((ly - 24) * sy))
        read = extract_text_from_png(frame["raw_bytes"], crop_box=(x0, y0, int(260 * sx), int(48 * sy)), return_details=True)
        return {"label": text_at_point(read.get("items") or [], lx * sx - x0, ly * sy - y0, editor=editor), "editor": editor}

    def _read_local_control(self, capability: str, params: dict[str, Any], app: str, window: dict[str, Any]) -> dict[str, Any]:
        """The control under a click in an app without web pages, by its own accessible name and by the words drawn there.
        A place that cannot be read stays free: these clicks need no permission of their own."""
        from .boundaries import riskiest_name, text_at_point
        from .ocr import extract_text_from_png

        if capability == "desktop.perform_action":
            names = self._live_element(str(params.get("snapshot_id") or ""), params.get("element_index"))
            label = (names[1] or names[0]) if names else str(params.get("name") or params.get("target_id") or "")
            return {"label": label, "local": True} if label else {}
        if capability != "desktop.click" or str(params.get("button") or "left") != "left":
            return {}
        if params.get("target_text"):
            return {"label": str(params["target_text"]), "local": True}  # _click_once reads the place itself before pressing
        try:
            lx, ly = self._to_logical_xy(int(params["x"]), int(params["y"]), str(params.get("coordinate_space") or "logical"))
        except Exception:
            return {}
        names, bounds = [], window.get("bounds") or {}
        if bounds.get("width"):
            left, top = getattr(self.portal_input, "_stream_position", None) or (0, 0)
            try:
                names.append(self.atspi_bridge.label_at(
                    str(window.get("app_id") or window.get("wm_class") or app), str(window.get("title") or ""),
                    int(lx + left - bounds["x"]), int(ly + top - bounds["y"]), frame=(int(bounds["width"]), int(bounds["height"]))))
            except Exception:
                pass
        try:
            from PySide6.QtGui import QImage

            frame = self._acquire_authorized_raw_frame(fresh=True)
            image, size = QImage.fromData(frame["raw_bytes"]) if frame.get("ok") else QImage(), frame.get("logical_size")
            if not image.isNull() and size:
                sx, sy = image.width() / size[0], image.height() / size[1]
                x0, y0 = max(0, int((lx - 130) * sx)), max(0, int((ly - 24) * sy))
                read = extract_text_from_png(frame["raw_bytes"], crop_box=(x0, y0, int(260 * sx), int(48 * sy)), return_details=True)
                names.append(text_at_point(read.get("items") or [], lx * sx - x0, ly * sy - y0, button=True))
        except Exception:
            pass
        label = riskiest_name(names)
        return {"label": label, "local": True} if label else {}

    def _entry_field(self, window: dict[str, Any]) -> str:
        """Kind of the field the caret is in ("" when unknown), read from the frame taken just before it was clicked."""
        from .boundaries import field_kind
        from .ocr import extract_text_from_png

        where = (window.get("window_id"), str(window.get("title") or ""))
        # A key such as Ctrl+T changes the title itself, so the address and find bars are tied to the window alone.
        if self._entry_kind and self._entry_where[:1 if self._entry_kind in ("search", "find") and not self._entry_click else 2] != \
                where[:1 if self._entry_kind in ("search", "find") and not self._entry_click else 2]:
            self._entry_kind = ""  # another window or page since then
        click = self._entry_click
        if not self._entry_kind and click and (click["window_id"], click["title"]) == where:
            wide, high = int(480 * click["scale"]), int(26 * click["scale"])
            x0, y0 = max(0, int(click["x"]) - wide), max(0, int(click["y"]) - high)
            read = extract_text_from_png(click["frame"], crop_box=(x0, y0, 2 * wide, 2 * high), return_details=True)
            self._entry_where = where
            self._entry_kind = field_kind(read.get("items") or [], click["x"] - x0, click["y"] - y0)
        return self._entry_kind

    def _title_in_a_lookup(self, app: str, window_id: int | None) -> str:
        """Why this text must not be typed, or "". A request that only looks something up starts no new post."""
        from .boundaries import SENDING_APPS_RE

        if not self.lookup_turn or not self._entry_click:
            return ""
        window = self.focused_target(app, fresh=True, window_id=window_id) or {}
        if not SENDING_APPS_RE.search(f"{app} {window.get('app_id') or ''} {window.get('wm_class') or ''}"):
            return ""
        if self._entry_field(window) != "title":
            return ""
        return ("Metin yazılmadı: tıklanan yer arama kutusu değil, yeni içerik formunun başlık alanı; istek ise yalnız arama/okuma. "
                "Sayfanın 'Ara' düğmesini veya büyüteç simgesini aç ve oradaki kutuya yaz; gerekirse aramayı bu bölümle sınırla.")

    def _enter_would_submit(self, app: str, window_id: int | None, cancel_event=None) -> str:
        """Why a bare Enter must not be sent now, or "".

        2026-12-22: a forum's "new topic" title was taken for its search box; Enter submitted that form, and only the
        site's own "message is empty" check kept it from being published. Enter is free in a search or address field and
        in a text body; in a one-line form field, in a comment or reply (many sites send it on Enter), or in an unknown
        field beside a publish button, it is refused."""
        from .boundaries import _EDITOR_SUBMIT_RE, PUBLISH_TEXT_RE, SENDING_APPS_RE, visible_text
        from .ocr import extract_text_from_png

        window = self.focused_target(app, fresh=True, window_id=window_id) or {}
        if not SENDING_APPS_RE.search(f"{app} {window.get('app_id') or ''} {window.get('wm_class') or ''}"):
            return ""
        kind = self._entry_field(window)
        ours = self._holds_our_text(window)
        if kind == "search" and self._entry_click and not ours:
            ours = self._held_our_text(window) and self._our_text_in_view(window)
        # The word "search" beside a clicked field is the page's own claim: it does not count where other fields were filled in.
        if kind in ("find", "message") or (kind == "search" and not (ours and self._entry_click)):
            return ""
        if kind not in ("title", "comment") and not ours:
            ours = bool(getattr(self, "_typed_text", {}).get(window.get("window_id") or 0)) and self._our_text_in_view(window)
        if kind not in ("title", "comment") and not ours:
            frame = self._acquire_authorized_raw_frame(fresh=True, cancel_event=cancel_event)
            seen = extract_text_from_png(frame["raw_bytes"], return_details=True).get("items") or [] if frame.get("ok") else []
            lines = [visible_text(i.get("text")) for i in seen]
            if frame.get("ok") and not any(PUBLISH_TEXT_RE.search(line) or _EDITOR_SUBMIT_RE.search(line) for line in lines):
                return ""
        return ("Enter gönderilmedi: " + ("imleç bir başlık/form alanında" if kind == "title" else "imleç bir yorum/mesaj alanında" if kind == "comment" else
                "sayfada yazdığın metin duruyor" if ours else
                "imlecin hangi alanda olduğu bilinmiyor ve sayfada yayımlama düğmesi var") + "; Enter bu formu gönderebilir. Arama için önce "
                "sitenin arama kutusuna tıkla. Sonraki alana geçmek için tıkla; çok satırlı metni `desktop_type_text` ile tek seferde yaz.")

    def _note_entry_key(self, key: str, window_id: int | None = None) -> None:
        """Shortcuts that move the caret to a known field, or away from the clicked one."""
        from .boundaries import enter_press

        k = re.sub(r"\s+", "", str(key or "").casefold()).replace("control", "ctrl")
        opens = "search" if k in ("ctrl+l", "alt+d", "f6", "ctrl+t", "ctrl+k", "ctrl+e") else "find" if k in ("ctrl+f", "f3") else ""
        if opens:
            self._entry_kind, self._entry_click, self._entry_where = opens, None, (window_id, "")
        elif enter_press(k) and self._entry_kind in ("find", "message"):
            pass  # the caret is still in the find bar or in the text
        elif enter_press(k) or k in ("tab", "shift+tab", "escape", "esc", "ctrl+tab", "ctrl+shift+tab", "ctrl+w"):
            self._entry_kind, self._entry_click = "", None

    def _note_typed_lines(self, text: str, app: str, window_id: int | None) -> None:
        """A field that took several lines is a text body. A line end after the text proves nothing: one-line fields drop it."""
        if "\n" not in text.strip():
            return
        window = self.focused_target(app, window_id=window_id) or {}
        if self._entry_field(window) == "":
            self._entry_kind = "message"
            self._entry_where = (window.get("window_id"), str(window.get("title") or ""))

    def _holds_our_text(self, window: dict[str, Any]) -> bool:
        """Yaver wrote into this very page (not into its search box) and nothing has replaced the page since."""
        wid = window.get("window_id")
        return bool(wid) and _page_title(window) in getattr(self, "_typed_titles", {}).get(wid, ())

    def _held_our_text(self, window: dict[str, Any]) -> bool:
        """The same window shortly after, under another title: a page can change its own name to look like a new one."""
        return time.monotonic() - getattr(self, "_typed_pages", {}).get(window.get("window_id") or 0, ("", float("-inf")))[1] < 180

    def _our_text_in_view(self, window: dict[str, Any]) -> bool:
        """What Yaver wrote still stands in this window, however the page calls itself by now and however long ago it was."""
        written = {t for line in getattr(self, "_typed_text", {}).get(window.get("window_id") or 0, "").splitlines() if len(t := line.strip().casefold()) >= 3}
        if not written:
            return False
        try:
            shown = [" ".join(str(i.get("text") or "").casefold().split()) for i in self._read_window(window)[0]]
        except Exception:
            return False
        return any(line == t or (len(line) >= 10 and line in t) or (len(t) >= 10 and t in line) for line in shown for t in written)

    def _note_typed_page(self, app: str, window: dict[str, Any], text: str = "", *, field_known: bool = True) -> None:
        from .boundaries import SENDING_APPS_RE

        if not hasattr(self, "_typed_text"):
            self._typed_text = {}
        if not hasattr(self, "_typed_pages"):
            self._typed_pages = {}
        if not hasattr(self, "_typed_titles"):
            self._typed_titles = {}
        if wid := window.get("window_id"):
            if not self._held_our_text(window):
                self._typed_text.pop(wid, None)
            whole = f"{self._typed_text.get(wid, '')}{' '.join(text.split())}\n"
            self._typed_text[wid] = whole[-600:]
            while len(self._typed_text) > 12:
                del self._typed_text[next(iter(self._typed_text))]
        if window.get("window_id") and SENDING_APPS_RE.search(f"{app} {window.get('app_id') or ''} {window.get('wm_class') or ''}") \
                and (not field_known or self._entry_field(window) not in ("search", "find")):
            self._typed_pages[window["window_id"]] = _page_title(window), time.monotonic()
            titles = self._typed_titles.setdefault(window["window_id"], {})
            titles[_page_title(window)] = True
            while len(titles) > 12:
                del titles[next(iter(titles))]

    def _read_window(self, window: dict[str, Any], cancel_event=None):
        """(recognised lines, function from image pixels to a rectangle on the desktop, the reading) of a window, read locally."""
        import numpy as np
        from PySide6.QtCore import QBuffer, QIODevice
        from .ocr import extract_text_from_png
        from .screen_diff import reusable
        frame = self._acquire_authorized_raw_frame(fresh=True, cancel_event=cancel_event)
        snap = self._decode_frame_snapshot(frame["raw_bytes"], need_qimage=True, need_gray=True) if frame.get("ok") else {}
        image = snap.get("qimage") if snap.get("ok") else None
        bounds, size = window.get("bounds") or {}, frame.get("logical_size")
        if image is None or image.isNull() or not bounds or not size:
            return [], None, None
        left, top = frame.get("monitor_pos") or (0, 0)
        sx, sy = image.width() / size[0], image.height() / size[1]
        x0, y0 = max(0, int((bounds["x"] - left) * sx)), max(0, int((bounds["y"] - top) * sy))
        crop = (x0, y0, min(image.width() - x0, int(bounds["width"] * sx)), min(image.height() - y0, int(bounds["height"] * sy)))
        if crop[2] < 8 or crop[3] < 8:
            return [], None, None
        look = SimpleNamespace(window_id=window.get("window_id"), crop=crop, frame=snap["gray"], origin=(left, top), scale=(sx, sy),
                               t=time.monotonic(), items=None)

        def read(part) -> list[dict] | None:
            a, b, c, d = part
            if (x0 + a, y0 + b, c - a, d - b) == (0, 0, image.width(), image.height()) and frame["raw_bytes"].startswith(b"\x89PNG\r\n\x1a\n"):
                got = extract_text_from_png(frame["raw_bytes"], return_details=True)
            else:
                data = QBuffer()
                data.open(QIODevice.OpenModeFlag.WriteOnly)
                image.copy(x0 + a, y0 + b, c - a, d - b).save(data, "PNG")
                got = extract_text_from_png(bytes(data.data()), return_details=True)
            if not got.get("ok", True):
                return None
            return [{**i, "box": [[px + a, py + b] for px, py in i["box"]]} for i in got.get("items") or [] if i.get("box")]

        # The last reading of this window holds for every pixel that is still the same: only the rest is read again.
        old = self._look
        if old is not None and old.window_id == look.window_id and old.crop == crop and old.frame.shape == look.frame.shape:
            cut = np.s_[y0:y0 + crop[3], x0:x0 + crop[2]]
            kept = reusable(old.frame[cut], look.frame[cut], old.items)
            if kept is not None:
                fresh = [read(part) for part in kept[1]]
                if None not in fresh:
                    look.items = kept[0] + [item for lines in fresh for item in lines]
        if look.items is None:
            look.items = read((0, 0, crop[2], crop[3]))
        if look.items is None:
            self._look = None
            return [], None, None
        self._look = look

        def place(x, y, w, h):
            return [int(left + (x0 + x) / sx), int(top + (y0 + y) / sy), max(4, int(w / sx)), max(4, int(h / sy))]

        return look.items, place, look

    def expect_reading(self) -> None:
        """A page is being opened or a window brought up: its text is wanted next, so the reader loads meanwhile."""
        if not getattr(self.portal_session, "active", False):
            return
        try:
            from ..workload_state import is_gaming_active
            from .ocr import warm_ocr_worker
            if not is_gaming_active():
                warm_ocr_worker()
        except Exception:
            pass

    _tree_of: dict = {}  # window each reading of controls came from
    _look = _shown = None
    _text_given = _last_capture_mono = 0.0
    _refused_point = (0, 0, 0.0)

    def _stale_target(self, aimed, x: int, y: int) -> str:
        """Why a click at this place would hit something else than what was read there, or "". Asked right before the press.

        aimed: (rectangle, reading) of a target found by its text. Without it the place is one the model read off the last
        picture or text it was given; when that part looks different now, it is told once and can look again."""
        from .screen_diff import same_place
        rect, look = aimed or ([x - 48, y - 14, 96, 28], self._shown)
        with self._lock:
            raw = dict(self._last_raw_frame or {}) if aimed is None else {}
        if raw.get("raw_bytes") and raw.get("logical_size") and (look is None or raw["ts_mono"] > look.t):
            snap0 = self._decode_frame_snapshot(raw["raw_bytes"], need_qimage=True, need_gray=True)
            size = raw["logical_size"]
            if snap0.get("ok") and snap0.get("size"):
                w_px, h_px = snap0["size"]
                look = SimpleNamespace(frame=snap0["gray"], origin=raw.get("monitor_pos") or (0, 0), t=raw["ts_mono"],
                                       scale=(w_px / size[0], h_px / size[1]))
            else:
                look = None
        if look is None:
            return ""
        frame = self._acquire_authorized_raw_frame(fresh=True)
        if frame.get("outside_task"):
            return str(frame["error"])
        snap1 = self._decode_frame_snapshot(frame["raw_bytes"], need_gray=True) if frame.get("ok") else {}
        if not snap1.get("ok") or snap1.get("gray") is None:
            return "Tıklamadan önce ekran okunamadı; tıklanmadı." if aimed else ""
        (left, top), (sx, sy) = look.origin, look.scale
        a, b = (rect[0] - left) * sx, (rect[1] - top) * sy
        if same_place(look.frame, snap1["gray"], int(a), int(b), int(a + rect[2] * sx), int(b + rect[3] * sy)):
            return ""
        if aimed is None:
            old_x, old_y, when = self._refused_point
            self._refused_point = (x, y, time.monotonic())
            if abs(old_x - x) < 12 and abs(old_y - y) < 12 and time.monotonic() - when < 20:
                return ""  # told already; a video or an animation is never still
        return "Tıklanacak yer, okunduğundan beri değişti; tıklanmadı."

    def _find_text_rects(self, window: dict[str, Any], name: str, cancel_event) -> list[list[int]]:
        """Where this text is visible in the window, read locally from the screen the user shares."""
        self._seen_lines = {}
        try:
            items, place, _look = self._read_window(window, cancel_event)
        except Exception:
            return []
        found = []
        for x, y, w, h in text_boxes(items, name):
            rect = place(x, y, w, h)
            found.append(rect)
            line = next((str(i.get("text") or "") for i in items if i.get("box") and min(p[0] for p in i["box"]) - 1 <= x + w / 2 <= max(
                p[0] for p in i["box"]) + 1 and min(p[1] for p in i["box"]) - 1 <= y + h / 2 <= max(p[1] for p in i["box"]) + 1), "")
            self._seen_lines[tuple(rect)] = " ".join(line.split())[:60]
        return found

    _user_words = 0

    def user_spoke(self) -> None:
        """The user wrote something while a task runs: a prepared chain stops after the step it is in, so the model reads
        the new words before anything else happens."""
        self._user_words += 1

    def visible_text(self, *, app_id: str = "", window_id: int | None = None, only_new: bool = False, limit: int = 2200,
                     cancel_event=None) -> list[str]:
        """What the front window says, as "x,y text" with the point to click. Local reading; nothing is asked or saved.

        only_new: the lines that were not there at the previous reading of this window, so an answer carries the change."""
        if not getattr(self.portal_session, "active", False):
            return []
        try:
            from ..safety_constitution import is_sensitive_or_financial_window
            window = self.focused_target(self._resolve_target_app(app_id), fresh=True, window_id=window_id) or {}
            if is_sensitive_or_financial_window(str(window.get("title") or ""), str(window.get("app_id") or window.get("wm_class") or ""))[0]:
                return []
            items, place, look = self._read_window(window, cancel_event)
            self._shown = look
            self.record_observed_window_title(window)  # the tab the model is shown is the tab it will type into
        except Exception:
            return []
        lines = []
        raw_lines = []
        for item in items:
            text, box = " ".join(str(item.get("text") or "").split()), item.get("box") or []
            if len(text) < 2 or len(box) < 4 or float(item.get("score") or 1.0) < 0.6:
                continue
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            x, y, w, h = place(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
            raw_lines.append((x, y, w, h, text[:160]))
            lines.append((y + h // 2, x + w // 2, text[:160]))
        self.note_secrets(window, raw_lines)
        lines.sort()
        key, known = window.get("window_id"), getattr(self, "_known_lines", (None, frozenset()))
        self._known_lines = (key, frozenset(t for _y, _x, t in lines))
        out, used = [], 0
        left, top = getattr(self.portal_input, "_stream_position", None) or (0, 0)
        for y, x, text in lines:
            if only_new and known[0] == key and text in known[1]:
                continue
            used += len(text) + 12
            if used > limit:
                out.append("…")
                break
            out.append(f"{x - left},{y - top} {text}")
        if out:
            self._text_given = time.monotonic()
        return out

    def locate_text(self, name: str, *, app_id: str = "", window_id: int | None = None, wait_ms: int = 0, cancel_event=None) -> dict[str, Any]:
        """The one place where this text is on the screen now. It waits for the text as long as the screen may still change;
        with several places it chooses none."""
        from ..safety_constitution import is_sensitive_or_financial_window
        name = " ".join(str(name or "").split())
        until, words = time.monotonic() + max(0, min(8000, wait_ms)) / 1000, self._user_words
        while True:
            app = self._resolve_target_app(app_id)
            window = self.focused_target(app, fresh=True, window_id=window_id) or {}
            if not window.get("window_id") and (app_id or window_id):
                self.activate_window(app_id="" if window_id else app, window_id=window_id, cancel_event=cancel_event)
                window = self.focused_target(app, fresh=True, window_id=window_id) or {}
            if is_sensitive_or_financial_window(str(window.get("title") or ""), str(window.get("app_id") or window.get("wm_class") or ""))[0]:
                return {"ok": False, "error": "Öndeki pencere parola veya ödeme penceresi; içeriği okunmadı ve tıklanmadı."}
            places = self._find_text_rects(window, name, cancel_event) if window.get("window_id") else []
            if len(places) == 1:
                # Found in this tab, so this is the tab the next step means: a click of our own may have loaded another page.
                self.record_observed_window_title(window)
                return {"ok": True, "rect": places[0], "window": window, "look": self._look}
            over = time.monotonic() >= until or self._user_words != words or (cancel_event is not None and cancel_event.is_set())
            if len(places) > 1 or (over and window.get("window_id")):
                # An icon without words, or the same word twice: the application may name exactly one control so.
                control = self._find_control_rect(window, name, _DeadlineEvent(0.8, cancel_event), exact=True)
                if control:
                    self.record_observed_window_title(window)
                    return {"ok": True, "rect": control, "window": window, "look": self._look}
            if len(places) > 1:
                left, top = getattr(self.portal_input, "_stream_position", None) or (0, 0)
                shown = "; ".join(f"{r[0] + r[2] // 2 - left},{r[1] + r[3] // 2 - top} “{self._seen_lines.get(tuple(r), '')}”" for r in places[:8])
                return {"ok": False, "error": f"“{name}” ekranda {len(places)} yerde var: {shown}. Hiçbirine tıklanmadı; doğru olanın x,y değerini ver."}
            if over:
                return {"ok": False, "error": f"“{name}” şu an öndeki pencerede görünmüyor; tıklanmadı."}
            stream = self._change_stream() if self.native_windows else None
            got = None if stream is None else self._wait_change_fast(
                stream=stream, region=None, logical_size=None, min_delta=0.6, settle_s=0.6, quiet_s=self._VISUAL_QUIET_S,
                deadline=min(until, time.monotonic() + 0.5), settle_past_deadline=False, still_authorized=lambda: self.portal_session.active, cancel_event=cancel_event)
            if got is None and not self._sleep_cancelable(0.3, cancel_event):
                return {"ok": False, "error": "İptal edildi."}

    def click_target(self, params: dict[str, Any], *, wait_ms: int = 2500, cancel_event=None) -> dict[str, Any]:
        """x, y of a click: as given, or where `target_text` is now. {"error"} when there is no single place."""
        params = {k: v for k, v in params.items() if k != "aimed"}  # host-made only
        text = str(params.get("target_text") or "").strip()
        if not text:
            if type(params.get("x")) is int and type(params.get("y")) is int:
                return params
            return {"error": "Tıklama için target_text ya da x ve y ver."}
        found = self.locate_text(text, app_id=str(params.get("app_id") or ""), cancel_event=cancel_event, wait_ms=wait_ms,
                                 window_id=params.get("window_id") if type(params.get("window_id")) is int else None)
        if not found["ok"]:
            return {"error": found["error"]}
        x, y, w, h = found["rect"]
        aimed = {"aimed": (found["rect"], found["look"])} if found.get("look") is not None else {}
        return dict(params, x=x + w // 2, y=y + h // 2, coordinate_space="global", **aimed)

    def _click_call(self, asked: dict[str, Any], handle) -> dict[str, Any]:
        cancel = getattr(handle, "cancel_event", None)
        res = self._click_once(asked, cancel)
        if res.get("stale_target") and asked.get("target_text"):
            res = self._click_once(asked, cancel)  # the page moved while it was aimed at: find the text once more
        if res.get("stale_target"):
            res["visible_text"] = self.visible_text(app_id=str(asked.get("app_id") or ""), cancel_event=cancel)
        return res

    def _click_once(self, p: dict[str, Any], cancel) -> dict[str, Any]:
        p = self.click_target(p, cancel_event=cancel)
        if p.get("target_text") and "error" not in p:
            # The permission was given for this name. If the text appeared only now, or is part of another button's name
            # ("Gönderi" on "Gönder"), what is there must not be a button that sends, buys or deletes under another name.
            from .boundaries import _pressed_boundary, _seen_boundary, visible_text
            name = str(p["target_text"])
            asked, judged = getattr(self, "_judged", ("", ""))
            try:
                seen = self.read_click_target("desktop.click", {k: v for k, v in p.items() if k != "target_text"})
            except Exception:
                seen = {"label": "", "editor": True, "unreadable": True}
            raw_label = (seen.get("button") if isinstance(seen.get("button"), str) and seen.get("button") else seen.get("label")) if isinstance(seen, dict) else ""
            has_label = bool(visible_name(visible_text(raw_label)).strip())
            now_boundary = (_seen_boundary(seen, "") or _pressed_boundary({}, seen, "")) if isinstance(seen, dict) else None
            if seen and (seen.get("unreadable") or not has_label or now_boundary is not None) and other_button(
                    seen, judged if judged and asked == name else name):
                p = {"error": f"“{name}” yerinde başka iş yapan bir düğme var (“{seen.get('button') or seen.get('label') or 'okunamadı'}”); tıklanmadı. "
                              "O düğmeye basmak istiyorsan ekrandaki tam adını target_text olarak ver."}
        elif "error" not in p:
            # Raw (x, y) click without target_text: enforce AuthorizationEngine/PermissionGate, target window, and readback checks.
            input_allowed = getattr(self, "_input_allowed", None)
            auth_engine = getattr(self, "_auth_engine", None)
            gate = getattr(self, "_permission_gate", None)
            if input_allowed is not None and not input_allowed():
                return {"ok": False, "verified": False, "blocked_by_policy": True,
                        "error": "Ham koordinat tıklaması için Root modu ve yetki onayı gerekli.",
                        "summary": "Ham koordinat tıklaması için Root modu ve yetki onayı gerekli."}
            if input_allowed is None and auth_engine is None and gate is None and not getattr(_HERE, "click_authorized", False):
                return {"ok": False, "verified": False, "blocked_by_policy": True,
                        "error": "Ham koordinat tıklaması için AuthorizationEngine/PermissionGate yetkisi gerekli.",
                        "summary": "Ham koordinat tıklaması için AuthorizationEngine/PermissionGate yetkisi gerekli."}
            eff_app = self._resolve_target_app(str(p.get("app_id") or "")) if hasattr(self, "_resolve_target_app") else str(p.get("app_id") or "")
            wid = int(p["window_id"]) if p.get("window_id") is not None else None
            if not eff_app and wid is None:
                return {"ok": False, "verified": False, "blocked_by_policy": True,
                        "error": "Ham koordinat tıklaması için doğrulanabilir hedef uygulama/pencere gerekli.",
                        "summary": "Ham koordinat tıklaması için doğrulanabilir hedef uygulama/pencere gerekli."}
            focused_fn = getattr(self, "focused_target", None)
            win = focused_fn(eff_app, fresh=True, window_id=wid) if callable(focused_fn) else None
            if not isinstance(win, dict) or not win.get("window_id"):
                return {"ok": False, "verified": False, "blocked_by_policy": True,
                        "error": "Ham koordinat tıklaması öncesi hedef pencere doğrulanamadı.",
                        "summary": "Ham koordinat tıklaması öncesi hedef pencere doğrulanamadı."}
            if win.get("pid") == os.getpid() or "yaver" in str(win.get("app_id") or win.get("wm_class") or "").casefold():
                return {"ok": False, "verified": False, "blocked_by_policy": True,
                        "error": "Yaver penceresine ham koordinat tıklaması yapılamaz.",
                        "summary": "Yaver penceresine ham koordinat tıklaması yapılamaz."}
            if (auth_engine is not None or gate is not None) and not getattr(_HERE, "click_authorized", False):
                from ..security import Mode
                from .authorization import AuthorizationRequest, engine_for
                from .contracts import CapabilitySpec, RiskLevel, TrustBoundary
                eng = auth_engine or engine_for(gate)
                mode_getter = getattr(self, "_mode_getter", None)
                mode = mode_getter() if callable(mode_getter) else (Mode.ROOT if (input_allowed is None or input_allowed()) else Mode.ADVICE)
                cid_getter = getattr(self, "_conversation_id_getter", None)
                cid = str(cid_getter() or "") if callable(cid_getter) else ""
                spec = (gate.registry.get("desktop.click") if gate is not None and hasattr(gate, "registry") else None) or CapabilitySpec(
                    name="desktop.click", title_tr="Fare tıklaması", description_tr="Ham koordinat tıklaması",
                    category="desktop", risk=RiskLevel.MEDIUM, read_only=False, reversible=True, requires_approval_in_root=True,
                    input_schema={"type": "object"}, handler=lambda *a: {},
                )
                target_reader = getattr(self, "read_click_target", None)
                seen = target_reader("desktop.click", p) if callable(target_reader) else {}
                if isinstance(seen, dict) and seen.get("unreadable"):
                    return {"ok": False, "verified": False, "blocked_by_policy": True,
                            "error": "Tıklanacak ekran bölgesi okunamadığı için ham koordinat tıklaması engellendi.",
                            "summary": "Tıklanacak ekran bölgesi okunamadığı için ham koordinat tıklaması engellendi."}
                scope = eng.active_scope(cid, mode=mode) if cid else None
                dec = eng.authorize(AuthorizationRequest(
                    capability="desktop.click", params=dict(p), mode=mode, spec=spec,
                    conversation_id=cid, desktop_service=getattr(self, "_desktop_control", None),
                    origin=TrustBoundary.USER,
                    source="" if scope is not None else "user",
                    target_reader=(lambda *_a, **_k: seen) if isinstance(seen, dict) else None,
                ))
                if dec.outcome not in ("allow", "allow_direct_root"):
                    return {"ok": False, "verified": False, "blocked_by_policy": True,
                            "requires_approval": dec.requires_approval, "error": dec.user_reason_tr, "summary": dec.user_reason_tr}
            else:
                from .boundaries import _pressed_boundary, _seen_boundary
                try:
                    seen = self.read_click_target("desktop.click", p)
                except Exception:
                    seen = {"label": "", "editor": False, "unreadable": True}
                if isinstance(seen, dict) and seen.get("unreadable"):
                    return {"ok": False, "verified": False, "blocked_by_policy": True,
                            "error": "Tıklanacak ekran bölgesi okunamadığı için ham koordinat tıklaması engellendi.",
                            "summary": "Tıklanacak ekran bölgesi okunamadığı için ham koordinat tıklaması engellendi."}
                if isinstance(seen, dict) and seen and (_seen_boundary(seen, "") or _pressed_boundary({}, seen, "")) is not None and not getattr(_HERE, "click_authorized", False):
                    return {"ok": False, "verified": False, "blocked_by_policy": True, "requires_approval": True,
                            "error": "Ham koordinat tıklaması yetki kapısı onayı olmadan engellendi.",
                            "summary": "Ham koordinat tıklaması yetki kapısı onayı olmadan engellendi."}
        if "error" in p:
            return {"ok": False, "verified": False, "error": p["error"], "summary": p["error"],
                    "visible_text": self.visible_text(limit=1200, cancel_event=cancel)}
        res = self.portal_click(
            x=int(p["x"]), y=int(p["y"]), button=str(p.get("button", "left")), click_count=int(p.get("click_count", 1)),
            app_id=str(p.get("app_id", "")), window_id=int(p["window_id"]) if p.get("window_id") is not None else None,
            coordinate_space=str(p.get("coordinate_space", "logical")),
            expected_window_closed=bool(p.get("expected_window_closed", False)), capture_after=None, cancel_event=cancel,
            aimed=p.get("aimed"))
        return dict(res, clicked_text=str(p["target_text"])) if p.get("target_text") and res.get("ok") else res

    def _describe_places(self, places: list[list[int]]) -> str:
        """The same word at several places: the text around each one tells them apart."""
        lines = getattr(self, "_seen_lines", {})
        return "; ".join(f"{p} “{lines.get(tuple(p), '')}”" for p in places[:8])

    def _find_control_rect(self, window: dict[str, Any], name: str, cancel_event, exact: bool = False) -> list[int]:
        """Screen rectangle of the one visible control with this accessible name, or []."""
        wanted, bounds = " ".join(name.casefold().split()), window.get("bounds") or {}
        try:
            app_ref = self.atspi_bridge.find_application(
                str(window.get("app_id") or window.get("wm_class") or ""), cancel_event=cancel_event)
            if app_ref is None or not bounds:
                return []
            top = self.atspi_bridge.find_toplevel(app_ref, str(window.get("title") or ""), cancel_event=cancel_event)
            dx, dy = self.atspi_bridge.title_bar(top, (bounds["width"], bounds["height"])) if top else (0, 0)
            found = []
            for el in self.atspi_bridge.discover_for_app(top or app_ref, max_nodes=400, use_cache=False, cancel_event=cancel_event):
                label = " ".join(str(el.name or el.text or "").casefold().split())
                if label and (label == wanted or wanted in label):
                    ext = self.atspi_bridge.get_extents(el.bus_name, el.path, coord_type=1)
                    if ext and ext["width"] >= 4 and ext["height"] >= 4:
                        found.append((label != wanted, [int(bounds["x"] + dx + ext["x"]), int(bounds["y"] + dy + ext["y"]),
                                                        int(ext["width"]), int(ext["height"])]))
        except Exception:
            return []
        named = [rect for inexact, rect in found if not inexact] or ([] if exact else [rect for _i, rect in found])
        return named[0] if len({tuple(x) for x in named}) == 1 else []

    def wait_for_screen_change(
        self,
        *,
        timeout_ms: int = 2500,
        min_delta: float = 1.6,
        settle_ms: int = 100,
        return_crop: bool = True,
        region: list[int] | None = None,
        detail: str = "compact",
        cancel_event=None,
    ) -> dict[str, Any]:
        """Dynamic PipeWire visual change wait: returns immediately when the screen visibly updates
        and settles, eliminating blind fixed sleeps and redundant polling round-trips."""
        from .visual_perception import detect_changed_bbox, frames_visual_diff, inspect_region_from_frame
        from ..actions.portal import prepare_vision_image

        t0 = time.monotonic()
        portal = self.portal_session
        if ((self._screen_allowed is not None and not self._screen_allowed())
                or portal is None or not getattr(portal, "active", False)):
            return {
                "ok": False, "verified": False, "authorization_required": True,
                "error": "Etkin kullanıcı onaylı KDE ekran paylaşımı oturumu yok; ekran değişimi izlenemedi.",
                "summary": "Ekran değişimi beklenemedi: etkin KDE ekran paylaşımı yok.",
            }
        if return_crop and self._own_tab is not None and self._outside_task(
                (self.focused_window(cancel_event=cancel_event, fresh=True) or {}).get("window")):
            from .tab_ownership import OUTSIDE_TR
            return {"ok": False, "verified": True, "changed": False, "outside_task": True, "error": OUTSIDE_TR, "summary": OUTSIDE_TR}
        generation = getattr(portal, "generation", 0)

        def still_authorized():
            return (portal.active and not getattr(portal, "locked", False)
                    and getattr(portal, "generation", 0) == generation
                    and (self._screen_allowed is None or self._screen_allowed())
                    and not (cancel_event and cancel_event.is_set()))

        stream = self._change_stream() if self.native_windows else None
        fast_size = getattr(self.portal_input, "_stream_size", None) if stream is not None else None
        if stream is not None and fast_size and len(fast_size) == 2 and not (return_crop and region is not None):
            lw, lh = int(fast_size[0]), int(fast_size[1])
            if region is None or (
                    isinstance(region, list) and len(region) == 4 and all(type(v) is int for v in region)
                    and min(region[:2]) >= 0 and min(region[2:]) >= 1
                    and region[0] + region[2] <= lw and region[1] + region[3] <= lh):
                fast = self._wait_change_fast(
                    stream=stream, region=region, logical_size=(lw, lh),
                    min_delta=max(0.4, min(40.0, float(min_delta or 1.6))),
                    settle_s=1.5 if return_crop else max(0, min(600, int(settle_ms or 100))) / 1000.0,
                    quiet_s=self._VISUAL_QUIET_S if return_crop else 0.04,
                    deadline=t0 + max(120, min(8000, int(timeout_ms or 2500))) / 1000.0,
                    still_authorized=still_authorized, cancel_event=cancel_event)
                if fast is not None:
                    if fast.get("cancelled"):
                        return {"ok": False, "verified": False, "cancelled": True, "summary": "Ekran değişimi beklemesi iptal edildi."}
                    if fast.get("unauthorized") or not still_authorized():
                        return {"ok": False, "verified": False, "summary": "Paylaşım değişti veya izleme durduruldu."}
                    elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
                    changed = bool(fast["changed"])
                    shot = (self.capture_authorized_screen(detail=detail, screen_settled=True, auto_recover=False,
                                                           cancel_event=cancel_event) if return_crop else {})
                    picture = ({k: shot[k] for k in self._AFTER_IMAGE_KEYS if k in shot}
                               if shot.get("ok") and shot.get("image_data_url") else {})
                    if return_crop and not still_authorized():
                        return {"ok": False, "verified": False, "summary": "Paylaşım değişti veya izleme durduruldu."}
                    return {
                        **picture,
                        "ok": True, "verified": changed, "changed": changed, "elapsed_ms": elapsed_ms,
                        "samples": fast["samples"], "mean_pixel_delta": fast["delta"],
                        "changed_region": ({"changed": changed, "monitored_logical_region": list(region)}
                                           if region is not None else {"changed": changed}),
                        "crop_delivered": False, "frame_seq": fast["seq"], "backend": "pipewire_change_channel",
                        "detected_ms": fast.get("detected_ms"), "settled_ms": fast.get("settled_ms"),
                        "summary": (f"İzlenen alanda ekran değişimi algılandı ({elapsed_ms} ms). Değişim tek başına "
                                    "istenen işlemin gerçekleştiğini kanıtlamaz." if changed else
                                    f"İzlenen alanda {elapsed_ms} ms içinde görünür değişim olmadı.")
                                   + (" Güncel ekran bu yanıtta, yeniden yakalama gerekmez." if picture
                                      else " Kare alınamadı; ekranı ayrıca yakala." if return_crop else ""),
                    }

        # Baseline frame: reuse fresh cached frame if recent (<1.5s), else acquire current frame
        with self._lock:
            cached = dict(self._last_raw_frame) if isinstance(self._last_raw_frame, dict) else None
        if cached is not None and cached.get("generation", 0) == generation and (time.monotonic() - float(cached.get("ts_mono") or 0.0)) <= 1.5:
            base_raw = bytes(cached["raw_bytes"])
            base_seq = int(cached.get("seq") or 0)
            log_size = cached.get("logical_size")
            mon_pos = tuple(cached.get("monitor_pos") or (0, 0))
            focused_info = dict(cached.get("focused_window") or {})
        else:
            acq0 = self._acquire_authorized_raw_frame(fresh=False, wait_ms=0, cancel_event=cancel_event)
            if not acq0.get("ok"):
                return acq0
            base_raw = bytes(acq0["raw_bytes"])
            base_seq = int(acq0.get("frame_seq") or 0)
            log_size = acq0.get("logical_size")
            mon_pos = tuple(acq0.get("monitor_pos") or (0, 0))
            focused_info = dict(acq0.get("focused_info") or {})

        clamped_timeout = max(120, min(8000, int(timeout_ms or 2500)))
        clamped_delta = max(0.4, min(40.0, float(min_delta or 1.6)))
        clamped_settle = max(0, min(600, int(settle_ms or 100)))
        deadline = t0 + (clamped_timeout / 1000.0)

        if region is not None:
            if (not isinstance(region, list) or len(region) != 4 or not all(type(v) is int for v in region)
                    or not log_size or len(log_size) != 2 or min(region[:2]) < 0 or min(region[2:]) < 1
                    or region[0] + region[2] > log_size[0] or region[1] + region[3] > log_size[1]):
                return {"ok": False, "verified": False, "summary": "İzleme alanı ekran sınırları dışında."}
        if region is not None or getattr(self, "input_engine", "v1") in ("v2", "v3"):
            from .visual_perception import visual_comparator
            compare = visual_comparator(base_raw, region=region, logical_size=log_size)
        else:
            def compare(raw):
                return frames_visual_diff(base_raw, raw)

        changed = False
        latest_raw = base_raw
        latest_seq = base_seq
        latest_ts = time.monotonic()
        best_delta = 0.0
        samples = 0

        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                return {"ok": False, "verified": False, "cancelled": True, "summary": "Ekran değişimi beklemesi iptal edildi."}
            if not still_authorized():
                return {"ok": False, "verified": False, "summary": "Paylaşım değişti veya izleme durduruldu."}
            rem = max(0.02, deadline - time.monotonic())
            nxt = (
                portal.latest_frame(
                    max_age_s=0.6,
                    wait_after_seq=latest_seq if latest_seq > 0 else None,
                    wait_timeout_s=min(0.06, rem),
                    cancel=cancel_event,
                )
                if hasattr(portal, "latest_frame")
                else None
            )
            if nxt is None:
                if not self._sleep_cancelable(min(0.035, rem), cancel_event):
                    return {"ok": False, "verified": False, "cancelled": True, "summary": "Ekran değişimi beklemesi iptal edildi."}
                continue
            n_seq, n_ts, n_raw = nxt
            samples += 1
            if n_seq <= latest_seq:
                continue
            delta = compare(n_raw)
            latest_raw, latest_seq, latest_ts = n_raw, n_seq, n_ts
            if delta >= clamped_delta:
                changed = True
                best_delta = delta
                if clamped_settle > 0 and time.monotonic() < deadline:
                    if not self._sleep_cancelable(min(clamped_settle / 1000.0, max(0.0, deadline - time.monotonic())), cancel_event):
                        return {"ok": False, "verified": False, "cancelled": True, "summary": "Ekran değişimi beklemesi iptal edildi."}
                    if hasattr(portal, "latest_frame"):
                        settled_fr = portal.latest_frame(max_age_s=0.5, wait_after_seq=None, wait_timeout_s=0.05, cancel=cancel_event)
                        if settled_fr is not None:
                            latest_seq, latest_ts, latest_raw = settled_fr
                            settled_delta = compare(latest_raw)
                            if region is not None and settled_delta < clamped_delta:
                                changed = False
                                best_delta = 0.0
                                continue
                            best_delta = max(best_delta, settled_delta)
                break

        if not still_authorized():
            return {"ok": False, "verified": False, "summary": "Paylaşım değişti veya izleme durduruldu."}
        if latest_raw is not None:
            latest_raw = self._outside_now(latest_raw, log_size, mon_pos, cancel_event=cancel_event)
            if latest_raw is None:
                from .tab_ownership import OUTSIDE_TR
                return {"ok": False, "verified": True, "changed": changed, "outside_task": True, "error": OUTSIDE_TR, "summary": OUTSIDE_TR}
        elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
        changed_region: dict[str, Any] = {"changed": changed}
        out_img_url = ""
        img_w = 0
        img_h = 0
        crop_used = False
        if region is not None:
            # A scoped wait reports the monitored area only, never an unrelated full-frame crop.
            changed_region["monitored_logical_region"] = list(region)
        elif changed:
            bb = detect_changed_bbox(base_raw, latest_raw, pad_px=24)
            if isinstance(bb, dict) and bb.get("changed"):
                orig = bb.get("original_size") or [1, 1]
                area_ratio = round((int(bb["width"]) * int(bb["height"])) / float(max(1, int(orig[0]) * int(orig[1]))), 3)
                changed_region = {**bb, "area_ratio": area_ratio}
            given = self._for_model(latest_raw, log_size, mon_pos, cancel_event=cancel_event) if return_crop else latest_raw
            if return_crop and changed_region.get("changed") and float(changed_region.get("area_ratio", 1.0)) <= 0.35:
                try:
                    crop_res = inspect_region_from_frame(
                        given,
                        region={
                            "x": float(changed_region["x"]),
                            "y": float(changed_region["y"]),
                            "width": float(changed_region["width"]),
                            "height": float(changed_region["height"]),
                        },
                        coordinate_space="original",
                        logical_size=log_size,
                        monitor_position=mon_pos,
                        zoom=1.25,
                        enhance="none",
                    )
                    if isinstance(crop_res, dict) and (crop_res.get("image_data_url") or crop_res.get("data_url")):
                        out_img_url = str(crop_res.get("image_data_url") or crop_res.get("data_url"))
                        img_w = int(crop_res.get("width") or 0)
                        img_h = int(crop_res.get("height") or 0)
                        crop_used = True
                except Exception:
                    pass
            if return_crop and not out_img_url:
                try:
                    prep = prepare_vision_image(given, detail=detail)
                    out_img_url = str(prep.get("data_url") or "")
                    img_w = int(prep.get("width") or 0)
                    img_h = int(prep.get("height") or 0)
                except Exception:
                    pass
            if not still_authorized():
                return {"ok": False, "verified": False, "summary": "Paylaşım değişti veya izleme durduruldu."}
            self.cache_raw_frame(
                latest_raw,
                seq=latest_seq,
                ts_mono=latest_ts,
                generation=int(getattr(portal, "generation", 0) or 0),
                logical_size=log_size,
                monitor_pos=mon_pos,
                overview_size=(img_w, img_h) if img_w and img_h else None,
                focused_window=focused_info,
            )

        res: dict[str, Any] = {
            "ok": True,
            "verified": bool(changed),
            "changed": bool(changed),
            "elapsed_ms": elapsed_ms,
            "samples": samples,
            "mean_pixel_delta": round(best_delta, 2),
            "changed_region": changed_region,
            "crop_delivered": crop_used,
            "frame_seq": latest_seq,
            "summary": (
                f"Ekran değişimi {elapsed_ms} ms içinde algılandı (delta={round(best_delta, 2)}"
                + (f", değişen bölge={changed_region.get('width')}×{changed_region.get('height')}" if changed_region.get("width") else "")
                + ")."
                if changed
                else f"{elapsed_ms} ms içinde anlamlı ekran değişimi algılanmadı (delta={round(best_delta, 2)})."
            ),
        }
        if out_img_url:
            res["image_data_url"] = out_img_url
            res["width"] = img_w
            res["height"] = img_h
        return res

    _VISUAL_WORK_WINDOW_S = 90.0
    _VISUAL_QUIET_S = 0.25  # a page that starts loading right after the click repaints within this gap
    _AFTER_IMAGE_KEYS = ("image_data_url", "fresh_image", "width", "height", "image_to_logical_scale", "monitor_position",
                         "frame_changed_vs_previous")

    def _settle_after_input(self, cancel_event=None) -> bool | None:
        """Wait for the visible reaction to the input just sent, then for the screen to come to rest.

        True: it reacted. False: nothing visible happened in the detection time (the reaction may still come).
        None: no change channel; the caller then uses the slower stable-frame capture."""
        stream = self._change_stream() if self.native_windows else None
        if stream is None:
            return None
        portal, now = self.portal_session, time.monotonic()
        generation = getattr(portal, "generation", 0)
        common = dict(stream=stream, region=None, logical_size=None, min_delta=1.6, quiet_s=self._VISUAL_QUIET_S,
                      still_authorized=lambda: portal.active and getattr(portal, "generation", 0) == generation,
                      cancel_event=cancel_event)
        got = self._wait_change_fast(settle_s=1.5, deadline=now + 0.35, settle_past_deadline=True, **common)
        if got is None or got.get("cancelled") or got.get("unauthorized"):
            return None
        return bool(got["changed"])

    def with_opened_page(self, res, *, cancel_event=None):
        """Attach the page that was just opened, when the screen is already shared; never asks for that permission."""
        if not getattr(self.portal_session, "active", False):
            return res
        return self._with_after_image(res, None, settle_s=0.4, cancel_event=cancel_event, still=(
            "Açılan sayfa bu yanıtta; ayrıca pencere durumu, paylaşım durumu veya ekran karesi isteme."))

    def _with_after_image(self, res, capture_after, *, settle_s, cancel_event=None, still="", reacted: Any = "ask"):
        """Attach the resulting screen to an input's answer so the model needs no extra turn to look at it.

        capture_after None = in the form the model works with. The words with their places are enough where there are
        words: a picture of the same screen costs more than all of them and slows every later turn. It is added while
        the model works from pictures (it asked for one just now), and where the screen changed without new words.
        A picture goes through the normal capture, so image coordinates of the next click map to exactly this one.
        still: a page was opened. reacted: what a caller that already waited for the screen saw."""
        if not isinstance(res, dict) or not res.get("ok") or res.get("cancelled") or res.get("image_data_url"):
            return res
        now = time.monotonic()
        picture = capture_after
        if capture_after is None:
            picture = bool(self._last_capture_mono) and now - self._last_capture_mono < self._VISUAL_WORK_WINDOW_S
            if not picture and not still and not (self._text_given and now - self._text_given < self._VISUAL_WORK_WINDOW_S):
                return res
        elif not capture_after:
            return res
        if reacted == "ask":
            reacted = self._settle_after_input(cancel_event)
        if reacted is None and not self._sleep_cancelable(settle_s, cancel_event):
            return res
        shot, lines = {}, []
        if not picture:
            lines = self.visible_text(only_new=not still, limit=2200 if still else 1400, cancel_event=cancel_event)
            picture = len(lines) < 6 if still else (not lines and reacted is not False)
        if picture:
            looked = self._last_capture_mono
            shot = self.capture_authorized_screen(
                auto_recover=False, cancel_event=cancel_event,
                **({"fresh": True, "wait_for_stable": True} if reacted is None else {"screen_settled": True}))
            if capture_after is None and lines:
                self._last_capture_mono = looked  # an extra, not the way the model works
            if not (shot.get("ok") and shot.get("image_data_url") and shot.get("fresh_image")):
                shot = {}
        if not shot and not lines and reacted is not False:
            return res
        out = dict(res, **{k: shot[k] for k in self._AFTER_IMAGE_KEYS if k in shot})
        # First, because runtimes cut a summary at 200 characters.
        done = str(res.get("summary") or "").replace("Uygulama sonucunu yeniden oku/doğrula.", "Sonucu bu yanıttan doğrula.")
        lead = still or ("Ekranda henüz görünür tepki yok. Tepki bekliyorsan wait_for_change kullan."
                if reacted is False else
                "Sonraki ekran bu yanıtta, yeniden yakalama gerekmez (son adımsa sonucu ayrıca oku).")
        lines = lines or self.visible_text(only_new=not still, limit=2200 if still else 1400, cancel_event=cancel_event)
        if lines:
            out["visible_text" if still else "new_text"] = lines
        out["summary"] = f"{lead} {done}".strip()
        return out

    def portal_click(self, *, x: int, y: int, button="left", click_count=1, app_id="",
                     window_id: int | None = None,
                     coordinate_space: str = "logical",
                     expected_observation_epoch=None, expected_window_fingerprint="",
                     expected_window_closed=False, verify_post_focus: bool = True,
                     capture_after: bool | None = False, cancel_event=None, aimed=None):
        """aimed: (rectangle, reading) of a target found on the screen; False: the caller changed the screen itself."""
        eff_app = self._resolve_target_app(app_id)

        def moved_on():
            if aimed is False:
                return ""
            lx, ly = self._to_logical_xy(x, y, coordinate_space)
            left, top = getattr(self.portal_input, "_stream_position", None) or (0, 0)
            why = self._stale_target(aimed, lx + int(left), ly + int(top))
            return {"error": why, "stale_target": True, "safe_alternatives": ["desktop.click", "desktop.get_app_state"]} if why else ""

        def _checked_focus(expected_wid=None):
            if expected_wid is not None:
                return self.focused_target(eff_app, fresh=True, window_id=expected_wid) or {}
            return self.focused_target(eff_app, fresh=True) or {}

        def _point_in_window(win: dict[str, Any], lx: int, ly: int, portal) -> bool:
            bounds = win.get("geometry") or win.get("bounds")
            if not isinstance(bounds, dict):
                return False
            left, top, width, height = (bounds.get(k) for k in ("x", "y", "width", "height"))
            if not all(type(n) in (int, float) for n in (left, top, width, height)):
                return False
            if width <= 0 or height <= 0:
                return False
            pos = getattr(portal, "_stream_position", None) or (0, 0)
            gx, gy = lx + pos[0], ly + pos[1]
            return left <= gx < left + width and top <= gy < top + height

        # Single clicks have synchronous Portal replies and independent result verification.
        # Keep hold time and multi-click pacing. Only omit the trailing idle delays.
        fast_single = getattr(self, "input_engine", "v1") in ("v2", "v3") and click_count == 1 and not expected_window_closed

        def click(portal):
            target = _checked_focus(window_id)
            target_wid = window_id if window_id is not None else target.get("window_id")
            if not target_wid:
                raise PolicyError("Tıklanacak pencerenin kimliği doğrulanamadı.")
            lx, ly = self._to_logical_xy(x, y, coordinate_space)
            if not _point_in_window(target, lx, ly, portal):
                raise PolicyError("Fare hareketinden önce hedef pencerenin konumu doğrulanamadı.")
            portal.move_pointer_absolute(lx, ly, target_app=eff_app, verified_window=target,
                                         **({"settle": False} if self.native_windows else {}))
            for _ in range(click_count):
                if cancel_event and cancel_event.is_set():
                    raise PolicyError("Tıklama iptal edildi.")
                # Fresh KWin focus + geometry verification right before EVERY mouse button press:
                # catches FocusFollowsMouse switches, popups, or window disappearance during motion.
                live_win = _checked_focus(target_wid)
                if not live_win or not _point_in_window(live_win, lx, ly, portal):
                    raise PolicyError(
                        "Tıklama öncesi pencere odağı veya konumu değişti; yanlış pencereye tıklanması engellendi."
                    )
                self._note_click(live_win, ly + (getattr(portal, "_stream_position", None) or (0, 0))[1])
                portal.click_pointer(
                    button, target_app=eff_app, window_id=target_wid, point=(lx, ly), verified_window=live_win,
                    **({"settle": False} if fast_single else {}),
                )
            if not fast_single:
                time.sleep(0.02)
            result = {
                "ok": True,
                "verified": False,
                "backend": "kde_remotedesktop",
                "clicked_logical_x": lx,
                "clicked_logical_y": ly,
                "input_dispatched": True,
                "button": button,
                "click_count": click_count,
                "summary": f"Fiziksel fare tıklaması gönderildi ({button} ×{click_count} @ mantıksal {lx},{ly}, uygulama={eff_app}). Uygulama sonucunu yeniden oku/doğrula.",
            }
            if expected_window_closed:
                remains = None
                for _ in range(4):
                    if cancel_event and cancel_event.is_set():
                        break
                    ok, windows = self._list_windows_raw(cancel_event=cancel_event)
                    if ok and isinstance(windows, list):
                        remains = any(w.get("window_id") == target_wid for w in windows)
                        if not remains:
                            return dict(result, verified=True, window_closed=True, window_id=target_wid,
                                        summary=result["summary"].split(" Uygulama sonucunu", 1)[0]
                                        + " Hedef pencere KWin listesinden kalktı.")
                    time.sleep(.02 if self.native_windows else .07)
                message = ("Tıklama gönderildi ancak hedef pencere KWin listesinde duruyor."
                           if remains else "Tıklama gönderildi ancak pencerenin kapandığı doğrulanamadı.")
                return dict(result, ok=False, postcondition_failed=True, expected_window_close=True,
                            window_id=target_wid, summary=message, error=message)
            # Post-click side-effect guard: detect unexpected focus jump to another app
            if verify_post_focus:
                try:
                    fw = self._focus_after_input(cancel_event)
                    if fw:
                        post_wid = fw.get("window_id")
                        post_app = str(fw.get("app_id") or fw.get("wm_class") or "").strip()
                        post_title = str(fw.get("title") or "").strip()
                        same_app = (
                            not post_app
                            or not eff_app
                            or post_app.lower() == eff_app.lower()
                            or eff_app.lower() in post_app.lower()
                            or post_app.lower() in eff_app.lower()
                        )
                        if post_wid and post_wid != target_wid and not same_app:
                            warn = (
                                f"Tıklama sonrası odak beklenmedik biçimde '{post_app}' penceresine geçti"
                                f"{f' ({post_title})' if post_title else ''}; yanlış bağlantıya/öğeye tıklanmış olabilir. "
                                "Yan etkiyi kontrol etmeden işlemi başarılı sayma."
                            )
                            result["unexpected_focus_change"] = True
                            result["side_effect_app"] = post_app
                            result["side_effect_window_title"] = post_title
                            result["side_effect_warning"] = warn
                            result["summary"] = f"{result['summary']} UYARI: {warn}"
                        else:
                            pre_title = str(target.get("title") or "").strip()
                            if post_title and pre_title and post_title != pre_title:
                                result["state_changed"] = True
                                result["title_before"] = pre_title[:120]
                                result["title_after"] = post_title[:120]
                            result["focus_verified"] = True
                            if post_wid and post_wid != target_wid:
                                # Another window of the app took over: was the clicked one closed by this click?
                                listed, windows = self._list_windows_raw(cancel_event=cancel_event)
                                if listed and windows and all(w.get("window_id") != target_wid for w in windows):
                                    result.update(verified=True, window_closed=True, window_id=target_wid)
                                    result["summary"] += " Tıklanan pencere kapandı (KWin listesinde yok)."
                except Exception:
                    pass
            return result
        res = self._run_portal_input(
            click, app_id=eff_app, window_id=window_id, cancel_event=cancel_event, coordinates=True,
            expected_epoch=expected_observation_epoch, expected_fingerprint=expected_window_fingerprint, precheck=moved_on,
        )
        return self._with_after_image(res, capture_after, settle_s=0.25, cancel_event=cancel_event)

    def portal_hover(
        self,
        *,
        x: int,
        y: int,
        wait_ms: int = 450,
        capture_change: bool = True,
        run_ocr: bool = False,
        app_id: str = "",
        window_id: int | None = None,
        coordinate_space: str = "logical",
        progress_tr: str = "",
        cancel_event=None,
    ) -> dict[str, Any]:
        """Move pointer to (x, y) without clicking and optionally capture any hover tooltip/popover."""
        from .visual_perception import detect_changed_bbox, inspect_region_from_frame

        eff_app = self._resolve_target_app(app_id)
        wait_clamped = max(100, min(2500, int(wait_ms or 450)))

        before_raw: bytes | None = None
        before_seq = 0
        if capture_change:
            with self._lock:
                cached = dict(self._last_raw_frame) if isinstance(self._last_raw_frame, dict) else None
            if cached is not None and (time.monotonic() - float(cached.get("ts_mono") or 0.0)) <= 1.5:
                before_raw = cached.get("raw_bytes")
                before_seq = int(cached.get("seq") or 0)
            else:
                pre = self._acquire_authorized_raw_frame(fresh=False, wait_ms=0, cancel_event=cancel_event)
                if pre.get("ok"):
                    before_raw = pre.get("raw_bytes")
                    before_seq = int(pre.get("frame_seq") or 0)

        def hover(portal):
            lx, ly = self._to_logical_xy(x, y, coordinate_space)
            portal.move_pointer_absolute(lx, ly, target_app=eff_app)
            if not self._sleep_cancelable(wait_clamped / 1000.0, cancel_event):
                raise PolicyError("Üzerine gelme (hover) beklemesi iptal edildi.")
            return {
                "ok": True,
                "verified": True,
                "backend": "kde_remotedesktop",
                "hover_logical_x": lx,
                "hover_logical_y": ly,
                "wait_ms": wait_clamped,
            }

        moved = self._run_portal_input(
            hover,
            app_id=eff_app, window_id=window_id,
            cancel_event=cancel_event,
            coordinates=True,
        )
        if not moved.get("ok"):
            return moved

        lx = int(moved.get("hover_logical_x", x))
        ly = int(moved.get("hover_logical_y", y))
        out: dict[str, Any] = {
            **moved,
            "hover_changed": False,
            "ocr_backend": "none",
            "ocr_duration_ms": 0,
            "progress_tr": str(progress_tr or "").strip(),
            "summary": f"Fare imleci mantıksal ({lx},{ly}) konumuna taşındı ({wait_clamped} ms beklendi, uygulama={eff_app}).",
        }
        if not capture_change:
            return out

        after = self._acquire_authorized_raw_frame(
            fresh=True,
            wait_ms=0,
            wait_after_seq=before_seq if before_seq > 0 else None,
            cancel_event=cancel_event,
        )
        if not after.get("ok"):
            return out
        first_focus = after.get("focused_info") or {}
        if not self.focused_target(eff_app, window_id=first_focus.get("window_id")):
            return {**out, "ok": False, "verified": False, "summary": "Önizleme hedefi artık odakta değil."}
        after_raw = after["raw_bytes"]
        log_size = after.get("logical_size")
        mon_pos = after.get("monitor_pos") or (0, 0)
        focused_info = after.get("focused_info") or {}
        self.cache_raw_frame(
            after_raw,
            seq=after["frame_seq"],
            ts_mono=after["frame_ts"],
            generation=after["generation"],
            logical_size=log_size,
            monitor_pos=mon_pos,
            focused_window=focused_info,
        )
        out["frame_seq"] = after["frame_seq"]

        if before_raw is None:
            return out

        # Map logical anchor to full-res frame pixel coords for local change search
        anchor_px: tuple[int, int] | None = None
        if log_size and log_size[0] > 0 and log_size[1] > 0:
            anchor_px = (max(0, lx - int(mon_pos[0])), max(0, ly - int(mon_pos[1])))

        diff_box = detect_changed_bbox(
            before_raw,
            after_raw,
            threshold=18,
            pad_px=24,
            anchor_xy=anchor_px, logical_size=log_size,
            max_radius_px=560,
        )
        late_ms = _HOVER_SETTLE_MS - wait_clamped
        # A row highlight, underline or cursor is often the first change, before the card.
        small_change = (int(diff_box.get("height", 0)) <= 90
                        or int(diff_box.get("width", 0)) <= 90)
        if small_change and late_ms >= 150:
            # Many toolkits open hover cards/tooltips after a delay (≈0.5–1.5 s): look once more before
            # reporting "nothing appeared", so a short default wait does not hide the information.
            if self._sleep_cancelable(late_ms / 1000.0, cancel_event):
                late = self._acquire_authorized_raw_frame(
                    fresh=True, wait_ms=0, wait_after_seq=int(after.get("frame_seq") or 0) or None,
                    cancel_event=cancel_event)
                if late.get("ok"):
                    if not self.focused_target(eff_app, window_id=first_focus.get("window_id")):
                        return {**out, "ok": False, "verified": False, "summary": "Önizleme sırasında hedef değişti."}
                    if (late.get("generation") != after.get("generation")
                            or late.get("logical_size") != log_size
                            or (late.get("monitor_pos") or (0, 0)) != mon_pos):
                        return {**out, "verified": False, "summary": "Ekran değişti. Hedefi yeniden doğrula."}
                    late_box = detect_changed_bbox(before_raw, late["raw_bytes"], threshold=18, pad_px=24,
                                                   anchor_xy=anchor_px, logical_size=log_size, max_radius_px=560)
                    after_raw = late["raw_bytes"]
                    out["frame_seq"] = late["frame_seq"]
                    out["wait_ms"] = _HOVER_SETTLE_MS
                    wait_clamped = _HOVER_SETTLE_MS
                    self.cache_raw_frame(after_raw, seq=late["frame_seq"], ts_mono=late["frame_ts"],
                                         generation=late["generation"], logical_size=log_size,
                                         monitor_pos=mon_pos, focused_window=late.get("focused_info") or {})
                    diff_box = late_box
            else:
                raise PolicyError("Üzerine gelme beklemesi iptal edildi.")
        if not diff_box.get("changed"):
            out["summary"] = (
                f"Fare ({lx},{ly}) konumuna taşındı ({wait_clamped} ms beklendi) ancak anlamlı bir "
                f"açılır önizleme/değişim algılanmadı (uygulama={eff_app})."
            )
            return out

        bx, by, bw, bh = int(diff_box["x"]), int(diff_box["y"]), int(diff_box["width"]), int(diff_box["height"])
        auto_zoom = 1.6 if max(bw, bh) < 420 else 1.0
        inspected = inspect_region_from_frame(
            self._for_model(after_raw, log_size, mon_pos, cancel_event=cancel_event),
            region={"x": bx, "y": by, "width": bw, "height": bh},
            coordinate_space="original_px",
            logical_size=log_size,
            monitor_position=mon_pos,
            zoom=auto_zoom,
            enhance="auto",
        )
        if inspected.get("crop_to_logical_transform"):
            self._last_crop_transform = inspected["crop_to_logical_transform"]
        ocr_backend = "none"
        ocr_duration_ms = 0
        ocr_text = ""
        ocr_preview = ""
        ocr_png = inspected.get("_ocr_png") or inspected.get("crop_png")
        if run_ocr and ocr_png:
            from .visual_perception import verify_crop_with_ocr
            ver = verify_crop_with_ocr(
                ocr_png,
                alt_png=inspected.get("_ocr_alt_png") or inspected.get("alt_crop_png"),
                cross_check=False,
                transform=inspected.get("crop_to_logical_transform"),
            )
            ocr_backend = str(ver.get("backend") or "none")
            ocr_duration_ms = int(ver.get("duration_ms") or 0)
            ocr_text = str(ver.get("text") or "")
            ocr_preview = str(ver.get("raw_preview") or "").strip()
        out.update({
            "hover_changed": True,
            "changed_bbox_px": [bx, by, bw, bh],
            "changed_pixels_est": diff_box.get("changed_pixels_est", 0),
            "image_data_url": inspected.get("data_url", ""),
            "width": inspected.get("width"),
            "height": inspected.get("height"),
            "magnification": inspected.get("magnification") or inspected.get("effective_zoom"),
            "image_bytes": inspected.get("bytes"),
            "image_format": inspected.get("format"),
            "prep_ms": inspected.get("prep_ms"),
            "ocr_backend": ocr_backend,
            "ocr_duration_ms": ocr_duration_ms,
            "ocr_text": ocr_text,
            "crop_to_logical_transform": inspected.get("crop_to_logical_transform"),
        })
        out["summary"] = (
            f"Fare ({lx},{ly}) üzerine getirildi ({wait_clamped} ms); açılır önizleme/değişim bölgesi "
            f"algılandı ve kırpıldı ({bw}×{bh} px → {inspected.get('width')}×{inspected.get('height')}, "
            f"{int(inspected.get('bytes') or 0) // 1024} KB, hazırlama={inspected.get('prep_ms')} ms)."
            + (f"\nOCR: {ocr_preview[:240]}" if ocr_preview else "")
        )
        return out

    @staticmethod
    def _estimate_scroll_displacement(
        before_raw: bytes,
        after_raw: bytes,
        *,
        bounds: dict[str, Any] | None = None,
        screen_size: tuple[int, int] | None = None,
        monitor_position: tuple[int, int] = (0, 0),
        pointer: tuple[int, int] | None = None,
        direction: str = "down",
    ) -> dict[str, Any]:
        """Measure actual vertical page displacement inside the target window crop (immune to in-place animations).

        Uses downsampled 2D block SAD across vertical shifts within the scrollable interior crop
        (excluding browser header/tabs and bottom taskbar). An auto-playing video thumbnail or cursor
        blink stays centered at shift=0, whereas true scrolling produces a strong coherent shift.
        """
        try:
            import io
            from PIL import Image
            img_a = Image.open(io.BytesIO(before_raw)).convert("L")
            img_b = Image.open(io.BytesIO(after_raw)).convert("L")
            iw, ih = img_a.size
            if img_b.size != (iw, ih) or iw < 64 or ih < 64:
                return {"verified": False, "shift_px": 0, "viewport_fraction": 0.0}
            # Crop target window interior when bounds are known; otherwise center 70% of screen
            if bounds and screen_size and screen_size[0] > 0 and screen_size[1] > 0:
                sx = iw / float(screen_size[0])
                sy = ih / float(screen_size[1])
                left = bounds.get("x", 0) - monitor_position[0]
                top = bounds.get("y", 0) - monitor_position[1]
                width = bounds.get("width", screen_size[0])
                x0 = max(0, int((left + 40) * sx))
                y0 = max(0, int((top + 135) * sy))
                x1 = min(iw, int((left + width - 40) * sx))
                y1 = min(ih, int((top + bounds.get("height", screen_size[1]) - 45) * sy))
                if pointer is not None:
                    radius = max(160, width * 0.26)
                    px0 = max(x0, int((pointer[0] - radius) * sx))
                    px1 = min(x1, int((pointer[0] + radius) * sx))
                    if px1 - px0 >= 80:
                        x0, x1 = px0, px1
                if (x1 - x0) >= 80 and (y1 - y0) >= 80:
                    img_a = img_a.crop((x0, y0, x1, y1))
                    img_b = img_b.crop((x0, y0, x1, y1))
            else:
                img_a = img_a.crop((int(iw * 0.12), int(ih * 0.15), int(iw * 0.88), int(ih * 0.90)))
                img_b = img_b.crop((int(iw * 0.12), int(ih * 0.15), int(iw * 0.88), int(ih * 0.90)))
            crop_h_px = img_a.size[1]
            # Compact 64x140 grid -> fast (<4ms) and captures fine vertical layout displacement
            gw, gh = 64, 140
            a = img_a.resize((gw, gh), Image.Resampling.BILINEAR).tobytes()
            b = img_b.resize((gw, gh), Image.Resampling.BILINEAR).tobytes()
            rows_a = [a[r * gw:(r + 1) * gw] for r in range(gh)]
            rows_b = [b[r * gw:(r + 1) * gw] for r in range(gh)]

            def _sad_for_shift(shift: int) -> float:
                # Scrolling DOWN moves page content UP on screen: row r in after matches row (r + shift) in before
                if shift >= 0:
                    overlap = gh - shift
                    if overlap < 24:
                        return 999.0
                    total = 0
                    for r in range(overlap):
                        ra = rows_a[r + shift]
                        rb = rows_b[r]
                        for c in range(0, gw, 2):
                            total += abs(ra[c] - rb[c])
                    return total / float(overlap * (gw // 2))
                s = -shift
                overlap = gh - s
                if overlap < 24:
                    return 999.0
                total = 0
                for r in range(overlap):
                    ra = rows_a[r]
                    rb = rows_b[r + s]
                    for c in range(0, gw, 2):
                        total += abs(ra[c] - rb[c])
                return total / float(overlap * (gw // 2))

            sad0 = _sad_for_shift(0)
            max_shift = int(gh * 0.72)
            # Search in the requested scroll direction first (positive for down, negative for up)
            candidates = range(2, max_shift + 1, 2) if direction == "down" else range(-2, -(max_shift + 1), -2)
            best_s = 0
            best_sad = sad0
            for s in candidates:
                val = _sad_for_shift(s)
                if val < best_sad:
                    best_sad = val
                    best_s = s
            # Refine +/- 1 row around best match
            if best_s != 0:
                for ds in (-1, 1):
                    cand = best_s + ds
                    if 1 <= abs(cand) <= max_shift:
                        val = _sad_for_shift(cand)
                        if val < best_sad:
                            best_sad = val
                            best_s = cand
            improvement = (sad0 - best_sad) / max(1.0, sad0) if sad0 > 0.5 else 0.0
            frac = abs(best_s) / float(gh)
            est_px = int(round(frac * crop_h_px))
            verified = bool(abs(best_s) >= 2 and sad0 >= 3.0 and improvement >= 0.16)
            return {
                "verified": verified,
                "shift_px": est_px if verified else 0,
                "viewport_fraction": round(frac, 3) if verified else 0.0,
                "sad_zero": round(sad0, 2),
                "sad_best": round(best_sad, 2),
                "improvement": round(improvement, 3),
            }
        except Exception:
            return {"verified": False, "shift_px": 0, "viewport_fraction": 0.0}

    def _grab_live_frame_raw(self, *, wait_after_seq: int | None = None, cancel_event=None) -> tuple[int, bytes | None]:
        """Fast local frame grab from shared continuous PipeWire buffer; never spawns a competing 2nd consumer."""
        portal = self.portal_session
        if portal is None or not getattr(portal, "active", False):
            return 0, None
        live_stream = getattr(portal, "_live_stream", None)
        if hasattr(portal, "latest_frame"):
            live = portal.latest_frame(max_age_s=0.9, wait_after_seq=wait_after_seq, wait_timeout_s=0.32, cancel=cancel_event)
            if live is not None:
                return int(live[0]), live[2]
            # Statik ekranda veya sayfa sonunda wait_after_seq zaman aşımına uğrarsa 2. tüketici açmak yerine
            # paylaşılan tampondaki son geçerli kareyi oku.
            if wait_after_seq is not None and not (cancel_event and cancel_event.is_set()):
                live = portal.latest_frame(max_age_s=3.5, wait_after_seq=None, wait_timeout_s=0.15, cancel=cancel_event)
                if live is not None:
                    return int(live[0]), live[2]
        # Canlı akış hâlâ etkin/tüketici tutuyorsa scroll/hızlı gözlem döngüsünde asla 2. PipeWireFrameReader.read() açma.
        if live_stream is not None and (getattr(live_stream, "running", False) or getattr(live_stream, "has_active_consumer", False)):
            return 0, None
        # Fallback to one-shot read only when no continuous stream consumer is active (guarded).
        try:
            raw, acquired = self._read_oneshot_frame_guarded(portal, cancel_event=cancel_event, timeout=1.0)
            if acquired and raw is not None:
                return 0, raw
        except Exception:
            pass
        return 0, None

    def portal_scroll(
        self,
        *,
        direction: str,
        x=None,
        y=None,
        pages: int = 1,
        steps: int | None = None,
        intensity: str = "normal",
        browse_seconds: float = 0.0,
        app_id: str = "",
        window_id: int | None = None,
        coordinate_space: str = "logical",
        capture_after: bool | None = False,
        cancel_event=None,
    ):
        eff_app = app_id or self._last_scroll_app or self._last_target_app
        def scroll(portal):
            from ..actions.screen_watch import different as frames_different
            t_start = time.monotonic()
            win = self.focused_target(eff_app)
            bounds = (win.get("bounds") or win.get("geometry") or {}) if isinstance(win, dict) else {}
            tx, ty = x, y
            if tx is not None and ty is not None:
                tx, ty = self._to_logical_xy(int(tx), int(ty), coordinate_space)
            elif all(isinstance(bounds.get(k), (int, float)) for k in ("x", "y", "width", "height")):
                pos = getattr(portal, "_stream_position", None) or (0, 0)
                tx = int(bounds["x"] + bounds["width"] * 0.50 - pos[0])
                ty = int(bounds["y"] + bounds["height"] * 0.55 - pos[1])
            if tx is not None and ty is not None and getattr(portal, "_shared_session", False):
                portal.move_pointer_absolute(tx, ty, target_app=eff_app)

            self._last_scroll_app = eff_app
            app_key = (eff_app or "default").casefold()
            mode_clean = str(intensity or "normal").strip().lower()
            sign = -1 if direction in ("up", "left") else 1
            axis = int(direction in ("left", "right"))
            log_size = getattr(portal, "_stream_size", None)
            monitor_position = getattr(portal, "_stream_position", None) or (0, 0)
            pointer = (tx, ty) if tx is not None and ty is not None else None

            # Continuous controlled browsing mode (e.g. "yavaş yavaş aşağı in videolara bakıyorum")
            # Bounded safely (max 12s), adapts tick/cadence to intensity, and polls cancel_event every 40ms so "dur" stops promptly!
            if mode_clean == "browse" or float(browse_seconds or 0.0) > 0.0:
                dur = max(1.0, min(12.0, float(browse_seconds or 6.0)))
                end_at = time.monotonic() + dur
                cadence_map = {
                    "small": (2, 0.55),
                    "slow": (2, 0.55),
                    "browse": (4, 0.45),
                    "normal": (4, 0.45),
                    "fast": (8, 0.30),
                    "very_fast": (12, 0.22),
                }
                burst_ticks, pause_s = cadence_map.get(mode_clean, (4, 0.45))
                before_seq_b, before_raw_b = self._grab_live_frame_raw(cancel_event=cancel_event)
                total_ticks = 0
                cancelled_mid = False
                while time.monotonic() < end_at:
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled_mid = True
                        break
                    sent = portal.scroll_pointer(burst_ticks * sign, axis=axis, target_app=eff_app, cancel_event=cancel_event)
                    total_ticks += int(sent if isinstance(sent, int) else burst_ticks)
                    # Wait pause_s in 40ms slices so voice/button "dur" interrupts immediately
                    step_deadline = time.monotonic() + pause_s
                    while time.monotonic() < step_deadline:
                        if cancel_event is not None and cancel_event.is_set():
                            cancelled_mid = True
                            break
                        time.sleep(0.04)
                    if cancelled_mid:
                        break
                _, after_raw = self._grab_live_frame_raw(
                    wait_after_seq=before_seq_b if before_seq_b > 0 else None,
                    cancel_event=cancel_event,
                )
                browse_disp = (
                    self._estimate_scroll_displacement(before_raw_b, after_raw, bounds=bounds, screen_size=log_size,
                                                       monitor_position=monitor_position, pointer=pointer, direction=direction)
                    if (before_raw_b is not None and after_raw is not None and direction in ("down", "up"))
                    else {"verified": False, "shift_px": 0, "viewport_fraction": 0.0}
                )
                out = {
                    "ok": True,
                    "verified": bool(browse_disp.get("verified")),
                    "displacement_verified": bool(browse_disp.get("verified")),
                    "estimated_displacement_px": int(browse_disp.get("shift_px", 0)),
                    "viewport_fraction": float(browse_disp.get("viewport_fraction", 0.0)),
                    "backend": "kde_remotedesktop",
                    "mode": "browse",
                    "intensity": mode_clean,
                    "direction": direction,
                    "ticks_sent": total_ticks,
                    "cancelled": cancelled_mid,
                    "elapsed_ms": int(round((time.monotonic() - t_start) * 1000)),
                    "pointer_xy": [tx, ty] if tx is not None and ty is not None else None,
                    "summary": (
                        f"{eff_app} penceresinde kontrollü kaydırma kullanıcı isteğiyle durduruldu ({total_ticks} adım)."
                        if cancelled_mid
                        else f"{eff_app} penceresinde '{direction}' yönünde kontrollü kaydırma tamamlandı ({total_ticks} adım, hız={mode_clean}, {round(time.monotonic() - t_start, 1)} sn)."
                    ),
                }
                return out

            # Natural adaptive displacement targets (fraction of scrollable viewport height)
            target_frac_map = {
                "small": 0.28,
                "normal": 0.65 * max(1, int(pages)),
                "fast": 1.35 * max(1, int(pages)),
                "very_fast": 2.20 * max(1, int(pages)),
            }
            target_frac = min(4.5, target_frac_map.get(mode_clean, 0.65 * max(1, int(pages))))
            # Default realistic calibration: ~22 discrete ticks per full viewport on Wayland/Chromium
            calibrated_tpv = float(self._scroll_ticks_per_viewport.get(app_key, 22.0))
            if steps is not None:
                initial_ticks = max(1, min(120, int(steps)))
            else:
                initial_ticks = max(4, min(90, int(round(target_frac * calibrated_tpv))))

            before_seq, before_raw = self._grab_live_frame_raw(cancel_event=cancel_event)
            before_sig, _ = (None, None)
            if before_raw is None:
                before_sig, _ = self._quick_screen_sig(cancel_event=cancel_event)

            total_ticks = 0
            total_disp_px = 0
            total_frac = 0.0
            adaptations = 0
            screen_changed = None
            mean_delta = None
            after_raw = None
            after_prep = None
            displacement_verified = False

            cur_ticks = initial_ticks
            cur_before_raw = before_raw
            cur_before_seq = before_seq

            # Local closed-loop adaptive execution (max 3 bursts inside ONE tool call; ZERO extra LLM turns!)
            for attempt in range(3):
                if cancel_event is not None and cancel_event.is_set():
                    break
                sent = portal.scroll_pointer(cur_ticks * sign, axis=axis, target_app=eff_app, cancel_event=cancel_event)
                delivered = int(sent if isinstance(sent, int) else cur_ticks)
                total_ticks += delivered
                if cancel_event is not None and cancel_event.is_set():
                    break

                # Wait dynamically for live compositor frame update (~40-150ms instead of fixed 220ms sleep)
                if cur_before_raw is not None:
                    if not self._sleep_cancelable(0.05, cancel_event):
                        break
                    after_seq, after_raw = self._grab_live_frame_raw(
                        wait_after_seq=cur_before_seq if cur_before_seq > 0 else None,
                        cancel_event=cancel_event,
                    )
                    if after_raw is not None and direction in ("down", "up"):
                        disp = self._estimate_scroll_displacement(
                            cur_before_raw, after_raw, bounds=bounds, screen_size=log_size,
                            monitor_position=monitor_position, pointer=pointer, direction=direction,
                        )
                        # Applications animate scrolling: measured at 80-270 ms, while this frame is from about 100 ms.
                        # Look again until the content has moved and come to rest.
                        settle_until, last_shift = time.monotonic() + 0.45, None
                        while time.monotonic() < settle_until and not (disp["verified"] and disp["shift_px"] == last_shift):
                            last_shift = disp["shift_px"] if disp["verified"] else None
                            if not self._sleep_cancelable(0.05, cancel_event):
                                break
                            later_seq, later_raw = self._grab_live_frame_raw(cancel_event=cancel_event)
                            if later_raw is None:
                                break
                            after_seq, after_raw = later_seq, later_raw
                            disp = self._estimate_scroll_displacement(
                                cur_before_raw, after_raw, bounds=bounds, screen_size=log_size,
                                monitor_position=monitor_position, pointer=pointer, direction=direction,
                            )
                        if disp["verified"]:
                            displacement_verified = True
                            screen_changed = True
                            total_disp_px += int(disp["shift_px"])
                            total_frac += float(disp["viewport_fraction"])
                            # Calibrate per-app scroll speed for faster future scrolls!
                            if disp["viewport_fraction"] >= 0.08:
                                observed_tpv = max(8.0, min(60.0, delivered / float(disp["viewport_fraction"])))
                                self._scroll_ticks_per_viewport[app_key] = round(0.6 * observed_tpv + 0.4 * calibrated_tpv, 2)
                                calibrated_tpv = self._scroll_ticks_per_viewport[app_key]
                        else:
                            if screen_changed is None:
                                screen_changed = False
                        # Stop if we achieved >= 65% of requested displacement (or user asked explicit steps)
                        if steps is not None or total_frac >= target_frac * 0.65:
                            break
                        # If second consecutive attempt moved 0 px, we likely hit page top/bottom -> stop honestly!
                        if not disp["verified"]:
                            break
                        # Adaptively scale next burst to cover the remaining distance in ONE smooth move
                        adaptations += 1
                        remaining_frac = max(0.25, target_frac - total_frac)
                        cur_ticks = max(8, min(60, int(round(remaining_frac * calibrated_tpv)))) if disp["verified"] else min(48, cur_ticks + 12)
                        cur_before_raw = after_raw
                        cur_before_seq = after_seq
                    else:
                        break
                else:
                    # Fallback path for unit tests / non-live-stream mock sessions
                    time.sleep(0.18)
                    after_sig, after_prep = self._quick_screen_sig(cancel_event=cancel_event)
                    if before_sig is not None and after_sig is not None and len(before_sig) == len(after_sig):
                        screen_changed = frames_different(before_sig, after_sig)
                        mean_delta = round(sum(abs(a - b) for a, b in zip(before_sig, after_sig)) / len(before_sig), 2)
                    break

            elapsed_ms = int(round((time.monotonic() - t_start) * 1000))
            out: dict[str, Any] = {
                "ok": True,
                "verified": bool(displacement_verified or screen_changed) if (displacement_verified or screen_changed is not None) else False,
                "backend": "kde_remotedesktop",
                "direction": direction,
                "intensity": mode_clean,
                "pages_requested": int(pages),
                "ticks_sent": total_ticks,
                "adaptations": adaptations,
                "retried": adaptations > 0,
                "elapsed_ms": elapsed_ms,
                "pointer_xy": [tx, ty] if tx is not None and ty is not None else None,
                "screen_changed": screen_changed,
                "displacement_verified": displacement_verified,
                "estimated_displacement_px": total_disp_px,
                "viewport_fraction": round(total_frac, 2),
                "mean_pixel_delta": mean_delta,
                "target_window": {
                    "app_id": win.get("app_id") or eff_app,
                    "title": str(win.get("title") or "")[:120],
                } if isinstance(win, dict) else {},
                "summary": (
                    f"{eff_app} penceresinde '{direction}' yönünde {total_ticks} adım kaydırıldı ({elapsed_ms} ms); "
                    f"gerçek içerik kayması doğrulandı (~{total_disp_px} px, görünümün %{int(round(total_frac * 100))}'i"
                    + (f", {adaptations} yerel uyarlama" if adaptations else "")
                    + ")."
                    if displacement_verified
                    else f"{eff_app} penceresinde '{direction}' yönünde {total_ticks} adım kaydırıldı ve ekranda görsel değişiklik doğrulandı ({elapsed_ms} ms, delta={mean_delta})."
                    if screen_changed is True
                    else f"{eff_app} penceresine '{direction}' yönünde {total_ticks} kaydırma adımı gönderildi ancak anlamlı içerik kayması doğrulanamadı ({elapsed_ms} ms; sayfa başında/sonunda olabilir)."
                    if screen_changed is False
                    else f"{eff_app} penceresine '{direction}' yönünde {total_ticks} kaydırma adımı gönderildi ({elapsed_ms} ms; ekran paylaşımı kapalı olduğu için görsel doğrulama yapılamadı)."
                ),
            }
            if capture_after and after_prep and after_prep.get("data_url"):
                if after_prep.get("_raw"):
                    from ..actions.portal import prepare_vision_png
                    given = self.paint_secrets(after_prep["_raw"], cancel_event=cancel_event)
                    after_prep = after_prep if given is after_prep["_raw"] else prepare_vision_png(given)
                out["fresh_image"] = True
                out["image_data_url"] = after_prep["data_url"]
                out["width"] = after_prep.get("width", 0)
                out["height"] = after_prep.get("height", 0)
            return out
        res = self._run_portal_input(
            scroll, app_id=eff_app, window_id=window_id, cancel_event=cancel_event,
            coordinates=bool(x is not None and y is not None),
        )
        moved = res.get("screen_changed") if isinstance(res, dict) else None  # the scroll itself waited for the page to rest
        return self._with_after_image(res, capture_after, settle_s=0.05, cancel_event=cancel_event,
                                      **({"reacted": bool(moved)} if moved is not None else {}))

    def portal_type_text(self, *, text: str, html: str = "", sanitize_symbols: bool = False, app_id="", window_id: int | None = None,
                         expected_title_contains: str = "", cancel_event=None):
        if len(text) > 8000:
            return {"ok": False, "verified": False, "error": "Tek bir KDE girdi isteği en fazla 8.000 karakter içerebilir."}
        eff_app = self._resolve_target_app(app_id)
        payload = {"text": text, "target_app": eff_app, "sanitize_symbols": bool(sanitize_symbols)}
        if html:
            payload["html"] = str(html)
        res = self._run_portal_input(
            lambda p: p.execute_action("type_text", payload, cancel_event=cancel_event),
            app_id=eff_app, window_id=window_id, cancel_event=cancel_event, text=f"{text}\n{html}" if html else text,
            expected_title_contains=expected_title_contains, guard_tab_drift=True,
            precheck=lambda: self._title_in_a_lookup(eff_app, window_id),
        )
        if isinstance(res, dict):
            if res.get("ok"):
                self._note_typed_lines(text, eff_app, window_id)
                self._note_typed_page(eff_app, self.focused_target(eff_app, fresh=True, window_id=window_id) or {}, text)
            if res.get("ok") and self._is_multitab_browser(eff_app) and self._is_rich_editor_payload(text, html):
                hint = (
                    "Tarayıcı zengin metin editörleri yapıştırılan HTML/biçimlendirme içindeki renk (`style=\"color:...\"`), "
                    "görsel boyutu veya kaynak bağlantısı özniteliklerini güvenlik temizleyicisiyle silebilir. "
                    "Önizlemede renk, görsel ve kaynak bağlantılarının gerçekten korunduğunu doğrula; silindiyse "
                    "aynı yapıştırmayı tekrarlama, editörün kendi biçimlendirme/kaynak moduna (BBCode/Markdown/araç çubuğu) geç."
                )
                res["format_transfer_hint"] = hint
                res.setdefault("fallback_hint", hint)
                res.setdefault("safe_alternatives", ["desktop.capture_screen", "desktop.inspect_region", "desktop.press_key", "browser.aria_snapshot"])
            elif not res.get("ok") and "fallback_hint" not in res:
                res.update(self._build_fallback_guidance(failed_method="editor_input", app_id=eff_app))
        return res

    def _resolve_safe_image_transfer_path(self, *, path: str, workspace_root: str, file_service) -> Path:
        """Resolve an image path safely across active workspace, Yaver default workspace (uretilen-gorseller),
        or task-created user paths without ever allowing symlinks or sensitive/system credential paths."""
        raw = str(path or "").strip()
        if not raw or any(ch in raw for ch in ("\x00", "\r", "\n")):
            raise PolicyError("Geçersiz görsel dosya yolu.")
        cand = Path(raw).expanduser()
        candidate_roots: list[Path] = []
        if workspace_root:
            candidate_roots.append(Path(workspace_root).expanduser().resolve())
        if callable(self._default_workspace_getter):
            try:
                dw = self._default_workspace_getter()
                if dw:
                    candidate_roots.append(Path(dw).expanduser().resolve())
            except Exception:
                pass
        if file_service is not None:
            for attr in ("workspace_root", "default_workspace", "root"):
                val = getattr(file_service, attr, None)
                if val:
                    try:
                        candidate_roots.append(Path(val).expanduser().resolve())
                    except Exception:
                        pass
        home_ws = (Path.home() / ".local" / "share" / "yaver-linux" / "workspace").resolve()
        if home_ws.exists():
            candidate_roots.append(home_ws)
        # Deduplicate while preserving priority order
        seen: set[Path] = set()
        roots: list[Path] = []
        for r in candidate_roots:
            if r not in seen:
                seen.add(r)
                roots.append(r)

        # 1) Try file_service.resolve_safe_path against each known workspace root first
        if file_service is not None:
            for root in roots:
                try:
                    return file_service.resolve_safe_path(
                        raw, must_exist=True, allow_dir=False, root_override=root,
                    )
                except Exception:
                    continue

        # 2) Absolute path inside an allowed root or user's home (excluding sensitive/system paths)
        if not cand.is_absolute():
            for root in roots:
                joined = root / cand
                if joined.exists():
                    cand = joined
                    break
        if not cand.is_absolute():
            raise PolicyError(
                "Görsel dosyası etkin veya varsayılan çalışma alanında bulunamadı; dosyanın tam yolunu belirt."
            )
        if cand.is_symlink():
            raise PolicyError("Sembolik bağlantı görselleri panoya yapıştırılamaz.")
        try:
            resolved = cand.resolve(strict=True)
        except OSError:
            raise PolicyError("Görsel dosyası bulunamadı.") from None
        low = str(resolved).casefold()
        blocked_tokens = (
            "/.ssh/", "/.gnupg/", "/.aws/", "/.kube/", "/.pki/", "/.codex/",
            "/.gemini/", "/keyrings/", "/kwalletd/", "/etc/", "/proc/", "/sys/",
            "/.env", "id_rsa", "id_ed25519", "credentials", "secrets", "shadow", "passwd",
        )
        if any(tok in low for tok in blocked_tokens):
            raise PolicyError("Hassas veya kimlik bilgisi dizinindeki dosya görsel olarak aktarılamaz.")
        home_resolved = Path.home().resolve()
        allowed_bases = list(roots) + [home_resolved]
        if not any(resolved == b or b in resolved.parents for b in allowed_bases):
            raise PolicyError("Görsel yapıştırma yalnızca çalışma alanı veya kullanıcı klasöründeki dosyalara izin verir.")
        if not resolved.is_file():
            raise PolicyError("Hedef normal bir görsel dosyası değil.")
        return resolved

    def _window_picture(self, app_id: str, window_id: int, cancel_event=None):
        """The window as it is on the shared screen now (PIL image), or None."""
        try:
            frame = self._acquire_authorized_raw_frame(fresh=True, cancel_event=cancel_event)
            window = next(w for w in self.list_windows(limit=40, cancel_event=cancel_event).get("windows", [])
                          if w.get("window_id") == window_id)
            bounds, size = window["bounds"], frame["logical_size"]
            snap = self._decode_frame_snapshot(frame["raw_bytes"], need_pil=True)
            if not snap.get("ok") or snap.get("pil_rgb") is None:
                return None
            image = snap["pil_rgb"]
            left, top = frame.get("monitor_pos") or (0, 0)
            sx, sy = image.width / size[0], image.height / size[1]
            x, y = (bounds["x"] - left) * sx, (bounds["y"] - top) * sy
            return image.crop((max(0, round(x)), max(0, round(y)), min(image.width, round(x + bounds["width"] * sx)),
                               min(image.height, round(y + bounds["height"] * sy))))
        except Exception:
            return None

    def _with_seen_pictures(self, cancel_event, res: dict[str, Any]) -> dict[str, Any]:
        """A pasted picture may load late or below the edge: look for it again whenever the screen is read."""
        waiting = getattr(self, "_unseen_pictures", {})
        if not waiting or not isinstance(res, dict) or not res.get("ok"):
            return res
        from .image_match import visible_in
        windows: dict[int, Any] = {}
        seen = []
        for path, (picture, app_id, window_id) in list(waiting.items()):
            if window_id not in windows:
                windows[window_id] = self._window_picture(app_id, window_id, cancel_event)
            try:
                if windows[window_id] is not None and visible_in(picture, windows[window_id]):
                    seen.append(path)
                    del waiting[path]
            except Exception:
                waiting.pop(path, None)
        if seen:
            res["pictures_seen"] = seen
        return res

    def _picture_appeared(self, payload: bytes, path: str, before, app_id: str, window_id: int, cancel_event=None) -> bool:
        """True only when the pasted picture is seen in the window now and was not there before the paste."""
        import io
        from PIL import Image
        from .image_match import visible_in
        if before is None:
            return False
        try:
            picture = Image.open(io.BytesIO(payload))
            picture.load()
            if visible_in(picture, before):
                return False  # already on the screen: seeing it proves nothing, now or later
            self._unseen_pictures = {**dict(list(getattr(self, "_unseen_pictures", {}).items())[-5:]),
                                     path: (picture, app_id, window_id)}
            previous, deadline = before, time.monotonic() + 2.5
            while time.monotonic() < deadline and self._sleep_cancelable(0.25, cancel_event):
                now = self._window_picture(app_id, window_id, cancel_event)
                if now is None:
                    return False
                if now.size == previous.size and now.tobytes() == previous.tobytes():
                    continue
                previous = now
                if visible_in(picture, now):
                    self._unseen_pictures.pop(path, None)
                    return True
        except Exception:
            pass
        return False

    def portal_paste_image(self, *, path: str, app_id: str, window_id: int,
                           workspace_root: str, file_service, cancel_event=None):
        import io
        from PIL import Image

        file_path = self._resolve_safe_image_transfer_path(
            path=path, workspace_root=workspace_root, file_service=file_service,
        )
        suffix = file_path.suffix.lower()
        if suffix not in (".png", ".jpg", ".jpeg", ".webp"):
            raise PolicyError("Görsel yapıştırma PNG, JPEG veya WEBP dosyalarını destekler.")
        limit = 16 * 1024 * 1024
        with file_path.open("rb") as source:
            raw_payload = source.read(limit + 1)
        if len(raw_payload) > limit:
            raise PolicyError("Görsel dosyası 16 MiB sınırını aşıyor.")
        with Image.open(io.BytesIO(raw_payload)) as image:
            if max(image.size) > 4096 or getattr(image, "is_animated", False):
                raise PolicyError("Yalnız 4096 pikseli aşmayan tek kare görseller yapıştırılabilir.")
            if suffix == ".png":
                image.verify()
                payload = raw_payload
            else:
                rgb = image.convert("RGBA") if image.mode in ("RGBA", "LA", "P") else image.convert("RGB")
                buf = io.BytesIO()
                rgb.save(buf, format="PNG")
                payload = buf.getvalue()
        if len(payload) > 16 * 1024 * 1024:
            raise PolicyError("Dönüştürülen PNG dosyası 16 MiB sınırını aşıyor.")
        before = self._window_picture(app_id, window_id, cancel_event)
        res = self._run_portal_input(
            lambda portal: portal.paste_png(
                payload, target_app=app_id, window_id=window_id, cancel_event=cancel_event,
            ),
            app_id=app_id, window_id=window_id, cancel_event=cancel_event, guard_tab_drift=True,
        )
        if isinstance(res, dict) and res.get("ok"):
            res.setdefault("source_format", suffix.lstrip("."))
            res.setdefault("transferred_format", "png")
            res.setdefault("source_path", str(file_path))
            res["image_offered"] = True
            # The portal can prove delivery of Ctrl+V, never editor acceptance. Seeing the picture in the window can.
            if self._picture_appeared(payload, str(file_path), before, app_id, window_id, cancel_event):
                res.update(verified=True, image_visible=True,
                           summary="Görsel yapıştırıldı ve pencerede göründüğü doğrulandı. Sonraki adıma geç; ayrıca bakma.")
                return res
            res["verified"] = False
            res["transfer_pipeline"] = {
                "generated": True,
                "transferred": True,
                "embedded": False,
                "preview_verified": False,
                "next_fallback_methods": [
                    "desktop.file_dialog_select",
                    "browser.upload_file",
                    "external_url_with_consent",
                ],
            }
            res["verification_hint"] = (
                "Görsel panodan yapıştırıldı; ancak hedef uygulamada gerçekten yüklendiğini/göründüğünü "
                "önizleme veya ekran görüntüsüyle bağımsız doğrula. Hedef editör pano yapıştırmasını "
                "kabul etmiyorsa aynı Ctrl+V işlemini tekrarlama; yerel dosya yükleme (`browser.upload_file` / "
                "`desktop.file_dialog_select`) veya kullanıcı izniyle desteklenen URL yerleştirme yoluna geç."
            )
            res.setdefault("fallback_hint", res["verification_hint"])
            res.setdefault("safe_alternatives", ["desktop.capture_screen", "desktop.file_dialog_select", "browser.upload_file"])
        elif isinstance(res, dict) and not res.get("ok"):
            res.setdefault("safe_alternatives", ["desktop.file_dialog_select", "browser.upload_file", "desktop.capture_screen"])
            res.setdefault(
                "fallback_hint",
                "Panodan görsel yapıştırma tamamlanamadı; aynı Ctrl+V denemesini tekrarlamak yerine "
                "dosya yükleme penceresi (`desktop.file_dialog_select`) veya tarayıcı dosya yükleme (`browser.upload_file`) yoluna geç.",
            )
        return res

    _ALLOWED_SHOWCASE_PAGES: frozenset[str] = frozenset({
        "yaver", "chat", "overview", "system", "health", "security",
        "automations", "automation", "learning", "software", "hardware", "activity", "logs",
    })

    def navigate_yaver_showcase(self, *, page: str, privacy_mask: bool = False) -> dict[str, Any]:
        """Safely switch Yaver's own window between read-only showcase pages (NEVER settings, approvals, or mode)."""
        target = str(page or "").strip().casefold()
        if target not in self._ALLOWED_SHOWCASE_PAGES:
            return {
                "ok": False,
                "verified": False,
                "blocked_by_policy": True,
                "error": (
                    f"'{target}' sayfası salt-okunur vitrin gezintisi kapsamında değil. "
                    f"İzin verilen sayfalar: {', '.join(sorted(self._ALLOWED_SHOWCASE_PAGES))} "
                    "(Ayarlar, onay kartları ve mod değişimi yalnız kullanıcıya aittir)."
                ),
            }
        block = getattr(self.portal_input, "self_input_block_reason", None)
        try:
            pending = str(block() or "") if callable(block) else ""
        except Exception:
            pending = "onay durumu okunamadı"
        if pending:
            # Never move the owner away from an approval card that is waiting for them.
            return {"ok": False, "verified": False, "blocked_by_policy": True,
                    "error": "Yaver onay kartı yanıt beklerken arayüz sayfası değiştirilmez; onayı yalnız kullanıcı verir."}
        nav = self._yaver_showcase_navigator
        if not callable(nav):
            return {
                "ok": False,
                "verified": False,
                "error": "Yaver arayüz vitrin gezintisi şu an bağlı değil.",
            }
        try:
            res = self._on_gui(lambda: nav(target, bool(privacy_mask)))
            if isinstance(res, dict) and res.get("ok"):
                return {
                    "ok": True,
                    "verified": True,
                    "page": target,
                    "privacy_mask": bool(privacy_mask),
                    "state_changed": True,
                    "summary": f"Yaver arayüzü salt-okunur '{target}' sayfasına geçti (ayar/mod/onay değiştirilmedi).",
                }
            return {
                "ok": False,
                "verified": False,
                "page": target,
                "error": str((res or {}).get("error") if isinstance(res, dict) else "Sayfa geçişi doğrulanamadı."),
            }
        except Exception as exc:
            return {"ok": False, "verified": False, "page": target, "error": f"Sayfa geçişi başarısız: {exc}"}

    @staticmethod
    def _clipboard_print(portal) -> str:
        return hashlib.sha256(str(portal._klipper("getClipboardContents") or "").encode("utf-8")).hexdigest()

    def _mark_own_copy(self, portal, copy) -> None:
        """Run the copy and remember exactly what it put there; anything the user copies later does not match."""
        before = ""
        try:
            before = self._clipboard_print(portal)
        except Exception:
            pass
        own = self._copy_mark.get("own", "") if self.own_copy_ready() else ""
        self._copy_mark = {"own": own, "at": time.monotonic(), "portal": portal}
        copy()
        until = time.monotonic() + 0.4
        while before and time.monotonic() < until:
            try:
                now = self._clipboard_print(portal)
            except Exception:
                return
            if now != before:
                self._copy_mark["own"] = now
                return
            time.sleep(0.03)

    def own_copy_ready(self) -> bool:
        """Is the clipboard content what Yaver itself copied a moment ago? A failed copy leaves the user's content."""
        mark = self._copy_mark
        if not mark.get("own") or time.monotonic() - mark["at"] > 180.0:
            return False
        try:
            return self._clipboard_print(mark["portal"]) == mark["own"]
        except Exception:
            return False

    def portal_press_key(self, *, key: str, app_id="", window_id: int | None = None, observe_title=False, expected_title_contains: str = "", cancel_event=None):
        from ..safety_constitution import is_dangerous_shortcut
        if is_dangerous_shortcut(key):
            return {"ok": False, "verified": False, "blocked_by_policy": True,
                    "error": f"Tehlikeli sistem kısayolu ({key}) fiziksel klavye ile gönderilemez."}
        from .boundaries import enter_press
        from .clipboard import is_copy_key, is_paste_key
        from .tab_ownership import closes, switches
        if is_paste_key(key) and self._copy_mark and time.monotonic() - self._copy_mark["at"] < 180.0 and not self.own_copy_ready():
            return {
                "ok": False,
                "verified": False,
                "input_sent": False,
                "blocked_by_policy": True,
                "safe_alternatives": ["desktop.type_text", "desktop.set_value"],
                "fallback_hint": "Kullanıcının panosunu korumak için Ctrl+V engellendi; metni doğrudan `desktop.type_text` ile yaz.",
                "error": "Kopyalama gerçekleşmemiş; panoda hâlâ kullanıcının kendi içeriği var, yapıştırılmadı. Metni doğrudan yaz.",
            }
        eff_app = self._resolve_target_app(app_id)
        before = {}
        post = {}
        v2 = getattr(self, "input_engine", "v1") in ("v2", "v3")
        guard_drift = self._is_data_or_submit_key(key)

        def send(portal):
            if observe_title:
                before.update(self.focused_target(eff_app, fresh=True))
            if is_copy_key(key):
                self._mark_own_copy(portal, lambda: portal.send_shortcut(key, target_app=eff_app))
            elif v2:
                portal.send_shortcut(key, target_app=eff_app, pace_single_key=False)
                if not guard_drift:
                    try:
                        post.update(self._focus_after_input(cancel_event))
                    except Exception:
                        pass
            else:
                portal.send_shortcut(key, target_app=eff_app)

        self._switching_tab = switches(key)  # going back to the task's own tab must stay possible
        try:
            result = self._run_portal_input(
                send, app_id=eff_app, window_id=window_id, cancel_event=cancel_event,
                expected_title_contains=expected_title_contains, guard_tab_drift=guard_drift,
                file_dialog=key.strip().casefold() in ("escape", "esc"),
                precheck=(lambda: self._enter_would_submit(eff_app, window_id, cancel_event)) if enter_press(key) in ("plain", "shift")
                else (lambda: self._closes_someone_elses_tab(key, eff_app, window_id)) if closes(key) else None,
            )
        finally:
            self._switching_tab = False
        if isinstance(result, dict) and result.get("ok"):
            ours = bool(closes(key) and self._own_tab is not None and self._own_tab.owns(result.get("target_window") or {}))
            if self._own_tab is not None:
                self._own_tab.acted(result.get("target_window") or {}, key=key)
            if ours:
                self._tell_closed_tab(result, eff_app, cancel_event)
        if not guard_drift and isinstance(result, dict) and result.get("ok"):
            # Navigation shortcuts (e.g. Ctrl+Tab, Ctrl+L) intentionally change the active tab title.
            try:
                after = post if v2 else self._focus_after_input(cancel_event)
                if after:
                    self.record_observed_window_title(after)
            except Exception:
                pass
        if isinstance(result, dict):
            result.setdefault("key", str(key)[:40])
            if result.get("ok"):
                self._note_entry_key(key, (result.get("target_window") or {}).get("window_id"))
        if not result.get("ok") or not before:
            return result
        title = str(before.get("title") or "")
        for _ in range(3):
            if not self._sleep_cancelable(0.10, cancel_event):
                break
            after = self.focused_target(eff_app, fresh=True)
            if not after or after.get("window_id") != before.get("window_id") or after.get("pid") != before.get("pid"):
                break
            current = str(after.get("title") or "")
            if current and current != title:
                result.update(verified=True, state_changed=True, title_before=title[:120], title_after=current[:120],
                              summary="Aynı hedef pencerenin başlığı değişti. İstenen değeri başlıklardan doğrula.")
                return result
        result.update(title_before=title[:120], title_changed=False)
        return result

    def _dialog_sends(self) -> bool:
        """Whether the app that opened the file dialog can send the file away. Unknown owner: any such app that is open counts."""
        from .boundaries import SENDING_APPS_RE
        from .portal_dialogs import is_portal_app
        owner = str(self._last_target_app or "")
        if owner and not is_portal_app(owner):
            return bool(SENDING_APPS_RE.search(owner))
        listed = self.list_windows(limit=40)
        return not listed.get("ok") or any(
            SENDING_APPS_RE.search(f"{w.get('app_id') or ''} {w.get('wm_class') or ''}")
            for w in listed.get("windows", []) if isinstance(w, dict))

    def open_file_dialogs(self, *, cancel_event=None) -> list[dict[str, Any]]:
        """KDE Portal file choosers (caller-titled), never consent dialogs. Invisible to screen casts."""
        from .portal_dialogs import classify_portal_window
        lw = self.list_windows(limit=40, cancel_event=cancel_event)
        return [w for w in (lw.get("windows") or [])
                if classify_portal_window(str(w.get("app_id") or w.get("wm_class") or ""), str(w.get("title") or "")) == "file_dialog"]

    def file_dialog_select(self, *, path: str = "", paths: list[str] | None = None, mode: str = "open", file_service=None,
                           cancel_event=None) -> dict[str, Any]:
        """Answer an open KDE file dialog (open/upload, save/download, folder) with authorized local paths.

        The dialog is drawn by xdg-desktop-portal-kde: KWin keeps it out of screen casts and it has no
        AT-SPI tree, so it is driven by the keyboard (its file-name field has focus: full path + Return)
        and verified by the dialog closing and, for saves, by the file appearing on disk.
        """
        from .portal_dialogs import sensitive_upload_reason
        mode = str(mode or "open").strip().casefold()
        if mode not in ("open", "save", "folder"):
            return {"ok": False, "verified": False, "error": "Geçersiz kip; open, save veya folder olmalı."}
        wanted = list(dict.fromkeys(str(p or "").strip() for p in (*([path] if path else []), *(paths or ()))))
        if not wanted or (len(wanted) > 1 and mode != "open"):
            return {"ok": False, "verified": False, "error": "path ver; birden çok dosya (paths) yalnız open kipinde seçilir."}
        targets: list[Path] = []
        try:
            for raw in wanted:
                if file_service is not None:
                    target = file_service.resolve_safe_path(
                        raw, must_exist=mode != "save", must_not_exist=mode == "save",
                        allow_dir=mode == "folder", allow_file=mode != "folder")
                else:
                    target = Path(raw).expanduser()
                    if not target.is_absolute() or ".." in target.parts:
                        raise PolicyError("Dosya yolu mutlak ve üst dizin geçişsiz olmalı.")
                    if mode == "save" and target.exists():
                        raise PolicyError("Hedef dosya zaten var; üzerine yazma bu araçla yapılmaz.")
                    if mode != "save" and not target.exists():
                        raise PolicyError("Seçilecek dosya bulunamadı.")
                if len(wanted) > 1 and '"' in str(target):
                    raise PolicyError("Adında tırnak olan dosya çoklu seçilemez; tek başına seç.")
                why = sensitive_upload_reason(str(target))
                if why:
                    raise PolicyError(why)
                targets.append(target)
        except PolicyError as exc:
            return {"ok": False, "verified": False, "blocked_by_policy": True, "error": str(exc)}
        target = targets[0]
        if mode == "save" and not target.parent.is_dir():
            return {"ok": False, "verified": False, "error": f"Kayıt klasörü yok: {target.parent}"}
        # The KDE dialog takes several quoted absolute paths in its file-name field.
        answer_text = str(target) if len(targets) == 1 else " ".join(f'"{t}"' for t in targets)

        dialogs = self.open_file_dialogs(cancel_event=cancel_event)
        if not dialogs:
            return {"ok": False, "verified": False,
                    "error": "Açık bir KDE dosya penceresi yok. Önce uygulamadaki Yükle/Gözat/Farklı Kaydet düğmesine bas; "
                             "pencere açılınca bu aracı tekrar çağır (pencere ekran görüntüsünde görünmez)."}
        dlg = next((w for w in dialogs if w.get("focused")), dialogs[-1])
        wid = dlg.get("window_id")
        app = str(dlg.get("app_id") or dlg.get("wm_class") or "org.freedesktop.impl.portal.desktop.kde")
        act = self.activate_window(window_id=wid, cancel_event=cancel_event)
        if not act.get("ok"):
            return {"ok": False, "verified": False, "error": "KDE dosya penceresi öne getirilemedi; girdi gönderilmedi."}

        def answer(portal):
            portal.send_shortcut("ctrl+a", target_app=app)
            typed = portal.execute_action("type_text", {"text": answer_text, "target_app": app}, cancel_event=cancel_event)
            if isinstance(typed, dict) and not typed.get("ok", True):
                raise PolicyError(str(typed.get("error") or "Dosya yolu yazılamadı; Enter gönderilmedi."))
            portal.send_shortcut("Return", target_app=app)

        sent = self._run_portal_input(answer, app_id=app, cancel_event=cancel_event, text=answer_text, file_dialog=True)
        if not sent.get("ok"):
            return sent
        closed = False
        for _ in range(30):
            if not self._sleep_cancelable(0.15, cancel_event):
                break
            if not any(w.get("window_id") == wid for w in self.open_file_dialogs(cancel_event=cancel_event)):
                closed = True
                break
        if not closed:
            return {"ok": False, "verified": False, "dialog_title": str(dlg.get("title") or "")[:120],
                    "error": "Dosya penceresi kapanmadı (yol kabul edilmedi veya ek soru açıldı). Pencere listesini "
                             "kontrol et; aynı yolu körlemesine tekrar gönderme."}
        result = {"ok": True, "dialog_title": str(dlg.get("title") or "")[:120], "path": str(target), "mode": mode}
        if len(targets) > 1:
            result["selected_count"] = len(targets)
        if mode == "save":
            for _ in range(40):
                if target.exists():
                    break
                if not self._sleep_cancelable(0.25, cancel_event):
                    break
            if target.exists():
                result.update(verified=True, summary=f"Kaydetme penceresine {target} verildi; dosya diskte doğrulandı ({target.stat().st_size} bayt).")
            else:
                result.update(verified=False, summary=f"Kaydetme penceresi {target} yoluyla kapandı ama dosya henüz diskte yok; "
                                                      "indirme sürüyor olabilir, uygulamada durumu kontrol et.")
        else:
            result.update(verified=True, dialog_closed=True,
                          summary=f"Dosya penceresi {', '.join(t.name for t in targets)} seçilerek kapandı. Seçimin uygulamaya geçtiğini "
                                  "(ör. sayfada dosya adı/önizleme) ekran görüntüsüyle doğrula.")
        return result

    def portal_drag(self, *, start_x: int, start_y: int, end_x: int, end_y: int, app_id="",
                    expected_observation_epoch=None, expected_window_fingerprint="", cancel_event=None):
        eff_app = self._resolve_target_app(app_id)
        def drag(portal):
            # Toolkits (Qt, GTK, Chromium HTML5 drag-and-drop) start a drag only after motion past a
            # threshold while pressed, and accept the drop only after the pointer hovers the target.
            # A press -> single jump -> release never starts the drag, so move in small timed steps.
            if self._own_tab is not None:
                self._note_click(self.focused_target(eff_app, fresh=True) or {}, start_y + (getattr(portal, "_stream_position", None) or (0, 0))[1])
            portal.move_pointer_absolute(start_x, start_y, target_app=eff_app)
            portal.set_pointer_button("left", True, target_app=eff_app)
            try:
                if not self._sleep_cancelable(0.12, cancel_event):
                    raise PolicyError("Sürükleme iptal edildi.")
                dx, dy = end_x - start_x, end_y - start_y
                steps = max(8, min(30, int(max(abs(dx), abs(dy)) / 25)))
                for i in range(1, steps + 1):
                    t = i / steps
                    portal.move_pointer_absolute(round(start_x + dx * t), round(start_y + dy * t), target_app=eff_app)
                    if not self._sleep_cancelable(0.03, cancel_event):
                        raise PolicyError("Sürükleme iptal edildi.")
                if not self._sleep_cancelable(0.2, cancel_event):
                    raise PolicyError("Sürükleme iptal edildi.")
            finally:
                if portal.active:
                    portal.set_pointer_button("left", False, target_app=eff_app)
        return self._run_portal_input(
            drag, app_id=eff_app, cancel_event=cancel_event, coordinates=True,
            expected_epoch=expected_observation_epoch, expected_fingerprint=expected_window_fingerprint,
        )

    @staticmethod
    def _observed_after_input(results: list[dict[str, Any]]) -> bool:
        observations = ("get_app_state", "get_tree_page", "capture_screen", "wait_for_change")
        for step in reversed(results):
            if step.get("action") in observations:
                if step.get("verified"):
                    return True
            elif step.get("action") != "sleep_ms":
                return False
        return False

    def portal_run_batch(
        self,
        *,
        steps: list[dict[str, Any]],
        delay_ms: int = 20,
        stop_on_error: bool = True,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Execute up to 16 sequential verified desktop steps in a single tool call under ONE
        atomic DesktopInputLease and Yaver's Portal + safety-constitution guards, cutting serial
        LLM round-trips and vision token inflation dramatically."""
        from ..safety_constitution import ConstitutionVerdict, assess_step_constitution
        from ..security import Mode

        if not isinstance(steps, list) or not 1 <= len(steps) <= 16:
            return {"ok": False, "verified": False, "error": "1 ile 16 arasında adım gereklidir."}

        def cancelled():
            return {"ok": False, "verified": False, "steps": results, "error": "Toplu masaüstü adımı iptal edildi."}

        def wait(seconds: float) -> bool:
            if cancel_event is not None:
                return cancel_event.wait(seconds)
            time.sleep(seconds)
            return False

        t_batch_start, words = time.monotonic(), self._user_words
        gap_s = max(0.0, min(2.0, int(delay_ms or 0) / 1000.0))
        results: list[dict[str, Any]] = []
        last_screenshot: dict[str, Any] | None = None
        last_snapshot_id = ""
        last_tree = {}
        all_ok = True
        nav_keys_sent = 0
        consecutive_nav_keys = 0
        _nav_key_names = frozenset({"tab", "shift+tab", "iso_left_tab", "up", "down", "left", "right"})
        has_physical = any(
            isinstance(s, dict) and str(s.get("action") or s.get("tool") or "").strip().lower() in (
                "click", "type_text", "press_key", "scroll", "hover", "paste_image", "set_value", "perform_action"
            )
            for s in steps
        )
        # Hold single-agent DesktopInputLease across the entire physical batch so no sibling agent
        # can interleave mouse/keyboard events between steps!
        lease_ctx = DesktopInputLease() if has_physical else None
        if lease_ctx is not None:
            try:
                lease_ctx.__enter__()
            except OSError:
                return {
                    "ok": False, "verified": False,
                    "error": "Masaüstü girdisi başka bir istemciye veya ajana ait; toplu adım başlatılmadı.",
                }
        try:
            for idx, step in enumerate(steps):
                prior_tree, last_tree = last_tree, {}
                clicked_text = ""
                if self._user_words != words:
                    results.append({"index": idx, "action": "paused", "ok": False, "error": (
                        f"Kullanıcı yeni bir şey yazdı; kalan {len(steps) - idx} adım yapılmadı. Önce onu uygula, sonra güncel ekrana göre sürdür.")})
                    all_ok = False
                    break
                if cancel_event and cancel_event.is_set():
                    return cancelled()
                if not isinstance(step, dict):
                    results.append({"index": idx, "ok": False, "error": "Geçersiz adım biçimi."})
                    all_ok = False
                    if stop_on_error:
                        break
                    continue
                if "sleep_ms" in step and not step.get("action"):
                    ms = max(0, min(5000, int(step.get("sleep_ms") or 0)))
                    if wait(ms / 1000.0):
                        return cancelled()
                    results.append({"index": idx, "action": "sleep_ms", "ok": True, "verified": True, "ms": ms})
                    continue
                action = str(step.get("action") or step.get("tool") or "").strip().lower()
                args = dict(step.get("args") or {})
                cap_map = {
                    "focus_app": "desktop.focus_app",
                    "activate_window": "desktop.focus_app",
                    "get_app_state": "desktop.get_app_state",
                    "get_tree_page": "desktop.get_tree_page",
                    "perform_action": "desktop.perform_action",
                    "set_value": "desktop.set_value",
                    "click": "desktop.click",
                    "hover": "desktop.hover",
                    "type_text": "desktop.type_text",
                    "press_key": "desktop.press_key",
                    "scroll": "desktop.scroll",
                    "wait_for_change": "desktop.wait_for_change",
                    "capture_screen": "desktop.capture_screen",
                    "read_screen": "desktop.inspect_region",
                }
                cap_name = cap_map.get(action, "")
                if not cap_name:
                    results.append({"index": idx, "action": action, "ok": False, "error": f"Desteklenmeyen toplu adım: {action}"})
                    all_ok = False
                    if stop_on_error:
                        break
                    continue
                verdict = assess_step_constitution(cap_name, args, mode=Mode.ROOT)
                if verdict.decision == "allow" and action == "click" and args.get("target_text"):
                    # The step before may have opened what this one clicks: it starts when the text is there, and never on
                    # the picture from before that step, where the same words can stand at another place.
                    if idx and str(steps[idx - 1].get("action") or "") in ("click", "press_key", "perform_action"):
                        self._settle_after_input(cancel_event)
                    args = self.click_target(args, wait_ms=int(args.get("timeout_ms") or 4000), cancel_event=cancel_event)
                    if "error" in args:
                        results.append({"index": idx, "action": action, "ok": False, "error": args["error"]})
                        all_ok = False
                        break
                    clicked_text = str(args.pop("target_text"))
                if verdict.decision == "allow" and cap_name in ("desktop.click", "desktop.press_key", "desktop.perform_action"):
                    from .boundaries import _pressed_boundary, _seen_boundary
                    try:
                        seen = self.read_click_target(cap_name, args)
                    except Exception:
                        seen = {"label": "", "editor": True, "unreadable": True}
                    sends = (_seen_boundary(seen, "") if seen else None) or _pressed_boundary(
                        {**args, "target_text": clicked_text if action == "click" else ""}, seen, "")
                    if sends is not None:
                        verdict = ConstitutionVerdict("require_approval", "external_interaction", sends.reason_tr)
                if verdict.decision != "allow":
                    results.append({"index": idx, "action": action, "ok": False, "blocked_by_policy": True, "error": verdict.reason_tr + (
                        " Bu adımı toplu işlemden çıkarıp kendi aracıyla tek başına çağır; yetkiyi orada Yaver denetler."
                        if verdict.decision == "require_approval" else "")})
                    all_ok = False
                    break
                if action not in ("get_tree_page", "capture_screen", "wait_for_change", "read_screen"):
                    last_snapshot_id = ""
                is_last_step = (idx == len(steps) - 1)
                if action in ("focus_app", "activate_window"):
                    r = self.activate_window(
                        app_id=str(args.get("app_id") or ""),
                        title=str(args.get("title") or ""),
                        pid=args.get("pid"),
                        window_id=args.get("window_id"),
                        cancel_event=cancel_event,
                    )
                elif action == "get_app_state":
                    app_name = str(args.get("app_name") or args.get("app_id") or "").strip()
                    pid = args.get("pid") if type(args.get("pid")) is int else None
                    window_id = args.get("window_id") if type(args.get("window_id")) is int else None
                    if app_name or (pid or 0) > 0 or (window_id or 0) > 0:
                        r = self.get_app_state(
                            app_name=app_name,
                            pid=pid,
                            window_id=window_id,
                            max_tree_bytes=2048,
                            cancel_event=cancel_event,
                        )
                    else:
                        r = {"ok": False, "error": "Toplu arayüz gözlemi için app_id, pid veya window_id belirt."}
                    if r.get("ok"):
                        last_snapshot_id = str(r.get("snapshot_id") or "")
                        if r.get("verified") and last_snapshot_id:
                            last_tree = r
                elif action == "get_tree_page":
                    query = str(args.get("query") or "").strip()
                    role = str(args.get("role") or "").strip()
                    if last_snapshot_id and (query or role):
                        r = self.get_tree_page(snapshot_id=last_snapshot_id, query=query, role=role,
                                               cancel_event=cancel_event)
                    else:
                        r = {"ok": False, "error": "Sayfa araması için aynı çağrıda taze get_app_state ve query veya role gerekli."}
                elif action in ("perform_action", "set_value"):
                    # Consume only the preceding observation. Never interpret
                    # an old index, partial tree or fuzzy match as a selector.
                    state = prior_tree.get("state") or {}
                    target = str(args.get("target_id") or "").strip()
                    role = str(args.get("role") or "").strip()
                    nodes = state.get("accessibility_tree") or []
                    matches = [
                        node for node in nodes if isinstance(node, dict) and target
                        and target in (node.get("name"), node.get("object_ref"))
                        and (not role or role == node.get("role"))
                    ]
                    if (state.get("accessibility_tree_partial") or state.get("accessibility_tree_truncated")
                            or len(matches) != 1 or type(matches[0].get("index")) is not int):
                        r = {"ok": False, "error": "Önceki get_app_state içinde tek ve kesin bir hedef bulunamadı."}
                    else:
                        selector = dict(snapshot_id=prior_tree["snapshot_id"], element_index=matches[0]["index"],
                                        app_id=str(args.get("app_id") or ""), cancel_event=cancel_event)
                        if action == "perform_action":
                            r = self.perform_semantic_action(action=str(args.get("action_name") or "click"), **selector)
                        else:
                            r = self.set_semantic_value(value=str(args.get("value") or ""), **selector)
                elif action == "click":
                    r = self.portal_click(
                        x=int(args["x"]),
                        y=int(args["y"]),
                        button=str(args.get("button") or "left"),
                        click_count=max(1, min(3, int(args.get("click_count", args.get("count", 1))))),
                        coordinate_space=str(args.get("coordinate_space") or "logical"),
                        app_id=str(args.get("app_id") or ""),
                        window_id=args.get("window_id") if type(args.get("window_id")) is int else None,
                        expected_window_closed=bool(args.get("expected_window_closed", False)),
                        verify_post_focus=is_last_step or bool(args.get("expected_window_closed", False)),
                        cancel_event=cancel_event,
                        aimed=args.get("aimed") or (None if idx == 0 else False),
                    )
                elif action == "hover":
                    r = self.portal_hover(
                        window_id=args.get("window_id"),
                        x=int(args["x"]),
                        y=int(args["y"]),
                        wait_ms=int(args.get("wait_ms", 300) or 300),
                        capture_change=bool(args.get("capture_change", True)),
                        app_id=str(args.get("app_id") or ""),
                        coordinate_space=str(args.get("coordinate_space") or "logical"),
                        cancel_event=cancel_event,
                    )
                    if r.get("ok") and r.get("image_data_url"):
                        last_screenshot = r
                elif action == "type_text":
                    r = self.portal_type_text(
                        text=str(args.get("text") or ""),
                        html=str(args.get("html") or ""),
                        sanitize_symbols=bool(args.get("sanitize_symbols", False)),
                        app_id=str(args.get("app_id") or ""),
                        expected_title_contains=str(args.get("expected_title_contains") or ""),
                        cancel_event=cancel_event,
                    )
                elif action == "press_key":
                    key_name = str(args.get("key") or "")
                    norm_key = key_name.strip().casefold().replace(" ", "")
                    if norm_key in _nav_key_names:
                        consecutive_nav_keys += 1
                        if consecutive_nav_keys > 6:
                            msg = (
                                "Tekrarlanan yön/Tab tuşu zinciri (6+ ardışık adım) ilerleme sağlamadığı için durduruldu. "
                                "Erişilebilirlik ağacıyla (`desktop.get_app_state` + `desktop.perform_action`) veya "
                                "ekran görüntüsünden doğrudan tıklamayla (`desktop.click`) hedefi seç."
                            )
                            results.append({
                                "index": idx,
                                "action": action,
                                "ok": False,
                                "verified": False,
                                "nav_key_loop_detected": True,
                                "summary": msg,
                            })
                            all_ok = False
                            break
                        nav_keys_sent += 1
                    else:
                        consecutive_nav_keys = 0
                    r = self.portal_press_key(
                        window_id=args.get("window_id"),
                        key=key_name,
                        app_id=str(args.get("app_id") or ""),
                        observe_title=bool(args.get("observe_title", False)),
                        expected_title_contains=str(args.get("expected_title_contains") or ""),
                        cancel_event=cancel_event,
                    )
                elif action == "scroll":
                    r = self.portal_scroll(
                        direction=str(args.get("direction") or "down"),
                        intensity=str(args.get("intensity") or "normal"),
                        pages=int(args.get("pages", 1) or 1),
                        steps=int(args["steps"]) if isinstance(args.get("steps"), int) else None,
                        x=args.get("x"),
                        y=args.get("y"),
                        app_id=str(args.get("app_id") or ""),
                        coordinate_space=str(args.get("coordinate_space") or "logical"),
                        cancel_event=cancel_event,
                    )
                elif action == "wait_for_change":
                    next_is_capture = (
                        idx + 1 < len(steps)
                        and isinstance(steps[idx + 1], dict)
                        and str(steps[idx + 1].get("action") or "").strip().lower() == "capture_screen"
                    )
                    req_detail = str(args.get("detail") or "compact")
                    r = self.wait_for_screen_change(
                        timeout_ms=min(8000, int(args.get("timeout_ms", 2000) or 2000)),
                        min_delta=float(args.get("min_delta", 1.6) or 1.6),
                        settle_ms=int(args.get("settle_ms", 100)),
                        region=args.get("region"),
                        return_crop=bool(args.get("return_crop", is_last_step or next_is_capture)),
                        detail=req_detail,
                        cancel_event=cancel_event,
                    )
                    if r.get("ok") and r.get("image_data_url"):
                        last_screenshot = r
                elif action == "read_screen":
                    self._settle_after_input(cancel_event)
                    lines = self.visible_text(app_id=str(args.get("app_id") or ""), cancel_event=cancel_event,
                                              window_id=args.get("window_id") if type(args.get("window_id")) is int else None)
                    r = {"ok": bool(lines), "verified": bool(lines), "visible_text": lines,
                         "summary": f"Ekrandan {len(lines)} satır okundu." if lines else "Öndeki pencerede yazı okunamadı."}
                else:  # capture_screen
                    cap_detail = str(args.get("detail") or "compact")
                    r = self.capture_authorized_screen(
                        fresh=bool(args.get("fresh", True)),
                        detail=cap_detail,
                        changed_only=bool(args.get("changed_only", False)),
                        cancel_event=cancel_event,
                    )
                    if r.get("ok"):
                        last_screenshot = r
                ok_step = bool(r.get("ok"))
                entry = {
                    "index": idx,
                    "action": action,
                    "ok": ok_step,
                    "verified": bool(ok_step and r.get("verified")),
                    "summary": str(r.get("summary") or r.get("error") or "")[:240],
                }
                if r.get("unexpected_focus_change"):
                    entry["unexpected_focus_change"] = True
                if r.get("visible_text"):
                    entry["visible_text"] = r["visible_text"]
                if ok_step and clicked_text:
                    entry["clicked_text"] = clicked_text
                if ok_step and action == "press_key":
                    entry["key"] = str(args.get("key") or "")[:40]
                if action in ("get_app_state", "get_tree_page") and ok_step:
                    observation = r.get("untrusted")
                    if isinstance(observation, UntrustedContent):
                        entry["observation"] = UntrustedContent.wrap(
                            observation.source, observation.text, observation.origin_label, max_chars=2048,
                        ).to_safe_dict()
                    entry["snapshot_id"] = r.get("snapshot_id", "")
                if action in ("get_app_state", "perform_action", "set_value", "click", "type_text", "focus_app", "activate_window") and ok_step:
                    consecutive_nav_keys = 0
                if r.get("user_takeover"):
                    entry["user_takeover"] = True
                results.append(entry)
                if r.get("user_takeover"):  # never "continue on error" against the user's hand
                    all_ok = False
                    break
                if cancel_event and cancel_event.is_set():
                    return cancelled()
                if not ok_step or r.get("unexpected_focus_change"):
                    all_ok = False
                    if stop_on_error:
                        break
                if gap_s > 0 and idx + 1 < len(steps) and wait(gap_s):
                    return cancelled()
        finally:
            if lease_ctx is not None:
                lease_ctx.__exit__(None, None, None)
        elapsed_ms = int(round((time.monotonic() - t_batch_start) * 1000.0))
        out: dict[str, Any] = {
            "ok": all_ok,
            "verified": all_ok and all(step.get("verified") for step in results),
            # Not proof of the effect: it only says the interface was read after the last input of this call.
            "observed_after_input": all_ok and self._observed_after_input(results),
            "step_count": len(results),
            "nav_keys_sent": nav_keys_sent,
            "elapsed_ms": elapsed_ms,
            "steps": results,
            "summary": f"Toplu masaüstü dizisi ({sum(1 for x in results if x.get('ok'))}/{len(results)} başarılı, {elapsed_ms} ms): "
                       + " → ".join(f"{x.get('action')}({'ok' if x.get('ok') else 'hata'})" for x in results),
        }
        if results and results[-1].get("user_takeover"):
            out.update(user_takeover=True, error=TAKEOVER_TR, summary=f"{out['summary']}. {TAKEOVER_TR}")
        if last_screenshot:
            img_data = last_screenshot.get("image_data_url") or last_screenshot.get("image_url")
            if img_data:
                out["image_data_url"] = img_data
                out["image_url"] = img_data
                for k in ("width", "height", "frame_signature", "changed_region", "frame_changed_vs_previous"):
                    if k in last_screenshot:
                        out[k] = last_screenshot[k]
        return out

    def close(self) -> None:
        self.clear_raw_frame_cache()
        with self._lock:
            if self._client is not None:
                self._client.close()
                self._client = None
        if getattr(self, "_native_kwin", False):
            from . import kwin_native
            kwin_native.shutdown()

    def request_control_permission(self) -> dict[str, Any]:
        """Proactively trigger the official KDE RemoteDesktop Portal consent dialog when needed."""
        pi = self.portal_input
        if pi is None:
            return {
                "ok": False,
                "verified": False,
                "error": "Fiziksel masaüstü kontrol denetleyicisi bağlı değil.",
                "summary": "KDE RemoteDesktop Portal denetleyicisi kullanılamıyor.",
            }
        if ((self._input_allowed is not None and not self._input_allowed())
                or getattr(self.portal_session, "control_revoked", False)):
            return {
                "ok": False, "verified": False, "requires_portal_consent": True,
                "summary": "Fiziksel kontrolü yeniden başlatmak için Yaver arayüzündeki izin düğmesini kullan.",
            }
        if pi.active:
            return {
                "ok": True,
                "verified": True,
                "portal_input_active": True,
                "summary": "KDE RemoteDesktop Portal fiziksel kontrol izni zaten etkin.",
            }
        if pi.pending or getattr(self.portal_session, "pending", False):
            return {
                "ok": True,
                "verified": False,
                "portal_input_pending": True,
                "requires_portal_consent": True,
                "summary": "KDE RemoteDesktop Portal izin penceresi zaten açık; kullanıcının onaylaması bekleniyor.",
            }
        # Prefer the ONE unified RemoteDesktop+ScreenCast portal session (reusing saved remote-desktop.json
        # restore token!) and automatically upgrade any existing observation-only ScreenCast session!
        if self.portal_session is not None:
            unified = self.screen_share("start", automatic=False, require_control=True)
            if pi.active or getattr(self.portal_session, "pending", False):
                return {
                    "ok": bool(pi.active),
                    "verified": bool(pi.active),
                    "portal_input_active": bool(pi.active),
                    "portal_input_pending": bool(getattr(self.portal_session, "pending", False)),
                    "requires_portal_consent": not bool(pi.active),
                    "summary": unified.get("summary") or (
                        "Birleşik KDE ekran paylaşımı ve fiziksel kontrol izni etkinleştirildi."
                        if pi.active else "Birleşik KDE izin penceresi açıldı; kullanıcı onayı bekleniyor."
                    ),
                }
            # A denial or failed attachment must not trigger a second, input-only dialog.
            return {**unified, "ok": False, "verified": False, "do_not_retry": True}
        try:
            from ..security import Mode
            self._on_gui(lambda: pi.request_session(Mode.ROOT, explicit_gesture=True))
        except Exception as exc:
            return {
                "ok": False,
                "verified": False,
                "requires_portal_consent": True,
                "error": str(exc),
                "summary": f"KDE RemoteDesktop Portal izni başlatılamadı: {exc}",
            }
        return {
            "ok": True,
            "verified": False,
            "portal_input_pending": bool(pi.pending),
            "portal_input_active": bool(pi.active),
            "requires_portal_consent": not bool(pi.active),
            "summary": pi.status or "KDE RemoteDesktop Portal izin penceresi açıldı; kullanıcı onayı bekleniyor.",
        }

    def register_capabilities(self, registry: CapabilityRegistry, *, file_service=None) -> None:
        specs = [
            CapabilitySpec(
                name="desktop.screen_share_start",
                title_tr="KDE ekran paylaşımını başlat",
                description_tr="Kullanıcı paylaşım istediğinde mevcut KDE izin ve geçerli geri yükleme akışını açar; izin sonuçlanınca aynı görev sürer.",
                category="desktop", risk=RiskLevel.MEDIUM, read_only=False, requires_approval_in_root=True,
                input_schema={"type": "object", "additionalProperties": False},
                handler=lambda p, ctx, h: self._start_share_step(ctx, h),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.screen_share_status",
                title_tr="KDE ekran paylaşımının durumunu oku",
                description_tr="Mevcut ekran paylaşımının etkin veya KDE onayı bekliyor olduğunu okur; kare almaz.",
                category="desktop", risk=RiskLevel.READ_ONLY, read_only=True,
                input_schema={"type": "object", "additionalProperties": False},
                handler=lambda p, ctx, h: self.screen_share("status"),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.screen_share_stop",
                title_tr="KDE ekran paylaşımını durdur",
                description_tr="Kullanıcı istediğinde etkin ekran paylaşımını ve bağlı fiziksel kontrolü durdurur.",
                category="desktop", risk=RiskLevel.LOW, read_only=False,
                input_schema={"type": "object", "additionalProperties": False},
                handler=lambda p, ctx, h: self.screen_share("stop"),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.request_control_permission",
                title_tr="KDE fiziksel masaüstü kontrol izni iste",
                description_tr="Görünür tarayıcı/uygulama etkileşimi için izin gerektiğinde resmi KDE RemoteDesktop Portal onay penceresini proaktif olarak açar.",
                category="desktop", risk=RiskLevel.MEDIUM, read_only=False, requires_approval_in_root=False,
                input_schema={"type": "object", "additionalProperties": False},
                handler=lambda p, ctx, h: self.request_control_permission(),
                source="desktop_backend",
            ),

            CapabilitySpec(
                name="desktop.backend_status",
                title_tr="Masaüstü kontrol arka uç durumunu denetle",
                description_tr="Pinlenmiş computer-use-linux MCP ve yerel QtDBus masaüstü arka uçlarının durumunu raporlar.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: {
                    "ok": True,
                    "verified": True,
                    **self.backend_status(),
                    "summary": f"Masaüstü arka ucu: {self.backend_status()['primary_backend']} ({self.backend_status()['verification_note']})",
                },
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.doctor",
                title_tr="Wayland masaüstü algılama ve portal hazırlığını tanıla",
                description_tr="AT-SPI, KWin pencere kontrolü, ekran paylaşımı ve KDE RemoteDesktop Portal girdi durumunu raporlar.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.doctor(cancel_event=h.cancel_event),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.focused_window",
                title_tr="Odaktaki pencereyi oku",
                description_tr="KDE Plasma KWin üzerinde klavye odağındaki aktif pencerenin başlığını, uygulamasını ve PID bilgisini okur.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self._veil_titles(self.focused_window(cancel_event=h.cancel_event)),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.list_windows",
                title_tr="Açık masaüstü pencerelerini listele",
                description_tr="KDE Plasma KWin üzerindeki açık pencereleri, odak durumunu ve terminal/süreç metaverilerini listeler.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 40}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._veil_titles(self.list_windows(limit=int(p.get("limit", 25)), cancel_event=h.cancel_event)),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.get_app_state",
                title_tr="Uygulamanın canlı erişilebilirlik durumunu ve anlık görüntüsünü oku",
                description_tr="Hedef uygulamanın AT-SPI arayüz ağacını ve snapshot_id bilgisini okur (bayatlama korumalı).",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "app_name": {"type": "string", "maxLength": 120},
                        "pid": {"type": "integer", "minimum": 1},
                        "window_id": {"type": "integer", "minimum": 1},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.get_app_state(
                    app_name=str(p.get("app_name", "")),
                    pid=p.get("pid"),
                    window_id=p.get("window_id"),
                    include_screenshot=False,
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.get_tree_page",
                title_tr="AT-SPI erişilebilirlik ağacında daraltılmış arama/sayfalama yap",
                description_tr="Önceki desktop.get_app_state snapshot_id çıktısında query/role/offset ile hedefli AT-SPI öğesi arar.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["snapshot_id"],
                    "properties": {
                        "snapshot_id": {"type": "string", "maxLength": 120},
                        "query": {"type": "string", "maxLength": 120},
                        "role": {"type": "string", "maxLength": 60},
                        "interactive_only": {"type": "boolean"},
                        "offset": {"type": "integer", "minimum": 0},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.get_tree_page(
                    snapshot_id=str(p.get("snapshot_id", "")),
                    query=str(p.get("query", "")),
                    role=str(p.get("role", "")),
                    interactive_only=bool(p.get("interactive_only", True)),
                    offset=int(p.get("offset", 0) or 0),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.run_batch",
                title_tr="Ardışık güvenli masaüstü adımlarını tek çağrıda yürüt",
                description_tr="En fazla 16 adımı tek çağrıda yürütür. Sonraki adımı şimdiden bildiğin işte bunu seç: click + target_text yazı ekranda belirene dek bekler, hedef yoksa veya birden çoksa dizi o adımda durur ve ekranı bildirir; sonda read_screen görünen yazıları döndürür. target_id tam erişilebilir ad veya object_ref olmalı.",
                category="desktop",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["steps"],
                    "properties": {
                        "steps": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 16,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "action": {"type": "string", "enum": ["focus_app", "activate_window", "get_app_state", "get_tree_page", "perform_action", "set_value", "click", "hover", "type_text", "press_key", "scroll", "wait_for_change", "capture_screen", "read_screen"]},
                                    "args": {
                                        "type": "object",
                                        "x_model": {"type": "object", "description": "eylemin kendi aracının alanları"},
                                        "properties": {
                                            "purpose": {"type": "string", "maxLength": 160, "description": _INPUT_PURPOSE_DESC_TR},
                                            "app_id": {"type": "string", "maxLength": 120},
                                            "app_name": {"type": "string", "maxLength": 120},
                                            "title": {"type": "string", "maxLength": 240},
                                            "pid": {"type": "integer", "minimum": 1},
                                            "window_id": {"type": "integer", "minimum": 1},
                                            "query": {"type": "string", "maxLength": 120},
                                            "role": {"type": "string", "maxLength": 60},
                                            "target_id": {"type": "string", "maxLength": 160},
                                            "target_text": {"type": "string", "maxLength": 120},
                                            "action_name": {"type": "string", "maxLength": 60},
                                            "value": {"type": "string", "maxLength": 8000},
                                            "x": {"type": "integer", "minimum": -32768, "maximum": 32768},
                                            "y": {"type": "integer", "minimum": -32768, "maximum": 32768},
                                            "button": {"type": "string", "enum": ["left", "right", "middle"]},
                                            "click_count": {"type": "integer", "minimum": 1, "maximum": 3},
                                            "count": {"type": "integer", "minimum": 1, "maximum": 3},
                                            "coordinate_space": {"type": "string", "enum": ["logical", "global", "image", "crop"]},
                                            "expected_window_closed": {"type": "boolean"},
                                            "text": {"type": "string", "maxLength": 8000},
                                            "html": {"type": "string", "maxLength": 250000},
                                            "sanitize_symbols": {"type": "boolean"},
                                            "expected_title_contains": {"type": "string", "maxLength": 160},
                                            "observe_title": {"type": "boolean"},
                                            "key": {"type": "string", "minLength": 1, "maxLength": 40},
                                            "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                                            "intensity": {"type": "string", "enum": ["small", "normal", "fast", "very_fast", "browse"]},
                                            "pages": {"type": "integer", "minimum": 1, "maximum": 10},
                                            "steps": {"type": "integer", "minimum": 1, "maximum": 120},
                                            "wait_ms": {"type": "integer", "minimum": 0, "maximum": 2500},
                                            "timeout_ms": {"type": "integer", "minimum": 0, "maximum": 60000},
                                            "min_delta": {"type": "number", "minimum": 0.4, "maximum": 40.0},
                                            "settle_ms": {"type": "integer", "minimum": 0, "maximum": 600},
                                            "region": {"type": "array", "minItems": 4, "maxItems": 4,
                                                       "items": {"type": "integer", "minimum": 0}},
                                            "return_crop": {"type": "boolean"},
                                            "capture_change": {"type": "boolean"},
                                            "fresh": {"type": "boolean"},
                                            "changed_only": {"type": "boolean"},
                                            "detail": {"type": "string", "enum": ["balanced", "compact", "high"]},
                                        },
                                        "additionalProperties": False,
                                    },
                                    "sleep_ms": {"type": "integer", "minimum": 0, "maximum": 5000},
                                },
                                "additionalProperties": False,
                            },
                        },
                        "delay_ms": {"type": "integer", "minimum": 0, "maximum": 2000},
                        "stop_on_error": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.portal_run_batch(
                    steps=list(p.get("steps") or []),
                    delay_ms=int(p.get("delay_ms", 20) or 0),
                    stop_on_error=bool(p.get("stop_on_error", True)),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.show_step",
                title_tr="Yapılacak yeri ekranda göster ve kullanıcının adımını bekle",
                description_tr="Öğretirken veya birlikte ilerlerken gerçek ekranda tek bir denetimi çerçeveler, kısa açıklamasını yazar ve seslendirir, sonra kullanıcının adımını bekler ve yapılınca hemen döner; ardından yeni ekranı okuyup sonraki adıma geç. Girdi göndermez. `target_name` yeterlidir; yazısı olmayan simgede `region` da ver.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "message_tr": {"type": "string", "minLength": 3, "maxLength": 240, "description": "Tek adım: ne yapılacak ve neden."},
                        "region": {"type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "integer", "minimum": 0},
                                   "description": "[x, y, genişlik, yükseklik]; desktop.click ile aynı koordinatlar."},
                        "target_name": {"type": "string", "minLength": 1, "maxLength": 120,
                                        "description": "Denetimin ekranda yazan adı (yalnız simgeyse ne olduğu). Yer bununla doğrulanır."},
                        "app_id": {"type": "string", "maxLength": 160},
                    },
                    "required": ["message_tr", "target_name"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.show_user_step(
                    message_tr=str(p["message_tr"]), region=p.get("region"), target_name=str(p.get("target_name") or ""),
                    app_id=str(p.get("app_id") or ""), cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.wait_for_change",
                title_tr="Dinamik ekran değişimini bekle (sabit bekleme olmadan)",
                description_tr="PipeWire ekran akışını izleyerek ekranda anlamlı görsel değişim oluşup oturduğu anda döner; sabit beklemeleri ve tekrarlı ekran görüntüsü sorgularını kaldırır.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "timeout_ms": {"type": "integer", "minimum": 0, "maximum": 60000},
                        "min_delta": {"type": "number", "minimum": 0, "maximum": 100},
                        "settle_ms": {"type": "integer", "minimum": 0, "maximum": 600},
                        "region": {"type": "array", "minItems": 4, "maxItems": 4,
                                   "items": {"type": "integer", "minimum": 0},
                                   "description": "Yalnız bu mantıksal ekran alanını izle [x, y, genişlik, yükseklik]. Görsel döndürmez."},
                        "return_crop": {"type": "boolean"},
                        "detail": {"type": "string", "enum": ["compact", "balanced", "high"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.wait_for_screen_change(
                    timeout_ms=max(120, min(8000, int(p.get("timeout_ms", 2500) or 2500))),
                    min_delta=max(0.4, min(40.0, float(p.get("min_delta", 1.6) or 1.6))),
                    settle_ms=int(p.get("settle_ms", 100)),
                    region=p.get("region"),
                    return_crop=bool(p.get("return_crop", True)),
                    detail=str(p.get("detail", "compact") or "compact"),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.capture_screen",
                title_tr="Yetkili ekran paylaşımından yüksek netlikte güncel kare ve isteğe bağlı OCR al",
                description_tr="Etkin KDE ekran paylaşımından yüksek netlikte genel görünüm karesi alır. Sayfa yüklenmesi sonrası taze kare için fresh=true, wait_ms veya wait_for_stable=true; yalnızca değişen küçük bölge için changed_only=true kullanılabilir. Küçük sayılar/rozetler için desktop.inspect_region kullan.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "run_ocr": {"type": "boolean"},
                        "fresh": {"type": "boolean"},
                        "wait_ms": {"type": "integer", "minimum": 0, "maximum": 3000},
                        "wait_for_stable": {"type": "boolean"},
                        "changed_only": {"type": "boolean"},
                        "detail": {"type": "string", "enum": ["balanced", "high", "compact"]},
                        "progress_tr": {"type": "string", "maxLength": 140},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._with_seen_pictures(h.cancel_event, self.capture_authorized_screen(
                    run_ocr=bool(p.get("run_ocr", False)),
                    fresh=bool(p.get("fresh", False)),
                    wait_ms=int(p.get("wait_ms", 0) or 0),
                    wait_for_stable=bool(p.get("wait_for_stable", False)),
                    detail=str(p.get("detail", "balanced") or "balanced"),
                    changed_only=bool(p.get("changed_only", False)),
                    progress_tr=str(p.get("progress_tr", "") or ""),
                    cancel_event=h.cancel_event,
                )),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.inspect_region",
                title_tr="Ekranın belirli bölgesini özgün çözünürlükte kırp, büyüt ve isteğe bağlı OCR ile doğrula",
                description_tr="Ekran bölgesini özgün kareden kırpıp yerelde büyütür ve kontrastını iyileştirir. Varsayılan run_ocr=false; yalnız küçük/soluk metin doğrulamasında run_ocr=true (gerekirse cross_check_ocr=true).",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "x": {"type": "number", "minimum": -32768, "maximum": 32768},
                        "y": {"type": "number", "minimum": -32768, "maximum": 32768},
                        "width": {"type": "number", "minimum": 0.01, "maximum": 7680},
                        "height": {"type": "number", "minimum": 0.01, "maximum": 4320},
                        "coordinate_space": {"type": "string", "enum": ["logical", "global", "normalized", "image", "original_px"]},
                        "preset": {"type": "string", "enum": ["window", "top_left", "top_right", "bottom_left", "bottom_right", "center", "header", "top_half", "bottom_half", "left_half", "right_half"]},
                        "zoom": {"type": "number", "minimum": 1.0, "maximum": 4.0},
                        "enhance": {"type": "string", "enum": ["auto", "none", "contrast", "dark_ui", "sharpen"]},
                        "fresh": {"type": "boolean"},
                        "wait_ms": {"type": "integer", "minimum": 0, "maximum": 3000},
                        "run_ocr": {"type": "boolean"},
                        "cross_check_ocr": {"type": "boolean"},
                        "include_atspi": {"type": "boolean"},
                        "progress_tr": {"type": "string", "maxLength": 140},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._with_seen_pictures(h.cancel_event, self.inspect_screen_region(
                    x=p.get("x"),
                    y=p.get("y"),
                    width=p.get("width"),
                    height=p.get("height"),
                    coordinate_space=str(p.get("coordinate_space", "logical") or "logical"),
                    preset=str(p.get("preset", "") or ""),
                    zoom=float(p.get("zoom", 2.5) if p.get("zoom") is not None else 2.5),
                    enhance=str(p.get("enhance", "auto") or "auto"),
                    fresh=bool(p.get("fresh", False)),
                    wait_ms=int(p.get("wait_ms", 0) or 0),
                    run_ocr=bool(p.get("run_ocr", False)),
                    cross_check_ocr=bool(p.get("cross_check_ocr", False)),
                    include_atspi=bool(p.get("include_atspi", False)),
                    progress_tr=str(p.get("progress_tr", "") or ""),
                    cancel_event=h.cancel_event,
                )),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.ocr_image",
                title_tr="Çalışma alanındaki PNG görüntüsünden yerel OCR ile metin çıkar",
                description_tr="RapidOCR/Tesseract kullanarak çalışma alanındaki bir PNG dosyasından çevrimdışı metin çıkarır.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 260}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.ocr_workspace_image(str(p["path"]), file_service=file_service),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.activate_window",
                title_tr="Belirli bir masaüstü penceresini odakla",
                description_tr="app_id, başlık, PID veya pencere kimliğine göre açık pencereyi öne getirir.",
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "app_id": {"type": "string", "maxLength": 120},
                        "title": {"type": "string", "maxLength": 160},
                        "pid": {"type": "integer", "minimum": 1},
                        "window_id": {"type": "integer", "minimum": 1},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.activate_window(
                    app_id=str(p.get("app_id", "")),
                    title=str(p.get("title", "")),
                    pid=p.get("pid"),
                    window_id=p.get("window_id"),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.move_window",
                title_tr="Açık masaüstü penceresini taşı",
                description_tr="KWin üzerinden belirtilen pencereyi (x, y) koordinatına taşır.",
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["x", "y"],
                    "properties": {
                        "x": {"type": "integer", "minimum": -7680, "maximum": 7680},
                        "y": {"type": "integer", "minimum": -4320, "maximum": 4320},
                        "app_id": {"type": "string", "maxLength": 120},
                        "title": {"type": "string", "maxLength": 240},
                        "pid": {"type": "integer", "minimum": 1},
                        "window_id": {"type": "integer", "minimum": 1},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.move_window(
                    x=int(p["x"]),
                    y=int(p["y"]),
                    app_id=str(p.get("app_id", "")),
                    title=str(p.get("title", "")),
                    pid=p.get("pid"),
                    window_id=p.get("window_id"),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.set_window_state",
                title_tr="Pencere durumunu değiştir",
                description_tr="Bir KDE Wayland penceresini büyütür, tam ekrana alır, geri yükler, küçültür veya odaklar. Sonucu KWin üzerinden doğrular.",
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["action"],
                    "properties": {
                        "action": {"type": "string", "enum": ["maximize", "fullscreen", "restore", "minimize", "focus"]},
                        "app_id": {"type": "string", "maxLength": 120},
                        "title": {"type": "string", "maxLength": 240},
                        "pid": {"type": "integer", "minimum": 1},
                        "window_id": {"type": "integer", "minimum": 1},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.set_window_state(**p, cancel_event=h.cancel_event),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.resize_window",
                title_tr="Açık masaüstü penceresini boyutlandır",
                description_tr="KWin üzerinden belirtilen pencerenin genişlik ve yüksekliğini değiştirir.",
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["width", "height"],
                    "properties": {
                        "width": {"type": "integer", "minimum": 240, "maximum": 3840},
                        "height": {"type": "integer", "minimum": 180, "maximum": 2160},
                        "app_id": {"type": "string", "maxLength": 120},
                        "title": {"type": "string", "maxLength": 240},
                        "pid": {"type": "integer", "minimum": 1},
                        "window_id": {"type": "integer", "minimum": 1},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.resize_window(
                    width=int(p["width"]),
                    height=int(p["height"]),
                    app_id=str(p.get("app_id", "")),
                    title=str(p.get("title", "")),
                    pid=p.get("pid"),
                    window_id=p.get("window_id"),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.perform_action",
                title_tr="Uygulama öğesinde semantik AT-SPI eylemi uygula",
                description_tr="get_app_state ile alınan snapshot_id/element_index veya semantik seçiciyle tıklama/eylem uygular.",
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "maxLength": 40},
                        "snapshot_id": {"type": "string", "maxLength": 80},
                        "element_index": {"type": "integer", "minimum": 0, "maximum": 5000},
                        "app_id": {"type": "string", "maxLength": 120},
                        "name": {"type": "string", "maxLength": 160},
                        "role": {"type": "string", "maxLength": 60},
                        "purpose": {"type": "string", "maxLength": 160, "description": _INPUT_PURPOSE_DESC_TR},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.perform_semantic_action(
                    action=str(p.get("action", "click")),
                    snapshot_id=str(p.get("snapshot_id", "")),
                    element_index=p.get("element_index"),
                    app_id=str(p.get("app_id", "")),
                    name=str(p.get("name", "")),
                    role=str(p.get("role", "")),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.set_value",
                title_tr="Uygulama metin alanına semantik değer yaz",
                description_tr="AT-SPI üzerinden erişilebilir bir metin/değer alanını güvenle doldurur (parola pencereleri engelli).",
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["value"],
                    "properties": {
                        "value": {"type": "string", "maxLength": 2000},
                        "snapshot_id": {"type": "string", "maxLength": 80},
                        "element_index": {"type": "integer", "minimum": 0, "maximum": 5000},
                        "app_id": {"type": "string", "maxLength": 120},
                        "name": {"type": "string", "maxLength": 160},
                        "role": {"type": "string", "maxLength": 60},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.set_semantic_value(
                    value=str(p["value"]),
                    snapshot_id=str(p.get("snapshot_id", "")),
                    element_index=p.get("element_index"),
                    app_id=str(p.get("app_id", "")),
                    name=str(p.get("name", "")),
                    role=str(p.get("role", "")),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.hover",
                title_tr="KDE Portal üzerinden fareyi tıklamadan bir öğenin üzerine getir ve açılır önizlemeyi oku",
                description_tr="İmleci tıklamadan hedefe taşır, tooltip/önizlemeyi bekler (wait_ms); capture_change=true ise değişen bölgeyi aynı çağrıda döndürür.",
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["x", "y"],
                    "properties": {
                        "x": {"type": "integer", "minimum": -32768, "maximum": 32768},
                        "y": {"type": "integer", "minimum": -32768, "maximum": 32768},
                        "wait_ms": {"type": "integer", "minimum": 100, "maximum": 2500},
                        "capture_change": {"type": "boolean"},
                        "run_ocr": {"type": "boolean"},
                        "window_id": {"type": "integer", "minimum": 1},
                        "app_id": {"type": "string", "maxLength": 120},
                        "coordinate_space": {"type": "string", "enum": ["logical", "global", "image", "crop"]},
                        "progress_tr": {"type": "string", "maxLength": 140},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.portal_hover(
                    x=int(p["x"]),
                    y=int(p["y"]),
                    wait_ms=int(p.get("wait_ms", 450) or 450),
                    capture_change=bool(p.get("capture_change", True)),
                    run_ocr=bool(p.get("run_ocr", False)),
                    window_id=p.get("window_id"),
                    app_id=str(p.get("app_id", "")),
                    coordinate_space=str(p.get("coordinate_space", "logical")),
                    progress_tr=str(p.get("progress_tr", "") or ""),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.click",
                title_tr="KDE Portal üzerinden fiziksel fare tıklaması yap",
                description_tr="Yetkili KDE Portal oturumunda fare tıklaması yapar. Hedefin üstünde yazı varsa koordinat arama: target_text ver, Yaver yerini o anki ekranda bulur. Yazısız simgede x,y ver. Hedef pencerenin kapanması bekleniyorsa expected_window_closed=true kullan. AT-SPI screen_center ve KWin sınırları için 'global', seçili ekran için 'logical', görüntü için 'image', son kırpım için 'crop' kullan.",
                category="desktop",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "target_text": {"type": "string", "maxLength": 120},
                        "x": {"type": "integer", "minimum": -32768, "maximum": 32768},
                        "y": {"type": "integer", "minimum": -32768, "maximum": 32768},
                        "button": {"type": "string", "enum": ["left", "right", "middle"]},
                        "click_count": {"type": "integer", "minimum": 1, "maximum": 3},
                        "app_id": {"type": "string", "maxLength": 120},
                        "window_id": {"type": "integer", "minimum": 1},
                        "coordinate_space": {"type": "string", "enum": ["logical", "global", "image", "crop"]},
                        "expected_window_closed": {"type": "boolean"},
                        "purpose": {"type": "string", "maxLength": 160, "description": _INPUT_PURPOSE_DESC_TR},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._click_call(p, h),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.scroll",
                title_tr="KDE Portal üzerinden uyarlamalı hızlı/kontrollü kaydırma ve görsel doğrulama",
                description_tr="Hedef pencereyi odaklayıp içerik alanı üzerinde uyarlamalı kaydırma yapar; gerçek içerik kaymasını (px / görünüm oranı) ölçer ve gerekirse tek araç çağrısında yerel olarak hızını ayarlar. intensity: small (biraz), normal (standart), fast (hızlı), very_fast (baya aşağı), browse (yavaş gezinme, dur deyince anında kesilir).",
                category="desktop",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["direction"],
                    "properties": {
                        "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                        "intensity": {"type": "string", "enum": ["small", "normal", "fast", "very_fast", "browse"]},
                        "browse_seconds": {"type": "number", "minimum": 0, "maximum": 15},
                        "x": {"type": "integer", "minimum": -32768, "maximum": 32768},
                        "y": {"type": "integer", "minimum": -32768, "maximum": 32768},
                        "pages": {"type": "integer", "minimum": 1, "maximum": 10},
                        "steps": {"type": "integer", "minimum": 1, "maximum": 120},
                        "app_id": {"type": "string", "maxLength": 120},
                        "window_id": {"type": "integer", "minimum": 1},
                        "coordinate_space": {"type": "string", "enum": ["logical", "global", "image"]},
                        "capture_after": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.portal_scroll(
                    direction=str(p["direction"]),
                    intensity=str(p.get("intensity", "normal")),
                    browse_seconds=float(p.get("browse_seconds", 0.0)),
                    x=p.get("x"),
                    y=p.get("y"),
                    pages=int(p.get("pages", 1)),
                    steps=p.get("steps"),
                    app_id=str(p.get("app_id", "")),
                    window_id=p.get("window_id"),
                    coordinate_space=str(p.get("coordinate_space", "logical")),
                    capture_after=p.get("capture_after"),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.type_text",
                title_tr="KDE Portal üzerinden fiziksel klavyeyle metin yaz",
                description_tr="Yetkili KDE Portal oturumunda odaktaki alana Unicode metin yazar. Zengin düzenleyicide html de ver. html_offered yalnız pano teslimidir; düzenleyiciyi geri oku.",
                category="desktop",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["text"],
                    "properties": {
                        "text": {"type": "string", "minLength": 1, "maxLength": 8000},
                        "html": {"type": "string", "maxLength": 250000},
                        "app_id": {"type": "string", "maxLength": 120},
                        "window_id": {"type": "integer", "minimum": 1},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.portal_type_text(
                    text=str(p["text"]),
                    html=str(p.get("html", "") or ""),
                    app_id=str(p.get("app_id", "")),
                    window_id=p.get("window_id"),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.paste_image",
                title_tr="Odaktaki düzenleyiciye görsel yapıştır",
                description_tr="Çalışma alanındaki veya üretilen PNG/JPEG/WEBP görselini yetkili KDE panosundan odaktaki uygulamaya yapıştırır. Hedef pencere kimliği gerekir. Yapıştırma sonrası hedef uygulamada göründüğünü doğrula.",
                category="desktop",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["path", "app_id", "window_id"],
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 4096},
                        "app_id": {"type": "string", "minLength": 1, "maxLength": 120},
                        "window_id": {"type": "integer", "minimum": 1},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.portal_paste_image(
                    path=p["path"], app_id=p["app_id"], window_id=p["window_id"],
                    workspace_root=ctx.get("workspace_root") or "", file_service=file_service,
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.navigate_yaver_showcase",
                title_tr="Yaver vitrin sayfasına geç",
                description_tr="Yaver'i tanıtım için salt-okunur sayfalara geçirir (ayar/onay/mod kapalı).",
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=True,
                reversible=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["page"],
                    "properties": {
                        "page": {
                            "type": "string",
                            "enum": ["yaver", "chat", "system", "security", "automations", "learning", "software", "hardware", "activity"],
                        },
                        "privacy_mask": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.navigate_yaver_showcase(
                    page=str(p["page"]),
                    privacy_mask=bool(p.get("privacy_mask", False)),
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.press_key",
                title_tr="KDE Portal üzerinden fiziksel tuş veya kısayol gönder",
                description_tr="Yalnız yetkili KDE RemoteDesktop Portal oturumunda Root onayıyla kısayol/tuş (ör. Ctrl+K, Return) gönderir.",
                category="desktop",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["key"],
                    "properties": {
                        "key": {"type": "string", "minLength": 1, "maxLength": 40},
                        "window_id": {"type": "integer", "minimum": 1},
                        "app_id": {"type": "string", "maxLength": 120},
                        "observe_title": {"type": "boolean", "description": "Ölçek gibi bir değer pencere başlığındaysa önceki ve sonraki başlığı gözle."},
                        "purpose": {"type": "string", "maxLength": 160, "description": _INPUT_PURPOSE_DESC_TR},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.portal_press_key(
                    key=str(p["key"]),
                    window_id=p.get("window_id"),
                    app_id=str(p.get("app_id", "")),
                    observe_title=bool(p.get("observe_title", False)),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.file_dialog_select",
                title_tr="Açık KDE dosya penceresine dosya yolu ver (yükle/aç/kaydet)",
                description_tr=(
                    "Açık KDE dosya penceresine (yükle/aç/kaydet; ekran görüntüsünde görünmez) yetkili yerel yolu yazıp onaylar. "
                    "Önce sayfadaki yükle/gözat düğmesine bas. mode: open, save (yeni dosya), folder. Çoklu seçim: paths."),
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 500},
                        "paths": {"type": "array", "maxItems": 10, "items": {"type": "string", "minLength": 1, "maxLength": 500}},
                        "mode": {"type": "string", "enum": ["open", "save", "folder"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.file_dialog_select(
                    path=str(p.get("path") or ""), paths=p.get("paths"), mode=str(p.get("mode") or "open"), file_service=file_service,
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
            CapabilitySpec(
                name="desktop.drag",
                title_tr="KDE Portal üzerinden fiziksel fare sürükleme yap",
                description_tr="Yalnız yetkili KDE RemoteDesktop Portal oturumunda Root onayıyla başlangıçtan bitişe sürükler.",
                category="desktop",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["start_x", "start_y", "end_x", "end_y"],
                    "properties": {
                        "start_x": {"type": "integer", "minimum": 0, "maximum": 7680},
                        "start_y": {"type": "integer", "minimum": 0, "maximum": 4320},
                        "end_x": {"type": "integer", "minimum": 0, "maximum": 7680},
                        "end_y": {"type": "integer", "minimum": 0, "maximum": 4320},
                        "app_id": {"type": "string", "maxLength": 120},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.portal_drag(
                    start_x=int(p["start_x"]),
                    start_y=int(p["start_y"]),
                    end_x=int(p["end_x"]),
                    end_y=int(p["end_y"]),
                    app_id=str(p.get("app_id", "")),
                    cancel_event=h.cancel_event,
                ),
                source="desktop_backend",
            ),
        ]
        for spec in specs:
            registry.register(spec, replace=True)
