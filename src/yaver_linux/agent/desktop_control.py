"""Linux desktop and application control capabilities tailored for CachyOS & KDE Plasma Wayland.

Reuses existing DesktopRegistry, KdeWindowBridge, application_process, and safe launch boundaries.
Never bypasses Wayland security restrictions or claims success merely because launch returned.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any

from ..actions.desktop import (
    DesktopRegistry,
    KdeWindowBridge,
    application_process,
    foreground_session,
    normalize_name,
)
from ..network.web import safe_url
from ..security import PolicyError, require_normal_user
from .contracts import CapabilitySpec, RiskLevel
from .files import FileOperationService
from .registry import CapabilityRegistry

BLOCKED_OPEN_SUFFIXES = frozenset({
    ".jar", ".msi", ".bat", ".cmd", ".com", ".scr", ".ps1", ".vbs", ".flatpakref", ".flatpak",
    ".desktop", ".sh", ".bash", ".zsh", ".fish", ".AppImage", ".exe", ".bin", ".run", ".so",
})


# Title of a browser window whose new tab has not received its page yet.
_BROWSER_APP_RE = re.compile(r"(?i)brave|chrom|firefox|vivaldi|opera|edge|librewolf|zen|falkon|epiphany|konqueror|waterfox|floorp")
_BLANK_TAB_RE = re.compile(r"(?i)^(?:adsız|untitled|about:blank|yeni sekme|new tab|yükleniyor\S*|loading\S*)(?:\s+[-—–]\s+.*)?$")


_ANY_BROWSER = frozenset((
    "default", "default browser", "system", "system default", "browser", "web browser", "varsayılan",
    "varsayılan tarayıcı", "tarayıcı", "tarayıcım", "mevcut", "mevcut tarayıcı", "current", "user",
))


class DesktopControlService:
    """Unified semantic desktop & application control service."""

    named_loopback: frozenset = frozenset()  # local servers the current request names; set where the call is authorized

    def __init__(
        self,
        *,
        registry: DesktopRegistry | None = None,
        window_bridge: KdeWindowBridge | None = None,
        desktop_backend=None,
        file_service: FileOperationService | None = None,
        presence=None,
        gui_invoke=None,
        browser_profile_root: Path | None = None,
    ) -> None:
        self.desktop_registry = registry or DesktopRegistry()
        self.window_bridge = window_bridge
        self.desktop_backend = desktop_backend
        self.file_service = file_service or FileOperationService()
        self.presence = presence or foreground_session
        self._gui_invoke = gui_invoke
        self._browser_profile_root = browser_profile_root
        self._resolve_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._jarvis_opened_windows: list[dict[str, Any]] = []
        self.generated_apps = None

    _TEMPORARY_DIAGNOSTIC_APPS = frozenset({
        "org.kde.filelight",
        "filelight",
        "org.kde.dolphin",
        "dolphin",
        "org.kde.plasma-systemmonitor",
        "plasma-systemmonitor",
        "org.kde.ksysguard",
        "ksysguard",
        "org.kde.kinfocenter",
        "kinfocenter",
    })

    def _record_jarvis_opened_window(
        self,
        *,
        app_id: str,
        app_name: str,
        pid: int,
        window_id: Any = None,
        title: str = "",
        source_tool: str = "",
        shared_existing_pid: bool = False,
        temporary: bool | None = None,
    ) -> None:
        """Record ONLY newly-spawned non-Yaver windows/PIDs opened by Yaver so cleanup never closes user's own windows."""
        pid_int = int(pid or 0)
        if (pid_int <= 0 and window_id is None) or pid_int == os.getpid():
            return
        aid_low = str(app_id or "").casefold()
        if aid_low in ("jarvis", "yaver-linux", "yaver-linux.desktop"):
            return
        if temporary is None:
            stem = Path(aid_low).stem if aid_low else ""
            temporary = (
                aid_low in self._TEMPORARY_DIAGNOSTIC_APPS
                or stem in self._TEMPORARY_DIAGNOSTIC_APPS
                or any(k in aid_low for k in ("filelight", "systemmonitor", "ksysguard", "dolphin"))
            )
        entry = {
            "app_id": str(app_id or ""),
            "app_name": str(app_name or app_id or ""),
            "pid": pid_int,
            "window_id": window_id,
            "title": str(title or ""),
            "source_tool": str(source_tool or ""),
            "shared_existing_pid": bool(shared_existing_pid),
            "temporary": bool(temporary),
            "opened_at": time.time(),
        }
        # Deduplicate by (window_id) when known, else by (pid, app_id)
        for idx, x in enumerate(self._jarvis_opened_windows):
            if (window_id is not None and x.get("window_id") == window_id) or (
                window_id is None and pid_int > 0 and x.get("pid") == pid_int and x.get("app_id") == entry["app_id"]
            ):
                if not x.get("temporary", False):
                    entry["temporary"] = False  # already the owner's window; a later helper tab does not change that
                self._jarvis_opened_windows[idx] = entry
                return
        self._jarvis_opened_windows.append(entry)
        if len(self._jarvis_opened_windows) > 48:
            self._jarvis_opened_windows = self._jarvis_opened_windows[-48:]

    def list_opened_windows(self) -> dict[str, Any]:
        """Return live windows/processes currently tracked as opened by Yaver itself."""
        live: list[dict[str, Any]] = []
        try:
            import psutil
        except Exception:
            psutil = None
        for entry in list(self._jarvis_opened_windows):
            e_pid = int(entry.get("pid") or 0)
            if psutil is not None and e_pid > 0 and not psutil.pid_exists(e_pid):
                continue
            live.append(dict(entry))
        self._jarvis_opened_windows = live
        return {
            "ok": True,
            "verified": True,
            "windows": live,
            "count": len(live),
            "summary": (
                f"Yaver tarafından açılmış {len(live)} etkin pencere izleniyor."
                if live
                else "Yaver tarafından açılmış aktif pencere bulunmuyor."
            ),
        }

    def is_jarvis_opened_app(self, app_query: str = "", *, pid: int | None = None) -> bool:
        """Return True iff the given app query or PID matches a live window opened by Yaver itself."""
        pid_int = int(pid or 0)
        needle = str(app_query or "").strip().casefold()
        if not needle and pid_int <= 0:
            return False
        live: list[dict[str, Any]] = []
        matched = False
        try:
            import psutil
        except Exception:
            psutil = None
        for entry in list(self._jarvis_opened_windows):
            e_pid = int(entry.get("pid") or 0)
            if psutil is not None and e_pid > 0 and not psutil.pid_exists(e_pid):
                continue
            live.append(entry)
            if pid_int > 0 and e_pid == pid_int:
                matched = True
                continue
            if needle:
                blob = f"{entry.get('app_id', '')} {entry.get('app_name', '')} {entry.get('title', '')}".casefold()
                stem = Path(str(entry.get("app_id") or "")).stem.casefold()
                if needle in blob or (stem and (needle == stem or stem in needle)):
                    matched = True
        self._jarvis_opened_windows = live
        return matched

    def _close_tracked_entry(self, entry: dict[str, Any]) -> dict[str, Any]:
        """Close ONLY the specific tracked window_id (or dedicated PID); never touches pre-existing user windows."""
        wid = entry.get("window_id")
        pid_int = int(entry.get("pid") or 0)
        shared_pid = bool(entry.get("shared_existing_pid"))
        # 1. Preferred: exact Wayland window_id close via desktop_backend (safe even for single-instance apps!)
        if wid is not None and self.desktop_backend is not None and hasattr(self.desktop_backend, "close_window"):
            try:
                res = self.desktop_backend.close_window(wid)
                if isinstance(res, dict) and res.get("ok"):
                    return res
            except Exception:
                pass
        # If this window shared a pre-existing user PID (e.g. second Dolphin/Brave window), NEVER kill by app/PID!
        if shared_pid:
            return {"ok": False, "error": "Paylaşılan kullanıcı süreci; yalnız tam pencere kimliğiyle kapatılabilir."}
        # 2. Dedicated Yaver-spawned PID: close only if no other user windows share that app, else polite SIGTERM to exact PID
        target_query = str(entry.get("app_id") or entry.get("app_name") or "").strip()
        if target_query:
            res = self.close_app(target_query, settle_timeout_s=2.5)
            if isinstance(res, dict) and res.get("ok"):
                return res
        if pid_int > 0 and pid_int != os.getpid():
            try:
                import signal
                os.kill(pid_int, signal.SIGTERM)
                return {"ok": True, "verified": True, "summary": f"Yaver yardımcı süreci nazikçe kapatıldı (PID {pid_int})."}
            except ProcessLookupError:
                return {"ok": True, "verified": True, "summary": "Süreç zaten kapanmış."}
            except OSError as exc:
                return {"ok": False, "error": str(exc)}
        return {"ok": False, "error": "Kapatılacak pencere veya süreç doğrulanamadı."}

    def close_opened_windows(self, *, app: str = "", temporary_only: bool = False) -> dict[str, Any]:
        """Politely close ONLY temporary windows that Yaver itself launched; never touches user's existing windows."""
        needle = str(app or "").strip().casefold()
        closed: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        remaining: list[dict[str, Any]] = []
        for entry in list(reversed(self._jarvis_opened_windows)):
            if temporary_only and not entry.get("temporary", False):
                remaining.append(entry)
                continue
            if needle and needle not in f"{entry.get('app_id', '')} {entry.get('app_name', '')} {entry.get('title', '')}".casefold():
                remaining.append(entry)
                continue
            pid_int = int(entry.get("pid") or 0)
            try:
                import psutil
                if pid_int > 0 and not psutil.pid_exists(pid_int):
                    continue
            except Exception:
                pass
            try:
                res = self._close_tracked_entry(entry)
                if res.get("ok"):
                    closed.append({
                        "app_id": entry.get("app_id"),
                        "app_name": entry.get("app_name"),
                        "pid": pid_int,
                        "window_id": entry.get("window_id"),
                    })
                else:
                    skipped.append({"app_id": entry.get("app_id"), "pid": pid_int, "reason": str(res.get("error") or res.get("summary") or "")})
                    remaining.append(entry)
            except Exception as exc:
                skipped.append({"app_id": entry.get("app_id"), "pid": pid_int, "reason": str(exc)})
                remaining.append(entry)
        self._jarvis_opened_windows = list(reversed(remaining))
        return {
            "ok": True,
            "verified": True,
            "closed": closed,
            "skipped": skipped,
            "summary": (
                f"Yaver’in açtığı {len(closed)} geçici pencere nazikçe kapatıldı (kullanıcı pencerelerine dokunulmadı)."
                if closed
                else "Yaver tarafından açılmış kapatılacak ek pencere bulunmadı."
            ),
        }

    def keep_opened_windows(self, source_tool: str = "") -> None:
        """The owner asked for these windows: they are the result, never a helper to close at a turn end."""
        for entry in self._jarvis_opened_windows:
            if not source_tool or entry.get("source_tool") == source_tool:
                entry["temporary"] = False

    def cleanup_temporary_helper_windows(self, user_prompt: str = "") -> dict[str, Any]:
        """At turn end, politely close temporary diagnostic helper apps Yaver opened (Filelight, Dolphin,
        System Monitor) UNLESS the user explicitly asked to open or keep that app open."""
        from ..path_intent import asks_to_open
        if asks_to_open(user_prompt):
            self.keep_opened_windows("desktop.open_path")
        prompt_low = str(user_prompt or "").casefold()
        keep_if_asked = any(
            kw in prompt_low
            for kw in ("açık bırak", "açık kalsın", "kapatma", "filelight'ı aç", "filelight aç",
                       "dolphin'i aç", "dolphin aç", "sistem monitörünü aç", "sistem monitörü aç")
        )
        if keep_if_asked:
            return {"ok": True, "closed": [], "skipped": [], "summary": "Kullanıcı açık kalmasını istediği için yardımcı pencere korundu."}
        # Only auto-clean entries flagged `temporary=True` whose app name was NOT explicitly requested by user
        to_clean = [
            e for e in self._jarvis_opened_windows
            if e.get("temporary", False)
            and Path(str(e.get("app_id") or "")).stem.casefold() not in prompt_low
            and str(e.get("app_name") or "").casefold() not in prompt_low
        ]
        if not to_clean:
            return {"ok": True, "closed": [], "skipped": [], "summary": ""}
        return self.close_opened_windows(temporary_only=True)

    def _fast_resolution(self, app_query: str) -> dict[str, Any]:
        """Short-lived (30s) resolution cache to avoid rescanning all .desktop files on every call."""
        key = normalize_name(app_query)
        now = time.monotonic()
        cached = self._resolve_cache.get(key)
        if cached and cached[0] > now:
            return cached[1]
        res = self.desktop_registry.resolution(app_query)
        if "target" in res:
            if len(self._resolve_cache) >= 64:
                self._resolve_cache.clear()
            self._resolve_cache[key] = (now + 30.0, res)
        return res

    def _on_gui(self, fn):
        if self._gui_invoke is not None:
            return self._gui_invoke(fn)
        return fn()

    def discover_apps(self, query: str = "") -> dict[str, Any]:
        rows = [r for r in self.desktop_registry.discover() if not r.get("noDisplay")]
        if query.strip():
            needle = normalize_name(query)
            rows = [
                r for r in rows
                if needle in normalize_name(r.get("name", ""))
                or needle in normalize_name(r.get("id", ""))
                or any(needle in normalize_name(a) for a in r.get("aliases", ()) if a)
            ]
        items = [
            {"id": r["id"], "name": r["name"], "launchable": bool(r.get("launchable")), "reason": r.get("reason", "")}
            for r in rows[:100]
        ]
        if not items:
            return {"ok": True, "verified": True, "apps": [], "summary": f"'{query}' için kurulu uygulama bulunamadı."}
        lines = [f"• {a['name']} ({a['id']})" for a in items[:20]]
        extra = f"\n… ve {len(items) - 20} uygulama daha." if len(items) > 20 else ""
        return {
            "ok": True,
            "verified": True,
            "apps": items,
            "summary": f"Kurulu uygulamalar ({len(items)}):\n" + "\n".join(lines) + extra,
        }

    def resolve_app(self, app_query: str) -> dict[str, Any]:
        res = self.desktop_registry.resolution(app_query)
        if "target" in res:
            target = json.loads(res["target"])
            return {
                "ok": True,
                "verified": True,
                "resolved": target,
                "app_id": target["id"],
                "summary": f"Uygulama doğrulandı: {target['name']} ({target['id']}).",
            }
        choices = res.get("choices", [])
        labels = ", ".join(c["label"] for c in choices[:6])
        return {
            "ok": False,
            "error": f"Birden fazla aday uygulama var ({labels}); tam adını belirt.",
            "choices": choices,
            "summary": f"Birden fazla eşleşen uygulama bulundu: {labels}",
        }

    def _running_processes_for(self, program: str) -> list[int]:
        import psutil
        uid = os.getuid()
        pids: list[int] = []
        for proc in psutil.process_iter(["pid", "uids"]):
            try:
                uids = proc.info.get("uids")
                if uids is None or uids.real != uid:
                    continue
                if application_process(proc, program):
                    pids.append(proc.pid)
            except (psutil.Error, OSError, ValueError):
                continue
        return sorted(set(pids))

    def _kwin_matching_windows(
        self,
        target_id: str,
        program: str,
        *,
        startup_wm_class: str = "",
        app_name: str = "",
        cancel_event=None,
    ) -> list[dict[str, Any]]:
        """Query native KWin windows via DesktopBackendAdapter when KDE TasksModel QML bridge is unavailable."""
        backend = self.desktop_backend
        if backend is None:
            return []
        try:
            lw = backend.list_windows(limit=40, cancel_event=cancel_event)
        except Exception:
            return []
        if not lw.get("ok"):
            return []
        target_stem = Path(target_id).stem.casefold()
        # Strip Yaver's own launcher prefix (`yaver-release-<owner>-<repo>`) so user-installed GitHub apps
        # NEVER match Yaver's own `yaver-linux` window!
        effective_stem = target_stem.removeprefix("yaver-release-") if target_stem.startswith("yaver-release-") else target_stem
        prog_name = Path(program).name.casefold() if program else ""
        wm_expected = normalize_name(startup_wm_class) if startup_wm_class else ""
        name_norm = normalize_name(app_name) if app_name else ""
        _generic_stop = {"desktop", "application", "linux", "editor", "editors", "browser", "jarvis", "release", "apprun", "appimage", "wrapper", "launcher"}
        alias_tokens = {
            tok
            for tok in (
                effective_stem,
                prog_name,
                wm_expected,
                *[part.casefold() for part in re.split(r"[\s._-]+", effective_stem) if len(part) >= 5],
                *[part.casefold() for part in re.split(r"[\s._-]+", prog_name) if len(part) >= 5],
            )
            if tok and tok not in _generic_stop
        }
        if "onlyoffice" in target_stem or "onlyoffice" in prog_name or "onlyoffice" in wm_expected:
            alias_tokens.update({"onlyoffice", "desktopeditors", "onlyoffice-desktopeditors"})
        targeting_jarvis = target_stem in ("yaver-linux", "jarvis") or prog_name in ("jarvis", "yaver-linux")
        pids = set(self._running_processes_for(program)) if program else set()
        out: list[dict[str, Any]] = []
        for w in lw.get("windows") or []:
            w_pid = int(w.get("pid") or 0)
            w_app = str(w.get("app_id") or w.get("wm_class") or "").casefold()
            w_wm = str(w.get("wm_class") or "").casefold()
            w_app_stem = w_app.removesuffix(".desktop")
            w_wm_stem = w_wm.removesuffix(".desktop")
            if not targeting_jarvis and (w_pid == os.getpid() or w_app_stem in ("yaver-linux", "jarvis") or w_wm_stem in ("yaver-linux", "jarvis")):
                continue
            w_norm = normalize_name(w_app_stem)
            w_wm_norm = normalize_name(w_wm_stem)
            w_title_norm = normalize_name(str(w.get("title") or ""))
            matched = (
                (w_pid > 0 and w_pid in pids)
                or (effective_stem and (w_app_stem == effective_stem or w_app_stem.endswith("." + effective_stem)))
                or (target_stem and (w_app_stem == target_stem or w_app_stem.endswith("." + target_stem)))
                or (prog_name and prog_name not in _generic_stop and (w_app_stem == prog_name or w_app_stem.endswith("." + prog_name)))
                or (wm_expected and (w_norm == wm_expected or w_wm_norm == wm_expected or wm_expected in w_norm or wm_expected in w_wm_norm))
                or any(tok == w_norm or tok == w_wm_norm or tok in w_app_stem or tok in w_wm_stem for tok in alias_tokens)
                or (len(name_norm) >= 5 and name_norm in w_title_norm and w_pid != os.getpid())
            )
            if matched:
                out.append({
                    "app_id": str(w.get("app_id") or w.get("wm_class") or target_id),
                    "app_name": str(w.get("title") or w.get("app_id") or target_id),
                    "title": str(w.get("title") or w.get("app_id") or target_id),
                    "pid": w_pid,
                    "window": str(w.get("window_id") or ""),
                    "window_id": w.get("window_id"),
                    "active": bool(w.get("focused", False)),
                    "minimized": bool(w.get("minimized") or w.get("hidden")),
                    "closable": True,
                    "source": "kwin_backend",
                })
        # Prefer visible/non-minimized and active windows first
        out.sort(key=lambda r: (not r["active"], r["minimized"], r["pid"]))
        return out

    def _has_kwin_backend(self) -> bool:
        if self.desktop_backend is None:
            return False
        try:
            if hasattr(self.desktop_backend, "backend_status"):
                st = self.desktop_backend.backend_status()
                return bool(st.get("binary_verified") or st.get("mcp_connected"))
            return hasattr(self.desktop_backend, "list_windows")
        except Exception:
            return False

    def _bridge_ready(self) -> bool:
        bridge = self.window_bridge
        if bridge is None or getattr(bridge, "_load_failed", False):
            return False
        if getattr(bridge, "_model", None) is not None:
            return True
        # When native KWin backend (`computer-use-linux`, ~35ms, thread-safe) is available,
        # avoid spawning a nested QQmlApplicationEngine(TasksModel) from worker threads, which
        # can stall the Qt GUI thread on KDE Plasma 6.8 Wayland.
        if self._has_kwin_backend():
            return False
        try:
            return self._on_gui(lambda: bridge._ensure_model()) is not None
        except TimeoutError:
            try:
                bridge._load_failed = True
            except Exception:
                pass
            return False
        except Exception:
            return False

    def _matching_windows(
        self,
        target_id: str,
        program: str,
        *,
        startup_wm_class: str = "",
        app_name: str = "",
        cancel_event=None,
    ) -> list[dict[str, Any]]:
        bridge = self.window_bridge
        verified: list[dict[str, Any]] = []
        if bridge is not None and self._bridge_ready():
            def _query():
                if bridge._ensure_model() is None:
                    return []
                return list(bridge._matches(target_id))
            try:
                rows = self._on_gui(_query)
            except Exception:
                rows = []
            for row in rows:
                try:
                    if row.get("pid", 0) > 0 and application_process(bridge.process(row["pid"]), program):
                        verified.append({
                            "app_id": row.get("app_id", ""),
                            "app_name": row.get("app_name", ""),
                            "title": str(row.get("title") or row.get("app_name") or ""),
                            "pid": row.get("pid", 0),
                            "window": row.get("window", ""),
                            "active": bool(row.get("active", False)),
                            "minimized": bool(row.get("minimized", False)),
                            "closable": bool(row.get("closable", False)),
                            "source": "tasks_model",
                        })
                except Exception:
                    continue
        if verified:
            return verified
        return self._kwin_matching_windows(
            target_id,
            program,
            startup_wm_class=startup_wm_class,
            app_name=app_name,
            cancel_event=cancel_event,
        )

    def _has_window_backend(self) -> bool:
        if self._has_kwin_backend():
            return True
        return self._bridge_ready()

    def is_running(self, app_query: str) -> dict[str, Any]:
        resolved_res = self.desktop_registry.resolution(app_query)
        if "target" not in resolved_res:
            choices = resolved_res.get("choices", [])
            raise PolicyError(
                f"'{app_query}' için tek bir uygulama netleşmedi: "
                + ", ".join(c["label"] for c in choices[:5])
            )
        target = json.loads(resolved_res["target"])
        name = target.get("name") or target["id"]
        windows = self._matching_windows(target["id"], target["program"])
        pids = self._running_processes_for(target["program"])
        running = bool(windows or pids)
        window_available = bool(windows)
        window_focused = any(w["active"] for w in windows)
        ready_for_interaction = bool(windows and any(not w.get("minimized") for w in windows))
        if windows:
            vis_note = ", odakta" if window_focused else (", simge durumunda" if all(w.get("minimized") for w in windows) else ", arka planda")
            summary = (
                f"Evet, {name} şu anda açık "
                f"({len(windows)} pencere, PID {windows[0]['pid']}{vis_note})."
            )
        elif pids:
            summary = (
                f"Evet, {name} süreç olarak çalışıyor "
                f"({len(pids)} kullanıcı süreci, PID {pids[0]}; ancak doğrulanan açık penceresi görünmüyor)."
            )
        else:
            summary = f"Hayır, {name} şu anda çalışmıyor."
        return {
            "ok": True,
            "verified": True,
            "installed": True,
            "app_id": target["id"],
            "app_name": name,
            "running": running,
            "window_available": window_available,
            "window_focused": window_focused,
            "ready_for_interaction": ready_for_interaction,
            "pids": pids,
            "windows": windows,
            "summary": summary,
        }

    def running_apps(self) -> dict[str, Any]:
        import psutil
        windows_out: list[dict[str, Any]] = []
        if self.window_bridge is not None:
            def _all_rows():
                if self.window_bridge._ensure_model() is None:
                    return []
                return [
                    {
                        "app_id": r.get("app_id", ""),
                        "app_name": r.get("app_name") or r.get("app_id", ""),
                        "pid": r.get("pid", 0),
                        "active": bool(r.get("active", False)),
                    }
                    for r in self.window_bridge._rows()
                ]
            try:
                windows_out = self._on_gui(_all_rows)
            except Exception:
                pass

        by_bin: dict[str, str] = {}
        try:
            for r in self.desktop_registry.discover():
                if r.get("program") and not r.get("noDisplay"):
                    by_bin[Path(r["program"]).name.casefold()] = r["name"]
        except Exception:
            pass

        uid = os.getuid()
        app_groups: dict[str, dict[str, Any]] = {}
        for proc in psutil.process_iter(["pid", "name", "exe", "uids", "memory_percent"]):
            try:
                info = proc.info
                if not info.get("uids") or info["uids"].real != uid:
                    continue
                exe_name = Path(info.get("exe") or info.get("name") or "").name.casefold()
                if exe_name in by_bin:
                    aname = by_bin[exe_name]
                    grp = app_groups.setdefault(aname, {"pid": info["pid"], "count": 0, "mem": 0.0})
                    grp["pid"] = min(grp["pid"], info["pid"])
                    grp["count"] += 1
                    grp["mem"] += float(info.get("memory_percent") or 0.0)
            except (psutil.Error, OSError, ValueError):
                continue

        lines: list[str] = []
        if windows_out:
            lines.append(f"Açık KDE Wayland pencereleri ({len(windows_out)}):")
            for w in windows_out[:15]:
                lines.append(f"• {w['app_name']} (PID {w['pid']}" + (", odakta" if w["active"] else "") + ")")
        apps_sorted = sorted(app_groups.items(), key=lambda kv: kv[1]["mem"], reverse=True)
        if apps_sorted:
            lines.append(f"Çalışan masaüstü uygulamaları ({len(apps_sorted)}):")
            for aname, g in apps_sorted[:15]:
                lines.append(
                    f"• {aname} (PID {g['pid']}"
                    + (f", {g['count']} süreç" if g["count"] > 1 else "")
                    + f", RAM %{g['mem']:.1f})"
                )
        if not lines:
            lines.append("Eşleşen çalışan masaüstü uygulaması görülmedi.")
        return {
            "ok": True,
            "verified": True,
            "windows": windows_out,
            "applications": [
                {"name": k, "pid": v["pid"], "processes": v["count"], "memory_percent": round(v["mem"], 2)}
                for k, v in apps_sorted[:30]
            ],
            "summary": "\n".join(lines),
        }

    def launch_app(
        self,
        app_query: str,
        *,
        enable_a11y: bool = False,
        wait_seconds: float = 3.5,
        cancel_event=None,
    ) -> dict[str, Any]:
        require_normal_user()
        t_start = time.monotonic()
        timings: dict[str, int] = {}

        t_disc = time.monotonic()
        resolved_res = self._fast_resolution(app_query)
        if "target" not in resolved_res:
            choices = resolved_res.get("choices", [])
            raise PolicyError(
                f"'{app_query}' için birden fazla aday var: " + ", ".join(c["label"] for c in choices[:5])
            )
        target_json = resolved_res["target"]
        target = json.loads(target_json)
        self.desktop_registry.verify(target_json)
        timings["app_discovery_ms"] = int(round((time.monotonic() - t_disc) * 1000))
        name = target.get("name") or target["id"]
        # A fixed KDE configuration module is a distinct launch target, even
        # when another System Settings page already has a running process.
        is_settings_module = target["id"].startswith("kcm_") and Path(target["program"]).name == "systemsettings"
        module_titles = [str(title).casefold() for title in target.get("aliases", ())[:2] if title]
        def module_windows(windows):
            return [window for window in windows
                    if any(title in window.get("title", "").casefold() for title in module_titles)]

        # Fast path: already running -> activate or reuse immediately without spawning duplicate instances!
        t_win = time.monotonic()
        bridge_ready = self._bridge_ready()
        kwin_ready = self._has_window_backend()
        wm_class = str(target.get("startupWmClass") or "")
        existing_windows = (
            self._matching_windows(
                target["id"],
                target["program"],
                startup_wm_class=wm_class,
                app_name=name,
                cancel_event=cancel_event,
            )
            if kwin_ready
            else []
        )
        if is_settings_module:
            existing_windows = module_windows(existing_windows)
        if existing_windows:
            focused = False
            if bridge_ready:
                try:
                    focused = bool(self._on_gui(lambda: self.window_bridge.focus(target["id"])))
                except Exception:
                    focused = False
            elif self.desktop_backend is not None:
                try:
                    win0 = existing_windows[0]
                    act = self.desktop_backend.activate_window(
                        window_id=win0.get("window_id"),
                        pid=win0.get("pid") or None,
                        app_id=win0.get("app_id") or "",
                        cancel_event=cancel_event,
                    )
                    focused = bool(act.get("ok") and act.get("verified"))
                except Exception:
                    focused = False
            timings["window_detect_ms"] = int(round((time.monotonic() - t_win) * 1000))
            timings["total_ms"] = int(round((time.monotonic() - t_start) * 1000))
            return {
                "ok": True,
                "verified": True,
                "installed": True,
                "running": True,
                "already_running": True,
                "window_available": True,
                "window_verified": True,
                "window_focused": focused,
                "opened_in_background": not focused,
                "ready_for_interaction": focused,
                "window_count": len(existing_windows),
                "warm": True,
                "app_id": target["id"],
                "app_name": name,
                "pid": existing_windows[0]["pid"],
                "timings_ms": timings,
                "summary": f"{name} zaten açık ({len(existing_windows)} pencere)" + ("; pencere öne getirildi ve odak doğrulandı." if focused else "."),
            }
        if not kwin_ready and not is_settings_module:
            existing_pids = self._running_processes_for(target["program"])
            if existing_pids:
                timings["window_detect_ms"] = int(round((time.monotonic() - t_win) * 1000))
                timings["total_ms"] = int(round((time.monotonic() - t_start) * 1000))
                return {
                    "ok": True,
                    "verified": False,
                    "installed": True,
                    "running": True,
                    "already_running": True,
                    "window_available": False,
                    "window_verified": False,
                    "window_focused": False,
                    "ready_for_interaction": False,
                    "process_only": True,
                    "warm": True,
                    "app_id": target["id"],
                    "app_name": name,
                    "pid": existing_pids[0],
                    "timings_ms": timings,
                    "summary": f"{name} süreç olarak zaten çalışıyor (PID {existing_pids[0]}); pencere görünürlüğü bu ortamda doğrulanamadı.",
                }

        # Spawn cleanly via detached double-fork (QProcess.startDetached when Qt is active)
        # so launched user desktop apps never remain as zombie children of Yaver.
        before_wins = self._snapshot_all_window_keys() if kwin_ready else set()
        t_spawn = time.monotonic()
        from ..desktop_session_env import accessible_command, desktop_launch_env, scoped_app_command
        # Every app Yaver starts publishes its AT-SPI tree, so later steps read controls instead of pixels.
        env = desktop_launch_env(accessible=True)
        if enable_a11y:
            env["GTK_MODULES"] = "gail:atk-bridge"

        cmd = scoped_app_command(accessible_command([target["program"]] + list(target.get("args") or [])),
                                 str(target.get("id") or ""))
        cwd = target.get("cwd") or str(Path.home())
        launched_pid = 0
        try:
            from PySide6.QtCore import QProcess, QProcessEnvironment
            qp = QProcess()
            qenv = QProcessEnvironment()
            for k, v in env.items():
                qenv.insert(k, v)
            qp.setProcessEnvironment(qenv)
            qp.setWorkingDirectory(cwd)
            qp.setProgram(cmd[0])
            qp.setArguments(cmd[1:])
            qp.setStandardOutputFile(QProcess.nullDevice())
            qp.setStandardErrorFile(QProcess.nullDevice())
            res_det = qp.startDetached()
            if isinstance(res_det, tuple):
                started, launched_pid = bool(res_det[0]), int(res_det[1] or 0)
            else:
                started = bool(res_det)
            if not started:
                raise PolicyError(f"{name} başlatılamadı; masaüstü oturumunu kontrol et.")
        except ImportError:
            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=cwd,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    shell=False,
                )
                launched_pid = proc.pid
            except OSError as exc:
                raise PolicyError(f"{name} başlatılamadı: {exc}") from None
        timings["process_launch_ms"] = int(round((time.monotonic() - t_spawn) * 1000))

        # Verify actual running state & real window availability with tight adaptive backoff (25ms -> 50ms -> 90ms)
        t_wait = time.monotonic()
        effective_wait = float(wait_seconds)
        heavy_markers = ("onlyoffice", "libreoffice", "soffice", "brave", "firefox", "chromium", "code", "gimp", "blender")
        if any(m in (target["id"] + " " + target["program"] + " " + wm_class).casefold() for m in heavy_markers):
            effective_wait = max(effective_wait, 9.0)
        deadline = t_wait + max(0.5, min(15.0, effective_wait))
        found_windows: list[dict[str, Any]] = []
        found_pids: list[int] = []
        poll_interval = 0.025
        while time.monotonic() < deadline:
            if cancel_event and cancel_event.is_set():
                return {"ok": False, "error": f"{name} başlatma doğrulaması iptal edildi."}
            if kwin_ready:
                windows = self._matching_windows(
                    target["id"],
                    target["program"],
                    startup_wm_class=wm_class,
                    app_name=name,
                    cancel_event=cancel_event,
                )
                if is_settings_module:
                    windows = module_windows(windows)
                if not windows and before_wins and self.desktop_backend is not None:
                    try:
                        lw = self.desktop_backend.list_windows(limit=40, cancel_event=cancel_event)
                        if lw.get("ok"):
                            for w in lw.get("windows") or []:
                                key = (
                                    str(w.get("app_id") or w.get("wm_class") or "").casefold(),
                                    int(w.get("pid") or 0),
                                    str(w.get("title") or "").strip(),
                                )
                                if key in before_wins or key[1] == os.getpid():
                                    continue
                                blob = f"{key[0]} {key[2]}".casefold()
                                hints = {
                                    normalize_name(x)
                                    for x in (name, wm_class, Path(target["id"]).stem, Path(target["program"]).name)
                                    if x and len(x) >= 4
                                }
                                if any(h in normalize_name(blob) for h in hints):
                                    windows = [{
                                        "app_id": str(w.get("app_id") or w.get("wm_class") or target["id"]),
                                        "app_name": str(w.get("title") or name),
                                        "title": str(w.get("title") or name),
                                        "pid": key[1],
                                        "window": str(w.get("window_id") or ""),
                                        "window_id": w.get("window_id"),
                                        "active": bool(w.get("focused", False)),
                                        "minimized": bool(w.get("minimized") or w.get("hidden")),
                                        "closable": True,
                                        "source": "kwin_new_window",
                                    }]
                                    break
                    except Exception:
                        pass
                if windows:
                    found_windows = windows
                    found_pids = [w["pid"] for w in windows if w.get("pid")]
                    break
            pids = self._running_processes_for(target["program"])
            if pids:
                found_pids = pids
                if not kwin_ready:
                    break
            time.sleep(poll_interval)
            poll_interval = min(0.12, poll_interval * 1.35)
        timings["window_detect_ms"] = int(round((time.monotonic() - t_wait) * 1000))
        timings["total_ms"] = int(round((time.monotonic() - t_start) * 1000))

        if found_windows:
            win_focused = any(w.get("active") for w in found_windows)
            self._record_jarvis_opened_window(
                app_id=target["id"],
                app_name=name,
                pid=found_pids[0] if found_pids else launched_pid,
                window_id=found_windows[0].get("window_id"),
                title=str(found_windows[0].get("title") or name),
                source_tool="desktop.launch_app",
            )
            return {
                "ok": True,
                "verified": True,
                "installed": True,
                "running": True,
                "window_available": True,
                "window_focused": win_focused,
                "ready_for_interaction": True,
                "warm": False,
                "app_id": target["id"],
                "app_name": name,
                "pid": found_pids[0] if found_pids else launched_pid,
                "window_id": found_windows[0].get("window_id"),
                "window_verified": True,
                "timings_ms": timings,
                "summary": f"{name} açıldı ve Wayland penceresi doğrulandı (PID {found_pids[0] if found_pids else launched_pid}, {timings['total_ms']} ms).",
            }
        if found_pids:
            # Record even process-only launches so Yaver can track/clean temporary helpers cleanly!
            self._record_jarvis_opened_window(
                app_id=target["id"],
                app_name=name,
                pid=found_pids[0],
                window_id=None,
                title=name,
                source_tool="desktop.launch_app",
            )
            # Never falsely report full window-open success solely because a process PID exists!
            return {
                "ok": True,
                "verified": False,
                "installed": True,
                "running": True,
                "window_available": False,
                "window_focused": False,
                "ready_for_interaction": False,
                "process_only": True,
                "warm": False,
                "app_id": target["id"],
                "app_name": name,
                "pid": found_pids[0],
                "window_verified": False,
                "timings_ms": timings,
                "summary": f"{name} süreci başlatıldı (PID {found_pids[0]}), ancak açık bir Wayland penceresi doğrulanamadı.",
            }
        return {
            "ok": False,
            "verified": False,
            "installed": True,
            "running": False,
            "window_available": False,
            "window_focused": False,
            "ready_for_interaction": False,
            "app_id": target["id"],
            "timings_ms": timings,
            "error": f"{name} için başlatma isteği gönderildi ancak çalışan süreç veya pencere doğrulanamadı.",
            "summary": f"{name} başlatıldığı doğrulanamadı.",
        }

    def focus_app(self, app_query: str) -> dict[str, Any]:
        norm_q = str(app_query or "").strip().casefold()
        if norm_q in ("yaver", "yaver linux", "yaver-linux", "yaver_linux", "yaver penceresi", "jarvis", "jarvis linux", "kendi penceren", "jarvis penceresi"):
            self_pid = os.getpid()
            # 1. Try raising our own Qt top-level window on the GUI thread
            def _raise_qt():
                from PySide6.QtGui import QGuiApplication
                app = QGuiApplication.instance()
                if not isinstance(app, QGuiApplication):
                    return False
                raised = False
                for w in app.topLevelWindows():
                    if w.isVisible():
                        w.raise_()
                        w.requestActivate()
                        raised = True
                return raised
            qt_raised = bool(self._on_gui(_raise_qt))
            # 2. Also activate and independently verify via KWin backend when available
            if self.desktop_backend is not None:
                act = self.desktop_backend.activate_window(pid=self_pid, title="Yaver")
                if act.get("ok"):
                    fv = bool(act.get("verified"))
                    return {
                        "ok": True,
                        "verified": fv,
                        "window_focused": fv,
                        "app_id": "yaver-linux",
                        "pid": self_pid,
                        "summary": (
                            "Yaver Linux penceresi öne getirildi ve aktif odak doğrulandı."
                            if fv
                            else "Yaver Linux penceresi için odak isteği gönderildi."
                        ),
                    }
            if qt_raised:
                return {
                    "ok": True,
                    "verified": True,
                    "window_focused": True,
                    "app_id": "yaver-linux",
                    "pid": self_pid,
                    "summary": "Yaver Linux penceresi öne getirildi.",
                }
            return {
                "ok": False,
                "verified": False,
                "window_focused": False,
                "error": "Yaver Linux penceresi odaklanamadı.",
                "summary": "Yaver Linux penceresi öne getirilemedi.",
            }

        resolved_res = self.desktop_registry.resolution(app_query)
        if "target" not in resolved_res:
            raise PolicyError(f"'{app_query}' için tek bir uygulama netleşmedi.")
        target = json.loads(resolved_res["target"])
        name = target.get("name") or target["id"]
        bridge_ready = bool(
            self.window_bridge is not None and self._on_gui(lambda: self.window_bridge._ensure_model()) is not None
        )
        if bridge_ready:
            ok = bool(self._on_gui(lambda: self.window_bridge.focus(target["id"])))
            if ok:
                return {
                    "ok": True,
                    "verified": True,
                    "window_focused": True,
                    "app_id": target["id"],
                    "summary": f"{name} penceresi öne getirildi ve odak doğrulandı.",
                }
        # Fallback to native KWin backend when KDE TasksModel plugin is unavailable
        if self.desktop_backend is not None:
            matches = self._kwin_matching_windows(target["id"], target["program"])
            if matches:
                win0 = matches[0]
                act = self.desktop_backend.activate_window(
                    window_id=win0.get("window_id"),
                    pid=win0.get("pid") or None,
                    app_id=win0.get("app_id") or "",
                )
                if act.get("ok"):
                    focus_verified = bool(act.get("verified"))
                    return {
                        "ok": True,
                        "verified": focus_verified,
                        "window_focused": focus_verified,
                        "window_count": len(matches),
                        "app_id": target["id"],
                        "pid": win0.get("pid"),
                        "summary": (
                            f"{name} penceresi KWin üzerinden öne getirildi ve odak doğrulandı."
                            if focus_verified
                            else f"{name} için odak isteği gönderildi ancak aktif odak taze gözlemle doğrulanamadı."
                        ),
                    }
            return {
                "ok": False,
                "verified": False,
                "window_focused": False,
                "error": f"{name} için odaklanabilir açık bir Wayland penceresi bulunamadı.",
                "summary": f"{name} penceresi bulunamadı veya öne getirilemedi.",
            }
        return {
            "ok": False,
            "verified": False,
            "window_focused": False,
            "error": "Wayland pencere odaklama köprüsü (KDE TasksModel / KWin) bu ortamda hazır değil.",
            "summary": f"{name} öne getirilemedi: Wayland pencere köprüsü kullanılamıyor.",
        }

    @staticmethod
    def _valid_desktop_session() -> bool:
        """Verify current non-root user owns an active local Wayland/X11 desktop session.

        Unlike foreground_session(), does not fail merely because another user window
        (e.g., an application Yaver just opened) currently holds compositor focus.
        """
        if os.geteuid() == 0:
            return False
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR", "/nonexistent"))
        try:
            info = runtime.stat()
            if info.st_uid != os.getuid() or (info.st_mode & 0o777) != 0o700:
                return False
            stype = os.environ.get("XDG_SESSION_TYPE", "")
            if stype == "wayland":
                display = os.environ.get("WAYLAND_DISPLAY", "")
                return bool(display and (runtime / display).is_socket())
            if stype == "x11":
                return bool(os.environ.get("DISPLAY", ""))
            # Fallback when running inside Wayland with WAYLAND_DISPLAY set
            display = os.environ.get("WAYLAND_DISPLAY", "")
            if display and (runtime / display).is_socket():
                return True
        except OSError:
            return False
        return False

    @staticmethod
    def _title_suggests_unsaved(title: str) -> bool:
        t = str(title or "").strip()
        if not t:
            return False
        low = t.casefold()
        return (
            t.startswith("*")
            or " *" in t
            or t.endswith("*")
            or "[modified]" in low
            or "(modified)" in low
            or "değiştirildi" in low
            or "kaydedilmemiş" in low
            or "unsaved" in low
        )

    def _snapshot_all_window_keys(self) -> set[tuple[str, int, str]]:
        keys: set[tuple[str, int, str]] = set()
        if self.desktop_backend is not None and hasattr(self.desktop_backend, "list_windows"):
            try:
                res = self.desktop_backend.list_windows(limit=40)
                if isinstance(res, dict) and res.get("ok"):
                    for w in res.get("windows") or ():
                        keys.add((
                            str(w.get("app_id") or w.get("wm_class") or "").casefold(),
                            int(w.get("pid") or 0),
                            str(w.get("title") or "").strip(),
                        ))
            except Exception:
                pass
        if self.window_bridge is not None:
            try:
                if self._on_gui(lambda: self.window_bridge._ensure_model()) is not None:
                    for r in self._on_gui(lambda: self.window_bridge._rows()):
                        keys.add((
                            str(r.get("app_id") or "").casefold(),
                            int(r.get("pid") or 0),
                            str(r.get("title") or r.get("app_name") or "").strip(),
                        ))
            except Exception:
                pass
        return keys

    def _record_recovery(self, *, app_id: str, issue: str, method: str, recovered: bool, summary_tr: str) -> None:
        store = getattr(self, "task_context_store", None)
        cid_fn = getattr(self, "conversation_id_getter", None)
        if store is None or not callable(cid_fn):
            return
        try:
            cid = str(cid_fn() or "").strip()
            if cid:
                doc = store.get_context(cid) or {}
                objs = doc.get("objectives") or []
                orig_task = str(objs[-1] or "") if objs else ""
                store.record_recovery_event(
                    cid,
                    app_id=app_id,
                    issue=issue,
                    method=method,
                    recovered=recovered,
                    original_task=orig_task,
                    summary_tr=summary_tr,
                )
        except Exception:
            pass

    def restart_app(self, app_query: str, *, cancel_event=None, verify_screen: bool = True, root_override: Path | None = None) -> dict[str, Any]:
        if cancel_event and cancel_event.is_set():
            return {"ok": False, "verified": False, "summary": "Yeniden başlatma iptal edildi."}
        # Support generated Python/.desktop apps directly via clean state-preserving relaunch
        q_str = str(app_query or "").strip()
        if self.generated_apps is not None and q_str.casefold().endswith((".py", ".desktop")):
            try:
                return self.open_path(q_str, root_override=root_override, relaunch=True, cancel_event=cancel_event)
            except PolicyError:
                pass
        result = self.close_app(app_query)
        if not (result.get("ok") and result.get("verified")):
            return result
        if cancel_event and cancel_event.is_set():
            return {"ok": False, "verified": False, "summary": "Uygulama kapandı. Yeniden açma iptal edildi."}
        target_app = result.get("app_id") or app_query
        launched = self.launch_app(target_app, cancel_event=cancel_event)
        if not (launched.get("ok") and launched.get("verified")):
            self._record_recovery(
                app_id=str(target_app),
                issue="app_restart_failed",
                method="cooperative_restart",
                recovered=False,
                summary_tr=str(launched.get("summary") or f"{target_app} yeniden başlatılamadı."),
            )
            return launched
        # Bring the freshly restarted window to foreground and optionally verify live screen health
        try:
            self.focus_app(str(target_app))
        except Exception:
            pass
        view_health: dict[str, Any] = {}
        recovered_healthy = True
        if verify_screen and self.desktop_backend is not None and getattr(getattr(self.desktop_backend, "portal_session", None), "active", False):
            time.sleep(0.4)
            cap = self.desktop_backend.capture_authorized_screen(fresh=True, auto_recover=False, cancel_event=cancel_event)
            if cap.get("ok") and isinstance(cap.get("view_health"), dict):
                view_health = dict(cap["view_health"])
                recovered_healthy = bool(view_health.get("healthy", True))
        rec_summary = (
            f"{target_app} güvenli biçimde yeniden başlatıldı, pencere odaklandı"
            + (" ve sağlıklı görüntü doğrulandı — özgün göreve doğrudan devam et." if recovered_healthy else " ancak pencere hala boş/siyah görünüyor.")
        )
        self._record_recovery(
            app_id=str(target_app),
            issue="blank_or_unresponsive_view",
            method="cooperative_restart",
            recovered=recovered_healthy,
            summary_tr=rec_summary,
        )
        out = dict(launched)
        out["recovered"] = recovered_healthy
        out["resume_original_task"] = recovered_healthy
        if view_health:
            out["view_health"] = view_health
        out["summary"] = rec_summary
        return out

    def close_app(
        self,
        app_query: str,
        *,
        allow_multiple: bool = False,
        settle_timeout_s: float = 2.5,
    ) -> dict[str, Any]:
        """Playwright-style actionability-checked cooperative window close (never SIGKILL/killall).

        Actionability checks before closing:
        1. Valid non-root local Wayland/X11 desktop session.
        2. Exact single target identity & UID/executable ownership.
        3. Fresh window observation (TasksModel + native KWin); cleanly reports already-closed.
        4. Ambiguity guard: refuses to close multiple windows of the same app without disambiguation.
        5. Unsaved-document protection: cooperative close only; detects unsaved title markers & open prompts.
        6. Bounded settling retry + independent post-close verification.
        """
        require_normal_user()
        resolved_res = self.desktop_registry.resolution(app_query)
        if "target" not in resolved_res:
            choices = resolved_res.get("choices", [])
            raise PolicyError(
                f"'{app_query}' için tek bir uygulama netleşmedi: "
                + (", ".join(c["label"] for c in choices[:5]) if choices else "lütfen tam uygulama adını belirt.")
            )
        target = json.loads(resolved_res["target"])
        name = target.get("name") or target["id"]
        prog_name = Path(target["program"]).name.casefold()
        from .tab_ownership import BROWSER_RE, NOT_OURS_TR
        if (BROWSER_RE.search(prog_name) and getattr(self.desktop_backend, "_own_tab", None) is not None
                and not self.desktop_backend.close_tab_asked):  # it takes all of the user's tabs along
            return {"ok": False, "verified": True, "blocked_by_policy": True, "error": NOT_OURS_TR, "summary": NOT_OURS_TR}
        protected = frozenset({
            "kwin_wayland", "plasmashell", "sddm", "systemd", "dbus-daemon", "dbus-broker",
            "jarvis", "python", "python3",
        })
        if prog_name in protected or os.getpid() in self._running_processes_for(target["program"]):
            return {
                "ok": False,
                "verified": False,
                "protected": True,
                "error": f"Korunan oturum/sistem uygulaması ({name}) kapatılmaz.",
                "summary": f"{name} korunan sistem/oturum bileşeni olduğu için kapatılmadı.",
            }

        # Actionability 1: Fresh observation of matching windows & user processes
        bridge_ready = self._bridge_ready()
        matching_wins = self._matching_windows(target["id"], target["program"]) if self._has_window_backend() else []
        pids = self._running_processes_for(target["program"])

        # Actionability 2: Already closed -> honest idempotent report
        if not matching_wins and not pids:
            return {
                "ok": True,
                "verified": True,
                "already_closed": True,
                "app_id": target["id"],
                "summary": f"{name} zaten kapalı (açık pencere veya çalışan süreç bulunmadı).",
            }

        # Actionability 3: Ambiguity guard — never close multiple windows blindly
        if len(matching_wins) > 1 and not allow_multiple:
            titles = ", ".join(f"'{w.get('title') or name}' (PID {w.get('pid')})" for w in matching_wins[:4])
            return {
                "ok": False,
                "verified": False,
                "ambiguous_windows": True,
                "window_count": len(matching_wins),
                "error": f"{name} için {len(matching_wins)} farklı açık pencere bulundu ({titles}); hangisinin kapatılacağı belirsiz olduğu için kapatılmadı.",
                "summary": f"{name} birden fazla pencerede açık ({len(matching_wins)} pencere); yanlış pencereyi kapatmamak için durdum.",
            }

        # Actionability 4: Unsaved-document title guard
        unsaved_flagged = any(self._title_suggests_unsaved(w.get("title") or "") for w in matching_wins)
        if unsaved_flagged:
            return {
                "ok": False,
                "verified": False,
                "unsaved_work_detected": True,
                "error": f"{name} penceresinde kaydedilmemiş değişiklik göstergesi tespit edildi; veri kaybını önlemek için kapatılmadı.",
                "summary": f"{name} penceresinde kaydedilmemiş çalışma görünüyor; veri kaybını önlemek için kapatmadım.",
            }

        # Prefer KDE TasksModel cooperative xdg_toplevel.close when the target window exists in bridge
        if bridge_ready:
            identity_error = False
            try:
                proof = self._on_gui(lambda: self.window_bridge.proof(target["id"]))
                proc = self.window_bridge.process(proof["pid"])
                if proc.uids().real != os.getuid() or not application_process(proc, target["program"]):
                    identity_error = True
                    raise PolicyError("Pencere süreç kimliği doğrulanamadı; kapatma reddedildi.")
                self._on_gui(lambda: self.window_bridge.request_close(proof["window"]))
                deadline = time.monotonic() + max(0.4, float(settle_timeout_s))
                closed = False
                poll_step = 0.03
                while time.monotonic() < deadline:
                    if bool(self._on_gui(lambda: self.window_bridge.is_closed(proof))):
                        closed = True
                        break
                    time.sleep(poll_step)
                    poll_step = min(0.10, poll_step + 0.02)
                if closed:
                    return {
                        "ok": True,
                        "verified": True,
                        "app_id": target["id"],
                        "pid": proof["pid"],
                        "method": "kde_tasks_model_close",
                        "summary": f"{name} penceresi güvenli biçimde kapatıldı ve kapandığı bağımsız doğrulandı.",
                    }
                return {
                    "ok": False,
                    "verified": False,
                    "app_id": target["id"],
                    "unsaved_changes_suspected": True,
                    "error": f"{name} için kapatma isteği gönderildi ancak pencerenin kapandığı doğrulanamadı (kaydedilmemiş değişiklik diyalogu açık olabilir).",
                    "summary": f"{name} kapatma isteği gönderildi ancak pencere hâlâ açık; kaydedilmemiş değişiklik uyarısı bekliyor olabilir.",
                }
            except PolicyError as exc:
                # Re-raise genuine security/identity violations; fall through ONLY when TasksModel
                # could not locate a Wayland window that KWin (`computer-use-linux`) already verified.
                if identity_error or ("kimliği doğrulanamadı" in str(exc).casefold()):
                    raise
                if not matching_wins and not pids:
                    raise
            except Exception:
                # Fall through to verified Qt/Freedesktop D-Bus cooperative quit when TasksModel cannot match the window
                pass

        # Actionability 5: Valid session required before cooperative Qt D-Bus / polite SIGTERM fallback
        if not self._valid_desktop_session() and not pids:
            return {
                "ok": False,
                "verified": False,
                "error": "Etkin yerel masaüstü oturumu doğrulanamadı; kapatma yapılmadı.",
                "summary": f"{name} kapatılamadı: etkin yerel masaüstü oturumu doğrulanamadı.",
            }
        # Never terminate high-impact browser/game apps via raw SIGTERM if window bridge failed
        sensitive_no_sigterm = frozenset({"brave", "firefox", "chromium", "steam", "cs2", "code"})
        if prog_name in sensitive_no_sigterm:
            return {
                "ok": False,
                "verified": False,
                "error": "KDE Wayland pencere kapatma köprüsü bu uygulama için yanıt vermedi; sekmeleri/verileri korumak adına zorla kapatılmadı.",
                "summary": f"{name} penceresi için Wayland kapatma köprüsü hazır değil; veri kaybını önlemek için kapatılmadı.",
            }

        target_pid = int(matching_wins[0]["pid"]) if matching_wins and matching_wins[0].get("pid") else (pids[0] if len(pids) == 1 else 0)
        if not target_pid:
            return {
                "ok": False,
                "verified": False,
                "ambiguous_windows": len(pids) > 1,
                "error": f"{name} için birden fazla süreç ({len(pids)}) açık; belirsizlik nedeniyle kapatılmadı.",
                "summary": f"{name} birden fazla örnekle açık olduğu için otomatik kapatılmadı.",
            }

        import psutil
        dbus_quit_sent = False
        try:
            proc = psutil.Process(target_pid)
            if proc.uids().real != os.getuid() or not application_process(proc, target["program"]):
                raise PolicyError("Süreç kimliği doğrulanamadı; kapatma reddedildi.")
            # 1) Prefer cooperative Qt/KDE/Freedesktop D-Bus quit (respects unsaved prompts!)
            # Dispatch QtDBus sessionBus calls on the Qt GUI thread to avoid cross-thread deadlocks.
            def _send_dbus_quit() -> bool:
                from PySide6.QtDBus import QDBusConnection, QDBusMessage
                bus = QDBusConnection.sessionBus()
                if not bus.isConnected():
                    return False
                app_id_clean = str(target.get("id") or "").removesuffix(".desktop")
                dbus_targets: list[tuple[str, str, str, str]] = [
                    (f"org.kde.{prog_name}-{target_pid}", "/MainApplication", "org.qtproject.Qt.QCoreApplication", "quit"),
                    (f"org.kde.{prog_name}", "/MainApplication", "org.qtproject.Qt.QCoreApplication", "quit"),
                ]
                if app_id_clean and "." in app_id_clean:
                    dbus_targets.append((app_id_clean, "/MainApplication", "org.qtproject.Qt.QCoreApplication", "quit"))
                for svc_name, obj_path, iface, meth in dbus_targets:
                    msg = QDBusMessage.createMethodCall(svc_name, obj_path, iface, meth)
                    rep = bus.call(msg, timeout=800)
                    if rep.type() != QDBusMessage.MessageType.ErrorMessage:
                        return True
                return False

            try:
                dbus_quit_sent = bool(self._on_gui(_send_dbus_quit))
            except Exception:
                dbus_quit_sent = False
            # 2) Only if D-Bus quit unavailable, send polite SIGTERM (NEVER SIGKILL/killall)
            if not dbus_quit_sent:
                proc.terminate()
            # Actionability 6: Bounded Playwright-style settling verification (both process AND KWin window gone!)
            deadline = time.monotonic() + max(0.5, float(settle_timeout_s))
            closed = False
            poll_step = 0.03
            while time.monotonic() < deadline:
                proc_gone = not psutil.pid_exists(target_pid)
                if proc_gone:
                    rem_wins = self._matching_windows(target["id"], target["program"]) if self._has_window_backend() else []
                    if not any(int(w.get("pid") or 0) == target_pid for w in rem_wins):
                        closed = True
                        break
                time.sleep(poll_step)
                poll_step = min(0.10, poll_step + 0.02)
        except psutil.NoSuchProcess:
            closed = True
        if not closed:
            return {
                "ok": False,
                "verified": False,
                "unsaved_changes_suspected": True,
                "error": f"{name} için nazik kapatma isteği gönderildi ancak pencere/süreç kapanmadı (kaydedilmemiş veri olabilir); SIGKILL kullanılmadı.",
                "summary": f"{name} nazikçe kapanmadı; zorla sonlandırılmadı.",
            }
        return {
            "ok": True,
            "verified": True,
            "app_id": target["id"],
            "pid": target_pid,
            "method": "qt_dbus_quit" if dbus_quit_sent else "polite_sigterm",
            "summary": f"{name} penceresi güvenli biçimde kapatıldı ve kaybolduğu bağımsız doğrulandı (PID {target_pid}).",
        }

    def open_path(self, raw_path: str, *, root_override: Path | None = None, wait_window_s: float = 2.0, app: str = "", relaunch: bool = False, purpose: str = "", paths: list[str] | None = None, cancel_event=None) -> dict[str, Any]:
        require_normal_user()
        boundary = (root_override or self.file_service.root).resolve()
        target = self.file_service.resolve_safe_path(raw_path, must_exist=True, root_override=boundary)
        shown: list[Path] = []
        editor_missing = False
        if purpose == "location":
            # The place of a file is its folder: never launch the file itself, whatever its type.
            if target.is_file():
                shown = [target]
                for extra in (paths or [])[:40]:
                    other = self.file_service.resolve_safe_path(extra, must_exist=True, root_override=boundary)
                    if other.parent == target.parent and other not in shown:
                        shown.append(other)
                target = target.parent
            app = ""
        elif purpose == "edit" and not app and target.is_file():
            app, editor_missing = self._editor_for(target)
        if self.generated_apps is not None and not app and target.is_file() and target.suffix.casefold() in ('.desktop', '.py'):
            result = self.generated_apps.launch(str(target), root=boundary, relaunch=bool(relaunch), cancel_event=cancel_event)
            if result.get('ok') and result.get('pid') and self.desktop_backend is not None:
                pid = result['pid']
                window = None
                deadline = time.monotonic() + 1.8
                while time.monotonic() < deadline:
                    if cancel_event and cancel_event.is_set():
                        break
                    window = next(
                        (row for row in self.desktop_backend.list_windows(limit=40, cancel_event=cancel_event).get('windows', ())
                         if row.get('pid') == pid),
                        None,
                    )
                    if window is not None:
                        break
                    time.sleep(0.15)
                if window:
                    result['window_id'] = window.get('window_id')
                    result['window_title'] = str(window.get('title') or '')
                    result['window_bounds'] = dict(window.get('bounds') or {})
                    focus = self.desktop_backend.activate_window(window_id=window.get('window_id'), pid=pid, cancel_event=cancel_event)
                    result['window_focused'] = bool(focus.get('focus_verified'))
                result['relaunch_supported'] = True
            return result
        if target.is_file() and target.suffix.casefold() in {ext.casefold() for ext in BLOCKED_OPEN_SUFFIXES}:
            raise PolicyError(f"Çalıştırılabilir veya betik dosyası doğrudan açılmaz: {target.name}")
        disp = self.file_service.display_path(target, boundary)
        opener = Path("/usr/bin/gio") if Path("/usr/bin/gio").is_file() else Path("/usr/bin/xdg-open")
        if not opener.is_file():
            raise PolicyError("Sistem dosya açıcı aracı (gio / xdg-open) bulunamadı.")
        before_wins = self._snapshot_all_window_keys() if self._has_window_backend() else set()
        cmd = [str(opener), "open", str(target)] if opener.name == "gio" else [str(opener), str(target)]
        chosen_app = None
        if app:
            chosen_app, cmd = self._file_handler_command(app, str(target), url=False)
            wait_window_s = max(wait_window_s, 9.0)
        from ..desktop_session_env import accessible_command, desktop_launch_env, scoped_app_command
        env = desktop_launch_env({"QT_ACCESSIBILITY": "1"}, accessible=True)
        cmd = scoped_app_command(accessible_command(cmd), str((chosen_app or {}).get("id") or "jarvis-open"))
        if shown and self._show_in_file_manager(shown):
            cmd = ["/usr/bin/true"]  # the file manager already received the request with the files selected
        # Spawn detached with DEVNULL pipes so spawned GUI apps (e.g. Kate) never hold stdout/stderr open and cause a false timeout!
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            start_new_session=True,
        )
        try:
            _, err_txt = proc.communicate(timeout=0.5)
            if proc.returncode != 0:
                raise PolicyError(f"{disp} açılamadı: {(err_txt or '').strip()[:200]}")
        except subprocess.TimeoutExpired:
            # Detached GUI app kept stderr open; close our pipe handle cleanly and proceed to KWin window verification!
            if proc.stderr is not None:
                try:
                    proc.stderr.close()
                except OSError:
                    pass

        # Playwright-style bounded settling check: verify whether an actual GUI window appeared for this file
        # and bring it to foreground when it opened behind Yaver (e.g. new tab in an existing browser).
        opened_window: dict[str, Any] = {}
        window_verified = False
        handler_hints = self._default_handler_hints_for_path(target, chosen_app=chosen_app)
        if self._has_window_backend() and wait_window_s > 0:
            fname_low = target.name.casefold()
            stem_low = target.stem.casefold()
            before_keys = {(w[0], w[1], w[2]) for w in before_wins}
            deadline = time.monotonic() + float(wait_window_s)
            while time.monotonic() < deadline:
                after_wins = self._snapshot_all_window_keys()
                changed_wins = {w for w in after_wins if w not in before_keys}
                if chosen_app is not None:
                    app_matches = {(w["app_id"], w["pid"], w["title"]) for w in
                                   self._matching_windows(chosen_app["id"], chosen_app["program"])}
                    identifiers = {normalize_name(chosen_app["name"]), *(
                        normalize_name(part) for part in Path(chosen_app["id"]).stem.split("-") if len(part) >= 5
                    )}
                    scoped = app_matches | {
                        w for w in after_wins if w[1] == proc.pid or normalize_name(w[0]) in identifiers
                    }
                    before_pt = {(w[1], w[2]) for w in before_wins}
                    scoped_changed = {w for w in scoped if (w[1], w[2]) not in before_pt}
                else:
                    scoped = after_wins
                    scoped_changed = changed_wins
                exact = sorted(w for w in scoped if fname_low in w[2].casefold())
                new_exact = [w for w in exact if w in scoped_changed]
                matched = new_exact[0] if len(new_exact) == 1 else exact[0] if len(exact) == 1 else None
                if matched is None and not exact and len(stem_low) >= 4:
                    titled = [w for w in scoped_changed if stem_low in w[2].casefold()]
                    if len(titled) == 1:
                        matched = titled[0]
                if matched is None and handler_hints:
                    # A new tab or document in an already-running handler app may change its title
                    # to the HTML <title> rather than the filename.
                    candidates = [
                        w for w in scoped_changed
                        if "jarvis" not in str(w[0] or "").casefold()
                        and any(h in str(w[0] or "").casefold() or h in str(w[2] or "").casefold() for h in handler_hints)
                    ]
                    if len(candidates) == 1 and not exact:
                        cand_w = candidates[0]
                        opened_window = {"app_id": cand_w[0], "pid": cand_w[1], "title": cand_w[2]}
                        before_pids = {int(b[1] or 0) for b in before_wins if int(b[1] or 0) > 0}
                        if int(cand_w[1] or 0) not in before_pids:
                            self._record_jarvis_opened_window(
                                app_id=str(cand_w[0] or ""),
                                app_name=str(cand_w[0] or disp),
                                pid=int(cand_w[1] or 0),
                                title=str(cand_w[2] or ""),
                                source_tool="desktop.open_path",
                            )
                        break
                if matched:
                    opened_window = {"app_id": matched[0], "pid": matched[1], "title": matched[2]}
                    window_verified = True
                    # Track ONLY if this window's PID was NOT already open before open_path (never track existing user browser/terminal!)
                    before_pids = {int(b[1] or 0) for b in before_wins if int(b[1] or 0) > 0}
                    if matched in scoped_changed and int(matched[1] or 0) not in before_pids:
                        self._record_jarvis_opened_window(
                            app_id=str(matched[0] or ""),
                            app_name=str(matched[0] or disp),
                            pid=int(matched[1] or 0),
                            title=str(matched[2] or ""),
                            source_tool="desktop.open_path",
                        )
                    break
                time.sleep(0.15)
        fg_info = self._ensure_opened_window_foreground(opened_window) if opened_window else {}
        focus_verified = bool(fg_info.get("focus_verified"))
        opened_in_background = bool(fg_info.get("opened_in_background"))
        target_app_id = str(fg_info.get("target_app_id") or opened_window.get("app_id") or "")
        actual_focused = fg_info.get("actual_focused_window") or {}

        if window_verified and focus_verified:
            summary = f"Masaüstünde açıldı, pencere öne getirildi ve odak doğrulandı: {disp} ({opened_window.get('title') or target_app_id})"
        elif window_verified and opened_in_background:
            summary = (
                f"Masaüstünde açıldı ancak pencere arka planda kaldı: {disp} "
                f"({opened_window.get('title') or target_app_id}). Öne getirmek için `desktop_focus_app` veya `desktop_activate_window` kullan."
            )
        elif window_verified:
            summary = f"Masaüstünde açıldı ve penceresi doğrulandı: {disp} ({opened_window.get('title') or opened_window.get('app_id')})"
        else:
            summary = f"{app or 'Varsayılan uygulama'} için açma isteği gönderildi: {disp} (ancak ayrı bir GUI penceresi henüz bağımsız doğrulanamadı)"

        if shown:
            names = ", ".join(p.name for p in shown[:4]) + (f" (+{len(shown) - 4})" if len(shown) > 4 else "")
            summary = f"Dosyanın bulunduğu klasör gösterildi, dosya açılmadı: {names}. {summary}"
        if editor_missing:
            summary = f"Bu tür için kurulu bir düzenleyici bulunamadı; varsayılan görüntüleyici kullanıldı. {summary}"
        if window_verified and focus_verified:
            summary += " İstek yerel araçla karşılandı; ekran görüntüsü veya fiziksel girdi gerekmez."
        return {
            "ok": True,
            "verified": window_verified and not editor_missing,
            "purpose": purpose or "open",
            "revealed_files": [str(p) for p in shown],
            "launch_requested": True,
            "window_verified": window_verified,
            "focus_verified": focus_verified,
            "opened_in_background": opened_in_background,
            "target_app_id": target_app_id,
            "actual_focused_window": actual_focused,
            "opened_window": opened_window,
            "window_content_verified": False,
            "target_path": str(target),
            "summary": summary,
        }

    @staticmethod
    def _show_in_file_manager(files: list[Path]) -> bool:
        """Standard freedesktop FileManager1.ShowItems: the default file manager opens the folder, files selected."""
        uris = "[" + ", ".join("'" + p.as_uri() + "'" for p in files) + "]"
        try:
            return subprocess.run(
                ["/usr/bin/gdbus", "call", "--session", "--timeout", "6", "--dest", "org.freedesktop.FileManager1",
                 "--object-path", "/org/freedesktop/FileManager1",
                 "--method", "org.freedesktop.FileManager1.ShowItems", uris, ""],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=8.0, check=False,
            ).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def _editor_for(self, target: Path) -> tuple[str, bool]:
        """(app id, missing) for editing: keep the default handler unless it declares itself a Viewer."""
        import mimetypes
        from ..actions.desktop import ID
        mime = mimetypes.guess_type(target.name)[0] or "text/plain"
        try:
            out = subprocess.run(["/usr/bin/gio", "mime", mime], capture_output=True, text=True, timeout=1.5).stdout
            text_default = subprocess.run(["/usr/bin/gio", "mime", "text/plain"], capture_output=True, text=True,
                                          timeout=1.5).stdout
        except (OSError, subprocess.SubprocessError):
            return "", False
        ids = [i for i in dict.fromkeys(re.findall(r"[\w.+-]+\.desktop", out)) if ID.fullmatch(i)]
        if not ids:
            return "", False
        preferred = next(iter(re.findall(r"[\w.+-]+\.desktop", text_default)), "")

        def categories(app_id: str) -> set[str]:
            try:
                verified = self.desktop_registry.verify(self._fast_resolution(app_id)["target"])
                _, entry = self.desktop_registry._read(Path(verified["desktop"]))
            except (KeyError, OSError, ValueError, PolicyError):
                return set()  # not launchable through the verified registry
            return set() if entry.get("Terminal", "").casefold() == "true" else set(entry.get("Categories", "").split(";"))

        if "Viewer" not in categories(ids[0]):
            return "", False
        editing = {"TextEditor", "WordProcessor", "Spreadsheet", "Presentation", "RasterGraphics", "VectorGraphics",
                   "2DGraphics", "AudioVideoEditing"}
        capable = [i for i in ids[1:] if (c := categories(i)) & editing and "Viewer" not in c]
        # An editor made for this kind of content first; a text editor only edits text-based formats (SVG, HTML).
        special = [i for i in capable if "TextEditor" not in categories(i)]
        if mime.startswith("image/"):
            special = [i for i in special if categories(i) & {"RasterGraphics", "VectorGraphics", "2DGraphics"}]
        text = [i for i in capable if "TextEditor" in categories(i)]
        pick = special or ([preferred] if preferred in text else text)
        return (pick[0], False) if pick else ("", True)

    def _default_handler_hints_for_path(self, target: Path, *, chosen_app: dict[str, Any] | None = None) -> list[str]:
        """Resolve non-sensitive app_id hints for the default desktop handler of a file."""
        hints: list[str] = []
        if chosen_app is not None:
            for raw in (chosen_app.get("id", ""), chosen_app.get("program", ""), chosen_app.get("name", "")):
                tok = Path(str(raw or "")).stem.casefold().strip()
                if len(tok) >= 3 and tok not in hints:
                    hints.append(tok)
        try:
            import mimetypes
            mime = "inode/directory" if target.is_dir() else mimetypes.guess_type(target.name)[0]
            if mime and Path("/usr/bin/gio").is_file():
                out = subprocess.run(
                    ["/usr/bin/gio", "mime", mime],
                    capture_output=True, text=True, timeout=1.2,
                )
                for line in (out.stdout or "").splitlines():
                    low = line.casefold()
                    if ".desktop" in low:
                        m = re.search(r"([a-z0-9_.\-]+)\.desktop", low)
                        if m:
                            stem = m.group(1).split(".")[-1]
                            for cand in (m.group(1), stem):
                                if len(cand) >= 3 and cand not in hints:
                                    hints.append(cand)
                        break
        except Exception:
            pass
        return hints[:6]

    def _ensure_opened_window_foreground(
        self,
        opened_window: dict[str, Any],
        *,
        handler_hints: list[str] | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Detect if an opened target window stayed behind Yaver and safely activate it in foreground."""
        if self.desktop_backend is None:
            return {"focus_verified": False, "opened_in_background": False, "target_app_id": "", "actual_focused_window": {}}
        try:
            from ..safety_constitution import is_sensitive_or_financial_window
            fw = self.desktop_backend.focused_window(cancel_event=cancel_event, fresh=True)
            focused = fw.get("window") if (fw.get("ok") and isinstance(fw.get("window"), dict)) else {}
        except Exception:
            focused = {}
            is_sensitive_or_financial_window = None  # type: ignore[assignment]

        f_app = str(focused.get("app_id") or focused.get("wm_class") or "").strip()
        f_title = str(focused.get("title") or "").strip()
        f_low = f_app.casefold()
        target_app = str(opened_window.get("app_id") or "").strip()
        target_pid = opened_window.get("pid")
        target_wid = opened_window.get("window_id")
        hints = [h.casefold() for h in (handler_hints or []) if h]
        if target_app:
            hints.append(target_app.casefold())

        def _matches_target(app_str: str, pid_val: Any) -> bool:
            a_low = (app_str or "").casefold()
            if not a_low or "jarvis" in a_low:
                return False
            if target_pid and pid_val and int(pid_val) == int(target_pid):
                return True
            if target_app and (target_app.casefold() in a_low or a_low in target_app.casefold()):
                return True
            return any(h in a_low for h in hints)

        if _matches_target(f_app, focused.get("pid")):
            self.desktop_backend._last_target_app = f_app
            return {
                "focus_verified": True,
                "opened_in_background": False,
                "target_app_id": f_app,
                "actual_focused_window": focused,
            }

        # Never steal focus from a sensitive password/Polkit/banking dialog.
        if f_app and is_sensitive_or_financial_window is not None and is_sensitive_or_financial_window(f_title, f_app)[0]:
            return {
                "focus_verified": False,
                "opened_in_background": bool(opened_window),
                "target_app_id": target_app,
                "actual_focused_window": focused,
            }

        # Target opened behind Yaver (or another non-sensitive window) -> bring it cleanly to foreground!
        if opened_window and (target_wid is not None or target_pid or target_app):
            try:
                act = self.desktop_backend.activate_window(
                    window_id=target_wid,
                    pid=int(target_pid) if target_pid else None,
                    app_id=target_app,
                    cancel_event=cancel_event,
                )
                if act.get("ok") and act.get("verified"):
                    obs = act.get("observed_focused_window") if isinstance(act.get("observed_focused_window"), dict) else {}
                    resolved = str(obs.get("app_id") or obs.get("wm_class") or target_app).strip()
                    if resolved and "jarvis" not in resolved.casefold():
                        self.desktop_backend._last_target_app = resolved
                    return {
                        "focus_verified": True,
                        "opened_in_background": False,
                        "target_app_id": resolved or target_app,
                        "actual_focused_window": obs or focused,
                    }
            except Exception:
                pass
            return {
                "focus_verified": False,
                "opened_in_background": True,
                "target_app_id": target_app,
                "actual_focused_window": focused,
            }

        return {
            "focus_verified": False,
            "opened_in_background": bool("jarvis" in f_low and hints),
            "target_app_id": target_app,
            "actual_focused_window": focused,
        }

    def _file_handler_command(self, app: str, argument: str, *, url: bool):
        resolved = self._fast_resolution(app)
        if "target" not in resolved:
            raise PolicyError(f"{app} için kurulu uygulama kimliği belirsiz.")
        target = self.desktop_registry.verify(resolved["target"])
        _, entry = self.desktop_registry._read(Path(target["desktop"]))
        fields = r"%(?:u|U)" if url else r"%(?:f|F|u|U)"
        if (not re.search(r"(?:^|\s)" + fields + r"(?:\s|$)", entry.get("Exec", ""))
                or target.get("kind") in ("flatpak", "web")
                or (url and "WebBrowser" not in entry.get("Categories", "").split(";"))):
            raise PolicyError(f"{app} için bu hedef türünü destekleyen güvenli bir başlatıcı bulunamadı.")
        return target, [target["program"], *target.get("args", ()), argument]

    def open_url(self, url: str, *, browser: str = "", isolated: bool = False, cancel_event=None) -> dict[str, Any]:
        require_normal_user()
        from urllib.parse import urlsplit, parse_qsl
        import socket
        from ..network.ssrf import is_blocked_metadata_host, is_blocked_non_global_ip, parse_ip_any_form

        from .local_devices import named_loopback_url
        if local := named_loopback_url(url, self.named_loopback):
            # The user's own server on this computer, in the user's own browser. Yaver's fetchers still never go there.
            return self._launch_validated_url(local, browser=browser, isolated=isolated, cancel_event=cancel_event)
        try:
            validated = safe_url(url.strip())
        except ValueError as exc:
            msg = str(exc)
            try:
                lit, _ = parse_ip_any_form((urlsplit(url.strip()).hostname or "").strip("[]"))
            except ValueError:
                lit = None
            if lit is not None and is_blocked_non_global_ip(lit):
                msg += " Modem/yönlendirici gibi yerel bir cihaz için desktop_open_local_device kullan."
            raise PolicyError(msg) from None
        parsed = urlsplit(validated)
        host = (parsed.hostname or "").strip().lower()
        if not host or is_blocked_metadata_host(host):
            raise PolicyError("Bu adres güvenli bir genel web hedefine çözümlenmedi; tarayıcıda açılmadı.")
        # SSRF protection: ensure hostname resolves exclusively to public global IP addresses.
        # Do NOT block user-requested browser navigation with crawler robots.txt (e.g. youtube.com/results).
        try:
            addrs = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except OSError:
            addrs = []
        if addrs:
            for item in addrs:
                ip_obj, _ = parse_ip_any_form(item[4][0])
                if ip_obj is None or is_blocked_non_global_ip(ip_obj):
                    raise PolicyError("Yerel ağ veya özel IP adresine çözümlenen hedef tarayıcıda açılmaz. "
                                      "Modem/yönlendirici gibi yerel bir cihaz için desktop_open_local_device kullan.")
        return self._launch_validated_url(validated, browser=browser, isolated=isolated, cancel_event=cancel_event)

    def _show_opened(self, res: dict[str, Any], params: dict[str, Any], cancel_event) -> dict[str, Any]:
        """The model asked to work on the page it opens: give it the page now instead of three more calls."""
        if not params.get("capture_after") or params.get("isolated") or not (res.get("ok") and res.get("verified")):
            return res
        show = getattr(self.desktop_backend, "with_opened_page", None)
        try:
            return show(res, cancel_event=cancel_event) if callable(show) else res
        except Exception:
            return res  # the page is open; only its picture is missing

    def open_local_device(self, target: str = "gateway", *, browser: str = "", cancel_event=None) -> dict[str, Any]:
        """Open a user-approved local network device (router/modem admin page) in the user's normal browser.

        Yaver's own fetchers keep their SSRF protection. This path only hands an http(s) address to the user's
        browser, and only when the address is the current default gateway or a neighbour on a directly connected
        private subnet. Credentials are never accepted in the URL; the user types any password themselves.
        """
        require_normal_user()
        from .local_devices import resolve_local_device_url
        validated = resolve_local_device_url(target)
        result = self._launch_validated_url(validated, browser=browser, isolated=False, cancel_event=cancel_event,
                                            local_device=True)
        result["local_device_url"] = validated
        result["summary"] = (f"Yerel cihaz arayüzü normal tarayıcıda açıldı: {validated}. Parola istenirse kullanıcı "
                             "kendisi girer; Yaver parola yazmaz. Sayfayı okumak için önce desktop_get_app_state ile tarayıcı penceresinin "
                             "erişilebilirlik ağacını oku (ekran paylaşımı gerekmez). " + str(result.get("summary") or ""))[:900]
        return result

    def _launch_validated_url(self, validated: str, *, browser: str = "", isolated: bool = False, cancel_event=None,
                              local_device: bool = False) -> dict[str, Any]:
        from urllib.parse import urlsplit, parse_qsl
        parsed = urlsplit(validated)
        host = (parsed.hostname or "").strip().lower()
        if hasattr(self.desktop_backend, "expect_reading"):
            self.desktop_backend.expect_reading()
        before_wins = self._snapshot_all_window_keys() if self._has_window_backend() else set()
        profile = None
        if not isolated and " ".join(browser.casefold().replace("-", " ").replace("_", " ").split()) in _ANY_BROWSER:
            browser = ""  # a word for "the browser", not the name of one
        if not browser:
            opener = Path("/usr/bin/gio") if Path("/usr/bin/gio").is_file() else Path("/usr/bin/xdg-open")
            if not opener.is_file():
                raise PolicyError("Sistem bağlantı açıcı aracı bulunamadı.")
            cmd = [str(opener), "open", validated] if opener.name == "gio" else [str(opener), validated]
            target = None
        else:
            try:
                target, cmd = self._file_handler_command(browser, validated, url=True)
            except PolicyError as exc:
                # Never opened elsewhere silently: the user may have asked for this one for a reason (e.g. Tor).
                raise PolicyError(f"“{browser}” ile açılamadı: {exc} Kullanıcı belirli bir tarayıcı istemediyse "
                                  "`browser` alanını boş bırak; varsayılan tarayıcı açılır.") from exc
            if isolated:
                name = Path(target["program"]).name.casefold()
                if self._browser_profile_root is None or not name.startswith(
                    ("brave", "chromium", "google-chrome", "vivaldi", "microsoft-edge")
                ):
                    raise PolicyError("Bu tarayıcıda yalıtılmış pencere desteklenmiyor; kullanıcı mevcut tarayıcıyı açıkça seçebilir.")
                profile = self._browser_profile_root / Path(target["id"]).stem
                profile.mkdir(mode=0o700, parents=True, exist_ok=True)
                if profile.is_symlink():
                    raise PolicyError("Tarayıcı profil yolu doğrulanamadı.")
                cmd[1:1] = [
                    f"--user-data-dir={profile}", "--no-first-run", "--disable-sync",
                    "--force-renderer-accessibility", "--new-window",
                ]

        # The user's normal browser must start with the real desktop session (keyring choice, profile location):
        # a trimmed environment made Chromium browsers lose access to KWallet and every login.
        from ..desktop_session_env import accessible_command, desktop_launch_env, scoped_app_command
        # A cold-started browser exposes its page content through AT-SPI (process-scoped switches; the user's
        # profile is untouched). A browser that is already running keeps the mode it was started with.
        env = desktop_launch_env(accessible=True)
        if target and isolated and profile is not None:
            env["XDG_CONFIG_HOME"] = str(profile)
        cmd = scoped_app_command(accessible_command(cmd), str((target or {}).get("id") or "jarvis-open-url"))
        if cancel_event and cancel_event.is_set():
            raise PolicyError("Tarayıcı isteği iptal edildi.")
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=env, start_new_session=True)
        try:
            if proc.wait(timeout=0.35) != 0:
                raise PolicyError("Tarayıcı başlatıcısı sayfayı açamadı.")
        except subprocess.TimeoutExpired:
            pass

        # Verify browser window opened and reflects the requested host/query or newly updated title.
        host_base = host.removeprefix("www.").removeprefix("m.").split(".", 1)[0]
        title_hints: list[str] = [host_base] if len(host_base) >= 3 else []
        for _, qv in parse_qsl(parsed.query):
            for tok in re.split(r"[\s+_-]+", qv.strip()):
                if len(tok) >= 4:
                    title_hints.append(tok.casefold())
                    break
        matching_title = ""
        matching_key = ()
        matching_window: dict[str, Any] = {}
        window_verified = False
        loading: set[Any] = set()
        steady_title, steady_since = "", 0.0
        if self._has_window_backend():
            started = time.monotonic()
            deadline = started + 7.5
            while time.monotonic() < deadline and not (cancel_event and cancel_event.is_set()):
                if target and isolated and self.desktop_backend:
                    windows = self.desktop_backend.list_windows(limit=40, cancel_event=cancel_event).get("windows", [])
                elif target:
                    # KDE's task list names a browser window only "Brave"; KWin gives the page title this check needs.
                    # Without it every opened page waited out the full deadline and was reported as unverified.
                    lookup = dict(startup_wm_class=str(target.get("startupWmClass") or ""),
                                  app_name=str(target.get("name") or ""), cancel_event=cancel_event)
                    windows = (self._kwin_matching_windows(target["id"], target["program"], **lookup)
                               or self._matching_windows(target["id"], target["program"], **lookup))
                else:
                    windows = (self.desktop_backend.list_windows(limit=40, cancel_event=cancel_event).get("windows", [])
                               if self.desktop_backend else [])
                for window in windows:
                    if isolated and profile is not None:
                        import psutil
                        try:
                            if f"--user-data-dir={profile}" not in psutil.Process(window["pid"]).cmdline():
                                continue
                        except (psutil.Error, OSError):
                            continue
                    title = str(window.get("title") or "").strip()
                    t_low = title.casefold()
                    w_key = (
                        str(window.get("app_id") or window.get("wm_class") or "").casefold(),
                        int(window.get("pid") or 0),
                        title,
                    )
                    w_id = window.get("window_id") or w_key[:2]
                    # Another tab of the same site may have been in front: its title is there before the new page is
                    # (2026-12-22: "opened" after 0.2 s with the old tab's title, and typing was refused afterwards).
                    already = w_key in before_wins and w_id not in loading and time.monotonic() - started < 1.5
                    if any(h in t_low for h in title_hints) and not already:
                        matching_title, matching_key = title, w_key
                        matching_window = {
                            "app_id": str(window.get("app_id") or window.get("wm_class") or ""),
                            "pid": int(window.get("pid") or 0),
                            "title": title,
                            "window_id": window.get("window_id"),
                        }
                        window_verified = True
                        break
                    # A window that showed the empty new tab and now has a title shows our page, even when another
                    # tab had that same title before.
                    blank = bool(_BLANK_TAB_RE.match(title))
                    if blank and w_key not in before_wins:
                        loading.add(w_id)
                    # Opened with the default browser there is no target entry; then only a browser window can be the page.
                    # Without this every page that does not name its site in the title waited out the full deadline.
                    ours = target is not None or _BROWSER_APP_RE.search(w_key[0])
                    if title and ours and (w_key not in before_wins or (w_id in loading and not blank)):
                        matching_title, matching_key = title, w_key
                        matching_window = {
                            "app_id": str(window.get("app_id") or window.get("wm_class") or ""),
                            "pid": int(window.get("pid") or 0),
                            "title": title,
                            "window_id": window.get("window_id"),
                        }
                        window_verified = True
                if matching_title and any(h in matching_title.casefold() for h in title_hints):
                    break
                # Many pages never name their site in the title: a real title that stays put is the opened page.
                if matching_title != steady_title:
                    steady_title, steady_since = matching_title, time.monotonic()
                elif steady_title and not _BLANK_TAB_RE.match(steady_title) and time.monotonic() - steady_since >= 0.6:
                    break
                time.sleep(0.2)

        url_hints = [Path(str(target["program"])).stem.casefold()] if target else []
        if matching_window:
            before_pids = {int(b[1] or 0) for b in before_wins if int(b[1] or 0) > 0}
            m_pid = int(matching_window.get("pid") or 0)
            if m_pid > 0 and m_pid not in before_pids:
                self._record_jarvis_opened_window(
                    app_id=str(matching_window.get("app_id") or ""),
                    app_name=str((target or {}).get("name") or matching_window.get("app_id") or ""),
                    pid=m_pid,
                    window_id=matching_window.get("window_id"),
                    title=str(matching_window.get("title") or ""),
                    source_tool="desktop.open_url",
                )
        fg_info = self._ensure_opened_window_foreground(matching_window, handler_hints=url_hints, cancel_event=cancel_event)
        if hasattr(self.desktop_backend, "page_opened"):  # not proven to be in front: no tab counts as Yaver's
            self.desktop_backend.page_opened(
                matching_window.get("window_id") if window_verified and fg_info.get("focus_verified") else None,
                matching_title, parsed.netloc.rpartition("@")[2].partition(":")[0],
                # A title that was already there, or that changed in some window meanwhile, may be the user's own tab.
                proven=matching_window.get("window_id") in loading or (
                    matching_key not in before_wins and any(h in matching_title.casefold() for h in title_hints)))
        return {
            "ok": True,
            "verified": bool(window_verified),
            "page_verified": bool(matching_title and any(h in matching_title.casefold() for h in title_hints)),
            "window_verified": bool(window_verified),
            "focus_verified": bool(fg_info.get("focus_verified")),
            "opened_in_background": bool(fg_info.get("opened_in_background")),
            "target_app_id": str(fg_info.get("target_app_id") or matching_window.get("app_id") or ""),
            "launch_requested": True,
            "url": validated,
            "window_title": matching_title,
            "summary": (
                f"{browser or 'Tarayıcı'} penceresinde sayfa açıldı ve öne odaklandı: {matching_title} ({validated})"
                if (window_verified and fg_info.get("focus_verified"))
                else f"{browser or 'Tarayıcı'} penceresinde sayfa açıldı ve doğrulandı: {matching_title} ({validated})"
                if window_verified
                else f"{browser or 'Varsayılan tarayıcı'} için sayfa açma isteği gönderildi ({validated}); pencere başlığı henüz doğrulanamadı."
            ),
        }

    def register_capabilities(self, registry: CapabilityRegistry) -> None:
        def _root(ctx):
            return Path(str(ctx["workspace_root"])).resolve() if ctx and ctx.get("workspace_root") else None

        specs = [
            CapabilitySpec(
                name="desktop.discover_apps",
                title_tr="Kurulu uygulamaları keşfet",
                description_tr="XDG masaüstü girdilerinden kurulu uygulamaları listeler veya arar.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"query": {"type": "string", "maxLength": 120}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.discover_apps(p.get("query", "")),
                source="desktop",
            ),
            CapabilitySpec(
                name="desktop.is_running",
                title_tr="Uygulamanın çalışıp çalışmadığını denetle",
                description_tr="Belirtilen uygulamanın açık Wayland penceresi veya kullanıcı süreci olup olmadığını kontrol eder.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["app"],
                    "properties": {"app": {"type": "string", "minLength": 1, "maxLength": 120}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.is_running(p["app"]),
                source="desktop",
            ),
            CapabilitySpec(
                name="desktop.running_apps",
                title_tr="Çalışan uygulamaları listele",
                description_tr="Açık Wayland pencerelerini ve çalışan masaüstü uygulamalarını listeler.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.running_apps(),
                source="desktop",
            ),
            CapabilitySpec(
                name="desktop.launch_app",
                title_tr="Uygulama başlat ve doğrula",
                description_tr="Doğrulanmış XDG uygulamasını başlatır ve gerçekten açıldığını kontrol eder.",
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["app"],
                    "properties": {
                        "app": {"type": "string", "minLength": 1, "maxLength": 120},
                        "enable_a11y": {"type": "boolean"},
                        "wait_seconds": {"type": "number", "minimum": 0.5, "maximum": 15.0},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.launch_app(
                    p["app"],
                    enable_a11y=bool(p.get("enable_a11y", False)),
                    wait_seconds=float(p.get("wait_seconds", 3.5)),
                    cancel_event=h.cancel_event,
                ),
                source="desktop",
            ),
            CapabilitySpec(
                name="desktop.focus_app",
                title_tr="Uygulama penceresini öne getir",
                description_tr="Açık ve doğrulanmış Wayland penceresine odaklanır.",
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["app"],
                    "properties": {"app": {"type": "string", "minLength": 1, "maxLength": 120}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.focus_app(p["app"]),
                source="desktop",
            ),
            CapabilitySpec(
                name="desktop.close_app",
                title_tr="Uygulamayı güvenli kapat",
                description_tr="Tekil doğrulanmış Wayland penceresine normal kapatma isteği gönderir; kaydedilmemiş çalışma veya korunan sistem uygulaması tespit edilirse kapatmaz (zorla öldürmez).",
                category="desktop",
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
                handler=lambda p, ctx, h: self.close_app(p["app"]),
                source="desktop",
            ),
            CapabilitySpec(
                name="desktop.list_opened_windows",
                title_tr="Yaver’in açtığı pencereleri listele",
                description_tr="Bu oturumda yalnızca Yaver tarafından açılan ve hâlâ çalışan pencereleri/yardımcı süreçleri listeler.",
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.list_opened_windows(),
                source="desktop",
            ),
            CapabilitySpec(
                name="desktop.close_opened_windows",
                title_tr="Yalnız Yaver’in açtığı geçici pencereleri kapat",
                description_tr="Bu oturumda yalnızca Yaver’in yeni başlattığı yardımcı pencereleri nazikçe kapatır; kullanıcının önceden açık olan pencerelerine asla dokunmaz.",
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {"app": {"type": "string", "maxLength": 120}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.close_opened_windows(app=str(p.get("app", ""))),
                source="desktop",
            ),
            CapabilitySpec(
                name="desktop.restart_app",
                title_tr="Uygulamayı güvenli yeniden başlat",
                description_tr="Normal kapanışı doğrular ve aynı uygulamayı yeniden açar. Veri kaybı riski veya belirsiz hedefte durur.",
                category="desktop",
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
                handler=lambda p, ctx, h: self.restart_app(p["app"], cancel_event=h.cancel_event),
                source="desktop",
            ),
            CapabilitySpec(
                name="desktop.open_path",
                title_tr="Dosya veya klasör aç",
                description_tr="Dosya veya klasörü doğrulanmış uygulamayla açar. purpose kullanıcının istediği nesneyi seçer: location=dosyanın yolu, konumu veya klasörü (dosya açılmaz, klasöründe seçili gösterilir), view=içeriği görüntüle, edit=düzenleyicide aç, open=varsayılan uygulama. Tek Python dosyasını veya ona işaret eden güvenli .desktop başlatıcısını özel, ağsız Wayland penceresinde açar. Pencere açıklığı işlev testi sayılmaz.",
                category="desktop",
                timeout_s=20,
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 400},
                        "purpose": {"type": "string", "enum": ["open", "view", "edit", "location"]},
                        "paths": {"type": "array", "maxItems": 40, "items": {"type": "string", "maxLength": 400},
                                  "description": "Yalnız location: aynı klasörde birlikte seçilecek diğer dosyalar (tek çağrı yeter)."},
                        "app": {"type": "string", "maxLength": 120},
                        "relaunch": {"type": "boolean", "description": "Üretilen Python uygulamasının açık örneğini veriyi koruyarak kapatıp yeniden başlatır."},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.open_path(
                    p["path"], root_override=_root(ctx), app=p.get("app", ""),
                    relaunch=bool(p.get("relaunch", False)), purpose=p.get("purpose", ""), paths=p.get("paths"),
                    cancel_event=h.cancel_event,
                ),
                source="desktop",
            ),
            CapabilitySpec(
                name="desktop.open_url",
                title_tr="Doğrulanmış HTTPS bağlantısı aç",
                description_tr="Genel HTTPS sayfasını kullanıcının normal tarayıcı oturumunda açar (açıksa mevcut pencerede yeni sekme, kapalıysa masaüstü oturumuyla doğal başlatma; giriş yapılmış hesaplar korunur) ve pencere başlığını denetler. isolated=true hesapsız, boş bir yalıtılmış profil açar: yalnız kullanıcı hesabı gerektirmeyen arka plan incelemesi için; siteye giriş, forum/sosyal medya taslağı veya kullanıcının hesabıyla yapılan işlerde ASLA kullanma.",
                category="desktop",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["url"],
                    "properties": {
                        "url": {"type": "string", "minLength": 8, "maxLength": 500},
                        "browser": {"type": "string", "maxLength": 120},
                        "isolated": {"type": "boolean"},
                        "capture_after": {"type": "boolean", "description": "Sayfada iş yapacak veya onu okuyacaksan true: ekran yanıtta gelir."},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._show_opened(self.open_url(
                    p["url"], browser=p.get("browser", ""), isolated=bool(p.get("isolated", False)), cancel_event=h.cancel_event,
                ), p, h.cancel_event),
                source="desktop",
            ),
            CapabilitySpec(
                name="desktop.cursor_context",
                title_tr="Fiziksel fare imleci konumu ve altındaki öğeyi oku",
                description_tr=(
                    "KDE Wayland üzerinde fiziksel fare imlecinin (x, y) koordinatını, altındaki pencereyi, "
                    "mümkünse erişilebilirlik (AT-SPI) öğesini ve ekran paylaşımı zaten açıksa imleç çevresindeki "
                    "320x200 küçük bölge özetini salt-okunur okur. Fiziksel girdi göndermez ve yeni Portal izni açmaz."
                ),
                category="desktop",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "include_crop": {
                            "type": "boolean",
                            "description": "Ekran paylaşımı zaten açıksa imleç çevresinden 320x200 küçük kırpım ve yerel OCR özeti ekle.",
                        },
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: (
                    self.desktop_backend._veil_titles(self.desktop_backend.get_cursor_context(
                        include_crop=bool(p.get("include_crop", True)),
                        cancel_event=h.cancel_event,
                    ))
                    if self.desktop_backend is not None
                    else {
                        "ok": False,
                        "verified": False,
                        "error": "Masaüstü arka ucu kullanılamıyor.",
                        "summary": "Masaüstü arka ucu kullanılamıyor.",
                    }
                ),
                source="desktop",
            ),
            CapabilitySpec(
                name="desktop.open_local_device",
                title_tr="Modem/yönlendirici gibi yerel cihaz arayüzünü normal tarayıcıda aç",
                description_tr=(
                    "Kullanıcının istediği yerel ağ cihazının (varsayılan ağ geçidi veya doğrudan bağlı ağda görülen "
                    "cihaz) yönetim sayfasını kullanıcının normal tarayıcısında açar. target='gateway' ya da "
                    "'http://192.168.1.1' gibi IP adresi ver. Yaver'in kendi indiricileri yerel adreslere gitmez; "
                    "sayfayı açtıktan sonra ekran/erişilebilirlik araçlarıyla oku. Parola isteyen alanı doldurma, "
                    "kullanıcıya bırak; ayar değiştirmeden önce ayrıca onay al."
                ),
                category="desktop",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "maxLength": 240},
                        "browser": {"type": "string", "maxLength": 120},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.open_local_device(
                    str(p.get("target", "gateway")), browser=str(p.get("browser", "")), cancel_event=h.cancel_event,
                ),
                source="desktop",
            ),
        ]
        if self.generated_apps is not None:
            specs.append(CapabilitySpec(
                name="desktop.stop_generated_app",
                title_tr="Yalıtılmış uygulamayı kapat ve veriyi kaydet",
                description_tr="Yalnız Yaver'in bu Python uygulaması için başlattığı oturumu kapatır ve özel çalışma verisini kaydeder.",
                category="desktop", risk=RiskLevel.LOW, read_only=False, reversible=True,
                requires_approval_in_root=False,
                input_schema={"type": "object", "required": ["path"], "properties": {
                    "path": {"type": "string", "minLength": 1, "maxLength": 400},
                }, "additionalProperties": False},
                handler=lambda p, ctx, h: self.generated_apps.stop(p["path"], root=_root(ctx), cancel_event=h.cancel_event),
                source="desktop",
            ))
        for spec in specs:
            registry.register(spec, replace=True)
