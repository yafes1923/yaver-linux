"""Headless, lightweight continuous Muhafız protection daemon (`yaver --guardian-daemon`).

Keeps real-time inotify/fanotify protection, Downloads/ransomware checks, self-integrity tamper
detection, periodic security scans, and automatic threat-feed updates running even while the
Yaver GUI is closed — and starts automatically at login via `systemd --user` (`yaver-muhafiz.service`).

Resource & coordination invariants:
- No Qt/QML GUI, no audio/ONNX workers, no AI providers -> ~20–25 MiB RSS, <0.1% idle CPU, 0 AI quota.
- Coordinates with Yaver GUI via non-blocking `flock` (`guardian-realtime.lock`) so watchers and
  notifications are NEVER duplicated when the GUI is open.
- Works offline with the last verified threat database; catches up missed updates automatically.
"""
from __future__ import annotations
from ..paths import project_root as _yaver_root

from datetime import datetime, timezone
import fcntl
import gc
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import signal
import subprocess
import time
from typing import Any

SERVICE_NAME = "yaver-muhafiz.service"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _user_systemd_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"


def daemon_lock_path(runtime_dir: Path) -> Path:
    base = Path(runtime_dir)
    if base.name == "actions":
        base = base.parent
    return base / "guardian-realtime.lock"


def daemon_heartbeat_path(runtime_dir: Path) -> Path:
    base = Path(runtime_dir).resolve()
    if base.name == "actions":
        base = base.parent
    xdg_rt = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_rt and Path(xdg_rt).is_dir():
        tag = hashlib.sha256(str(base).encode("utf-8")).hexdigest()[:12]
        return Path(xdg_rt) / "yaver-muhafiz" / f"daemon-{tag}.json"
    return base / "guardian-daemon.json"


def _legacy_heartbeat_path(runtime_dir: Path) -> Path:
    base = Path(runtime_dir)
    if base.name == "actions":
        base = base.parent
    return base / "guardian-daemon.json"


def is_daemon_holding_lock(runtime_dir: Path) -> bool:
    """True when another process (e.g. `yaver-muhafiz.service`) currently holds the realtime lock."""
    lp = daemon_lock_path(runtime_dir)
    if not lp.exists():
        return False
    fd = -1
    try:
        fd = os.open(lp, os.O_RDWR | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        except BlockingIOError:
            return True
    except OSError:
        return False
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


def read_daemon_heartbeat(runtime_dir: Path) -> dict[str, Any]:
    for hp in (daemon_heartbeat_path(runtime_dir), _legacy_heartbeat_path(runtime_dir)):
        if not hp.is_file():
            continue
        try:
            data = json.loads(hp.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                pid = int(data.get("pid") or 0)
                if pid > 1 and os.path.exists(f"/proc/{pid}"):
                    data["alive"] = True
                    return data
        except (OSError, ValueError):
            continue
    return {}


def daemon_service_status(runtime_dir: Path) -> dict[str, Any]:
    """Report honest status of user-level continuous Guardian service (`yaver-muhafiz.service`)."""
    unit_file = _user_systemd_dir() / SERVICE_NAME
    # The single user unit protects one profile: the one its ExecStart names. Another profile must not report it.
    installed = unit_file.is_file() and daemon_unit_profile(unit_file) == _profile_base(runtime_dir)
    enabled = False
    active = False
    if shutil.which("systemctl") and installed:
        try:
            r_en = subprocess.run(["systemctl", "--user", "is-enabled", SERVICE_NAME],
                                  capture_output=True, text=True, timeout=3, check=False)
            enabled = r_en.returncode == 0
            r_ac = subprocess.run(["systemctl", "--user", "is-active", SERVICE_NAME],
                                  capture_output=True, text=True, timeout=3, check=False)
            active = r_ac.returncode == 0
        except (OSError, subprocess.SubprocessError):
            pass
    hb = read_daemon_heartbeat(runtime_dir)
    lock_held = is_daemon_holding_lock(runtime_dir)
    running = bool(active or (lock_held and hb.get("alive")))
    return {
        "installed": installed,
        "enabled": enabled,
        "active": running,
        "pid": int(hb.get("pid") or 0) if running else 0,
        "heartbeat": hb if running else {},
        "label_tr": (
            "Kesintisiz arka plan koruması etkin (Yaver kapalıyken ve açılışta otomatik çalışır)"
            if running and enabled else
            "Arka plan koruması çalışıyor (açılışta otomatik başlatma kapalı)"
            if running else
            "Arka plan koruması kurulu ancak durdurulmuş"
            if installed else
            "Yalnız Yaver açıkken koruma (kesintisiz arka plan hizmeti kapalı)"
        ),
    }


def _profile_base(runtime_dir: Path) -> Path:
    base = Path(runtime_dir).resolve()
    return base.parent if base.name == "actions" else base


def daemon_unit_profile(path: Path) -> Path | None:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    m = re.search(r'^ExecStart="([^"]+)/(?:yaver|jarvis)" --guardian-daemon(?: --profile "([^"]+)")?$', text, re.M)
    if not m:
        return None
    return Path(m.group(2)).resolve() if m.group(2) else (Path(m.group(1)) / ".runtime").resolve()


def render_daemon_unit(runtime_dir: Path, *, project_root: Path | None = None) -> str:
    proj = project_root or _yaver_root()
    launcher = (proj / "yaver").resolve()
    base = Path(runtime_dir).resolve()
    if base.name == "actions":
        base = base.parent
    is_default = (base == (proj / ".runtime").resolve())
    exec_cmd = f'"{launcher}" --guardian-daemon' + ("" if is_default else f' --profile "{base}"')
    return (
        "[Unit]\n"
        "Description=Yaver Muhafız Kesintisiz Arka Plan Koruması\n"
        "After=graphical-session.target\n"
        "PartOf=graphical-session.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={Path.home()}\n"
        f"ExecStart={exec_cmd}\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        "Nice=10\n"
        "MemoryMax=1800M\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def is_installed_daemon_unit(path: Path) -> bool:
    """Content provenance: byte-identical to what this Yaver renders for the profile the unit itself names."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    m = re.search(r'^ExecStart="([^"]+)/(?:yaver|jarvis)" --guardian-daemon(?: --profile "([^"]+)")?$', text, re.M)
    if not m:
        return False
    proj = Path(m.group(1))
    base = Path(m.group(2)) if m.group(2) else proj / ".runtime"
    try:
        rendered = render_daemon_unit(base, project_root=proj)
        legacy = rendered.replace("PartOf=graphical-session.target\n", "", 1)
        return text in (rendered, legacy)
    except Exception:
        return False


def install_daemon_service(runtime_dir: Path, *, project_root: Path | None = None, start_now: bool = True) -> dict[str, Any]:
    """Install & enable user-level `yaver-muhafiz.service` (no root/Polkit needed)."""
    unit_dir = _user_systemd_dir()
    unit_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    unit_path = unit_dir / SERVICE_NAME
    base = Path(runtime_dir).resolve()
    if base.name == "actions":
        base = base.parent
    unit_text = render_daemon_unit(base, project_root=project_root)
    unit_path.write_text(unit_text, encoding="utf-8")
    os.chmod(unit_path, 0o600)

    # Register in Yaver's managed ledger + feed integrity manifest so it never triggers a false alarm
    try:
        from .guardian import record_yaver_managed_file
        from .guardian_feeds import GuardianFeedManager
        record_yaver_managed_file(base / "actions", unit_path, unit_text)
        GuardianFeedManager(base).record_self_integrity()
    except Exception:
        pass

    if shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=10, check=False)
        subprocess.run(["systemctl", "--user", "enable", SERVICE_NAME], capture_output=True, timeout=10, check=False)
        if start_now:
            subprocess.run(["systemctl", "--user", "restart", SERVICE_NAME], capture_output=True, timeout=10, check=False)
    return {"ok": True, "unit_path": str(unit_path), "status": daemon_service_status(base)}


def uninstall_daemon_service(runtime_dir: Path) -> dict[str, Any]:
    unit_path = _user_systemd_dir() / SERVICE_NAME
    if shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "disable", "--now", SERVICE_NAME], capture_output=True, timeout=10, check=False)
    unit_path.unlink(missing_ok=True)
    if shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=10, check=False)
    return {"ok": True, "status": daemon_service_status(runtime_dir)}


def evaluate_daemon_security_notifications(
    guardian: Any,
    *,
    send_fn: Any = None,
    now: Any = None,
    workload_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run headless security notification & fix-published evaluation while Yaver GUI is closed."""
    if guardian is None:
        return {"ok": False, "delivered": [], "deferred": [], "flushed": []}
    try:
        return guardian.evaluate_security_notifications(
            send_fn=send_fn,
            now=now,
            workload_state=workload_state,
        )
    except Exception:
        return {"ok": False, "delivered": [], "deferred": [], "flushed": []}


def _desktop_notifications_enabled(runtime_dir: Path) -> bool:
    prefs_path = Path(runtime_dir) / "preferences.json"
    if not prefs_path.is_file():
        return True
    try:
        data = json.loads(prefs_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return bool(data.get("desktopNotifications", True))
    except (OSError, ValueError):
        pass
    return True


def check_daemon_app_update(
    runtime_dir: Path,
    *,
    allow_network: bool = True,
    interval_seconds: int | None = None,
    manager: Any = None,
    send_fn: Any = None,
    force: bool = False,
) -> dict[str, Any]:
    """Check GitHub Releases via the existing Muhafız daemon and send one KDE notification per version."""
    base = Path(runtime_dir).resolve()
    if base.name == "actions":
        base = base.parent
    if not allow_network:
        return {"ok": False, "skipped": True, "reason": "network_disabled"}
    try:
        from ..app_updates import AppUpdateManager, DEFAULT_UPDATE_CHECK_INTERVAL_SECONDS
        upd_mgr = manager if manager is not None else AppUpdateManager(state_dir=base / "app-updates")
        interval = DEFAULT_UPDATE_CHECK_INTERVAL_SECONDS if interval_seconds is None else int(interval_seconds)
        if not force and not upd_mgr.is_check_due(interval):
            return {"ok": True, "skipped": True, "reason": "not_due"}
        info = upd_mgr.check_for_updates(allow_network=True)
        notified = False
        if (
            info.update_available
            and info.signature_verified
            and not info.offline
            and _desktop_notifications_enabled(base)
        ):
            notified = bool(upd_mgr.notify_available_update(info, send_fn=send_fn))
        return {
            "ok": not info.offline and not info.error,
            "skipped": False,
            "update_available": bool(info.update_available and info.signature_verified),
            "available_version": str(info.available_version or ""),
            "notified": notified,
            "offline": bool(info.offline),
            "error": str(info.error or ""),
        }
    except Exception as exc:
        return {"ok": False, "skipped": False, "notified": False, "error": str(exc)}


def run_guardian_daemon(runtime_dir: Path, *, max_seconds: float | None = None) -> int:
    """Main loop of `yaver --guardian-daemon`."""
    from .guardian import GuardianService, format_alert_tr
    from .automation import send_kde_notification
    from ..desktop_notifications import (
        HeadlessDbusNotificationRouter,
        desktop_side_effects_allowed,
        register_notification_router,
    )

    base = Path(runtime_dir).resolve()
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    auto_dir = base / "actions"
    auto_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    # Single-instance exclusive lock
    lp = daemon_lock_path(base)
    lock_fd = os.open(lp, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(lock_fd)
        return 0

    default_rt = (_yaver_root() / ".runtime").resolve()
    notification_router: HeadlessDbusNotificationRouter | None = None

    stop_flag = False

    def _on_sig(_s, _f):
        nonlocal stop_flag
        stop_flag = True

    signal.signal(signal.SIGTERM, _on_sig)
    signal.signal(signal.SIGINT, _on_sig)

    hb_writer: list[Any] = [None]

    def _on_alert(finding: dict[str, Any], _is_reminder: bool) -> None:
        if callable(hb_writer[0]):
            try:
                hb_writer[0]()
            except Exception:
                pass
        if not desktop_side_effects_allowed():
            return
        title, body = format_alert_tr(finding)
        urgency = "critical" if finding.get("severity") == "critical" else "normal"
        try:
            from .guardian import guardian_notification_key, rule_domain
            from .guardian_notifications import SECURITY_ALERT_CATEGORY
            is_sec = rule_domain(str(finding.get("rule_id") or "")) == "security"
            send_kde_notification(
                title,
                body,
                urgency=urgency,
                category=SECURITY_ALERT_CATEGORY if is_sec else "jarvis.guardian",
                route_page="security" if is_sec else "health",
                detail_id=str(finding.get("_issue_key") or finding.get("key") or finding.get("rule_id") or ""),
                replace_key=guardian_notification_key(finding),
            )
        except Exception:
            pass

    guardian = GuardianService(auto_dir, on_alert=_on_alert)
    started_at = _now_iso()
    hb_path = daemon_heartbeat_path(base)
    hb_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    legacy_hb = _legacy_heartbeat_path(base)
    if legacy_hb != hb_path:
        legacy_hb.unlink(missing_ok=True)
    t_start = time.monotonic()
    last_scan_ts = 0.0
    last_feed_check_ts = 0.0
    last_sched_scan_check_ts = 0.0
    last_notif_eval_ts = 0.0
    last_app_update_check_ts = 0.0
    last_hb_ts = 0.0
    last_hb_sig: tuple[Any, ...] | None = None

    def _write_heartbeat(*, force: bool = False) -> None:
        nonlocal last_hb_ts, last_hb_sig
        now_m = time.monotonic()
        rt = guardian.realtime_status()
        sig = (
            bool(rt.get("active")),
            bool(rt.get("antivirus_realtime_enabled")),
            bool(rt.get("antivirus_worker_alive")),
            int(rt.get("watched_paths") or 0),
            int(rt.get("antivirus_watched_paths") or 0),
            int(rt.get("alerts_emitted") or 0),
        )
        if not force and sig == last_hb_sig and (now_m - last_hb_ts) < 120.0:
            return
        doc = {
            "pid": os.getpid(),
            "started_at": started_at,
            "updated_at": _now_iso(),
            "active": sig[0],
            "antivirus_realtime_enabled": sig[1],
            "antivirus_worker_alive": sig[2],
            "watched_paths": sig[3],
            "antivirus_watched_paths": sig[4],
            "events_seen": int(rt.get("events_seen") or 0),
            "alerts_emitted": sig[5],
        }
        tmp = hb_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, hb_path)
        last_hb_ts = now_m
        last_hb_sig = sig

    hb_writer[0] = lambda: _write_heartbeat(force=True)

    def _sync_realtime_from_cfg(cfg: dict[str, Any]) -> None:
        want_rt = bool(cfg.get("enabled", True)) and bool(cfg.get("realtime_enabled", True))
        want_av = bool(cfg.get("antivirus_realtime_enabled", False))
        mon = guardian._realtime_monitor
        if want_rt:
            if mon is None or not mon.is_running():
                guardian.start_realtime(force_local=True)
                _write_heartbeat(force=True)
            else:
                prev_av = bool(getattr(mon, "_av_enabled", False))
                mon.set_antivirus_realtime_enabled(want_av)
                if prev_av != want_av:
                    _write_heartbeat(force=True)
        else:
            if mon is not None and mon.is_running():
                guardian.stop_realtime()
                _write_heartbeat(force=True)

    try:
        notification_router = HeadlessDbusNotificationRouter(
            runtime_dir=base,
            profile_dir=None if base == default_rt else base,
            start_monitor=desktop_side_effects_allowed(),
        )
        register_notification_router(notification_router)
        from .guardian_scan_cache import apply_low_io_and_cpu_priority, assess_system_load_and_thermals
        apply_low_io_and_cpu_priority(nice_inc=12)
        _sync_realtime_from_cfg(guardian.get_config())
        _write_heartbeat(force=True)

        # Anti-thundering-herd & security defer ceiling:
        # - After gameplay ends (+45s cooldown in workload_state), heavy jobs resume ONE per 60s slot.
        # - No periodic security/feed check may be deferred indefinitely (4h ceiling).
        _HEAVY_SLOT_GAP_S = 60.0
        _MAX_SECURITY_DEFER_S = 4 * 3600.0
        next_heavy_slot_ts = 0.0
        first_deferred_vuln_ts: float | None = None
        first_deferred_feed_ts: float | None = None

        while not stop_flag:
            now = time.monotonic()
            if max_seconds is not None and (now - t_start) >= max_seconds:
                break
            cfg = guardian.get_config()
            _sync_realtime_from_cfg(cfg)
            interval = max(120, int(cfg.get("interval_seconds") or 300))

            # Periodic health & security check (5 min default; skips heavy vuln check during gaming/cooldown/high load)
            if cfg.get("enabled", True) and (now - last_scan_ts) >= interval:
                last_scan_ts = now
                try:
                    load_state = assess_system_load_and_thermals()
                    defer_now = bool(load_state.get("defer_heavy"))
                    slot_ready = now >= next_heavy_slot_ts
                    if defer_now:
                        if first_deferred_vuln_ts is None:
                            first_deferred_vuln_ts = now
                        force_security_ceiling = (now - first_deferred_vuln_ts) >= _MAX_SECURITY_DEFER_S
                    else:
                        force_security_ceiling = False
                    run_heavy_vuln = (not defer_now and slot_ready) or force_security_ceiling
                    guardian.check_self_integrity_and_alert()
                    guardian.run_scan(
                        manual=False,
                        include_vulnerabilities=run_heavy_vuln,
                        allow_network=desktop_side_effects_allowed() and run_heavy_vuln,
                    )
                    if run_heavy_vuln:
                        first_deferred_vuln_ts = None
                        next_heavy_slot_ts = time.monotonic() + _HEAVY_SLOT_GAP_S
                    elif defer_now:
                        # Retry sooner once gameplay + cooldown settles instead of waiting full interval
                        last_scan_ts = min(last_scan_ts, now - max(0, interval - 90))
                    gc.collect()
                except Exception:
                    pass

            # Automatic threat feed + engine + coverage update catch-up (staggered 1 heavy task per slot)
            if (now - last_feed_check_ts) >= 900:
                ran_or_not_due = True
                try:
                    load_state = assess_system_load_and_thermals()
                    defer_now = bool(load_state.get("defer_heavy"))
                    if defer_now:
                        if first_deferred_feed_ts is None:
                            first_deferred_feed_ts = now
                        force_feed_ceiling = (now - first_deferred_feed_ts) >= _MAX_SECURITY_DEFER_S
                    else:
                        force_feed_ceiling = False
                    if (not defer_now and now >= next_heavy_slot_ts) or force_feed_ceiling:
                        did_heavy = False
                        if guardian.feed_manager.is_update_due():
                            guardian.update_threat_feeds(force=False, allow_network=desktop_side_effects_allowed())
                            guardian.feed_manager.update_guardian_engine(allow_network=desktop_side_effects_allowed())
                            did_heavy = True
                        if desktop_side_effects_allowed() and not did_heavy:
                            from .guardian import refresh_package_coverage
                            pkg_cov_res = refresh_package_coverage(guardian.runtime_dir)
                            if not (isinstance(pkg_cov_res, dict) and pkg_cov_res.get("skipped")):
                                did_heavy = True
                        elif desktop_side_effects_allowed():
                            # Defer extended coverage to next slot instead of piling onto the same tick
                            ran_or_not_due = False
                        if desktop_side_effects_allowed() and not did_heavy:
                            from .coverage_scanner import refresh_extended_coverage_cache
                            ext_cov_res = refresh_extended_coverage_cache(base)
                            if not (isinstance(ext_cov_res, dict) and ext_cov_res.get("skipped")):
                                did_heavy = True
                        if did_heavy:
                            first_deferred_feed_ts = None
                            next_heavy_slot_ts = time.monotonic() + _HEAVY_SLOT_GAP_S
                            if cfg.get("enabled", True):
                                evaluate_daemon_security_notifications(guardian)
                                last_notif_eval_ts = time.monotonic()
                            gc.collect()
                    else:
                        ran_or_not_due = False
                except Exception:
                    pass
                last_feed_check_ts = now if ran_or_not_due else (now - 810.0)

            # Scheduled daily quick / weekly full malware scans (staggered after cooldown)
            if cfg.get("enabled", True) and (now - last_sched_scan_check_ts) >= 600:
                try:
                    load_state = assess_system_load_and_thermals()
                    if not load_state.get("defer_heavy") and now >= next_heavy_slot_ts:
                        last_sched_scan_check_ts = now
                        res_sched = guardian.run_due_scheduled_scans()
                        if res_sched and not (isinstance(res_sched, dict) and res_sched.get("skipped")):
                            next_heavy_slot_ts = time.monotonic() + _HEAVY_SLOT_GAP_S
                        gc.collect()
                    else:
                        # Re-check 90s later so deferred scheduled scans resume smoothly post-game
                        last_sched_scan_check_ts = now - 510.0
                except Exception:
                    last_sched_scan_check_ts = now

            # Periodic security notification & deferred-queue flush (runs even while Yaver GUI is closed)
            if cfg.get("enabled", True) and (now - last_notif_eval_ts) >= 60.0:
                last_notif_eval_ts = now
                evaluate_daemon_security_notifications(guardian)

            # Lightweight GitHub Releases check while Yaver GUI is closed (throttled to 6h by state file)
            if desktop_side_effects_allowed() and (now - last_app_update_check_ts) >= 1800.0:
                last_app_update_check_ts = now
                check_daemon_app_update(base, allow_network=True)

            _write_heartbeat(force=False)
            # Responsive sleep in 1s slices for clean SIGTERM exit
            for _ in range(5):
                if stop_flag:
                    break
                if max_seconds is not None and (time.monotonic() - t_start) >= max_seconds:
                    break
                time.sleep(1.0)
    finally:
        if notification_router is not None:
            try:
                notification_router.close()
            except Exception:
                pass
        guardian.close()
        hb_path.unlink(missing_ok=True)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(lock_fd)
        except OSError:
            pass
    return 0
