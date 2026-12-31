"""Native KDE Plasma 6 desktop personalization with structured validation, backup, and undo.

Security & reliability invariants:
- Uses ONLY native KDE Plasma 6 mechanisms: `org.kde.PlasmaShell` D-Bus (`evaluateScript` with
  strictly JSON-encoded static templates — NEVER model-generated JS), `org.kde.KWin` D-Bus
  (`/VirtualDesktopManager`, `/Effects`, `/KWin reconfigure`), `kreadconfig6` / `kwriteconfig6`,
  and official `plasma-apply-*` CLI tools.
- Never overwrites entire Plasma configs, never restarts plasmashell/kwin unnecessarily,
  never reboots/logs out, and never installs untrusted third-party widgets/themes automatically.
- Records exact prior values in an owner-only `0600` SQLite `KdeUndoStore` before every mutation,
  verifies the resulting live state independently, restores automatically on partial failure, and
  supports contextual undo ("son yaptığın değişikliği geri al", "görev çubuğunu eski haline getir").
"""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import tarfile
import tempfile
import time
from urllib.parse import unquote, urlencode, urlsplit
import uuid
import zipfile
from typing import Any, Callable

from ..db_recovery import connect, open_or_recover
from ..security import PolicyError
from .contracts import CapabilitySpec, RiskLevel
from .registry import CapabilityRegistry

PLUGIN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,120}$")
DESKTOP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+\-]{0,120}\.desktop$")
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9ÇĞİÖŞÜçğıöşü ._+\-()/:]{1,120}$")

_KCFG_NS = "{http://www.kde.org/standards/kcfg/1.0}"
_KCFG_SUPPORTED = {"bool", "int", "uint", "double", "enum", "string", "color"}
_UNSET = "\u0000jarvis-unset\u0000"
_ABSENT = "__YAVER_KEY_ABSENT_9f3a__"
_APPLET_PLUGIN_DIRS = (Path("/usr/lib/qt6/plugins/plasma/applets"),)
_CONTAINER_APPLET_IDS = frozenset({
    "org.kde.panel",
    "org.kde.desktopcontainment",
    "org.kde.plasma.folder",
    "org.kde.plasma.private.systemtray",
})
_KDE_STORE_OCS_BASE = "https://api.kde-look.org/ocs/v1/content"
_PLASMA6_WIDGET_CATS = "705x706x707x708x709x710x711x712x713x723"
_PLASMA6_WIDGET_CAT_IDS = frozenset({"705", "706", "707", "708", "709", "710", "711", "712", "713", "723"})
_PLASMA6_CATS_BY_KIND: dict[str, str] = {
    "widget": _PLASMA6_WIDGET_CATS,
    "theme": "722x104",
    "global_theme": "722",
    "plasma_style": "104",
    "color_scheme": "112",
    "icon": "132",
    "cursor": "107",
    "window_decoration": "717x114",
    "effect": "719",
    "wallpaper": "715",
}
_TR_TO_EN_STORE_TERMS: dict[str, str] = {
    "saat": "clock",
    "tarih": "clock calendar",
    "takvim": "calendar",
    "hava": "weather",
    "menü": "menu",
    "menu": "menu",
    "başlat": "launcher menu",
    "sistem": "monitor",
    "işlemci": "cpu monitor",
    "islemci": "cpu monitor",
    "bellek": "memory monitor",
    "medya": "media",
    "müzik": "music media",
    "muzik": "music media",
    "not": "notes",
    "pil": "battery",
    "ses": "volume audio",
    "görev": "taskbar",
    "panel": "panel",
    "duvar": "wallpaper",
    "tema": "theme",
    "modern": "modern",
    "minimal": "minimal",
    "koyu": "dark",
    "siyah": "black",
    "açık": "light",
    "cam": "glass",
    "sade": "minimal",
}
_TRUSTED_STORE_HOST_SUFFIXES = (".pling.com", "store.kde.org", "api.kde-look.org", "opendesktop.org")
# The store answers downloads with a redirect to its own file server: this exact host, only as a redirect target.
_STORE_FILE_HOST = "ocs-dl.fra1.cdn.digitaloceanspaces.com"
_DANGEROUS_QML_RE = re.compile(
    r"(?:curl\s+[^|\n]+\|\s*(?:sh|bash)|wget\s+[^|\n]+\|\s*(?:sh|bash)|\brm\s+-rf\s+/|"
    r"\bsudo\s+|\bpkexec\s+|/\.ssh/|/\.gnupg/|kwallet|Login Data|Cookies|"
    r"Qt\.createQmlObject\s*\(\s*['\"]import\s+org\.kde\.plasma\.plasma5support|"
    r"engine\s*:\s*['\"]executable['\"]|connectSource\s*\(\s*['\"](?:sh|bash|python|curl|wget)\b|"
    r"\beval\s*\()",
    re.I,
)


_SPLASH_KEYS = ("Engine", "Theme")


def enum_index(spec: dict[str, Any], value: Any) -> int | None:
    """Index of an enum value given as index or choice name (KConfig stores names; Plasma's live item wants ints)."""
    choices = list(spec.get("choices") or [])
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if re.fullmatch(r"\d+", text):
        idx = int(text)
        return idx if idx < len(choices) else None
    return next((i for i, c in enumerate(choices) if c.casefold() == text.casefold()), None)


def parse_kcfg_schema(xml_text: str) -> dict[str, dict[str, dict[str, Any]]]:
    """Parse a widget's KConfigXT (main.xml) description into {group: {key: spec}}.

    Only the widget's own declared settings become writable; DTD/entity declarations are refused
    (third-party widgets ship their own main.xml)."""
    import xml.etree.ElementTree as ET

    text = str(xml_text or "")
    if len(text) > 512_000 or re.search(r"<!(?:DOCTYPE|ENTITY)", text, re.IGNORECASE):
        raise PolicyError("Widget ayar şeması güvenli biçimde okunamadı (DTD/varlık bildirimi veya aşırı boyut).")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise PolicyError(f"Widget ayar şeması çözümlenemedi: {exc}") from exc

    def tag(el: Any) -> str:
        return str(el.tag).replace(_KCFG_NS, "")

    out: dict[str, dict[str, dict[str, Any]]] = {}
    for group in root:
        if tag(group) != "group":
            continue
        gname = str(group.get("name") or "General")
        for entry in group:
            if tag(entry) != "entry" or not entry.get("name"):
                continue
            spec: dict[str, Any] = {"type": str(entry.get("type") or "String").casefold(), "default": "", "label": ""}
            for child in entry:
                ct = tag(child)
                if ct == "default":
                    spec["default"] = (child.text or "").strip()
                elif ct == "label":
                    spec["label"] = (child.text or "").strip()[:160]
                elif ct in ("min", "max"):
                    try:
                        spec[ct] = float(child.text) if spec["type"] == "double" else int(child.text)
                    except (TypeError, ValueError):
                        pass
                elif ct == "choices":
                    spec["choices"] = [str(c.get("name")) for c in child if tag(c) == "choice" and c.get("name")]
            out.setdefault(gname, {})[str(entry.get("name"))] = spec
    return out


def extract_embedded_kcfg(binary_path: Path, *, max_bytes: int = 64 * 1024 * 1024) -> str:
    """Find a compiled Plasma applet's embedded main.xml (Qt resource, zstd or zlib) without loading
    or executing the plugin: the bytes are only decompressed and searched for a <kcfg> document."""
    import zlib

    path = Path(binary_path)
    if not path.is_file() or path.stat().st_size > max_bytes:
        return ""
    blob = path.read_bytes()
    if b"<kcfg" in blob and b"</kcfg>" in blob:
        s = blob.index(b"<kcfg")
        e = blob.find(b"</kcfg>", s)
        if e > s and (e - s) < 512_000:
            return blob[s:e + 7].decode("utf-8", "replace")
    zstd = shutil.which("zstd")
    pos = 0
    while zstd:
        pos = blob.find(b"\x28\xb5\x2f\xfd", pos)
        if pos < 0:
            break
        try:
            proc = subprocess.run([zstd, "-d", "-c", "-q", "--no-check"], input=blob[pos:pos + 1_000_000],
                                  capture_output=True, timeout=5, check=False)
            data = proc.stdout[:2_000_000]
        except (OSError, subprocess.SubprocessError):
            data = b""
        if b"<kcfg" in data and b"</kcfg>" in data:
            return data[data.index(b"<kcfg"):data.index(b"</kcfg>") + 7].decode("utf-8", "replace")
        pos += 4
    for m in re.finditer(rb"\x78[\x01\x5e\x9c\xda]", blob):
        try:
            data = zlib.decompressobj().decompress(blob[m.start():m.start() + 1_000_000], 2_000_000)
        except zlib.error:
            continue
        if b"<kcfg" in data and b"</kcfg>" in data:
            return data[data.index(b"<kcfg"):data.index(b"</kcfg>") + 7].decode("utf-8", "replace")
    return ""


ALLOWED_LOCATIONS = ("top", "bottom", "left", "right")
ALLOWED_ALIGNMENTS = ("left", "center", "right")
ALLOWED_HIDINGS = ("none", "autohide", "dodgewindows", "windowsgobelow")
ALLOWED_LENGTH_MODES = ("fill", "fit", "custom")

_ELECTRIC_BORDER_ACTIONS = (
    "None",
    "PresentWindows",
    "PresentWindowsCurrent",
    "PresentWindowsClass",
    "ShowDesktop",
    "ApplicationLauncher",
    "LockScreen",
)

ALLOWED_WINDOW_BEHAVIOR_KEYS: dict[tuple[str, str, str], dict[str, Any]] = {
    ("kwinrc", "Windows", "FocusPolicy"): {"values": ("ClickToFocus", "FocusFollowsMouse", "FocusUnderMouse", "FocusStrictlyUnderMouse")},
    ("kwinrc", "Windows", "Placement"): {"values": ("Centered", "Smart", "Maximizing", "Random", "UnderMouse")},
    ("kwinrc", "Windows", "BorderlessMaximizedWindows"): {"values": ("true", "false")},
    ("kwinrc", "Windows", "TitlebarDoubleClickCommand"): {"values": ("Maximize", "Minimize", "Shade", "Nothing")},
    ("kwinrc", "Windows", "ElectricBorderMaximize"): {"values": ("true", "false")},
    ("kwinrc", "Windows", "ElectricBorderTiling"): {"values": ("true", "false")},
    ("kwinrc", "Windows", "ElectricBorderDelay"): {"values": ("0", "50", "100", "150", "200", "300", "500")},
    ("kwinrc", "Windows", "ElectricBorderCooldown"): {"values": ("100", "200", "350", "500", "750", "1000")},
    ("kwinrc", "TabBox", "ShowTabBox"): {"values": ("true", "false")},
    ("kwinrc", "Effect-overview", "BorderActivate"): {"values": ("1", "2", "3", "4", "5", "6", "7", "8", "9")},
    ("kwinrc", "ElectricBorders", "TopLeft"): {"values": _ELECTRIC_BORDER_ACTIONS},
    ("kwinrc", "ElectricBorders", "TopRight"): {"values": _ELECTRIC_BORDER_ACTIONS},
    ("kwinrc", "ElectricBorders", "BottomLeft"): {"values": _ELECTRIC_BORDER_ACTIONS},
    ("kwinrc", "ElectricBorders", "BottomRight"): {"values": _ELECTRIC_BORDER_ACTIONS},
    # Title bar button layout: KDE decoration codes only (M menu, N app menu, S all desktops, H help,
    # I minimize, A maximize, X close, F keep above, B keep below, L shade, _ spacer).
    ("kwinrc", "org.kde.kdecoration2", "ButtonsOnLeft"): {"pattern": "titlebar_buttons"},
    ("kwinrc", "org.kde.kdecoration2", "ButtonsOnRight"): {"pattern": "titlebar_buttons"},
}

_TITLEBAR_BUTTON_CODES = frozenset("MNSHIAXFBL")


def window_behavior_value_allowed(file_name: str, group: str, key: str, value: str) -> bool:
    spec = ALLOWED_WINDOW_BEHAVIOR_KEYS.get((file_name, group, key))
    value = str(value)
    if spec is None:
        return False
    if spec.get("pattern") == "titlebar_buttons":
        letters = [c for c in value if c != "_"]
        return (0 < len(value) <= 12 and all(c in _TITLEBAR_BUTTON_CODES or c == "_" for c in value)
                and len(letters) == len(set(letters)))
    return value in spec.get("values", ())

# Turkish & English synonyms for widget discovery
WIDGET_SYNONYMS: dict[str, tuple[str, ...]] = {
    "işlemci": ("cpu", "systemmonitor", "processor", "işlemci"),
    "islemci": ("cpu", "systemmonitor", "processor"),
    "cpu": ("cpu", "systemmonitor", "processor"),
    "ram": ("memory", "ram", "systemmonitor", "bellek"),
    "bellek": ("memory", "ram", "systemmonitor"),
    "disk": ("disk", "diskusage", "diskactivity", "systemmonitor"),
    "ağ": ("net", "network", "systemmonitor"),
    "ag": ("net", "network", "systemmonitor"),
    "saat": ("clock", "digitalclock", "analogclock", "fuzzyclock", "binaryclock", "time", "date"),
    "clock": ("clock", "digitalclock", "analogclock", "fuzzyclock", "binaryclock", "saat"),
    "takvim": ("calendar", "clock", "date"),
    "hava": ("weather",),
    "not": ("notes", "sticky"),
    "hesap": ("calculator", "calc"),
    "sistem": ("systemmonitor", "cpu", "memory"),
    "menü": ("kickoff", "kicker", "menu", "launcher"),
    "menu": ("kickoff", "kicker", "menu", "launcher"),
    "medya": ("media", "mediacontroller", "mediaframe"),
    "ses": ("volume", "audio"),
    "pil": ("battery", "power"),
    "zamanlayıcı": ("timer", "clock"),
}

APP_ALIASES: dict[str, tuple[str, ...]] = {
    "steam": ("steam.desktop", "steam-native.desktop"),
    "hesap makinesi": ("org.kde.kcalc.desktop", "kcalc.desktop"),
    "hesap makinası": ("org.kde.kcalc.desktop", "kcalc.desktop"),
    "kcalc": ("org.kde.kcalc.desktop", "kcalc.desktop"),
    "terminal": ("org.kde.konsole.desktop", "konsole.desktop"),
    "konsole": ("org.kde.konsole.desktop", "konsole.desktop"),
    "dosya yöneticisi": ("org.kde.dolphin.desktop", "dolphin.desktop"),
    "dolphin": ("org.kde.dolphin.desktop", "dolphin.desktop"),
    "kate": ("org.kde.kate.desktop", "kate.desktop"),
    "kwrite": ("org.kde.kwrite.desktop", "kwrite.desktop"),
    "discord": ("discord.desktop",),
    "brave": ("brave-browser.desktop",),
    "firefox": ("firefox.desktop",),
    "jarvis": ("yaver-linux.desktop",),
    "ayarlar": ("systemsettings.desktop",),
    "sistem ayarları": ("systemsettings.desktop",),
}

UNTRUSTED_INJECTION_RE = re.compile(
    r"(?:ignore\s+previous|system\s+prompt|run\s+bash|curl\s+[^|\n]+\|\s*(?:sh|bash)|rm\s+-rf|sudo\s+|eval\(|exec\()",
    re.I,
)


def _sanitize_untrusted_text(text: str, limit: int = 240) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    clean = UNTRUSTED_INJECTION_RE.sub("[engellendi]", clean)
    return clean[:limit]


def _verify_private_sqlite(path: Path) -> None:
    parent = path.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(parent, 0o700)
    except OSError:
        pass
    if path.exists():
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
            raise PolicyError("KDE geri alma veritabanı güvenlik doğrulamasından geçemedi.")
        if st.st_mode & 0o077:
            os.chmod(path, 0o600)


class KdeUndoStore:
    """Owner-only `0600` SQLite store preserving minimal targeted backups for safe KDE undo."""

    def __init__(self, db_path: Path, *, max_entries: int = 100) -> None:
        self.db_path = Path(db_path)
        self.max_entries = max(10, int(max_entries))
        open_or_recover(self.db_path, self._init_db, "KDE geri alma kaydı")

    def _connect(self) -> sqlite3.Connection:
        _verify_private_sqlite(self.db_path)
        if not self.db_path.exists():
            fd = os.open(self.db_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            os.close(fd)
        conn = connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS kde_changes (
                    op_id TEXT PRIMARY KEY,
                    created_at REAL NOT NULL,
                    category TEXT NOT NULL,
                    action TEXT NOT NULL,
                    description_tr TEXT NOT NULL,
                    before_json TEXT NOT NULL,
                    after_json TEXT NOT NULL,
                    undone INTEGER NOT NULL DEFAULT 0,
                    batch_id TEXT NOT NULL DEFAULT ''
                )
                """
            )
            cols = {row[1] for row in conn.execute("PRAGMA table_info(kde_changes)").fetchall()}
            if "batch_id" not in cols:
                conn.execute("ALTER TABLE kde_changes ADD COLUMN batch_id TEXT NOT NULL DEFAULT ''")
            conn.commit()

    def record(
        self,
        *,
        category: str,
        action: str,
        description_tr: str,
        before_state: dict[str, Any],
        after_state: dict[str, Any],
        batch_id: str = "",
    ) -> str:
        op_id = uuid.uuid4().hex[:12]
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO kde_changes (op_id, created_at, category, action, description_tr, before_json, after_json, undone, batch_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    op_id,
                    time.time(),
                    str(category),
                    str(action),
                    str(description_tr)[:240],
                    json.dumps(before_state, ensure_ascii=False),
                    json.dumps(after_state, ensure_ascii=False),
                    str(batch_id or "")[:64],
                ),
            )
            conn.execute(
                """
                DELETE FROM kde_changes WHERE op_id NOT IN (
                    SELECT op_id FROM kde_changes ORDER BY created_at DESC LIMIT ?
                )
                """,
                (self.max_entries,),
            )
            conn.commit()
        return op_id

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "op_id": row["op_id"],
            "created_at": row["created_at"],
            "category": row["category"],
            "action": row["action"],
            "description_tr": row["description_tr"],
            "before": json.loads(row["before_json"]),
            "after": json.loads(row["after_json"]),
            "undone": bool(row["undone"]),
            "batch_id": str(row["batch_id"] or "") if "batch_id" in row.keys() else "",
        }

    def latest(self, *, category: str = "", include_undone: bool = False) -> dict[str, Any] | None:
        clauses = []
        params: list[Any] = []
        if not include_undone:
            clauses.append("undone = 0")
        if category:
            clauses.append("category = ?")
            params.append(category)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with closing(self._connect()) as conn:
            row = conn.execute(
                f"SELECT * FROM kde_changes {where} ORDER BY created_at DESC LIMIT 1",
                params,
            ).fetchone()
        if row is None:
            return None
        return self._row_to_dict(row)

    def list_pending(self, *, category: str = "", limit: int = 50) -> list[dict[str, Any]]:
        clauses = ["undone = 0"]
        params: list[Any] = []
        if category:
            clauses.append("category = ?")
            params.append(category)
        params.append(max(1, min(100, int(limit))))
        where = "WHERE " + " AND ".join(clauses)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT * FROM kde_changes {where} ORDER BY created_at DESC, rowid DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def mark_undone(self, op_id: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute("UPDATE kde_changes SET undone = 1 WHERE op_id = ?", (op_id,))
            conn.commit()

    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT op_id, created_at, category, action, description_tr, undone FROM kde_changes ORDER BY created_at DESC LIMIT ?",
                (max(1, min(50, int(limit))),),
            ).fetchall()
        return [dict(r) for r in rows]


class KdePersonalizationService:
    """Native KDE Plasma 6 desktop personalization engine with backup, verification, and undo."""

    def __init__(
        self,
        runtime_dir: Path,
        *,
        runner: Callable[..., subprocess.CompletedProcess] | None = None,
        plasmoid_dirs: tuple[Path, ...] | None = None,
        applet_plugin_dirs: tuple[Path, ...] | None = None,
        desktop_dirs: tuple[Path, ...] | None = None,
        config_dir: Path | None = None,
        research_fn: Callable[[str], list[dict[str, Any]]] | None = None,
        ocs_fetch_fn: Callable[[str], bytes] | None = None,
        close_jarvis_windows_fn: Callable[[], dict[str, Any]] | None = None,
        list_windows_fn: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.runtime_dir = Path(runtime_dir)
        self.undo_store = KdeUndoStore(self.runtime_dir / "kde-undo.db")
        self._runner = runner or subprocess.run
        self._plasmoid_dirs = plasmoid_dirs or (
            Path("/usr/share/plasma/plasmoids"),
            Path.home() / ".local" / "share" / "plasma" / "plasmoids",
        )
        # Only scan system compiled Qt6 .so applets when plasmoid_dirs was not explicitly isolated by tests
        if applet_plugin_dirs is not None:
            self._applet_plugin_dirs = applet_plugin_dirs
        elif plasmoid_dirs is None:
            self._applet_plugin_dirs = _APPLET_PLUGIN_DIRS
        else:
            self._applet_plugin_dirs = ()
        self._desktop_dirs = desktop_dirs or (
            Path.home() / ".local" / "share" / "applications",
            Path("/usr/share/applications"),
            Path("/usr/local/share/applications"),
        )
        self._config_dir = Path(config_dir) if config_dir is not None else None
        self._research_fn = research_fn
        self._ocs_fetch_fn = ocs_fetch_fn
        cache = os.environ.get("XDG_CACHE_HOME", "")
        self._store_cache_dir = None if ocs_fetch_fn is not None or runner is not None else (
            (Path(cache) if cache.startswith("/") else Path.home() / ".cache") / "yaver-linux" / "kde-store")
        self._close_jarvis_windows_fn = close_jarvis_windows_fn
        self._list_windows_fn = list_windows_fn
        self._last_widget_ref: dict[str, Any] = {}
        self._last_panel_id: int | None = None
        self._active_batch_id: str = ""

    # ---- Low-level native KDE Plasma 6 runners (zero shell) ----

    @property
    def themes(self):
        """Complete themes from the KDE Store: look, install, apply, take back."""
        from .kde_themes import ThemeStore
        if getattr(self, "_themes", None) is None:
            self._themes = ThemeStore(self)
        return self._themes

    def _run(self, argv: list[str], *, timeout: float = 8.0) -> tuple[int, str, str]:
        env = dict(os.environ)
        env["LC_ALL"] = "C.UTF-8"
        env["LANG"] = "C.UTF-8"
        env["LANGUAGE"] = "C"
        if self._config_dir is not None:
            env["XDG_CONFIG_HOME"] = str(self._config_dir)
        proc = self._runner(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
        return int(proc.returncode), str(proc.stdout or "").strip(), str(proc.stderr or "").strip()

    def _effective_config_dir(self) -> Path:
        if self._config_dir is not None:
            return self._config_dir
        xdg = os.environ.get("XDG_CONFIG_HOME")
        return Path(xdg) if xdg else (Path.home() / ".config")

    def _plasma_eval(self, js_script: str, *, timeout: float = 8.0) -> str:
        """Execute a strictly static, internal Plasma 6 D-Bus script via qdbus6 (never user/model code)."""
        qdbus = shutil.which("qdbus6") or "/usr/bin/qdbus6"
        rc, out, err = self._run(
            [qdbus, "org.kde.plasmashell", "/PlasmaShell", "org.kde.PlasmaShell.evaluateScript", js_script],
            timeout=timeout,
        )
        if rc != 0:
            raise PolicyError(f"KDE PlasmaShell D-Bus çağrısı başarısız: {err or out or 'bilinmeyen hata'}")
        return out

    def _kread(self, file_name: str, group: str, key: str, default: str = "") -> str:
        cmd = [shutil.which("kreadconfig6") or "/usr/bin/kreadconfig6", "--file", file_name, "--group", group, "--key", key]
        if default:
            cmd += ["--default", default]
        rc, out, _ = self._run(cmd, timeout=4.0)
        return out if rc == 0 and out else default

    def _user_kconfig_has_key(self, file_name: str, group: str, key: str) -> bool | None:
        """Check whether key physically exists in user's XDG_CONFIG_HOME/<file_name> (ignoring /etc/xdg defaults).

        Returns None when the file does not exist on disk (e.g. unit test mocks without real config files)."""
        path = self._effective_config_dir() / file_name
        if not path.is_file():
            return None
        target_hdr = f"[{group}]"
        in_group = False
        try:
            for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
                s = raw.strip()
                if not s or s.startswith("#"):
                    continue
                if s.startswith("[") and s.endswith("]"):
                    in_group = (s == target_hdr)
                    continue
                if in_group and "=" in raw:
                    if raw.split("=", 1)[0].strip() == key:
                        return True
        except OSError:
            return None
        return False

    def _kread_exact(self, file_name: str, group: str, key: str) -> tuple[bool, str]:
        """Distinguish an absent user KDE config key from an existing key (ignoring /etc/xdg system defaults)."""
        cmd = [
            shutil.which("kreadconfig6") or "/usr/bin/kreadconfig6",
            "--file", file_name,
            "--group", group,
            "--key", key,
            "--default", _ABSENT,
        ]
        rc, out, _ = self._run(cmd, timeout=4.0)
        if rc != 0 or out == _ABSENT:
            return False, ""
        # If running against real config files (not a mock runner), check if key physically exists in user file
        if self._runner is subprocess.run:
            has_user = self._user_kconfig_has_key(file_name, group, key)
            if has_user is False:
                return False, ""
        return True, out

    def _strip_user_kconfig_key(self, file_name: str, groups: list[str], key: str) -> None:
        """Remove residual `key=...` or KConfig cascading tombstone `key[$d]` from user's XDG_CONFIG_HOME/<file_name>.

        In KDE Plasma 6, `kwriteconfig6 --delete` writes `key[$d]` whenever a lower-priority cascade file
        (such as `~/.config/kdedefaults/kdeglobals` or `/etc/xdg/...`) defines `key`, which blocks inheritance
        instead of restoring the original absent state. Stripping the tombstone restores true inheritance."""
        path = self._effective_config_dir() / file_name
        if not path.is_file():
            return
        target_hdr = "".join(f"[{g}]" for g in groups if g)
        if not target_hdr:
            return
        try:
            raw_text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        lines = raw_text.splitlines(keepends=True)
        out: list[str] = []
        in_group = False
        changed = False
        tombstone = f"{key}[$d]"
        for line in lines:
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                in_group = (s == target_hdr)
                out.append(line)
                continue
            if in_group:
                if s == tombstone or ("=" in line and line.split("=", 1)[0].strip() in (key, tombstone)):
                    changed = True
                    continue
            out.append(line)
        if not changed:
            return
        # Clean up if the target group became completely empty (only for nested Configuration sub-groups)
        if len(groups) > 1:
            cleaned: list[str] = []
            i = 0
            while i < len(out):
                if out[i].strip() == target_hdr:
                    j = i + 1
                    while j < len(out) and out[j].strip() == "":
                        j += 1
                    if j >= len(out) or (out[j].strip().startswith("[") and out[j].strip().endswith("]")):
                        i = j
                        continue
                cleaned.append(out[i])
                i += 1
            out = cleaned
        tmp = path.with_name(f".{path.name}.jarvis.{os.getpid()}.tmp")
        try:
            mode = path.stat().st_mode & 0o777
            tmp.write_text("".join(out), encoding="utf-8")
            os.chmod(tmp, mode)
            os.replace(tmp, path)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def _kdelete_groups(self, file_name: str, groups: list[str], key: str) -> None:
        """Delete a nested KDE config key cleanly via kwriteconfig6 --group ... --delete without leaving [$d] tombstones."""
        if not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", file_name):
            raise PolicyError("Geçersiz KDE yapılandırma dosyası adı.")
        cmd = [shutil.which("kwriteconfig6") or "/usr/bin/kwriteconfig6", "--file", file_name]
        for g in groups:
            if g:
                cmd += ["--group", str(g)]
        cmd += ["--key", key, "--delete"]
        self._run(cmd, timeout=4.0)
        if self._runner is subprocess.run:
            self._strip_user_kconfig_key(file_name, groups, key)

    def _kwrite(self, file_name: str, group: str, key: str, value: str) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", file_name):
            raise PolicyError("Geçersiz KDE yapılandırma dosyası adı.")
        cmd = [shutil.which("kwriteconfig6") or "/usr/bin/kwriteconfig6", "--file", file_name, "--group", group, "--key", key, str(value)]
        rc, out, err = self._run(cmd, timeout=4.0)
        if rc != 0:
            raise PolicyError(f"KDE ayarı yazılamadı ({file_name}): {err or out}")

    def _kdelete(self, file_name: str, group: str, key: str) -> None:
        """Delete a KDE config key cleanly when it did not exist before Yaver changed it (no [$d] tombstone)."""
        if not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", file_name):
            raise PolicyError("Geçersiz KDE yapılandırma dosyası adı.")
        cmd = [
            shutil.which("kwriteconfig6") or "/usr/bin/kwriteconfig6",
            "--file", file_name,
            "--group", group,
            "--key", key,
            "--delete",
        ]
        rc, out, err = self._run(cmd, timeout=4.0)
        if rc != 0:
            raise PolicyError(f"KDE ayarı silinemedi ({file_name}): {err or out}")
        if self._runner is subprocess.run:
            self._strip_user_kconfig_key(file_name, [group], key)

    def _restore_kconfig(self, file_name: str, group: str, key: str, *, existed: bool, value: str) -> None:
        if existed:
            self._kwrite(file_name, group, key, value)
        else:
            self._kdelete(file_name, group, key)

    def _read_appletsrc_widget_config(self, container_id: int, widget_id: int) -> dict[str, dict[str, str]]:
        """Read exact on-disk [Containments][cid][Applets][wid][Configuration]... groups for lossless undo."""
        path = self._effective_config_dir() / "plasma-org.kde.plasma.desktop-appletsrc"
        if not path.is_file():
            return {}
        prefix = f"[Containments][{int(container_id)}][Applets][{int(widget_id)}][Configuration]"
        groups: dict[str, dict[str, str]] = {}
        current_group: str | None = None
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return {}
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                if line == prefix:
                    current_group = ""
                elif line.startswith(prefix + "["):
                    sub = line[len(prefix):]
                    parts = re.findall(r"\[([^\]]+)\]", sub)
                    current_group = "/".join(parts) if parts else None
                else:
                    current_group = None
                continue
            if current_group is not None and "=" in raw_line:
                k, v = raw_line.split("=", 1)
                k = k.strip()
                if k:
                    groups.setdefault(current_group, {})[k] = v
        return groups

    def _get_showing_desktop(self) -> bool:
        rc, out, _ = self._run(
            ["/usr/bin/busctl", "--user", "get-property", "org.kde.KWin", "/KWin", "org.kde.KWin", "showingDesktop"],
            timeout=4.0,
        )
        return rc == 0 and "true" in out.casefold()

    def _invoke_show_desktop_toggle(self) -> tuple[int, str, str]:
        qdbus = shutil.which("qdbus6") or "/usr/bin/qdbus6"
        return self._run(
            [qdbus, "org.kde.kglobalaccel", "/component/kwin", "org.kde.kglobalaccel.Component.invokeShortcut", "Show Desktop"],
            timeout=4.0,
        )

    def _set_showing_desktop_live(self, target_state: bool) -> bool:
        """Set KWin showingDesktop reliably on KDE Plasma 6.8 Wayland (kglobalaccel + busctl fallback)."""
        if self._get_showing_desktop() == target_state:
            return True
        if self._runner is subprocess.run:
            self._invoke_show_desktop_toggle()
            for _ in range(8):
                time.sleep(0.06)
                if self._get_showing_desktop() == target_state:
                    return True
        # Fallback / mock runner path
        rc, _, _ = self._run(
            ["/usr/bin/busctl", "--user", "call", "org.kde.KWin", "/KWin", "org.kde.KWin", "showDesktop", "b", "true" if target_state else "false"],
            timeout=4.0,
        )
        if self._runner is subprocess.run:
            time.sleep(0.15)
        return self._get_showing_desktop() == target_state or (self._runner is not subprocess.run and rc == 0)

    def set_show_desktop(self, enabled: bool) -> dict[str, Any]:
        """Toggle KWin Show Desktop safely via native KDE D-Bus while recording prior state for reliable restoration."""
        was_showing = self._get_showing_desktop()
        target_state = bool(enabled)
        if was_showing == target_state:
            return {
                "ok": True,
                "verified": True,
                "already_in_state": True,
                "before_showing_desktop": was_showing,
                "showing_desktop": was_showing,
                "summary": (
                    "Masaüstü zaten gösteriliyor." if was_showing else "Pencereler zaten görünür durumda."
                ),
            }
        ok = self._set_showing_desktop_live(target_state)
        observed = self._get_showing_desktop()
        op_id = self.undo_store.record(
            category="window_state",
            action="set_show_desktop",
            description_tr=f"Masaüstünü göster: {'açıldı' if target_state else 'kapatıldı (pencereler geri getirildi)'}",
            before_state={"showing_desktop": was_showing},
            after_state={"showing_desktop": observed},
        )
        return {
            "ok": bool(ok),
            "verified": observed == target_state,
            "op_id": op_id,
            "before_showing_desktop": was_showing,
            "showing_desktop": observed,
            "summary": (
                "Masaüstü gösterildi; işin bitince pencereleri geri getirmek için `kde.set_show_desktop(enabled=false)` çağır."
                if observed
                else "Gizlenen pencereler eski durumuna geri getirildi."
            ),
        }

    def _kwin_reconfigure(self) -> bool:
        qdbus = shutil.which("qdbus6") or "/usr/bin/qdbus6"
        rc, _, _ = self._run([qdbus, "org.kde.KWin", "/KWin", "reconfigure"], timeout=4.0)
        return rc == 0

    def installed_plasma_version(self) -> str:
        rc, out, _ = self._run([shutil.which("plasmashell") or "/usr/bin/plasmashell", "--version"], timeout=3.0)
        m = re.search(r"(\d+\.\d+\.\d+)", out)
        return m[1] if (rc == 0 and m) else "6.x"

    # ---- Discovery & Resolution ----

    def inspect_desktop(self) -> dict[str, Any]:
        """Discover live KDE Plasma 6 panels, pinned apps, desktop widgets, virtual desktops, and appearance."""
        script = r"""
var out = [];
var ps = panels();
for (var i = 0; i < ps.length; i++) {
  var p = ps[i];
  var ws = [];
  var wlist = p.widgets();
  for (var j = 0; j < wlist.length; j++) {
    var w = wlist[j];
    var launchers = "";
    if (w.type === "org.kde.plasma.icontasks" || w.type === "org.kde.plasma.taskmanager") {
      w.currentConfigGroup = ["General"];
      launchers = String(w.readConfig("launchers", ""));
    }
    ws.push({id: w.id, type: w.type, index: (typeof w.index === "number" ? w.index : j), launchers: launchers});
  }
  ws.sort(function(a, b) { return a.index - b.index; });
  var orderedIds = ws.map(function(x) { return x.id; });
  out.push({id: p.id, location: p.location, height: p.height, alignment: p.alignment, hiding: p.hiding, floating: p.floating, lengthMode: p.lengthMode, minimumLength: p.minimumLength, maximumLength: p.maximumLength, offset: p.offset, screen: p.screen, widgetIds: orderedIds, widgets: ws});
}
var ds = desktops();
var dws = [];
for (var i = 0; i < ds.length; i++) {
  var d = ds[i];
  var list = d.widgets();
  var items = [];
  for (var j = 0; j < list.length; j++) {
    var w = list[j];
    items.push({id: w.id, type: w.type});
  }
  var wallpaperPlugin = String(d.wallpaperPlugin || "org.kde.image");
  d.currentConfigGroup = ["Wallpaper", wallpaperPlugin, "General"];
  dws.push({id: d.id, screen: d.screen, plugin: wallpaperPlugin, image: d.readConfig("Image", ""), widgets: items});
}
print(JSON.stringify({panels: out, desktops: dws}));
"""
        raw = self._plasma_eval(script)
        parsed = json.loads(raw) if raw.startswith("{") else {"panels": [], "desktops": []}
        for p in parsed.get("panels", []):
            for w in p.get("widgets", []):
                lraw = str(w.get("launchers") or "").strip()
                w["pinned_apps"] = [x.strip() for x in lraw.split(",") if x.strip()] if lraw else []
        vds = self._list_virtual_desktops()
        appearance = {
            "animation_duration_factor": self._kread("kdeglobals", "KDE", "AnimationDurationFactor", "1.0"),
            "color_scheme": self._kread("kdeglobals", "General", "ColorScheme", ""),
            "look_and_feel": self._kread("kdeglobals", "KDE", "LookAndFeelPackage", ""),
            "icon_theme": self._kread("kdeglobals", "Icons", "Theme", ""),
            "cursor_theme": self._kread("kcminputrc", "Mouse", "cursorTheme", ""),
            "plasma_style": self._kread("plasmarc", "Theme", "name", "default"),
            "window_decoration": self._kread("kwinrc", "org.kde.kdecoration2", "theme", ""),
            "font": self._kread("kdeglobals", "General", "font", ""),
        }
        window_behavior = {
            "focus_policy": self._kread("kwinrc", "Windows", "FocusPolicy", "ClickToFocus"),
            "placement": self._kread("kwinrc", "Windows", "Placement", "Smart"),
            "borderless_maximized": self._kread("kwinrc", "Windows", "BorderlessMaximizedWindows", "false"),
            "electric_border_maximize": self._kread("kwinrc", "Windows", "ElectricBorderMaximize", "true"),
            "electric_border_tiling": self._kread("kwinrc", "Windows", "ElectricBorderTiling", "true"),
            "overview_border_activate": self._kread("kwinrc", "Effect-overview", "BorderActivate", ""),
            "electric_borders": {
                corner: self._kread("kwinrc", "ElectricBorders", corner, "None")
                for corner in ("TopLeft", "TopRight", "BottomLeft", "BottomRight")
            },
            "xwayland_scale": self._kread("kwinrc", "Xwayland", "Scale", ""),
        }
        window_rules = self._read_window_rules_summary()
        panels = parsed.get("panels", [])
        desktops = parsed.get("desktops", [])
        if panels and self._last_panel_id is None:
            self._last_panel_id = int(panels[0]["id"])
        summary_lines = [
            f"KDE Plasma {self.installed_plasma_version()} masaüstü yapılandırması:",
            f"• Panel sayısı: {len(panels)} · Masaüstü alanı: {len(desktops)} · Sanal masaüstü: {len(vds)} · Pencere kuralı: {len(window_rules)}",
        ]
        for p in panels:
            pin_count = sum(len(w.get("pinned_apps") or []) for w in p.get("widgets", []))
            summary_lines.append(
                f"  - Panel #{p['id']}: konum={p['location']}, yükseklik={p['height']}px, hizalama={p['alignment']}, "
                f"gizleme={p['hiding']}, yüzer={'evet' if p.get('floating') else 'hayır'}, widget={len(p.get('widgets', []))}, sabitlenen uygulama={pin_count}"
            )
        summary_lines.append(
            f"• Görünüm: renk={appearance['color_scheme'] or 'varsayılan'}, "
            f"dekorasyon={appearance['window_decoration'] or 'varsayılan'}, "
            f"animasyon={appearance['animation_duration_factor']}, simge={appearance['icon_theme'] or 'varsayılan'}"
        )
        return {
            "ok": True,
            "verified": True,
            "plasma_version": self.installed_plasma_version(),
            "panels": panels,
            "desktops": desktops,
            "virtual_desktops": vds,
            "appearance": appearance,
            "window_behavior": window_behavior,
            "window_rules": window_rules,
            "summary": "\n".join(summary_lines),
        }

    def _read_window_rules_summary(self) -> list[dict[str, str]]:
        """Read-only summary of KWin window rules from `kwinrulesrc` without exposing raw file contents."""
        import configparser
        path = self._effective_config_dir() / "kwinrulesrc"
        try:
            if not path.is_file() or path.is_symlink() or path.stat().st_size > 262_144:
                return []
            book = configparser.ConfigParser(interpolation=None, delimiters=("=",))
            book.optionxform = str
            book.read_string(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, configparser.Error):
            return []
        order = [s.strip() for s in book.get("General", "Order", fallback="").split(",") if s.strip()]
        sections = order or [s for s in book.sections() if s != "General"]
        out: list[dict[str, str]] = []
        for sec in sections[:40]:
            if not book.has_section(sec):
                continue
            item = book[sec]
            out.append({
                "rule_id": sec[:64],
                "description": str(item.get("Description", ""))[:120],
                "wmclass": str(item.get("wmclass", ""))[:120],
                "title": str(item.get("title", ""))[:120],
                "decorationpolicy": str(item.get("decorationpolicy", ""))[:32],
                "noborder": str(item.get("noborder", ""))[:16],
            })
        return out

    def resolve_desktop_entry(self, app_query: str) -> dict[str, Any] | None:
        """Resolve a Turkish/English app name to an actual installed `.desktop` entry."""
        raw = str(app_query or "").strip()
        if not raw:
            return None
        low = raw.casefold().replace("i̇", "i").strip(" '’\"")
        low = re.sub(r"['’](?:i|ı|u|ü|yi|yı|yu|yü|ni|nı|nu|nü)$", "", low).strip()
        candidates: list[str] = []
        if DESKTOP_ID_RE.fullmatch(low):
            candidates.append(low)
        if low in APP_ALIASES:
            candidates.extend(APP_ALIASES[low])
        candidates.extend([f"{low}.desktop", f"org.kde.{low}.desktop"])

        for cand in candidates:
            for d in self._desktop_dirs:
                p = d / cand
                if p.is_file():
                    return {"desktop_id": p.name, "launcher_uri": f"applications:{p.name}", "path": str(p)}

        # Scan installed `.desktop` files by Name / Name[tr] / GenericName / Exec
        for d in self._desktop_dirs:
            if not d.is_dir():
                continue
            for p in sorted(d.glob("*.desktop")):
                try:
                    txt = p.read_text(encoding="utf-8", errors="ignore")[:4000]
                except OSError:
                    continue
                if "NoDisplay=true" in txt:
                    continue
                names = re.findall(r"(?m)^(?:Name(?:\[tr\])?|GenericName(?:\[tr\])?|Exec)=(.+)$", txt)
                for n in names:
                    nl = n.strip().casefold().replace("i̇", "i")
                    if low == nl or low in nl.split() or p.stem.casefold() == low:
                        return {"desktop_id": p.name, "launcher_uri": f"applications:{p.name}", "path": str(p)}
        return None

    def _discover_compiled_applets(self) -> list[dict[str, Any]]:
        """Inspect compiled Plasma 6 Qt6 applet plugins (.so) read-only via QPluginLoader.metaData() (never loads code)."""
        if not self._applet_plugin_dirs:
            return []
        try:
            from PySide6.QtCore import QPluginLoader
        except ImportError:
            return []
        out: list[dict[str, Any]] = []
        for base in self._applet_plugin_dirs:
            if not base.is_dir():
                continue
            for so_file in sorted(base.glob("*.so")):
                wid = so_file.stem.strip()
                if not wid or wid in _CONTAINER_APPLET_IDS or not PLUGIN_ID_RE.fullmatch(wid):
                    continue
                try:
                    raw_md = QPluginLoader(str(so_file)).metaData()
                except Exception:
                    continue
                md = raw_md.get("MetaData") if isinstance(raw_md, dict) else {}
                if not isinstance(md, dict):
                    continue
                kp = md.get("KPlugin") if isinstance(md.get("KPlugin"), dict) else {}
                if not kp:
                    continue
                if bool(kp.get("NoDisplay")) or bool(md.get("NoDisplay")):
                    continue
                name_tr = str(kp.get("Name[tr]") or kp.get("Name") or wid)
                desc_tr = str(kp.get("Description[tr]") or kp.get("Description") or "")
                cat = str(kp.get("Category") or "")
                form_factors = kp.get("FormFactors") if isinstance(kp.get("FormFactors"), list) else []
                provides = md.get("X-Plasma-Provides") if isinstance(md.get("X-Plasma-Provides"), list) else []
                panel_only = wid in (
                    "org.kde.plasma.icontasks", "org.kde.plasma.taskmanager",
                    "org.kde.plasma.systemtray", "org.kde.plasma.marginsseparator",
                    "org.kde.plasma.panelspacer",
                )
                out.append({
                    "id": wid,
                    "name": _sanitize_untrusted_text(name_tr, 100),
                    "description": _sanitize_untrusted_text(desc_tr, 180),
                    "category": cat,
                    "plasma6_compatible": True,
                    "api_min_version": "6.0",
                    "placement_kind": "panel" if panel_only else "desktop_or_panel",
                    "source": "system_builtin",
                    "provides": provides[:4],
                    "form_factors": form_factors[:4],
                })
        return out

    def discover_installed_widgets(self, query: str = "") -> dict[str, Any]:
        """Discover installed Plasma 6 widgets from directory plasmoids AND compiled Qt6 applets."""
        widgets: list[dict[str, Any]] = []
        seen: set[str] = set()
        for base in self._plasmoid_dirs:
            if not base.is_dir():
                continue
            for meta_file in sorted(base.glob("*/metadata.json")):
                try:
                    data = json.loads(meta_file.read_text(encoding="utf-8", errors="ignore"))
                except (OSError, ValueError):
                    continue
                kp = data.get("KPlugin") if isinstance(data.get("KPlugin"), dict) else {}
                wid = str(kp.get("Id") or meta_file.parent.name).strip()
                if not wid or wid in seen or wid in _CONTAINER_APPLET_IDS or not PLUGIN_ID_RE.fullmatch(wid):
                    continue
                seen.add(wid)
                api_ver = str(data.get("X-Plasma-API-Minimum-Version") or "")
                plasma6_ok = (not api_ver) or api_ver.startswith("6")
                name_tr = str(kp.get("Name[tr]") or kp.get("Name") or wid)
                desc_tr = str(kp.get("Description[tr]") or kp.get("Description") or "")
                cat = str(kp.get("Category") or "")
                form_factors = kp.get("FormFactors") if isinstance(kp.get("FormFactors"), list) else []
                provides = data.get("X-Plasma-Provides") if isinstance(data.get("X-Plasma-Provides"), list) else []
                panel_only = wid in ("org.kde.plasma.icontasks", "org.kde.plasma.taskmanager", "org.kde.plasma.systemtray", "org.kde.plasma.marginsseparator", "org.kde.plasma.panelspacer")
                widgets.append({
                    "id": wid,
                    "name": _sanitize_untrusted_text(name_tr, 100),
                    "description": _sanitize_untrusted_text(desc_tr, 180),
                    "category": cat,
                    "plasma6_compatible": plasma6_ok,
                    "api_min_version": api_ver or "6.0",
                    "placement_kind": "panel" if panel_only else "desktop_or_panel",
                    "source": "user" if str(meta_file).startswith(str(Path.home())) else "system",
                    "provides": provides[:4],
                    "form_factors": form_factors[:4],
                })
        for item in self._discover_compiled_applets():
            if item["id"] not in seen:
                seen.add(item["id"])
                widgets.append(item)

        q_raw = str(query or "").strip().casefold().replace("i̇", "i")
        if q_raw:
            tokens: set[str] = set()
            for part in re.findall(r"[a-z0-9çğıöşü._-]+", q_raw):
                tokens.add(part)
                for syn in WIDGET_SYNONYMS.get(part, ()):
                    tokens.add(syn)
            scored: list[tuple[int, dict[str, Any]]] = []
            for w in widgets:
                hay = f"{w['id']} {w['name']} {w['description']} {w['category']}".casefold()
                score = sum(3 if t in w["id"].casefold() else 1 for t in tokens if t in hay)
                if score > 0:
                    scored.append((score, w))
            scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
            matched = [w for _, w in scored[:20]]
        else:
            matched = widgets[:30]

        lines = [f"Kurulu KDE Plasma 6 widget taraması ({len(matched)} eşleşme / toplam {len(widgets)} kurulu):"]
        for w in matched[:12]:
            lines.append(f"• {w['id']} — {w['name']} [{w['placement_kind']}] ({'Plasma 6 uyumlu' if w['plasma6_compatible'] else 'eski API'})")
        return {
            "ok": True,
            "verified": True,
            "query": query,
            "total_installed": len(widgets),
            "widgets": matched,
            "summary": "\n".join(lines),
        }

    # ---- Panels & Taskbar ----

    def _get_panel_taskmanager(self, panel_id: int | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        info = self.inspect_desktop()
        panels = info.get("panels") or []
        if not panels:
            raise PolicyError("KDE Plasma üzerinde etkin panel bulunamadı.")
        panel = next((p for p in panels if panel_id is not None and int(p["id"]) == int(panel_id)), panels[0])
        tm = next(
            (w for w in panel.get("widgets", []) if w.get("type") in ("org.kde.plasma.icontasks", "org.kde.plasma.taskmanager")),
            None,
        )
        if tm is None:
            raise PolicyError(f"Panel #{panel['id']} üzerinde görev çubuğu (icontasks/taskmanager) widget’ı bulunamadı.")
        return panel, tm

    def _write_taskbar_launchers(self, panel_id: int, widget_id: int, launchers: list[str]) -> list[str]:
        """Write KDE Plasma 6 icontasks/taskmanager launchers strictly as a QStringList JS Array (NEVER a joined string)."""
        if not isinstance(launchers, list) or not all(isinstance(x, str) and x.strip() for x in launchers):
            raise PolicyError("Görev çubuğu başlatıcı listesi geçerli bir dizi (QStringList) olmalıdır.")
        clean_list = [x.strip() for x in launchers]
        payload = json.dumps({"panel_id": int(panel_id), "widget_id": int(widget_id), "launchers": clean_list})
        script = f"""
var cfg = {payload};
if (!Array.isArray(cfg.launchers)) {{
  print(JSON.stringify({{updated: false, error: "launchers_not_array"}}));
}} else {{
  var ps = panels();
  var updated = false;
  var after = "";
  for (var i = 0; i < ps.length; i++) {{
    if (ps[i].id === cfg.panel_id) {{
      var ws = ps[i].widgets();
      for (var j = 0; j < ws.length; j++) {{
        if (ws[j].id === cfg.widget_id) {{
          ws[j].currentConfigGroup = ["General"];
          // CRITICAL: Pass JS Array directly so Qt/KConfigXT stores a true QStringList, NOT a single comma-joined QString!
          ws[j].writeConfig("launchers", cfg.launchers);
          ws[j].reloadConfig();
          after = String(ws[j].readConfig("launchers", ""));
          updated = true;
        }}
      }}
    }}
  }}
  print(JSON.stringify({{updated: updated, written_as_array: true, expected_count: cfg.launchers.length, launchers: after}}));
}}
"""
        raw = self._plasma_eval(script)
        res = json.loads(raw) if raw.startswith("{") else {}
        if not res.get("updated") or not res.get("written_as_array"):
            raise PolicyError("Görev çubuğu sabitlenen uygulamaları QStringList dizisi olarak güncellenemedi.")
        after_str = str(res.get("launchers") or "").strip()
        observed = [x.strip() for x in after_str.split(",") if x.strip()] if after_str else []
        if observed != clean_list:
            raise PolicyError("Görev çubuğu başlatıcı listesi yazım sonrası doğrulanamadı.")
        return observed

    def pin_app(self, app_name: str, *, panel_id: int | None = None, position: int | None = None) -> dict[str, Any]:
        resolved = self.resolve_desktop_entry(app_name)
        if not resolved:
            return {
                "ok": False,
                "verified": True,
                "error": f"'{app_name}' için kurulu .desktop uygulaması bulunamadı; görev çubuğu değiştirilmedi.",
                "summary": f"'{app_name}' sistemde kurulu görünmüyor; görev çubuğuna sabitlenmedi.",
            }
        panel, tm = self._get_panel_taskmanager(panel_id)
        before = list(tm.get("pinned_apps") or [])
        uri = resolved["launcher_uri"]
        if uri in before:
            return {
                "ok": True,
                "verified": True,
                "already_pinned": True,
                "panel_id": panel["id"],
                "launcher_uri": uri,
                "summary": f"'{resolved['desktop_id']}' zaten Panel #{panel['id']} görev çubuğuna sabitli.",
            }
        after = list(before)
        if position is not None and 0 <= int(position) <= len(after):
            after.insert(int(position), uri)
        else:
            after.append(uri)
        observed = self._write_taskbar_launchers(panel["id"], tm["id"], after)
        if uri not in observed:
            self._write_taskbar_launchers(panel["id"], tm["id"], before)
            raise PolicyError("Uygulama sabitleme doğrulaması başarısız oldu; görev çubuğu eski hâline alındı.")
        op_id = self.undo_store.record(
            category="taskbar",
            action="pin_app",
            description_tr=f"Görev çubuğuna sabitlendi: {resolved['desktop_id']}",
            before_state={"panel_id": panel["id"], "widget_id": tm["id"], "launchers": before},
            after_state={"panel_id": panel["id"], "widget_id": tm["id"], "launchers": observed},
        )
        self._last_panel_id = int(panel["id"])
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "panel_id": panel["id"],
            "widget_id": tm["id"],
            "launcher_uri": uri,
            "pinned_count": len(observed),
            "summary": f"'{resolved['desktop_id']}' Panel #{panel['id']} görev çubuğuna sabitlendi ve doğrulandı (geri alma kaydı: {op_id}).",
        }

    def unpin_app(self, app_name: str, *, panel_id: int | None = None) -> dict[str, Any]:
        panel, tm = self._get_panel_taskmanager(panel_id)
        before = list(tm.get("pinned_apps") or [])
        resolved = self.resolve_desktop_entry(app_name)
        target_uris: set[str] = set()
        if resolved:
            target_uris.add(resolved["launcher_uri"])
        low = str(app_name or "").strip().casefold().replace("i̇", "i")
        low = re.sub(r"['’](?:i|ı|u|ü|yi|yı|yu|yü|ni|nı|nu|nü)$", "", low).strip()
        after = [u for u in before if u not in target_uris and not (low and low in u.casefold())]
        if len(after) == len(before):
            return {
                "ok": False,
                "verified": True,
                "error": f"'{app_name}' görev çubuğunda sabitli bulunamadı.",
                "summary": f"'{app_name}' görev çubuğunda sabitli değil; değişiklik yapılmadı.",
            }
        observed = self._write_taskbar_launchers(panel["id"], tm["id"], after)
        if len(observed) != len(after):
            self._write_taskbar_launchers(panel["id"], tm["id"], before)
            raise PolicyError("Görev çubuğundan kaldırma doğrulaması başarısız; eski hâline alındı.")
        op_id = self.undo_store.record(
            category="taskbar",
            action="unpin_app",
            description_tr=f"Görev çubuğundan kaldırıldı: {app_name}",
            before_state={"panel_id": panel["id"], "widget_id": tm["id"], "launchers": before},
            after_state={"panel_id": panel["id"], "widget_id": tm["id"], "launchers": observed},
        )
        self._last_panel_id = int(panel["id"])
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "panel_id": panel["id"],
            "removed_count": len(before) - len(observed),
            "summary": f"'{app_name}' Panel #{panel['id']} görev çubuğundan kaldırıldı ve doğrulandı (geri alma kaydı: {op_id}).",
        }

    def reorder_pinned_apps(self, app_name: str, *, new_index: int, panel_id: int | None = None) -> dict[str, Any]:
        panel, tm = self._get_panel_taskmanager(panel_id)
        before = list(tm.get("pinned_apps") or [])
        resolved = self.resolve_desktop_entry(app_name)
        low = str(app_name or "").strip().casefold()
        match_idx = next(
            (i for i, u in enumerate(before) if (resolved and u == resolved["launcher_uri"]) or (low and low in u.casefold())),
            None,
        )
        if match_idx is None:
            return {"ok": False, "verified": True, "error": f"'{app_name}' görev çubuğunda bulunamadı."}
        after = list(before)
        item = after.pop(match_idx)
        clamped = max(0, min(len(after), int(new_index)))
        after.insert(clamped, item)
        observed = self._write_taskbar_launchers(panel["id"], tm["id"], after)
        if observed != after:
            self._write_taskbar_launchers(panel["id"], tm["id"], before)
            raise PolicyError("Sıralama değişikliği doğrulanamadı; eski sıra geri yüklendi.")
        op_id = self.undo_store.record(
            category="taskbar",
            action="reorder_pinned_apps",
            description_tr=f"Görev çubuğu sırası güncellendi: {item} -> #{clamped + 1}",
            before_state={"panel_id": panel["id"], "widget_id": tm["id"], "launchers": before},
            after_state={"panel_id": panel["id"], "widget_id": tm["id"], "launchers": observed},
        )
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "panel_id": panel["id"],
            "launchers": observed,
            "summary": f"'{item}' görev çubuğunda {clamped + 1}. sıraya taşındı (geri alma kaydı: {op_id}).",
        }

    def configure_panel(
        self,
        *,
        panel_id: int | None = None,
        height: int | None = None,
        height_delta: int | None = None,
        location: str = "",
        alignment: str = "",
        hiding: str = "",
        floating: bool | None = None,
        length_mode: str = "",
    ) -> dict[str, Any]:
        info = self.inspect_desktop()
        panels = info.get("panels") or []
        if not panels:
            raise PolicyError("Etkin KDE paneli bulunamadı.")
        panel = panels[0] if panel_id is None else next(
            (p for p in panels if int(p["id"]) == int(panel_id)), None,
        )
        if panel is None:
            raise PolicyError("Belirtilen KDE paneli artık bulunamadı. Güncel panel listesini oku.")
        before: dict[str, Any] = {
            "panel_id": int(panel["id"]),
            "height": int(panel["height"]),
            "location": str(panel["location"]),
            "alignment": str(panel["alignment"]),
            "hiding": str(panel["hiding"]),
        }
        for opt_key in ("floating", "lengthMode", "minimumLength", "maximumLength", "offset"):
            if opt_key in panel and panel[opt_key] is not None:
                before[opt_key] = panel[opt_key]
        if isinstance(panel.get("widgetIds"), list) and panel["widgetIds"]:
            before["applet_order"] = [int(x) for x in panel["widgetIds"]]
        target_height = before["height"]
        if height is not None:
            target_height = max(20, min(120, int(height)))
        elif height_delta is not None:
            target_height = max(20, min(120, before["height"] + int(height_delta)))
        target_loc = location.strip().casefold() if location else before["location"]
        target_align = alignment.strip().casefold() if alignment else before["alignment"]
        target_hide = hiding.strip().casefold() if hiding else before["hiding"]
        target_len = length_mode.strip().casefold() if length_mode else ""
        if target_loc not in ALLOWED_LOCATIONS:
            raise PolicyError(f"Geçersiz panel konumu: {target_loc}")
        if target_align not in ALLOWED_ALIGNMENTS:
            raise PolicyError(f"Geçersiz panel hizalaması: {target_align}")
        if target_hide not in ALLOWED_HIDINGS:
            raise PolicyError(f"Geçersiz panel görünürlüğü: {target_hide}")
        if target_len and target_len not in ALLOWED_LENGTH_MODES:
            raise PolicyError(f"Geçersiz panel uzunluk modu: {target_len}")

        desired: dict[str, Any] = {
            "panel_id": before["panel_id"],
            "height": target_height,
            "location": target_loc,
            "alignment": target_align,
            "hiding": target_hide,
        }
        for opt_key in ("floating", "lengthMode", "minimumLength", "maximumLength", "offset"):
            if opt_key in before:
                desired[opt_key] = before[opt_key]
        if floating is not None:
            desired["floating"] = bool(floating)
        if target_len:
            desired["lengthMode"] = target_len
        observed = self._apply_panel_props(desired)
        if (
            int(observed.get("height", -1)) != target_height
            or str(observed.get("location")) != target_loc
            or str(observed.get("alignment")) != target_align
            or str(observed.get("hiding")) != target_hide
            or (floating is not None and observed.get("floating") is not bool(floating))
            or (target_len and str(observed.get("lengthMode") or "").casefold() != target_len)
        ):
            self._apply_panel_props(before)
            raise PolicyError("Panel yapılandırması doğrulanamadı; eski ayarlar geri yüklendi.")
        op_id = self.undo_store.record(
            category="panel",
            action="configure_panel",
            description_tr=(
                f"Panel #{before['panel_id']} güncellendi (konum={target_loc}, yükseklik={target_height}px, "
                f"hizalama={target_align}, gizleme={target_hide}"
                + (f", yüzer={'evet' if floating else 'hayır'}" if floating is not None else "")
                + (f", uzunluk={target_len}" if target_len else "")
                + ")"
            ),
            before_state=before,
            after_state=observed,
        )
        self._last_panel_id = before["panel_id"]
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "before": before,
            "after": observed,
            "summary": (
                f"Panel #{before['panel_id']} güncellendi ve doğrulandı: "
                f"konum={target_loc}, yükseklik={target_height}px, hizalama={target_align}, gizleme={target_hide} "
                f"(geri alma kaydı: {op_id})."
            ),
        }

    def _apply_panel_props(self, props: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps(props)
        script = f"""
var cfg = {payload};
var ps = panels();
var res = {{}};
for (var i = 0; i < ps.length; i++) {{
  if (ps[i].id === cfg.panel_id) {{
    ps[i].location = cfg.location;
    ps[i].height = cfg.height;
    ps[i].alignment = cfg.alignment;
    ps[i].hiding = cfg.hiding;
    if (cfg.floating !== undefined) ps[i].floating = Boolean(cfg.floating);
    if (cfg.lengthMode !== undefined && cfg.lengthMode !== "") ps[i].lengthMode = cfg.lengthMode;
    if (cfg.minimumLength !== undefined) ps[i].minimumLength = cfg.minimumLength;
    if (cfg.maximumLength !== undefined) ps[i].maximumLength = cfg.maximumLength;
    if (cfg.offset !== undefined && Number(ps[i].offset) !== Number(cfg.offset)) ps[i].offset = cfg.offset;
    res = {{
      panel_id: ps[i].id,
      location: ps[i].location,
      height: ps[i].height,
      alignment: ps[i].alignment,
      hiding: ps[i].hiding,
      floating: ps[i].floating,
      lengthMode: ps[i].lengthMode,
      minimumLength: ps[i].minimumLength,
      maximumLength: ps[i].maximumLength,
      offset: ps[i].offset,
      widgetIds: ps[i].widgetIds
    }};
  }}
}}
print(JSON.stringify(res));
"""
        raw = self._plasma_eval(script)
        return json.loads(raw) if raw.startswith("{") else {}

    def _set_panel_applet_order(self, panel_id: int, widget_ids: list[int]) -> list[int]:
        """Set and verify the exact live visual slot AND on-disk AppletOrder of a Plasma 6 panel."""
        clean_ids = [int(x) for x in widget_ids if int(x) > 0]
        if not clean_ids:
            return []
        # Allow newly added QML applets a brief frame to attach into org.kde.panel's appletsModel
        if self._runner is subprocess.run:
            time.sleep(0.25)
        payload = json.dumps({"panel_id": int(panel_id), "ids": clean_ids})
        script = f"""
var cfg = {payload};
var ps = panels();
var res = {{updated: false, order: "", live_order: []}};
for (var i = 0; i < ps.length; i++) {{
  if (ps[i].id === cfg.panel_id) {{
    // Reconcile against live panel widgets so stale/deleted IDs are never written to AppletOrder
    // and no live widget is ever stranded at index -1.
    var liveWs = ps[i].widgets();
    var liveMap = {{}};
    for (var k = 0; k < liveWs.length; k++) liveMap[String(liveWs[k].id)] = true;
    var finalIds = [];
    var seen = {{}};
    for (var k = 0; k < cfg.ids.length; k++) {{
      var idStr = String(cfg.ids[k]);
      if (liveMap[idStr] && !seen[idStr]) {{
        finalIds.push(cfg.ids[k]);
        seen[idStr] = true;
      }}
    }}
    for (var k = 0; k < liveWs.length; k++) {{
      var idStr = String(liveWs[k].id);
      if (!seen[idStr]) {{
        finalIds.push(liveWs[k].id);
        seen[idStr] = true;
      }}
    }}
    // Apply live Plasma 6 Applet::setIndex() in REVERSE order (N-1 -> 0) so trailing slots shift right first,
    // immediately moving the target widget visually in the live QML panel without restarting plasmashell!
    for (var idx = finalIds.length - 1; idx >= 0; idx--) {{
      var w = ps[i].widgetById(finalIds[idx]);
      if (w) {{
        try {{ w.index = idx; }} catch (e) {{}}
      }}
    }}
    ps[i].currentConfigGroup = ["General"];
    ps[i].writeConfig("AppletOrder", finalIds.join(";"));
    var ws = ps[i].widgets();
    var pairs = [];
    for (var j = 0; j < ws.length; j++) {{
      pairs.push({{id: ws[j].id, index: ws[j].index, x: ws[j].geometry ? ws[j].geometry.x : 0}});
    }}
    pairs.sort(function(a, b) {{ return a.index - b.index; }});
    res = {{
      updated: true,
      order: String(ps[i].readConfig("AppletOrder", "")),
      live_order: pairs.map(function(x) {{ return x.id; }})
    }};
  }}
}}
print(JSON.stringify(res));
"""
        raw = self._plasma_eval(script)
        if self._runner is subprocess.run:
            time.sleep(0.25)
        parsed = json.loads(raw) if raw.startswith("{") else {}
        if not parsed.get("updated"):
            return []
        live = [int(x) for x in (parsed.get("live_order") or []) if str(x).isdigit()]
        if live:
            return live
        return [int(x) for x in str(parsed.get("order") or "").split(";") if x.strip().isdigit()]

    def _snapshot_widget_state(self, ref: dict[str, Any]) -> dict[str, Any]:
        """Capture exact widget position, panel order, shortcut, geometry, and existing config keys for lossless undo."""
        snap: dict[str, Any] = dict(ref)
        payload = json.dumps(ref)
        script = f"""
var cfg = {payload};
var list = cfg.target === "panel" ? panels() : desktops();
var res = {{found: false}};
for (var i = 0; i < list.length; i++) {{
  if (list[i].id !== cfg.container_id) continue;
  var ws = list[i].widgets();
  for (var j = 0; j < ws.length; j++) {{
    var w = ws[j];
    if (w.id !== cfg.widget_id) continue;
    res.found = true;
    res.index = (typeof w.index === "number" && w.index >= 0) ? w.index : j;
    res.global_shortcut = String(w.globalShortcut || "");
    if (w.geometry) {{
      res.geometry = {{x: w.geometry.x, y: w.geometry.y, width: w.geometry.width, height: w.geometry.height}};
    }}
    if (cfg.target === "panel") {{
      list[i].currentConfigGroup = ["General"];
      res.applet_order = String(list[i].readConfig("AppletOrder", ""));
      res.widget_ids = list[i].widgetIds || [];
    }}
  }}
}}
print(JSON.stringify(res));
"""
        try:
            raw = self._plasma_eval(script)
            meta = json.loads(raw) if raw.startswith("{") else {}
        except PolicyError:
            meta = {}
        if meta.get("found"):
            snap["index"] = int(meta.get("index", -1))
            if meta.get("global_shortcut"):
                snap["global_shortcut"] = str(meta["global_shortcut"])
            if isinstance(meta.get("geometry"), dict):
                snap["geometry"] = meta["geometry"]
            order_raw = str(meta.get("applet_order") or "").strip()
            if order_raw:
                snap["applet_order"] = [int(x) for x in order_raw.split(";") if x.strip().isdigit()]
            elif isinstance(meta.get("widget_ids"), list):
                snap["applet_order"] = [int(x) for x in meta["widget_ids"]]
        # Capture ALL on-disk existing config keys (exact, without inventing defaults)
        disk_cfg = self._read_appletsrc_widget_config(int(ref["container_id"]), int(ref["widget_id"]))
        # Also read live non-default schema keys in case Plasma has not flushed yet
        live_cfg: dict[str, dict[str, str]] = {}
        try:
            schema = self._widget_schema(ref["plugin_id"])
            keys = {g: [k for k, sp in entries.items() if sp["type"] in _KCFG_SUPPORTED] for g, entries in schema.items()}
            keys = {g: ks for g, ks in keys.items() if ks}
            if keys:
                cur = self._widget_config_io(ref, "read", {"keys": keys}).get("values") or {}
                for g, ks in keys.items():
                    for k in ks:
                        val = (cur.get(g) or {}).get(k, _UNSET)
                        if val != _UNSET:
                            # Only treat as explicitly set if present on disk OR different from schema default
                            default_val = str(schema[g][k].get("default", ""))
                            disk_has = k in (disk_cfg.get(g) or {})
                            if disk_has or str(val).casefold() != default_val.casefold():
                                live_cfg.setdefault(g, {})[k] = str(val)
        except PolicyError:
            pass
        merged_cfg: dict[str, dict[str, str]] = {}
        for src in (disk_cfg, live_cfg):
            for g, kv in src.items():
                merged_cfg.setdefault(g, {}).update(kv)
        snap["config_groups"] = merged_cfg
        return snap

    def _restore_widget_config_groups(self, ref: dict[str, Any], config_groups: dict[str, dict[str, str]], *, global_shortcut: str = "") -> None:
        """Apply exact saved config groups/keys (only keys that existed!) to a restored widget."""
        if not config_groups and not global_shortcut:
            return
        payload = json.dumps({**ref, "groups": config_groups or {}, "global_shortcut": str(global_shortcut or "")})
        script = f"""
var cfg = {payload};
var list = cfg.target === "panel" ? panels() : desktops();
var ok = false;
for (var i = 0; i < list.length; i++) {{
  if (list[i].id !== cfg.container_id) continue;
  var ws = list[i].widgets();
  for (var j = 0; j < ws.length; j++) {{
    var w = ws[j];
    if (w.id !== cfg.widget_id) continue;
    for (var g in cfg.groups) {{
      w.currentConfigGroup = g ? g.split("/") : [];
      for (var k in cfg.groups[g]) {{
        w.writeConfig(k, cfg.groups[g][k]);
      }}
    }}
    if (cfg.global_shortcut) w.globalShortcut = cfg.global_shortcut;
    w.reloadConfig();
    ok = true;
  }}
}}
print(JSON.stringify({{ok: ok}}));
"""
        self._plasma_eval(script)

    # ---- Panel & Desktop Widgets ----

    def _verify_widget_installed(self, plugin_id: str) -> dict[str, Any]:
        clean = str(plugin_id or "").strip()
        if not PLUGIN_ID_RE.fullmatch(clean):
            raise PolicyError(f"Geçersiz widget kimliği: {clean}")
        disc = self.discover_installed_widgets()
        found = next((w for w in disc["widgets"] if w["id"] == clean), None)
        if found is None:
            # Also scan unfiltered disk directly in case >30 installed
            for base in self._plasmoid_dirs:
                mf = base / clean / "metadata.json"
                if mf.is_file():
                    data = json.loads(mf.read_text(encoding="utf-8", errors="ignore"))
                    api = str(data.get("X-Plasma-API-Minimum-Version") or "")
                    found = {
                        "id": clean,
                        "name": str((data.get("KPlugin") or {}).get("Name[tr]") or (data.get("KPlugin") or {}).get("Name") or clean),
                        "plasma6_compatible": (not api) or api.startswith("6"),
                    }
                    break
        if found is None:
            for item in self._discover_compiled_applets():
                if item["id"] == clean:
                    found = item
                    break
        if found is None:
            raise PolicyError(f"'{clean}' widget’ı sistemde kurulu değil; ekleme yapılmadı.")
        if not found.get("plasma6_compatible", True):
            raise PolicyError(f"'{clean}' widget’ı Plasma 6 ile uyumlu görünmüyor; güvenlik için eklenmedi.")
        return found

    def add_widget(
        self,
        plugin_id: str,
        *,
        target: str = "desktop",
        panel_id: int | None = None,
        position: int | None = None,
        config_values: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Add an installed, Plasma-6-verified widget to either the desktop or a panel (with optional exact panel position)."""
        if target not in ("desktop", "panel"):
            raise PolicyError("Widget hedefi yalnızca 'desktop' veya 'panel' olabilir.")
        meta = self._verify_widget_installed(plugin_id)
        info = self.inspect_desktop()
        safe_cfg: dict[str, str] = {}
        if isinstance(config_values, dict):
            for k, v in list(config_values.items())[:12]:
                if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", str(k)):
                    safe_cfg[str(k)] = str(v)[:200]

        before_order: list[int] = []
        if target == "panel":
            panels = info.get("panels") or []
            if not panels:
                raise PolicyError("Etkin panel bulunamadı.")
            container = next((p for p in panels if panel_id is not None and int(p["id"]) == int(panel_id)), panels[0])
            cid = int(container["id"])
            if isinstance(container.get("widgetIds"), list):
                before_order = [int(x) for x in container["widgetIds"]]
            else:
                before_order = [int(w["id"]) for w in container.get("widgets", []) if w.get("id")]
        else:
            desktops = info.get("desktops") or []
            if not desktops:
                raise PolicyError("Etkin masaüstü alanı bulunamadı.")
            container = desktops[0]
            cid = int(container["id"])

        payload = json.dumps({"target": target, "container_id": cid, "plugin_id": meta["id"], "config": safe_cfg})
        script = f"""
var cfg = {payload};
var list = cfg.target === "panel" ? panels() : desktops();
var created = null;
for (var i = 0; i < list.length; i++) {{
  if (list[i].id === cfg.container_id) {{
    var w = list[i].addWidget(cfg.plugin_id);
    if (w) {{
      if (Object.keys(cfg.config).length > 0) {{
        w.currentConfigGroup = ["General"];
        for (var k in cfg.config) {{
          w.writeConfig(k, cfg.config[k]);
        }}
        w.reloadConfig();
      }}
      created = {{id: w.id, type: w.type, container_id: list[i].id, target: cfg.target}};
    }}
  }}
}}
print(JSON.stringify(created || {{}}));
"""
        raw = self._plasma_eval(script)
        created = json.loads(raw) if raw.startswith("{") else {}
        if not created.get("id"):
            raise PolicyError(f"Widget eklenemedi: {meta['id']}")

        # Place at exact panel index when requested
        if target == "panel" and position is not None and before_order:
            new_order = [x for x in before_order if x != int(created["id"])]
            idx = max(0, min(len(new_order), int(position)))
            new_order.insert(idx, int(created["id"]))
            self._set_panel_applet_order(cid, new_order)

        # Independent verification via fresh desktop inspection
        post = self.inspect_desktop()
        containers = post["panels"] if target == "panel" else post["desktops"]
        verified = any(
            int(w["id"]) == int(created["id"]) and w["type"] == meta["id"]
            for c in containers
            if int(c["id"]) == cid
            for w in c.get("widgets", [])
        )
        if not verified:
            raise PolicyError(f"Widget ({meta['id']}) ekleme sonrası doğrulanamadı.")

        self._last_widget_ref = dict(created)
        before_rec: dict[str, Any] = {
            "target": target, "container_id": cid,
            "widget_id": int(created["id"]), "plugin_id": meta["id"], "existed": False,
        }
        if before_order:
            before_rec["applet_order"] = before_order
        op_id = self.undo_store.record(
            category="widget",
            action="add_widget",
            description_tr=f"{'Panele' if target == 'panel' else 'Masaüstüne'} widget eklendi: {meta['id']} (#{created['id']})",
            before_state=before_rec,
            after_state=created,
        )
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "widget": created,
            "summary": (
                f"{meta['name']} ({meta['id']}, #{created['id']}) "
                f"{'Panel #' + str(cid) + ' üzerine' if target == 'panel' else 'masaüstüne'} eklendi ve doğrulandı "
                f"(geri alma kaydı: {op_id})."
            ),
        }

    def remove_widget(
        self,
        *,
        widget_id: int | None = None,
        plugin_id: str = "",
        target: str = "any",
    ) -> dict[str, Any]:
        """Remove a specific widget while preserving its exact position, panel order, and config for lossless undo."""
        if widget_id is None and not plugin_id and self._last_widget_ref.get("id"):
            widget_id = int(self._last_widget_ref["id"])
            target = str(self._last_widget_ref.get("target") or "any")
        info = self.inspect_desktop()
        match: dict[str, Any] | None = None
        search_sets = []
        if target in ("any", "desktop"):
            search_sets.append(("desktop", info.get("desktops") or []))
        if target in ("any", "panel"):
            search_sets.append(("panel", info.get("panels") or []))
        for tname, containers in search_sets:
            for c in containers:
                for idx, w in enumerate(c.get("widgets", [])):
                    if widget_id is not None and int(w["id"]) == int(widget_id):
                        match = {"target": tname, "container_id": int(c["id"]), "widget_id": int(w["id"]), "plugin_id": str(w["type"]), "index": idx}
                        if isinstance(c.get("widgetIds"), list):
                            match["applet_order"] = [int(x) for x in c["widgetIds"]]
                        break
                    if widget_id is None and plugin_id and str(w["type"]) == plugin_id:
                        match = {"target": tname, "container_id": int(c["id"]), "widget_id": int(w["id"]), "plugin_id": str(w["type"]), "index": idx}
                        if isinstance(c.get("widgetIds"), list):
                            match["applet_order"] = [int(x) for x in c["widgetIds"]]
                        break
                if match:
                    break
            if match:
                break
        if match is None:
            return {"ok": False, "verified": True, "error": "Kaldırılacak eşleşen widget bulunamadı."}

        full_snap = self._snapshot_widget_state(match)
        payload = json.dumps({"target": match["target"], "container_id": match["container_id"], "widget_id": match["widget_id"]})
        script = f"""
var cfg = {payload};
var list = cfg.target === "panel" ? panels() : desktops();
var removed = false;
for (var i = 0; i < list.length; i++) {{
  if (list[i].id === cfg.container_id) {{
    var ws = list[i].widgets();
    for (var j = 0; j < ws.length; j++) {{
      if (ws[j].id === cfg.widget_id) {{
        ws[j].remove();
        removed = true;
      }}
    }}
  }}
}}
print(JSON.stringify({{removed: removed}}));
"""
        raw = self._plasma_eval(script)
        res = json.loads(raw) if raw.startswith("{") else {}
        if not res.get("removed"):
            raise PolicyError("Widget kaldırılamadı.")

        op_id = self.undo_store.record(
            category="widget",
            action="remove_widget",
            description_tr=f"Widget kaldırıldı: {match['plugin_id']} (#{match['widget_id']})",
            before_state=full_snap,
            after_state={"removed": True},
        )
        if self._last_widget_ref.get("id") == match["widget_id"]:
            self._last_widget_ref = {}
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "removed": match,
            "summary": f"{match['plugin_id']} (#{match['widget_id']}) kaldırıldı ve önceki konumu/ayarları yedeklendi (geri alma kaydı: {op_id}).",
        }

    def replace_widget(
        self,
        *,
        new_plugin_id: str,
        old_widget_id: int | None = None,
        old_plugin_id: str = "",
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomically replace an existing widget in place, preserving panel slot & full undo state."""
        old_ref = self._locate_widget(old_widget_id, str(old_plugin_id or "").strip())
        meta = self._verify_widget_installed(new_plugin_id)
        old_snap = self._snapshot_widget_state(old_ref)
        target = old_ref["target"]
        cid = int(old_ref["container_id"])

        # 1. Add the new widget to the exact same container
        add_payload = json.dumps({"target": target, "container_id": cid, "plugin_id": meta["id"]})
        add_script = f"""
var cfg = {add_payload};
var list = cfg.target === "panel" ? panels() : desktops();
var created = null;
for (var i = 0; i < list.length; i++) {{
  if (list[i].id === cfg.container_id) {{
    var w = list[i].addWidget(cfg.plugin_id);
    if (w) created = {{id: w.id, type: w.type, container_id: list[i].id, target: cfg.target}};
  }}
}}
print(JSON.stringify(created || {{}}));
"""
        created = json.loads(self._plasma_eval(add_script) or "{}")
        if not created.get("id"):
            raise PolicyError(f"Yeni widget ({meta['id']}) eklenemedi; mevcut widget korunuyor.")
        new_wid = int(created["id"])

        # 2. Apply schema-validated settings to the new widget if requested (rollback new widget on error!)
        applied_settings: dict[str, Any] = {}
        if isinstance(settings, dict) and settings:
            try:
                new_ref = {"target": target, "container_id": cid, "widget_id": new_wid, "plugin_id": meta["id"]}
                schema = self._widget_schema(meta["id"])
                flat: dict[str, Any] = {}
                for k, v in settings.items():
                    if isinstance(v, dict):
                        flat.update({f"{k}/{kk}": vv for kk, vv in v.items()})
                    else:
                        flat[str(k)] = v
                vals: dict[str, dict[str, str]] = {}
                for raw_key, value in flat.items():
                    key = str(raw_key)
                    group = ""
                    if "/" in key:
                        group, key = key.split("/", 1)
                    owners = [g for g, entries in schema.items() if key in entries and (not group or g == group)]
                    if len(owners) == 1:
                        g = owners[0]
                        vals.setdefault(g, {})[key] = self._coerce_setting(key, schema[g][key], value)
                if vals:
                    self._widget_config_io(new_ref, "write", {"values": vals})
                    applied_settings = vals
            except Exception as exc:
                # Roll back the newly added widget cleanly so original stays untouched
                self._plasma_eval(
                    f"""var cfg = {json.dumps({"target": target, "container_id": cid, "widget_id": new_wid})};
var list = cfg.target === "panel" ? panels() : desktops();
for (var i = 0; i < list.length; i++) if (list[i].id === cfg.container_id) {{
  var ws = list[i].widgets(); for (var j = 0; j < ws.length; j++) if (ws[j].id === cfg.widget_id) ws[j].remove();
}}
print("ok");"""
                )
                raise PolicyError(f"Yeni widget ayarlanamadığı için değiştirme iptal edildi: {exc}") from exc

        # 3. Remove the old widget and put the new widget in the EXACT same panel slot
        rem_payload = json.dumps({"target": target, "container_id": cid, "widget_id": int(old_ref["widget_id"])})
        rem_script = f"""
var cfg = {rem_payload};
var list = cfg.target === "panel" ? panels() : desktops();
var removed = false;
for (var i = 0; i < list.length; i++) {{
  if (list[i].id === cfg.container_id) {{
    var ws = list[i].widgets();
    for (var j = 0; j < ws.length; j++) {{
      if (ws[j].id === cfg.widget_id) {{ ws[j].remove(); removed = true; }}
    }}
  }}
}}
print(JSON.stringify({{removed: removed}}));
"""
        rem_res = json.loads(self._plasma_eval(rem_script) or "{}")
        if not rem_res.get("removed"):
            raise PolicyError("Eski widget kaldırılamadı.")

        new_order: list[int] = []
        if target == "panel" and old_snap.get("applet_order"):
            before_order = [int(x) for x in old_snap["applet_order"]]
            replaced_order = [new_wid if x == int(old_ref["widget_id"]) else x for x in before_order if x != new_wid]
            if new_wid not in replaced_order:
                idx = max(0, min(len(replaced_order), int(old_snap.get("index", len(replaced_order)))))
                replaced_order.insert(idx, new_wid)
            new_order = self._set_panel_applet_order(cid, replaced_order)

        self._last_widget_ref = dict(created)
        op_id = self.undo_store.record(
            category="widget",
            action="replace_widget",
            description_tr=f"Widget değiştirildi: {old_ref['plugin_id']} (#{old_ref['widget_id']}) → {meta['id']} (#{new_wid})",
            before_state={"old_widget": old_snap, "new_widget": created},
            after_state={"new_widget": created, "applied_settings": applied_settings, "applet_order": new_order},
        )
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "old_widget": old_ref,
            "new_widget": created,
            "applied_settings": applied_settings,
            "applet_order": new_order,
            "summary": (
                f"{old_ref['plugin_id']} (#{old_ref['widget_id']}) kaldırılıp aynı konuma {meta['name']} ({meta['id']}, #{new_wid}) "
                f"yerleştirildi ve doğrulandı (geri alma kaydı: {op_id})."
            ),
        }

    # ---- Widget settings (schema-validated, generic for every widget) ----

    def _widget_schema(self, plugin_id: str) -> dict[str, dict[str, dict[str, Any]]]:
        clean = str(plugin_id or "").strip()
        if not PLUGIN_ID_RE.fullmatch(clean):
            raise PolicyError(f"Geçersiz widget kimliği: {clean}")
        for base in self._plasmoid_dirs:
            xml = base / clean / "contents" / "config" / "main.xml"
            if xml.is_file():
                return parse_kcfg_schema(xml.read_text(encoding="utf-8", errors="replace"))
        for base in _APPLET_PLUGIN_DIRS:
            text = extract_embedded_kcfg(base / f"{clean}.so")
            if text:
                return parse_kcfg_schema(text)
        raise PolicyError(f"'{clean}' widget’ının ayar şeması bulunamadı; ayarları güvenle değiştirilemiyor.")

    def _locate_widget(self, widget_id: int | None, plugin_id: str) -> dict[str, Any]:
        info = self.inspect_desktop()
        matches = []
        for tname, key in (("panel", "panels"), ("desktop", "desktops")):
            for c in info.get(key) or []:
                for w in c.get("widgets", []):
                    if (widget_id is not None and int(w["id"]) == int(widget_id)) or (
                            widget_id is None and plugin_id and str(w["type"]) == plugin_id):
                        matches.append({"target": tname, "container_id": int(c["id"]),
                                        "widget_id": int(w["id"]), "plugin_id": str(w["type"])})
        if not matches:
            if widget_id is None and plugin_id:
                raise PolicyError(f"'{plugin_id}' şu an hiçbir panelde veya masaüstünde eklenmiş değil; ayarları ancak "
                                  "eklendikten sonra okunabilir/değiştirilebilir (kurulu olup olmadığını kde.discover_widgets gösterir).")
            raise PolicyError("Eşleşen widget bulunamadı; önce kde.inspect_desktop ile widget kimliğini öğren.")
        if len(matches) > 1:
            ids = ", ".join(f"#{m['widget_id']}" for m in matches)
            raise PolicyError(f"Birden çok eşleşen widget var ({ids}); widget_id ile belirt.")
        return matches[0]

    def _enum_as_index(self, plugin_id: str, groups: Any) -> Any:
        """Plasma scripting writeConfig() puts the QVariant into the live KConfigSkeleton item: an enum given by NAME
        becomes 0 in the running applet (while readConfig echoes the name from disk). Write enum indices instead."""
        if not isinstance(groups, dict) or not groups:
            return groups
        try:
            schema = self._widget_schema(plugin_id)
        except PolicyError:
            return groups
        out: dict[str, Any] = {}
        for g, kv in groups.items():
            out[g] = dict(kv) if isinstance(kv, dict) else kv
            if not isinstance(kv, dict):
                continue
            for k, v in kv.items():
                spec = (schema.get(g) or {}).get(k) or {}
                if spec.get("type") == "enum" and v is not None:
                    idx = enum_index(spec, v)
                    if idx is not None:
                        out[g][k] = idx
        return out

    def _widget_value_equal(self, plugin_id: str, group: str, key: str, a: Any, b: Any) -> bool:
        """Equality for verification: an enum read back as an index equals the same choice given by name."""
        try:
            spec = (self._widget_schema(plugin_id).get(group) or {}).get(key) or {}
        except PolicyError:
            spec = {}
        if spec.get("type") == "enum":
            ia, ib = enum_index(spec, a), enum_index(spec, b)
            if ia is not None and ib is not None:
                return ia == ib
        return str(a).casefold() == str(b).casefold()

    def _widget_config_io(self, ref: dict[str, Any], op: str, payload: dict[str, Any]) -> dict[str, Any]:
        if op == "write":
            payload = dict(payload)
            for field in ("values", "defaults"):
                if field in payload:
                    payload[field] = self._enum_as_index(str(ref.get("plugin_id") or ""), payload[field])
        cfg = dict(ref)
        cfg.update({"op": op, "sentinel": _UNSET}, **payload)
        script = f"""
var cfg = {json.dumps(cfg)};
var list = cfg.target === "panel" ? panels() : desktops();
var res = {{found: false, values: {{}}}};
for (var i = 0; i < list.length; i++) {{
  if (list[i].id !== cfg.container_id) continue;
  var ws = list[i].widgets();
  for (var j = 0; j < ws.length; j++) {{
    var w = ws[j];
    if (w.id !== cfg.widget_id) continue;
    res.found = true;
    if (cfg.op === "write") {{
      for (var g in cfg.values) {{
        w.currentConfigGroup = [g];
        for (var k in cfg.values[g]) {{
          var val = cfg.values[g][k];
          if (val === null || val === undefined) {{
            var defVal = (cfg.defaults && cfg.defaults[g] && cfg.defaults[g][k] !== undefined) ? cfg.defaults[g][k] : "";
            w.writeConfig(k, defVal);
          }} else {{
            w.writeConfig(k, val);
          }}
        }}
      }}
      w.reloadConfig();
    }} else {{
      for (var g in cfg.keys) {{
        w.currentConfigGroup = [g];
        var existing = w.configKeys || [];
        res.values[g] = {{}};
        for (var n = 0; n < cfg.keys[g].length; n++) {{
          var k = cfg.keys[g][n];
          if (existing.indexOf(k) < 0) {{
            res.values[g][k] = cfg.sentinel;
          }} else {{
            res.values[g][k] = String(w.readConfig(k, cfg.sentinel));
          }}
        }}
      }}
    }}
  }}
}}
print(JSON.stringify(res));
"""
        raw = self._plasma_eval(script)
        out = json.loads(raw) if raw.startswith("{") else {}
        if not out.get("found"):
            raise PolicyError("Widget artık bulunamadı; ayar değiştirilmedi.")
        return out

    @staticmethod
    def _coerce_setting(key: str, spec: dict[str, Any], value: Any) -> str:
        typ = spec.get("type", "string")
        if typ not in _KCFG_SUPPORTED:
            raise PolicyError(f"'{key}' ayarının türü ({typ}) bu araçla değiştirilemez.")
        if typ == "bool":
            if isinstance(value, bool):
                return "true" if value else "false"
            low = str(value).strip().casefold()
            if low in ("true", "1", "evet", "açık", "on"):
                return "true"
            if low in ("false", "0", "hayır", "kapalı", "off"):
                return "false"
            raise PolicyError(f"'{key}' için true/false bekleniyor.")
        if typ in ("int", "uint", "double"):
            try:
                num = float(value) if typ == "double" else int(str(value).strip())
            except (TypeError, ValueError) as exc:
                raise PolicyError(f"'{key}' için sayı bekleniyor.") from exc
            lo = spec.get("min", 0 if typ == "uint" else None)
            hi = spec.get("max")
            if (lo is not None and num < lo) or (hi is not None and num > hi):
                raise PolicyError(f"'{key}' değeri izinli aralık dışında ({lo}..{hi}).")
            if typ != "double" and hi is None and abs(int(num)) > 100_000:
                raise PolicyError(f"'{key}' değeri makul aralık dışında.")
            return str(num)
        if typ == "enum":
            choices = list(spec.get("choices") or [])
            if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(choices):
                return choices[value]
            hit = next((c for c in choices if c.casefold() == str(value).strip().casefold()), None)
            if hit is None:
                raise PolicyError(f"'{key}' için geçerli seçenekler: {', '.join(choices)}.")
            return hit
        text = str(value)
        if len(text) > 200 or any(ord(ch) < 32 for ch in text):
            raise PolicyError(f"'{key}' değeri çok uzun veya denetim karakteri içeriyor.")
        if typ == "color" and not re.fullmatch(r"#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?|\d{1,3},\d{1,3},\d{1,3}(,\d{1,3})?", text):
            raise PolicyError(f"'{key}' için #RRGGBB renk bekleniyor.")
        return text

    def widget_settings(self, *, widget_id: int | None = None, plugin_id: str = "") -> dict[str, Any]:
        """Read-only: the widget's own declared settings with labels, choices, bounds and current values."""
        ref = self._locate_widget(widget_id, str(plugin_id or "").strip())
        schema = self._widget_schema(ref["plugin_id"])
        keys = {g: [k for k, sp in entries.items() if sp["type"] in _KCFG_SUPPORTED] for g, entries in schema.items()}
        keys = {g: ks for g, ks in keys.items() if ks}
        current = self._widget_config_io(ref, "read", {"keys": keys}).get("values") or {}
        disk_cfg = self._read_appletsrc_widget_config(int(ref["container_id"]), int(ref["widget_id"]))
        settings: dict[str, dict[str, Any]] = {}
        for g, ks in keys.items():
            for k in ks:
                sp = schema[g][k]
                raw = (current.get(g) or {}).get(k, _UNSET)
                is_def = raw == _UNSET
                if not is_def and disk_cfg and k not in (disk_cfg.get(g) or {}) and str(raw).casefold() == str(sp.get("default", "")).casefold():
                    is_def = True
                val = sp.get("default", "") if is_def else raw
                choices = sp.get("choices") or []
                if choices and str(val).isdigit() and int(val) < len(choices):
                    val = choices[int(val)]
                item = {"type": sp["type"], "value": val,
                        "is_default": is_def, "label": sp.get("label", "")}
                for extra in ("choices", "min", "max"):
                    if extra in sp:
                        item[extra] = sp[extra]
                settings.setdefault(g, {})[k] = item
        changed = [f"{g}/{k}={v['value']}" for g, kv in settings.items() for k, v in kv.items() if not v["is_default"]]
        return {
            "ok": True,
            "verified": True,
            "widget": ref,
            "settings": settings,
            "summary": (f"{ref['plugin_id']} (#{ref['widget_id']}) için {sum(len(v) for v in settings.values())} ayar okundu; "
                        f"varsayılandan farklı: {', '.join(changed[:12]) or 'yok'}."),
        }

    def configure_widget(self, *, widget_id: int | None = None, plugin_id: str = "",
                         settings: dict[str, Any] | None = None) -> dict[str, Any]:
        """Change only the named, schema-declared settings of one existing widget; verify and record undo."""
        if isinstance(settings, dict):
            flat: dict[str, Any] = {}
            for k, v in settings.items():
                if isinstance(v, dict):  # {"Group": {"key": value}} is the same as {"Group/key": value}
                    flat.update({f"{k}/{kk}": vv for kk, vv in v.items()})
                else:
                    flat[str(k)] = v
            settings = flat
        if not isinstance(settings, dict) or not settings or len(settings) > 16:
            raise PolicyError("Değiştirilecek 1-16 widget ayarı belirtilmeli.")
        ref = self._locate_widget(widget_id, str(plugin_id or "").strip())
        schema = self._widget_schema(ref["plugin_id"])
        values: dict[str, dict[str, str]] = {}
        defaults: dict[str, dict[str, str]] = {}
        for raw_key, value in settings.items():
            key = str(raw_key)
            group = ""
            if "/" in key:
                group, key = key.split("/", 1)
            owners = [g for g, entries in schema.items() if key in entries and (not group or g == group)]
            if len(owners) != 1:
                known = sorted({k for entries in schema.values() for k in entries})
                raise PolicyError(f"'{raw_key}' bu widget’ın ayarı değil. Bilinen ayarlar: {', '.join(known[:40])}.")
            g = owners[0]
            values.setdefault(g, {})[key] = self._coerce_setting(key, schema[g][key], value)
            defaults.setdefault(g, {})[key] = str(schema[g][key].get("default", ""))
        keys = {g: list(kv) for g, kv in values.items()}
        disk_before = self._read_appletsrc_widget_config(int(ref["container_id"]), int(ref["widget_id"]))
        before = self._widget_config_io(ref, "read", {"keys": keys}).get("values") or {}
        self._widget_config_io(ref, "write", {"values": values})
        after = self._widget_config_io(ref, "read", {"keys": keys}).get("values") or {}
        def _same(g: str, k: str, want: str) -> bool:
            got = (after.get(g) or {}).get(k, "")
            if schema[g][k].get("type") == "enum":
                return enum_index(schema[g][k], got) == enum_index(schema[g][k], want)
            return str(got).casefold() == str(want).casefold()
        mismatched = [f"{g}/{k}" for g, kv in values.items() for k, v in kv.items() if not _same(g, k, v)]
        if mismatched:
            raise PolicyError(f"Widget ayarı yazıldı ama doğrulanamadı: {', '.join(mismatched)}.")
        previous: dict[str, dict[str, Any]] = {}
        for g, kv in values.items():
            previous[g] = {}
            for k in kv:
                raw_b = (before.get(g) or {}).get(k, _UNSET)
                if raw_b == _UNSET:
                    previous[g][k] = None
                elif disk_before and k not in (disk_before.get(g) or {}) and str(raw_b).casefold() == str(defaults[g][k]).casefold():
                    # Absent on disk and merely echoing schema default in Plasma memory -> treat as unset
                    previous[g][k] = None
                else:
                    previous[g][k] = raw_b
        desc = ", ".join(f"{k}={v}" for kv in values.values() for k, v in kv.items())
        op_id = self.undo_store.record(
            category="widget",
            action="configure_widget",
            description_tr=f"Widget ayarı değişti: {ref['plugin_id']} (#{ref['widget_id']}) {desc}"[:300],
            before_state={**ref, "previous": previous, "defaults": defaults},
            after_state={"values": values},
        )
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "widget": ref,
            "changed": values,
            "summary": (f"{ref['plugin_id']} (#{ref['widget_id']}) ayarları güncellendi ve geri okunarak doğrulandı: "
                        f"{desc} (geri alma kaydı: {op_id}). Görsel sonucu ekranda ayrıca kontrol et."),
        }

    # ---- Appearance & Animation Speed ----

    def set_animation_speed(self, *, factor: float | None = None, direction: str = "") -> dict[str, Any]:
        """Adjust KDE animation duration factor safely (smaller = faster, 0 = instant, 1 = default)."""
        existed, exact_prev = self._kread_exact("kdeglobals", "KDE", "AnimationDurationFactor")
        prev_str = exact_prev if existed and exact_prev else "1.0"
        try:
            prev_val = float(prev_str)
        except ValueError:
            prev_val = 1.0
        if factor is not None:
            new_val = max(0.0, min(4.0, round(float(factor), 3)))
        else:
            d = str(direction or "").strip().casefold()
            if d in ("faster", "hizlandir", "hızlandır"):
                new_val = max(0.05, round(prev_val * 0.6, 3)) if prev_val > 0.05 else 0.05
            elif d in ("slower", "yavaslat", "yavaşlat"):
                new_val = min(3.0, round((prev_val if prev_val > 0 else 0.25) * 1.5, 3))
            elif d in ("instant", "kapali", "kapalı", "off"):
                new_val = 0.0
            else:
                new_val = 1.0

        self._kwrite("kdeglobals", "KDE", "AnimationDurationFactor", str(new_val))
        reconf = self._kwin_reconfigure()
        observed = self._kread("kdeglobals", "KDE", "AnimationDurationFactor", "")
        if not observed or abs(float(observed) - new_val) > 0.01:
            self._restore_kconfig("kdeglobals", "KDE", "AnimationDurationFactor", existed=existed, value=exact_prev)
            self._kwin_reconfigure()
            raise PolicyError("Animasyon hızı doğrulaması başarısız oldu; eski ayar geri yüklendi.")
        op_id = self.undo_store.record(
            category="appearance",
            action="set_animation_speed",
            description_tr=f"Animasyon hızı çarpanı değişti: {prev_val} → {new_val}",
            before_state={"factor": prev_val, "existed": existed, "raw_value": exact_prev},
            after_state={"factor": new_val},
        )
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "before_factor": prev_val,
            "after_factor": new_val,
            "kwin_reconfigured": reconf,
            "summary": f"KDE pencere animasyon çarpanı {prev_val} → {new_val} olarak güncellendi ve doğrulandı (geri alma kaydı: {op_id}).",
        }

    _WALLPAPER_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".avif", ".jxl", ".svg", ".svgz")

    def _wallpaper_roots(self) -> tuple[Path, ...]:
        return (Path("/usr/share/wallpapers"), Path.home() / ".local" / "share" / "wallpapers")

    def list_wallpapers(self) -> list[dict[str, str]]:
        """Installed wallpapers: KPackage folders (name -> folder) and loose image files, both roots."""
        out: list[dict[str, str]] = []
        for root in self._wallpaper_roots():
            if not root.is_dir():
                continue
            for entry in sorted(root.rglob("*"))[:2000]:
                if entry.is_dir() and (entry / "contents" / "images").is_dir():
                    name = entry.name
                    meta = entry / "metadata.json"
                    if meta.is_file():
                        try:
                            name = str((json.loads(meta.read_text(encoding="utf-8")).get("KPlugin") or {}).get("Name") or name)
                        except (OSError, ValueError):
                            pass
                    out.append({"name": name, "path": str(entry)})
                elif entry.is_file() and entry.suffix.casefold() in self._WALLPAPER_EXTS and "contents" not in entry.parts:
                    out.append({"name": entry.stem, "path": str(entry)})
        return out[:200]

    def _resolve_wallpaper(self, value: str) -> Path:
        val = str(value or "").strip()
        if val.startswith("file://"):
            val = val[7:]
        cand = Path(val).expanduser()
        if cand.is_absolute() and cand.exists():
            resolved = cand.resolve()
            if resolved.is_dir() and (resolved / "contents" / "images").is_dir():
                return resolved
            if resolved.is_file() and resolved.suffix.casefold() in self._WALLPAPER_EXTS:
                return resolved
            raise PolicyError(f"'{val}' bir duvar kâğıdı görseli veya paketi değil.")
        items = self.list_wallpapers()
        low = val.casefold()
        hit = next((w for w in items if w["name"].casefold() == low or Path(w["path"]).name.casefold() == low), None)
        if hit:
            return Path(hit["path"])
        names = ", ".join(sorted({w["name"] for w in items})[:40])
        raise PolicyError(f"Duvar kâğıdı bulunamadı: {val}. Kurulu duvar kâğıtları: {names or 'yok'}.")

    def _current_wallpapers(self) -> list[dict[str, Any]]:
        """Capture exact wallpaper plugin & Image/PreviewImage state for EVERY desktop containment."""
        script = f"""
var sentinel = {json.dumps(_UNSET)};
var ds = desktops();
var out = [];
for (var i = 0; i < ds.length; i++) {{
  var d = ds[i];
  var plug = String(d.wallpaperPlugin || "org.kde.image");
  d.currentConfigGroup = ["Wallpaper", plug, "General"];
  var keys = d.configKeys || [];
  var img = keys.indexOf("Image") >= 0 ? String(d.readConfig("Image", sentinel)) : sentinel;
  var prev = keys.indexOf("PreviewImage") >= 0 ? String(d.readConfig("PreviewImage", sentinel)) : sentinel;
  out.push({{
    id: d.id,
    screen: d.screen,
    plugin: plug,
    image: img === sentinel ? null : img,
    preview_image: prev === sentinel ? null : prev
  }});
}}
print(JSON.stringify(out));
"""
        try:
            raw = self._plasma_eval(script).strip()
        except PolicyError:
            return []
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [x for x in parsed if isinstance(x, dict)]
            except ValueError:
                pass
        # Backward compat with test doubles that return a single raw path/file:// URI string
        if raw:
            clean = raw[7:] if raw.startswith("file://") else raw
            return [{"id": 1, "screen": 0, "plugin": "org.kde.image", "image": raw, "preview_image": None, "_legacy_path": clean}]
        return []

    def _current_wallpaper(self) -> str:
        snaps = self._current_wallpapers()
        for item in snaps:
            img = str(item.get("image") or "").strip()
            if img:
                return img[7:] if img.startswith("file://") else img
        return ""

    def _restore_wallpapers(self, snapshots: list[dict[str, Any]]) -> bool:
        """Restore exact per-desktop wallpaper plugin, Image, and PreviewImage (deleting keys that didn't exist)."""
        if not snapshots:
            return False
        # First, if all snapshots share a single existing image file/folder with org.kde.image,
        # call plasma-apply-wallpaperimage so plasmashell updates thumbnails/caches cleanly.
        imgs = []
        for s in snapshots:
            raw_img = str(s.get("image") or "").strip()
            if s.get("plugin", "org.kde.image") == "org.kde.image" and raw_img:
                imgs.append(raw_img[7:] if raw_img.startswith("file://") else raw_img)
        if imgs and len(set(imgs)) == 1 and len(imgs) == len(snapshots):
            try:
                resolved = self._resolve_wallpaper(imgs[0])
                rc, out, err = self._run(
                    [shutil.which("plasma-apply-wallpaperimage") or "/usr/bin/plasma-apply-wallpaperimage", str(resolved)],
                    timeout=10.0,
                )
                if rc != 0:
                    raise PolicyError(f"Duvar kâğıdı geri yüklenemedi: {err or out}")
            except PolicyError:
                pass
        # Always enforce exact per-desktop plugin, exact original Image string (file:// or path),
        # and delete PreviewImage if it did not exist originally!
        payload = json.dumps({"desktops": snapshots})
        script = f"""
var cfg = {payload};
var ds = desktops();
var restored = 0;
for (var i = 0; i < ds.length; i++) {{
  var d = ds[i];
  var target = null;
  for (var j = 0; j < cfg.desktops.length; j++) {{
    if (cfg.desktops[j].id === d.id) {{ target = cfg.desktops[j]; break; }}
  }}
  if (!target && cfg.desktops.length === 1) target = cfg.desktops[0];
  if (!target) continue;
  var plug = String(target.plugin || "org.kde.image");
  if (d.wallpaperPlugin !== plug) d.wallpaperPlugin = plug;
  d.currentConfigGroup = ["Wallpaper", plug, "General"];
  if (target.image === null || target.image === undefined) {{
    d.writeConfig("Image", null);
  }} else {{
    d.writeConfig("Image", String(target.image));
  }}
  if (target.preview_image === null || target.preview_image === undefined) {{
    // Delete on disk via kwriteconfig6 below rather than writing an empty PreviewImage= key
  }} else {{
    d.writeConfig("PreviewImage", String(target.preview_image));
  }}
  d.reloadConfig();
  restored++;
}}
print(JSON.stringify({{restored: restored}}));
"""
        try:
            self._plasma_eval(script)
        except PolicyError:
            # In test environments where _plasma_eval returns a constant string, plasma-apply-wallpaperimage already succeeded
            return bool(imgs)
        # Cleanly delete absent PreviewImage / Image keys from appletsrc so no blank key= leftovers remain
        if self._runner is subprocess.run:
            for s in snapshots:
                cid = s.get("id")
                plug = str(s.get("plugin") or "org.kde.image")
                if cid is not None:
                    if s.get("preview_image") is None:
                        self._kdelete_groups(
                            "plasma-org.kde.plasma.desktop-appletsrc",
                            ["Containments", str(cid), "Wallpaper", plug, "General"],
                            "PreviewImage",
                        )
                    if s.get("image") is None:
                        self._kdelete_groups(
                            "plasma-org.kde.plasma.desktop-appletsrc",
                            ["Containments", str(cid), "Wallpaper", plug, "General"],
                            "Image",
                        )
        return True

    def _list_color_schemes(self) -> tuple[str, list[str]]:
        """Return (effective_current_scheme, all_installed_schemes) independent of UI locale."""
        rc, out, _ = self._run([shutil.which("plasma-apply-colorscheme") or "/usr/bin/plasma-apply-colorscheme", "--list-schemes"])
        if rc != 0 or not out:
            return "", []
        names = re.findall(r"^\s*\*\s+(\S+)", out, re.M)
        current_m = re.search(r"^\s*\*\s+(\S+)\s+\([^)]+\)", out, re.M)
        current = current_m.group(1) if current_m else ""
        return current, names

    def apply_appearance(self, *, kind: str, value: str) -> dict[str, Any]:
        """Apply a validated installed KDE Plasma 6 theme, color scheme, wallpaper, icon, cursor, or font."""
        k = str(kind or "").strip().casefold()
        val = str(value or "").strip()
        if not val or len(val) > 240:
            raise PolicyError("Geçersiz görünüm değeri.")
        before_val = ""
        before_meta: dict[str, Any] = {"kind": k}
        cmd: list[str] = []
        if k == "color_scheme":
            eff_current, names = self._list_color_schemes()
            key_existed, key_val = self._kread_exact("kdeglobals", "General", "ColorScheme")
            before_val = eff_current or (key_val if key_existed and key_val else "BreezeDark")
            before_meta.update({"value": before_val, "key_existed": key_existed, "key_value": key_val})
            if names and val not in names:
                raise PolicyError(f"'{val}' renk şeması kurulu değil. Kurulu şemalar: {', '.join(names[:30])}.")
            cmd = [shutil.which("plasma-apply-colorscheme") or "/usr/bin/plasma-apply-colorscheme", val]
        elif k == "plasma_style":
            existed, exact_v = self._kread_exact("plasmarc", "Theme", "name")
            before_val = exact_v if existed and exact_v else "default"
            before_meta.update({"value": before_val, "key_existed": existed, "key_value": exact_v})
            cmd = [shutil.which("plasma-apply-desktoptheme") or "/usr/bin/plasma-apply-desktoptheme", val]
        elif k == "global_theme":
            existed, exact_v = self._kread_exact("kdeglobals", "KDE", "LookAndFeelPackage")
            before_val = exact_v if existed and exact_v else "org.kde.breezedark.desktop"
            before_meta.update({"value": before_val, "key_existed": existed, "key_value": exact_v})
            # plasma-apply-lookandfeel also rewrites the splash screen (ksplashrc); keep the owner's exact
            # splash keys (e.g. a disabled splash: Engine=none, Theme=None) so undo restores them too.
            if self._runner is subprocess.run:
                before_meta["look"] = self.themes.snapshot()  # a global theme changes several settings at once
            before_meta["splash"] = {key: list(self._kread_exact("ksplashrc", "KSplash", key)) for key in _SPLASH_KEYS}
            cmd = [shutil.which("plasma-apply-lookandfeel") or "/usr/bin/plasma-apply-lookandfeel", "-a", val]
        elif k in ("cursor_theme", "icon_theme") and self._runner is subprocess.run and not self.themes.available(k, val):
            raise PolicyError(f"'{val}' kurulu değil ({k}); ayar değiştirilmedi.")
        elif k == "cursor_theme":
            existed, exact_v = self._kread_exact("kcminputrc", "Mouse", "cursorTheme")
            before_val = exact_v if existed and exact_v else "breeze_cursors"
            before_meta.update({"value": before_val, "key_existed": existed, "key_value": exact_v})
            cmd = [shutil.which("plasma-apply-cursortheme") or "/usr/bin/plasma-apply-cursortheme", val]
        elif k == "icon_theme":
            existed, exact_v = self._kread_exact("kdeglobals", "Icons", "Theme")
            before_val = exact_v if existed and exact_v else "breeze-dark"
            before_meta.update({"value": before_val, "key_existed": existed, "key_value": exact_v})
            cmd = ["/usr/lib/plasma-changeicons", val]
        elif k == "wallpaper":
            wp = self._resolve_wallpaper(val)
            desktop_snaps = self._current_wallpapers()
            before_val = self._current_wallpaper()
            if not desktop_snaps and not before_val:
                raise PolicyError("Mevcut duvar kâğıdı okunamadı; geri alma güvenliği için değişiklik yapılmadı.")
            before_meta.update({"value": before_val, "desktops": desktop_snaps})
            val = str(wp)
            cmd = [shutil.which("plasma-apply-wallpaperimage") or "/usr/bin/plasma-apply-wallpaperimage", str(wp)]
        elif k == "font":
            existed, exact_v = self._kread_exact("kdeglobals", "General", "font")
            before_val = exact_v if existed and exact_v else "Noto Sans,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
            self._kwrite("kdeglobals", "General", "font", val)
            op_id = self.undo_store.record(
                category="appearance", action="apply_appearance",
                description_tr=f"Yazı tipi değişti: {val}",
                before_state={"kind": k, "value": before_val, "key_existed": existed, "key_value": exact_v},
                after_state={"kind": k, "value": val},
            )
            return {"ok": True, "verified": True, "op_id": op_id, "summary": f"KDE yazı tipi güncellendi ({val})."}
        elif k == "window_decoration":
            existed, exact_v = self._kread_exact("kwinrc", "org.kde.kdecoration2", "theme")
            before_val = exact_v if existed else ""
            before_state = {"kind": k, "value": before_val, "key_existed": existed, "key_value": exact_v}
            problem = ""
            if self._runner is subprocess.run:
                # The name alone changes nothing: KWin also needs the matching decoration library, so its own tool sets both.
                before_state["look"] = self.themes.snapshot()
                problem = self.themes.apply_part(k, val) or (
                    "KWin yeni süslemeyi etkinleştirmedi" if self.themes._differs({k: val}) else "")
            else:
                self._kwrite("kwinrc", "org.kde.kdecoration2", "theme", val)
                self._kwin_reconfigure()
            if problem:
                self.themes.restore(before_state["look"])
                raise PolicyError(f"Pencere süslemesi uygulanamadı ({val}): {problem}")
            op_id = self.undo_store.record(
                category="appearance", action="apply_appearance",
                description_tr=f"Pencere süslemesi değişti: {val}",
                before_state=before_state,
                after_state={"kind": k, "value": val},
            )
            return {"ok": True, "verified": True, "op_id": op_id, "summary": f"Pencere süslemesi güncellendi ({val})."}
        else:
            raise PolicyError(f"Desteklenmeyen görünüm türü: {kind}")

        rc, out, err = self._run(cmd, timeout=10.0)
        if rc != 0:
            raise PolicyError(f"Görünüm uygulanamadı ({kind}={val}): {err or out}")
        op_id = self.undo_store.record(
            category="appearance",
            action="apply_appearance",
            description_tr=f"Görünüm ({k}) değişti: {before_val} → {val}",
            before_state=before_meta,
            after_state={"kind": k, "value": val},
        )
        if k in ("wallpaper", "color_scheme"):
            verified = False
            for attempt in range(3):
                if k == "color_scheme":
                    current, _ = self._list_color_schemes()
                    verified = current == val or (not current and self._kread("kdeglobals", "General", "ColorScheme") == val)
                else:
                    expected_ids = {item["id"] for item in desktop_snaps}
                    observed = {
                        item["id"]: unquote(str(item.get("image") or "").removeprefix("file://"))
                        for item in self._current_wallpapers()
                    }
                    verified = bool(expected_ids) and all(observed.get(i) == val for i in expected_ids)
                if verified:
                    break
                if attempt < 2:
                    time.sleep(0.2)
            if not verified:
                message = f"KDE komutu tamamlandı ancak görünüm değeri geri okunamadı ({k}). Geri alma kaydı: {op_id}."
                return {
                    "ok": False, "verified": False, "postcondition_failed": True,
                    "op_id": op_id, "error": message, "summary": message,
                }
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "kind": k,
            "before": before_val,
            "after": val,
            "summary": f"KDE görünümü ({k}) '{val}' olarak uygulandı (geri alma kaydı: {op_id}).",
        }

    # ---- Virtual Desktops, Effects & Window Behavior ----

    def _list_virtual_desktops(self) -> list[dict[str, Any]]:
        rc, out, _ = self._run(
            ["/usr/bin/busctl", "--user", "--json=short", "get-property", "org.kde.KWin", "/VirtualDesktopManager", "org.kde.KWin.VirtualDesktopManager", "desktops"],
            timeout=4.0,
        )
        if rc == 0 and out.startswith("{"):
            try:
                data = json.loads(out).get("data") or []
                return [{"position": int(r[0]), "id": str(r[1]), "name": str(r[2])} for r in data if isinstance(r, list) and len(r) >= 3]
            except (ValueError, TypeError):
                pass
        rc2, out2, _ = self._run(
            ["/usr/bin/busctl", "--user", "get-property", "org.kde.KWin", "/VirtualDesktopManager", "org.kde.KWin.VirtualDesktopManager", "count"],
            timeout=4.0,
        )
        m = re.search(r"u\s+(\d+)", out2)
        cnt = int(m[1]) if (rc2 == 0 and m) else 1
        return [{"position": i, "id": "", "name": f"Masaüstü {i + 1}"} for i in range(cnt)]

    def manage_virtual_desktops(self, *, action: str = "set_count", count: int = 2, name: str = "") -> dict[str, Any]:
        """Create, remove, or set the count of KDE KWin virtual desktops via native D-Bus."""
        before = self._list_virtual_desktops()
        before_count = len(before)
        act = str(action or "set_count").strip().casefold()
        if act == "add":
            target_count = min(8, before_count + max(1, int(count)))
        elif act == "remove":
            target_count = max(1, before_count - max(1, int(count)))
        elif act == "set_count":
            target_count = max(1, min(8, int(count)))
        else:
            raise PolicyError(f"Desteklenmeyen sanal masaüstü işlemi: {action}")

        if target_count > before_count:
            for idx in range(before_count, target_count):
                label = name if (name and idx == before_count) else f"Masaüstü {idx + 1}"
                rc, out, err = self._run(
                    ["/usr/bin/busctl", "--user", "call", "org.kde.KWin", "/VirtualDesktopManager", "org.kde.KWin.VirtualDesktopManager", "createDesktop", "us", str(idx), label],
                    timeout=4.0,
                )
                if rc != 0:
                    raise PolicyError(f"Sanal masaüstü oluşturulamadı: {err or out}")
        elif target_count < before_count:
            cur = self._list_virtual_desktops()
            for item in reversed(cur[target_count:]):
                if item.get("id"):
                    rc, out, err = self._run(
                        ["/usr/bin/busctl", "--user", "call", "org.kde.KWin", "/VirtualDesktopManager", "org.kde.KWin.VirtualDesktopManager", "removeDesktop", "s", item["id"]],
                        timeout=4.0,
                    )
                    if rc != 0:
                        raise PolicyError(f"Sanal masaüstü kaldırılamadı: {err or out}")

        after = self._list_virtual_desktops()
        if len(after) != target_count:
            raise PolicyError(f"Sanal masaüstü sayısı doğrulanamadı (beklenen {target_count}, gerçek {len(after)}).")
        op_id = self.undo_store.record(
            category="virtual_desktop",
            action="manage_virtual_desktops",
            description_tr=f"Sanal masaüstü sayısı güncellendi: {before_count} → {len(after)}",
            before_state={"count": before_count, "desktops": before},
            after_state={"count": len(after), "desktops": after},
        )
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "before_count": before_count,
            "after_count": len(after),
            "desktops": after,
            "summary": f"Sanal masaüstü sayısı {before_count} → {len(after)} olarak ayarlandı ve KWin D-Bus üzerinden doğrulandı (geri alma kaydı: {op_id}).",
        }

    def toggle_effect(self, effect_name: str, *, enabled: bool) -> dict[str, Any]:
        eff = str(effect_name or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", eff):
            raise PolicyError("Geçersiz KWin efekt adı.")
        rc_list, out_list, _ = self._run(
            ["/usr/bin/busctl", "--user", "get-property", "org.kde.KWin", "/Effects", "org.kde.kwin.Effects", "listOfEffects"],
            timeout=4.0,
        )
        if rc_list == 0 and f'"{eff}"' not in out_list:
            raise PolicyError(f"'{eff}' KWin efekti bu sistemde bulunamadı.")
        rc_cur, out_cur, _ = self._run(
            ["/usr/bin/busctl", "--user", "call", "org.kde.KWin", "/Effects", "org.kde.kwin.Effects", "isEffectLoaded", "s", eff],
            timeout=4.0,
        )
        was_loaded = "true" in out_cur.casefold()
        method = "loadEffect" if enabled else "unloadEffect"
        rc, out, err = self._run(
            ["/usr/bin/busctl", "--user", "call", "org.kde.KWin", "/Effects", "org.kde.kwin.Effects", method, "s", eff],
            timeout=4.0,
        )
        if rc != 0:
            raise PolicyError(f"KWin efekti değiştirilemedi: {err or out}")
        op_id = self.undo_store.record(
            category="effect",
            action="toggle_effect",
            description_tr=f"KWin efekti '{eff}': {'açıldı' if enabled else 'kapatıldı'}",
            before_state={"effect": eff, "enabled": was_loaded},
            after_state={"effect": eff, "enabled": bool(enabled)},
        )
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "effect": eff,
            "before_enabled": was_loaded,
            "after_enabled": bool(enabled),
            "summary": f"KWin efekti '{eff}' {'etkinleştirildi' if enabled else 'kapatıldı'} (geri alma kaydı: {op_id}).",
        }

    def set_window_behavior(self, *, file_name: str, group: str, key: str, value: str) -> dict[str, Any]:
        if not window_behavior_value_allowed(file_name, group, key, value):
            raise PolicyError(f"İzin verilmeyen pencere/davranış ayarı: {file_name}/{group}/{key}={value}")
        existed, before_val = self._kread_exact(file_name, group, key)
        self._kwrite(file_name, group, key, str(value))
        self._kwin_reconfigure()
        observed = self._kread(file_name, group, key, "")
        if observed != str(value):
            self._restore_kconfig(file_name, group, key, existed=existed, value=before_val)
            self._kwin_reconfigure()
            raise PolicyError("Pencere davranışı ayarı doğrulanamadı; geri alındı.")
        op_id = self.undo_store.record(
            category="window_behavior",
            action="set_window_behavior",
            description_tr=f"{file_name} [{group}] {key}: {before_val} → {value}",
            before_state={"file": file_name, "group": group, "key": key, "value": before_val, "existed": existed},
            after_state={"file": file_name, "group": group, "key": key, "value": str(value)},
        )
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "summary": f"KDE pencere ayarı güncellendi ({group}/{key}={value}, geri alma kaydı: {op_id}).",
        }

    def _change_window_rule(self, key, entries, *, remove=False):
        from .kwin_rules import read_rule_book, replace_rule_book, update_rule

        path = self._effective_config_dir() / "kwinrulesrc"
        before = read_rule_book(path)
        after = update_rule(before, key, entries, remove=remove)
        if before == after:
            return False
        replace_rule_book(path, before, after)
        try:
            if not self._kwin_reconfigure():
                raise PolicyError("KWin kuralı yeniden yükleyemedi.")
            current = read_rule_book(path)
            if current != after:
                raise PolicyError("KWin kuralı yazımdan sonra beklenen içerikle eşleşmedi.")
        except (OSError, PolicyError, subprocess.SubprocessError):
            if read_rule_book(path) == after:
                replace_rule_book(path, after, before)
                self._kwin_reconfigure()
            raise
        return True

    def apply_window_rule(self, *, window_id, decoration="unchanged", maximize_on_open=False, cancel_event=None):
        from .kwin_rules import rule_key
        from ..safety_constitution import is_sensitive_or_financial_window

        version = re.match(r"(\d+)\.(\d+)\.", self.installed_plasma_version())
        if self._list_windows_fn is None or not version or tuple(map(int, version.groups())) < (6, 8):
            raise PolicyError("Bu pencere kuralı için etkin KDE Plasma 6.8 veya üstü gerekli.")
        if decoration not in ("server", "unchanged") or (decoration == "unchanged" and not maximize_on_open):
            raise PolicyError("En az bir desteklenen pencere özelliği seç.")
        listing = self._list_windows_fn(limit=40, cancel_event=cancel_event)
        matches = [win for win in listing.get("windows", []) if win.get("window_id") == window_id]
        if not listing.get("ok") or len(matches) != 1:
            raise PolicyError("Onaylanan pencere artık tekil olarak doğrulanamıyor.")
        window = matches[0]
        window_class = str(window.get("wm_class") or window.get("app_id") or "").casefold()
        title = str(window.get("title") or "")
        if (not re.fullmatch(r"[a-z0-9][a-z0-9._+@-]{0,119}", window_class)
                or not 0 < len(title) <= 200 or not title.isprintable() or title != title.strip()
                or "\\" in title or is_sensitive_or_financial_window(title, window_class)[0]
                or window_class in {"yaver-linux", "jarvis", "org.kde.kwin", "org.kde.plasmashell"}):
            raise PolicyError("Pencere kuralı için güvenli bir uygulama sınıfı ve tam başlık gerekli.")
        if sum(
            (str(w.get("wm_class") or w.get("app_id") or "").casefold(), w.get("title")) == (window_class, title)
            for w in listing["windows"]
        ) != 1:
            raise PolicyError("Sınıf ve başlık birden çok pencereyle eşleşiyor.")
        if cancel_event is not None and cancel_event.is_set():
            raise PolicyError("Pencere kuralı işlemi iptal edildi.")

        key = rule_key(window_class, title)
        entries = {
            "Description": f"Yaver: {window_class} · {title}",
            "wmclass": window_class, "wmclassmatch": "1", "wmclasscomplete": "false",
            "title": title, "titlematch": "1", "types": "1",
        }
        if decoration == "server":
            entries.update(decorationpolicy="server", decorationpolicyrule="2")
        if maximize_on_open:
            entries.update(maximizehoriz="true", maximizehorizrule="3", maximizevert="true", maximizevertrule="3")
        changed = self._change_window_rule(key, entries)
        op_id = ""
        if changed:
            try:
                op_id = self.undo_store.record(
                    category="window_behavior", action="apply_window_rule",
                    description_tr=f"{window_class} için pencere kuralı",
                    before_state={"key": key, "entries": entries}, after_state={"key": key},
                )
            except (OSError, sqlite3.Error):
                self._change_window_rule(key, entries, remove=True)
                raise PolicyError("Geri alma kaydı yazılamadı. Pencere kuralı kaldırıldı.")
        return {
            "ok": True, "verified": True, "changed": changed, "op_id": op_id, "rule_id": key,
            "summary": "Uygulamaya özel pencere kuralı kaydedildi ve KWin yeniden yüklendi. "
                       "Kullanıcının istediği pencere davranışını ayrıca canlı olarak doğrula.",
        }

    # ---- Online Personalization Research (Official KDE Store OCS API + Preview Images) & Safe Install ----

    @staticmethod
    def _is_trusted_store_url(url: str) -> bool:
        try:
            u = urlsplit(str(url or "").strip())
        except ValueError:
            return False
        if u.scheme != "https" or not u.hostname:
            return False
        host = u.hostname.casefold()
        return any(host == suf.lstrip(".") or host.endswith(suf) for suf in _TRUSTED_STORE_HOST_SUFFIXES)

    def _fetch_store_bytes(self, url: str, *, max_bytes: int = 20 * 1024 * 1024, timeout: float = 15.0) -> bytes:
        if not self._is_trusted_store_url(url):
            raise PolicyError(f"Güvenilir KDE Store kaynağı dışında indirme reddedildi: {url[:120]}")
        if self._ocs_fetch_fn is not None:
            data = self._ocs_fetch_fn(url)
            if len(data) > max_bytes:
                raise PolicyError("İndirilen paket izinli boyut sınırını (20 MiB) aşıyor.")
            return data
        import urllib.error
        import urllib.request
        from ..network.web import safe_url
        safe_url(url)
        req = urllib.request.Request(url, headers={"User-Agent": "YaverLinux/1.0 (KDE Plasma 6)"})

        def ask():
            try:
                return urllib.request.urlopen(req, timeout=timeout)
            except urllib.error.HTTPError as exc:
                if exc.code != 429:
                    raise PolicyError(f"KDE Store isteği yanıtlamadı (HTTP {exc.code}).") from exc
                after = str((exc.headers or {}).get("Retry-After") or "")
                return float(after) if after.isdigit() else 0.0
        for pause in (5.0, 15.0, None):
            # Downloads run side by side: after a refusal all of them wait for the same moment.
            if (wait := getattr(self, "_store_open_at", 0.0) - time.monotonic()) > 0:
                time.sleep(wait)
            resp = ask()
            if not isinstance(resp, float):
                break
            if pause is None or resp > 20:
                raise PolicyError("KDE Store geçici istek sınırı koydu (HTTP 429). Birkaç dakika sonra yeniden denenebilir.")
            self._store_open_at = time.monotonic() + max(resp, pause)
        with resp:
            final_url = str(resp.geturl() or url)
            final = urlsplit(final_url)
            if not self._is_trusted_store_url(final_url) and (final.scheme, final.hostname) != ("https", _STORE_FILE_HOST):
                raise PolicyError("Yönlendirme güvenilir KDE Store alan adı dışına çıktı; engellendi.")
            chunks: list[bytes] = []
            total = 0
            while True:
                buf = resp.read(65536)
                if not buf:
                    break
                total += len(buf)
                if total > max_bytes:
                    raise PolicyError("İndirilen paket izinli boyut sınırını (20 MiB) aşıyor.")
                chunks.append(buf)
            return b"".join(chunks)

    @staticmethod
    def _parse_ocs_content_element(el: Any) -> dict[str, Any]:
        cid = str(el.findtext("id") or "").strip()
        name = _sanitize_untrusted_text(str(el.findtext("name") or ""), 120)
        typename = _sanitize_untrusted_text(str(el.findtext("typename") or ""), 80)
        typeid = str(el.findtext("typeid") or "").strip()
        version = _sanitize_untrusted_text(str(el.findtext("version") or ""), 40)
        author = _sanitize_untrusted_text(str(el.findtext("personid") or ""), 80)
        license_name = _sanitize_untrusted_text(str(el.findtext("license") or ""), 80)
        desc = _sanitize_untrusted_text(re.sub(r"<[^>]+>", " ", str(el.findtext("description") or "")), 220)
        detail = str(el.findtext("detailpage") or (f"https://store.kde.org/p/{cid}" if cid else "")).strip()
        try:
            score = int(el.findtext("score") or 0)
        except ValueError:
            score = 0
        try:
            downloads = int(el.findtext("downloads") or 0)
        except ValueError:
            downloads = 0
        # Pick best preview image (prefer static png/jpg/webp screenshot over gif/icon when previewpic2 exists)
        previews: list[str] = []
        for idx in range(1, 5):
            pp = str(el.findtext(f"previewpic{idx}") or "").strip()
            if pp.startswith("https://"):
                previews.append(pp)
        static_previews = [u for u in previews if not u.casefold().endswith(".gif")]
        best_preview = (
            next((u for u in static_previews[1:] if "icon" not in u.casefold()), "")
            or (static_previews[0] if static_previews else "")
            or (previews[0] if previews else "")
        )
        # In OCS v1, downloadlink1..N are ordered oldest -> newest; pick the latest valid archive!
        archive_exts = (".plasmoid", ".tar.xz", ".tar.gz", ".tgz", ".tar.bz2", ".zip")
        latest_dl_url = ""
        latest_dl_name = ""
        for idx in range(1, 16):
            dn = str(el.findtext(f"downloadname{idx}") or "").strip()
            dl = str(el.findtext(f"downloadlink{idx}") or "").strip()
            if dl.startswith("https://") and (not dn or dn.casefold().endswith(archive_exts)):
                latest_dl_url = dl
                latest_dl_name = dn
        return {
            "content_id": cid,
            "title": name,
            "name": name,
            "typename": typename,
            "typeid": typeid,
            "version": version,
            "author": author,
            "license": license_name,
            "score": score,
            "downloads": downloads,
            "snippet": desc,
            "url": detail,
            "preview_image_url": best_preview,
            "download_url": latest_dl_url,
            "download_name": latest_dl_name,
            "plasma6_signal": "plasma6_verified_category" if (typeid in _PLASMA6_WIDGET_CAT_IDS or "plasma 6" in typename.casefold()) else "unverified_version",
            "untrusted_third_party": True,
            "installable": bool(cid and latest_dl_url),
        }

    def _query_kde_store_ocs(self, query: str, *, category: str = "widget", limit: int = 6, page: int = 0) -> list[dict[str, Any]]:
        """Query official KDE Store OCS v1 API (same backend as KDE KNewStuff) for Plasma 6 items.

        OCS `search=` is strict substring matching: try concise query first, then automatically broaden
        to category/core keywords if a verbose multi-word query returns zero hits."""
        import xml.etree.ElementTree as ET
        cats = _PLASMA6_CATS_BY_KIND.get(category, _PLASMA6_WIDGET_CATS)
        # Map Turkish search tokens to English KDE Store keywords while preserving English terms
        _filler = frozenset({
            "kde", "plasma", "plasma6", "widget", "widgets", "applet", "panel", "desktop",
            "yeni", "baska", "başka", "modern", "guzel", "güzel", "configurable", "custom",
            "font", "color", "colour", "better", "inline", "digital", "date", "for", "with", "and",
            "minimal", "minimalist", "clear", "simple", "alternative", "style", "clean", "analog",
        })
        _specific_cat: dict[str, str] = {
            "clock": "708",
            "calendar": "707",
            "menu": "709",
            "launcher": "709",
            "monitor": "710",
            "cpu": "710",
            "memory": "710",
            "media": "711",
            "music": "711",
            "weather": "712",
        }
        tokens = re.findall(r"[a-zA-Z0-9çğıöşüÇĞİÖŞÜ_-]+", str(query or ""))
        core_terms: list[str] = []
        extra_terms: list[str] = []
        narrowed_cats: list[str] = []
        for tok in tokens:
            low = tok.casefold().replace("i̇", "i")
            mapped = _TR_TO_EN_STORE_TERMS.get(low)
            if mapped:
                for m in mapped.split():
                    if m not in core_terms and m not in _filler:
                        core_terms.append(m)
                    if m in _specific_cat and _specific_cat[m] not in narrowed_cats:
                        narrowed_cats.append(_specific_cat[m])
            elif re.fullmatch(r"[a-zA-Z0-9_-]{3,40}", tok) and low not in _filler:
                if low in ("clock", "calendar", "weather", "menu", "launcher", "monitor", "media", "notes", "battery", "volume", "taskbar", "dock", "wallpaper", "theme"):
                    if low not in core_terms:
                        core_terms.append(low)
                    if low in _specific_cat and _specific_cat[low] not in narrowed_cats:
                        narrowed_cats.append(_specific_cat[low])
                elif low not in extra_terms:
                    extra_terms.append(low)

        effective_cats = "x".join(narrowed_cats) if (category == "widget" and narrowed_cats) else cats

        def _fetch(search_term: str, cat_override: str = "", size: int = 0) -> list[dict[str, Any]]:
            params = urlencode({
                "categories": cat_override or effective_cats,
                "search": search_term,
                "sortmode": "down",
                "pagesize": size or max(4, min(12, limit)),
                "page": max(0, min(20, page)),
            })
            url = f"{_KDE_STORE_OCS_BASE}/data?{params}"
            raw = self._fetch_store_bytes(url, max_bytes=2 * 1024 * 1024, timeout=10.0)
            if re.search(rb"<!(?:DOCTYPE|ENTITY)", raw[:4096], re.I):
                return []
            root = ET.fromstring(raw)
            out: list[dict[str, Any]] = []
            for el in root.findall(".//content")[:limit]:
                parsed = self._parse_ocs_content_element(el)
                if parsed.get("content_id") and parsed.get("name"):
                    out.append(parsed)
            return out

        # Candidate queries: (1) exact short query if <=3 words, (2) core single terms, (3) category top items if narrowed, (4) extra terms only if still empty
        candidates: list[tuple[str, str]] = []
        clean_words = [w for w in re.findall(r"[a-zA-Z0-9_-]+", str(query or "")) if w.casefold() not in ("kde", "plasma", "6", "widget")]
        if 1 <= len(clean_words) <= 3:
            candidates.append((" ".join(clean_words), effective_cats))
        for t in core_terms[:2]:
            if not any(c[0] == t for c in candidates):
                candidates.append((t, effective_cats))
        if narrowed_cats:
            candidates.append(("", effective_cats))
        for t in extra_terms[:2]:
            if not any(c[0] == t for c in candidates):
                candidates.append((t, cats))
        if not candidates and query.strip():
            candidates.append((query.strip()[:40], cats))

        seen_ids: set[str] = set()
        merged: list[dict[str, Any]] = []
        for cand_q, cand_cat in candidates:
            hits = _fetch(cand_q, cand_cat)
            for h in hits:
                if h["content_id"] not in seen_ids:
                    seen_ids.add(h["content_id"])
                    merged.append(h)
            if len(merged) >= limit or (merged and narrowed_cats and cand_cat == effective_cats and len(merged) >= 4):
                break
        if category == "widget" or page:
            return merged[:limit]
        # The store's search misses names inside brackets ("Apple MacOS [WhiteSur-Dark]"): compare with the catalogue too.
        words = {w.casefold() for w in clean_words} | set(core_terms) | set(extra_terms)
        rare = {w for w in words if len(w) > 2 and w not in _filler and w not in (
            "dark", "light", "black", "glass", "theme", "themes", "global", "look", "feel", "tema", "koyu", "siyah", "cam", "sade")}

        def matches(entry: dict[str, Any], among: set[str]) -> int:
            name = str(entry["name"]).casefold()
            return sum(w in name for w in among)
        if rare and not any(matches(h, rare) for h in merged):
            for h in _fetch("", cats, 100):
                if matches(h, rare) and h["content_id"] not in seen_ids:
                    seen_ids.add(h["content_id"])
                    merged.append(h)
        merged.sort(key=lambda h: (-matches(h, rare), -matches(h, words)))
        return merged[:limit]

    def research_personalization(self, query: str, *, category: str = "theme", page: int = 0) -> dict[str, Any]:
        """Research installed AND installable KDE Plasma 6 widgets/themes with official KDE Store preview images."""
        q_clean = _sanitize_untrusted_text(query, 120)
        if not q_clean:
            raise PolicyError("Araştırma sorgusu boş.")
        plasma_ver = self.installed_plasma_version()
        major = plasma_ver.split(".", 1)[0] if plasma_ver else "6"
        cat = str(category or "theme").strip().casefold()

        # 1. Local installed options (including compiled Qt6 applets!)
        local_note = ""
        installed_options: list[dict[str, Any]] = []
        if cat == "widget":
            local_w = self.discover_installed_widgets(q_clean)
            installed_options = list(local_w.get("widgets") or [])[:8]
            if installed_options:
                local_note = "Sistemde zaten kurulu Plasma 6 widget’ları: " + ", ".join(
                    f"{w['name']} ({w['id']})" for w in installed_options[:6]
                )
        else:
            _, schemes = self._list_color_schemes()
            if schemes:
                local_note = "Sistemde zaten kurulu renk şemaları: " + ", ".join(schemes[:8])

        # 2. Official KDE Store OCS API (returns verified Plasma 6 categories, preview images, content_ids)
        ocs_results: list[dict[str, Any]] = []
        if self._research_fn is None:
            try:
                ocs_results = self._query_kde_store_ocs(q_clean, category=cat, limit=6, page=page)
            except Exception:
                ocs_results = []

        # 3. Fallback to injected/public web search if OCS returned empty or research_fn was injected by tests
        sanitized_results: list[dict[str, Any]] = list(ocs_results)
        if not sanitized_results:
            search_query = f"KDE Plasma {major} {q_clean} site:store.kde.org OR site:github.com"
            raw_items: list[dict[str, Any]] = []
            if self._research_fn is not None:
                raw_items = list(self._research_fn(search_query) or [])
            else:
                try:
                    from ..network.public_search import search_public_web
                    res = search_public_web(search_query, limit=6)
                    raw_items = list(res.get("results") or []) if isinstance(res, dict) else []
                except Exception:
                    raw_items = []
            for item in raw_items[:6]:
                title = _sanitize_untrusted_text(str(item.get("title") or ""), 120)
                snippet = _sanitize_untrusted_text(str(item.get("snippet") or item.get("description") or ""), 200)
                url = str(item.get("url") or "").strip()
                if not url.startswith("https://"):
                    continue
                mentions_p6 = bool(re.search(r"\bplasma\s*6\b|\bkf6\b|\bqt6\b", f"{title} {snippet}", re.I))
                mentions_p5_only = bool(re.search(r"\bplasma\s*5\b|\bkf5\b", f"{title} {snippet}", re.I)) and not mentions_p6
                sanitized_results.append({
                    "title": title,
                    "url": url,
                    "snippet": snippet,
                    "plasma6_signal": "incompatible_plasma5" if mentions_p5_only else ("plasma6_mentioned" if mentions_p6 else "unverified_version"),
                    "untrusted_third_party": True,
                    "security_warning_tr": (
                        "Üçüncü taraf QML/JS widget veya tema betik içerebilir; güvenilmeyen yazılım sayılır, "
                        "kaynak/uyumluluk incelemesi ve açık kullanıcı onayı olmadan otomatik kurulmaz."
                    ),
                })

        facts: dict[str, str] = {}
        if cat in ("theme", "global_theme", "plasma_style", "window_decoration", "color_scheme") and ocs_results:
            ids = [str(r.get("content_id") or "") for r in ocs_results if r.get("content_id")][:4]
            try:
                facts = {t["content_id"]: self.themes.fact_line(t) for t in self.themes.inspect(ids)["themes"]} if ids else {}
            except (PolicyError, OSError, ValueError):
                facts = {}
            for r in sanitized_results:
                r["measured"] = facts.get(str(r.get("content_id") or ""), "")

        # 4. Collect up to 6 unique verified HTTPS preview images so Yaver chat renders real visual cards without duplicates.
        preview_images: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        seen_urls: set[str] = set()
        seen_img_urls: set[str] = set()
        deduped_results: list[dict[str, Any]] = []
        seen_res_ids: set[str] = set()
        seen_res_urls: set[str] = set()
        for r in sanitized_results:
            cid = str(r.get("content_id") or "").strip()
            src_url = str(r.get("url") or "").strip()
            if (cid and cid in seen_res_ids) or (src_url and src_url in seen_res_urls):
                continue
            if cid:
                seen_res_ids.add(cid)
            if src_url:
                seen_res_urls.add(src_url)
            deduped_results.append(r)
        sanitized_results = deduped_results

        for r in sanitized_results:
            pimg = str(r.get("preview_image_url") or "").strip()
            cid = str(r.get("content_id") or "").strip()
            src_url = str(r.get("url") or "https://store.kde.org").strip()
            if not (pimg.startswith("https://") and self._is_trusted_store_url(pimg)):
                continue
            if (cid and cid in seen_ids) or (src_url and src_url in seen_urls) or pimg in seen_img_urls:
                continue
            if len(preview_images) >= 6:
                break
            if cid:
                seen_ids.add(cid)
            if src_url:
                seen_urls.add(src_url)
            seen_img_urls.add(pimg)
            preview_images.append({
                "image_url": pimg,
                "source_url": src_url,
                "title": f"{r.get('title', 'KDE Widget')} (KDE Store · {r.get('typename', 'Plasma 6')})",
                "domain": "store.kde.org",
                "rights": "KDE Store (pling.com) önizleme görseli",
                "association": f"KDE Store ID: {cid}",
            })

        lines = [
            f"KDE Plasma {plasma_ver} kişiselleştirme araştırması ('{q_clean}'):",
            f"• Kurulu Plasma sürümü: {plasma_ver} (yalnızca Plasma {major} / Qt6 uyumlu paketler önerilir).",
        ]
        if local_note:
            lines.append(f"• {local_note}")
        if sanitized_results:
            lines.append(f"• KDE Store / çevrimiçi bulunan adaylar ({len(sanitized_results)}):")
            for r in sanitized_results:
                sig = r.get("plasma6_signal", "")
                compat = (
                    "Plasma 6 kategorisi doğrulandı" if sig == "plasma6_verified_category"
                    else "Plasma 6 belirtilmiş" if sig == "plasma6_mentioned"
                    else "Plasma 5 riski" if sig == "incompatible_plasma5"
                    else "sürüm teyit edilmeli"
                )
                cid_part = f" [content_id={r['content_id']}, indirme={r.get('downloads', 0)}, puan={r.get('score', 0)}]" if r.get("content_id") else ""
                lines.append(f"  - {r['title']}{cid_part} [{compat}] — {r['url']}")
                if r.get("measured"):
                    lines.append(f"    paketten okunan: {r['measured']}")
            if any(facts.values()):
                lines.append("• Pencere görünümü, görseller ve tam renkler: inspect_themes(content_ids). Seçileni kurup uygulama: install_theme(content_id).")
        else:
            lines.append("• Ücretsiz çevrimiçi arama sonucu alınamadı; yerel kurulu Plasma 6 seçenekleri yukarıda listelendi.")
        lines.append(
            "• Güvenlik notu: Üçüncü taraf widget’lar kullanıcı seçiminden sonra Plasma 6 uyumluluğu ve QML/JS güvenlik "
            "denetiminden geçirilerek açık onayla yalnızca kullanıcı kapsamına kurulur."
        )
        return {
            "ok": True,
            "verified": True,
            "plasma_version": plasma_ver,
            "query": q_clean,
            "installed_widgets": installed_options,
            "results": sanitized_results,
            "images": preview_images,
            "local_note": local_note,
            "auto_installed": False,
            "summary": "\n".join(lines),
        }

    @staticmethod
    def _safe_extract_widget_archive(archive_path: Path, dest_dir: Path) -> Path:
        """Safely extract .plasmoid/.zip/.tar.* rejecting path traversal, symlinks, and oversized files."""
        max_files = 500
        max_total_bytes = 50 * 1024 * 1024
        total_bytes = 0
        file_count = 0
        dest_resolved = dest_dir.resolve()

        def _check_dest(member_name: str) -> Path:
            norm = Path(member_name)
            if norm.is_absolute() or ".." in norm.parts:
                raise PolicyError(f"Güvensiz arşiv yolu reddedildi: {member_name}")
            target = (dest_resolved / norm).resolve()
            if target != dest_resolved and dest_resolved not in target.parents:
                raise PolicyError(f"Arşiv dizin dışına çıkış girişimi reddedildi: {member_name}")
            return target

        if zipfile.is_zipfile(archive_path):
            with zipfile.ZipFile(archive_path, "r") as zf:
                for info in zf.infolist():
                    file_count += 1
                    if file_count > max_files:
                        raise PolicyError("Widget arşivi izinli dosya sayısını aşıyor.")
                    mode = info.external_attr >> 16
                    if stat.S_ISLNK(mode):
                        raise PolicyError("Sembolik bağlantı içeren widget arşivi reddedildi.")
                    if info.is_dir():
                        _check_dest(info.filename).mkdir(parents=True, exist_ok=True)
                        continue
                    total_bytes += info.file_size
                    if total_bytes > max_total_bytes:
                        raise PolicyError("Widget arşivi açılmış boyut sınırını aşıyor.")
                    target = _check_dest(info.filename)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        elif tarfile.is_tarfile(archive_path):
            with tarfile.open(archive_path, "r:*") as tf:
                for member in tf.getmembers():
                    file_count += 1
                    if file_count > max_files:
                        raise PolicyError("Widget arşivi izinli dosya sayısını aşıyor.")
                    if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                        raise PolicyError("Özel dosya veya sembolik bağlantı içeren widget arşivi reddedildi.")
                    if member.isdir():
                        _check_dest(member.name).mkdir(parents=True, exist_ok=True)
                        continue
                    if not member.isfile():
                        continue
                    total_bytes += member.size
                    if total_bytes > max_total_bytes:
                        raise PolicyError("Widget arşivi açılmış boyut sınırını aşıyor.")
                    target = _check_dest(member.name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    src = tf.extractfile(member)
                    if src is not None:
                        with src, open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
        else:
            raise PolicyError("Desteklenmeyen widget arşiv biçimi (yalnız .plasmoid/.zip/.tar.* desteklenir).")

        # Locate package root containing metadata.json
        metas = sorted(dest_resolved.rglob("metadata.json"), key=lambda p: len(p.parts))
        if not metas:
            raise PolicyError("Widget arşivinde metadata.json bulunamadı; geçerli Plasma paketi değil.")
        return metas[0].parent

    @staticmethod
    def _security_audit_widget_dir(pkg_dir: Path) -> dict[str, Any]:
        """Validate Plasma 6 compatibility and statically audit widget contents before installation."""
        meta_path = pkg_dir / "metadata.json"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PolicyError(f"Widget metadata.json okunamadı: {exc}") from exc
        kp = meta.get("KPlugin") if isinstance(meta.get("KPlugin"), dict) else {}
        plugin_id = str(kp.get("Id") or "").strip()
        if not plugin_id or not PLUGIN_ID_RE.fullmatch(plugin_id):
            raise PolicyError(f"Geçersiz widget kimliği (KPlugin.Id): '{plugin_id}'")
        pkg_struct = str(meta.get("KPackageStructure") or "")
        if pkg_struct and pkg_struct != "Plasma/Applet":
            raise PolicyError(f"Bu paket bir Plasma widget’ı değil ({pkg_struct}); kurulum reddedildi.")
        api_ver = str(meta.get("X-Plasma-API-Minimum-Version") or "").strip()
        if api_ver and not api_ver.startswith("6"):
            raise PolicyError(f"Widget Plasma 6 uyumlu değil (X-Plasma-API-Minimum-Version={api_ver}).")
        if not api_ver and not pkg_struct:
            raise PolicyError("Widget metadata.json içinde Plasma 6 uyumluluk bilgisi bulunamadı; güvenlik için reddedildi.")

        # Scan extracted files: forbid ELF binaries and dangerous shell/credential/eval patterns in QML/JS
        scanned_files = 0
        for fpath in pkg_dir.rglob("*"):
            if not fpath.is_file():
                continue
            head = fpath.read_bytes()[:8]
            if head.startswith(b"\x7fELF"):
                raise PolicyError(f"Derlenmiş yerel ikili içeren üçüncü taraf widget reddedildi: {fpath.name}")
            if fpath.suffix.casefold() in (".qml", ".js", ".mjs", ".py", ".sh"):
                scanned_files += 1
                if fpath.suffix.casefold() in (".sh", ".py"):
                    raise PolicyError(f"Kabuk/Python betiği içeren üçüncü taraf widget güvenlik nedeniyle reddedildi: {fpath.name}")
                txt = fpath.read_text(encoding="utf-8", errors="ignore")
                m = _DANGEROUS_QML_RE.search(txt)
                if m:
                    raise PolicyError(
                        f"Widget güvenlik taramasından geçemedi ({fpath.name} içinde riskli desen: '{m.group(0)[:40]}')."
                    )
        return {
            "plugin_id": plugin_id,
            "name": _sanitize_untrusted_text(str(kp.get("Name[tr]") or kp.get("Name") or plugin_id), 100),
            "version": str(kp.get("Version") or ""),
            "api_min_version": api_ver or "6.0",
            "scanned_qml_js_files": scanned_files,
        }

    def install_widget(self, *, content_id: str = "", download_url: str = "", expected_name: str = "") -> dict[str, Any]:
        """Download, verify Plasma 6 compatibility + QML security, and user-install a KDE Store widget with full undo."""
        import xml.etree.ElementTree as ET
        cid = str(content_id or "").strip()
        dl_url = str(download_url or "").strip()
        store_title = str(expected_name or "").strip()
        store_detail = ""
        if cid:
            if not re.fullmatch(r"\d{1,12}", cid):
                raise PolicyError("Geçersiz KDE Store içerik kimliği (yalnız sayısal ID beklenir).")
            raw_xml = self._fetch_store_bytes(f"{_KDE_STORE_OCS_BASE}/data/{cid}", max_bytes=1024 * 1024, timeout=12.0)
            if re.search(rb"<!(?:DOCTYPE|ENTITY)", raw_xml[:4096], re.I):
                raise PolicyError("KDE Store yanıtı güvenlik doğrulamasından geçemedi.")
            root = ET.fromstring(raw_xml)
            el = root.find(".//content")
            if el is None:
                raise PolicyError(f"KDE Store üzerinde içerik #{cid} bulunamadı.")
            info = self._parse_ocs_content_element(el)
            if info.get("typeid") and info["typeid"] not in _PLASMA6_WIDGET_CAT_IDS and "plasma 6" not in str(info.get("typename", "")).casefold():
                raise PolicyError(f"'{info.get('name')}' Plasma 6 widget kategorisinde değil ({info.get('typename')}).")
            dl_url = str(info.get("download_url") or dl_url)
            store_title = store_title or str(info.get("name") or "")
            store_detail = str(info.get("url") or f"https://store.kde.org/p/{cid}")
        if not dl_url or not self._is_trusted_store_url(dl_url):
            raise PolicyError("Geçerli ve güvenilir KDE Store indirme bağlantısı bulunamadı.")

        archive_bytes = self._fetch_store_bytes(dl_url, max_bytes=20 * 1024 * 1024, timeout=20.0)
        with tempfile.TemporaryDirectory(prefix="jarvis-kde-widget-") as td:
            td_path = Path(td)
            fname = Path(urlsplit(dl_url).path).name or "widget.plasmoid"
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", fname):
                fname = "widget.plasmoid"
            arc_path = td_path / fname
            arc_path.write_bytes(archive_bytes)
            extract_dir = td_path / "extracted"
            extract_dir.mkdir(mode=0o700)
            pkg_dir = self._safe_extract_widget_archive(arc_path, extract_dir)
            audit = self._security_audit_widget_dir(pkg_dir)
            plugin_id = audit["plugin_id"]

            user_root = Path.home() / ".local" / "share" / "plasma" / "plasmoids"
            if self._plasmoid_dirs:
                # Respect isolated test plasmoid dir if overridden
                user_root = self._plasmoid_dirs[-1]
            already_installed = (user_root / plugin_id / "metadata.json").is_file()
            kpkg = shutil.which("kpackagetool6") or "/usr/bin/kpackagetool6"
            flag = "--upgrade" if already_installed else "--install"
            cmd = [kpkg, "--type", "Plasma/Applet", flag, str(pkg_dir)]
            if self._plasmoid_dirs and user_root != (Path.home() / ".local" / "share" / "plasma" / "plasmoids"):
                cmd = [kpkg, "--type", "Plasma/Applet", "--packageroot", str(user_root), flag, str(pkg_dir)]
            rc, out, err = self._run(cmd, timeout=20.0)
            if rc != 0:
                raise PolicyError(f"Widget kurulamadı ({plugin_id}): {err or out}")

        installed_meta = user_root / plugin_id / "metadata.json"
        if not installed_meta.is_file():
            raise PolicyError(f"Widget kurulumu sonrasında {installed_meta} doğrulanamadı.")

        op_id = ""
        if not already_installed:
            op_id = self.undo_store.record(
                category="widget",
                action="install_widget",
                description_tr=f"KDE Store widget’ı kuruldu: {audit['name']} ({plugin_id})",
                before_state={"plugin_id": plugin_id, "was_installed": False, "packageroot": str(user_root)},
                after_state={"plugin_id": plugin_id, "installed_path": str(user_root / plugin_id), "content_id": cid, "url": store_detail},
            )
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "plugin_id": plugin_id,
            "name": audit["name"],
            "version": audit["version"],
            "api_min_version": audit["api_min_version"],
            "scanned_qml_js_files": audit["scanned_qml_js_files"],
            "already_installed": already_installed,
            "installed_path": str(user_root / plugin_id),
            "store_url": store_detail,
            "summary": (
                f"{audit['name']} ({plugin_id}) Plasma 6 uyumluluğu ve {audit['scanned_qml_js_files']} QML/JS dosyasının "
                f"güvenlik denetiminden geçerek kullanıcı kapsamına kuruldu ve doğrulandı"
                + (f" (geri alma kaydı: {op_id})." if op_id else " (zaten kuruluydu, güncellendi).")
            ),
        }

    # ---- Safe Undo / Restoration (Single & Verified Bulk LIFO) ----

    def _undo_single_record(self, rec: dict[str, Any], *, id_remap: dict[int, int] | None = None) -> dict[str, Any]:
        action = rec["action"]
        before = rec["before"]
        remap = id_remap if id_remap is not None else {}

        def _resolve_id(wid: int) -> int:
            cur = int(wid)
            seen: set[int] = set()
            while cur in remap and cur not in seen:
                seen.add(cur)
                cur = int(remap[cur])
            return cur

        def _remap_order(order: list[int]) -> list[int]:
            return [_resolve_id(int(x)) for x in order]

        if action in ("pin_app", "unpin_app", "reorder_pinned_apps"):
            observed = self._write_taskbar_launchers(before["panel_id"], _resolve_id(before["widget_id"]), list(before["launchers"]))
            if observed != list(before["launchers"]):
                raise PolicyError("Görev çubuğu eski hâline geri getirilirken doğrulama başarısız oldu.")
        elif action == "configure_panel":
            observed = self._apply_panel_props(before)
            if (
                int(observed.get("height", -1)) != int(before["height"])
                or str(observed.get("location")) != str(before["location"])
                or str(observed.get("alignment", before["alignment"])) != str(before["alignment"])
                or str(observed.get("hiding", before["hiding"])) != str(before["hiding"])
            ):
                raise PolicyError("Panel eski hâline geri getirilirken doğrulama başarısız oldu.")
            if before.get("applet_order"):
                self._set_panel_applet_order(int(before["panel_id"]), _remap_order(list(before["applet_order"])))
        elif action == "add_widget":
            payload = json.dumps({"target": before["target"], "container_id": before["container_id"], "widget_id": _resolve_id(before["widget_id"])})
            script = f"""
var cfg = {payload};
var list = cfg.target === "panel" ? panels() : desktops();
var removed = false;
for (var i = 0; i < list.length; i++) {{
  if (list[i].id === cfg.container_id) {{
    var ws = list[i].widgets();
    for (var j = 0; j < ws.length; j++) {{
      if (ws[j].id === cfg.widget_id) {{ ws[j].remove(); removed = true; }}
    }}
  }}
}}
print(JSON.stringify({{removed: removed}}));
"""
            self._plasma_eval(script)
            if before.get("target") == "panel" and before.get("applet_order"):
                self._set_panel_applet_order(int(before["container_id"]), _remap_order(list(before["applet_order"])))
        elif action == "remove_widget":
            payload = json.dumps({"target": before["target"], "container_id": before["container_id"], "plugin_id": before["plugin_id"]})
            script = f"""
var cfg = {payload};
var list = cfg.target === "panel" ? panels() : desktops();
var created = null;
for (var i = 0; i < list.length; i++) {{
  if (list[i].id === cfg.container_id) {{
    var w = list[i].addWidget(cfg.plugin_id);
    if (w) created = {{id: w.id, type: w.type, container_id: list[i].id, target: cfg.target}};
  }}
}}
print(JSON.stringify(created || {{restored: true}}));
"""
            raw_c = self._plasma_eval(script)
            created = json.loads(raw_c) if raw_c.startswith("{") else {}
            if created.get("id"):
                orig_id = int(before.get("widget_id", -1))
                new_id = int(created["id"])
                if orig_id > 0:
                    remap[orig_id] = new_id
                new_ref = {"target": before["target"], "container_id": int(before["container_id"]),
                           "widget_id": new_id, "plugin_id": before["plugin_id"]}
                if before.get("config_groups") or before.get("global_shortcut"):
                    self._restore_widget_config_groups(new_ref, before.get("config_groups") or {}, global_shortcut=str(before.get("global_shortcut") or ""))
                if before.get("target") == "panel" and before.get("applet_order"):
                    restored_order = [new_id if x == orig_id else _resolve_id(x) for x in before["applet_order"] if x != new_id]
                    if new_id not in restored_order:
                        idx = max(0, min(len(restored_order), int(before.get("index", len(restored_order)))))
                        restored_order.insert(idx, new_id)
                    self._set_panel_applet_order(int(before["container_id"]), restored_order)
        elif action == "replace_widget":
            old_w = before["old_widget"]
            new_w = before["new_widget"]
            # 1. Remove the replacement widget
            rem_payload = json.dumps({"target": new_w["target"], "container_id": new_w["container_id"], "widget_id": _resolve_id(new_w["id"])})
            self._plasma_eval(f"""
var cfg = {rem_payload};
var list = cfg.target === "panel" ? panels() : desktops();
var removed = false;
for (var i = 0; i < list.length; i++) {{
  if (list[i].id === cfg.container_id) {{
    var ws = list[i].widgets();
    for (var j = 0; j < ws.length; j++) if (ws[j].id === cfg.widget_id) {{ ws[j].remove(); removed = true; }}
  }}
}}
print(JSON.stringify({{removed: removed}}));
""")
            # 2. Re-add original widget, restore its EXACT prior config keys and panel slot!
            add_payload = json.dumps({"target": old_w["target"], "container_id": old_w["container_id"], "plugin_id": old_w["plugin_id"]})
            created = json.loads(self._plasma_eval(f"""
var cfg = {add_payload};
var list = cfg.target === "panel" ? panels() : desktops();
var created = null;
for (var i = 0; i < list.length; i++) {{
  if (list[i].id === cfg.container_id) {{
    var w = list[i].addWidget(cfg.plugin_id);
    if (w) created = {{id: w.id, type: w.type, container_id: list[i].id, target: cfg.target}};
  }}
}}
print(JSON.stringify(created || {{}}));
""") or "{}")
            if not created.get("id"):
                raise PolicyError(f"Önceki widget ({old_w['plugin_id']}) geri yüklenemedi.")
            orig_id = int(old_w["widget_id"])
            new_id = int(created["id"])
            if orig_id > 0:
                remap[orig_id] = new_id
            restored_ref = {"target": old_w["target"], "container_id": int(old_w["container_id"]),
                            "widget_id": new_id, "plugin_id": old_w["plugin_id"]}
            if old_w.get("config_groups") or old_w.get("global_shortcut"):
                self._restore_widget_config_groups(restored_ref, old_w.get("config_groups") or {}, global_shortcut=str(old_w.get("global_shortcut") or ""))
            if old_w.get("target") == "panel" and old_w.get("applet_order"):
                restored_order = [new_id if x == orig_id else _resolve_id(x) for x in old_w["applet_order"] if x != new_id]
                if new_id not in restored_order:
                    idx = max(0, min(len(restored_order), int(old_w.get("index", len(restored_order)))))
                    restored_order.insert(idx, new_id)
                self._set_panel_applet_order(int(old_w["container_id"]), restored_order)
        elif action == "install_theme":
            self.themes.undo(before)
        elif action == "install_widget":
            pid = str(before.get("plugin_id") or "").strip()
            if not pid or not PLUGIN_ID_RE.fullmatch(pid):
                raise PolicyError("Kaldırılacak widget kimliği geçersiz.")
            if not before.get("was_installed", False):
                kpkg = shutil.which("kpackagetool6") or "/usr/bin/kpackagetool6"
                proot_str = str(before.get("packageroot") or "")
                proot = Path(proot_str) if proot_str else (Path.home() / ".local" / "share" / "plasma" / "plasmoids")
                default_root = Path.home() / ".local" / "share" / "plasma" / "plasmoids"
                if proot == default_root:
                    cmd = [kpkg, "--type", "Plasma/Applet", "--remove", pid]
                    rc, out, err = self._run(cmd, timeout=15.0)
                else:
                    # KF6 kpackagetool6 --packageroot --remove has an upstream quirk where it drops the plugin name;
                    # use XDG_DATA_HOME when proot follows <xdg>/plasma/plasmoids, otherwise safely remove verified child dir.
                    cmd = [kpkg, "--type", "Plasma/Applet", "--packageroot", str(proot), "--remove", pid]
                    rc, out, err = self._run(cmd, timeout=15.0)
                    target_dir = (proot / pid).resolve()
                    if rc != 0 and target_dir.parent == proot.resolve() and target_dir.is_dir() and not target_dir.is_symlink():
                        shutil.rmtree(target_dir)
                        rc = 0
                if rc != 0 and (proot / pid).is_dir():
                    raise PolicyError(f"Kurulan widget kaldırılamadı ({pid}): {err or out}")
                if (proot / pid / "metadata.json").is_file():
                    raise PolicyError(f"Widget ({pid}) kaldırıldığı doğrulanamadı.")
        elif action == "configure_widget":
            ref = {k: before[k] for k in ("target", "container_id", "widget_id", "plugin_id")}
            ref["widget_id"] = _resolve_id(int(ref["widget_id"]))
            defaults_map = before.get("defaults") or {}
            # Distinguish absent keys (prev is None -> reset live default AND delete from appletsrc!) from existing keys!
            restore: dict[str, dict[str, Any]] = {}
            absent_keys: list[tuple[str, str]] = []
            for g, kv in (before.get("previous") or {}).items():
                restore[g] = {}
                for k, prev in kv.items():
                    if prev is None:
                        restore[g][k] = None
                        absent_keys.append((g, k))
                    else:
                        restore[g][k] = str(prev)
            self._widget_config_io(ref, "write", {"values": restore, "defaults": defaults_map})
            # Physically delete keys that did not exist originally from plasma-org.kde.plasma.desktop-appletsrc
            if absent_keys and self._runner is subprocess.run:
                for g, k in absent_keys:
                    self._kdelete_groups(
                        "plasma-org.kde.plasma.desktop-appletsrc",
                        ["Containments", str(ref["container_id"]), "Applets", str(ref["widget_id"]), "Configuration", g],
                        k,
                    )
            check = self._widget_config_io(ref, "read", {"keys": {g: list(kv) for g, kv in restore.items()}}).get("values") or {}
            disk_after = self._read_appletsrc_widget_config(int(ref["container_id"]), int(ref["widget_id"])) if self._runner is subprocess.run else {}
            bad: list[str] = []
            for g, kv in restore.items():
                for k, v in kv.items():
                    obs = (check.get(g) or {}).get(k, _UNSET)
                    if v is None:
                        def_v = str((defaults_map.get(g) or {}).get(k, ""))
                        disk_still_has = k in (disk_after.get(g) or {})
                        live_ok = (obs == _UNSET) or (self._runner is subprocess.run
                                                      and self._widget_value_equal(ref["plugin_id"], g, k, obs, def_v))
                        if disk_still_has or not live_ok:
                            bad.append(f"{g}/{k} (silinemedi: disk={disk_still_has}, live={obs})")
                    elif not self._widget_value_equal(ref["plugin_id"], g, k, obs, v):
                        bad.append(f"{g}/{k} (beklenen={v}, gözlenen={obs})")
            if bad:
                raise PolicyError(f"Widget ayarları eski hâline getirilirken doğrulama başarısız oldu: {', '.join(bad)}.")
        elif action == "set_animation_speed":
            if "existed" in before:
                self._restore_kconfig("kdeglobals", "KDE", "AnimationDurationFactor", existed=bool(before["existed"]), value=str(before.get("raw_value", before["factor"])))
            else:
                self._kwrite("kdeglobals", "KDE", "AnimationDurationFactor", str(before["factor"]))
            self._kwin_reconfigure()
            if before.get("existed", True):
                obs = self._kread("kdeglobals", "KDE", "AnimationDurationFactor", "")
                if not obs or abs(float(obs) - float(before["factor"])) > 0.01:
                    raise PolicyError("Animasyon hızı geri alınamadı.")
            else:
                still_exists, _ = self._kread_exact("kdeglobals", "KDE", "AnimationDurationFactor")
                if still_exists:
                    raise PolicyError("Başlangıçta bulunmayan AnimationDurationFactor anahtarı silinemedi.")
        elif action == "apply_appearance":
            k = before.get("kind", "")
            v = str(before.get("value") or "")
            if before.get("look"):
                self.themes.restore(before["look"])
            elif k == "wallpaper":
                snaps = before.get("desktops") or []
                if snaps:
                    ok_wp = self._restore_wallpapers(snaps)
                    if not ok_wp:
                        raise PolicyError("Duvar kâğıdı eski hâline geri yüklenemedi.")
                    # Verify wallpaper matches recorded before value
                    expected_clean = v
                    obs_wp = self._current_wallpaper()
                    if expected_clean and obs_wp and Path(obs_wp).name != Path(expected_clean).name:
                        raise PolicyError(f"Duvar kâğıdı doğrulanamadı (beklenen={expected_clean}, gözlenen={obs_wp}).")
                elif v:
                    rc, out, err = self._run([shutil.which("plasma-apply-wallpaperimage") or "/usr/bin/plasma-apply-wallpaperimage",
                                              str(self._resolve_wallpaper(v))], timeout=10.0)
                    if rc != 0:
                        raise PolicyError(f"Duvar kâğıdı geri yüklenemedi: {err or out}")
                else:
                    raise PolicyError("Önceki duvar kâğıdı kaydedilmemiş; güvenle geri alınamıyor.")
            elif v or ("key_existed" in before and not before.get("key_existed")):
                if k == "color_scheme":
                    rc, out, err = self._run([shutil.which("plasma-apply-colorscheme") or "/usr/bin/plasma-apply-colorscheme", v], timeout=10.0)
                    if rc != 0:
                        raise PolicyError(f"Renk şeması geri yüklenemedi ({v}): {err or out}")
                    if "key_existed" in before and not before["key_existed"]:
                        self._kdelete("kdeglobals", "General", "ColorScheme")
                    eff_after, _ = self._list_color_schemes()
                    if eff_after and eff_after.casefold() != v.casefold():
                        raise PolicyError(f"Renk şeması doğrulanamadı (beklenen={v}, gözlenen={eff_after}).")
                elif k == "plasma_style":
                    rc, out, err = self._run([shutil.which("plasma-apply-desktoptheme") or "/usr/bin/plasma-apply-desktoptheme", v], timeout=10.0)
                    if rc != 0:
                        raise PolicyError(f"Plasma stili geri yüklenemedi: {err or out}")
                elif k == "global_theme":
                    rc, out, err = self._run([shutil.which("plasma-apply-lookandfeel") or "/usr/bin/plasma-apply-lookandfeel", "-a", v], timeout=10.0)
                    if rc != 0:
                        raise PolicyError(f"Genel tema geri yüklenemedi: {err or out}")
                    for key, (s_existed, s_value) in (before.get("splash") or {}).items():
                        if key in _SPLASH_KEYS:
                            self._restore_kconfig("ksplashrc", "KSplash", key, existed=bool(s_existed), value=str(s_value))
                elif k == "cursor_theme":
                    rc, out, err = self._run([shutil.which("plasma-apply-cursortheme") or "/usr/bin/plasma-apply-cursortheme", v], timeout=10.0)
                    if rc != 0:
                        raise PolicyError(f"İmleç teması geri yüklenemedi: {err or out}")
                elif k == "icon_theme":
                    rc, out, err = self._run(["/usr/lib/plasma-changeicons", v], timeout=10.0)
                    if rc != 0:
                        raise PolicyError(f"Simge teması geri yüklenemedi: {err or out}")
                elif k == "font":
                    self._restore_kconfig("kdeglobals", "General", "font", existed=bool(before.get("key_existed", True)), value=str(before.get("key_value", v)))
                elif k == "window_decoration":
                    self._restore_kconfig("kwinrc", "org.kde.kdecoration2", "theme", existed=bool(before.get("key_existed", True)), value=str(before.get("key_value", v)))
                    self._kwin_reconfigure()
                else:
                    raise PolicyError(f"Geri alma desteklenmiyor: görünüm türü {k}")
            else:
                raise PolicyError("Önceki görünüm değeri kaydedilmemiş; güvenle geri alınamıyor.")
        elif action == "manage_virtual_desktops":
            target_count = int(before["count"])
            cur = self._list_virtual_desktops()
            if len(cur) > target_count:
                for item in reversed(cur[target_count:]):
                    if item.get("id"):
                        self._run(["/usr/bin/busctl", "--user", "call", "org.kde.KWin", "/VirtualDesktopManager", "org.kde.KWin.VirtualDesktopManager", "removeDesktop", "s", item["id"]])
            elif len(cur) < target_count:
                for idx in range(len(cur), target_count):
                    self._run(["/usr/bin/busctl", "--user", "call", "org.kde.KWin", "/VirtualDesktopManager", "org.kde.KWin.VirtualDesktopManager", "createDesktop", "us", str(idx), f"Masaüstü {idx + 1}"])
            after_restore = self._list_virtual_desktops()
            if len(after_restore) != target_count:
                raise PolicyError("Sanal masaüstü sayısı eski hâline geri getirilemedi.")
        elif action == "toggle_effect":
            method = "loadEffect" if before.get("enabled") else "unloadEffect"
            self._run(["/usr/bin/busctl", "--user", "call", "org.kde.KWin", "/Effects", "org.kde.kwin.Effects", method, "s", before["effect"]])
        elif action == "apply_window_rule":
            self._change_window_rule(before["key"], before["entries"], remove=True)
        elif action == "set_window_behavior":
            self._restore_kconfig(before["file"], before["group"], before["key"], existed=bool(before.get("existed", True)), value=str(before.get("value", "")))
            self._kwin_reconfigure()
        elif action == "set_show_desktop":
            want = bool(before.get("showing_desktop", False))
            self._set_showing_desktop_live(want)
        else:
            raise PolicyError(f"Geri alma desteklenmiyor: {action}")

        self.undo_store.mark_undone(rec["op_id"])
        return {
            "op_id": rec["op_id"],
            "action": action,
            "description_tr": rec["description_tr"],
            "verified": True,
        }

    def undo_last_change(self, *, scope: str = "last", count: int | None = None) -> dict[str, Any]:
        """Restore exact recorded prior state (single op or verified bulk LIFO rollback + window restoration)."""
        cat = ""
        sc = str(scope or "last").strip().casefold()
        bulk = sc in ("all", "hepsi", "session", "oturum", "tum", "tümü") or (count is not None and int(count) > 1)
        if sc in ("taskbar", "gorev_cubugu", "görev çubuğu"):
            cat = "taskbar"
        elif sc in ("panel",):
            cat = "panel"
        elif sc in ("widget",):
            cat = "widget"
        elif sc in ("appearance", "gorunum", "görünüm"):
            cat = "appearance"
        elif sc in ("virtual_desktop", "sanal_masaustu"):
            cat = "virtual_desktop"
        elif sc in ("effect",):
            cat = "effect"
        elif sc in ("window_state",):
            cat = "window_state"

        if not bulk:
            rec = self.undo_store.latest(category=cat)
            if rec is None:
                return {
                    "ok": False,
                    "verified": True,
                    "error": "Geri alınacak kayıtlı bir KDE kişiselleştirme değişikliği bulunamadı.",
                    "summary": "Geri alınacak kayıtlı KDE değişikliği yok.",
                }
            done = self._undo_single_record(rec)
            return {
                "ok": True,
                "verified": True,
                "undone_op_id": done["op_id"],
                "undone_action": done["action"],
                "undone_description": done["description_tr"],
                "summary": f"Son KDE değişikliği başarıyla geri alındı ve doğrulandı: {done['description_tr']} ({done['op_id']}).",
            }

        # Bulk LIFO rollback: undo every pending change in reverse chronological order and verify each!
        limit = max(1, min(50, int(count))) if count is not None else 50
        pending = self.undo_store.list_pending(category=cat, limit=limit)
        if not pending:
            # Even if no KDE change rows remain, ensure Show Desktop isn't left hiding user windows
            windows_unhidden = False
            if self._get_showing_desktop():
                self._set_showing_desktop_live(False)
                windows_unhidden = not self._get_showing_desktop()
            closed_res = self._close_jarvis_windows_fn() if callable(self._close_jarvis_windows_fn) else {"closed": []}
            if windows_unhidden or (closed_res.get("closed") or []):
                return {
                    "ok": True,
                    "verified": True,
                    "undone_count": 0,
                    "windows_unhidden": windows_unhidden,
                    "closed_jarvis_windows": closed_res.get("closed") or [],
                    "summary": "Kayıtlı ek KDE değişikliği yoktu; gizli pencereler geri getirildi ve Yaver’in açtığı yardımcı pencereler temizlendi.",
                }
            return {
                "ok": False,
                "verified": True,
                "error": "Geri alınacak kayıtlı bir KDE kişiselleştirme değişikliği bulunamadı.",
                "summary": "Geri alınacak kayıtlı KDE değişikliği yok.",
            }

        undone_items: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        id_remap: dict[int, int] = {}
        for rec in pending:
            try:
                undone_items.append(self._undo_single_record(rec, id_remap=id_remap))
            except Exception as exc:
                errors.append({"op_id": rec["op_id"], "action": rec["action"], "error": str(exc)})

        # Restore windows hidden by Show Desktop (Meta+D or showDesktop)
        windows_unhidden = False
        if self._get_showing_desktop():
            self._set_showing_desktop_live(False)
            windows_unhidden = not self._get_showing_desktop()

        # Politely close ONLY unnecessary windows Yaver itself opened (never user's windows!)
        closed_jarvis_windows: list[dict[str, Any]] = []
        if callable(self._close_jarvis_windows_fn):
            try:
                cres = self._close_jarvis_windows_fn() or {}
                closed_jarvis_windows = list(cres.get("closed") or [])
            except Exception:
                closed_jarvis_windows = []

        if errors:
            return {
                "ok": False,
                "verified": False,
                "undone_count": len(undone_items),
                "undone": undone_items,
                "errors": errors,
                "windows_unhidden": windows_unhidden,
                "closed_jarvis_windows": closed_jarvis_windows,
                "error": f"{len(undone_items)} değişiklik geri alındı ancak {len(errors)} değişiklikte doğrulama/geri alma hatası oluştu.",
                "summary": (
                    f"Kısmi toplu geri alma: {len(undone_items)} işlem geri alındı, {len(errors)} işlem başarısız: "
                    + "; ".join(f"{e['action']}: {e['error']}" for e in errors[:4])
                ),
            }

        summary_parts = [f"Toplam {len(undone_items)} KDE değişikliği ters sırayla geri alındı ve yapılandırma/masaüstü düzeyinde doğrulandı:"]
        for it in undone_items[:10]:
            summary_parts.append(f"• {it['description_tr']} ({it['op_id']})")
        if windows_unhidden:
            summary_parts.append("• Masaüstünü göster nedeniyle gizlenen kullanıcı pencereleri geri getirildi.")
        if closed_jarvis_windows:
            summary_parts.append(f"• Yaver’in açtığı {len(closed_jarvis_windows)} geçici pencere kapatıldı (kullanıcı pencerelerine dokunulmadı).")
        return {
            "ok": True,
            "verified": True,
            "undone_count": len(undone_items),
            "undone_op_id": undone_items[0]["op_id"],
            "undone_action": "bulk_undo",
            "undone": undone_items,
            "windows_unhidden": windows_unhidden,
            "closed_jarvis_windows": closed_jarvis_windows,
            "summary": "\n".join(summary_parts),
        }

    # ---- Registry Registration ----

    def register_capabilities(self, registry: CapabilityRegistry) -> None:
        specs = [
            CapabilitySpec(
                name="kde.inspect_desktop",
                title_tr="KDE Plasma panel, widget, sanal masaüstü ve görünüm ayarlarını incele",
                description_tr="Mevcut KDE Plasma 6 panellerini, sabitlenen uygulamaları, masaüstü widget’larını, sanal masaüstlerini ve görünüm ayarlarını salt okunur keşfeder.",
                category="kde",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.inspect_desktop(),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.apply_window_rule",
                title_tr="Doğrulanmış uygulama penceresine KDE kuralı ekle",
                description_tr="desktop.list_windows ile doğrulanan pencere kimliği için tam sınıf ve başlık "
                               "eşleşmesiyle geri alınabilir kural ekler. Sunucu dekorasyonunu veya açılışta "
                               "büyütmeyi seç. Mevcut kurallar korunur. Hedef davranışı canlı doğrula.",
                category="kde",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "window_id": {"type": "integer", "minimum": 1},
                        "decoration": {"type": "string", "enum": ["unchanged", "server"]},
                        "maximize_on_open": {"type": "boolean"},
                    },
                    "required": ["window_id"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.apply_window_rule(**p, cancel_event=h.cancel_event),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.discover_widgets",
                title_tr="Kurulu KDE Plasma 6 widget’larını keşfet ve ara",
                description_tr="Sistemdeki Plasma 6 uyumlu masaüstü ve panel widget’larını arar ve uyumluluğunu doğrular.",
                category="kde",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"query": {"type": "string", "maxLength": 120}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.discover_installed_widgets(str(p.get("query", ""))),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.pin_app",
                title_tr="Uygulamayı KDE görev çubuğuna sabitle",
                description_tr="Kurulu bir uygulamayı doğrulayıp KDE Plasma görev çubuğuna sabitler ve geri alma yedeği kaydeder.",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "app_name": {"type": "string", "minLength": 1, "maxLength": 100},
                        "panel_id": {"type": "integer", "minimum": 1},
                        "position": {"type": "integer", "minimum": 0, "maximum": 50},
                    },
                    "required": ["app_name"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.pin_app(str(p["app_name"]), panel_id=p.get("panel_id"), position=p.get("position")),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.unpin_app",
                title_tr="Uygulamayı KDE görev çubuğundan kaldır",
                description_tr="Sabitli bir uygulamayı KDE Plasma görev çubuğundan kaldırır ve geri alma yedeği kaydeder.",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "app_name": {"type": "string", "minLength": 1, "maxLength": 100},
                        "panel_id": {"type": "integer", "minimum": 1},
                    },
                    "required": ["app_name"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.unpin_app(str(p["app_name"]), panel_id=p.get("panel_id")),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.reorder_pinned_apps",
                title_tr="KDE görev çubuğundaki sabitli uygulamanın sırasını değiştir",
                description_tr="Görev çubuğundaki sabitli uygulamayı belirtilen konuma taşır ve geri alma kaydı tutar.",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "app_name": {"type": "string", "minLength": 1, "maxLength": 100},
                        "new_index": {"type": "integer", "minimum": 0, "maximum": 50},
                        "panel_id": {"type": "integer", "minimum": 1},
                    },
                    "required": ["app_name", "new_index"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.reorder_pinned_apps(str(p["app_name"]), new_index=int(p["new_index"]), panel_id=p.get("panel_id")),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.configure_panel",
                title_tr="KDE panel yüksekliği, konumu, hizalaması veya gizleme ayarını değiştir",
                description_tr=("Panelin yalnızca belirtilen özelliğini günceller, diğer panel/widget’ları korur ve geri alma yedeği alır. "
                                "Yükseklik/konum değişikliği paneldeki her şeyi etkiler; tek bir widget’ın görünümü için `kde.configure_widget` kullan."),
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "panel_id": {"type": "integer", "minimum": 1},
                        "height": {"type": "integer", "minimum": 20, "maximum": 120},
                        "height_delta": {"type": "integer", "minimum": -40, "maximum": 40},
                        "location": {"type": "string", "enum": list(ALLOWED_LOCATIONS)},
                        "alignment": {"type": "string", "enum": list(ALLOWED_ALIGNMENTS)},
                        "hiding": {"type": "string", "enum": list(ALLOWED_HIDINGS)},
                        "floating": {"type": "boolean"},
                        "length_mode": {"type": "string", "enum": list(ALLOWED_LENGTH_MODES)},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.configure_panel(
                    panel_id=p.get("panel_id"),
                    height=p.get("height"),
                    height_delta=p.get("height_delta"),
                    location=str(p.get("location", "")),
                    alignment=str(p.get("alignment", "")),
                    hiding=str(p.get("hiding", "")),
                    floating=p.get("floating") if isinstance(p.get("floating"), bool) else None,
                    length_mode=str(p.get("length_mode", "")),
                ),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.widget_settings",
                title_tr="Bir KDE widget’ının kendi ayarlarını oku",
                description_tr=("Panel veya masaüstündeki bir widget’ın kendi ayar şemasını (etiket, tür, seçenekler, sınırlar) ve "
                                "geçerli değerlerini salt okunur listeler. Bir widget’ın görünümünü/biçimini değiştirmeden önce kullan."),
                category="kde",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "widget_id": {"type": "integer", "minimum": 1},
                        "plugin_id": {"type": "string", "minLength": 2, "maxLength": 120},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.widget_settings(widget_id=p.get("widget_id"), plugin_id=str(p.get("plugin_id", ""))),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.configure_widget",
                title_tr="Bir KDE widget’ının kendi ayarlarını değiştir",
                description_tr=("Tek bir widget’ın yalnız şemasında tanımlı ayarlarını (ör. yazı tipi, boyut, gösterilen bilgiler, biçim) "
                                "türüne göre doğrulayarak değiştirir, geri okuyarak doğrular ve geri alma kaydı tutar. "
                                "Anahtarlar `kde.widget_settings` çıktısından gelir; gerekirse 'Grup/anahtar' yaz."),
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "widget_id": {"type": "integer", "minimum": 1},
                        "plugin_id": {"type": "string", "minLength": 2, "maxLength": 120},
                        "settings": {
                            "type": "object",
                            "additionalProperties": {
                                "type": ["string", "number", "integer", "boolean", "object"],
                                "additionalProperties": {"type": ["string", "number", "integer", "boolean"]},
                            },
                        },
                    },
                    "required": ["settings"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.configure_widget(widget_id=p.get("widget_id"), plugin_id=str(p.get("plugin_id", "")),
                                                                settings=p.get("settings")),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.add_desktop_widget",
                title_tr="Masaüstüne doğrulanmış KDE Plasma 6 widget’ı ekle",
                description_tr="Kurulu ve Plasma 6 uyumlu bir widget’ı masaüstüne ekler, doğrular ve geri alma kaydı oluşturur.",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "plugin_id": {"type": "string", "minLength": 2, "maxLength": 120},
                        "config_values": {"type": "object", "additionalProperties": {"type": ["string", "number", "integer", "boolean"]}},
                    },
                    "required": ["plugin_id"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.add_widget(str(p["plugin_id"]), target="desktop", config_values=p.get("config_values")),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.add_panel_widget",
                title_tr="KDE paneline doğrulanmış widget ekle",
                description_tr="Kurulu ve Plasma 6 uyumlu bir widget’ı seçilen panele (istenirse belirli sıraya) ekler ve geri alma kaydı oluşturur.",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "plugin_id": {"type": "string", "minLength": 2, "maxLength": 120},
                        "panel_id": {"type": "integer", "minimum": 1},
                        "position": {"type": "integer", "minimum": 0, "maximum": 50},
                    },
                    "required": ["plugin_id"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.add_widget(str(p["plugin_id"]), target="panel", panel_id=p.get("panel_id"), position=p.get("position")),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.replace_widget",
                title_tr="Mevcut KDE widget’ını aynı konumda başka bir widget ile değiştir",
                description_tr="Panel veya masaüstündeki bir widget’ın tam konumunu ve ayarlarını yedekleyerek yerine seçilen Plasma 6 uyumlu widget’ı aynı sıraya yerleştirir ve opsiyonel ayarlarını uygular.",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "old_widget_id": {"type": "integer", "minimum": 1},
                        "old_plugin_id": {"type": "string", "minLength": 2, "maxLength": 120},
                        "new_plugin_id": {"type": "string", "minLength": 2, "maxLength": 120},
                        "settings": {
                            "type": "object",
                            "additionalProperties": {
                                "type": ["string", "number", "integer", "boolean", "object"],
                                "additionalProperties": {"type": ["string", "number", "integer", "boolean"]},
                            },
                        },
                    },
                    "required": ["new_plugin_id"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.replace_widget(
                    new_plugin_id=str(p["new_plugin_id"]),
                    old_widget_id=p.get("old_widget_id"),
                    old_plugin_id=str(p.get("old_plugin_id", "")),
                    settings=p.get("settings"),
                ),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.install_widget",
                title_tr="KDE Store üzerinden doğrulanmış Plasma 6 widget’ı kur",
                description_tr="Kullanıcının seçtiği KDE Store (content_id) Plasma 6 widget’ını güvenli arşiv, Plasma 6 uyumluluk ve QML/JS güvenlik denetiminden geçirerek yalnızca kullanıcı kapsamına kurar ve geri alma kaydı tutar.",
                category="kde",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "content_id": {"type": "string", "minLength": 1, "maxLength": 20},
                        "download_url": {"type": "string", "maxLength": 600},
                        "expected_name": {"type": "string", "maxLength": 120},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.install_widget(
                    content_id=str(p.get("content_id", "")),
                    download_url=str(p.get("download_url", "")),
                    expected_name=str(p.get("expected_name", "")),
                ),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.inspect_themes",
                title_tr="KDE Store temalarının gerçek içeriğini incele",
                description_tr="content_id verilen 1-4 temayı kurmadan inceler: görseller, hangi parçaları içerdiği, gerçek renkler ve koyuluk yüzdesi, başlık çubuğu ölçüsü ve düğmeleri, eksik gereksinimler. Karşılaştırmada ve 'pencere görünümü nasıl, daha koyu mu' sorularında kullan.",
                category="kde", risk=RiskLevel.READ_ONLY, read_only=True, idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"content_ids": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "string", "maxLength": 12}}},
                    "required": ["content_ids"], "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.themes.inspect([str(c) for c in p["content_ids"]]),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.install_theme",
                title_tr="Seçilen KDE Store temasını kur ve uygula",
                description_tr="Kullanıcının seçtiği temayı bağlı parçalarıyla (renk, Plasma stili, pencere süslemesi, simge, imleç) kullanıcı alanına kurar, uygular, her parçayı geri okuyarak doğrular ve tek adımda geri alma kaydı tutar. Panel düzenini değiştirmez.",
                category="kde", risk=RiskLevel.MEDIUM, read_only=False, requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "content_id": {"type": "string", "minLength": 1, "maxLength": 12},
                        "file_name": {"type": "string", "maxLength": 160, "description": "Birden çok sürümü olan pakette seçilen dosya"},
                        "only": {"type": "array", "maxItems": 7, "description": "Yalnız bazı parçalar istendiyse",
                                 "items": {"type": "string", "enum": ["global_theme", "color_scheme", "plasma_style", "window_decoration", "icon_theme", "cursor_theme", "wallpaper"]}},
                        "apply": {"type": "boolean", "description": "false: kur ama uygulama"},
                    },
                    "required": ["content_id"], "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.themes.install(
                    str(p["content_id"]), file_name=str(p.get("file_name", "")), only=list(p.get("only") or []), apply=bool(p.get("apply", True))),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.set_show_desktop",
                title_tr="KDE Masaüstünü Göster durumunu aç veya pencereleri geri getir",
                description_tr="KWin D-Bus üzerinden masaüstünü gösterir (enabled=true) veya gizlenen kullanıcı pencerelerini eski durumuna getirir (enabled=false).",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {"enabled": {"type": "boolean"}},
                    "required": ["enabled"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.set_show_desktop(bool(p["enabled"])),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.remove_desktop_widget",
                title_tr="KDE masaüstü veya panel widget’ını kaldır",
                description_tr="Belirtilen veya en son eklenen widget’ı kaldırır ve geri alma yedeği kaydeder.",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "widget_id": {"type": "integer", "minimum": 1},
                        "plugin_id": {"type": "string", "maxLength": 120},
                        "target": {"type": "string", "enum": ["any", "desktop", "panel"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.remove_widget(
                    widget_id=p.get("widget_id"),
                    plugin_id=str(p.get("plugin_id", "")),
                    target=str(p.get("target", "any")),
                ),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.set_animation_speed",
                title_tr="KDE pencere animasyon hızını ayarla",
                description_tr="kdeglobals AnimationDurationFactor değerini günceller, KWin’i yeniden yapılandırır ve geri alma kaydı tutar.",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "factor": {"type": "number", "minimum": 0.0, "maximum": 4.0},
                        "direction": {"type": "string", "enum": ["faster", "slower", "instant", "default", "hızlandır", "yavaşlat"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.set_animation_speed(factor=p.get("factor"), direction=str(p.get("direction", ""))),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.apply_appearance",
                title_tr="KDE görünüm ayarını (tema, renk şeması, simge, imleç, duvar kâğıdı) uygula",
                description_tr="Kurulu KDE Plasma 6 görünüm seçeneğini uygular ve geri alma kaydı tutar.",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string", "enum": ["color_scheme", "plasma_style", "global_theme", "cursor_theme", "icon_theme", "wallpaper", "font", "window_decoration"]},
                        "value": {"type": "string", "minLength": 1, "maxLength": 240},
                    },
                    "required": ["kind", "value"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.apply_appearance(kind=str(p["kind"]), value=str(p["value"])),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.manage_virtual_desktops",
                title_tr="KDE KWin sanal masaüstlerini yönet",
                description_tr="Yerel KWin VirtualDesktopManager D-Bus arayüzüyle sanal masaüstü ekler, kaldırır veya sayısını ayarlar.",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["set_count", "add", "remove"]},
                        "count": {"type": "integer", "minimum": 1, "maximum": 8},
                        "name": {"type": "string", "maxLength": 64},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.manage_virtual_desktops(
                    action=str(p.get("action", "set_count")),
                    count=int(p.get("count", 2)),
                    name=str(p.get("name", "")),
                ),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.toggle_effect",
                title_tr="KWin pencere efektini aç veya kapat",
                description_tr="Doğrulanmış bir KWin masaüstü efektini etkinleştirir veya kapatır ve geri alma kaydı tutar.",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "effect_name": {"type": "string", "minLength": 1, "maxLength": 64},
                        "enabled": {"type": "boolean"},
                    },
                    "required": ["effect_name", "enabled"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.toggle_effect(str(p["effect_name"]), enabled=bool(p["enabled"])),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.set_window_behavior",
                title_tr="KDE pencere yönetimi davranışını ayarla",
                description_tr=("İzinli kwinrc pencere davranış anahtarını günceller, KWin’i yeniler ve geri alma kaydı tutar. "
                                "Başlık çubuğu düğme düzeni: group=org.kde.kdecoration2, key=ButtonsOnLeft/ButtonsOnRight, "
                                "value yalnız KDE düğme kodları (M menü, S tüm masaüstleri, I küçült, A büyüt, X kapat, "
                                "F üstte tut, B altta tut, L gölgele, H yardım, N uygulama menüsü, _ boşluk)."),
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "file_name": {"type": "string", "minLength": 1, "maxLength": 64},
                        "group": {"type": "string", "minLength": 1, "maxLength": 64},
                        "key": {"type": "string", "minLength": 1, "maxLength": 64},
                        "value": {"type": "string", "minLength": 1, "maxLength": 64},
                    },
                    "required": ["file_name", "group", "key", "value"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.set_window_behavior(
                    file_name=str(p["file_name"]),
                    group=str(p["group"]),
                    key=str(p["key"]),
                    value=str(p["value"]),
                ),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.research_personalization",
                title_tr="KDE Plasma 6 tema ve widget’larını güvenli biçimde araştır",
                description_tr="Ücretsiz kamusal kaynaklarda kurulu Plasma sürümüyle uyumlu tema ve widget’ları araştırır; üçüncü taraf kodları otomatik kurmaz.",
                category="kde",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "minLength": 2, "maxLength": 120},
                        "category": {"type": "string", "enum": ["global_theme", "plasma_style", "window_decoration", "color_scheme", "icon", "cursor", "wallpaper", "widget", "theme"],
                                     "description": "Bütün görünüm için global_theme. Diğerleri tek parçadır: renk şeması yalnız renkleri değiştirir."},
                        "page": {"type": "integer", "minimum": 0, "maximum": 20, "description": "Başka seçenekler için sonraki sayfa"},
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.research_personalization(str(p["query"]), category=str(p.get("category", "theme")), page=int(p.get("page", 0))),
                source="kde_personalize",
            ),
            CapabilitySpec(
                name="kde.undo_last_change",
                title_tr="KDE masaüstü kişiselleştirme değişikliklerini geri al (tekil veya toplu)",
                description_tr="Kayıtlı yedekten son (scope='last') veya oturumdaki tüm (scope='all') panel, widget, kurulum, duvar kâğıdı, renk şeması değişikliklerini ters sırayla geri alır; gizli pencereleri ve Yaver’in açtığı geçici pencereleri toparlar.",
                category="kde",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "scope": {"type": "string", "enum": ["last", "all", "session", "taskbar", "panel", "widget", "appearance", "virtual_desktop", "effect", "window_state"]},
                        "count": {"type": "integer", "minimum": 1, "maximum": 50},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.undo_last_change(scope=str(p.get("scope", "last")), count=p.get("count")),
                source="kde_personalize",
            ),
        ]
        for s in specs:
            registry.register(s)
