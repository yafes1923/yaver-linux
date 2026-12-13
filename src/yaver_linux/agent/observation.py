"""Unified, privacy-respecting System & Screen Observation Layer for general-purpose awareness.

Combines on-demand, token-budgeted observations across:
1. Active window & previous relevant non-Yaver foreground window (native KWin stacking order via
   DesktopBackendAdapter, incl. terminal TTY/CWD/command) so contextual requests ("bu hata ne",
   "burdan nasıl devam edicem", "şunu düzelt") target the user's real application even while Yaver has focus.
2. Semantic accessibility tree of the relevant target app (AT-SPI, bounded).
3. Authorized on-demand screenshot with capture timestamp, age, and window-fingerprint stale detection
   (ONLY when user-authorized ScreenShareSession or explicit controlled image is supplied — NEVER silent capture!).
4. Active isolated browser URL/ARIA summary.
5. System telemetry, failed systemd units, and recent error context (when relevant).
6. Recent Yaver task actions, artifacts, and failures (for contextual follow-ups).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import time
from typing import Any

from .contracts import TrustBoundary, UntrustedContent
from .mcp_client import redact_mcp_text


def _is_jarvis_window(win: dict[str, Any]) -> bool:
    app_id = str(win.get("app_id") or win.get("wm_class") or "").casefold()
    title = str(win.get("title") or "").casefold()
    return ("yaver" in app_id) or (title.startswith("yaver linux"))


def compute_window_fingerprint(win: dict[str, Any]) -> str:
    if not win:
        return ""
    geom = win.get("geometry") or win.get("bounds") or {}
    geom_sig = (
        f"{geom.get('x', '')},{geom.get('y', '')},{geom.get('width', '')}x{geom.get('height', '')}"
        if isinstance(geom, dict) else str(geom or "")
    )
    disp_sig = f"{win.get('output', '') or win.get('display', '')}@{win.get('scale', '')}"
    raw = f"{win.get('window_id', '')}|{win.get('pid', '')}|{win.get('app_id', '')}|{win.get('title', '')}|{geom_sig}|{disp_sig}"
    return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]


@dataclass
class EnvironmentObservation:
    timestamp_mono: float
    focused_window: dict[str, Any] = field(default_factory=dict)
    target_external_window: dict[str, Any] = field(default_factory=dict)
    open_windows: list[dict[str, Any]] = field(default_factory=list)
    terminal_windows: list[dict[str, Any]] = field(default_factory=list)
    atspi_summary: str = ""
    browser_state: dict[str, Any] = field(default_factory=dict)
    system_summary: dict[str, Any] = field(default_factory=dict)
    recent_actions: dict[str, Any] = field(default_factory=dict)
    image_data_url: str = ""
    image_source: str = ""
    screenshot_captured_at: float = 0.0
    window_fingerprint: str = ""
    screen_sharing_active: bool = False
    duration_ms: int = 0
    # Structured observation metadata for stale-coordinate / layout-change detection
    observation_epoch: int = 0
    window_geometry: dict[str, Any] = field(default_factory=dict)
    coordinate_system: str = "logical_wayland"
    display_identity: str = ""
    active_workspace: str = ""
    atspi_ref_valid: bool = False
    observation_provenance: list[str] = field(default_factory=list)
    authorization_state: dict[str, Any] = field(default_factory=dict)
    invalidated: bool = False
    invalidation_reason: str = ""

    @property
    def screenshot_age_s(self) -> float:
        if not self.image_data_url or not self.screenshot_captured_at:
            return -1.0
        return round(max(0.0, time.monotonic() - self.screenshot_captured_at), 2)

    def invalidate(self, reason: str = "state_changed") -> None:
        self.invalidated = True
        self.invalidation_reason = str(reason or "state_changed")
        self.atspi_ref_valid = False

    def is_stale_compared_to(
        self,
        current_window: dict[str, Any],
        *,
        max_age_s: float = 20.0,
        current_epoch: int | None = None,
    ) -> bool:
        if self.invalidated:
            return True
        if current_epoch is not None and current_epoch != self.observation_epoch:
            return True
        if (time.monotonic() - self.timestamp_mono) > max_age_s:
            return True
        if self.image_data_url and self.screenshot_age_s > max_age_s:
            return True
        if self.window_fingerprint and current_window:
            return compute_window_fingerprint(current_window) != self.window_fingerprint
        return False

    def to_model_context(self, *, max_chars: int = 5500) -> str:
        """Render a compact, secret-redacted, untrusted-data-delimited JSON context block for model reasoning."""
        payload: dict[str, Any] = {
            "observation_metadata": {
                "epoch": self.observation_epoch,
                "coordinate_system": self.coordinate_system,
                "display_identity": self.display_identity,
                "active_workspace": self.active_workspace,
                "window_geometry": self.window_geometry,
                "window_fingerprint": self.window_fingerprint,
                "atspi_ref_valid": self.atspi_ref_valid,
                "provenance": list(self.observation_provenance),
                "authorization_state": dict(self.authorization_state),
                "invalidated": self.invalidated,
            }
        }
        if self.focused_window:
            payload["focused_window"] = {
                "title": redact_mcp_text(str(self.focused_window.get("title") or ""))[:140],
                "app_id": str(self.focused_window.get("app_id") or self.focused_window.get("wm_class") or "")[:80],
                "window_id": self.focused_window.get("window_id"),
                "pid": self.focused_window.get("pid"),
                "is_jarvis": _is_jarvis_window(self.focused_window),
                "terminal_cwd": redact_mcp_text(str(self.focused_window.get("terminal_cwd") or ""))[:140],
                "terminal_command": redact_mcp_text(str(self.focused_window.get("terminal_command") or ""))[:100],
            }
        if self.target_external_window:
            payload["relevant_external_window"] = {
                "title": redact_mcp_text(str(self.target_external_window.get("title") or ""))[:140],
                "app_id": str(self.target_external_window.get("app_id") or self.target_external_window.get("wm_class") or "")[:80],
                "window_id": self.target_external_window.get("window_id"),
                "pid": self.target_external_window.get("pid"),
                "terminal_cwd": redact_mcp_text(str(self.target_external_window.get("terminal_cwd") or ""))[:140],
                "terminal_command": redact_mcp_text(str(self.target_external_window.get("terminal_command") or ""))[:100],
            }
        if self.terminal_windows:
            payload["terminal_contexts"] = [
                {
                    "title": redact_mcp_text(str(w.get("title") or ""))[:100],
                    "pid": w.get("pid"),
                    "cwd": redact_mcp_text(str(w.get("terminal_cwd") or ""))[:140],
                    "command": redact_mcp_text(str(w.get("terminal_command") or ""))[:100],
                }
                for w in self.terminal_windows[:4]
            ]
        if self.open_windows:
            payload["open_windows"] = [
                {
                    "title": redact_mcp_text(str(w.get("title") or ""))[:100],
                    "app_id": str(w.get("app_id") or w.get("wm_class") or "")[:60],
                    "window_id": w.get("window_id"),
                    "focused": bool(w.get("focused")),
                    "minimized": bool(w.get("minimized") or w.get("hidden")),
                    "pid": w.get("pid"),
                }
                for w in self.open_windows[:12]
            ]
        if self.atspi_summary:
            payload["target_ui_atspi"] = redact_mcp_text(self.atspi_summary)[:1600]
        if self.browser_state:
            payload["isolated_browser"] = self.browser_state
        if self.system_summary:
            payload["system_state"] = self.system_summary
        if self.recent_actions:
            payload["recent_jarvis_context"] = self.recent_actions
        payload["screen_sharing_active"] = self.screen_sharing_active
        payload["screenshot_attached"] = bool(self.image_data_url)
        if self.image_source:
            payload["screenshot_source"] = self.image_source
            payload["screenshot_age_s"] = self.screenshot_age_s

        raw = json.dumps(payload, ensure_ascii=False)
        wrapped = UntrustedContent.wrap(
            TrustBoundary.SCREEN_CONTENT,
            raw,
            origin_label="unified_observation",
            max_chars=max_chars,
        )
        return wrapped.text


class UnifiedObserver:
    """Builds targeted, low-overhead EnvironmentObservation snapshots with external-window tracking and stale invalidation."""

    def __init__(
        self,
        *,
        desktop_backend=None,
        atspi_bridge=None,
        browser_service=None,
        system_ops=None,
        portal_session=None,
        portal_input=None,
        media_service=None,
    ) -> None:
        self.desktop_backend = desktop_backend
        self.atspi_bridge = atspi_bridge
        self.browser_service = browser_service
        self.system_ops = system_ops
        self.portal_session = portal_session
        self.portal_input = portal_input
        self.media_service = media_service
        self._last_external_window: dict[str, Any] = {}
        self._last_observation: EnvironmentObservation | None = None
        self._last_obs_flags: tuple[bool, bool, bool, bool] | None = None
        self._epoch: int = 0
        self.repeated_observations_avoided: int = 0

    def capture(self, *, include_atspi: bool = False, include_mpris: bool = False):
        """Lightweight process/AT-SPI/MPRIS pre/post snapshot (unifies legacy DesktopObserver.capture)."""
        import os as _os
        import psutil as _psutil
        from .hybrid_loop import ObservationSnapshot

        uid = _os.getuid()
        apps: dict[str, list[int]] = {}
        for p in _psutil.process_iter(["pid", "name", "uids"]):
            try:
                inf = p.info
                if inf.get("uids") and inf["uids"].real == uid:
                    nm = str(inf.get("name") or "").casefold()
                    if nm:
                        apps.setdefault(nm, []).append(int(inf["pid"]))
            except (_psutil.Error, OSError):
                continue

        atspi_names: tuple[str, ...] = ()
        if include_atspi and self.atspi_bridge is not None:
            try:
                atspi_names = tuple(sorted({a["name"] for a in self.atspi_bridge.list_applications()}))
            except Exception:
                atspi_names = ()

        mpris: tuple[str, ...] = ()
        if include_mpris and self.media_service is not None:
            try:
                mpris = tuple(self.media_service._list_player_services())
            except Exception:
                mpris = ()

        return ObservationSnapshot(
            timestamp_mono=time.monotonic(),
            user_app_pids={k: tuple(sorted(v)) for k, v in apps.items()},
            atspi_app_names=atspi_names,
            mpris_players=mpris,
        )

    @property
    def current_epoch(self) -> int:
        return self._epoch

    def invalidate(self, reason: str = "action_mutation") -> int:
        """Invalidate cached observations & stale coordinate/AT-SPI snapshots after any state-changing action."""
        self._epoch += 1
        if self._last_observation is not None:
            self._last_observation.invalidate(reason)
        self._last_obs_flags = None
        return self._epoch

    def observe(
        self,
        *,
        include_windows: bool = True,
        include_atspi: bool = False,
        include_browser: bool = True,
        include_system: bool = False,
        recent_context: dict[str, Any] | None = None,
        supplied_image_data_url: str = "",
        supplied_image_source: str = "",
        allow_authorized_portal_capture: bool = False,
        force_fresh: bool = False,
        reuse_window_s: float = 1.2,
        cancel_event=None,
    ) -> EnvironmentObservation:
        import os as _os
        t0 = time.monotonic()
        flags = (bool(include_windows), bool(include_atspi), bool(include_browser), bool(include_system))

        # Avoid duplicate KWin/AT-SPI roundtrips within reuse_window_s ONLY when no mutation
        # AND no external authorization/display/window-focus change occurred.
        cur_screen_active = bool(self.portal_session and getattr(self.portal_session, "active", False))
        cur_portal_input_active = bool(self.portal_input and getattr(self.portal_input, "active", False))
        cur_display = _os.environ.get("WAYLAND_DISPLAY") or _os.environ.get("DISPLAY") or "offscreen"
        if (
            not force_fresh
            and not include_atspi
            and not supplied_image_data_url
            and not allow_authorized_portal_capture
            and self._last_observation is not None
            and not self._last_observation.invalidated
            and self._last_observation.observation_epoch == self._epoch
            and self._last_obs_flags == flags
            and self._last_observation.display_identity == cur_display
            and self._last_observation.authorization_state.get("screen_sharing_active") == cur_screen_active
            and self._last_observation.authorization_state.get("portal_input_active") == cur_portal_input_active
            and (t0 - self._last_observation.timestamp_mono) <= max(0.0, float(reuse_window_s))
        ):
            # Lightweight active-window sanity check if window_bridge is loaded (detects external focus changes!)
            external_focus_changed = False
            wb = getattr(self.desktop_backend, "window_bridge", None) if self.desktop_backend is not None else None
            if wb is not None and callable(getattr(wb, "active_window_signature", None)):
                try:
                    sig_now = wb.active_window_signature()
                    prev_sig = getattr(self, "_last_bridge_focus_sig", "")
                    if sig_now and prev_sig and sig_now != prev_sig:
                        external_focus_changed = True
                        self.invalidate("external_window_focus_changed")
                except Exception:
                    pass
            if not external_focus_changed:
                self.repeated_observations_avoided += 1
                return self._last_observation

        obs = EnvironmentObservation(
            timestamp_mono=t0,
            observation_epoch=self._epoch,
            coordinate_system="logical_wayland" if _os.environ.get("WAYLAND_DISPLAY") else "x11_logical",
            display_identity=_os.environ.get("WAYLAND_DISPLAY") or _os.environ.get("DISPLAY") or "offscreen",
            active_workspace=str((recent_context or {}).get("workspace_root") or ""),
        )
        obs.screen_sharing_active = bool(self.portal_session and getattr(self.portal_session, "active", False))
        portal_in_active = bool(self.portal_input and getattr(self.portal_input, "active", False))
        obs.authorization_state = {
            "screen_sharing_active": obs.screen_sharing_active,
            "portal_input_active": portal_in_active,
        }

        # 1. Focused, open, terminal, and most-recent non-Yaver external window (native KWin ~37-50 ms)
        if include_windows and self.desktop_backend is not None:
            try:
                lw = self.desktop_backend.list_windows(limit=15, cancel_event=cancel_event)
                if lw.get("ok"):
                    obs.observation_provenance.append(f"windows:{lw.get('backend', 'kwin')}")
                    wins = lw.get("windows") or []
                    obs.open_windows = wins
                    focused = next((w for w in wins if w.get("focused")), None)
                    if focused:
                        obs.focused_window = focused
                    # Distinguish Yaver itself from the external app the user is referring to!
                    if focused and not _is_jarvis_window(focused):
                        obs.target_external_window = focused
                        self._last_external_window = dict(focused)
                    else:
                        # Pick the topmost non-Yaver window (KWin returns stacking/MRU order)
                        non_jarvis = [w for w in wins if not _is_jarvis_window(w) and not w.get("hidden") and not w.get("minimized")]
                        if not non_jarvis:
                            non_jarvis = [w for w in wins if not _is_jarvis_window(w)]
                        if non_jarvis:
                            # Prefer previously tracked external window if still open, else first non-Yaver window
                            prev_id = self._last_external_window.get("window_id")
                            matched_prev = next((w for w in non_jarvis if prev_id and w.get("window_id") == prev_id), None)
                            obs.target_external_window = matched_prev or non_jarvis[0]
                            self._last_external_window = dict(obs.target_external_window)
                    obs.terminal_windows = [
                        w for w in wins
                        if w.get("terminal_cwd") or w.get("terminal_command")
                        or any(t in str(w.get("app_id") or "").casefold() for t in ("konsole", "kitty", "alacritty", "wezterm", "foot", "gnome-terminal"))
                    ][:4]
            except Exception:
                pass
            if not obs.focused_window:
                try:
                    fw = self.desktop_backend.focused_window(cancel_event=cancel_event)
                    if fw.get("ok") and fw.get("window"):
                        obs.observation_provenance.append(f"focused:{fw.get('backend', 'kwin')}")
                        obs.focused_window = fw["window"]
                        if not _is_jarvis_window(obs.focused_window):
                            obs.target_external_window = obs.focused_window
                            self._last_external_window = dict(obs.focused_window)
                except Exception:
                    pass

        primary_win = obs.target_external_window or obs.focused_window
        obs.window_fingerprint = compute_window_fingerprint(primary_win)
        if isinstance(primary_win, dict):
            geom = primary_win.get("geometry") or primary_win.get("bounds")
            if isinstance(geom, dict):
                obs.window_geometry = dict(geom)
            elif any(k in primary_win for k in ("x", "y", "width", "height")):
                obs.window_geometry = {
                    k: primary_win[k] for k in ("x", "y", "width", "height") if k in primary_win
                }
            if primary_win.get("workspace") or primary_win.get("desktop"):
                obs.active_workspace = str(primary_win.get("workspace") or primary_win.get("desktop"))

        # 2. Optional bounded AT-SPI snapshot for the relevant external target app (NOT Yaver itself!)
        from ..safety_constitution import is_sensitive_or_financial_window
        target_for_atspi = obs.target_external_window or obs.focused_window
        focused_sens, _ = is_sensitive_or_financial_window(
            str((obs.focused_window or {}).get("title") or ""),
            f"{(obs.focused_window or {}).get('app_id') or ''} {(obs.focused_window or {}).get('wm_class') or ''}",
        )
        target_sens, _ = is_sensitive_or_financial_window(
            str((target_for_atspi or {}).get("title") or ""),
            f"{(target_for_atspi or {}).get('app_id') or ''} {(target_for_atspi or {}).get('wm_class') or ''}",
        )
        if include_atspi and target_for_atspi and not _is_jarvis_window(target_for_atspi):
            if target_sens:
                obs.atspi_summary = "[GİZLİLİK: Hassas kimlik/parola/ödeme penceresi arayüz ağacı güvenlik anayasası gereği okunmadı]"
                obs.atspi_ref_valid = False
            else:
                pid = target_for_atspi.get("pid")
                if self.desktop_backend is not None:
                    try:
                        st = self.desktop_backend.get_app_state(
                            pid=int(pid) if pid else None,
                            include_screenshot=False,
                            cancel_event=cancel_event,
                        )
                        if st.get("ok"):
                            obs.atspi_summary = str(st.get("summary") or "")[:1600]
                            obs.atspi_ref_valid = bool(st.get("snapshot_id") or obs.atspi_summary)
                            obs.observation_provenance.append(f"atspi:{st.get('backend', 'mcp')}")
                    except Exception:
                        pass

        # 3. Active isolated browser state (only if already open — never spawns Chromium unnecessarily!)
        if include_browser and self.browser_service is not None and getattr(self.browser_service, "session_active", False):
            try:
                tabs = self.browser_service.manage_tabs("list", cancel_event=cancel_event)
                if tabs.get("ok"):
                    obs.browser_state = {"active_backend": self.browser_service.active_backend, "tabs": tabs.get("tabs", [])[:6]}
                    obs.observation_provenance.append(f"browser:{self.browser_service.active_backend}")
            except Exception:
                pass

        # 4. Lightweight system snapshot when troubleshooting is relevant
        if include_system and self.system_ops is not None:
            try:
                failed = self.system_ops.inspect_failed_services(include_user=True, cancel_event=cancel_event)
                obs.system_summary = {
                    "failed_system_services": (failed.get("system_failed") or [])[:10],
                    "failed_user_services": (failed.get("user_failed") or [])[:10],
                }
                obs.observation_provenance.append("system:systemd")
            except Exception:
                pass

        # 5. Recent Yaver task actions / artifacts / failures
        if recent_context:
            obs.recent_actions = {
                k: v for k, v in recent_context.items()
                if k in (
                    "last_file", "last_dir", "last_app", "last_outcome_summary",
                    "last_outcome_state", "last_outcome_error", "last_request",
                    "last_external_window_title", "last_external_app_id",
                )
                and v
            }

        # 6. On-demand screenshot (strictly authorized — NEVER silent capture, NEVER on sensitive auth/payment windows!)
        if supplied_image_data_url:
            obs.image_data_url = supplied_image_data_url
            obs.image_source = supplied_image_source or "supplied_frame"
            obs.screenshot_captured_at = time.monotonic()
            obs.observation_provenance.append(f"vision:{obs.image_source}")
        elif allow_authorized_portal_capture and obs.screen_sharing_active and self.portal_session is not None and not (focused_sens or target_sens):
            try:
                from ..actions.portal import prepare_vision_png
                raw_png = self.portal_session.capture(target=None)
                obs.image_data_url = prepare_vision_png(raw_png)["data_url"]
                obs.image_source = "authorized_screencast_portal"
                obs.screenshot_captured_at = time.monotonic()
                obs.observation_provenance.append("vision:authorized_screencast_portal")
            except Exception:
                pass

        obs.duration_ms = int(round((time.monotonic() - t0) * 1000))
        self._last_observation = obs
        self._last_obs_flags = flags
        if self.desktop_backend is not None and hasattr(self.desktop_backend, "record_observed_window"):
            try:
                self.desktop_backend.record_observed_window(obs.observation_epoch, obs.window_fingerprint)
            except Exception:
                pass
        return obs
