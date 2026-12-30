"""Phase 5 General-Purpose Automation, Persistent Scheduler, and Resumable Workflow Engine.

Architecture & Safety Invariants:
- Single authoritative SQLite store (`tasks.sqlite3`, WAL mode, `0o600`): extends existing
  TaskStore database with `automation_tasks`, `automation_runs`, and `automation_steps`.
- Timezone: `Europe/Istanbul` (`zoneinfo.ZoneInfo("Europe/Istanbul")`) for all human schedules.
- Atomic claim (`BEGIN IMMEDIATE` + `claim_token` + `fcntl.flock` lockfile) prevents duplicate
  execution between the running GUI and the background `yaver --run-due-jobs` tick.
- Background execution when GUI is closed uses ONE static, user-scoped `systemd --user` timer
  (`yaver-zamanlayici.timer` -> `yaver-zamanlayici.service`, `Persistent=true`, `WakeSystem=false`).
  AI models NEVER write or modify systemd units or Polkit rules (`SECURITY.md` §10).
- Zero idle AI consumption: scheduling, conditional checks, reminders, and local steps run
  100% deterministically without waking any AI provider.
- Offline & quota-aware deferral: network/AI tasks defer cleanly to `deferred_offline` or
  `deferred_quota` without burning retries or silently switching to paid `openai_api`.
- Publishing and R2/R3 system mutations ALWAYS pause at `awaiting_user_approval`.
"""
from __future__ import annotations
from ..paths import project_root as _yaver_root

from contextlib import closing
import calendar
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import math
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from typing import Any, Callable
from zoneinfo import ZoneInfo

from .automation_archive import AutomationArchive
from .contracts import CapabilitySpec, RiskLevel
from ..security import PolicyError

TZ_ISTANBUL = ZoneInfo("Europe/Istanbul")

VALID_TASK_TYPES = frozenset(("one_time", "recurring", "conditional", "workflow"))
VALID_MISFIRE_POLICIES = frozenset(("coalesce", "skip", "run_once"))
VALID_EXECUTION_CLASSES = frozenset(("local_only", "network", "ai_required"))
VALID_STATUSES = frozenset((
    "active", "paused", "completed", "failed", "cancelled",
    "awaiting_approval", "deferred_offline", "deferred_quota",
))

# Strictly read-only / reminder / research capabilities safe for unattended Advice-mode automation
SAFE_ADVICE_AUTOMATION_CAPS = frozenset((
    "reminder.notify",
    "web.search",
    "web.read_pages",
    "web.fetch_news",
    "web.search_images",
    "system.summary",
    "system.hardware_inventory",
    "system.disk_usage",
    "system.disks_inspect",
    "system.check_updates",
    "files.list",
    "files.read_text",
    "video.verify_output",
    "guardian.scan",
    "agent.research_summary",
))

# Capabilities that ALWAYS require explicit user approval before execution (never unattended)
APPROVAL_REQUIRED_CAP_PREFIXES = (
    "admin.",
    "packages.",
    "publish.",
    "browser.",
    "desktop.",
    "interaction.",
    "kde.",
    "mcp.",
    "video.record_screen",
    "video.render_",
    "video.tts_export",
    "files.trash",
    "files.move",
    "files.write_",
    "files.patch_",
    "files.rename",
    "files.organize",
    "files.export_",
    "archive.",
    "office.",
    "system.service_",
)

LOGIN_SCHEDULES = {
    "every_login": "Her oturum açılışında",
    "first_login_of_day": "Günün ilk oturum açılışında (TSİ)",
}
MISFIRE_LABELS = {
    "coalesce": "İlk fırsatta bir kez çalıştır",
    "run_once": "İlk fırsatta bir kez çalıştır",
    "skip": "Kaçırılan çalışmayı atla",
}

_SYSTEMD_TIMER_NAME = "yaver-zamanlayici.timer"
_SYSTEMD_SERVICE_NAME = "yaver-zamanlayici.service"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_istanbul() -> datetime:
    return datetime.now(TZ_ISTANBUL)


def to_iso_utc(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def parse_iso_dt(raw: str | None) -> datetime | None:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ_ISTANBUL)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def current_results(items, *, previous=False, now=None):
    """Keep history untouched. Only load artwork tied to the official store ID."""
    now = now or now_utc()
    result = []
    for item in items if isinstance(items, list) else ():
        if not isinstance(item, dict):
            continue
        end = parse_iso_dt(item.get("ends_at"))
        if end and end <= now:
            continue
        row = dict(item)
        if previous:
            row["is_new"] = False
        if not end:
            row["ends_at"] = ""
        app = re.fullmatch(r"https://store[.]steampowered[.]com/app/([0-9]{1,12})(?:/[^?#]*)?(?:[?#].*)?", str(row.get("url") or ""))
        existing_img = str(row.get("image_url") or "").strip()
        is_official_steam_cdn = bool(re.match(
            r"^https://(?:shared\.(?:fastly|akamai)\.steamstatic\.com|cdn\.(?:cloudflare|akamai)\.steamstatic\.com)/store_item_assets/steam/apps/\d+/",
            existing_img,
        ))
        if app:
            row["image_url"] = (
                existing_img
                # The 120 px search thumbnail is unreadable on a card; older records carry it.
                if is_official_steam_cdn and "/capsule_sm_" not in existing_img
                else f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app[1]}/header.jpg"
            )
        else:
            row["image_url"] = ""
        result.append(row)
    return result


_STEAM_APP_URL_RE = re.compile(r"^https://store[.]steampowered[.]com/app/([0-9]{1,12})(?:/|$)")


def _campaign_key(item):
    url = str(item.get("url") or "")
    if match := _STEAM_APP_URL_RE.match(url):
        kind = item.get("offer_kind") or ("free_weekend" if item.get("item_type") == "temporary_free" else "")
        return f"steam:{match[1]}:{kind}"
    return url


def _steam_offer_notification_key(item):
    if not item.get("steam_app_id") or item.get("offer_kind") == "free_to_play":
        return ""
    return f"{_campaign_key(item)}:{item.get('ends_at') or ''}"


def ended_results(previous_items, current_items, already_ended=(), *, now=None, details=None):
    """Split earlier campaigns that are not in the current list into (still_free, ended).

    Missing from a short search page is not proof that an offer ended: an earlier Steam offer counts as
    ended only with a passed end date or an official "not free" answer. No answer means no claim.
    """
    now = now or now_utc()
    current = {_campaign_key(x) for x in current_items if isinstance(x, dict)}
    gone, unknown = [], []
    for item in previous_items if isinstance(previous_items, list) else ():
        if not isinstance(item, dict) or not item.get("url") or _campaign_key(item) in current:
            continue
        end = parse_iso_dt(item.get("ends_at"))
        if end and end <= now:
            gone.append(dict(item, ended_at=str(item["ends_at"])))
        elif (_STEAM_APP_URL_RE.match(str(item["url"]))
              and item.get("offer_kind") != "free_weekend"
              and item.get("item_type") != "temporary_free"):
            unknown.append(dict(item))
    still = []
    if unknown:
        if details is None:
            from ..network.public_search import steam_store_details as details
        found = details([_STEAM_APP_URL_RE.match(x["url"]).group(1) for x in unknown])
        for item in unknown:
            info = found.get(_STEAM_APP_URL_RE.match(item["url"]).group(1)) or {}
            if info.get("free") is False:
                gone.append(dict(item, ended_at=to_iso_utc(now), ended_at_is_observation=True))
            elif info.get("free") and (
                not item.get("offer_kind") or item.get("offer_kind") == info.get("offer_kind")
            ):
                still.append(dict(item, is_new=False, ends_at=info.get("ends_at") or item.get("ends_at") or "",
                                  image_url=info.get("image_url") or item.get("image_url") or ""))
    live = current | {_campaign_key(x) for x in still}
    kept, seen = [], set()
    for item in [*gone, *(x for x in already_ended or () if isinstance(x, dict))]:
        url = str(item.get("url") or "")
        key = _campaign_key(item)
        if not url or key in live or key in seen:
            continue
        seen.add(key)
        kept.append(dict(item, is_new=False))
    return still, kept[:8]


def format_istanbul(raw: str | datetime | None) -> str:
    if isinstance(raw, datetime):
        dt = raw
    else:
        dt = parse_iso_dt(raw)
    if dt is None:
        return "—"
    return dt.astimezone(TZ_ISTANBUL).strftime("%d.%m.%Y %H:%M")


def _parse_cron_field(expr: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in str(expr or "*").split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            base, step_s = part.split("/", 1)
            step = max(1, int(step_s))
        else:
            base = part
        if base == "*":
            out.update(range(lo, hi + 1, step))
        elif "-" in base:
            a, b = base.split("-", 1)
            out.update(range(max(lo, int(a)), min(hi, int(b)) + 1, step))
        else:
            v = int(base)
            if lo <= v <= hi:
                out.add(v)
    return out


def compute_next_run(
    schedule: dict[str, Any],
    *,
    after_utc: datetime | None = None,
) -> datetime | None:
    """Compute the next scheduled UTC datetime in Europe/Istanbul timezone."""
    ref_utc = after_utc or now_utc()
    ref_tr = ref_utc.astimezone(TZ_ISTANBUL)
    kind = str(schedule.get("kind") or "once").strip().lower()

    if kind == "immediate":
        return ref_utc

    if kind in ("once", "one_time"):
        if schedule.get("run_at"):
            dt = parse_iso_dt(str(schedule["run_at"]))
            return dt
        delay_s = float(schedule.get("delay_seconds") or 0)
        if delay_s > 0:
            return ref_utc + timedelta(seconds=delay_s)
        return ref_utc + timedelta(seconds=5)

    if kind == "interval":
        sec = max(30, int(schedule.get("interval_seconds") or 300))
        return ref_utc + timedelta(seconds=sec)

    if kind == "daily":
        hhmm = str(schedule.get("time_hhmm") or "09:00").strip()
        m = re.match(r"^(\d{1,2}):(\d{2})$", hhmm)
        hour = max(0, min(23, int(m.group(1)))) if m else 9
        minute = max(0, min(59, int(m.group(2)))) if m else 0
        cand = ref_tr.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if cand <= ref_tr:
            cand += timedelta(days=1)
        return cand.astimezone(timezone.utc)

    if kind == "weekly":
        hhmm = str(schedule.get("time_hhmm") or "09:00").strip()
        m = re.match(r"^(\d{1,2}):(\d{2})$", hhmm)
        hour = max(0, min(23, int(m.group(1)))) if m else 9
        minute = max(0, min(59, int(m.group(2)))) if m else 0
        raw_days = schedule.get("days_of_week") or [0]
        days = sorted({int(d) % 7 for d in raw_days}) or [0]
        for offset in range(0, 8):
            cand = (ref_tr + timedelta(days=offset)).replace(hour=hour, minute=minute, second=0, microsecond=0)
            if cand.weekday() in days and cand > ref_tr:
                return cand.astimezone(timezone.utc)
        return (ref_tr + timedelta(days=7)).astimezone(timezone.utc)

    if kind == "monthly":
        hhmm = str(schedule.get("time_hhmm") or "09:00").strip()
        m = re.match(r"^(\d{1,2}):(\d{2})$", hhmm)
        hour = max(0, min(23, int(m.group(1)))) if m else 9
        minute = max(0, min(59, int(m.group(2)))) if m else 0
        target_day = max(1, min(31, int(schedule.get("day_of_month") or 1)))
        year, month = ref_tr.year, ref_tr.month
        for _ in range(14):
            last_day = calendar.monthrange(year, month)[1]
            eff_day = min(target_day, last_day)
            cand = ref_tr.replace(year=year, month=month, day=eff_day, hour=hour, minute=minute, second=0, microsecond=0)
            if cand > ref_tr:
                return cand.astimezone(timezone.utc)
            month += 1
            if month > 12:
                month = 1
                year += 1
        return (ref_tr + timedelta(days=30)).astimezone(timezone.utc)

    if kind == "cron":
        expr = str(schedule.get("cron") or "").strip()
        parts = expr.split()
        if len(parts) != 5:
            return ref_utc + timedelta(hours=1)
        try:
            mins = _parse_cron_field(parts[0], 0, 59)
            hours = _parse_cron_field(parts[1], 0, 23)
            doms = _parse_cron_field(parts[2], 1, 31)
            months = _parse_cron_field(parts[3], 1, 12)
            # Cron dow: 0=Sunday..6=Saturday -> map to Python weekday (Mon=0..Sun=6)
            raw_dows = _parse_cron_field(parts[4].replace("7", "0"), 0, 6)
            dows = {(d - 1) % 7 for d in raw_dows}
        except Exception:
            return ref_utc + timedelta(hours=1)
        cand = (ref_tr + timedelta(minutes=1)).replace(second=0, microsecond=0)
        # Bound search to 370 days (fast stepping by month/day/hour)
        limit = ref_tr + timedelta(days=370)
        while cand <= limit:
            if cand.month not in months:
                nxt_month = cand.month + 1
                nxt_year = cand.year + (1 if nxt_month > 12 else 0)
                nxt_month = 1 if nxt_month > 12 else nxt_month
                cand = cand.replace(year=nxt_year, month=nxt_month, day=1, hour=0, minute=0)
                continue
            if cand.day not in doms or cand.weekday() not in dows:
                cand = (cand + timedelta(days=1)).replace(hour=0, minute=0)
                continue
            if cand.hour not in hours:
                cand = (cand + timedelta(hours=1)).replace(minute=0)
                continue
            if cand.minute not in mins:
                cand += timedelta(minutes=1)
                continue
            return cand.astimezone(timezone.utc)
        return None

    return None


METRIC_LABELS_TR: dict[str, str] = {
    "cpu_temp_c": "İşlemci sıcaklığı (°C)",
    "gpu_edge_c": "Ekran kartı sıcaklığı (°C)",
    "nvme_temp_c": "NVMe disk sıcaklığı (°C)",
    "cpu_percent": "İşlemci kullanımı (%)",
    "ram_percent": "Bellek kullanımı (%)",
    "ram_avail_pct": "Boş bellek (%)",
    "disk_percent": "Disk kullanımı (%)",
    "disk_root_pct": "Disk kullanımı (%)",
    "file_exists": "Dosya varlığı",
    "network_online": "Ağ bağlantısı",
}


def describe_schedule_tr(schedule: dict[str, Any], condition: dict[str, Any] | None = None) -> str:
    kind = str(schedule.get("kind") or "once").strip().lower()
    if condition and condition.get("metric"):
        metric_key = str(condition.get("metric"))
        metric = METRIC_LABELS_TR.get(metric_key, metric_key)
        op = str(condition.get("op") or ">=")
        val = condition.get("threshold")
        if metric_key == "network_online":
            return f"Koşullu: {metric}"
        if metric_key == "file_exists":
            return f"Koşullu: {metric} ({condition.get('path') or ''})"
        words = {">=": "en az {}", ">": "{} üstünde", "<=": "en çok {}", "<": "{} altında", "==": "tam {}"}.get(op, op + " {}")
        number = f"{val:g}".replace(".", ",") if isinstance(val, (int, float)) and not isinstance(val, bool) else str(val)
        return f"Koşullu: {metric} {words.format(number)}"
    if kind in LOGIN_SCHEDULES:
        return LOGIN_SCHEDULES[kind]

    if kind == "immediate":
        return "Hemen (anında)"
    if kind in ("once", "one_time"):
        if schedule.get("run_at"):
            return f"Tek seferlik · {format_istanbul(str(schedule['run_at']))}"
        delay = int(schedule.get("delay_seconds") or 0)
        if delay >= 3600 and delay % 3600 == 0:
            return f"Tek seferlik ({delay // 3600} saat sonra)"
        if delay >= 60 and delay % 60 == 0:
            return f"Tek seferlik ({delay // 60} dakika sonra)"
        return f"Tek seferlik ({delay} saniye sonra)" if delay else "Tek seferlik"
    if kind == "interval":
        sec = int(schedule.get("interval_seconds") or 300)
        if sec >= 86400 and sec % 86400 == 0:
            return f"Her {sec // 86400} günde bir"
        if sec >= 3600 and sec % 3600 == 0:
            return f"Her {sec // 3600} saatte bir"
        if sec >= 60 and sec % 60 == 0:
            return f"Her {sec // 60} dakikada bir"
        return f"Her {sec} saniyede bir"
    if kind == "daily":
        return f"Her gün {schedule.get('time_hhmm') or '09:00'} (TSİ)"
    if kind == "weekly":
        day_names = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]
        days = [day_names[int(d) % 7] for d in (schedule.get("days_of_week") or [0])]
        return f"Haftalık ({', '.join(days)}) {schedule.get('time_hhmm') or '09:00'} (TSİ)"
    if kind == "monthly":
        dom = max(1, min(31, int(schedule.get("day_of_month") or 1)))
        return f"Aylık (ayın {dom}. günü) {schedule.get('time_hhmm') or '09:00'} (TSİ)"
    if kind == "cron":
        return f"Özel takvim: {schedule.get('cron') or '* * * * *'} (TSİ)"
    return "Özel zamanlama"


def graphical_logins() -> list[tuple[str, datetime]]:
    """Read real local desktop login identities from logind, including under the user timer."""
    from .system_ops import run_safe_argv

    logins = []
    try:
        result = run_safe_argv(["/usr/bin/loginctl", "list-sessions", "--json=short"], timeout_s=1)
        if result["exit_code"] != 0:
            return []
        sessions = json.loads(result["output"])
        boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except (OSError, ValueError, PolicyError):
        return []
    for session in (row for row in sessions if row.get("uid") == os.getuid() and row.get("seat")
                    and row.get("class") == "user"):
        session_id = str(session.get("session", ""))
        if not re.fullmatch(r"[A-Za-z0-9]+", session_id):
            continue
        try:
            result = run_safe_argv(["/usr/bin/env", "TZ=UTC", "/usr/bin/loginctl", "show-session", session_id, "-p", "Type",
                                    "-p", "Remote", "-p", "Timestamp", "-p", "TimestampMonotonic"], timeout_s=1)
            props = dict(line.split("=", 1) for line in result["output"].splitlines() if "=" in line)
            if props.get("Type") not in ("wayland", "x11") or props.get("Remote") != "no":
                continue
            stamp = datetime.strptime(props["Timestamp"].split(" ", 1)[1], "%Y-%m-%d %H:%M:%S %Z").replace(tzinfo=timezone.utc)
            logins.append((f"{boot_id}:{session_id}:{props['TimestampMonotonic']}", stamp.astimezone(timezone.utc)))
        except (KeyError, ValueError, OSError, PolicyError):
            continue
    return sorted(logins, key=lambda event: event[1])


def check_network_online(timeout_s: float = 1.5) -> bool:
    """Check network connectivity via NetworkManager D-Bus (Connectivity==4) with fast fallback."""
    if os.environ.get("YAVER_SIMULATE_OFFLINE") == "1":
        return False
    try:
        r = subprocess.run(
            [
                "/usr/bin/busctl", "--system", "get-property",
                "org.freedesktop.NetworkManager",
                "/org/freedesktop/NetworkManager",
                "org.freedesktop.NetworkManager",
                "Connectivity",
            ],
            capture_output=True, text=True, timeout=1.5, check=False,
        )
        if r.returncode == 0 and r.stdout.strip().startswith("u "):
            val = int(r.stdout.strip().split()[1])
            # NM_CONNECTIVITY_FULL=4, LIMITED=3, PORTAL=2, NONE=1
            return val >= 3
    except Exception:
        pass
    try:
        with socket.create_connection(("1.1.1.1", 443), timeout=timeout_s):
            return True
    except OSError:
        return False


def send_kde_notification(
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
    """Send a concise native KDE Plasma Wayland desktop notification with Yaver icon & click routing."""
    from ..desktop_notifications import send_desktop_notification
    return send_desktop_notification(
        title,
        body,
        urgency=urgency,
        app_name=app_name,
        category=category,
        route_page=route_page,
        detail_id=detail_id,
        failed=failed,
        replace_key=replace_key,
    )


_RESEARCH_TASK_CUE_RE = re.compile(
    r"(?i)\b(?:araştır\w*|arastir\w*|takip\s+et\w*|haber\w*|gündem\w*|gundem\w*|özet\w*|ozet\w*|"
    r"fiyat\w*|kampanya\w*|indirim\w*|ücretsiz\w*|ucretsiz\w*|stok\w*|sürüm\w*|surum\w*|versiyon\w*|"
    r"karşılaştır\w*|karsilastir\w*|kontrol\s+et\w*|bul\w*|tara\w*|"
    r"güncel\s+kur\w*|guncel\s+kur\w*|döviz\w*|doviz\w*|duyuru\w*|bülten\w*|bulten\w*|"
    r"çıktı\s+mı|cikti\s+mi|yayınlandı\s+mı|yayinlandi\s+mi|research|news|price|release|monitor)\b"
)

_PRICE_EXTRACT_RE = re.compile(
    r"(?:(?:₺|TL|TRY|USD|\$|EUR|€)\s*(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?))"
    r"|(?:(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s*(?:₺|TL|TRY|USD|\$|EUR|€))",
    re.IGNORECASE,
)


_CLOCK_RE = re.compile(
    r"(?i)(?:\b(?P<part>sabah|öğlen|ogle[nm]?|öğle|akşam|aksam|gece)\s+(?:saat\s+)?)?"
    r"(?:\bsaat(?:iyle|\s+ile)?\s+(?:[a-zçğıöşü]+\s+saatiyle\s+)?)?"
    r"(?<![\d.:])(?P<h>2[0-3]|[01]?\d)(?!\d)(?:[.:](?P<m>[0-5]\d))?(?:\s*['’]?\s*(?:de|da|te|ta|'de|'da|'te|'ta)\b)?"
)
_LOGIN_WORDS_RE = re.compile(r"(?i)(?:oturum|giriş\s+yap|giris\s+yap|açılış|acilis|açılınca|acilinca|login|başlangıçta|baslangicta)")


def explicit_clock_time(text: str) -> str | None:
    """'22.00'de', 'saat 21:30', 'akşam 7 de', 'sabah 9'da' -> 'HH:MM' (Europe/Istanbul wall clock)."""
    raw = str(text or "")
    for m in _CLOCK_RE.finditer(raw):
        h_s, m_s, part = m.group("h"), m.group("m"), (m.group("part") or "").casefold()
        whole = m.group(0)
        has_marker = bool(m_s) or bool(part) or bool(re.search(r"(?i)saat", whole)) or bool(
            re.search(r"(?i)\d\s*['’]?\s*(?:de|da|te|ta)\b", whole))
        if not has_marker:
            continue
        tail = raw[m.end():m.end() + 12].casefold()
        if re.match(r"\s*(?:dakika|dk|saniye|sn|saat\b|gün|gun|tl|₺|%|kez|defa|kere|ve\s+üzeri)", tail):
            continue
        hour, minute = int(h_s), int(m_s or 0)
        if part in ("akşam", "aksam", "gece") and 1 <= hour <= 11:
            hour += 12
        elif part in ("öğlen", "öğle", "oglen", "ogle", "oglem") and 1 <= hour <= 5:
            hour += 12
        return f"{hour:02d}:{minute:02d}"
    return None


def _align_schedule_to_stated_time(sched: dict[str, Any], title: str, description: str) -> dict[str, Any]:
    """The owner's words decide the clock: a login or clockless schedule never replaces '22.00'de'."""
    text = f"{title} {description}"
    hhmm = explicit_clock_time(text)
    kind = str(sched.get("kind") or "")
    if not hhmm:
        return sched
    if kind in LOGIN_SCHEDULES and not _LOGIN_WORDS_RE.search(text):
        return {"kind": "daily", "time_hhmm": hhmm, "aligned_from": kind}
    if kind in ("daily", "weekly", "monthly") and str(sched.get("time_hhmm") or "") != hhmm:
        out = dict(sched)
        out["aligned_from_time"] = str(sched.get("time_hhmm") or "")
        out["time_hhmm"] = hhmm
        return out
    return sched


_RELEVANCE_STOP = frozenset("""
ve veya ile için icin olan olanlar şu bu o ki de da mi mı mu mü var varsa bak araştır arastir bildir
haber haberler son güncel guncel bugün bugun her gün gun günlük gunluk takip takibi kontrol et edin
the and for with from this that what about new news latest
""".split())

# Generic category/intent words that must NEVER satisfy relevance on their own when the query/keywords
# also name a specific platform, brand, or subject (e.g. "Steam" + "ücretsiz oyun" must not match "Kick GTA 6 ücretsiz oyun").
_GENERIC_TOPIC_STEMS = frozenset({
    "ücrets", "ucrets", "bedava", "oyun", "oyunla", "oyunu", "kampan", "indiri", "fiyat", "fiyatl",
    "promos", "etkinl", "hafta", "sonu", "yayın", "yayin", "canlı", "canli", "izle", "nasıl", "nasil",
    "alınır", "alinir", "edinil", "nedir", "free", "game", "games", "promo", "offer", "deal", "deals",
    "stream", "price", "discou", "giveaw",
})


_PRICE_DEAL_STEMS = frozenset({
    "fiyat", "fiyatl", "indiri", "kampan", "price", "discou", "offer", "deal", "deals",
})
_PRICE_AMOUNT_RE = re.compile(r"\b\d[\d.,]*\s*(?:tl|₺|try|usd|eur|€|\$)\b", re.IGNORECASE)


def _extract_stems(text: str) -> set[str]:
    return {
        w[:6]
        for w in re.findall(r"[0-9a-zçğıöşüâîû]+", str(text or "").casefold())
        if len(w) >= 4 and w not in _RELEVANCE_STOP
    }


def _topic_terms(*texts: str) -> set[str]:
    terms: set[str] = set()
    for t in texts:
        terms |= _extract_stems(t)
    return terms


def _is_relevant(
    item: dict[str, Any],
    anchors: set[str],
    terms: set[str],
    *,
    keyword_groups: list[set[str]] | None = None,
) -> bool:
    blob = " ".join(str(item.get(k) or "") for k in ("title", "snippet", "url", "page_excerpt")).casefold()
    words = {w[:6] for w in re.findall(r"[0-9a-zçğıöşüâîû]+", blob) if len(w) >= 4}
    # When explicit multi-entry keywords are provided (e.g. ["Steam", "ücretsiz oyun"]),
    # every non-empty keyword group must match (AND across groups, OR within a phrase's stems)
    # so an unrelated article matching only "ücretsiz oyun" without "Steam" is strictly rejected.
    if keyword_groups:
        valid_groups = [g for g in keyword_groups if g]
        if valid_groups:
            return all(bool(g & words) for g in valid_groups)
    # Single anchor set or general query terms: if distinguishing entity stems exist alongside
    # generic words ("oyun", "ücretsiz", "kampanya"), require at least one distinguishing stem!
    pool = anchors if anchors else terms
    if not pool:
        return True
    specific = pool - _GENERIC_TOPIC_STEMS
    if specific:
        if not (specific & words):
            return False
        generic = pool & _GENERIC_TOPIC_STEMS
        if not generic or bool(generic & words) or len(specific & words) >= 2:
            return True
        # A price/deal query ("Ürün X fiyat") is also satisfied when the matching entity
        # lists an explicit discount/campaign/currency price ("İndirimli — 18.900 TL").
        if generic & _PRICE_DEAL_STEMS and (bool(words & _PRICE_DEAL_STEMS) or bool(_PRICE_AMOUNT_RE.search(blob))):
            return True
        return False
    return bool(pool & words)


_EXCLUDE_AFTER_RE = re.compile(
    r"(?i)([^.;:!?\n]+?)\s+(?:hariç(?:\s+tut)?|haric(?:\s+tut)?|dışında|disinda|dâhil\s+etme|dahil\s+etme|"
    r"dahil\s+edilmesin|olmasın|olmasin|istemiyorum|gösterme|gosterme)\b")
_EXCLUDE_BEFORE_RE = re.compile(r"(?i)\b(?:except|excluding|not\s+including|without)\s+([^.;:!?\n]+)")
_EXCLUDE_SPLIT_RE = re.compile(r"(?i)\s*(?:,|\bve\b|\bveya\b|\bya\s+da\b|\band\b|\bor\b)\s*")
_EXCLUDE_FILLER = frozenset("ama fakat lütfen lutfen ancak sadece yalnız yalniz ise the a an any".split())


_TYPE_EXCLUSION_PATTERNS = (
    ("dlc", r"\bdlc\b|ek\s+paket|eklenti|starter\s+pack|add-?on"),
    ("demo", r"\bdemo\b|deneme\s+s[üu]r[üu]m"),
    ("temporary_free", r"free\s+weekend|[üu]cretsiz\s+hafta\s+sonu|hafta\s+sonu|ge[çc]ici\s+(?:oynama|promosyon|eri[şs]im)"),
)


_EXCLUDE_VERB_RE = re.compile(r"(?i)\bexclud\w*\s+([^.;:!?\n]+)")


def _excluded_item_types(*texts: str) -> set[str]:
    """Product types the request explicitly excludes, matched against structured ``item_type`` fields."""
    out: set[str] = set()
    for t in texts:
        clauses = [m.group(1) for rx in (_EXCLUDE_AFTER_RE, _EXCLUDE_BEFORE_RE, _EXCLUDE_VERB_RE) for m in rx.finditer(t or "")]
        for clause in clauses:
            for kind, pat in _TYPE_EXCLUSION_PATTERNS:
                if re.search(pat, clause, re.I):
                    out.add(kind)
    return out


def _stem5(w: str) -> str:
    return w[:5]


def _user_exclusions(*texts: str) -> list[frozenset[str]]:
    """Phrases the user asked to leave out ("X hariç", "X dışında", "X dahil etme", "except X"), each as the
    set of its word stems. Generic: no topic-specific vocabulary."""
    out: list[frozenset[str]] = []
    all_clauses: list[str] = []
    topic_stems: set[str] = set()
    for text in texts:
        t = str(text or "")
        rest_parts: list[str] = []
        for m in _EXCLUDE_AFTER_RE.finditer(t):
            # "Linux haberleri, Ubuntu haberleri hariç": only the segment right before the keyword is excluded.
            head, _sep, last = m.group(1).rpartition(",")
            all_clauses.append(last)
            rest_parts.append(head)
        for m in _EXCLUDE_BEFORE_RE.finditer(t):
            first, _sep, tail = m.group(1).partition(",")
            all_clauses.append(first)
            rest_parts.append(tail)
        rest = " ".join([_EXCLUDE_BEFORE_RE.sub(" ", _EXCLUDE_AFTER_RE.sub(" ", t))] + rest_parts)
        topic_stems |= {_stem5(w) for w in re.findall(r"[0-9a-zçğıöşüâîû]+", rest.casefold()) if len(w) >= 3}
    for clause in all_clauses:
        if True:
            for part in _EXCLUDE_SPLIT_RE.split(clause):
                words = [w for w in re.findall(r"[0-9a-zçğıöşüâîû]+", part.casefold())
                         if len(w) >= 3 and w not in _EXCLUDE_FILLER]
                words = words[-4:]
                if words:
                    # Words that also describe the overall topic ("Linux haberleri, Ubuntu haberleri hariç")
                    # are not what is excluded; the distinguishing words are.
                    stems = frozenset(_stem5(w) for w in words)
                    stems = (stems - topic_stems) or stems
                    if stems not in out:
                        out.append(stems)
    return out


def _apply_user_exclusions(items: list[dict[str, Any]], exclusions: list[frozenset[str]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not exclusions:
        return items, []
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for it in items:
        blob = " ".join(str(it.get(k) or "") for k in ("title", "snippet")).casefold()
        stems = {_stem5(w) for w in re.findall(r"[0-9a-zçğıöşüâîû]+", blob) if len(w) >= 3}
        (dropped if any(ex <= stems for ex in exclusions) else kept).append(it)
    return kept, dropped


_CURRENT_STATE_RE = re.compile(
    r"(?i)(?:şu an|şuan|o anda|şimdi|aktif|güncel|bugün|bu hafta|çalışma anında|anlık|h[âa]lihaz[ıi]rda|"
    r"\b(?:latest|recent|newest|son\s+(?:\d+\s+)?(?:gelişme|haber|durum|yenilik)\w*)\b|"
    r"ücretsiz\s+edinilebilen|ücretsiz\s+olan|bedava\s+olan|current(?:ly)?|right now|today|active)"
)
_PRIMARY_PROVIDER_RE = re.compile(r"(?i)(?:resmî|resmi|official)")


def _prioritize_current_sources(items: list[dict[str, Any]], query: str, goal: str, *,
                                now: datetime | None = None, max_age_days: int = 21) -> tuple[list[dict[str, Any]], int]:
    """Primary/official sources first, newest next. For goals about the current state, dated items older than
    `max_age_days` are dropped (undated items are kept and judged by relevance elsewhere)."""
    now = now or datetime.now(timezone.utc)
    current = bool(_CURRENT_STATE_RE.search(f"{query} {goal}"))
    kept: list[dict[str, Any]] = []
    dropped = 0
    for it in items:
        dt = parse_iso_dt(str(it.get("published") or ""))
        if current and dt is not None and (dt > now + timedelta(hours=1) or now - dt > timedelta(days=max_age_days)):
            dropped += 1
            continue
        kept.append(it)

    def rank(it: dict[str, Any]) -> tuple[int, float]:
        primary = bool(_PRIMARY_PROVIDER_RE.search(str(it.get("provider") or "")))
        dt = parse_iso_dt(str(it.get("published") or ""))
        return (0 if primary else 1, -(dt.timestamp() if dt else 0.0))

    kept.sort(key=rank)
    return kept, dropped


def _looks_like_research_task(title: str, description: str) -> bool:
    combined = f"{title} {description}".strip()
    return bool(_RESEARCH_TASK_CUE_RE.search(combined))


def _parse_numeric_price(raw: str) -> float | None:
    s = str(raw or "").strip()
    if not s:
        return None
    # Handle Turkish thousands dot + decimal comma (e.g. "12.499,90" -> 12499.90)
    if "." in s and "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif "." in s and re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
        s = s.replace(".", "")
    elif "," in s:
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+", s):
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    try:
        val = float(s)
        return val if val > 0 else None
    except ValueError:
        return None


def _extract_prices_from_text(text: str) -> list[float]:
    prices: list[float] = []
    for m in _PRICE_EXTRACT_RE.finditer(str(text or "")):
        raw = m.group(1) or m.group(2) or ""
        val = _parse_numeric_price(raw)
        if val is not None:
            prices.append(val)
    return prices


def _step_requires_approval(step: dict[str, Any]) -> bool:
    cap = str(step.get("capability") or "").strip()
    if step.get("requires_approval"):
        return True
    if any(cap.startswith(p) for p in APPROVAL_REQUIRED_CAP_PREFIXES):
        return True
    # Fail closed: any unknown/mutating capability outside the explicit read-only allowlist requires approval
    return bool(cap and cap not in SAFE_ADVICE_AUTOMATION_CAPS)


def _infer_execution_class(steps: list[dict[str, Any]]) -> str:
    cls = "local_only"
    for st in steps:
        cap = str(st.get("capability") or "").strip()
        if cap.startswith("agent.") and cap != "agent.research_summary":
            return "ai_required"
        if cap == "agent.research_summary" or cap.startswith("web.") or cap.startswith("browser."):
            cls = "network"
    return cls


def _is_safe_in_advice(steps: list[dict[str, Any]]) -> bool:
    if not steps:
        return True
    for st in steps:
        cap = str(st.get("capability") or "").strip()
        if _step_requires_approval(st):
            return False
        if cap not in SAFE_ADVICE_AUTOMATION_CAPS:
            return False
    return True


def finite_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _bad_threshold(condition: dict[str, Any]) -> bool:
    if str(condition.get("metric") or "").strip().lower() in ("file_exists", "network_online"):
        return False  # bu ölçümler eşik okumaz
    return condition.get("threshold") not in (None, "") and finite_number(condition["threshold"]) is None


def _checked_condition(condition: dict[str, Any] | None) -> dict[str, Any]:
    """Sayı olmayan (NaN dahil) eşikle kaydedilen koşul hiç gerçekleşmez ve kullanıcı bunu fark etmez."""
    cond = dict(condition or {})
    if _bad_threshold(cond):
        raise PolicyError("Koşul eşiği bir sayı olmalı.")
    return cond


class AutomationStore:
    """SQLite persistence for Phase 5 scheduled tasks, runs, and step checkpoints inside `tasks.sqlite3`."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.archive = AutomationArchive(self.db_path)
        self._init_schema()

    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return closing(conn)

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS automation_tasks (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    task_type TEXT NOT NULL DEFAULT 'one_time',
                    schedule_json TEXT NOT NULL DEFAULT '{}',
                    condition_json TEXT NOT NULL DEFAULT '{}',
                    steps_json TEXT NOT NULL DEFAULT '[]',
                    misfire_policy TEXT NOT NULL DEFAULT 'coalesce',
                    execution_class TEXT NOT NULL DEFAULT 'local_only',
                    requires_approval INTEGER NOT NULL DEFAULT 0,
                    allowed_in_advice INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'active',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    notify_desktop INTEGER NOT NULL DEFAULT 1,
                    notify_spoken INTEGER NOT NULL DEFAULT 0,
                    max_retries INTEGER NOT NULL DEFAULT 2,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    next_run_at TEXT NOT NULL DEFAULT '',
                    last_run_at TEXT NOT NULL DEFAULT '',
                    last_result_json TEXT NOT NULL DEFAULT '{}',
                    last_error TEXT NOT NULL DEFAULT '',
                    claim_token TEXT NOT NULL DEFAULT '',
                    claimed_at TEXT NOT NULL DEFAULT '',
                    workspace_root TEXT NOT NULL DEFAULT '',
                    created_by TEXT NOT NULL DEFAULT 'user',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_auto_tasks_due ON automation_tasks(enabled, status, next_run_at);

                CREATE TABLE IF NOT EXISTS automation_login_events (
                    task_id TEXT NOT NULL,
                    event_key TEXT NOT NULL,
                    login_at TEXT NOT NULL,
                    queued INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (task_id, event_key),
                    FOREIGN KEY(task_id) REFERENCES automation_tasks(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS automation_runs (
                    run_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    trigger_source TEXT NOT NULL DEFAULT 'schedule',
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL DEFAULT '',
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    summary TEXT NOT NULL DEFAULT '',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '',
                    checkpoint_step INTEGER NOT NULL DEFAULT 0,
                    artifacts_json TEXT NOT NULL DEFAULT '[]',
                    approval_reason TEXT NOT NULL DEFAULT '',
                    notified INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY(task_id) REFERENCES automation_tasks(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_auto_runs_task ON automation_runs(task_id, started_at DESC);

                CREATE TABLE IF NOT EXISTS automation_steps (
                    run_id TEXT NOT NULL,
                    step_index INTEGER NOT NULL,
                    step_id TEXT NOT NULL,
                    capability TEXT NOT NULL,
                    arguments_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'pending',
                    started_at TEXT NOT NULL DEFAULT '',
                    finished_at TEXT NOT NULL DEFAULT '',
                    output_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '',
                    idempotent INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY(run_id, step_index),
                    FOREIGN KEY(run_id) REFERENCES automation_runs(run_id) ON DELETE CASCADE
                );
            """)
            if not any(row["name"] == "queued" for row in conn.execute("PRAGMA table_info(automation_login_events)")):
                conn.execute("ALTER TABLE automation_login_events ADD COLUMN queued INTEGER NOT NULL DEFAULT 0")
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for jf in ("schedule_json", "condition_json", "steps_json", "last_result_json"):
            key = jf.replace("_json", "")
            try:
                d[key] = json.loads(d.pop(jf) or ("[]" if jf == "steps_json" else "{}"))
            except Exception:
                d[key] = [] if jf == "steps_json" else {}
        d["enabled"] = bool(d.get("enabled"))
        d["requires_approval"] = bool(d.get("requires_approval"))
        d["allowed_in_advice"] = bool(d.get("allowed_in_advice"))
        d["notify_desktop"] = bool(d.get("notify_desktop"))
        d["notify_spoken"] = bool(d.get("notify_spoken"))
        d["misfire_label"] = MISFIRE_LABELS.get(d["misfire_policy"], MISFIRE_LABELS["coalesce"])
        d["schedule_label"] = describe_schedule_tr(d.get("schedule") or {}, d.get("condition") or {})
        # A paused/cancelled task has no next run, whatever stale timestamp the row still holds.
        d["next_run_tr"] = format_istanbul(d.get("next_run_at")) if d["enabled"] and d.get("status") in ("active", "deferred_quota", "deferred_offline") else "—"
        if d["next_run_tr"] == "—" and d["enabled"] and d.get("status") == "active" and (d["schedule"] or {}).get("kind") in LOGIN_SCHEDULES:
            d["next_run_tr"] = "Oturum açılışı bekleniyor"
        d["last_run_tr"] = format_istanbul(d.get("last_run_at"))
        return d

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["result"] = json.loads(d.pop("result_json") or "{}")
        except Exception:
            d["result"] = {}
        try:
            d["artifacts"] = json.loads(d.pop("artifacts_json") or "[]")
        except Exception:
            d["artifacts"] = []
        d["notified"] = bool(d.get("notified"))
        d["started_tr"] = format_istanbul(d.get("started_at"))
        d["finished_tr"] = format_istanbul(d.get("finished_at"))
        return d

    def create_task(
        self,
        *,
        title: str,
        description: str = "",
        task_type: str = "one_time",
        schedule: dict[str, Any] | None = None,
        condition: dict[str, Any] | None = None,
        steps: list[dict[str, Any]] | None = None,
        misfire_policy: str = "coalesce",
        notify_desktop: bool = True,
        notify_spoken: bool = False,
        max_retries: int = 2,
        workspace_root: str = "",
        created_by: str = "user",
        enabled: bool = True,
    ) -> dict[str, Any]:
        clean_title = " ".join(str(title or "").split()).strip()[:160]
        if not clean_title:
            raise PolicyError("Görev başlığı boş olamaz.")
        ttype = task_type if task_type in VALID_TASK_TYPES else "one_time"
        mpolicy = misfire_policy if misfire_policy in VALID_MISFIRE_POLICIES else "coalesce"
        sched = _align_schedule_to_stated_time(dict(schedule or {}), clean_title, str(description or ""))
        if sched.get("kind") == "daily" and ttype == "one_time":
            ttype = "recurring"
        if sched.get("kind") in LOGIN_SCHEDULES:
            ttype = "recurring"
            sched["starts_at"] = to_iso_utc(now_utc())
        cond = _checked_condition(condition)
        step_list = list(steps or [])
        only_reminder = (
            len(step_list) == 1
            and str(step_list[0].get("capability") or "") == "reminder.notify"
        )
        if (not step_list or only_reminder) and _looks_like_research_task(clean_title, str(description or "")):
            # Upgrade scheduled research/tracking requests to an executable research step instead of a dumb reminder!
            q_text = str(description or "").strip() or clean_title
            step_list = [{
                "id": "research",
                "capability": "agent.research_summary",
                "arguments": {
                    "query": q_text[:240],
                    "goal": clean_title,
                    "notify_if": "on_change" if ttype in ("recurring", "conditional") else "always",
                    "allow_retail": bool(re.search(r"(?i)\b(?:fiyat\w*|kampanya\w*|indirim\w*|stok\w*|ürün\w*|urun\w*|satın|satin|tl|₺|dolar|euro)\b", q_text)),
                    "use_ai_summary": True,
                },
            }]
        elif not step_list:
            step_list = [{
                "id": "notify",
                "capability": "reminder.notify",
                "arguments": {"title": clean_title, "message": description or clean_title},
            }]
        exec_class = _infer_execution_class(step_list)
        req_approval = any(_step_requires_approval(s) for s in step_list)
        safe_advice = _is_safe_in_advice(step_list)

        now = now_utc()
        if ttype == "conditional" and not sched:
            next_dt = now + timedelta(seconds=30)
        else:
            if "kind" not in sched:
                sched["kind"] = "once" if ttype == "one_time" else "interval"
            next_dt = compute_next_run(sched, after_utc=now)

        tid = f"auto-{uuid.uuid4().hex[:10]}"
        ts = to_iso_utc(now)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO automation_tasks (
                    id, title, description, task_type, schedule_json, condition_json, steps_json,
                    misfire_policy, execution_class, requires_approval, allowed_in_advice,
                    status, enabled, notify_desktop, notify_spoken, max_retries, retry_count,
                    next_run_at, workspace_root, created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
                """,
                (
                    tid, clean_title, str(description or "")[:1000], ttype,
                    json.dumps(sched, ensure_ascii=False),
                    json.dumps(cond, ensure_ascii=False),
                    json.dumps(step_list, ensure_ascii=False),
                    mpolicy, exec_class, int(req_approval), int(safe_advice),
                    "active" if enabled else "paused", int(enabled),
                    int(notify_desktop), int(notify_spoken),
                    max(0, min(5, int(max_retries))),
                    to_iso_utc(next_dt), str(workspace_root or ""), str(created_by or "user"), ts, ts,
                ),
            )
        return self.get_task(tid)  # type: ignore[return-value]

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM automation_tasks WHERE id = ?", (task_id,)).fetchone()
            return self._row_to_task(row) if row else None

    def condition_warnings(self) -> list[str]:
        """Eski sürümün geçersiz eşikle kaydettiği koşullu görevler; koşulları hiçbir zaman gerçekleşmez."""
        try:
            tasks = self.list_tasks(limit=200)
        except sqlite3.Error:
            return []
        return [f"Görev: «{t.get('title') or 'adsız'}» koşulunun eşiği geçersiz olduğu için görev çalışmıyor; "
                "görevi düzenleyin ya da silip yeniden ekleyin."
                for t in tasks if t.get("enabled", True) and _bad_threshold(t.get("condition") or {})]

    def list_tasks(self, *, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM automation_tasks WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                    (status, max(1, min(200, int(limit)))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM automation_tasks ORDER BY enabled DESC, updated_at DESC LIMIT ?",
                    (max(1, min(200, int(limit))),),
                ).fetchall()
            return [self._row_to_task(r) for r in rows]

    def update_task(self, task_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_task(task_id)
        if not existing:
            return None
        fields: list[str] = []
        values: list[Any] = []
        if "title" in patch and str(patch["title"]).strip():
            fields.append("title = ?")
            values.append(" ".join(str(patch["title"]).split())[:160])
        if "description" in patch:
            fields.append("description = ?")
            values.append(str(patch["description"] or "")[:1000])
        if "schedule" in patch and isinstance(patch["schedule"], dict):
            sched = dict(patch["schedule"])
            eff_title = " ".join(str(patch.get("title") or existing.get("title") or "").split())[:160]
            eff_desc = str(patch.get("description") if "description" in patch else (existing.get("description") or ""))[:1000]
            sched = _align_schedule_to_stated_time(sched, eff_title, eff_desc)
            old_schedule = existing.get("schedule") or {}
            if sched.get("kind") in LOGIN_SCHEDULES:
                sched["starts_at"] = (old_schedule.get("starts_at") if old_schedule.get("kind") == sched["kind"] else None) or to_iso_utc(now_utc())
            fields.append("schedule_json = ?")
            values.append(json.dumps(sched, ensure_ascii=False))
            if sched != old_schedule:
                nxt = compute_next_run(sched, after_utc=now_utc())
                fields.append("next_run_at = ?")
                values.append(to_iso_utc(nxt))
        if patch.get("task_type") in VALID_TASK_TYPES:
            fields.append("task_type = ?")
            values.append(patch["task_type"])
        if "condition" in patch and isinstance(patch["condition"], dict):
            fields.append("condition_json = ?")
            values.append(json.dumps(_checked_condition(patch["condition"]), ensure_ascii=False))
        if "steps" in patch and isinstance(patch["steps"], list) and patch["steps"]:
            steps = list(patch["steps"])
            fields.append("steps_json = ?")
            values.append(json.dumps(steps, ensure_ascii=False))
            fields.append("execution_class = ?")
            values.append(_infer_execution_class(steps))
            fields.append("requires_approval = ?")
            values.append(int(any(_step_requires_approval(s) for s in steps)))
            fields.append("allowed_in_advice = ?")
            values.append(int(_is_safe_in_advice(steps)))
        if "misfire_policy" in patch and patch["misfire_policy"] in VALID_MISFIRE_POLICIES:
            fields.append("misfire_policy = ?")
            values.append(patch["misfire_policy"])
        if "notify_desktop" in patch:
            fields.append("notify_desktop = ?")
            values.append(int(bool(patch["notify_desktop"])))
        if "notify_spoken" in patch:
            fields.append("notify_spoken = ?")
            values.append(int(bool(patch["notify_spoken"])))
        if "enabled" in patch:
            en = bool(patch["enabled"])
            fields.append("enabled = ?")
            values.append(int(en))
            if "status" not in patch:
                fields.append("status = ?")
                values.append("active" if en else "paused")
        if "status" in patch and patch["status"] in VALID_STATUSES:
            fields.append("status = ?")
            values.append(patch["status"])
        if "next_run_at" in patch:
            fields.append("next_run_at = ?")
            values.append(str(patch["next_run_at"] or ""))
        if not fields:
            return existing
        fields.append("updated_at = ?")
        values.append(to_iso_utc(now_utc()))
        values.append(task_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE automation_tasks SET {', '.join(fields)} WHERE id = ?", values)
        return self.get_task(task_id)

    def delete_task(self, task_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM automation_tasks WHERE id = ?", (task_id,))
        if cur.rowcount > 0:
            self.archive.forget_task(task_id)
        return cur.rowcount > 0

    def has_enabled_login_tasks(self) -> bool:
        with self._lock, self._connect() as conn:
            return conn.execute("""
                SELECT 1 FROM automation_tasks WHERE enabled = 1
                AND status IN ('active', 'deferred_offline', 'deferred_quota')
                AND json_extract(schedule_json, '$.kind') IN ('every_login', 'first_login_of_day') LIMIT 1
            """).fetchone() is not None

    def enqueue_logins(self, logins: list[tuple[str, datetime]], *, now: datetime) -> None:
        cutoff = to_iso_utc(now - timedelta(seconds=120))
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute("""
                SELECT id, schedule_json, created_at, status, next_run_at, misfire_policy
                FROM automation_tasks WHERE enabled = 1 AND claim_token = ''
                AND status IN ('active', 'deferred_offline', 'deferred_quota')
                AND json_extract(schedule_json, '$.kind') IN ('every_login', 'first_login_of_day')
            """).fetchall()
            for row in rows:
                task_id = row["id"]
                schedule = json.loads(row["schedule_json"])
                start = parse_iso_dt(schedule.get("starts_at") or row["created_at"])
                for key, stamp in logins:
                    first_of_day = schedule["kind"] == "first_login_of_day"
                    precedes_task = start is not None and stamp < start
                    if precedes_task and not first_of_day:
                        continue
                    event_key = stamp.astimezone(TZ_ISTANBUL).date().isoformat() if first_of_day else key
                    conn.execute("""
                        INSERT OR IGNORE INTO automation_login_events (task_id,event_key,login_at,queued)
                        VALUES (?, ?, ?, ?)
                    """, (task_id, event_key, to_iso_utc(stamp), not precedes_task))
                if row["next_run_at"]:
                    if row["status"] in ("deferred_offline", "deferred_quota"):
                        conn.execute("UPDATE automation_login_events SET queued = 0 WHERE task_id = ? AND queued = 1",
                                     (task_id,))
                    continue

                pending = conn.execute("""
                    SELECT event_key, login_at FROM automation_login_events
                    WHERE task_id = ? AND queued = 1 ORDER BY login_at, event_key
                """, (task_id,)).fetchall()
                if not pending:
                    continue
                missed = [event for event in pending if event["login_at"] < cutoff]
                if missed:
                    conn.execute("""
                        UPDATE automation_login_events SET queued = 0
                        WHERE task_id = ? AND queued = 1 AND login_at < ?
                    """, (task_id, cutoff))
                # Preserve separate on-time logins. Coalesce older occurrences into one catch-up,
                # or surface a skipped occurrence when there is no newer login to run.
                if missed and (row["misfire_policy"] != "skip" or len(missed) == len(pending)):
                    selected = missed[-1]
                else:
                    selected = pending[len(missed)]
                conn.execute("UPDATE automation_login_events SET queued = 0 WHERE task_id = ? AND event_key = ?",
                             (task_id, selected["event_key"]))
                conn.execute("UPDATE automation_tasks SET next_run_at = ? WHERE id = ?", (selected["login_at"], task_id))
            conn.commit()

    def claim_due_tasks(self, *, now_dt: datetime | None = None, claim_token: str = "", max_batch: int = 8) -> list[dict[str, Any]]:
        """Atomically claim due tasks via BEGIN IMMEDIATE to prevent duplicate execution."""
        now = now_dt or now_utc()
        now_iso = to_iso_utc(now)
        stale_cutoff = to_iso_utc(now - timedelta(minutes=15))
        claimed_ids: list[str] = []
        select_due = """
                    SELECT id FROM automation_tasks
                    WHERE enabled = 1
                      AND status IN ('active', 'deferred_offline', 'deferred_quota')
                      AND next_run_at != ''
                      AND next_run_at <= ?
                      AND (claim_token = '' OR claimed_at < ?)
                    ORDER BY next_run_at ASC
                    LIMIT ?
                    """
        params = (now_iso, stale_cutoff, max(1, int(max_batch)))
        with self._lock, self._connect() as conn:
            if conn.execute(select_due, params).fetchone() is None:
                return []
            tok = claim_token or f"claim-{os.getpid()}-{uuid.uuid4().hex[:8]}"
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = conn.execute(select_due, params).fetchall()
                for r in rows:
                    tid = str(r["id"])
                    cur = conn.execute(
                        """
                        UPDATE automation_tasks
                        SET claim_token = ?, claimed_at = ?
                        WHERE id = ? AND (claim_token = '' OR claimed_at < ?)
                        """,
                        (tok, now_iso, tid, stale_cutoff),
                    )
                    if cur.rowcount == 1:
                        claimed_ids.append(tid)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return [t for tid in claimed_ids if (t := self.get_task(tid)) is not None]

    def release_claim(
        self,
        task_id: str,
        *,
        status: str,
        next_run_at: str = "",
        last_run_at: str = "",
        last_result: dict[str, Any] | None = None,
        last_error: str = "",
        retry_count: int | None = None,
        enabled: bool | None = None,
    ) -> None:
        sets = ["claim_token = ''", "claimed_at = ''", "status = ?", "updated_at = ?"]
        vals: list[Any] = [status, to_iso_utc(now_utc())]
        if next_run_at is not None:
            sets.append("next_run_at = ?")
            vals.append(next_run_at)
        if last_run_at:
            sets.append("last_run_at = ?")
            vals.append(last_run_at)
        if last_result is not None:
            sets.append("last_result_json = ?")
            vals.append(json.dumps(last_result, ensure_ascii=False)[:8000])
        if last_error is not None:
            sets.append("last_error = ?")
            vals.append(str(last_error)[:500])
        if retry_count is not None:
            sets.append("retry_count = ?")
            vals.append(int(retry_count))
        if enabled is not None:
            sets.append("enabled = ?")
            vals.append(int(bool(enabled)))
        vals.append(task_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE automation_tasks SET {', '.join(sets)} WHERE id = ?", vals)

    def create_run(
        self,
        task_id: str,
        steps: list[dict[str, Any]],
        *,
        trigger_source: str = "schedule",
    ) -> str:
        run_id = f"run-{uuid.uuid4().hex[:10]}"
        ts = to_iso_utc(now_utc())
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT INTO automation_runs (run_id, task_id, status, trigger_source, started_at)
                    VALUES (?, ?, 'running', ?, ?)
                    """,
                    (run_id, task_id, trigger_source, ts),
                )
                for idx, st in enumerate(steps):
                    conn.execute(
                        """
                        INSERT INTO automation_steps (
                            run_id, step_index, step_id, capability, arguments_json, status, idempotent
                        ) VALUES (?, ?, ?, ?, ?, 'pending', ?)
                        """,
                        (
                            run_id,
                            idx,
                            str(st.get("id") or f"step_{idx + 1}"),
                            str(st.get("capability") or "reminder.notify"),
                            json.dumps(st.get("arguments") or {}, ensure_ascii=False),
                            int(bool(st.get("idempotent", True))),
                        ),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return run_id

    def update_step(
        self,
        run_id: str,
        step_index: int,
        *,
        status: str,
        output: dict[str, Any] | None = None,
        error: str = "",
    ) -> None:
        ts = to_iso_utc(now_utc())
        with self._lock, self._connect() as conn:
            if status == "running":
                conn.execute(
                    "UPDATE automation_steps SET status = 'running', started_at = ? WHERE run_id = ? AND step_index = ?",
                    (ts, run_id, step_index),
                )
            else:
                conn.execute(
                    """
                    UPDATE automation_steps
                    SET status = ?, finished_at = ?, output_json = ?, error = ?
                    WHERE run_id = ? AND step_index = ?
                    """,
                    (
                        status,
                        ts,
                        json.dumps(output or {}, ensure_ascii=False)[:8000],
                        str(error or "")[:500],
                        run_id,
                        step_index,
                    ),
                )
            if status == "completed":
                conn.execute(
                    "UPDATE automation_runs SET checkpoint_step = ? WHERE run_id = ?",
                    (step_index + 1, run_id),
                )

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        summary: str = "",
        result: dict[str, Any] | None = None,
        error: str = "",
        artifacts: list[str] | None = None,
        approval_reason: str = "",
        duration_ms: int = 0,
        notified: bool = False,
    ) -> None:
        ts = to_iso_utc(now_utc())
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE automation_runs
                SET status = ?, finished_at = ?, duration_ms = ?, summary = ?,
                    result_json = ?, error = ?, artifacts_json = ?, approval_reason = ?, notified = ?
                WHERE run_id = ?
                """,
                (
                    status, ts, int(duration_ms), str(summary or "")[:600],
                    json.dumps(result or {}, ensure_ascii=False)[:12000],
                    str(error or "")[:500],
                    json.dumps(list(artifacts or []), ensure_ascii=False),
                    str(approval_reason or "")[:300],
                    int(bool(notified)),
                    run_id,
                ),
            )
            owner = conn.execute("SELECT task_id FROM automation_runs WHERE run_id = ?", (run_id,)).fetchone()
            try:
                if owner is not None:
                    self.archive.move_old_runs(conn, str(owner["task_id"]))
            except (OSError, sqlite3.Error) as exc:
                # The run itself is saved and the old ones are still in place; the next run tries again.
                logging.getLogger(__name__).warning("Eski otomasyon çalışmaları arşivlenemedi: %s", exc)

    def get_run_steps(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM automation_steps WHERE run_id = ? ORDER BY step_index ASC",
                (run_id,),
            ).fetchall() or (self.archive.get(run_id) or {}).get("steps") or []
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["arguments"] = json.loads(d.pop("arguments_json") or "{}")
                except Exception:
                    d["arguments"] = {}
                try:
                    d["output"] = json.loads(d.pop("output_json") or "{}")
                except Exception:
                    d["output"] = {}
                d["idempotent"] = bool(d.get("idempotent"))
                out.append(d)
            return out

    def list_runs(self, *, task_id: str = "", limit: int = 40) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if task_id:
                rows = conn.execute(
                    """
                    SELECT r.*, t.title AS task_title
                    FROM automation_runs r
                    LEFT JOIN automation_tasks t ON t.id = r.task_id
                    WHERE r.task_id = ?
                    ORDER BY r.started_at DESC LIMIT ?
                    """,
                    (task_id, max(1, min(100, int(limit)))),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT r.*, t.title AS task_title
                    FROM automation_runs r
                    LEFT JOIN automation_tasks t ON t.id = r.task_id
                    ORDER BY r.started_at DESC LIMIT ?
                    """,
                    (max(1, min(100, int(limit))),),
                ).fetchall()
            return [self._row_to_run(r) for r in rows]

    def run_history(self, *, task_id: str = "", offset: int = 0, limit: int = 30) -> dict[str, Any]:
        """A page of the whole history, newest first, over the task database and the archive: {"runs", "total", "archived"}."""
        offset, limit = max(0, int(offset)), max(1, min(100, int(limit)))
        where, values = ("WHERE task_id = ? ", (task_id,)) if task_id else ("", ())
        with self._lock, self._connect() as conn:
            near = conn.execute(f"SELECT started_at, run_id FROM automation_runs {where}ORDER BY started_at DESC, run_id DESC LIMIT ?",
                                (*values, offset + limit)).fetchall()
            here = {str(r["run_id"]) for r in near}
            total = conn.execute(f"SELECT COUNT(*) FROM automation_runs {where}", values).fetchone()[0]
            archived = self.archive.count(task_id)
            # A move cut half way leaves a run in both places: the task database's copy is the one shown.
            old = [k for k in self.archive.index(task_id, offset + limit) if k[1] not in here]
            page = sorted([(str(r["started_at"]), str(r["run_id"])) for r in near] + old, reverse=True)[offset:offset + limit]
            titles = {str(r["id"]): str(r["title"]) for r in conn.execute("SELECT id, title FROM automation_tasks")}
            runs = []
            for _started, run_id in page:
                if run_id in here:
                    row = dict(conn.execute("SELECT * FROM automation_runs WHERE run_id = ?", (run_id,)).fetchone())
                else:
                    row = dict((self.archive.get(run_id) or {}).get("run") or {})
                if row:
                    runs.append(dict(self._row_to_run(row), task_title=titles.get(row["task_id"]), archived=run_id not in here))
        return {"runs": runs, "total": int(total) + archived, "archived": archived}

    def reconcile_schedule_mismatches(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """Repair existing login-scheduled tasks whose title/description explicitly states a wall-clock time."""
        ref = now or now_utc()
        repaired: list[dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT id, title, description, schedule_json, last_run_at, misfire_policy
                   FROM automation_tasks
                   WHERE enabled = 1 AND status IN ('active', 'deferred_offline', 'deferred_quota')"""
            ).fetchall()
            for r in rows:
                try:
                    sched = json.loads(r["schedule_json"] or "{}")
                except ValueError:
                    continue
                if str(sched.get("kind") or "") not in LOGIN_SCHEDULES:
                    continue
                aligned = _align_schedule_to_stated_time(sched, str(r["title"] or ""), str(r["description"] or ""))
                if aligned == sched:
                    continue
                # Compute next_run_at; if today's wall-clock slot was missed since last_run_at and misfire_policy != skip,
                # schedule today's slot so tick_due_tasks compensates it cleanly once.
                nxt = compute_next_run(aligned, after_utc=ref)
                if aligned.get("kind") == "daily" and str(r["misfire_policy"] or "run_once") != "skip":
                    ref_tr = ref.astimezone(TZ_ISTANBUL)
                    m = re.match(r"^(\d{1,2}):(\d{2})$", str(aligned.get("time_hhmm") or ""))
                    if m:
                        today_slot_utc = ref_tr.replace(
                            hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0
                        ).astimezone(timezone.utc)
                        last_dt = parse_iso_dt(r["last_run_at"])
                        if today_slot_utc <= ref and (last_dt is None or last_dt < today_slot_utc):
                            nxt = today_slot_utc
                conn.execute(
                    "UPDATE automation_tasks SET schedule_json = ?, next_run_at = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(aligned, ensure_ascii=False), to_iso_utc(nxt), to_iso_utc(ref), str(r["id"])),
                )
                repaired.append({"task_id": str(r["id"]), "from": sched, "to": aligned, "next_run_at": to_iso_utc(nxt)})
        return repaired

    def reconcile_interrupted_runs(self) -> list[dict[str, Any]]:
        """On startup, detect runs left in 'running' state from a crash/reboot and prepare safe recovery."""
        try:
            self.reconcile_schedule_mismatches()
        except Exception:
            pass
        recovered: list[dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT r.run_id, r.task_id, t.claim_token FROM automation_runs r
                   JOIN automation_tasks t ON t.id = r.task_id WHERE r.status = 'running'"""
            ).fetchall()
            for r in rows:
                owner = re.fullmatch(r"(?:claim|manual)-(\d+)(?:-[0-9a-f]+)?", r["claim_token"])
                if owner:
                    try:
                        os.kill(int(owner[1]), 0)
                    except ProcessLookupError:
                        pass
                    except PermissionError:
                        continue
                    else:
                        # The user timer and GUI share SQLite. A live claimant still owns this run.
                        continue
                run_id = str(r["run_id"])
                task_id = str(r["task_id"])
                steps = self.get_run_steps(run_id)
                running_steps = [s for s in steps if s["status"] == "running"]
                # If an interrupted step was non-idempotent, pause for user approval instead of blind replay!
                non_idemp = any(not s["idempotent"] for s in running_steps)
                new_status = "awaiting_approval" if non_idemp else "failed"
                reason = (
                    "Önceki çalıştırma kesintiye uğradı; yan etkili adım körlemesine tekrarlanmadı, onayınız bekleniyor."
                    if non_idemp
                    else "Uygulama yeniden başlatıldığı için kesilen iş akışı denetim noktasından devam etmeye hazır."
                )
                conn.execute(
                    "UPDATE automation_runs SET status = ?, finished_at = ?, error = ?, approval_reason = ? WHERE run_id = ?",
                    (new_status, to_iso_utc(now_utc()), reason, reason if non_idemp else "", run_id),
                )
                conn.execute(
                    "UPDATE automation_tasks SET claim_token = '', claimed_at = '', status = ?, last_error = ? WHERE id = ?",
                    ("awaiting_approval" if non_idemp else "active", reason, task_id),
                )
                recovered.append({"run_id": run_id, "task_id": task_id, "status": new_status, "reason": reason})
        return recovered


_PURPOSE_STOP = frozenset({
    "her", "gun", "gunl", "aksa", "sabah", "saat", "kontr", "eden", "edip", "bir", "gore", "gorev", "takip", "bildi",
    "yeni", "sey", "cikar", "olan", "olar", "icin", "ile", "veya", "kur", "simdi", "kere", "calis", "the", "and",
})


def _spoken_text(title: str, body: str) -> str:
    t = " ".join(str(title or "").split())
    b = " ".join(str(body or "").split())
    if not b or b.casefold() == t.casefold():
        return t or b
    if t and b.casefold().startswith(t.casefold()):
        return b
    return f"{t}. {b}" if t else b


_METRIC_LABELS_TR = {
    "cpu_percent": "İşlemci kullanımı",
    "ram_percent": "Bellek kullanımı",
    "disk_percent": "Disk doluluğu",
    "swap_percent": "Takas alanı kullanımı",
}


def _fmt_num_tr(v: float) -> str:
    return (f"{v:.1f}".rstrip("0").rstrip(".")).replace(".", ",")


class AutomationService:
    """Executes scheduled, conditional, and multi-step workflows safely across GUI & background modes."""

    def __init__(
        self,
        runtime_dir: Path,
        *,
        agent_service=None,
        guardian_service=None,
        mode_getter: Callable[[], str] | None = None,
        quota_checker: Callable[[], tuple[bool, str, float]] | None = None,
        on_notify: Callable[[str, str, str, bool], None] | None = None,
        on_changed: Callable[[], None] | None = None,
        ai_summarizer: Callable[[str, list[dict[str, Any]]], str] | None = None,
        notification_preferences: Callable[[], dict[str, Any]] | None = None,
        agent_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.runtime_dir = Path(runtime_dir)
        self.store = AutomationStore(self.runtime_dir / "tasks.sqlite3")
        self._agent_obj = agent_service
        # Built only when a step really needs tools: a background tick for a local reminder or a
        # file/metric condition must not load the whole agent stack (~1.2 GB peak).
        self._agent_factory = agent_factory
        self._guardian = guardian_service
        self._mode_getter = mode_getter or (lambda: "Sadece Öneri")
        self._quota_checker = quota_checker
        self._on_notify = on_notify
        self._on_changed = on_changed
        self._ai_summarizer = ai_summarizer
        self._notification_preferences = notification_preferences
        self._cancel_events: dict[str, threading.Event] = {}
        self._lock = threading.RLock()
        self._paused_for_sleep = False
        self._resume_grace_until = 0.0
        self._recent_notifications: dict[tuple[str, str], float] = {}
        self._notify_inhibited = threading.local()

    @property
    def _agent(self):
        if self._agent_obj is None and self._agent_factory is not None:
            factory, self._agent_factory = self._agent_factory, None
            self._agent_obj = factory()
        return self._agent_obj

    @_agent.setter
    def _agent(self, value) -> None:
        self._agent_obj = value

    def set_sleep_state(self, sleeping: bool) -> None:
        """Called from QtDBus org.freedesktop.login1 PrepareForSleep(bool)."""
        self._paused_for_sleep = bool(sleeping)
        if not sleeping:
            # 15s grace window after resume so network & KDE desktop stabilize before catch-up
            self._resume_grace_until = time.monotonic() + 15.0

    def _emit_changed(self) -> None:
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass

    def _notify(
        self,
        title: str,
        body: str,
        *,
        urgency: str = "normal",
        desktop: bool = True,
        spoken: bool = False,
    ) -> bool:
        if not desktop and not spoken:
            return False
        # Deduplicate identical *delivered* notifications within a 3-second window
        key = (" ".join(str(title or "").split()), " ".join(str(body or "").split()))
        now_m = time.monotonic()
        with self._lock:
            last_m = self._recent_notifications.get(key, 0.0)
            if (now_m - last_m) < 3.0:
                return False
        delivered = False
        if callable(self._on_notify):
            try:
                try:
                    cb_res = self._on_notify(title, body, urgency, spoken, desktop)
                except TypeError:
                    # Backwards compatibility with 4-arg callbacks
                    cb_res = self._on_notify(title, body, urgency, spoken)
                delivered = True if cb_res is None else bool(cb_res)
            except Exception:
                delivered = False
        else:
            sent = (
                send_kde_notification(
                    title,
                    body,
                    urgency=urgency,
                    category="yaver.automation",
                    route_page="logs" if urgency == "critical" else "automation",
                    failed=(urgency == "critical"),
                )
                if desktop
                else False
            )
            if spoken:
                try:
                    from ..audio.configured_tts import speak_notification_headless
                    prefs = self._notification_preferences() if self._notification_preferences else None
                    res = speak_notification_headless(_spoken_text(title, body), prefs)
                    sent = bool(sent or res.get("played"))
                except Exception:
                    pass
            delivered = bool(sent)
        if delivered and desktop:
            try:
                from ..desktop_notifications import notifications_inhibited
                self._notify_inhibited.inhibited = bool(notifications_inhibited())
            except Exception:
                self._notify_inhibited.inhibited = False
        if delivered:
            with self._lock:
                self._recent_notifications[key] = now_m
                if len(self._recent_notifications) > 64:
                    cutoff = now_m - 10.0
                    self._recent_notifications = {k: v for k, v in self._recent_notifications.items() if v >= cutoff}
        return delivered

    def _evaluate_condition(self, condition: dict[str, Any]) -> tuple[bool, str]:
        if not condition or not condition.get("metric"):
            return True, "Koşul yok"
        metric = str(condition.get("metric") or "").strip().lower()
        op = str(condition.get("op") or ">=").strip()
        threshold = condition.get("threshold")

        if metric == "file_exists":
            p = Path(str(condition.get("path") or "")).expanduser()
            ok = p.exists()
            return ok, f"Dosya {'mevcut' if ok else 'yok'}: {p.name}"
        if metric == "network_online":
            ok = check_network_online()
            return ok, "Ağ çevrimiçi" if ok else "Ağ çevrimdışı"

        observed: float | None = None
        if self._guardian is not None:
            snap = self._guardian.collect_quick_metrics()
            observed = snap.get(metric)
        if observed is None:
            import psutil
            if metric == "cpu_percent":
                observed = float(psutil.cpu_percent(interval=0.1))
            elif metric == "ram_percent":
                observed = float(psutil.virtual_memory().percent)
            elif metric == "disk_percent":
                from ..telemetry import system_root
                observed = float(psutil.disk_usage(system_root()).percent)
        if observed is None or threshold is None:
            return False, f"Metrik okunamadı: {metric}"
        thr = float(threshold)
        matched = (
            (observed >= thr) if op == ">=" else
            (observed > thr) if op == ">" else
            (observed <= thr) if op == "<=" else
            (observed < thr) if op == "<" else
            (abs(observed - thr) < 1e-6)
        )
        label = _METRIC_LABELS_TR.get(metric)
        if label:
            return matched, f"{label} %{_fmt_num_tr(observed)} (eşik {op.replace('>=', '≥').replace('<=', '≤')} %{_fmt_num_tr(thr)})"
        return matched, f"{metric} = {_fmt_num_tr(observed)} (eşik {op} {_fmt_num_tr(thr)})"

    def _execute_step(
        self,
        step: dict[str, Any],
        *,
        task: dict[str, Any],
        prev_outputs: dict[str, Any],
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        cap = str(step.get("capability") or "reminder.notify").strip()
        args = dict(step.get("arguments") or {})

        if cap == "reminder.notify":
            # HARD GUARD: Never execute a scheduled research/tracking task as a dumb reminder!
            if not args.get("reminder_only") and _looks_like_research_task(
                str(task.get("title") or ""), str(task.get("description") or "")
            ):
                cap = "agent.research_summary"
                args = {
                    "query": str(task.get("description") or task.get("title") or "").strip()[:240],
                    "goal": str(task.get("title") or "").strip(),
                    "notify_if": str(args.get("notify_if") or ("on_change" if task.get("task_type") in ("recurring", "conditional") else "always")),
                    "keywords": list(args.get("keywords") or []),
                    "max_price": args.get("max_price"),
                    "use_ai_summary": True,
                }
            else:
                t = str(args.get("title") or task.get("title") or "Yaver Hatırlatıcı")
                msg = str(args.get("message") or task.get("description") or t)
                extra = [x for x in (task.get("_condition_detail"), task.get("_late_note")) if x]
                if extra:
                    msg = "\n".join(([] if msg.strip().casefold() == t.strip().casefold() else [msg]) + extra)
                did_notify = self._notify(
                    t,
                    msg,
                    urgency="normal",
                    desktop=bool(task.get("notify_desktop", True)),
                    spoken=bool(task.get("notify_spoken", False)),
                )
                return {
                    "ok": True,
                    "verified": True,
                    "notified": bool(did_notify),
                    "summary": msg,
                }

        if cap == "guardian.scan":
            if self._guardian is None:
                return {"ok": False, "error": "Yaver Guardian servisi bağlı değil."}
            res = self._guardian.run_scan(manual=False)
            return {
                "ok": True,
                "verified": True,
                "summary": res.get("summary_tr") or "Guardian taraması tamamlandı.",
                "health": (res.get("health") or {}).get("label_tr"), "security": (res.get("security") or {}).get("label_tr"),
                "findings_count": len(res.get("findings") or []),
            }

        if cap in ("web.fetch_news", "agent.research_summary"):
            if self._agent is None:
                return {"ok": False, "error": f"Araştırma yürütücüsü bağlı değil: {cap}"}
            query = str(args.get("query") or args.get("topic") or task.get("description") or task.get("title") or "").strip()
            goal = str(args.get("goal") or task.get("title") or query).strip()
            notify_if = str(args.get("notify_if") or "always").strip().lower()
            keywords = [str(k).strip().casefold() for k in (args.get("keywords") or []) if str(k).strip()]
            max_price = float(args["max_price"]) if args.get("max_price") not in (None, "") else None
            allow_retail = bool(
                args.get("allow_retail")
                or max_price is not None
                or re.search(r"(?i)\b(?:fiyat\w*|kampanya\w*|indirim\w*|stok\w*|satın|satin|ürün\w*|urun\w*|tl|₺)\b", f"{query} {goal}")
            )
            use_ai = bool(args.get("use_ai_summary", True))

            digest_spec = self._agent.registry.get("research.news_digest")
            search_spec = self._agent.registry.get("web.search")
            read_spec = self._agent.registry.get("web.read_pages")

            class _ResearchHandle:
                def __init__(self, ev: threading.Event) -> None:
                    self.cancel_event = ev
                def register_cleanup(self, _fn) -> None:
                    pass

            ws = str(task.get("workspace_root") or getattr(self._agent, "workspace_root", "") or "")
            ctx = {"workspace_root": ws, "automation_task_id": task["id"], "prev_outputs": prev_outputs}
            res_out = None
            is_news_like = (
                cap == "web.fetch_news"
                or (not allow_retail and max_price is None and not keywords and bool(re.search(r"(?i)\b(?:haber\w*|gündem\w*|gundem\w*|bülten\w*|bulten\w*)\b", query)))
            )
            if digest_spec is not None and is_news_like:
                try:
                    res_out = digest_spec.handler({"topic": query, "query": query}, ctx, _ResearchHandle(cancel_event))
                except Exception:
                    res_out = None
            if (not isinstance(res_out, dict) or not res_out.get("ok")) and search_spec is not None:
                try:
                    search_args: dict[str, Any] = {
                        "query": query,
                        "kind": "news" if cap == "web.fetch_news" else "web",
                    }
                    if allow_retail:
                        search_args["allow_retail"] = True
                    res_out = search_spec.handler(search_args, ctx, _ResearchHandle(cancel_event))
                except Exception as exc:
                    res_out = {"ok": False, "error": str(exc)}
            # Fallback to official public RSS news digest if web.search hit rate-limit/missing key
            if (not isinstance(res_out, dict) or not res_out.get("ok")) and digest_spec is not None and not is_news_like and not allow_retail:
                try:
                    res_out = digest_spec.handler({"topic": query, "query": query}, ctx, _ResearchHandle(cancel_event))
                except Exception:
                    pass
            if not isinstance(res_out, dict) or not res_out.get("ok"):
                return {
                    "ok": False,
                    "verified": False,
                    "error": str((res_out or {}).get("error") or "Zamanlanmış araştırma sonucu doğrulanamadı."),
                }

            raw_items = list(
                res_out.get("results")
                or res_out.get("items")
                or res_out.get("hits")
                or res_out.get("sources")
                or []
            )
            verified_items: list[dict[str, Any]] = []
            from ..network.public_search import safe_public_url
            from urllib.parse import urlsplit
            urls = set()
            for it in raw_items[:10]:
                if not isinstance(it, dict):
                    continue
                u = str(it.get("url") or "").strip()
                t_s = str(it.get("title") or it.get("headline") or "").strip()
                sn = str(it.get("snippet") or it.get("summary") or it.get("description") or "").strip()
                dt = str(it.get("published") or it.get("date") or "").strip()
                match = _STEAM_APP_URL_RE.match(u)
                steam_app_id = match[1] if match and it.get("is_official") is True else ""
                key = _campaign_key(it) if steam_app_id else u
                if safe_public_url(u) and "@" not in urlsplit(u).netloc and key not in urls and (t_s or sn):
                    urls.add(key)
                    verified_items.append({"title": t_s or u, "url": u, "snippet": sn, "published": dt,
                                           "provider": str(it.get("provider") or it.get("source") or ""),
                                           "content_kind": str(it.get("content_kind") or ""),
                                           "offer_kind": str(it.get("offer_kind") or ""),
                                           "steam_app_id": steam_app_id,
                                           "official_app_type": str(it.get("official_app_type") or "") if steam_app_id else "",
                                           "linux_native": it.get("linux_native") if steam_app_id else None,
                                           "ends_at": str(it.get("ends_at") or "")[:40] if it.get("offer_kind") != "free_to_play" else "",
                                           "ends_at_source": (
                                               str(it.get("ends_at_source") or "")
                                               if (steam_app_id and it.get("ends_at") and it.get("offer_kind") != "free_to_play")
                                               else ""
                                           ),
                                           "is_official": it.get("is_official") is True,
                                           "item_type": str(it.get("item_type") or ""),
                                           "item_type_label_tr": str(it.get("item_type_label_tr") or ""),
                                           "image_url": str(it.get("image_url") or "")})

            # Relevance: a link is not a verified answer when it is about something else (e.g. the general RSS
            # digest fallback returned national headlines or Kick GTA 6 clickbait for "Steam ücretsiz oyunlar").
            if verified_items:
                kw_groups = [_extract_stems(k) for k in keywords if _extract_stems(k)]
                anchors = _topic_terms(*keywords)
                terms = _topic_terms(query, goal)
                # A first-party structured API answers the query itself; the model's paraphrased keyword groups
                # ("free to keep", "permanent ownership") must not AND-reject it (2026-12-12: every official Steam
                # result was dropped and the run reported failure). One matching group/anchor is enough there.
                relevant = [
                    it for it in verified_items
                    if _is_relevant(it, anchors, terms, keyword_groups=kw_groups)
                    or (it.get("is_official") and any(_is_relevant(it, set(), set(), keyword_groups=[g]) for g in kw_groups or [anchors] if g))
                ]
                if not relevant:
                    return {
                        "ok": False,
                        "verified": False,
                        "unrelated_sources": len(verified_items),
                        "error": f"Bulunan {len(verified_items)} kaynak konuyla ilgili değil (genel haber akışı); "
                                 "ilgili doğrulanmış sonuç yok, araştırma başarısız sayıldı.",
                    }
                verified_items = relevant
                verified_items, user_excluded = _apply_user_exclusions(
                    verified_items, _user_exclusions(goal, str(task.get("description") or ""), query))
                type_excluded_kinds = _excluded_item_types(goal, str(task.get("description") or ""), query)
                from ..learning.turkish_nlp import normalize_turkish_text
                request = normalize_turkish_text(f"{goal} {task.get('description') or ''} {query}")
                linux_only = bool(re.search(r"\b(?:linux(?: ile)? uyumlu|linux(?: ta)? calisan|native linux|linux only)\b", request))
                free_to_keep_only = bool(re.search(r"\b(?:free to keep|kalici(?: kalan| olarak)? (?:ucretsiz|tam oyun)|kalici lisans)\b", request))
                skip_types = set(type_excluded_kinds)
                if free_to_keep_only:
                    skip_types.update(("temporary_free", "demo"))
                kept = []
                for it in verified_items:
                    kind = it.get("offer_kind")
                    if (it.get("item_type") in skip_types
                            or (it.get("steam_app_id") and linux_only and it.get("linux_native") is not True)
                            or (it.get("steam_app_id") and free_to_keep_only
                                and kind in ("free_weekend", "free_to_play", "unconfirmed_free"))):
                        user_excluded.append(it)
                    else:
                        kept.append(it)
                verified_items = kept
                if user_excluded and not verified_items:
                    names = "; ".join(it["title"][:60] for it in user_excluded[:3])
                    return {
                        "ok": True, "verified": True, "condition_matched": False, "suppress_notify": notify_if != "always",
                        "excluded_by_user_filter": len(user_excluded),
                        "summary": f"İsteğine uyan sonuç yok: bulunan {len(user_excluded)} sonuç senin hariç tuttuğun "
                                   f"türdendi ve çıkarıldı ({names}).",
                    }
                verified_items, stale_dropped = _prioritize_current_sources(verified_items, query, goal)
                if not verified_items:
                    return {
                        "ok": False,
                        "verified": False,
                        "stale_sources": stale_dropped,
                        "error": f"Yalnız eski tarihli {stale_dropped} kaynak bulundu; güncel durum doğrulanamadı.",
                    }

            # Independent result verification: must have at least 1 real verified source URL
            if not verified_items:
                return {
                    "ok": False,
                    "verified": False,
                    "error": "Araştırma tamamlandı ancak doğrulanabilir kaynak bağlantısı bulunamadı.",
                }

            # Optional deep page verification for top 2 links when price/keyword match needs full text
            if read_spec is not None and (max_price is not None or keywords):
                try:
                    top_urls = [it["url"] for it in verified_items[:2]]
                    pg_res = read_spec.handler({"urls": top_urls}, ctx, _ResearchHandle(cancel_event))
                    if isinstance(pg_res, dict) and isinstance(pg_res.get("pages"), list):
                        by_url = {str(p.get("url") or ""): str(p.get("text") or "")[:1200] for p in pg_res["pages"] if isinstance(p, dict)}
                        for it in verified_items:
                            if it["url"] in by_url and by_url[it["url"]]:
                                it["page_excerpt"] = by_url[it["url"]]
                except Exception:
                    pass

            # Conditional filtering (keywords & price_below)
            matched_items: list[dict[str, Any]] = []
            matched_prices: list[float] = []
            for it in verified_items:
                blob = f"{it['title']} {it['snippet']} {it.get('page_excerpt', '')}"
                kw_ok = (not keywords) or any(kw in blob.casefold() for kw in keywords)
                prices = _extract_prices_from_text(blob)
                price_ok = (max_price is None) or any(pr <= max_price for pr in prices)
                if kw_ok and price_ok:
                    matched_items.append(it)
                    if prices:
                        matched_prices.extend(p for p in prices if (max_price is None or p <= max_price))

            condition_matched = True
            if notify_if in ("on_match", "price_below") and not matched_items:
                condition_matched = False

            effective_items = matched_items if matched_items else verified_items[:5]
            # Deterministic cross-run duplicate fingerprint (price-aware for price_below, per-item for on_match/on_change)
            prev_last = task.get("last_result") if isinstance(task.get("last_result"), dict) else {}
            prev_seen = list(prev_last.get("seen_fingerprints") or [])
            notified_offers = set(prev_last.get("steam_notified_offers") or [])
            def item_key(item):
                if offer_key := _steam_offer_notification_key(item):
                    return offer_key
                key = f"{item['url']}::{item['title'][:80]}"
                if item.get("ends_at"):
                    key += "::" + item["ends_at"]
                return key

            if notify_if == "price_below" and matched_prices:
                best_p = f"{min(matched_prices):.2f}"
                fp_src = "|".join(sorted(f"{it['url']}::price={best_p}" for it in effective_items[:6]))
            else:
                fp_src = "|".join(sorted(item_key(it) for it in effective_items[:8]))
            result_fp = hashlib.sha256(fp_src.encode("utf-8")).hexdigest()[:16]
            item_fps = [
                hashlib.sha256(item_key(it).encode("utf-8")).hexdigest()[:12]
                for it in effective_items[:8]
            ]
            if notify_if != "price_below" and item_fps:
                is_duplicate = all(fp in prev_seen for fp in item_fps) or (result_fp in prev_seen)
            else:
                is_duplicate = bool(result_fp and result_fp in prev_seen)
            new_fps = [fp for fp in ([result_fp] + item_fps) if fp and fp not in prev_seen]
            seen_updated = (prev_seen + new_fps)[-80:]

            suppress_notify = (not condition_matched) or (is_duplicate and notify_if in ("on_change", "on_match", "price_below"))

            # Notification frequency does not authorize repeated inference.
            # Always-free (free_to_play) games must never trigger "new campaign" status or notifications.
            novel = [
                item for item, fp in zip(effective_items, item_fps)
                if fp not in prev_seen and item.get("offer_kind") != "free_to_play"
            ]
            if notify_if == "price_below" and not is_duplicate:
                novel = effective_items
            if not novel and any(it.get("offer_kind") == "free_to_play" for it in effective_items) and notify_if in ("on_change", "on_match"):
                suppress_notify = True
            if novel and not is_duplicate:
                effective_items = novel + [it for it in effective_items if it not in novel]
                item_fps = [hashlib.sha256(item_key(it).encode()).hexdigest()[:12] for it in effective_items[:8]]
            ai_summary = ""
            if use_ai and callable(self._ai_summarizer) and condition_matched and novel and not is_duplicate and not cancel_event.is_set():
                try:
                    ai_summary = str(self._ai_summarizer(goal, novel[:6]) or "").strip()
                except Exception:
                    ai_summary = ""

            if ai_summary:
                summary_txt = ai_summary
            elif not condition_matched:
                summary_txt = f"Araştırma doğrulandı ({len(verified_items)} kaynak); bildirim koşulu henüz sağlanmadı."
            elif is_duplicate and not suppress_notify:
                summary_txt = "Yeni gelişme yok. Önceki kaynaklar geçerliliğini koruyor."
            elif is_duplicate and suppress_notify:
                summary_txt = f"Yeni değişiklik yok ({len(effective_items)} kaynak); mükerrer bildirim engellendi."
            else:
                lead_titles = "; ".join(it["title"][:70] for it in effective_items[:3])
                price_note = f" (en düşük: {min(matched_prices):g})" if (max_price is not None and matched_prices) else ""
                summary_txt = f"{len(effective_items)} doğrulanmış sonuç{price_note}: {lead_titles}"

            # Persist verified Markdown report with clickable https:// links
            lines = [
                f"# {goal}",
                "",
                f"- **Durum:** {'Koşul sağlandı' if condition_matched else 'Koşul sağlanmadı'}"
                + (" · Mükerrer bildirim engellendi" if (is_duplicate and suppress_notify) else ""),
                f"- **Doğrulanan kaynak sayısı:** {len(verified_items)}",
                f"- **Özet:** {summary_txt}",
                "",
                "## Doğrulanmış Kaynaklar",
            ]
            for idx_i, it in enumerate(effective_items[:8], start=1):
                d_part = f" ({it['published']})" if it.get("published") else ""
                lines.append(f"{idx_i}. [{it['title']}]({it['url']}){d_part}")

            out_rel = ""
            if ws and Path(ws).is_dir():
                out_dir = Path(ws) / "automation_reports"
                out_dir.mkdir(parents=True, exist_ok=True)
                slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(task.get("id") or "research")).strip("_")
                rep_file = out_dir / f"{slug}_{time.strftime('%Y%m%d_%H%M%S')}.md"
                rep_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
                out_rel = str(rep_file.relative_to(Path(ws)))

            from ..network.public_search import classify_steam_offer as _classify_steam
            structured_items: list[dict[str, Any]] = []
            seen_struct_keys: set[str] = set()
            for idx_it, it in enumerate(effective_items[:8]):
                s_key = _campaign_key(it) if it.get("steam_app_id") else str(it.get("url") or "")
                if s_key and s_key in seen_struct_keys:
                    continue
                if s_key:
                    seen_struct_keys.add(s_key)
                fp_it = (
                    item_fps[idx_it]
                    if idx_it < len(item_fps)
                    else hashlib.sha256(f"{it['url']}::{it['title'][:80]}".encode("utf-8")).hexdigest()[:12]
                )
                is_always_free = it.get("offer_kind") == "free_to_play"
                is_new_item = (fp_it not in prev_seen) and (not is_always_free)
                itype = str(it.get("item_type") or "").strip()
                itype_tr = str(it.get("item_type_label_tr") or "").strip()
                img_u = str(it.get("image_url") or "").strip()
                url_s = str(it.get("url") or "")
                if not itype:
                    if re.match(r"^https://store\.steampowered\.com/app/\d+(?:/|$)", url_s, re.I):
                        itype, itype_tr = _classify_steam(it["title"], it.get("snippet", ""), str(it.get("offer_kind") or ""))
                        if not img_u:
                            m_aid = re.search(r"/app/(\d+)", url_s)
                            if m_aid:
                                img_u = f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{m_aid.group(1)}/capsule_231x87.jpg"
                    elif max_price is not None:
                        itype, itype_tr = "price", "Fiyat"
                    elif str(it.get("content_kind") or "") == "news":
                        itype, itype_tr = "news", "Haber"
                    else:
                        itype, itype_tr = "source", "Kaynak"
                ends_at_val = "" if is_always_free else (it.get("ends_at") or "")
                ends_src_val = (it.get("ends_at_source") or "") if ends_at_val else ""
                structured_items.append({
                    "source_index": len(structured_items) + 1,
                    "title": str(it["title"])[:180],
                    "url": url_s[:400],
                    "published": str(it.get("published") or "")[:64],
                    "ends_at": ends_at_val,
                    "ends_at_source": ends_src_val,
                    "offer_kind": it.get("offer_kind") or "",
                    "steam_app_id": it.get("steam_app_id") or "",
                    "official_app_type": it.get("official_app_type") or "",
                    "linux_native": it.get("linux_native") if isinstance(it.get("linux_native"), bool) else None,
                    "previously_notified": (not is_always_free) and (_steam_offer_notification_key(it) in notified_offers),
                    "snippet": str(it.get("snippet") or "")[:240],
                    "item_type": itype,
                    "item_type_label_tr": itype_tr or "Sonuç",
                    "image_url": img_u[:400],
                    "is_new": bool(is_new_item),
                    "source": str(it.get("provider") or "")[:80],
                })
            new_items_count = sum(1 for x in structured_items if x["is_new"])

            return {
                "ok": True,
                "verified": True,
                "items_count": len(structured_items),
                "new_items_count": new_items_count,
                "items": structured_items,
                "verified_sources": [{"title": it["title"], "url": it["url"], "published": it.get("published", "")} for it in effective_items[:6]],
                "condition_matched": condition_matched,
                "duplicate_suppressed": bool(is_duplicate and suppress_notify),
                "suppress_notify": bool(suppress_notify),
                "result_fingerprint": result_fp,
                "seen_fingerprints": seen_updated,
                "ai_assisted": bool(ai_summary),
                "relative_path": out_rel,
                "summary": summary_txt[:400],
            }

        if self._agent is None:
            return {"ok": False, "error": f"Yetenek yürütücüsü bağlı değil: {cap}"}

        # Execute registered Yaver capability safely through AgentService registry (zero shell!)
        spec = self._agent.registry.get(cap)
        if spec is None:
            return {"ok": False, "error": f"Kayıtlı Yaver yeteneği bulunamadı: {cap}"}

        # Enforce schema validation + SafetyConstitution even when invoked via automation!
        validated_args = args
        if hasattr(self._agent.registry, "validate_params"):
            try:
                validated_args = self._agent.registry.validate_params(cap, args)
            except Exception as exc:
                return {"ok": False, "error": f"Otomasyon parametre doğrulaması reddedildi ({cap}): {exc}"}

        ws = str(task.get("workspace_root") or getattr(self._agent, "workspace_root", "") or "")
        from ..safety_constitution import assess_step_constitution
        from ..security import Mode
        mode_str = str(self._mode_getter() or "Sadece Öneri")
        mode_enum = Mode.ADVICE if ("öneri" in mode_str.casefold() or mode_str.casefold() == "advice") else Mode.ROOT
        verdict = assess_step_constitution(cap, validated_args, mode=mode_enum, workspace_root=ws)
        if verdict.decision == "deny":
            return {"ok": False, "error": verdict.reason_tr or f"Güvenlik politikası '{cap}' adımını engelledi."}
        # The task's text answers no ban that is younger than the task. An edit keeps the first date: rather one card too many.
        written = parse_iso_dt(str(task.get("created_at") or ""))
        written_at = written.timestamp() if written is not None else 0.0
        if mode_enum is Mode.ROOT and not bool(task.get("_approved_run", False)):
            # The owner wrote the task: its own text is the instruction, judged by the same engine as a chat request.
            from .authorization import AuthorizationRequest, engine_for
            _auto_query = " ".join(str(task.get(k) or "") for k in ("title", "description")).strip()
            decision = engine_for(self._agent).authorize(AuthorizationRequest(
                capability=cap, params=validated_args, mode=mode_enum, spec=spec, provider="automation", workspace_root=ws,
                source="user" if _auto_query else "unknown",
                user_query=_auto_query,
                file_service=getattr(self._agent, "files", None), desktop_service=getattr(self._agent, "desktop", None),
                admin_service=getattr(self._agent, "system_admin", None),
                target_reader=getattr(self._agent, "read_click_target", None), verdict=verdict, said_at=written_at))
            if not decision.allowed or decision.requires_approval:
                return {"ok": False, "error": decision.user_reason_tr or f"'{cap}' adımı açık kullanıcı onayı gerektirir.",
                        "owner_word": {"boundary:owner_words": "ask", "owner_prohibited": "hard"}.get(decision.rule_id, "")}
        elif verdict.decision == "require_approval" and not bool(task.get("_approved_run", False)):
            return {"ok": False, "error": verdict.reason_tr or f"'{cap}' adımı açık kullanıcı onayı gerektirir."}
        if mode_enum is Mode.ADVICE and not getattr(spec, "read_only", False) and cap not in SAFE_ADVICE_AUTOMATION_CAPS:
            return {"ok": False, "error": f"Sadece Öneri modunda durum değiştiren '{cap}' adımı çalıştırılmaz."}

        class _StepHandle:
            def __init__(self, ev: threading.Event) -> None:
                self.cancel_event = ev
            def register_cleanup(self, _fn) -> None:
                pass

        ctx = {"workspace_root": ws, "automation_task_id": task["id"], "prev_outputs": prev_outputs}
        handle = _StepHandle(cancel_event)
        from .authorization import engine_for
        # Asked in every run, an approved one and "Sadece Öneri" included: what the owner forbade since the task was made counts now.
        seen = None
        reader = getattr(self._agent, "read_click_target", None)
        if callable(reader) and cap in ("desktop.click", "desktop.press_key", "desktop.perform_action", "browser.click_element",
                                        "desktop.type_text", "desktop.drag"):
            seen = reader(cap, validated_args)
        stands, why = engine_for(self._agent).owner_ban(
            cap, validated_args, instruction=" ".join(str(task.get(k) or "") for k in ("title", "description")), spec=spec, seen=seen,
            only_hard=bool(task.get("_approved_run", False)), said_at=written_at)
        if stands:
            return {"ok": False, "error": why, "owner_word": stands}
        out = spec.handler(validated_args, ctx, handle)
        if isinstance(out, dict):
            return out
        return {"ok": True, "verified": True, "summary": str(out)[:400]}

    def execute_task(
        self,
        task_id: str,
        *,
        trigger_source: str = "manual",
        approved: bool = False,
        resume_run_id: str = "",
        scheduled_at: str = "",
    ) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if not task:
            return {"ok": False, "error": "Görev bulunamadı."}
        scheduled_run = trigger_source not in ("manual", "retry")
        late_note = ""
        if scheduled_at and scheduled_run:
            when = format_istanbul(scheduled_at)
            sched_dt = parse_iso_dt(scheduled_at)
            if sched_dt is not None and sched_dt.astimezone(TZ_ISTANBUL).date() == now_istanbul().date():
                when = sched_dt.astimezone(TZ_ISTANBUL).strftime("%H:%M")
            late_note = f"{when} çalışması Yaver kapalıyken kaçırıldı, şimdi yapıldı."

        # Prevent overlap between manual runNow() and background tick_due_tasks()
        if trigger_source in ("manual", "retry"):
            if task.get("claim_token"):
                return {"ok": False, "status": "already_running", "summary": "Görev şu anda zaten çalışıyor."}
            with self.store._lock, self.store._connect() as conn:
                cur = conn.execute(
                    "UPDATE automation_tasks SET claim_token = ?, claimed_at = ? WHERE id = ? AND claim_token = ''",
                    (f"manual-{os.getpid()}", to_iso_utc(now_utc()), task_id),
                )
                if cur.rowcount != 1:
                    return {"ok": False, "status": "already_running", "summary": "Görev şu anda zaten çalışıyor."}

        t0 = time.monotonic()
        self._notify_inhibited.inhibited = False
        mode_str = str(self._mode_getter() or "Sadece Öneri")
        is_advice = "öneri" in mode_str.casefold() or mode_str.casefold() == "advice"

        # 1. Advice mode boundary check
        if is_advice and not task.get("allowed_in_advice", False):
            msg = "Sadece Öneri modunda bu görev gözetimsiz çalıştırılamaz; onayınız gerekir."
            notified = False
            if scheduled_run and task.get("status") != "awaiting_approval":
                # The owner must learn that the scheduled moment came and the task is waiting for them,
                # without opening Yaver; the run also appears in the history. The task is not claimed again
                # while it waits, so this happens once per occurrence.
                run_id = self.store.create_run(task_id, list(task.get("steps") or []), trigger_source=trigger_source)
                notified = self._notify(
                    str(task["title"]),
                    "\n".join(x for x in ("Zamanı geldi; çalışması için onayınız gerekiyor.", late_note,
                                            "Ayrıntılar Otomasyon ekranında.") if x),
                    urgency="normal",
                    desktop=bool(task.get("notify_desktop")),
                    spoken=bool(task.get("notify_spoken")),
                )
                self.store.finish_run(run_id, status="awaiting_approval", summary=msg, approval_reason=msg,
                                      notified=notified,
                                      result={"notification_inhibited": True} if getattr(self._notify_inhibited, "inhibited", False) else None)
            self.store.release_claim(task_id, status="awaiting_approval", next_run_at=task.get("next_run_at") or "", last_error=msg)
            self._emit_changed()
            return {"ok": False, "status": "awaiting_approval", "error": msg, "notified": notified}

        # 2. Offline deferral check
        if task.get("execution_class") in ("network", "ai_required") and not check_network_online():
            if trigger_source not in ("manual", "retry") and task.get("misfire_policy") == "skip":
                sched = task.get("schedule") or {}
                next_dt = compute_next_run(sched)
                recurring = task.get("task_type") in ("recurring", "conditional")
                self.store.release_claim(task_id, status="active" if recurring else "completed",
                                         enabled=recurring, next_run_at=to_iso_utc(next_dt) if recurring else "",
                                         last_error="Çevrimdışı olunan çalışma atlandı.")
                self._emit_changed()
                return {"ok": True, "status": "skipped_misfire", "summary": "Çevrimdışı olunan çalışma atlandı."}
            defer_dt = now_utc() + timedelta(seconds=30)
            msg = "Çevrimdışı olunduğu için görev ertelendi; ağ geri geldiğinde çalıştırılacak."
            self.store.release_claim(task_id, status="deferred_offline", next_run_at=to_iso_utc(defer_dt), last_error=msg)
            self._emit_changed()
            return {"ok": False, "status": "deferred_offline", "summary": msg}

        # 3. Quota deferral check (never silently switches to paid API!)
        steps = task.get("steps") or []
        optional_summary = (_infer_execution_class(steps) == "network" and
                            any(step.get("capability") == "agent.research_summary" for step in steps))
        # Older saved research tasks may still have the former execution class.
        if (task.get("execution_class") == "ai_required"
                and not optional_summary
                and callable(self._quota_checker)):
            exhausted, reason, resets_ts = self._quota_checker()
            if exhausted:
                defer_dt = (
                    datetime.fromtimestamp(resets_ts, tz=timezone.utc)
                    if resets_ts and resets_ts > time.time()
                    else now_utc() + timedelta(minutes=30)
                )
                msg = reason or "Sağlayıcı kotası tükendi; kota yenileninceye kadar ertelendi."
                self.store.release_claim(task_id, status="deferred_quota", next_run_at=to_iso_utc(defer_dt), last_error=msg)
                # One notice per quota wall: a retry that meets the same wall is not a new event. The claim keeps
                # the stored status, so this also holds across restarts and in the background timer.
                if task.get("notify_desktop") and task.get("status") != "deferred_quota":
                    self._notify(f"Kota nedeniyle ertelendi: {task['title']}", msg, urgency="low")
                self._emit_changed()
                return {"ok": False, "status": "deferred_quota", "summary": msg}

        # 4. Conditional trigger check (skipped on explicit manual Run Now)
        cond_detail = ""
        if task.get("task_type") == "conditional" and task.get("condition"):
            matched, cond_detail = self._evaluate_condition(task.get("condition") or {})
        if task.get("task_type") == "conditional" and trigger_source != "manual":
            prev_result = task.get("last_result") if isinstance(task.get("last_result"), dict) else {}
            nxt = compute_next_run(task.get("schedule") or {"kind": "interval", "interval_seconds": 60}, after_utc=now_utc())
            if not matched:
                # Re-arm: the next time the condition becomes true is a new occurrence worth a notification.
                self.store.release_claim(task_id, status="active", next_run_at=to_iso_utc(nxt),
                                         last_result={**prev_result, "condition_state": "unmatched"})
                return {"ok": True, "skipped": True, "summary": f"Koşul henüz sağlanmadı ({cond_detail})."}
            if prev_result.get("condition_state") == "matched":
                # Edge-triggered: a condition that simply stays true is not a new event (no repeat each minute).
                self.store.release_claim(task_id, status="active", next_run_at=to_iso_utc(nxt))
                return {"ok": True, "skipped": True, "summary": f"Koşul sürüyor; zaten bildirildi ({cond_detail})."}

        steps = list(task.get("steps") or [])
        if resume_run_id:
            run_id = resume_run_id
            step_rows = self.store.get_run_steps(run_id)
        else:
            run_id = self.store.create_run(task_id, steps, trigger_source=trigger_source)
            step_rows = self.store.get_run_steps(run_id)

        cancel_ev = threading.Event()
        with self._lock:
            self._cancel_events[task_id] = cancel_ev

        prev_outputs: dict[str, Any] = {}
        artifacts: list[str] = []
        last_summary = ""
        final_status = "completed"
        final_error = ""
        approval_reason = ""
        forbidden = False  # by the owner's own word: no second try

        try:
            for st_row in step_rows:
                idx = int(st_row["step_index"])
                if st_row["status"] == "completed":
                    prev_outputs[st_row["step_id"]] = st_row.get("output") or {}
                    continue
                if cancel_ev.is_set():
                    final_status = "cancelled"
                    final_error = "Görev kullanıcı tarafından iptal edildi."
                    self.store.update_step(run_id, idx, status="skipped", error=final_error)
                    break

                step_spec = steps[idx] if idx < len(steps) else {
                    "id": st_row["step_id"],
                    "capability": st_row["capability"],
                    "arguments": st_row["arguments"],
                }
                if _step_requires_approval(step_spec) and not approved:
                    final_status = "awaiting_approval"
                    approval_reason = (
                        f"'{st_row['capability']}' adımı yayınlama veya hassas sistem değişikliği içerdiği için "
                        "açık kullanıcı onayı olmadan yürütülmedi."
                    )
                    self.store.update_step(run_id, idx, status="awaiting_approval", error=approval_reason)
                    break

                self.store.update_step(run_id, idx, status="running")
                try:
                    task_ctx = dict(task, _approved_run=bool(approved), _condition_detail=cond_detail,
                                    _late_note=late_note)
                    out = self._execute_step(step_spec, task=task_ctx, prev_outputs=prev_outputs, cancel_event=cancel_ev)
                except Exception as exc:
                    out = {"ok": False, "error": str(exc)}

                if out.get("owner_word") == "ask" and not approved:
                    # Not a fault to try again: the owner said something since, so the owner decides.
                    final_status, approval_reason = "awaiting_approval", str(out.get("error") or "")
                    self.store.update_step(run_id, idx, status="awaiting_approval", error=approval_reason)
                    break
                if not out.get("ok", True):
                    forbidden = out.get("owner_word") == "hard"
                    final_status = "failed"
                    final_error = str(out.get("error") or out.get("summary") or "Adım başarısız oldu.")
                    self.store.update_step(run_id, idx, status="failed", output=out, error=final_error)
                    break

                self.store.update_step(run_id, idx, status="completed", output=out)
                prev_outputs[st_row["step_id"]] = out
                if out.get("summary"):
                    last_summary = str(out["summary"])
                for pkey in ("path", "relative_path", "storyboard_path"):
                    pv = str(out.get(pkey) or "").strip()
                    if pv and pv not in artifacts:
                        artifacts.append(pv)
        finally:
            with self._lock:
                self._cancel_events.pop(task_id, None)

        dur_ms = int(round((time.monotonic() - t0) * 1000))
        summary = last_summary or approval_reason or final_error or f"{task['title']} tamamlandı."
        step_already_notified = any(
            isinstance(v, dict) and v.get("notified") for v in prev_outputs.values()
        )
        step_suppress_notify = any(
            isinstance(v, dict) and v.get("suppress_notify") for v in prev_outputs.values()
        )
        # Preserve seen_fingerprints across recurring runs for cross-run duplicate prevention,
        # and collect structured result items across ALL automation types (research, Steam, price, system).
        prev_fps: list[str] = list((task.get("last_result") or {}).get("seen_fingerprints") or []) if isinstance(task.get("last_result"), dict) else []
        candidate_fps: list[str] = list(prev_fps)
        structured_items: list[dict[str, Any]] = []
        new_items_count = 0
        for v in prev_outputs.values():
            if not isinstance(v, dict):
                continue
            if isinstance(v.get("seen_fingerprints"), list):
                candidate_fps = list(v["seen_fingerprints"])[-50:]
            if isinstance(v.get("items"), list) and v["items"]:
                structured_items.extend([dict(x) for x in v["items"][:8] if isinstance(x, dict)])
                new_items_count += int(v.get("new_items_count") or 0)
            elif isinstance(v.get("verified_sources"), list) and v["verified_sources"]:
                for src in v["verified_sources"][:6]:
                    if isinstance(src, dict) and src.get("url"):
                        structured_items.append({
                            "title": str(src.get("title") or src.get("url"))[:180],
                            "url": str(src.get("url"))[:400],
                            "published": str(src.get("published") or "")[:64],
                            "snippet": "",
                            "item_type": "source",
                            "item_type_label_tr": "Kaynak",
                            "image_url": "",
                            "is_new": True,
                            "source": "",
                        })
        want_desktop = bool(task.get("notify_desktop"))
        want_spoken = bool(task.get("notify_spoken"))
        retries_next = int(task.get("retry_count") or 0) + 1
        max_r_cfg = 0 if forbidden else int(task.get("max_retries") or 0)
        will_auto_retry = (
            final_status == "failed"
            and trigger_source != "manual"
            and retries_next <= max_r_cfg
        )
        notified = step_already_notified
        # A manual run (chat "şimdi çalıştır" or the card's Çalıştır button) shows its result where the user is
        # looking; a desktop/spoken notification per manual attempt only piled up critical KDE popups (2026-12-12
        # live: 5 orange popups while the user watched the chat). Scheduled/missed/retry runs still notify.
        attempted_notify = (
            not step_already_notified
            and not step_suppress_notify
            and not will_auto_retry
            and trigger_source != "manual"
            and (want_desktop or want_spoken)
            and final_status in ("completed", "failed", "awaiting_approval")
        )
        if attempted_notify:
            urg = "normal" if final_status == "completed" else "critical" if final_status == "failed" else "normal"
            notif_body = (
                summary
                if final_status == "completed"
                else ("Onayınız bekleniyor.\nAyrıntılar Otomasyon ekranında." if final_status == "awaiting_approval" else final_error or summary)
            )
            notif_body = "\n".join(x for x in (notif_body, cond_detail if cond_detail not in notif_body else "",
                                                late_note) if x)
            notified = self._notify(
                str(task["title"]),
                notif_body,
                urgency=urg,
                desktop=want_desktop,
                spoken=want_spoken,
            )
        # Never burn newly discovered fingerprints when notification was requested and delivery failed!
        seen_fps = prev_fps if (attempted_notify and not notified) else candidate_fps

        self.store.finish_run(
            run_id,
            status=final_status,
            summary=summary,
            result={"steps": prev_outputs,
                    **({"notification_inhibited": True} if getattr(self._notify_inhibited, "inhibited", False) else {})},
            error=final_error,
            artifacts=artifacts,
            approval_reason=approval_reason,
            duration_ms=dur_ms,
            notified=notified,
        )

        # Compute next schedule state (always preserve seen_fingerprints across retries/failures!)
        now_dt = now_utc()
        ttype = str(task.get("task_type") or "one_time")
        sched = task.get("schedule") or {}
        preserved_fps = seen_fps if seen_fps else prev_fps
        last_result = task.get("last_result") if isinstance(task.get("last_result"), dict) else {}
        prior_items = current_results(last_result.get("items"), previous=True, now=now_dt)
        notified_offers = list(last_result.get("steam_notified_offers") or [])
        if notified and final_status == "completed":
            newly_notified = [_steam_offer_notification_key(item) for item in structured_items]
            notified_offers = list(dict.fromkeys(notified_offers + [key for key in newly_notified if key]))[-80:]
        retained = {"items": prior_items, "previous_results": bool(prior_items), "new_items_count": 0,
                    "steam_notified_offers": notified_offers,
                    "ended_items": last_result.get("ended_items") or []}
        if final_status == "awaiting_approval":
            self.store.release_claim(
                task_id, status="awaiting_approval",
                next_run_at="", last_run_at=to_iso_utc(now_dt),
                last_result={**retained, "run_id": run_id, "summary": summary, "artifacts": artifacts, "seen_fingerprints": preserved_fps},
                last_error=approval_reason,
            )
        elif final_status == "cancelled":
            self.store.release_claim(
                task_id, status="cancelled", enabled=False,
                next_run_at="", last_run_at=to_iso_utc(now_dt),
                last_result={**retained, "run_id": run_id, "summary": summary, "artifacts": artifacts, "seen_fingerprints": preserved_fps},
                last_error=final_error,
            )
        elif final_status == "failed":
            retries = retries_next
            max_r = max_r_cfg
            if retries <= max_r:
                nxt = now_dt + timedelta(minutes=2 * retries)
                self.store.release_claim(
                    task_id, status="active", next_run_at=to_iso_utc(nxt),
                    last_run_at=to_iso_utc(now_dt), retry_count=retries,
                    last_result={**retained, "run_id": run_id, "summary": summary, "seen_fingerprints": preserved_fps},
                    last_error=final_error,
                )
            elif ttype in ("recurring", "conditional"):
                # Keep recurring tasks alive for their next scheduled window after a transient outage
                nxt_iso = ""
                if sched.get("kind") not in LOGIN_SCHEDULES:
                    nxt_dt = compute_next_run(sched or {"kind": "interval", "interval_seconds": 300}, after_utc=now_dt)
                    nxt_iso = to_iso_utc(nxt_dt) if nxt_dt else ""
                self.store.release_claim(
                    task_id, status="active", next_run_at=nxt_iso,
                    last_run_at=to_iso_utc(now_dt), retry_count=0,
                    last_result={**retained, "run_id": run_id, "summary": summary, "seen_fingerprints": preserved_fps},
                    last_error=final_error,
                )
            else:
                self.store.release_claim(
                    task_id, status="failed", next_run_at="",
                    last_run_at=to_iso_utc(now_dt), retry_count=retries,
                    last_result={**retained, "run_id": run_id, "summary": summary, "seen_fingerprints": preserved_fps},
                    last_error=final_error,
                )
        else:
            # Completed
            fresh = current_results(structured_items, now=now_dt)[:8]
            used_previous = False
            if prior_items and fresh and not new_items_count and all(
                v.get("result_fingerprint") and not v.get("ai_assisted")
                for v in prev_outputs.values() if isinstance(v, dict)
            ):
                fresh_by_offer = {_campaign_key(x): x for x in fresh}
                still_active_prior = [
                    dict(fresh_by_offer[_campaign_key(p)], is_new=False)
                    for p in prior_items if _campaign_key(p) in fresh_by_offer
                ]
                if still_active_prior:
                    # An offer seen weeks ago that is free again is current too, just not "new".
                    shown = {_campaign_key(p) for p in still_active_prior}
                    fresh = [*still_active_prior, *(x for x in fresh if _campaign_key(x) not in shown)][:8]
            elif prior_items and not fresh:
                used_previous = True
            still_free, ended_items = ended_results(
                last_result.get("items"), fresh, last_result.get("ended_items"), now=now_dt)
            if used_previous:
                gone_offers = {_campaign_key(x) for x in ended_items}
                prior_items = [p for p in prior_items if _campaign_key(p) not in gone_offers]
                used_previous = bool(prior_items)
            else:
                dedup_fresh, seen_fresh = [], set()
                for x in [*fresh, *still_free]:
                    ck = _campaign_key(x)
                    if ck not in seen_fresh:
                        seen_fresh.add(ck)
                        dedup_fresh.append(x)
                fresh = dedup_fresh[:8]
            last_res_payload = {
                "run_id": run_id,
                "summary": summary,
                "artifacts": artifacts,
                "seen_fingerprints": seen_fps,
                "steam_notified_offers": notified_offers,
                "items": fresh or prior_items,
                "ended_items": ended_items,
                "previous_results": bool(used_previous),
                "new_items_count": sum(bool(x.get("is_new")) for x in fresh),
                "notified": bool(notified),
                **({"condition_state": "matched"} if ttype == "conditional" else {}),
            }
            if ttype in ("recurring", "conditional"):
                nxt = compute_next_run(sched or {"kind": "interval", "interval_seconds": 300}, after_utc=now_dt)
                self.store.release_claim(
                    task_id, status="active", next_run_at=to_iso_utc(nxt),
                    last_run_at=to_iso_utc(now_dt), retry_count=0,
                    last_result=last_res_payload,
                    last_error="",
                )
            else:
                self.store.release_claim(
                    task_id, status="completed", enabled=False, next_run_at="",
                    last_run_at=to_iso_utc(now_dt), retry_count=0,
                    last_result=last_res_payload,
                    last_error="",
                )

        self._emit_changed()
        return {
            "ok": final_status == "completed",
            "run_id": run_id,
            "task_id": task_id,
            "status": final_status,
            "summary": summary,
            "artifacts": artifacts,
            "error": final_error,
            "approval_reason": approval_reason,
            "duration_ms": dur_ms,
        }

    def tick_due_tasks(self, *, trigger_source: str = "schedule") -> list[dict[str, Any]]:
        """Evaluate and run due tasks with flock mutual exclusion and misfire handling."""
        if self._paused_for_sleep or time.monotonic() < self._resume_grace_until:
            return []
        lock_path = self.runtime_dir / "scheduler.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        results: list[dict[str, Any]] = []
        with open(lock_path, "a+", encoding="utf-8") as lf:
            try:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return []
            try:
                now = now_utc()
                if self.store.has_enabled_login_tasks():
                    self.store.enqueue_logins(graphical_logins(), now=now)
                claimed = self.store.claim_due_tasks(now_dt=now)
                for idx, task in enumerate(claimed):
                    # Misfire policy check for stale tasks (>120s overdue)
                    due_dt = parse_iso_dt(task.get("next_run_at"))
                    overdue_s = (now - due_dt).total_seconds() if due_dt else 0.0
                    mpolicy = str(task.get("misfire_policy") or "coalesce")
                    if overdue_s > 120.0 and mpolicy == "skip":
                        nxt = compute_next_run(task.get("schedule") or {}, after_utc=now)
                        stays_active = task.get("task_type") in ("recurring", "conditional")
                        self.store.release_claim(
                            task["id"],
                            status="active" if stays_active else "completed",
                            enabled=stays_active,
                            next_run_at=to_iso_utc(nxt) if stays_active else "",
                            last_error="Kaçırılan çalışma atlandı.",
                        )
                        results.append({"task_id": task["id"], "status": "skipped_misfire"})
                        continue
                    kind = (task.get("schedule") or {}).get("kind")
                    source = kind if kind in LOGIN_SCHEDULES else trigger_source
                    late = overdue_s > 120.0 and kind not in LOGIN_SCHEDULES and task.get("task_type") != "conditional"
                    res = self.execute_task(task["id"], trigger_source=source,
                                            scheduled_at=str(task.get("next_run_at") or "") if late else "")
                    results.append(res)
                    if idx < len(claimed) - 1:
                        time.sleep(0.2)
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
        return results

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            ev = self._cancel_events.get(task_id)
            if ev is not None:
                ev.set()
        updated = self.store.update_task(task_id, {"enabled": False, "status": "cancelled", "next_run_at": ""})
        self._emit_changed()
        return {"ok": updated is not None, "task": updated}

    def retry_task(self, task_id: str, *, approve: bool = False) -> dict[str, Any]:
        runs = self.store.list_runs(task_id=task_id, limit=1)
        resume_id = ""
        if runs and runs[0].get("status") in ("failed", "awaiting_approval"):
            resume_id = str(runs[0]["run_id"])
        self.store.update_task(task_id, {"enabled": True, "status": "active"})
        return self.execute_task(task_id, trigger_source="retry", approved=approve, resume_run_id=resume_id)

    # ---- Static systemd --user background timer (opt-in, rollback-safe) ----

    def _systemd_user_dir(self) -> Path:
        xdg = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
        return base / "systemd" / "user"

    def _foreign_scheduler_unit(self, service_path: Path) -> bool:
        if not service_path.is_file():
            return False
        match = re.search(r'--profile "([^"]+)"', service_path.read_text(encoding="utf-8"))
        return not match or Path(match.group(1)).resolve() != self.runtime_dir.resolve()

    def systemd_timer_status(self) -> dict[str, Any]:
        unit_dir = self._systemd_user_dir()
        timer_p = unit_dir / _SYSTEMD_TIMER_NAME
        svc_p = unit_dir / _SYSTEMD_SERVICE_NAME
        if self._foreign_scheduler_unit(svc_p):
            return {
                "installed": False, "active": False, "other_profile": True,
                "note_tr": "Arka plan zamanlayıcısı başka bir Yaver profiline bağlı.",
            }
        installed = timer_p.is_file() and svc_p.is_file()
        discovery_only = installed and "--discover-component-updates" in svc_p.read_text(encoding="utf-8")
        active = False
        if installed and shutil.which("systemctl"):
            r = subprocess.run(
                ["systemctl", "--user", "is-active", _SYSTEMD_TIMER_NAME],
                capture_output=True, text=True, timeout=3.0, check=False,
            )
            active = r.returncode == 0 and r.stdout.strip() == "active"
        linger = "unknown"
        if shutil.which("loginctl"):
            r2 = subprocess.run(
                ["loginctl", "show-user", os.environ.get("USER", ""), "-p", "Linger", "--value"],
                capture_output=True, text=True, timeout=3.0, check=False,
            )
            if r2.returncode == 0:
                linger = r2.stdout.strip() or "no"
        return {
            "installed": installed,
            "active": active,
            "timer_path": str(timer_p),
            "service_path": str(svc_p),
            "linger": linger,
            "discovery_only": discovery_only,
            "note_tr": (
                ("GUI kapalıyken yalnız günlük bileşen keşfi etkin."
                 if discovery_only else
                 "Arka plan zamanlayıcısı etkin (GUI kapalıyken oturum açık olduğu sürece çalışır).")
                if active else
                "Arka plan zamanlayıcısı kapalı (yalnızca Yaver açıkken çalışır)."
            ),
        }

    def _render_systemd_units(self, *, discovery_only: bool, svc_name: str, interval_sec: int = 60,
                              boot_sec: int = 45, random_delay_sec: int = 5) -> tuple[str, str]:
        mode = "--discover-component-updates" if discovery_only else "--run-due-jobs"
        launcher = _yaver_root() / "yaver"
        if launcher.is_file() and os.access(launcher, os.X_OK):
            exec_cmd = f'"{launcher}" {mode} --profile "{self.runtime_dir.resolve()}"'
        else:
            exec_cmd = f'"{sys.executable}" -m yaver_linux {mode} --profile "{self.runtime_dir.resolve()}"'

        svc_content = (
            "[Unit]\n"
            "Description=Yaver Linux Background Task Tick (Non-Root)\n"
            "After=graphical-session.target\n\n"
            "[Service]\n"
            "Type=oneshot\n"
            "Nice=10\n"
            "PassEnvironment=DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR WAYLAND_DISPLAY XDG_CURRENT_DESKTOP\n"
            f"ExecStart={exec_cmd}\n"
            "NoNewPrivileges=yes\n"
        )
        timer_content = (
            "[Unit]\n"
            "Description=Yaver Linux Scheduled Tasks Timer\n\n"
            "[Timer]\n"
            + ("OnCalendar=daily\n" if discovery_only else
               f"OnActiveSec={max(1, int(boot_sec))}s\nOnUnitActiveSec={max(5, int(interval_sec))}s\n")
            +
            f"RandomizedDelaySec={max(0, int(random_delay_sec))}s\n"
            "Persistent=true\n"
            "WakeSystem=false\n"
            f"Unit={svc_name}\n\n"
            "[Install]\n"
            "WantedBy=timers.target\n"
        )
        return svc_content, timer_content

    def migrate_systemd_units(self) -> dict[str, Any]:
        """Bring an already installed background unit to the current template, keeping its mode
        (daily discovery vs. due-job tick) and enabled state, so a Yaver update never needs a manual
        off/on. Only this profile's own unit is touched (a test profile never rewrites the owner's)."""
        unit_dir = self._systemd_user_dir()
        svc_p = unit_dir / _SYSTEMD_SERVICE_NAME
        timer_p = unit_dir / _SYSTEMD_TIMER_NAME
        if not (svc_p.is_file() and timer_p.is_file()):
            return {"migrated": False, "reason": "not_installed"}
        current_svc = svc_p.read_text(encoding="utf-8")
        current_timer = timer_p.read_text(encoding="utf-8")
        m = re.search(r'--profile "([^"]+)"', current_svc)
        if not m or Path(m.group(1)).resolve() != self.runtime_dir.resolve():
            return {"migrated": False, "reason": "other_profile"}
        discovery_only = "--discover-component-updates" in current_svc
        new_svc, new_timer = self._render_systemd_units(discovery_only=discovery_only, svc_name=_SYSTEMD_SERVICE_NAME)
        if new_svc == current_svc and new_timer == current_timer:
            return {"migrated": False, "reason": "current"}
        status = self.systemd_timer_status()
        svc_p.write_text(new_svc, encoding="utf-8")
        timer_p.write_text(new_timer, encoding="utf-8")
        try:
            from .guardian import record_yaver_managed_file
            record_yaver_managed_file(self.runtime_dir, svc_p, new_svc)
            record_yaver_managed_file(self.runtime_dir, timer_p, new_timer)
        except Exception:
            pass
        if shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=5.0, check=False)
            if status.get("active"):
                subprocess.run(["systemctl", "--user", "restart", _SYSTEMD_TIMER_NAME], capture_output=True, timeout=5.0, check=False)
        return {"migrated": True, "discovery_only": discovery_only, "was_active": bool(status.get("active"))}

    def set_systemd_timer_enabled(
        self,
        enabled: bool,
        *,
        unit_prefix: str = "yaver-zamanlayici",
        interval_sec: int = 60,
        boot_sec: int = 45,
        random_delay_sec: int = 5,
        discovery_only: bool = False,
        preserve_automation: bool = True,
    ) -> dict[str, Any]:
        """Install or cleanly roll back the single static user systemd timer (NEVER model-callable)."""
        safe_prefix = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(unit_prefix or "yaver-zamanlayici")).strip("-") or "yaver-zamanlayici"
        timer_name = f"{safe_prefix}.timer"
        svc_name = f"{safe_prefix}.service"
        unit_dir = self._systemd_user_dir()
        timer_p = unit_dir / timer_name
        svc_p = unit_dir / svc_name
        discovery_marker = unit_dir / "yaver-component-discovery.enabled"
        if self._foreign_scheduler_unit(svc_p):
            return self.systemd_timer_status()
        if not enabled:
            if safe_prefix == "yaver-zamanlayici" and discovery_marker.is_file():
                return self.set_systemd_timer_enabled(True, discovery_only=True, preserve_automation=False)
            if shutil.which("systemctl"):
                subprocess.run(["systemctl", "--user", "disable", "--now", timer_name], capture_output=True, timeout=5.0, check=False)
            timer_p.unlink(missing_ok=True)
            svc_p.unlink(missing_ok=True)
            if shutil.which("systemctl"):
                subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=5.0, check=False)
            return self.systemd_timer_status()

        unit_dir.mkdir(parents=True, exist_ok=True)
        if discovery_only and safe_prefix == "yaver-zamanlayici":
            from ..component_updates import write_file
            marker_text = str(self.runtime_dir.resolve()) + "\n"
            write_file(discovery_marker, marker_text)
            try:
                from .guardian import record_yaver_managed_file
                record_yaver_managed_file(self.runtime_dir, discovery_marker, marker_text)
            except Exception:
                pass
            if preserve_automation and svc_p.is_file() and "--run-due-jobs" in svc_p.read_text(encoding="utf-8"):
                # The already configured automation service performs discovery on its tick.
                return self.systemd_timer_status()
        svc_content, timer_content = self._render_systemd_units(
            discovery_only=discovery_only, svc_name=svc_name, interval_sec=interval_sec,
            boot_sec=boot_sec, random_delay_sec=random_delay_sec)
        svc_p.write_text(svc_content, encoding="utf-8")
        timer_p.write_text(timer_content, encoding="utf-8")
        try:
            # Content-based provenance for the health & security monitor (not a name allowlist).
            from .guardian import record_yaver_managed_file
            record_yaver_managed_file(self.runtime_dir, svc_p, svc_content)
            record_yaver_managed_file(self.runtime_dir, timer_p, timer_content)
        except Exception:
            pass
        if shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=5.0, check=False)
            subprocess.run(["systemctl", "--user", "enable", "--now", timer_name], capture_output=True, timeout=5.0, check=False)
            subprocess.run(["systemctl", "--user", "restart", timer_name], capture_output=True, timeout=5.0, check=False)
        return self.systemd_timer_status()

    def _background_opt_out_path(self) -> Path:
        return self.runtime_dir / "background-scheduler.optout"

    def set_background_opt_out(self, opted_out: bool) -> None:
        """Remember the owner's explicit "Arka plan zamanlayıcısı kapalı" choice for this profile."""
        p = self._background_opt_out_path()
        if opted_out:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("1\n", encoding="utf-8")
        else:
            p.unlink(missing_ok=True)

    def ensure_background_scheduler(self) -> dict[str, Any]:
        """Keep the user-level timer installed while this profile has an enabled automation.

        Without it a scheduled task only ran while the Yaver window or tray process was alive; closing
        Yaver silently stopped every automation. Non-root user unit (no Polkit), the owner's explicit
        opt-out is respected, another profile's unit is never touched and isolated test profiles never
        install units. Cheap when nothing changes: only file checks, no systemctl call.
        """
        if os.environ.get("YAVER_ISOLATED_PROFILE"):
            return {"changed": False, "reason": "isolated_profile"}
        from ..desktop_notifications import desktop_side_effects_allowed
        if not desktop_side_effects_allowed():
            return {"changed": False, "reason": "test_run_no_desktop_side_effects"}
        if self._background_opt_out_path().exists():
            return {"changed": False, "reason": "opt_out"}
        svc_p = self._systemd_user_dir() / _SYSTEMD_SERVICE_NAME
        timer_p = self._systemd_user_dir() / _SYSTEMD_TIMER_NAME
        if self._foreign_scheduler_unit(svc_p):
            return {"changed": False, "reason": "other_profile"}
        with self.store._lock, self.store._connect() as conn:
            enabled = int(conn.execute(
                "SELECT COUNT(*) FROM automation_tasks WHERE enabled = 1 AND status NOT IN ('completed', 'cancelled')"
            ).fetchone()[0])
        proactive_enabled = False
        briefing_enabled = False
        profile_root = self.runtime_dir.parent if self.runtime_dir.name == "actions" else self.runtime_dir
        for pref_cand in (profile_root / "preferences.json", self.runtime_dir / "preferences.json"):
            if pref_cand.is_file():
                try:
                    pvals = json.loads(pref_cand.read_text(encoding="utf-8"))
                    if isinstance(pvals, dict):
                        proactive_enabled = bool(pvals.get("proactiveEnabled", False))
                        briefing_enabled = bool(pvals.get("startupBriefingEnabled", False))
                    break
                except (OSError, ValueError):
                    pass
        if not enabled and not proactive_enabled and not briefing_enabled:
            return {"changed": False, "reason": "no_enabled_task"}
        if svc_p.is_file() and timer_p.is_file() and "--run-due-jobs" in svc_p.read_text(encoding="utf-8"):
            if not shutil.which("systemctl") or self.systemd_timer_status().get("active"):
                return {"changed": False, "reason": "installed"}
        status = self.set_systemd_timer_enabled(True)
        return {
            "changed": True,
            "status": status,
            "triggers": {
                "enabled_tasks": enabled,
                "proactive_enabled": proactive_enabled,
                "briefing_enabled": briefing_enabled,
            },
        }

    # ---- Deferred Capability Registration (for natural-language chat creation & control) ----

    def register_capabilities(self, registry) -> None:
        registry.register(
            CapabilitySpec(
                name="automation.create_task",
                title_tr="Zamanlanmış, koşullu veya çok adımlı görev oluştur",
                description_tr=(
                    "Doğal dil isteğinden tek seferlik, yinelenen (saat, aralık veya masaüstü oturumu açılışı), "
                    "koşullu veya mevcut Yaver yeteneklerini kullanan çok adımlı kalıcı görev oluşturur."
                ),
                category="automation",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["title"],
                    "properties": {
                        "title": {"type": "string", "minLength": 1, "maxLength": 160},
                        "description": {"type": "string", "maxLength": 1000},
                        "task_type": {"type": "string", "enum": ["one_time", "recurring", "conditional", "workflow"]},
                        "replace_task_id": {"type": "string", "maxLength": 64,
                                            "description": "Mevcut görevi yeni kayıt açmadan düzeltmek için görev kimliği."},
                        "schedule": {
                            "type": "object",
                            "properties": {
                                "kind": {"type": "string", "enum": ["immediate", "once", "one_time", "interval", "daily", "weekly", "monthly", "cron", *LOGIN_SCHEDULES]},
                                "run_at": {"type": "string"},
                                "delay_seconds": {"type": "number", "minimum": 1, "maximum": 2592000},
                                "interval_seconds": {"type": "integer", "minimum": 30, "maximum": 2592000},
                                "time_hhmm": {"type": "string"},
                                "days_of_week": {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 6}},
                                "day_of_month": {"type": "integer", "minimum": 1, "maximum": 31},
                                "cron": {"type": "string"},
                            },
                            "additionalProperties": False,
                        },
                        "condition": {
                            "type": "object",
                            "properties": {
                                "metric": {"type": "string"},
                                "op": {"type": "string", "enum": [">=", ">", "<=", "<", "=="]},
                                "threshold": {"type": "number"},
                                "path": {"type": "string"},
                            },
                            "additionalProperties": False,
                        },
                        "steps": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "required": ["capability"],
                                "properties": {
                                    "id": {"type": "string"},
                                    "capability": {"type": "string"},
                                    "arguments": {"type": "object", "additionalProperties": True},
                                    "idempotent": {"type": "boolean"},
                                    "requires_approval": {"type": "boolean"},
                                },
                                "additionalProperties": False,
                            },
                        },
                        "misfire_policy": {"type": "string", "enum": ["coalesce", "skip", "run_once"]},
                        "notify_desktop": {"type": "boolean"},
                        "notify_spoken": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=self._cap_create_task,
                source="automation",
            ),
            replace=True,
        )
        registry.register(
            CapabilitySpec(
                name="automation.list_tasks",
                title_tr="Otomasyon görevlerini ve geçmişini listele",
                description_tr="Kayıtlı zamanlanmış/koşullu görevleri, durumlarını, sonraki çalışma zamanlarını ve son çalışma geçmişini listeler; task_id ve runs_offset ile bir görevin arşivlenmiş eski çalışmalarını da.",
                category="automation",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "status": {"type": "string"},
                        "include_runs": {"type": "boolean"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                        "task_id": {"type": "string"},
                        "runs_offset": {"type": "integer", "minimum": 0},
                    },
                    "additionalProperties": False,
                },
                handler=self._cap_list_tasks,
                source="automation",
            ),
            replace=True,
        )
        registry.register(
            CapabilitySpec(
                name="automation.control_task",
                title_tr="Otomasyon görevini yönet (duraklat/sürdür/çalıştır/iptal/sil)",
                description_tr="Mevcut bir otomasyon görevini duraklatır, sürdürür, hemen çalıştırır, yeniden dener, iptal eder veya siler.",
                category="automation",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["task_id", "action"],
                    "properties": {
                        "task_id": {"type": "string", "minLength": 3, "maxLength": 64},
                        "action": {"type": "string", "enum": ["pause", "resume", "run_now", "cancel", "retry", "delete"]},
                    },
                    "additionalProperties": False,
                },
                handler=self._cap_control_task,
                source="automation",
            ),
            replace=True,
        )

    @staticmethod
    def _purpose_tokens(title: str, description: str, steps: Any) -> set[str]:
        from ..network.relevance import fold
        text = " ".join([title, description] + [
            str((s.get("arguments") or {}).get("query") or (s.get("arguments") or {}).get("goal") or "")
            for s in (steps or []) if isinstance(s, dict)
        ])
        return {w[:5] for w in re.findall(r"[a-z0-9]+", fold(text)) if len(w) >= 3 and w not in _PURPOSE_STOP}

    def _find_duplicate_task(self, p: dict[str, Any]) -> dict[str, Any] | None:
        """Same schedule + overlapping purpose among active/paused tasks (cancelled/finished ones don't count)."""
        sched = p.get("schedule") if isinstance(p.get("schedule"), dict) else {}
        if not sched or sched.get("kind") in ("immediate",):
            return None
        want = self._purpose_tokens(str(p.get("title") or ""), str(p.get("description") or ""), p.get("steps"))
        if len(want) < 2:
            return None
        for t in self.store.list_tasks(limit=100):
            if t.get("status") not in ("active", "paused"):
                continue
            ts = t.get("schedule") or {}
            if ts.get("kind") != sched.get("kind"):
                continue
            if any(str(ts.get(k) or "") != str(sched.get(k) or "") for k in ("time_hhmm", "interval_seconds", "weekday", "day")):
                continue
            have = self._purpose_tokens(str(t.get("title") or ""), str(t.get("description") or ""), t.get("steps"))
            if have and len(want & have) / max(1, min(len(want), len(have))) >= 0.6:
                return t
        return None

    def _cap_create_task(self, p: dict[str, Any], ctx: dict[str, Any], _h) -> dict[str, Any]:
        ws = str((ctx or {}).get("workspace_root") or getattr(self._agent, "workspace_root", "") or "")
        # Correct an existing task in place instead of create → cancel → create churn (2026-12-12: 4 tasks for one
        # request). Keeps the id, run history and seen fingerprints, so no duplicate notifications follow.
        replace_id = str(p.get("replace_task_id") or "").strip()
        if replace_id:
            if not self.store.get_task(replace_id):
                return {"ok": False, "error": f"Düzeltilecek görev bulunamadı: {replace_id}"}
            patch = {k: p[k] for k in ("title", "description", "task_type", "schedule", "condition", "steps") if k in p}
            for k in ("notify_desktop", "notify_spoken"):
                if k in p:
                    patch[k] = bool(p[k])
            task = self.store.update_task(replace_id, patch)
            self._emit_changed()
            return {"ok": task is not None, "verified": task is not None, "task": task, "updated": True,
                    "summary": f"Mevcut görev güncellendi: '{task['title']}' ({task['id']}) · {task['schedule_label']}."}
        dup = self._find_duplicate_task(p)
        if dup is not None:
            return {
                "ok": True, "verified": True, "task": dup, "duplicate_of": dup["id"],
                "summary": (f"Aynı amaçlı ve aynı zamanlı görev zaten var: '{dup['title']}' ({dup['id']}) · "
                            f"{dup['schedule_label']}. Yeni görev açılmadı. Sorguyu veya adımları değiştirmek için "
                            f"automation_create_task'ı replace_task_id='{dup['id']}' ile çağır."),
            }
        task = self.store.create_task(
            title=str(p["title"]),
            description=str(p.get("description") or ""),
            task_type=str(p.get("task_type") or "one_time"),
            schedule=p.get("schedule"),
            condition=p.get("condition"),
            steps=p.get("steps"),
            misfire_policy=str(p.get("misfire_policy") or "coalesce"),
            notify_desktop=bool(p.get("notify_desktop", True)),
            notify_spoken=bool(p.get("notify_spoken", False)),
            workspace_root=ws,
            created_by="assistant",
        )
        self._emit_changed()
        return {
            "ok": True,
            "verified": True,
            "task": task,
            "summary": (
                f"Görev oluşturuldu: '{task['title']}' ({task['id']}) · "
                f"{task['schedule_label']} · Sonraki çalışma: {task['next_run_tr']}."
            ),
        }

    def _cap_list_tasks(self, p: dict[str, Any], _ctx, _h) -> dict[str, Any]:
        tasks = self.store.list_tasks(status=str(p.get("status") or ""), limit=int(p.get("limit") or 25))
        wanted = str(p.get("task_id") or "")
        if wanted:
            tasks = [t for t in tasks if t["id"] == wanted] or [t for t in (self.store.get_task(wanted),) if t]
        history = self.store.run_history(task_id=wanted, offset=int(p.get("runs_offset") or 0), limit=15) if p.get("include_runs", True) else {}
        runs = history.get("runs", [])
        lines = [f"Kayıtlı otomasyon görevleri ({len(tasks)} adet):"]
        for t in tasks[:12]:
            lines.append(f"- [{t['status']}] {t['title']} ({t['id']}) · {t['schedule_label']} · Sonraki: {t['next_run_tr']}")
        return {
            "ok": True,
            "verified": True,
            "count": len(tasks),
            "tasks": tasks,
            "runs": runs,
            "runs_total": history.get("total", 0),
            "summary": "\n".join(lines) if tasks else "Kayıtlı otomasyon görevi bulunmuyor.",
        }

    def _cap_control_task(self, p: dict[str, Any], _ctx, _h) -> dict[str, Any]:
        tid = str(p["task_id"])
        act = str(p["action"])
        if act == "pause":
            t = self.store.update_task(tid, {"enabled": False, "status": "paused"})
            self._emit_changed()
            return {"ok": t is not None, "verified": t is not None, "task": t, "summary": f"Görev duraklatıldı: {tid}"}
        if act == "resume":
            existing = self.store.get_task(tid)
            if not existing:
                return {"ok": False, "error": "Görev bulunamadı."}
            nxt = compute_next_run(existing.get("schedule") or {}, after_utc=now_utc())
            t = self.store.update_task(tid, {"enabled": True, "status": "active", "next_run_at": to_iso_utc(nxt)})
            self._emit_changed()
            return {"ok": True, "verified": True, "task": t, "summary": f"Görev sürdürüldü: {tid}"}
        if act == "run_now":
            res = self.execute_task(tid, trigger_source="manual")
            return {**res, "verified": bool(res.get("ok") or res.get("status") == "awaiting_approval")}
        if act == "cancel":
            res = self.cancel_task(tid)
            return {"ok": res["ok"], "verified": res["ok"], "summary": f"Görev iptal edildi: {tid}"}
        if act == "retry":
            res = self.retry_task(tid)
            return {**res, "verified": bool(res.get("ok"))}
        if act == "delete":
            ok = self.store.delete_task(tid)
            self._emit_changed()
            return {"ok": ok, "verified": ok, "summary": f"Görev silindi: {tid}" if ok else "Görev bulunamadı."}
        return {"ok": False, "error": f"Bilinmeyen eylem: {act}"}


def _guardian_scan_due(guardian: Any, *, now: float | None = None) -> bool:
    """The tick runs every minute; a full health/security scan (vulnerability feed included) only when the
    Guardian's own interval has elapsed since the last scan by either the GUI or an earlier tick."""
    cfg = guardian.get_config()
    interval = max(60, int(cfg.get("interval_seconds") or 300))
    last = (guardian.get_state("last_scan") or {}).get("scanned_at") or ""
    try:
        last_ts = datetime.fromisoformat(str(last).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return True
    return ((now if now is not None else time.time()) - last_ts) >= interval - 5


def run_due_jobs_cli(runtime_dir: Path) -> int:
    """Headless non-root background tick executed by `yaver --run-due-jobs` when GUI is closed."""
    from .guardian import GuardianService

    runtime_dir = Path(runtime_dir)
    # Resolve both profile root (preferences.json, budgets) and actions dir (tasks.sqlite3) cleanly
    if (runtime_dir / "preferences.json").is_file():
        profile_root = runtime_dir
        auto_dir = runtime_dir / "actions" if (runtime_dir / "actions" / "tasks.sqlite3").is_file() else runtime_dir
    elif runtime_dir.name == "actions" and (runtime_dir.parent / "preferences.json").is_file():
        profile_root = runtime_dir.parent
        auto_dir = runtime_dir
    else:
        profile_root = runtime_dir
        auto_dir = runtime_dir

    from ..preferences import Preferences
    from ..providers.quota_state import ledger_for, set_default_ledger
    # Same persistent quota ledger as the GUI: a background run never relaunches an exhausted provider.
    set_default_ledger(ledger_for(profile_root))
    guardian = GuardianService(auto_dir)
    agent = None
    try:
        # Lightweight SQLite due-check FIRST — avoids cold-importing PySide6/AgentService and
        # touching task-context.db every 60 seconds when zero tasks are due!
        store = AutomationStore(auto_dir / "tasks.sqlite3")
        store.reconcile_interrupted_runs()
        now_iso = to_iso_utc(now_utc())
        with store._lock, store._connect() as conn:
            due_count = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM automation_tasks
                    WHERE enabled = 1
                      AND status IN ('active', 'deferred_offline', 'deferred_quota')
                      AND claim_token = ''
                      AND (next_run_at = '' OR next_run_at <= ?)
                    """,
                    (now_iso,),
                ).fetchone()[0]
            )

        built: list[Any] = []

        def build_agent():
            from .service import AgentService
            from ..network.budget import SearchBudget
            from ..network.exa_budget import ExaBudget
            from ..network.search import SearchBroker
            from ..network.serper_budget import SerperBudget
            from ..network.tavily_budget import TavilyBudget

            prefs = Preferences(profile_root)
            broker = SearchBroker(
                budget=SearchBudget(profile_root / "search-budget.sqlite3"),
                serper_budget=SerperBudget(profile_root / "serper-budget.sqlite3"),
                exa_budget=ExaBudget(profile_root / "exa-budget.sqlite3"),
                tavily_budget=TavilyBudget(profile_root / "tavily-budget.sqlite3"),
            )
            ws = profile_root / "workspace"
            ws.mkdir(parents=True, exist_ok=True)
            built.append(AgentService(
                profile_root / "agent",
                workspace_root=ws,
                preferences_getter=lambda: dict(prefs.values),
                search_broker=broker,
            ))
            return built[-1]

        from .automation_summary import summarizer
        svc = AutomationService(
            auto_dir,
            ai_summarizer=summarizer(profile_root),
            agent_service=None,
            agent_factory=build_agent,
            guardian_service=guardian,
            mode_getter=lambda: "Sadece Öneri",
            notification_preferences=lambda: dict(Preferences(profile_root).values),
        )
        results = svc.tick_due_tasks(trigger_source="background_timer") if due_count > 0 else []
        agent = built[-1] if built else None
        marker = svc._systemd_user_dir() / "yaver-component-discovery.enabled"
        components = {"status": "not-configured"}
        try:
            if marker.is_file():
                marker_val = marker.read_text(encoding="utf-8").strip()
                if marker_val in (str(runtime_dir.resolve()), str(profile_root.resolve())):
                    from ..component_updates import check_daily_components
                    components = check_daily_components(profile_root)
        except (OSError, ValueError) as exc:
            components = {"status": "error", "kind": type(exc).__name__}
        guardian_summary = None
        feed_update = None
        from .guardian_daemon import is_daemon_holding_lock
        from .guardian_scan_cache import assess_system_load_and_thermals
        from ..desktop_notifications import desktop_side_effects_allowed
        daemon_running = is_daemon_holding_lock(auto_dir)
        defer_heavy_now = bool(assess_system_load_and_thermals().get("defer_heavy"))
        # Stagger heavy background maintenance: at most ONE heavy job per 1-minute headless tick
        # so ending a game never causes feeds + coverage + full scan + clamscan + research to pile up.
        heavy_jobs_ran = 0
        if guardian.get_config().get("enabled") and not daemon_running and not defer_heavy_now:
            try:
                if guardian.feed_manager.is_update_due() and heavy_jobs_ran == 0:
                    f_res = guardian.update_threat_feeds(force=False, allow_network=desktop_side_effects_allowed())
                    feed_update = {
                        "ok": bool(f_res.get("ok")),
                        "status": (f_res.get("state") or {}).get("last_status", ""),
                    }
                    heavy_jobs_ran += 1
                elif desktop_side_effects_allowed() and heavy_jobs_ran == 0:
                    from .guardian import refresh_package_coverage
                    refresh_package_coverage(guardian.runtime_dir)
                    heavy_jobs_ran += 1
            except Exception as exc:
                feed_update = feed_update or {"ok": False, "error": type(exc).__name__}
        if guardian.get_config().get("enabled") and not daemon_running and not defer_heavy_now and heavy_jobs_ran == 0 and _guardian_scan_due(guardian):
            g_res = guardian.run_scan(manual=False, include_vulnerabilities=True)
            guardian_summary = {
                "health": (g_res.get("health") or {}).get("label_tr"), "security": (g_res.get("security") or {}).get("label_tr"),
                "status_label": g_res.get("status_label"),
                "coverage_pct": g_res.get("coverage_pct"),
                "findings_count": len(g_res.get("findings") or []),
            }
            heavy_jobs_ran += 1
        if guardian.get_config().get("enabled") and not daemon_running and not defer_heavy_now and heavy_jobs_ran == 0:
            try:
                s_res = guardian.run_due_scheduled_scans()
                if s_res and not (isinstance(s_res, dict) and s_res.get("skipped")):
                    heavy_jobs_ran += 1
            except Exception:
                pass
        autonomous_research = {"skipped": True, "code": "staggered_post_heavy" if heavy_jobs_ran > 0 else "not_enabled"}
        if not defer_heavy_now and heavy_jobs_ran == 0:
            try:
                from ..learning.researcher import run_due_research_headless
                autonomous_research = run_due_research_headless(
                    profile_root,
                    force_manual=False,
                    allow_network=desktop_side_effects_allowed(),
                )
            except Exception as exc:
                autonomous_research = {"ok": False, "error": type(exc).__name__}
        elif defer_heavy_now:
            autonomous_research = {"skipped": True, "code": "deferred_workload"}

        scheduled_briefing = {"skipped": True, "reason": "disabled"}
        try:
            prefs_obj = Preferences(profile_root)
            if bool(prefs_obj.values.get("startupBriefingEnabled", False)):
                from .startup_briefing import run_scheduled_briefing_tick
                b_prefs = {
                    "enabled": True,
                    "user_name": str(prefs_obj.values.get("addressName") or ""),
                    "frequency": str(prefs_obj.values.get("startupBriefingFrequency") or "once_daily"),
                    "scheduled_time": str(prefs_obj.values.get("startupBriefingScheduledTime") or "08:30"),
                    "notify_desktop": bool(prefs_obj.values.get("startupBriefingNotifyDesktop", True)),
                    "reminders": bool(prefs_obj.values.get("startupBriefingReminders", True)),
                    "interrupted_tasks": bool(prefs_obj.values.get("startupBriefingInterruptedTasks", True)),
                    "weather": bool(prefs_obj.values.get("locationUseAllowed", True))
                    and bool(prefs_obj.values.get("startupBriefingWeather", True)),
                    "news": bool(prefs_obj.values.get("startupBriefingNews", True)),
                    "security": bool(prefs_obj.values.get("startupBriefingSecurity", True)),
                    "system_health": bool(prefs_obj.values.get("startupBriefingSystemHealth", True)),
                    "updates": bool(prefs_obj.values.get("startupBriefingUpdates", True)),
                    "tasks": bool(prefs_obj.values.get("startupBriefingTasks", True)),
                    "spoken": bool(prefs_obj.values.get("startupBriefingSpoken", False)),
                    "city": str(prefs_obj.values.get("savedLocation") or ""),
                    "weather_place": prefs_obj.values.get("weatherPlace") if isinstance(prefs_obj.values.get("weatherPlace"), dict) else None,
                }
                scheduled_briefing = run_scheduled_briefing_tick(
                    auto_dir,
                    prefs=b_prefs,
                    allow_network=desktop_side_effects_allowed(),
                    send_notification=desktop_side_effects_allowed() and bool(prefs_obj.values["desktopNotifications"]),
                )
        except Exception as exc:
            scheduled_briefing = {"ok": False, "error": type(exc).__name__}

        proactive_tick = {"skipped": True, "reason": "disabled"}
        try:
            prefs_obj = Preferences(profile_root)
            if bool(prefs_obj.values.get("proactiveEnabled", False)):
                from ..proactive_assistant import ProactiveAssistantEngine
                p_prefs = {
                    "enabled": True,
                    "quiet_hours_enabled": bool(prefs_obj.values.get("proactiveQuietHoursEnabled", True)),
                    "quiet_hours_start": str(prefs_obj.values.get("proactiveQuietHoursStart") or "23:00"),
                    "quiet_hours_end": str(prefs_obj.values.get("proactiveQuietHoursEnd") or "08:00"),
                    "respect_game_mode": bool(prefs_obj.values.get("proactiveRespectGameMode", True)),
                    "allow_critical_security_in_game_mode": bool(
                        prefs_obj.values.get("proactiveAllowCriticalSecurityInGameMode", True)
                    ),
                    "min_severity": str(prefs_obj.values.get("proactiveMinSeverity") or "attention"),
                    "cooldown_minutes": int(prefs_obj.values.get("proactiveCooldownMinutes") or 90),
                    "daily_non_critical_limit": int(prefs_obj.values.get("proactiveDailyNonCriticalLimit") or 4),
                    "categories": dict(prefs_obj.values.get("proactiveCategories") or {}),
                }
                proactive_tick = ProactiveAssistantEngine(profile_root).evaluate_and_dispatch(
                    p_prefs,
                    dispatch_notify=desktop_side_effects_allowed() and bool(prefs_obj.values["desktopNotifications"]),
                    still_enabled=lambda: bool(Preferences(profile_root).values["proactiveEnabled"]),
                )
        except Exception as exc:
            proactive_tick = {"ok": False, "error": type(exc).__name__}

        learning_maintenance: dict[str, Any] = {"skipped": True, "reason": "not_configured"}
        if os.environ.get("YAVER_LEARNING_ENABLED", "1").strip() == "0":
            learning_maintenance = {"skipped": True, "reason": "env_disabled"}
        elif defer_heavy_now:
            learning_maintenance = {"skipped": True, "reason": "deferred_workload"}
        elif heavy_jobs_ran > 0:
            learning_maintenance = {"skipped": True, "reason": "staggered_post_heavy"}
        else:
            learn_db = profile_root / "learning" / "learning.sqlite3"
            if learn_db.is_file():
                ls = None
                try:
                    from ..learning.store import LearningStore
                    from ..learning.maintenance import LearningMaintenanceEngine
                    ls = LearningStore(learn_db)
                    l_cfg = ls.get_settings()
                    if not l_cfg.get("enabled", True) or not l_cfg.get("auto_maintenance_enabled", True):
                        learning_maintenance = {"skipped": True, "reason": "disabled"}
                    else:
                        maint = LearningMaintenanceEngine(ls)
                        due = maint.due_cadences()
                        if not due:
                            learning_maintenance = {"skipped": True, "reason": "up_to_date"}
                        else:
                            m_res = maint.run_maintenance(cadence="auto", force=False)
                            learning_maintenance = {
                                "ok": bool(m_res.get("ok")),
                                "status": str(m_res.get("status") or ""),
                                "cadence": str(m_res.get("cadence") or due[0]),
                                "due_cadences": list(due),
                                "summary_tr": str(m_res.get("summary_tr") or ""),
                            }
                            if m_res.get("status") == "completed":
                                heavy_jobs_ran += 1
                except Exception as exc:
                    learning_maintenance = {"ok": False, "error": type(exc).__name__}
                finally:
                    if ls is not None:
                        try:
                            ls.close()
                        except Exception:
                            pass

        print(json.dumps({
            "ok": True,
            "executed": len(results),
            "results": results,
            "guardian": guardian_summary,
            "guardian_feeds": feed_update,
            "components": components,
            "autonomous_research": autonomous_research,
            "scheduled_briefing": scheduled_briefing,
            "proactive": proactive_tick,
            "learning_maintenance": learning_maintenance,
        }, ensure_ascii=False))
        return 0
    finally:
        try:
            guardian.close()
        except Exception:
            pass
        if agent is not None and hasattr(agent, "close"):
            try:
                agent.close()
            except Exception:
                pass


_LEGACY_SCHEDULER_PREFIX = "jarvis-scheduler"


def adopt_legacy_scheduler(runtime_dir: Path) -> dict[str, Any]:
    """Jarvis -> Yaver geçişi: eski `jarvis-scheduler` birimi varken bu profilde etkin otomasyon
    varsa `yaver-zamanlayici` birimini kur ve eski zamanlayıcıyı durdur (dosyaları geri dönüş için
    korunur). Yeni birim zaten varsa ona dokunulmaz. Model tarafından çağrılamaz; yalnız kur.sh."""
    svc = AutomationService(Path(runtime_dir), agent_service=None)
    unit_dir = svc._systemd_user_dir()
    discovery = False
    legacy_marker = unit_dir / "jarvis-component-discovery.enabled"
    new_marker = unit_dir / "yaver-component-discovery.enabled"
    if legacy_marker.is_file() and not new_marker.exists():
        rt = Path(runtime_dir).resolve()
        profile_root = rt.parent if rt.name == "actions" else rt
        from ..component_updates import write_file
        marker_text = str(profile_root) + "\n"
        write_file(new_marker, marker_text)
        try:
            from .guardian import record_yaver_managed_file
            record_yaver_managed_file(svc.runtime_dir, new_marker, marker_text)
        except Exception:
            pass
        discovery = True
    if not (unit_dir / f"{_LEGACY_SCHEDULER_PREFIX}.service").is_file():
        return {"adopted": False, "reason": "no_legacy_unit", "discovery_adopted": discovery}
    if (unit_dir / _SYSTEMD_TIMER_NAME).is_file() or (unit_dir / _SYSTEMD_SERVICE_NAME).is_file():
        return {"adopted": False, "reason": "already_installed", "discovery_adopted": discovery}
    active = [t for t in svc.store.list_tasks(limit=500) if t.get("status") == "active" and t.get("enabled")]
    if not active:
        return {"adopted": False, "reason": "no_active_tasks", "discovery_adopted": discovery}
    if shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "disable", "--now", f"{_LEGACY_SCHEDULER_PREFIX}.timer"],
                       capture_output=True, timeout=5.0, check=False)
    status = svc.set_systemd_timer_enabled(True)
    return {"adopted": True, "active_tasks": len(active), "status": status, "discovery_adopted": discovery}
