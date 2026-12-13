"""Environment and placement for desktop applications Yaver starts for the user.

A desktop app started by Yaver must behave exactly as if the user had started it from the Plasma launcher:

- It needs the desktop *session identity* (KDE_SESSION_VERSION, KDE_FULL_SESSION, DESKTOP_SESSION, XDG data/config
  dirs, locale). Chromium-based browsers choose their password/cookie key store from XDG_CURRENT_DESKTOP plus
  KDE_SESSION_VERSION; without the latter they assume KDE4, look for the old org.kde.kwalletd service, fall back to
  a built-in key and cannot decrypt the user's cookies and saved passwords, so every site appears logged out.
- It must not inherit Yaver's own process internals or secrets (API keys, tokens, PYTHONPATH, LD_PRELOAD,
  QT_QPA_PLATFORM, virtualenv). Only an allowlist of session variables is forwarded.
- It is placed in its own systemd user scope under app.slice, as Plasma does, so stopping or restarting Yaver can
  never take the user's browser or editor down with it and its memory is not counted as Yaver's.
"""
from __future__ import annotations

import os
import re
import subprocess
import uuid
from pathlib import Path

_SESSION_KEYS = (
    "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE",
    "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "ICEAUTHORITY", "SESSION_MANAGER",
    "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE", "XDG_SESSION_DESKTOP", "XDG_SESSION_CLASS", "XDG_SESSION_ID",
    "XDG_SESSION_PATH", "XDG_SEAT", "XDG_SEAT_PATH", "XDG_VTNR", "XDG_CURRENT_DESKTOP", "XDG_MENU_PREFIX",
    "XDG_CONFIG_DIRS", "XDG_DATA_DIRS",
    "DBUS_SESSION_BUS_ADDRESS",
    "KDE_SESSION_VERSION", "KDE_FULL_SESSION", "KDE_SESSION_UID", "KDE_APPLICATIONS_AS_SCOPE", "DESKTOP_SESSION",
    "QT_WAYLAND_RECONNECT", "QT_QPA_PLATFORMTHEME", "QT_AUTO_SCREEN_SCALE_FACTOR", "QT_SCALE_FACTOR",
    "GDK_SCALE", "GDK_DPI_SCALE", "GTK_THEME", "XCURSOR_THEME", "XCURSOR_SIZE",
    "XKB_DEFAULT_LAYOUT", "XKB_DEFAULT_MODEL", "XKB_DEFAULT_VARIANT", "XKB_DEFAULT_OPTIONS",
    "PAM_KWALLET5_LOGIN", "TZ",
)
# Where the user's profiles live. A Yaver process may run with redirected homes (tests, sandboxes, MCP clients);
# a browser started with them would open an empty profile. These come only from the session manager.
_SESSION_ONLY_KEYS = ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME")
_LOCALE_RE = re.compile(r"LC_[A-Z_]+")
_SAFE_PATH = "/usr/local/bin:/usr/bin:/bin"


def _allowed(key: str) -> bool:
    return key in _SESSION_KEYS or bool(_LOCALE_RE.fullmatch(key))


_SESSION_CACHE: tuple[float, dict[str, str]] | None = None
_SESSION_TTL_S = 120.0


def _systemd_user_environment() -> dict[str, str]:
    """The user session manager's environment: what Plasma itself starts applications with (cached briefly)."""
    global _SESSION_CACHE
    import time
    now = time.monotonic()
    if _SESSION_CACHE is not None and now - _SESSION_CACHE[0] < _SESSION_TTL_S:
        return dict(_SESSION_CACHE[1])
    exe = "/usr/bin/systemctl"
    env: dict[str, str] = {}
    if Path(exe).is_file():
        try:
            out = subprocess.run(
                [exe, "--user", "show-environment"], capture_output=True, text=True, timeout=1.5, check=False,
                env={"PATH": "/usr/bin:/bin", **{k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
                                                 if k in os.environ}})
            for line in str(getattr(out, "stdout", "") or "").splitlines():
                key, sep, value = line.partition("=")
                if sep and (_allowed(key) or key in _SESSION_ONLY_KEYS):  # never anything else (may hold API keys)
                    env[key] = value
        except Exception:  # the launch must still work with the process environment alone
            env = {}
    _SESSION_CACHE = (now, env)
    return dict(env)


# Toolkit switches that make an app publish its accessibility tree on the AT-SPI bus even when no screen reader
# is running (org.a11y.Status.IsEnabled is false on a default Plasma session). Qt reads the first, Chromium, CEF and
# Electron read the second. Both are process-scoped: nothing in the user's profile or settings changes.
ACCESSIBILITY_ENV = {"QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1", "ACCESSIBILITY_ENABLED": "1"}
RENDERER_ACCESSIBILITY_FLAG = "--force-renderer-accessibility"
_CHROMIUM_STEMS = ("brave", "chromium", "google-chrome", "chrome", "vivaldi", "microsoft-edge", "opera", "thorium")
_CHROMIUM_FLATPAK_IDS = ("com.brave.browser", "org.chromium.chromium", "com.google.chrome", "com.vivaldi.vivaldi",
                         "com.microsoft.edge", "com.opera.opera", "io.github.ungoogled_software.ungoogled_chromium")


def is_chromium_program(program: str) -> bool:
    name = Path(str(program or "")).name.casefold()
    return any(name == stem or name.startswith(stem + "-") or name.startswith(stem + "_") for stem in _CHROMIUM_STEMS)


def accessible_command(cmd: list[str]) -> list[str]:
    """Add the Chromium renderer accessibility switch to a browser launch (web page content in the AT-SPI tree).

    The switch only takes effect when this command starts the browser; a running instance ignores it. Non-Chromium
    commands are returned unchanged.
    """
    cmd = list(cmd)
    if not cmd or RENDERER_ACCESSIBILITY_FLAG in cmd:
        return cmd
    if Path(cmd[0]).name == "flatpak" and "run" in cmd:
        run_at = cmd.index("run")
        app_at = next((i for i in range(run_at + 1, len(cmd)) if not cmd[i].startswith("-")), -1)
        if app_at < 0 or cmd[app_at].casefold() not in _CHROMIUM_FLATPAK_IDS:
            return cmd
        return [*cmd[:app_at], "--env=ACCESSIBILITY_ENABLED=1", cmd[app_at], RENDERER_ACCESSIBILITY_FLAG,
                *cmd[app_at + 1:]]
    if not is_chromium_program(cmd[0]):
        return cmd
    return [cmd[0], RENDERER_ACCESSIBILITY_FLAG, *cmd[1:]]


def chromium_accessibility_state(pid: int | None, proc_root: str = "/proc") -> str:
    """'on' / 'off' for a running Chromium-family browser process, '' when it is not one or cannot be read.

    Only the process's own command line and the names of its environment variables are inspected.
    """
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return ""
    if pid <= 0:
        return ""
    try:
        argv = Path(proc_root, str(pid), "cmdline").read_bytes().split(b"\0")
        if not argv or not is_chromium_program(argv[0].decode("utf-8", "replace")):
            return ""
        if RENDERER_ACCESSIBILITY_FLAG.encode() not in argv:
            return "off"
        environ = Path(proc_root, str(pid), "environ").read_bytes().split(b"\0")
    except OSError:
        return ""
    return "on" if b"ACCESSIBILITY_ENABLED=1" in environ else "off"


BROWSER_ACCESSIBILITY_OFF_HINT = (
    "Bu tarayıcı süreci erişilebilirlik ağacı kapalı başlatılmış; sayfa denetimleri AT-SPI'de görünmez. "
    "Sayfayı denetimleriyle okumak için kullanıcı onayıyla tarayıcıyı kapatıp Yaver'den yeniden aç "
    "(açık sekmelerin dönmesi tarayıcının oturum geri yükleme ayarına bağlıdır); kullanıcı istemezse "
    "pencere görüntüsü ve klavye ile devam et."
)


def desktop_launch_env(extra: dict[str, str] | None = None, *, accessible: bool = False) -> dict[str, str]:
    """Allowlisted desktop session environment for a user-facing application.

    accessible=True adds ACCESSIBILITY_ENV so Yaver's desktop tools can read the app through AT-SPI.
    """
    env = {k: v for k, v in os.environ.items() if _allowed(k)}
    session = _systemd_user_environment()
    for key, value in session.items():
        if not (_allowed(key) or key in _SESSION_ONLY_KEYS):
            continue
        if key in _SESSION_ONLY_KEYS:
            env[key] = value
        else:
            env.setdefault(key, value)
    env["PATH"] = _SAFE_PATH
    if accessible:
        env.update(ACCESSIBILITY_ENV)
    if extra:
        env.update({str(k): str(v) for k, v in extra.items()})
    return env


def _systemd_run() -> str:
    exe = "/usr/bin/systemd-run"
    return exe if Path(exe).is_file() and os.environ.get("XDG_RUNTIME_DIR") else ""


def scoped_app_command(cmd: list[str], app_id: str = "") -> list[str]:
    """Wrap a launch command so the app runs in its own transient user scope (as Plasma launches apps).

    systemd-run --scope execs the command itself, so the returned process id is the application's.
    Falls back to the plain command when systemd-run is unavailable.
    """
    runner = _systemd_run()
    if not runner or not cmd:
        return list(cmd)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "-", (app_id or Path(cmd[0]).name).removesuffix(".desktop")).strip("-.")
    unit = f"app-{stem or 'jarvis-launch'}-{uuid.uuid4().hex[:10]}.scope"
    return [runner, "--user", "--scope", "--quiet", "--collect", "--slice=app.slice", f"--unit={unit}", "--", *cmd]
