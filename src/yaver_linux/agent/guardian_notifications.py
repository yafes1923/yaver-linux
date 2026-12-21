"""Real-world Muhafız security notification engine (Bölüm 6).

Responsibilities:
- Emit concise plain-Turkish native KDE notifications (`category="security_alert"`, strictly
  separate from developer/automation task notifications) ONLY for verified significant security
  findings (critical/high active vulnerabilities, verified Python/system package vulnerabilities,
  confirmed malware, and real-time threats) AND when a security fix is published for a previously
  unfixed or followed vulnerability.
- Persist `0o600` deduplication, tracked-package fix state, followed-package subscriptions, and
  deferred-delivery queue in `guardian-notifications-state.json` using cross-process `fcntl.flock`
  so GUI and `yaver-muhafiz.service` never duplicate notifications and restarts never replay old
  notifications.
- Enforce `preferences.json` quiet hours (default `23:00–08:00`) and `workload_state` game mode:
  normal/high attention notices are deferred and flushed when quiet hours/game mode end;
  `critical` security events are NEVER dropped or lost.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Callable
from zoneinfo import ZoneInfo

from .guardian_alerts import (
    build_issue_simple_card,
    build_vulnerability_plain_card,
    is_confirmed_threat,
    mask_user_paths,
)

TZ_ISTANBUL = ZoneInfo("Europe/Istanbul")

SECURITY_ALERT_CATEGORY = "security_alert"
STATE_FILE_NAME = "guardian-notifications-state.json"
DEFAULT_QUIET_START = "23:00"
DEFAULT_QUIET_END = "08:00"

_MAX_SENT_FINGERPRINTS = 500
_MAX_DEFERRED_QUEUE = 64
_MAX_RECENT_LOG = 50
_STATE_SCHEMA = 1


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso(dt: datetime | None = None) -> str:
    cur = dt or _now_utc()
    if cur.tzinfo is None:
        cur = cur.replace(tzinfo=TZ_ISTANBUL)
    return cur.astimezone(timezone.utc).isoformat()


def _normalize_pkg_key(name: str) -> str:
    return str(name or "").strip().casefold()


def parse_hhmm(value: str, fallback: tuple[int, int]) -> tuple[int, int]:
    """Parse `HH:MM` wall-clock time safely with fallback."""
    try:
        parts = str(value or "").strip().split(":")
        if len(parts) == 2:
            h, m = int(parts[0]), int(parts[1])
            if 0 <= h <= 23 and 0 <= m <= 59:
                return h, m
    except (TypeError, ValueError):
        pass
    return fallback


def is_within_quiet_hours(
    now_dt: datetime,
    start_hhmm: str = DEFAULT_QUIET_START,
    end_hhmm: str = DEFAULT_QUIET_END,
) -> bool:
    """True when local Istanbul wall-clock time falls inside `[start, end)` (handles overnight ranges)."""
    local_dt = now_dt.astimezone(TZ_ISTANBUL) if now_dt.tzinfo is not None else now_dt
    sh, sm = parse_hhmm(start_hhmm, (23, 0))
    eh, em = parse_hhmm(end_hhmm, (8, 0))
    cur_min = local_dt.hour * 60 + local_dt.minute
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    if start_min == end_min:
        return False
    if start_min > end_min:
        # Overnight window (e.g. 23:00 -> 08:00)
        return cur_min >= start_min or cur_min < end_min
    return start_min <= cur_min < end_min


def read_notification_policy(runtime_dir: Path) -> dict[str, Any]:
    """Read quiet-hours and game-mode notification rules from `preferences.json` safely."""
    policy: dict[str, Any] = {
        "desktop_notifications": True,
        "quiet_hours_enabled": True,
        "quiet_hours_start": DEFAULT_QUIET_START,
        "quiet_hours_end": DEFAULT_QUIET_END,
        "respect_game_mode": True,
    }
    base = Path(runtime_dir)
    candidates = [base / "preferences.json", base.parent / "preferences.json"]
    for pref_path in candidates:
        try:
            if pref_path.is_symlink() or not pref_path.is_file():
                continue
            data = json.loads(pref_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            if "desktopNotifications" in data:
                policy["desktop_notifications"] = bool(data["desktopNotifications"])
            if "proactiveQuietHoursEnabled" in data:
                policy["quiet_hours_enabled"] = bool(data["proactiveQuietHoursEnabled"])
            if isinstance(data.get("proactiveQuietHoursStart"), str) and data["proactiveQuietHoursStart"].strip():
                policy["quiet_hours_start"] = data["proactiveQuietHoursStart"].strip()
            if isinstance(data.get("proactiveQuietHoursEnd"), str) and data["proactiveQuietHoursEnd"].strip():
                policy["quiet_hours_end"] = data["proactiveQuietHoursEnd"].strip()
            if "proactiveRespectGameMode" in data:
                policy["respect_game_mode"] = bool(data["proactiveRespectGameMode"])
            break
        except (OSError, ValueError):
            continue
    return policy


def compute_event_fingerprint(
    event_type: str,
    subject_key: str,
    *,
    issues: list[str] | tuple[str, ...] = (),
    fix_available: bool | None = None,
    fixed_version: str = "",
    severity_tier: str = "",
) -> str:
    """Compute a deterministic fingerprint that stays identical across restarts and changes on real state updates."""
    norm_issues = sorted({str(x).strip().upper() for x in (issues or ()) if str(x).strip()})
    payload = {
        "t": str(event_type or "").strip().casefold(),
        "s": str(subject_key or "").strip().casefold(),
        "i": norm_issues,
        "f": None if fix_available is None else bool(fix_available),
        "v": str(fixed_version or "").strip(),
        "tier": str(severity_tier or "").strip().casefold(),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def issue_event_fingerprint(iss: dict[str, Any]) -> str:
    """Compute a consistent security-issue fingerprint shared by `_dispatch_alert` and `GuardianNotificationTracker`."""
    rid = str(iss.get("rule_id") or "")
    sev = str(iss.get("severity") or "medium").casefold()
    confirmed = is_confirmed_threat(iss)
    is_malware = bool(
        rid.startswith("malware_")
        or rid in ("ransomware_note_detected", "realtime_ransomware_behavior", "suspicious_desktop_launcher")
    )
    if rid == "malware_eicar_test":
        is_crit = False
    else:
        is_crit = bool(
            (confirmed and (is_malware or sev == "critical"))
            or rid in ("realtime_ransomware_behavior", "guardian_self_tampered")
        )
    sc = iss.get("simple_card") if isinstance(iss.get("simple_card"), dict) else build_issue_simple_card(iss)
    issue_key = str(iss.get("_issue_key") or iss.get("key") or iss.get("issue_key") or sc.get("card_key") or rid)
    tier = "critical" if is_crit else str(sc.get("severity_tier") or "attention")
    ev = iss.get("evidence") if isinstance(iss.get("evidence"), dict) else {}
    det = iss.get("details") if isinstance(iss.get("details"), dict) else {}
    raw_ids: list[str] = []
    for src_d in (ev, det):
        for k in ("critical_fingerprints", "issues", "advisories", "cve_ids", "critical_packages", "packages"):
            val = src_d.get(k)
            if isinstance(val, (list, tuple)):
                for item in val:
                    if isinstance(item, dict):
                        tok = str(item.get("name") or item.get("package") or item.get("id") or "").strip()
                    else:
                        tok = str(item or "").strip()
                    if tok:
                        raw_ids.append(tok)
    if not raw_ids:
        raw_ids = [str(ev["threat_name"])] if ev.get("threat_name") else [rid]
    ids = sorted(set(raw_ids))
    return compute_event_fingerprint(
        "security_issue",
        issue_key,
        issues=ids,
        fix_available=None,
        severity_tier=tier,
    )


def _default_state() -> dict[str, Any]:
    return {
        "schema": _STATE_SCHEMA,
        "updated_at": "",
        "sent_fingerprints": {},
        "tracked_packages": {},
        "resolved_packages": {},
        "followed_packages": {},
        "deferred_queue": [],
        "recent_notifications": [],
    }


def _clean_plain_line(text: str, limit: int = 180) -> str:
    clean = " ".join(str(mask_user_paths(str(text or ""))).split()).strip()
    if len(clean) <= limit:
        return clean
    cut = clean[: max(16, limit - 1)].rsplit(" ", 1)[0].rstrip(" ·,;-:")
    return (cut or clean[: limit - 1]) + "…"


def _build_body(summary_line: str, action_line: str) -> str:
    l1 = _clean_plain_line(summary_line, 110)
    l2 = _clean_plain_line(action_line, 110)
    if l1 and l2 and l1.casefold() != l2.casefold():
        return f"{l1}\n{l2}"
    return l1 or l2 or "Güvenlik bölümünü inceleyin."


def _default_send_security_notification(notif: dict[str, Any]) -> bool:
    """Deliver via native KDE `send_desktop_notification` with `category="security_alert"` & click routing."""
    from ..desktop_notifications import desktop_side_effects_allowed, send_desktop_notification

    if not desktop_side_effects_allowed():
        return False
    return bool(
        send_desktop_notification(
            str(notif.get("title") or "Güvenlik bildirimi"),
            str(notif.get("body") or "Güvenlik bölümünü inceleyin."),
            urgency="critical" if str(notif.get("urgency") or "") == "critical" else "normal",
            app_name="Yaver Linux",
            category=SECURITY_ALERT_CATEGORY,
            route_page=str(notif.get("route_page") or "security"),
            detail_id=str(notif.get("route_detail") or ""),
            replace_key=str(notif.get("replace_key") or f"guardian-sec:{notif.get('route_detail') or notif.get('event_fingerprint')}"),
        )
    )


def _default_workload_state() -> dict[str, Any]:
    try:
        from ..workload_state import detect_workload
        return dict(detect_workload())
    except Exception:
        return {"gaming": False}


class GuardianNotificationTracker:
    """Persistent, deduplicating, quiet-hours/game-mode-aware security notification engine."""

    def __init__(
        self,
        runtime_dir: Path,
        *,
        send_fn: Callable[[dict[str, Any]], bool] | None = None,
        now_fn: Callable[[], datetime] | None = None,
        workload_fn: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.runtime_dir = Path(runtime_dir)
        self.state_path = self.runtime_dir / STATE_FILE_NAME
        self._lock_path = self.runtime_dir / ".guardian-notifications.lock"
        self._lock = threading.RLock()
        self._send_fn = send_fn
        self._now_fn = now_fn or _now_utc
        self._workload_fn = workload_fn or _default_workload_state

    @contextmanager
    def _state_file_lock(self):
        with self._lock:
            self.runtime_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(self._lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                os.chmod(self._lock_path, 0o600)
            except OSError:
                pass
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _load_state_unlocked(self) -> dict[str, Any]:
        state = _default_state()
        if not self.state_path.is_file() or self.state_path.is_symlink():
            return state
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return state
            if isinstance(raw.get("sent_fingerprints"), dict):
                state["sent_fingerprints"] = dict(raw["sent_fingerprints"])
            if isinstance(raw.get("tracked_packages"), dict):
                state["tracked_packages"] = dict(raw["tracked_packages"])
            if isinstance(raw.get("resolved_packages"), dict):
                state["resolved_packages"] = dict(raw["resolved_packages"])
            if isinstance(raw.get("followed_packages"), dict):
                state["followed_packages"] = dict(raw["followed_packages"])
            if isinstance(raw.get("deferred_queue"), list):
                state["deferred_queue"] = [x for x in raw["deferred_queue"] if isinstance(x, dict)]
            if isinstance(raw.get("recent_notifications"), list):
                state["recent_notifications"] = [x for x in raw["recent_notifications"] if isinstance(x, dict)]
            state["updated_at"] = str(raw.get("updated_at") or "")
        except (OSError, ValueError):
            pass
        return state

    def _save_state_unlocked(self, state: dict[str, Any], *, now_dt: datetime | None = None) -> None:
        self.runtime_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Bound collections while NEVER evicting critical deferred notifications
        sent = state.get("sent_fingerprints")
        if isinstance(sent, dict) and len(sent) > _MAX_SENT_FINGERPRINTS:
            keys = list(sent.keys())[-_MAX_SENT_FINGERPRINTS:]
            state["sent_fingerprints"] = {k: sent[k] for k in keys}
        queue = state.get("deferred_queue")
        if isinstance(queue, list) and len(queue) > _MAX_DEFERRED_QUEUE:
            crit_items = [q for q in queue if q.get("urgency") == "critical" or q.get("critical")]
            other_items = [q for q in queue if not (q.get("urgency") == "critical" or q.get("critical"))]
            keep_other = max(0, _MAX_DEFERRED_QUEUE - len(crit_items))
            state["deferred_queue"] = crit_items + other_items[-keep_other:]
        recent = state.get("recent_notifications")
        if isinstance(recent, list) and len(recent) > _MAX_RECENT_LOG:
            state["recent_notifications"] = recent[-_MAX_RECENT_LOG:]
        resolved_pkgs = state.get("resolved_packages")
        if isinstance(resolved_pkgs, dict) and len(resolved_pkgs) > 100:
            r_keys = list(resolved_pkgs.keys())[-100:]
            state["resolved_packages"] = {k: resolved_pkgs[k] for k in r_keys}
        state["schema"] = _STATE_SCHEMA
        state["updated_at"] = _now_iso(now_dt)

        fd, tmp_name = tempfile.mkstemp(prefix=".guardian-notif-", suffix=".tmp", dir=str(self.runtime_dir))
        try:
            os.chmod(tmp_name, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2)
            os.replace(tmp_name, self.state_path)
            os.chmod(self.state_path, 0o600)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    # ---- Followed-package subscriptions ("Güncellemeyi takip et") ----

    def follow_package(
        self,
        package: str,
        *,
        card_key: str = "",
        issues: list[str] | None = None,
        managed_by: str = "",
        pacman_package: str = "",
    ) -> dict[str, Any]:
        pkg_clean = str(package or "").strip()
        pkg_key = _normalize_pkg_key(pkg_clean)
        if not pkg_key:
            return {"ok": False, "error": "Geçerli paket adı gerekli."}
        now_dt = self._now_fn()
        with self._state_file_lock():
            state = self._load_state_unlocked()
            norm_issues = sorted({str(x).strip() for x in (issues or []) if str(x).strip()})
            resolved_card_key = str(card_key or f"{'python' if managed_by in ('venv', 'pacman') and pacman_package and pacman_package != pkg_clean else 'vuln'}:{pkg_clean}")
            entry = {
                "package": pkg_clean,
                "pacman_package": str(pacman_package or "").strip(),
                "managed_by": str(managed_by or "").strip(),
                "card_key": resolved_card_key,
                "issues": norm_issues,
                "followed_at": _now_iso(now_dt),
            }
            state["followed_packages"][pkg_key] = entry
            # Seed tracked_packages with fix_available=False if not yet tracked so a future fix triggers immediately
            if pkg_key not in state["tracked_packages"]:
                state["tracked_packages"][pkg_key] = {
                    "package": pkg_clean,
                    "pacman_package": entry["pacman_package"],
                    "managed_by": entry["managed_by"],
                    "bucket": "python_deps" if entry["managed_by"] in ("venv",) or (entry["pacman_package"] and entry["pacman_package"] != pkg_clean) else "active_system",
                    "issues": norm_issues,
                    "fix_available": False,
                    "fixed_version": "",
                    "pending_fix_version": "",
                    "severity_tier": "attention",
                    "card_key": resolved_card_key,
                    "fix_notified_version": "",
                    "status": "active",
                    "observed_in_scan": False,
                    "first_seen_at": _now_iso(now_dt),
                    "last_seen_at": _now_iso(now_dt),
                }
            self._save_state_unlocked(state, now_dt=now_dt)
        return {
            "ok": True,
            "followed": True,
            "package": pkg_clean,
            "card_key": resolved_card_key,
            "summary_tr": f"«{pkg_clean}» güvenlik güncellemesi takibe alındı. Düzeltme yayımlandığında Muhafız sana bildirim gönderecek.",
        }

    def unfollow_package(self, package: str) -> dict[str, Any]:
        pkg_key = _normalize_pkg_key(package)
        if not pkg_key:
            return {"ok": False, "error": "Geçerli paket adı gerekli."}
        now_dt = self._now_fn()
        with self._state_file_lock():
            state = self._load_state_unlocked()
            removed = state["followed_packages"].pop(pkg_key, None) is not None
            self._save_state_unlocked(state, now_dt=now_dt)
        return {"ok": True, "removed": removed, "package": str(package).strip()}

    def list_followed_packages(self) -> list[dict[str, Any]]:
        with self._state_file_lock():
            state = self._load_state_unlocked()
            return [dict(v) for v in state["followed_packages"].values() if isinstance(v, dict)]

    def get_status(self) -> dict[str, Any]:
        with self._state_file_lock():
            state = self._load_state_unlocked()
            queue = list(state.get("deferred_queue") or [])
            return {
                "state_path_exists": self.state_path.is_file(),
                "updated_at": str(state.get("updated_at") or ""),
                "followed_packages": [dict(v) for v in state["followed_packages"].values() if isinstance(v, dict)],
                "followed_count": len(state["followed_packages"]),
                "tracked_package_count": len(state["tracked_packages"]),
                "resolved_package_count": len(state.get("resolved_packages") or {}),
                "sent_count": len(state["sent_fingerprints"]),
                "deferred_count": len(queue),
                "deferred_critical_count": sum(1 for q in queue if q.get("urgency") == "critical" or q.get("critical")),
                "recent_notifications": list(state.get("recent_notifications") or [])[-10:],
            }

    def is_issue_notified(self, issue: dict[str, Any]) -> bool:
        """True if this security issue's fingerprint was already delivered or queued by the tracker."""
        if not isinstance(issue, dict):
            return False
        fp = issue_event_fingerprint(issue)
        with self._state_file_lock():
            state = self._load_state_unlocked()
            if fp in state["sent_fingerprints"]:
                return True
            return any(str(q.get("event_fingerprint") or "") == fp for q in state["deferred_queue"])

    def mark_issue_notified(self, issue: dict[str, Any], *, now: datetime | None = None) -> str:
        """Record an alert delivered by `GuardianService._dispatch_alert` so `evaluate()` never duplicates it."""
        if not isinstance(issue, dict):
            return ""
        now_dt = now or self._now_fn()
        now_iso = _now_iso(now_dt)
        fp = issue_event_fingerprint(issue)
        issue_key = str(issue.get("_issue_key") or issue.get("key") or issue.get("issue_key") or issue.get("rule_id") or "")
        with self._state_file_lock():
            state = self._load_state_unlocked()
            state["sent_fingerprints"][fp] = {
                "event_type": "new_security_finding",
                "route_detail": issue_key,
                "title": _clean_plain_line(str(issue.get("title_tr") or "Güvenlik uyarısı"), 60),
                "urgency": "critical" if str(issue.get("severity") or "").casefold() == "critical" else "normal",
                "sent_at": now_iso,
                "via_dispatch": True,
            }
            state["deferred_queue"] = [
                q for q in state["deferred_queue"] if str(q.get("event_fingerprint") or "") != fp
            ]
            self._save_state_unlocked(state, now_dt=now_dt)
        return fp

    # ---- Candidate Extraction ----

    def _collect_pending_fix_map(self, pending_updates: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
        """Map lowercase package name -> confirmed security fix row from pending updates."""
        out: dict[str, dict[str, Any]] = {}
        if not isinstance(pending_updates, dict):
            return out
        rows = list(pending_updates.get("confirmed_security_fixes") or [])
        if not rows:
            rows = [
                r for r in (pending_updates.get("items") or [])
                if isinstance(r, dict) and str(r.get("classification") or "") == "confirmed_security_fix"
            ]
        for row in rows:
            if not isinstance(row, dict):
                continue
            nm = _normalize_pkg_key(str(row.get("name") or ""))
            if nm:
                out[nm] = dict(row)
        return out

    def _build_package_candidates(
        self,
        state: dict[str, Any],
        *,
        vulnerabilities: dict[str, Any] | None,
        extended_coverage: dict[str, Any] | None,
        pending_updates: dict[str, Any] | None,
        now_iso: str,
        pending_track_updates: dict[str, tuple[str, dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        candidates: list[dict[str, Any]] = []
        tracked: dict[str, dict[str, Any]] = state["tracked_packages"]
        followed: dict[str, dict[str, Any]] = state["followed_packages"]
        pending_fixes = self._collect_pending_fix_map(pending_updates)

        vulns = vulnerabilities if isinstance(vulnerabilities, dict) else {}
        ext = extended_coverage if isinstance(extended_coverage, dict) else {}
        cats = ext.get("categories") if isinstance(ext.get("categories"), dict) else {}
        py_cat = cats.get("python_deps") if isinstance(cats.get("python_deps"), dict) else {}

        observed_records: list[tuple[str, dict[str, Any]]] = []
        for row in (vulns.get("matched") or []):
            if isinstance(row, dict) and str(row.get("impact_scope") or "") != "standby_kernel":
                observed_records.append(("active_system", row))
        for row in (vulns.get("standby_kernel_vulnerabilities") or []):
            if isinstance(row, dict):
                observed_records.append(("standby_kernel", row))
        for row in (py_cat.get("items") or []):
            if isinstance(row, dict) and str(row.get("status") or "affected").casefold() == "affected":
                observed_records.append(("python_deps", row))

        seen_pkg_keys: set[str] = set()

        for bucket, raw_item in observed_records:
            item = dict(raw_item)
            pkg = str(item.get("package") or item.get("name") or "").strip()
            pkg_key = _normalize_pkg_key(pkg)
            if not pkg_key:
                continue
            seen_pkg_keys.add(pkg_key)

            if bucket == "python_deps":
                item.setdefault("package", pkg)
                item.setdefault("source", "OSV PyPI")
                item.setdefault("managed_by", "pacman" if item.get("origin") == "system-site-packages" else "venv")
            elif bucket == "standby_kernel":
                item.setdefault("impact_scope", "standby_kernel")
                item.setdefault("is_running_kernel", False)

            plain = build_vulnerability_plain_card(item)
            sc = dict(plain.get("simple_card") or {})
            card_key = str(sc.get("card_key") or f"{'python' if bucket == 'python_deps' else 'vuln'}:{pkg}")
            pacman_pkg = str(item.get("pacman_package") or (pkg if bucket != "python_deps" else "")).strip()
            pacman_key = _normalize_pkg_key(pacman_pkg)
            if pacman_key:
                seen_pkg_keys.add(pacman_key)
            managed_by = str(item.get("managed_by") or ("pacman" if bucket != "python_deps" else "venv")).strip()

            issues = [str(x).strip() for x in (item.get("issues") or []) if str(x).strip()]
            cve_aliases = [str(x).strip() for x in (item.get("cve_aliases") or []) if str(x).strip()]
            all_ids = sorted(set(issues + cve_aliases))

            raw_fixed = str(item.get("fixed_version") or item.get("fixed") or "").strip()
            if raw_fixed.casefold() in ("henüz yok", "yok", "unknown", "yeni sürüm", "belirsiz"):
                raw_fixed = ""
            item_fix_avail = bool(item.get("fix_available")) if item.get("fix_available") is not None else bool(raw_fixed)

            pend_match = pending_fixes.get(pkg_key) or (pending_fixes.get(pacman_key) if pacman_key else None)
            pending_fix_ver = str(pend_match.get("new_version") or "").strip() if isinstance(pend_match, dict) else ""

            effective_fix_avail = bool(item_fix_avail or pending_fix_ver)
            effective_fixed_ver = raw_fixed or pending_fix_ver

            prev = tracked.get(pkg_key)
            is_followed = bool(pkg_key in followed or (pacman_key and pacman_key in followed))
            kev = bool(item.get("actively_exploited"))
            sev_tier = str(sc.get("severity_tier") or "attention")
            raw_sev = str(item.get("severity") or "").strip().casefold()
            is_critical = bool(kev or (bucket != "standby_kernel" and (sev_tier == "critical" or raw_sev == "critical")))

            # 1) Check fix-published transition for previously unfixed or followed package
            prev_had_fix = bool(prev.get("fix_available")) if isinstance(prev, dict) else False
            prev_fixed_ver = str(prev.get("fixed_version") or "").strip() if isinstance(prev, dict) else ""
            prev_pending_ver = str(prev.get("pending_fix_version") or "").strip() if isinstance(prev, dict) else ""
            prev_fix_notified_ver = str(prev.get("fix_notified_version") or "").strip() if isinstance(prev, dict) else ""
            prev_issues_set = set(str(x).strip().upper() for x in (prev.get("issues") or [])) if isinstance(prev, dict) else set()
            cur_issues_set = set(str(x).strip().upper() for x in all_ids)
            has_new_issues = bool(cur_issues_set - prev_issues_set) if prev is not None else True

            already_notified_this_fix = bool(
                effective_fix_avail
                and prev_fix_notified_ver
                and prev_fix_notified_ver == (effective_fixed_ver or "available")
                and not has_new_issues
            )
            fix_just_published = bool(
                effective_fix_avail
                and (
                    (prev is not None and not prev_had_fix)
                    or (prev is not None and effective_fixed_ver and effective_fixed_ver != prev_fixed_ver and effective_fixed_ver != prev_pending_ver)
                    or (is_followed and not prev_had_fix)
                    or already_notified_this_fix
                )
            )

            display_pkg = f"{pkg} ({pacman_pkg})" if (pacman_pkg and pacman_pkg.casefold() != pkg_key) else pkg
            new_fix_notified_ver = prev_fix_notified_ver

            if fix_just_published:
                ver_bit = f" ({effective_fixed_ver})" if effective_fixed_ver else ""
                what_to_do = (
                    f"Sanal ortamdaki {pkg} paketini {effective_fixed_ver or 'güncel'} sürümüne yükseltebilirsin."
                    if managed_by == "venv" else
                    "Root modunda onaylı tam sistem güncellemesi önizlemesini açıp uygulayabilirsin."
                )
                summary_line = f"{display_pkg} için güvenlik düzeltmesi{ver_bit} yayımlandı."
                fp = compute_event_fingerprint(
                    "security_fix_published",
                    pkg_key,
                    issues=all_ids,
                    fix_available=True,
                    fixed_version=effective_fixed_ver,
                    severity_tier="critical" if is_critical else "attention",
                )
                new_fix_notified_ver = effective_fixed_ver or "available"
                candidates.append({
                    "event_fingerprint": fp,
                    "event_type": "security_fix_published",
                    "package": pkg,
                    "title": "Güvenlik düzeltmesi yayımlandı",
                    "body": _build_body(summary_line, what_to_do),
                    "what_to_do_tr": what_to_do,
                    "urgency": "critical" if is_critical else "normal",
                    "severity_tier": "critical" if is_critical else "attention",
                    "category": SECURITY_ALERT_CATEGORY,
                    "route_page": "security",
                    "route_detail": card_key,
                    "replace_key": f"guardian-fix:{pkg_key}",
                    "critical": is_critical,
                })
            else:
                # 2) New verified significant security finding (active system / verified Python dep)
                significant = False
                if bucket == "active_system":
                    significant = bool(is_critical or raw_sev in ("critical", "high") or sev_tier == "critical" or effective_fix_avail or is_followed)
                elif bucket == "python_deps":
                    significant = True  # Every verified affected Python package is significant
                elif bucket == "standby_kernel":
                    significant = False  # Standby kernels never alarm as urgent; only notify when followed fix arrives

                if significant:
                    title = str(sc.get("short_title") or f"{pkg} — Güvenlik açığı")
                    what_to_do = str(sc.get("what_to_do_tr") or "Ayrıntılar için Güvenlik bölümünü aç.")
                    summary_line = str(sc.get("affects_summary_tr") or f"{display_pkg} için doğrulanmış güvenlik kaydı bulundu.")
                    # Finding fingerprint is independent of fix_available/fixed_version so fix-published
                    # transitions never trigger a redundant second "new_security_finding" alert.
                    fp = compute_event_fingerprint(
                        "new_security_finding",
                        pkg_key,
                        issues=all_ids,
                        fix_available=None,
                        fixed_version="",
                        severity_tier=sev_tier,
                    )
                    candidates.append({
                        "event_fingerprint": fp,
                        "event_type": "new_security_finding",
                        "package": pkg,
                        "title": _clean_plain_line(title, 60),
                        "body": _build_body(summary_line, what_to_do),
                        "what_to_do_tr": what_to_do,
                        "urgency": "critical" if is_critical else "normal",
                        "severity_tier": sev_tier,
                        "category": SECURITY_ALERT_CATEGORY,
                        "route_page": "security",
                        "route_detail": card_key,
                        "replace_key": f"guardian-vuln:{pkg_key}",
                        "critical": is_critical,
                    })

            # Update tracked package baseline; when a new fix notification is pending delivery,
            # defer committing fix_available/fixed_version/fix_notified_version until delivery or queueing succeeds.
            full_track_entry = {
                "package": pkg,
                "pacman_package": pacman_pkg,
                "managed_by": managed_by,
                "bucket": bucket,
                "issues": all_ids,
                "fix_available": effective_fix_avail,
                "fixed_version": effective_fixed_ver,
                "pending_fix_version": pending_fix_ver,
                "fix_notified_version": new_fix_notified_ver,
                "severity_tier": sev_tier,
                "card_key": card_key,
                "status": "active",
                "observed_in_scan": True,
                "first_seen_at": str(prev.get("first_seen_at") or now_iso) if isinstance(prev, dict) else now_iso,
                "last_seen_at": now_iso,
            }
            state.setdefault("resolved_packages", {}).pop(pkg_key, None)
            if fix_just_published and pending_track_updates is not None:
                pending_track_updates[fp] = (pkg_key, full_track_entry)
                if pkg_key not in tracked:
                    tracked[pkg_key] = {
                        **full_track_entry,
                        "fix_available": prev_had_fix,
                        "fixed_version": prev_fixed_ver,
                        "pending_fix_version": prev_pending_ver,
                        "fix_notified_version": prev_fix_notified_ver,
                    }
                else:
                    tracked[pkg_key]["last_seen_at"] = now_iso
            else:
                tracked[pkg_key] = full_track_entry

        # 3) Catch followed/previously tracked packages whose fix arrived in pending confirmed_security_fixes
        #    even if the package was no longer listed inside observed_records
        for pkg_key, prev in list(tracked.items()):
            if pkg_key in seen_pkg_keys or not isinstance(prev, dict):
                continue
            pacman_key = _normalize_pkg_key(str(prev.get("pacman_package") or ""))
            if pacman_key and pacman_key in seen_pkg_keys:
                continue
            pend_match = pending_fixes.get(pkg_key) or (pending_fixes.get(pacman_key) if pacman_key else None)
            if not isinstance(pend_match, dict):
                continue
            new_ver = str(pend_match.get("new_version") or "").strip()
            if not new_ver:
                continue
            if prev.get("fix_available") and str(prev.get("pending_fix_version") or "") == new_ver:
                continue
            pkg_name = str(prev.get("package") or pend_match.get("name") or pkg_key)
            card_key = str(prev.get("card_key") or f"vuln:{pkg_name}")
            issues = list(prev.get("issues") or pend_match.get("issues") or [])
            what_to_do = "Root modunda onaylı tam sistem güncellemesi önizlemesini açıp uygulayabilirsin."
            summary_line = f"{pkg_name} için güvenlik düzeltmesi ({new_ver}) yayımlandı."
            is_crit = str(prev.get("severity_tier") or "") == "critical"
            fp = compute_event_fingerprint(
                "security_fix_published",
                pkg_key,
                issues=issues,
                fix_available=True,
                fixed_version=new_ver,
                severity_tier="critical" if is_crit else "attention",
            )
            candidates.append({
                "event_fingerprint": fp,
                "event_type": "security_fix_published",
                "package": pkg_name,
                "title": "Güvenlik düzeltmesi yayımlandı",
                "body": _build_body(summary_line, what_to_do),
                "what_to_do_tr": what_to_do,
                "urgency": "critical" if is_crit else "normal",
                "severity_tier": "critical" if is_crit else "attention",
                "category": SECURITY_ALERT_CATEGORY,
                "route_page": "security",
                "route_detail": card_key,
                "replace_key": f"guardian-fix:{pkg_key}",
                "critical": is_crit,
            })
            updated_prev = dict(prev)
            updated_prev["fix_available"] = True
            updated_prev["fixed_version"] = new_ver
            updated_prev["pending_fix_version"] = new_ver
            updated_prev["fix_notified_version"] = new_ver
            updated_prev["last_seen_at"] = now_iso
            if pending_track_updates is not None:
                # Commit ONLY after delivery succeeds or the notice is deferred into the queue
                pending_track_updates[fp] = (pkg_key, updated_prev)
            else:
                tracked[pkg_key] = updated_prev

        # 4) Prune packages no longer present in observed_records (fixed/closed) from active tracked_packages
        #    and record them as `resolved` (only for buckets genuinely observed in this scan).
        vulns_observed = isinstance(vulnerabilities, dict) and (vulnerabilities.get("available", True) is not False)
        py_observed = (
            isinstance(py_cat, dict)
            and bool(py_cat)
            and str(py_cat.get("status") or "").strip().casefold() not in ("unverified", "unknown")
        )
        resolved_pkgs = state.setdefault("resolved_packages", {})
        pending_update_keys = {k for k, _v in (pending_track_updates or {}).values()}
        for pkg_key, prev in list(tracked.items()):
            if pkg_key in seen_pkg_keys or pkg_key in pending_update_keys or not isinstance(prev, dict):
                continue
            pacman_key = _normalize_pkg_key(str(prev.get("pacman_package") or ""))
            if pacman_key and (pacman_key in seen_pkg_keys or pacman_key in pending_update_keys):
                continue
            if pkg_key in pending_fixes or (pacman_key and pacman_key in pending_fixes):
                continue
            # Keep manually followed entries that were never yet observed in an active scan until observed or fixed
            if prev.get("observed_in_scan") is False and (pkg_key in followed or (pacman_key and pacman_key in followed)):
                continue
            bucket = str(prev.get("bucket") or "active_system")
            bucket_scanned = (
                (bucket == "python_deps" and py_observed)
                or (bucket in ("active_system", "standby_kernel") and vulns_observed)
            )
            if not bucket_scanned:
                continue
            popped = tracked.pop(pkg_key, None)
            if isinstance(popped, dict):
                resolved_pkgs[pkg_key] = {
                    **popped,
                    "status": "resolved",
                    "resolved_at": now_iso,
                }

        return candidates

    def _build_issue_candidates(
        self,
        active_issues: list[dict[str, Any]] | None,
        *,
        has_package_vuln_data: bool,
    ) -> list[dict[str, Any]]:
        candidates: list[dict[str, Any]] = []
        for iss in (active_issues or ()):
            if not isinstance(iss, dict):
                continue
            if str(iss.get("domain") or "") != "security":
                continue
            if str(iss.get("status") or "active") != "active":
                continue
            rid = str(iss.get("rule_id") or "")
            if rid == "arch_pkg_vulnerabilities" and has_package_vuln_data:
                continue  # Avoid duplicate alert when per-package vulnerability cards already handle it
            sev = str(iss.get("severity") or "medium").casefold()
            confirmed = is_confirmed_threat(iss)
            is_malware = bool(
                rid.startswith("malware_")
                or rid in ("ransomware_note_detected", "realtime_ransomware_behavior", "suspicious_desktop_launcher")
            )
            is_realtime_threat = bool(
                rid in (
                    "guardian_self_tampered",
                    "realtime_suspicious_process",
                    "realtime_suspicious_network",
                    "realtime_privilege_escalation",
                    "realtime_password_access",
                    "realtime_cookie_access",
                    "persistence_changed",
                    "realtime_persistence_event",
                )
            )
            if not is_malware and not is_realtime_threat and sev not in ("critical", "high"):
                continue
            if rid == "malware_eicar_test":
                # Test signature: treat as normal/attention, never fake critical
                is_crit = False
            else:
                is_crit = bool(
                    (confirmed and (is_malware or sev == "critical"))
                    or rid in ("realtime_ransomware_behavior", "guardian_self_tampered")
                )

            sc = iss.get("simple_card") if isinstance(iss.get("simple_card"), dict) else build_issue_simple_card(iss)
            issue_key = str(iss.get("_issue_key") or iss.get("key") or iss.get("issue_key") or sc.get("card_key") or rid)
            title = str(sc.get("short_title") or iss.get("title_tr") or "Güvenlik uyarısı")
            summary_line = str(sc.get("affects_summary_tr") or iss.get("what_happened_tr") or "Yeni güvenlik bulgusu algılandı.")
            what_to_do = str(sc.get("what_to_do_tr") or iss.get("what_to_do_tr") or "Ayrıntılar için Güvenlik bölümünü aç.")
            tier = "critical" if is_crit else str(sc.get("severity_tier") or "attention")
            fp = issue_event_fingerprint(iss)
            candidates.append({
                "event_fingerprint": fp,
                "event_type": "new_security_finding",
                "issue_key": issue_key,
                "title": _clean_plain_line(title, 60),
                "body": _build_body(summary_line, what_to_do),
                "what_to_do_tr": what_to_do,
                "urgency": "critical" if is_crit else "normal",
                "severity_tier": tier,
                "category": SECURITY_ALERT_CATEGORY,
                "route_page": "security",
                "route_detail": issue_key,
                "replace_key": f"guardian-issue:{issue_key}",
                "critical": is_crit,
            })
        return candidates

    # ---- Evaluation & Delivery ----

    def evaluate(
        self,
        *,
        vulnerabilities: dict[str, Any] | None = None,
        extended_coverage: dict[str, Any] | None = None,
        active_issues: list[dict[str, Any]] | None = None,
        pending_updates: dict[str, Any] | None = None,
        deliver: bool = True,
        send_fn: Callable[[dict[str, Any]], bool] | None = None,
        now: datetime | None = None,
        workload_state: dict[str, Any] | None = None,
        defer_critical_in_quiet_hours: bool = False,
    ) -> dict[str, Any]:
        """Evaluate current Guardian security state, deduplicate, apply quiet-hours/game-mode, and notify."""
        now_dt = now or self._now_fn()
        now_iso = _now_iso(now_dt)
        policy = read_notification_policy(self.runtime_dir)
        wl = dict(workload_state) if isinstance(workload_state, dict) else dict(self._workload_fn() or {})

        quiet_active = bool(
            policy.get("quiet_hours_enabled", True)
            and is_within_quiet_hours(
                now_dt,
                str(policy.get("quiet_hours_start") or DEFAULT_QUIET_START),
                str(policy.get("quiet_hours_end") or DEFAULT_QUIET_END),
            )
        )
        game_active = bool(policy.get("respect_game_mode", True) and wl.get("gaming"))
        desktop_enabled = bool(policy.get("desktop_notifications", True))

        sender = send_fn or self._send_fn
        using_default_sender = sender is None
        if using_default_sender:
            from ..desktop_notifications import desktop_side_effects_allowed
            can_send_desktop = bool(deliver and desktop_side_effects_allowed())
            sender = _default_send_security_notification
        else:
            can_send_desktop = bool(deliver)

        delivered: list[dict[str, Any]] = []
        deferred: list[dict[str, Any]] = []
        flushed: list[dict[str, Any]] = []
        suppressed_duplicates = 0

        with self._state_file_lock():
            state = self._load_state_unlocked()
            sent_fps: dict[str, Any] = state["sent_fingerprints"]
            queue: list[dict[str, Any]] = state["deferred_queue"]
            queued_fps = {str(q.get("event_fingerprint") or "") for q in queue}

            has_pkg_data = bool(
                isinstance(vulnerabilities, dict) and (vulnerabilities.get("matched") or vulnerabilities.get("standby_kernel_vulnerabilities"))
            )
            pending_track_updates: dict[str, tuple[str, dict[str, Any]]] = {}
            pkg_candidates = self._build_package_candidates(
                state,
                vulnerabilities=vulnerabilities,
                extended_coverage=extended_coverage,
                pending_updates=pending_updates,
                now_iso=now_iso,
                pending_track_updates=pending_track_updates,
            )
            issue_candidates = self._build_issue_candidates(
                active_issues,
                has_package_vuln_data=has_pkg_data,
            )
            all_candidates = pkg_candidates + issue_candidates

            # 1) Flush deferred queue when neither quiet hours nor game mode is active
            if can_send_desktop and desktop_enabled and not quiet_active and not game_active and queue:
                # Deliver critical deferred items FIRST
                ordered_q = sorted(queue, key=lambda item: (0 if (item.get("urgency") == "critical" or item.get("critical")) else 1))
                remaining_q: list[dict[str, Any]] = []
                for item in ordered_q:
                    fp = str(item.get("event_fingerprint") or "")
                    if fp and fp in sent_fps:
                        continue
                    ok_send = False
                    try:
                        ok_send = bool(sender(dict(item)))
                    except Exception:
                        ok_send = False
                    if ok_send:
                        if fp:
                            sent_fps[fp] = {
                                "event_type": item.get("event_type"),
                                "route_detail": item.get("route_detail"),
                                "title": item.get("title"),
                                "urgency": item.get("urgency"),
                                "sent_at": now_iso,
                                "flushed_from_deferred": True,
                            }
                        flushed.append(dict(item))
                        state["recent_notifications"].append({
                            "event_fingerprint": fp,
                            "event_type": item.get("event_type"),
                            "title": item.get("title"),
                            "urgency": item.get("urgency"),
                            "route_page": item.get("route_page"),
                            "route_detail": item.get("route_detail"),
                            "sent_at": now_iso,
                        })
                    else:
                        remaining_q.append(item)
                state["deferred_queue"] = remaining_q
                queue = remaining_q
                queued_fps = {str(q.get("event_fingerprint") or "") for q in queue}

            # 2) Process new candidates
            def _commit_track_update(event_fp: str) -> None:
                upd = pending_track_updates.get(event_fp)
                if upd is not None:
                    t_key, t_val = upd
                    state["tracked_packages"][t_key] = t_val

            seen_in_cycle: set[str] = set()
            for cand in all_candidates:
                fp = str(cand.get("event_fingerprint") or "")
                if not fp or fp in seen_in_cycle:
                    continue
                seen_in_cycle.add(fp)
                if fp in sent_fps:
                    _commit_track_update(fp)
                    suppressed_duplicates += 1
                    continue
                if fp in queued_fps:
                    _commit_track_update(fp)
                    suppressed_duplicates += 1
                    continue

                if not can_send_desktop:
                    continue

                is_crit = bool(cand.get("urgency") == "critical" or cand.get("critical"))
                if not desktop_enabled and not is_crit:
                    continue

                in_defer_window = quiet_active or game_active
                defer_reason = "game_mode" if game_active else ("quiet_hours" if quiet_active else "")

                must_defer = False
                if in_defer_window:
                    if is_crit:
                        must_defer = bool(defer_critical_in_quiet_hours and quiet_active and not game_active)
                    else:
                        must_defer = True

                if must_defer:
                    queued_item = dict(cand)
                    queued_item["deferred_reason"] = defer_reason
                    queued_item["queued_at"] = now_iso
                    queue.append(queued_item)
                    queued_fps.add(fp)
                    deferred.append(queued_item)
                    _commit_track_update(fp)
                    continue

                # Attempt immediate delivery
                ok_send = False
                try:
                    ok_send = bool(sender(dict(cand)))
                except Exception:
                    ok_send = False

                if ok_send:
                    sent_fps[fp] = {
                        "event_type": cand.get("event_type"),
                        "route_detail": cand.get("route_detail"),
                        "title": cand.get("title"),
                        "urgency": cand.get("urgency"),
                        "sent_at": now_iso,
                    }
                    delivered.append(dict(cand))
                    _commit_track_update(fp)
                    state["recent_notifications"].append({
                        "event_fingerprint": fp,
                        "event_type": cand.get("event_type"),
                        "title": cand.get("title"),
                        "urgency": cand.get("urgency"),
                        "route_page": cand.get("route_page"),
                        "route_detail": cand.get("route_detail"),
                        "sent_at": now_iso,
                    })
                elif is_crit:
                    # Critical events are NEVER lost even if desktop delivery temporarily failed!
                    queued_item = dict(cand)
                    queued_item["deferred_reason"] = defer_reason or "delivery_retry"
                    queued_item["queued_at"] = now_iso
                    queue.append(queued_item)
                    queued_fps.add(fp)
                    deferred.append(queued_item)
                    _commit_track_update(fp)

            self._save_state_unlocked(state, now_dt=now_dt)
            deferred_size = len(state["deferred_queue"])

        return {
            "ok": True,
            "delivered": delivered,
            "deferred": deferred,
            "flushed": flushed,
            "suppressed_duplicates": suppressed_duplicates,
            "quiet_hours_active": quiet_active,
            "game_mode_active": game_active,
            "deferred_queue_size": deferred_size,
        }

    def flush_deferred(
        self,
        *,
        send_fn: Callable[[dict[str, Any]], bool] | None = None,
        now: datetime | None = None,
        workload_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Flush queued deferred notifications once quiet hours and game mode are inactive."""
        return self.evaluate(
            vulnerabilities=None,
            extended_coverage=None,
            active_issues=None,
            pending_updates=None,
            deliver=True,
            send_fn=send_fn,
            now=now,
            workload_state=workload_state,
        )
