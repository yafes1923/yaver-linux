"""Smart Startup Briefing — separated detailed written summary & natural spoken Turkish greeting."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import statistics
import subprocess
from typing import Any, Callable
from zoneinfo import ZoneInfo

from ..db_recovery import connect_readonly
from .automation import AutomationStore
from .guardian import GuardianService, classify_vulnerability_status

ISTANBUL_TZ = ZoneInfo("Europe/Istanbul")

DEFAULT_BRIEFING_PREFS: dict[str, Any] = {
    "enabled": False,
    "user_name": "",
    "frequency": "once_daily",  # once_daily | morning_and_evening | every_start
    "scheduled_time": "08:30",  # HH:MM (Europe/Istanbul) for scheduled morning briefing
    "notify_desktop": True,     # Desktop notification via yaver-zamanlayici.timer when GUI is closed
    "weather": True,
    "news": True,
    "security": True,
    "system_health": True,
    "updates": True,
    "tasks": True,
    "reminders": True,          # Upcoming reminders
    "interrupted_tasks": True,  # Resumable interrupted work from task_checkpoints
    "spoken": False,
    "city": "",
    "weather_place": None,
}

_SECURITY_SENSITIVE_PKGS = (
    "linux", "openssl", "glibc", "systemd", "openssh", "curl", "sudo", "polkit",
    "mesa", "chromium", "firefox", "brave", "gnupg", "nss", "ca-certificates",
    "wayland", "kwin", "pipewire", "libxml2", "zlib", "xz", "gnutls", "python",
)

_MAJOR_NEWS_KEYWORDS = (
    "deprem", "olağanüstü", "merkez bankası", "faiz kararı", "kritik güvenlik",
    "siber saldırı", "uluslararası kriz", "ateşkes", "savaş", "büyük kesinti",
    "acil durum", "afet", "sel", "fırtına uyarısı", "resmî gazete",
    "zero-day", "sıfırıncı gün", "kritik açık",
)


_FRIENDLY_PKG_NAMES: dict[str, str] = {
    "openssl": "OpenSSL",
    "openssh": "OpenSSH",
    "glibc": "glibc",
    "curl": "cURL",
    "sudo": "sudo",
    "systemd": "systemd",
    "polkit": "Polkit",
    "firefox": "Firefox",
    "chromium": "Chromium",
    "brave": "Brave",
    "linux": "Linux çekirdeği",
    "linux-cachyos": "CachyOS Linux çekirdeği",
    "linux-cachyos-lts": "CachyOS LTS çekirdeği",
    "php-legacy": "PHP Legacy",
    "php": "PHP",
    "gnupg": "GnuPG",
    "kwin": "KWin",
    "pipewire": "PipeWire",
}


def _friendly_pkg_name(pkg: str) -> str:
    raw = str(pkg or "").strip()
    return _FRIENDLY_PKG_NAMES.get(raw.lower(), raw)


def _turkish_locative(place: str) -> str:
    """Natural Turkish locative suffix with vowel/consonant harmony (e.g. 'Erzurum Palandöken' -> 'Erzurum Palandöken'de')."""
    s = str(place or "").strip()
    if not s:
        return ""
    # Reorder 'District, City' -> 'City District' for natural Turkish speech (e.g. 'Palandöken, Erzurum' -> 'Erzurum Palandöken')
    parts = [p.strip() for p in s.split(",") if p.strip()]
    if len(parts) >= 2 and parts[0].casefold().replace("i̇", "i") != parts[1].casefold().replace("i̇", "i"):
        natural = f"{parts[1]} {parts[0]}"
    else:
        natural = parts[0]
    low = natural.casefold().replace("i̇", "i")
    last_char = low[-1]
    hard_cons = set("fstkçşhp")
    back_vowels = set("aıou")
    front_vowels = set("eiöü")
    last_vowel = "e"
    for ch in reversed(low):
        if ch in back_vowels or ch in front_vowels:
            last_vowel = ch
            break
    cons = "t" if last_char in hard_cons else "d"
    vowel = "a" if last_vowel in back_vowels else "e"
    return f"{natural}'{cons}{vowel}"


def _short_place_name(raw_name: str) -> str:
    parts = [p.strip() for p in str(raw_name or "").split(",") if p.strip()]
    if len(parts) >= 2:
        if parts[0].casefold().replace("i̇", "i") == parts[1].casefold().replace("i̇", "i"):
            return parts[0]
        return f"{parts[0]}, {parts[1]}"
    return parts[0] if parts else ""


def _parse_systemd_duration_seconds(raw: str) -> float | None:
    s = str(raw or "").strip()
    if not s:
        return None
    total = 0.0
    matched = False
    for val, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(min|ms|s)\b", s):
        matched = True
        num = float(val)
        if unit == "min":
            total += num * 60.0
        elif unit == "ms":
            total += num / 1000.0
        else:
            total += num
    return round(total, 2) if matched else None


def read_boot_metrics(*, timeout_s: float = 2.5) -> dict[str, Any]:
    """Read local boot duration and slowest services via `systemd-analyze` (read-only, bounded)."""
    out: dict[str, Any] = {
        "available": False,
        "boot_id": "",
        "total_s": None,
        "userspace_s": None,
        "kernel_s": None,
        "slow_services": [],
        "raw_time": "",
    }
    try:
        boot_id_p = Path("/proc/sys/kernel/random/boot_id")
        if boot_id_p.is_file():
            out["boot_id"] = boot_id_p.read_text(encoding="utf-8").strip()
    except OSError:
        pass

    if not shutil.which("systemd-analyze"):
        return out

    try:
        r = subprocess.run(["systemd-analyze", "time"], capture_output=True, text=True, timeout=timeout_s, check=False)
        if r.returncode == 0 and r.stdout:
            first_line = r.stdout.strip().splitlines()[0]
            out["raw_time"] = first_line
            eq_m = re.search(r"=\s*([0-9a-z.\s]+)$", first_line)
            if eq_m:
                out["total_s"] = _parse_systemd_duration_seconds(eq_m.group(1))
            usr_m = re.search(r"([0-9a-z.\s]+)\s*\(userspace\)", first_line)
            if usr_m:
                out["userspace_s"] = _parse_systemd_duration_seconds(usr_m.group(1))
            krn_m = re.search(r"([0-9a-z.\s]+)\s*\(kernel\)", first_line)
            if krn_m:
                out["kernel_s"] = _parse_systemd_duration_seconds(krn_m.group(1))
            out["available"] = out["total_s"] is not None
    except Exception:
        return out

    try:
        rb = subprocess.run(["systemd-analyze", "blame"], capture_output=True, text=True, timeout=timeout_s, check=False)
        if rb.returncode == 0 and rb.stdout:
            slow: list[dict[str, Any]] = []
            for ln in rb.stdout.splitlines()[:12]:
                ln = ln.strip()
                if not ln:
                    continue
                parts = ln.split()
                if len(parts) < 2:
                    continue
                unit = parts[-1]
                dur_s = _parse_systemd_duration_seconds(" ".join(parts[:-1]))
                if dur_s is not None and dur_s >= 2.0:
                    slow.append({"unit": unit, "seconds": dur_s})
            out["slow_services"] = slow[:5]
    except Exception:
        pass
    return out


def evaluate_boot_against_baseline(
    boot: dict[str, Any],
    history: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compare current boot duration against historical median baseline without double-counting same boot."""
    updated = [h for h in (history or []) if isinstance(h, dict) and isinstance(h.get("total_s"), (int, float))]
    total_s = boot.get("total_s")
    boot_id = str(boot.get("boot_id") or "")

    prior_samples = [
        float(h["total_s"])
        for h in updated
        if not boot_id or str(h.get("boot_id") or "") != boot_id
    ]
    baseline_s = round(statistics.median(prior_samples), 1) if prior_samples else None

    anomaly = False
    delta_s = None
    if isinstance(total_s, (int, float)):
        if baseline_s is not None and baseline_s > 0:
            delta_s = round(float(total_s) - baseline_s, 1)
            anomaly = float(total_s) > max(baseline_s * 1.45, baseline_s + 10.0)
        elif float(total_s) >= 45.0:
            anomaly = True

        if not any(boot_id and str(h.get("boot_id") or "") == boot_id for h in updated):
            updated.append({
                "boot_id": boot_id or f"boot-{len(updated)+1}",
                "total_s": round(float(total_s), 2),
                "recorded_at": datetime.now(timezone.utc).isoformat(),
            })
            updated = updated[-20:]

    return (
        {
            "available": bool(boot.get("available")),
            "total_s": total_s,
            "baseline_s": baseline_s,
            "delta_s": delta_s,
            "anomaly": anomaly,
            "slow_services": list(boot.get("slow_services") or [])[:4],
        },
        updated,
    )


def read_pending_updates(
    *,
    timeout_s: float = 3.0,
    runtime_dir: Path | None = None,
    raw_lines_override: list[str] | None = None,
) -> dict[str, Any]:
    """Read pending package updates without modifying the pacman database or installing anything.

    When `runtime_dir` is supplied, cross-references pending packages with
    `guardian.classify_pending_security_updates` so verified security fixes are cleanly separated
    from ordinary package updates.
    """
    out: dict[str, Any] = {
        "available": False,
        "total_count": 0,
        "security_packages": [],
        "confirmed_security_fixes": [],
        "security_sensitive_unverified": [],
        "regular_count": 0,
        "security_classified": False,
        "classification_summary_tr": "",
        "sample_packages": [],
        "source": "",
    }
    lines: list[Any] | None = None
    if raw_lines_override is not None:
        lines = [str(ln).strip() for ln in raw_lines_override if str(ln).strip()]
        out["available"] = True
        out["source"] = "override"
    else:
        cmd = None
        if shutil.which("checkupdates"):
            cmd = ["checkupdates"]
            out["source"] = "checkupdates"
        elif shutil.which("pacman"):
            cmd = ["pacman", "-Qu"]
            out["source"] = "pacman -Qu"
        else:
            from .guardian import _query_pending_updates
            lines = _query_pending_updates()  # apt; None: no answer
            out["available"], out["source"] = lines is not None, "apt" if lines is not None else ""

        if cmd is not None:
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, check=False)
                no_update_code = 2 if out["source"] == "checkupdates" else 1
                if r.returncode == 0 or (r.returncode == no_update_code and not r.stderr.strip()):
                    lines = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
                    out["available"] = True
            except Exception:
                return out

    if lines is None:
        return out

    out["total_count"] = len(lines)
    sec_pkgs: list[str] = []
    samples: list[str] = []
    for ln in lines:
        pkg = ln["name"] if isinstance(ln, dict) else ln.split()[0]
        if len(samples) < 6:
            samples.append(pkg)
        low = pkg.lower()
        if any(low == s or low.startswith(s + "-") for s in _SECURITY_SENSITIVE_PKGS):
            sec_pkgs.append(pkg)
    out["sample_packages"] = samples

    if runtime_dir is not None and lines:
        try:
            from . import guardian as guardian_mod
            classify_fn = getattr(guardian_mod, "classify_pending_security_updates", None)
            if callable(classify_fn):
                classified = classify_fn(Path(runtime_dir), lines)
                if isinstance(classified, dict) and classified.get("available"):
                    confirmed = [
                        it for it in (classified.get("confirmed_security_fixes") or [])
                        if isinstance(it, dict)
                    ]
                    sensitive = [
                        it for it in (classified.get("security_sensitive_unverified") or [])
                        if isinstance(it, dict)
                    ]
                    counts = classified.get("counts") or {}
                    out["confirmed_security_fixes"] = confirmed[:10]
                    out["security_sensitive_unverified"] = sensitive[:10]
                    out["regular_count"] = int(counts.get("regular_update") or 0)
                    out["security_classified"] = True
                    out["classification_summary_tr"] = str(classified.get("summary_tr") or "")
                    # Populate `security_packages` with verified security fixes only when classification succeeded
                    out["security_packages"] = [
                        str(it.get("name") or "") for it in confirmed if str(it.get("name") or "")
                    ][:8]
                    return out
        except Exception:
            pass

    out["security_packages"] = sec_pkgs[:8]
    out["regular_count"] = max(0, len(lines) - len(sec_pkgs))
    return out


def resolve_unambiguous_place(places, *, same_area_km: float = 10.0, query: str = ""):
    """The single place a lookup means: one result, unique exact query match, or same-area cluster. Never a guess."""
    import math
    valid = [p for p in (places or []) if isinstance(p, dict) and p.get("latitude") is not None and p.get("longitude") is not None]
    if not valid:
        return None
    if query:
        q_parts = [q.strip().casefold().replace("i̇", "i") for q in str(query).split(",") if q.strip()]
        if q_parts:
            exact = []
            for p in valid:
                p_parts = [x.strip().casefold().replace("i̇", "i") for x in str(p.get("name") or "").split(",") if x.strip()]
                if len(p_parts) >= len(q_parts) and p_parts[:len(q_parts)] == q_parts:
                    exact.append(p)
            if len(exact) == 1:
                return exact[0]
            if exact:
                valid = exact
    first = valid[0]

    def km(a, b):
        la1, lo1, la2, lo2 = map(math.radians, (float(a["latitude"]), float(a["longitude"]), float(b["latitude"]), float(b["longitude"])))
        h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
        return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(h)))

    return first if all(km(first, other) <= same_area_km for other in valid[1:]) else None


def collect_weather_brief(
    city: str = "",
    *,
    weather_place: dict[str, Any] | None = None,
    allow_network: bool = True,
) -> dict[str, Any]:
    """Collect concise local weather using configured location or verified place. NEVER silently default to Istanbul."""
    out: dict[str, Any] = {
        "available": False,
        "stale": False,
        "unconfigured": False,
        "location_verified": False,
        "location": "",
        "temp_c": None,
        "min_c": None,
        "max_c": None,
        "condition_tr": "",
        "warning_tr": "",
        "fetched_at": "",
        "age_hours": None,
    }
    place = None
    if isinstance(weather_place, dict) and weather_place.get("latitude") is not None and weather_place.get("longitude") is not None:
        place = {
            "name": _short_place_name(str(weather_place.get("name") or "")),
            "latitude": float(weather_place["latitude"]),
            "longitude": float(weather_place["longitude"]),
        }
    elif str(city or "").strip() and allow_network:
        try:
            from ..network import services as net_services
            places = net_services.locate(str(city).strip())
            geo = resolve_unambiguous_place(places, query=str(city).strip())
            if isinstance(geo, dict) and geo.get("latitude") is not None:
                place = {
                    "name": _short_place_name(str(geo.get("name") or city)),
                    "latitude": float(geo["latitude"]),
                    "longitude": float(geo["longitude"]),
                }
        except Exception:
            place = None

    if not place:
        out["unconfigured"] = not str(city or "").strip()
        return out
    out["location"] = str(place.get("name") or "")
    out["location_verified"] = True
    if not allow_network:
        return out

    try:
        from ..network import services as net_services
        fc = net_services.forecast(place, days=1)
        cur = fc.get("current") or {}
        daily = next(iter(fc.get("weather") or ()), {})
        t_cur = cur.get("temperature_2m")
        t_min = daily.get("tempMin")
        t_max = daily.get("tempMax")
        w_code = cur.get("weather_code")
        precip = daily.get("precipMm") or 0.0
        snow = daily.get("snowfallCm") or 0.0
        wind = daily.get("windMax") or 0.0

        cond_map = {
            0: "açık", 1: "az bulutlu", 2: "parçalı bulutlu", 3: "kapalı",
            45: "sisli", 48: "kırağılı sisli",
            51: "hafif çiseleyen", 53: "çiseleyen", 55: "yoğun çiseleyen",
            61: "hafif yağmurlu", 63: "yağmurlu", 65: "kuvvetli yağmurlu",
            71: "hafif karlı", 73: "karlı", 75: "yoğun karlı",
            80: "sağanak yağışlı", 81: "kuvvetli sağanaklı", 82: "şiddetli sağanaklı",
            95: "gök gürültülü fırtınalı", 96: "dolu ve fırtınalı", 99: "şiddetli fırtınalı",
        }
        cond_tr = cond_map.get(int(w_code), "değişken") if w_code is not None else ""
        warnings: list[str] = []
        if w_code is not None and int(w_code) >= 95:
            warnings.append("gök gürültülü fırtına riski")
        if float(precip) >= 15.0:
            warnings.append(f"kuvvetli yağış ({float(precip):.0f} mm)")
        if float(snow) >= 3.0:
            warnings.append(f"kar yağışı ({float(snow):.1f} cm)")
        if float(wind) >= 45.0:
            warnings.append(f"kuvvetli rüzgâr ({float(wind):.0f} km/sa)")
        if isinstance(t_min, (int, float)) and float(t_min) <= 0.0:
            warnings.append("don ve buzlanma riski")
        if isinstance(t_max, (int, float)) and float(t_max) >= 36.0:
            warnings.append("yüksek sıcaklık uyarısı")

        avail = t_cur is not None or t_max is not None
        out.update({
            "available": avail,
            "temp_c": round(float(t_cur), 1) if isinstance(t_cur, (int, float)) else None,
            "min_c": round(float(t_min), 1) if isinstance(t_min, (int, float)) else None,
            "max_c": round(float(t_max), 1) if isinstance(t_max, (int, float)) else None,
            "condition_tr": cond_tr,
            "warning_tr": ", ".join(warnings),
            "fetched_at": datetime.now(timezone.utc).isoformat() if avail else "",
            "age_hours": 0.0 if avail else None,
        })
    except Exception:
        pass
    return out


def collect_major_news_brief(runtime_dir: Path, *, max_items: int = 2) -> dict[str, Any]:
    """Read cached ready_agenda entries and surface ONLY genuinely major/breaking news (zero AI calls)."""
    out: dict[str, Any] = {
        "available": False,
        "stale": False,
        "age_hours": None,
        "quiet_day": True,
        "items": [],
    }
    cache_db = Path(runtime_dir) / "network_cache.sqlite3"
    if not cache_db.is_file():
        return out
    try:
        import sqlite3
        with sqlite3.connect(cache_db) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT value_json, updated_at FROM kv_cache WHERE key IN ('ready_agenda:digest:24h', 'ready_agenda:turkey:24h') ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            if not row:
                return out
            age_s = max(0.0, datetime.now(timezone.utc).timestamp() - float(row["updated_at"] or 0.0))
            age_h = round(age_s / 3600.0, 1)
            out["available"] = True
            out["age_hours"] = age_h
            out["stale"] = age_h > 18.0
            if out["stale"]:
                return out
            payload = json.loads(row["value_json"])
            entries = payload.get("entries") or payload.get("items") or []
            major: list[dict[str, Any]] = []
            for e in entries:
                if not isinstance(e, dict):
                    continue
                headline = str(e.get("headline") or e.get("title") or "").strip()
                if not headline:
                    continue
                score = float(e.get("score") or 0.0)
                sources_cnt = int(e.get("source_count") or len(e.get("sources") or []) or 1)
                low = headline.lower()
                is_major = (
                    score >= 8.5
                    or sources_cnt >= 3
                    or any(k in low for k in _MAJOR_NEWS_KEYWORDS)
                )
                if is_major:
                    major.append({
                        "headline": headline,
                        "summary": str(e.get("summary") or "").strip(),
                        "source": str(e.get("source") or "").strip(),
                        "url": str(e.get("url") or "").strip(),
                        "breaking": bool(score >= 9.0 or sources_cnt >= 3),
                    })
            out["items"] = major[:max_items]
            out["quiet_day"] = len(out["items"]) == 0
    except Exception:
        pass
    return out


def _resolve_runtime_roots(runtime_dir: Path) -> tuple[Path, Path]:
    rt = Path(runtime_dir)
    if rt.name == "actions":
        return rt.parent, rt
    if (rt / "actions").is_dir():
        return rt, rt / "actions"
    return rt, rt


def _task_is_reminder(task: dict[str, Any]) -> bool:
    steps = task.get("steps") or []
    if isinstance(steps, list) and steps:
        caps = {str(s.get("capability") or "") for s in steps if isinstance(s, dict)}
        if caps == {"reminder.notify"}:
            return True
    return bool(task.get("is_reminder"))


def collect_upcoming_tasks(runtime_dir: Path, *, now_dt: datetime) -> list[dict[str, Any]]:
    """Collect ONLY relevant future upcoming tasks/reminders within 24 hours (excludes expired/completed/cancelled)."""
    profile_root, actions_dir = _resolve_runtime_roots(Path(runtime_dir))
    db_path = None
    for cand in (actions_dir / "tasks.sqlite3", Path(runtime_dir) / "tasks.sqlite3", profile_root / "tasks.sqlite3"):
        if cand.is_file():
            db_path = cand
            break
    if db_path is None:
        return []
    try:
        store = AutomationStore(db_path)
        tasks = store.list_tasks(limit=100)
    except Exception:
        return []
    now_utc = now_dt.astimezone(timezone.utc)
    horizon = now_utc + timedelta(hours=24)
    upcoming: list[dict[str, Any]] = []
    for t in tasks:
        if not t.get("enabled"):
            continue
        st = str(t.get("last_status") or t.get("status") or "").strip().lower()
        sched_kind = str((t.get("schedule") or {}).get("kind") or t.get("schedule_type") or "")
        if st in ("completed", "done", "cancelled", "expired") and sched_kind in ("once", "one_time"):
            continue
        if str(t.get("status") or "").strip().lower() in ("completed", "done", "cancelled", "expired", "paused"):
            continue
        nxt = str(t.get("next_run_at") or "").strip()
        if not nxt:
            continue
        try:
            dt = datetime.fromisoformat(nxt.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if now_utc < dt <= horizon:
                local_dt = dt.astimezone(ISTANBUL_TZ)
                upcoming.append({
                    "id": t.get("id"),
                    "title": str(t.get("title") or "Zamanlanmış görev"),
                    "due_local": local_dt.strftime("%H:%M"),
                    "due_iso": local_dt.isoformat(),
                    "is_reminder": _task_is_reminder(t),
                })
        except Exception:
            continue
    upcoming.sort(key=lambda x: x.get("due_iso") or "")
    return upcoming[:6]


_CHECKPOINT_STATUS_LABELS_TR: dict[str, str] = {
    "paused": "duraklatıldı",
    "interrupted": "kesintiye uğradı",
    "partial": "kısmen tamamlandı",
    "failed": "hata nedeniyle durdu",
    "resumed": "devam bekliyor",
}


def _filter_meaningful_interrupted(
    checkpoints: list[dict[str, Any]],
    *,
    now_ts: float,
    limit: int = 4,
) -> list[dict[str, Any]]:
    """Keep ONLY meaningful resumable checkpoints updated within the last 7 days."""
    from .task_context import is_meaningful_interrupted_task

    cutoff = now_ts - 7 * 86400.0
    out: list[dict[str, Any]] = []
    for cp in checkpoints:
        if not isinstance(cp, dict):
            continue
        st = str(cp.get("status") or "interrupted").strip().lower()
        if st not in ("paused", "interrupted", "partial", "failed", "resumed"):
            continue
        upd = cp.get("updated_at")
        if isinstance(upd, (int, float)) and float(upd) < cutoff:
            continue
        goal = str(cp.get("goal") or "").strip()
        if not goal:
            continue
        if not is_meaningful_interrupted_task(
            goal,
            status=st,
            completed_steps=cp.get("completed_steps"),
            pending_steps=cp.get("pending_steps"),
            verified_artifacts=cp.get("verified_artifacts"),
            tool_records=cp.get("tool_records"),
        ):
            continue
        out.append({
            "checkpoint_id": str(cp.get("checkpoint_id") or ""),
            "conversation_id": str(cp.get("conversation_id") or ""),
            "goal": goal[:120],
            "status": st,
            "status_tr": _CHECKPOINT_STATUS_LABELS_TR.get(st, "devam ettirilebilir"),
            "interruption_reason": str(cp.get("interruption_reason") or "").strip(),
            "updated_at": upd,
        })
        if len(out) >= max(1, int(limit)):
            break
    return out


def collect_interrupted_tasks(
    runtime_dir: Path,
    *,
    limit: int = 4,
    now_dt: datetime | None = None,
) -> list[dict[str, Any]]:
    """Collect meaningful resumable interrupted work (last 7 days) from `task-context.db` strictly read-only."""
    profile_root, actions_dir = _resolve_runtime_roots(Path(runtime_dir))
    db_candidates = [
        Path(runtime_dir) / "task-context.db",
        profile_root / "agent" / "task-context.db",
        actions_dir / "task-context.db",
        profile_root / "task-context.db",
    ]
    fetch_lim = max(12, int(limit) * 3)
    checkpoints: list[dict[str, Any]] = []
    seen: set[str] = set()
    for db_path in db_candidates:
        if not db_path.is_file():
            continue
        try:
            with closing(connect_readonly(db_path.resolve(), timeout=2.0)) as conn:
                rows = conn.execute(
                    "SELECT payload_json FROM task_checkpoints "
                    "WHERE user_scope = ? AND status IN ('paused','interrupted','partial','failed','resumed') "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (f"uid-{os.getuid()}", fetch_lim),
                ).fetchall()
        except (OSError, sqlite3.Error):
            continue
        for (payload,) in rows:
            try:
                doc = json.loads(payload or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(doc, dict):
                continue
            cid = str(doc.get("checkpoint_id") or "")
            if cid and cid not in seen:
                seen.add(cid)
                checkpoints.append(doc)

    now_ts = (now_dt.astimezone(timezone.utc) if now_dt else datetime.now(timezone.utc)).timestamp()
    return _filter_meaningful_interrupted(checkpoints, now_ts=now_ts, limit=limit)


def collect_system_vitals() -> dict[str, Any]:
    """Read compact local system vitals (CPU/NVMe temp, RAM free, `/` disk %) with zero subprocesses."""
    vitals: dict[str, Any] = {
        "cpu_c": None,
        "gpu_c": None,
        "nvme_c": None,
        "ram_available_gib": None,
        "ram_total_gib": None,
        "ram_used_pct": None,
        "disk_root_pct": None,
        "disk_root_free_gib": None,
    }
    try:
        mem_total_kb = None
        mem_avail_kb = None
        for line in Path("/proc/meminfo").read_text(encoding="ascii", errors="ignore").splitlines()[:16]:
            if line.startswith("MemTotal:"):
                mem_total_kb = int(line.split()[1])
            elif line.startswith("MemAvailable:"):
                mem_avail_kb = int(line.split()[1])
        if mem_total_kb and mem_avail_kb is not None and mem_total_kb > 0:
            vitals["ram_total_gib"] = round(mem_total_kb / (1024 * 1024), 1)
            vitals["ram_available_gib"] = round(mem_avail_kb / (1024 * 1024), 1)
            vitals["ram_used_pct"] = round((1.0 - (mem_avail_kb / mem_total_kb)) * 100.0, 1)
    except (OSError, ValueError):
        pass

    try:
        from ..telemetry import system_root
        du = shutil.disk_usage(system_root())
        if du.total > 0:
            vitals["disk_root_pct"] = round((du.used / du.total) * 100.0, 1)
            vitals["disk_root_free_gib"] = round(du.free / (1024 ** 3), 1)
    except OSError:
        pass

    try:
        hwmon = Path("/sys/class/hwmon")
        if hwmon.is_dir():
            for dev in hwmon.iterdir():
                try:
                    nm = (dev / "name").read_text(encoding="utf-8", errors="ignore").strip().lower()
                except OSError:
                    nm = ""
                for inp in dev.glob("temp*_input"):
                    try:
                        val = int(inp.read_text(encoding="ascii", errors="ignore").strip()) / 1000.0
                    except (OSError, ValueError):
                        continue
                    if not (0.0 < val < 140.0):
                        continue
                    if "nvme" in nm:
                        vitals["nvme_c"] = max(vitals["nvme_c"] or 0.0, round(val, 1))
                    elif any(k in nm for k in ("amdgpu", "nvidia", "radeon", "nouveau")):
                        vitals["gpu_c"] = max(vitals["gpu_c"] or 0.0, round(val, 1))
                    elif any(k in nm for k in ("k10temp", "coretemp", "zenpower")):
                        vitals["cpu_c"] = max(vitals["cpu_c"] or 0.0, round(val, 1))
    except OSError:
        pass
    return vitals


def parse_briefing_time(raw: str | None, *, default: tuple[int, int] = (8, 30)) -> tuple[int, int]:
    """Parse `HH:MM` morning briefing time safely."""
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(raw or "").strip())
    if not m:
        return default
    h, mn = int(m.group(1)), int(m.group(2))
    if 0 <= h <= 23 and 0 <= mn <= 59:
        return h, mn
    return default


def is_briefing_due_now(
    prefs: dict[str, Any] | None,
    state: dict[str, Any] | None,
    *,
    now_dt: datetime | None = None,
) -> tuple[bool, str]:
    """Check whether the scheduled morning briefing should fire now (once per day, never if disabled)."""
    cfg = dict(DEFAULT_BRIEFING_PREFS)
    if isinstance(prefs, dict):
        cfg.update(prefs)
    if not bool(cfg.get("enabled", False)):
        return False, "disabled"

    now_local = (now_dt or datetime.now(ISTANBUL_TZ)).astimezone(ISTANBUL_TZ)
    today_str = now_local.strftime("%Y-%m-%d")
    st = state if isinstance(state, dict) else {}

    if st.get("scheduled_last_date") == today_str or st.get("last_date") == today_str:
        return False, "already_delivered_today"

    sched_h, sched_m = parse_briefing_time(str(cfg.get("scheduled_time") or "08:30"))
    sched_dt = now_local.replace(hour=sched_h, minute=sched_m, second=0, microsecond=0)
    if now_local < sched_dt:
        return False, "before_scheduled_time"

    return True, "due"


def _load_briefing_prefs_from_profile(runtime_dir: Path) -> dict[str, Any]:
    """Read briefing preferences strictly read-only from `preferences.json` (defaults remain OFF)."""
    cfg = dict(DEFAULT_BRIEFING_PREFS)
    profile_root, _ = _resolve_runtime_roots(Path(runtime_dir))
    pref_file = profile_root / "preferences.json"
    if not pref_file.is_file():
        return cfg
    try:
        vals = json.loads(pref_file.read_text(encoding="utf-8"))
        if not isinstance(vals, dict):
            return cfg
    except (OSError, ValueError):
        return cfg

    use_location = bool(vals.get("locationUseAllowed", True))
    cfg.update({
        "enabled": bool(vals.get("startupBriefingEnabled", False)),
        "user_name": str(vals.get("addressName") or ""),
        "frequency": str(vals.get("startupBriefingFrequency") or "once_daily"),
        "scheduled_time": str(vals.get("startupBriefingScheduledTime") or DEFAULT_BRIEFING_PREFS["scheduled_time"]),
        "notify_desktop": bool(vals.get("startupBriefingNotifyDesktop", True)),
        "weather": use_location and bool(vals.get("startupBriefingWeather", True)),
        "news": bool(vals.get("startupBriefingNews", True)),
        "security": bool(vals.get("startupBriefingSecurity", True)),
        "system_health": bool(vals.get("startupBriefingSystemHealth", True)),
        "updates": bool(vals.get("startupBriefingUpdates", True)),
        "tasks": bool(vals.get("startupBriefingTasks", True)),
        "reminders": bool(vals.get("startupBriefingReminders", True)),
        "interrupted_tasks": bool(vals.get("startupBriefingInterruptedTasks", True)),
        "spoken": bool(vals.get("startupBriefingSpoken", False)),
        "city": str(vals.get("savedLocation") or "") if use_location else "",
        "weather_place": dict(vals["weatherPlace"]) if use_location and isinstance(vals.get("weatherPlace"), dict) else None,
    })
    return cfg


def _write_json_0600(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp, flags, 0o600)
    try:
        os.write(fd, raw)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _day_period(now_local: datetime) -> str:
    h = now_local.hour
    if 5 <= h < 12:
        return "morning"
    if 12 <= h < 17:
        return "afternoon"
    if 17 <= h < 22:
        return "evening"
    return "night"


def _frequency_bucket(frequency: str, now_local: datetime) -> str:
    if frequency == "morning_and_evening":
        return "morning" if 5 <= now_local.hour < 17 else "evening"
    return "daily"


def _spoken_temp_tr(temp_c: float | None) -> str:
    if not isinstance(temp_c, (int, float)):
        return ""
    val = int(round(temp_c))
    if val < 0:
        return f"eksi {abs(val)} derece"
    return f"{val} derece"


_UNSURE_SENTENCES = (
    "Güvenlik duyurularına erişilemediği için sistemin tamamen güvende olduğunu doğrulayamıyorum.",
    "Bazı sistem ve donanım kontrolleri de eksik kaldığı için tam sağlık doğrulanmadı.",
    "İzlenen temel sistem metrikleri normal, ancak bazı kontroller eksik olduğu için tam kapsam doğrulanmadı.",
    "Bazı veri kaynaklarına şu an ulaşılamadığı için özet kısmi kaldı.",
)


def _natural_spoken_opening(
    *,
    period: str,
    user_name: str,
    has_critical: bool,
    has_boot_anomaly: bool,
    has_hw_issue: bool,
    has_major_news: bool,
    has_unavailable: bool,
    weather_warning: str,
    variant_idx: int,
) -> str:
    nm = f" {user_name.strip()}" if user_name.strip() else ""
    sal = {
        "morning": f"Günaydın{nm}",
        "afternoon": f"İyi günler{nm}",
        "evening": f"İyi akşamlar{nm}",
        "night": f"İyi geceler{nm}",
    }[period]
    if has_critical:
        return f"{sal}, hemen bilmen gereken kritik bir güvenlik uyarısı var."
    if has_hw_issue:
        return f"{sal}, sistemde ilgilenmen gereken bir sorun görünüyor."
    if has_boot_anomaly:
        return f"{sal}, bu açılış normalden uzun sürdü."
    if has_unavailable:
        return f"{sal}, bazı veri kaynaklarına şu an erişilemedi."
    if has_major_news:
        return f"{sal}, gündemde öne çıkan önemli bir gelişme var."
    if weather_warning:
        return f"{sal}, dışarı çıkmadan önce hava uyarısına dikkat et."
    return f"{sal}."


def _filter_relevant_tasks(raw_tasks: list[dict[str, Any]], now_local: datetime) -> list[dict[str, Any]]:
    """Filter injected or stored tasks to strictly exclude expired or completed items."""
    out: list[dict[str, Any]] = []
    now_hhmm = now_local.strftime("%H:%M")
    for t in (raw_tasks or []):
        if not isinstance(t, dict):
            continue
        st = str(t.get("status") or "").strip().lower()
        if st in ("completed", "done", "cancelled", "expired") or t.get("expired"):
            continue
        due_iso = str(t.get("due_iso") or "").strip()
        if due_iso:
            try:
                dt = datetime.fromisoformat(due_iso.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=ISTANBUL_TZ)
                if dt <= now_local:
                    continue
            except Exception:
                pass
        else:
            due_local = str(t.get("due_local") or "").strip()
            if re.fullmatch(r"\d{2}:\d{2}", due_local) and due_local <= now_hhmm:
                continue
        out.append(t)
    return out[:3]


class StartupBriefingService:
    """Orchestrates Smart Startup Briefing with separated detailed written text and natural spoken Turkish."""

    def __init__(self, runtime_dir: Path, guardian: GuardianService | None = None) -> None:
        self.runtime_dir = Path(runtime_dir)
        self.guardian = guardian or GuardianService(self.runtime_dir)

    def _load_state(self) -> dict[str, Any]:
        st = self.guardian.get_state("startup_briefing_state", {})
        return st if isinstance(st, dict) else {}

    def _save_state(self, state: dict[str, Any]) -> None:
        self.guardian.set_state("startup_briefing_state", state)

    def run_briefing(
        self,
        prefs: dict[str, Any] | None = None,
        *,
        now_dt: datetime | None = None,
        force: bool = False,
        allow_network: bool = True,
        overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Generate (or suppress if already delivered per frequency) the Smart Startup Briefing."""
        cfg = dict(DEFAULT_BRIEFING_PREFS)
        if isinstance(prefs, dict):
            cfg.update(prefs)
        ov = overrides if isinstance(overrides, dict) else {}

        now_local = (now_dt or datetime.now(ISTANBUL_TZ)).astimezone(ISTANBUL_TZ)
        today_str = now_local.strftime("%Y-%m-%d")
        period = _day_period(now_local)
        freq = str(cfg.get("frequency") or "once_daily")
        bucket = _frequency_bucket(freq, now_local)
        state = dict(ov["state"]) if isinstance(ov.get("state"), dict) else self._load_state()
        variant_idx = int(state.get("variant_idx") or 0)

        # 1. Collect data only for enabled sections (0 unnecessary AI calls)
        weather_data: dict[str, Any] | None = None
        if cfg.get("weather", True):
            weather_data = (
                dict(ov["weather"])
                if "weather" in ov
                else collect_weather_brief(
                    str(cfg.get("city") or ""),
                    weather_place=cfg.get("weather_place"),
                    allow_network=allow_network,
                )
            )
            # Enforce freshness (>6h is stale) and verified location rules
            if isinstance(weather_data, dict) and not weather_data.get("unconfigured"):
                raw_age = weather_data.get("age_hours")
                if isinstance(raw_age, (int, float)) and float(raw_age) > 6.0:
                    weather_data["stale"] = True
                fetched_raw = str(weather_data.get("fetched_at") or weather_data.get("updated_at") or "").strip()
                if fetched_raw:
                    try:
                        f_dt = datetime.fromisoformat(fetched_raw.replace("Z", "+00:00"))
                        if f_dt.tzinfo is None:
                            f_dt = f_dt.replace(tzinfo=timezone.utc)
                        age_h = (now_local.astimezone(timezone.utc) - f_dt.astimezone(timezone.utc)).total_seconds() / 3600.0
                        if age_h >= 0.0:
                            weather_data["age_hours"] = round(age_h, 1)
                            if age_h > 6.0:
                                weather_data["stale"] = True
                    except ValueError:
                        pass
                if weather_data.get("location_verified") is False or (
                    weather_data.get("available") and not str(weather_data.get("location") or "").strip()
                ):
                    weather_data["location_verified"] = False

        news_data: dict[str, Any] | None = None
        if cfg.get("news", True):
            news_data = dict(ov["news"]) if "news" in ov else collect_major_news_brief(self.runtime_dir)

        scan_data: dict[str, Any] | None = None
        if cfg.get("system_health", True) or cfg.get("security", True):
            if "guardian_scan" in ov:
                scan_data = dict(ov["guardian_scan"])
            else:
                scan_data = self.guardian.run_scan(
                    manual=False,
                    include_vulnerabilities=bool(cfg.get("security", True)),
                    allow_network=allow_network,
                )

        vuln_raw = ov.get("vulnerabilities")
        if vuln_raw is None and isinstance(scan_data, dict):
            vuln_raw = scan_data.get("vulnerabilities")
        vuln_status = classify_vulnerability_status(vuln_raw) if cfg.get("security", True) else None

        boot_eval: dict[str, Any] | None = None
        if cfg.get("system_health", True):
            raw_boot = dict(ov["boot"]) if "boot" in ov else read_boot_metrics()
            boot_hist = (
                list(ov["boot_history"])
                if "boot_history" in ov
                else list(self.guardian.get_state("boot_baselines", []) or [])
            )
            boot_eval, updated_hist = evaluate_boot_against_baseline(raw_boot, boot_hist)
            if "boot_history" not in ov and updated_hist != boot_hist:
                self.guardian.set_state("boot_baselines", updated_hist)

        updates_data: dict[str, Any] | None = None
        if cfg.get("updates", True):
            updates_data = (
                dict(ov["updates"])
                if "updates" in ov
                else read_pending_updates(runtime_dir=self.runtime_dir)
            )

        tasks_list: list[dict[str, Any]] = []
        reminders_list: list[dict[str, Any]] = []
        if cfg.get("tasks", True) or cfg.get("reminders", True):
            raw_tasks = (
                list(ov["tasks"])
                if "tasks" in ov
                else collect_upcoming_tasks(self.runtime_dir, now_dt=now_local)
            )
            filtered_tasks = _filter_relevant_tasks(raw_tasks, now_local)
            if cfg.get("tasks", True):
                tasks_list = filtered_tasks
            if cfg.get("reminders", True):
                if "reminders" in ov:
                    reminders_list = _filter_relevant_tasks(list(ov["reminders"] or []), now_local)
                else:
                    reminders_list = [t for t in filtered_tasks if t.get("is_reminder")]

        interrupted_list: list[dict[str, Any]] = []
        if cfg.get("interrupted_tasks", True):
            if "interrupted_tasks" in ov:
                interrupted_list = _filter_meaningful_interrupted(
                    list(ov["interrupted_tasks"] or []),
                    now_ts=now_local.astimezone(timezone.utc).timestamp(),
                    limit=4,
                )
            else:
                interrupted_list = collect_interrupted_tasks(self.runtime_dir, now_dt=now_local)

        system_vitals: dict[str, Any] | None = None
        if cfg.get("system_health", True):
            system_vitals = (
                dict(ov["system_vitals"])
                if isinstance(ov.get("system_vitals"), dict)
                else collect_system_vitals()
            )
        vitals_missing = bool(
            cfg.get("system_health", True)
            and isinstance(system_vitals, dict)
            and system_vitals.get("cpu_c") is None
            and system_vitals.get("ram_used_pct") is None
            and system_vitals.get("disk_root_pct") is None
        )

        # 2. Analyze findings, coverage completeness, and critical alert fingerprints
        critical_alerts: list[str] = []
        alert_fingerprints: list[str] = []
        incomplete_notes: list[str] = []

        if vuln_status is not None:
            if vuln_status["applicability"] == "affected" and vuln_status["affected_critical"]:
                for item in vuln_status["affected_critical"]:
                    fp = f"vuln:{item.get('avg') or item.get('package')}:{item.get('package')}:{item.get('installed')}"
                    alert_fingerprints.append(fp)
                    critical_alerts.append(fp)
            elif vuln_status["applicability"] == "unknown":
                incomplete_notes.extend(vuln_status["unknown_reasons"])
            elif not vuln_status["coverage_complete"]:
                incomplete_notes.extend(vuln_status["unknown_reasons"])

        hw_findings: list[dict[str, Any]] = []
        coverage_pct = 100
        if isinstance(scan_data, dict):
            coverage_pct = int(scan_data.get("coverage_pct") if scan_data.get("coverage_pct") is not None else 100)
            for f in (scan_data.get("findings") or []):
                if not isinstance(f, dict):
                    continue
                if str(f.get("rule_id") or "") == "arch_pkg_vulnerabilities":
                    continue
                hw_findings.append(f)
                sev = str(f.get("severity") or "").lower()
                if sev == "critical" or f.get("immediate_action_needed"):
                    fp = f"hw:{f.get('rule_id')}:{f.get('title_tr')}"
                    alert_fingerprints.append(fp)
                    critical_alerts.append(fp)
            for u in (scan_data.get("unavailable_checks") or []):
                if isinstance(u, dict) and u.get("area"):
                    incomplete_notes.append(f"{u['area']} ({u.get('status') or 'erişilemez'})")

        if weather_data is not None and not weather_data.get("unconfigured") and (
            not weather_data.get("available")
            or weather_data.get("stale")
            or weather_data.get("location_verified") is False
        ):
            incomplete_notes.append("hava durumu verisi bayat veya konum doğrulanamadı")
        if vitals_missing:
            incomplete_notes.append("sistem ölçümü henüz yapılmadı")
        if news_data is not None and (not news_data.get("available") or news_data.get("stale")):
            incomplete_notes.append("haber akışı güncel değil veya erişilemedi")
        if updates_data is not None and not updates_data.get("available"):
            incomplete_notes.append("bekleyen paket güncellemeleri kontrol edilemedi")

        prev_alert_fps = set(state.get("last_alert_fingerprints") or [])
        new_critical_fps = [fp for fp in critical_alerts if fp not in prev_alert_fps]

        # 3. Check frequency suppression for repeated startups on the same day
        already_delivered_bucket = (
            state.get("last_date") == today_str
            and (
                freq == "once_daily"
                or (freq == "morning_and_evening" and state.get("last_bucket") == bucket)
            )
        )
        if not force and freq != "every_start" and already_delivered_bucket and not new_critical_fps:
            return {
                "delivered": False,
                "suppressed": True,
                "reason_tr": "Bu dönem için başlangıç özeti daha önce sunuldu ve yeni kritik uyarı yok.",
                "text_tr": "",
                "spoken_tr": "",
                "notification_title": "",
                "notification_body": "",
                "has_critical": False,
                "period": period,
                "date": today_str,
                "coverage_complete": len(incomplete_notes) == 0 and coverage_pct >= 100,
            }

        # 4. Build SEPARATED Detailed Written Summary (`text_tr`) AND Natural Spoken Greeting (`spoken_tr`)
        has_critical = bool(critical_alerts)
        has_boot_anomaly = bool(boot_eval and boot_eval.get("anomaly"))
        has_major_news = bool(news_data and news_data.get("items"))
        has_weather_warning = bool(weather_data and weather_data.get("warning_tr"))
        has_issues = bool(
            has_critical
            or hw_findings
            or has_boot_anomaly
            or (vuln_status and vuln_status["applicability"] == "affected")
        )
        user_name = str(cfg.get("user_name") or "").strip()

        has_unavailable = bool(
            (vuln_status is not None and vuln_status["applicability"] == "unknown")
            or (coverage_pct < 100 and len(incomplete_notes) >= 2)
        )
        if not force and freq != "every_start" and already_delivered_bucket and new_critical_fps:
            nm = f" {user_name}" if user_name else ""
            opening = f"Tekrar merhaba{nm}, önceki özetten bu yana yeni kritik bir uyarı oluştu."
        else:
            opening = _natural_spoken_opening(
                period=period,
                user_name=user_name,
                has_critical=has_critical,
                has_boot_anomaly=has_boot_anomaly,
                has_hw_issue=bool(hw_findings),
                has_major_news=has_major_news,
                has_unavailable=has_unavailable,
                weather_warning=str((weather_data or {}).get("warning_tr") or ""),
                variant_idx=variant_idx,
            )

        written_lines: list[str] = [opening]
        spoken_parts: list[str] = [opening]
        update_sentence = ""
        weather_sentence = ""
        card_items: list[dict[str, str]] = []
        technical_details: dict[str, Any] = {
            "security": [],
            "updates": [],
            "boot": {},
            "incomplete_notes": [],
        }

        # --- Security (highest priority; keep long package/version/CVE lists in `technical_details`) ---
        if vuln_status is not None:
            app = vuln_status["applicability"]
            if app == "affected":
                crit_items = vuln_status["affected_critical"]
                high_items = vuln_status["affected_high"]
                all_aff = crit_items or high_items or vuln_status["affected_all"]
                for m in all_aff:
                    technical_details["security"].append({
                        "package": str(m.get("package") or ""),
                        "installed": str(m.get("installed") or ""),
                        "fixed": str(m.get("fixed") or ""),
                        "severity": str(m.get("severity") or ""),
                        "avg": str(m.get("avg") or ""),
                        "issues": list(m.get("issues") or []),
                    })
                top = all_aff[:2]
                short_pkgs = ", ".join(str(m.get("package") or "") for m in top if m.get("package"))
                extra_cnt = max(0, len(all_aff) - len(top))
                extra_txt = f" ve {extra_cnt} paket daha" if extra_cnt > 0 else ""
                sev_lbl = "kritik güvenlik açığı" if crit_items else "yüksek öncelikli güvenlik açığı"
                written_lines.append(
                    f"Güvenlik: Sistemini doğrudan etkileyen {sev_lbl} var ({short_pkgs}{extra_txt}). "
                    "Öneri: Arch/CachyOS uyumu için kısmi güncelleme yerine onaylı tam sistem güncellemesi yap (otomatik kurulum yapılmaz)."
                )
                pkg_names = " ve ".join(_friendly_pkg_name(m["package"]) for m in top)
                card_items.append({
                    "label": "Güvenlik",
                    "value": f"{pkg_names} için {sev_lbl} — onaylı tam sistem güncellemesi önerilir",
                    "tone": "critical" if crit_items else "warning",
                })
                spoken_parts.append(
                    f"Kurulu {pkg_names} yazılımını doğrudan etkileyen {sev_lbl} var. "
                    "Müsait olduğunda onaylı tam sistem güncellemesi yapmanı öneririm; otomatik değişiklik yapmadım."
                )
            elif app == "unaffected":
                unaff = vuln_status["unaffected_critical"]
                if unaff:
                    for u_item in unaff:
                        technical_details["security"].append({
                            "status": "unaffected",
                            "packages": list(u_item.get("packages") or []),
                            "avg": str(u_item.get("avg") or ""),
                            "issues": list(u_item.get("issues") or []),
                            "reason_tr": str(u_item.get("reason_tr") or ""),
                        })
                    u0 = unaff[0]
                    first_cve = (u0.get("issues") or [None])[0]
                    cve_txt = str(first_cve or u0.get("avg") or "kritik duyuru")
                    u_pkgs = [_friendly_pkg_name(p) for p in (u0.get("packages") or [])[:2] if p]
                    sw_lbl = " ve ".join(u_pkgs) if u_pkgs else "ilgili yazılım"
                    written_lines.append(
                        f"Güvenlik: Gündemdeki {sw_lbl} kritik duyurusu ({cve_txt}) sistemini etkilemiyor ({u0.get('reason_tr')})."
                    )
                    card_items.append({
                        "label": "Güvenlik",
                        "value": f"{sw_lbl} kritik duyurusu sistemini etkilemiyor",
                        "tone": "ok",
                    })
                    spoken_parts.append(
                        f"Gündemdeki {sw_lbl} kritik güvenlik duyurusu senin sistemini etkilemiyor."
                    )
                elif vuln_status["coverage_complete"]:
                    written_lines.append("Güvenlik: İzlenen Arch paketlerinde bilinen açık görünmüyor.")
                    card_items.append({"label": "Güvenlik", "value": "İzlenen alanlarda bilinen tehdit yok", "tone": "ok"})
                else:
                    written_lines.append(
                        "Güvenlik: İzlenen Arch paketlerinde açık yok (kısmi kapsam: CachyOS özel paketleri hariç)."
                    )
                    card_items.append({"label": "Güvenlik", "value": "İzlenen Arch paketleri temiz (kısmi kapsam)", "tone": "partial"})
            else:
                reason = vuln_status["unknown_reasons"][0] if vuln_status["unknown_reasons"] else "Güvenlik durumu doğrulanamadı."
                written_lines.append(f"Güvenlik (durum belirsiz): {reason} Bu nedenle sistemin tamamen güvenli olduğu iddia edilemez.")
                card_items.append({"label": "Güvenlik", "value": "Duyurulara erişilemedi — doğrulanamadı", "tone": "warning"})
                spoken_parts.append("Güvenlik duyurularına erişilemediği için sistemin tamamen güvende olduğunu doğrulayamıyorum.")

        # --- Hardware / Service Problems, Boot Delay & Short Normal-Day Status (coverage-aware) ---
        if cfg.get("system_health", True):
            if boot_eval and boot_eval.get("available"):
                technical_details["boot"] = {
                    "total_s": boot_eval.get("total_s"),
                    "baseline_s": boot_eval.get("baseline_s"),
                    "slow_services": list(boot_eval.get("slow_services") or []),
                }
            if hw_findings:
                top_hw = hw_findings[:2]
                hw_txt = "; ".join(f"{f.get('title_tr')} ({f.get('measurements_tr')})" for f in top_hw)
                written_lines.append(f"Sistem ve Donanım: Dikkat gerektiren bulgu var — {hw_txt}.")
                card_items.append({"label": "Sistem Sağlığı", "value": f"{top_hw[0].get('title_tr')}", "tone": "warning"})
                spoken_parts.append(
                    f"{top_hw[0].get('title_tr')}; fırsat bulduğunda kontrol etmeni öneririm."
                )
            elif has_boot_anomaly and boot_eval:
                slow_txt = ""
                spoken_slow = ""
                if boot_eval.get("slow_services"):
                    s0 = boot_eval["slow_services"][0]
                    slow_txt = f" Uzun süren adımlardan biri: {s0['unit']} ({s0['seconds']:.1f} sn)."
                    spoken_slow = f" {s0['unit'].replace('.service', '')} servisi uzun süren adımlar arasında görünüyor."
                base_txt = (
                    f" (normal ortalama {boot_eval['baseline_s']:.1f} sn)"
                    if boot_eval.get("baseline_s") is not None
                    else ""
                )
                written_lines.append(
                    f"Açılış Süresi: Sistem bu kez {boot_eval['total_s']:.1f} saniyede açıldı{base_txt}; normalden belirgin biçimde yavaş.{slow_txt}"
                )
                card_items.append({
                    "label": "Açılış Süresi",
                    "value": f"{boot_eval['total_s']:.1f} sn (normalden yavaş)",
                    "tone": "warning",
                })
                tot_r = int(round(float(boot_eval["total_s"])))
                if boot_eval.get("baseline_s") is not None:
                    base_r = int(round(float(boot_eval["baseline_s"])))
                    spoken_parts.append(
                        f"Sistem yaklaşık {tot_r} saniyede açıldı; normal ortalaman olan {base_r} saniyeden epey uzun.{spoken_slow}"
                    )
                else:
                    spoken_parts.append(f"Sistem yaklaşık {tot_r} saniyede açıldı; normalden uzun sürdü.{spoken_slow}")
            elif vitals_missing:
                written_lines.append("Sistem Sağlığı: Sistem ölçümü henüz yapılmadı.")
                card_items.append({"label": "Sistem Sağlığı", "value": "Sistem ölçümü henüz yapılmadı", "tone": "partial"})
                if not has_critical:
                    spoken_parts.append("Sistem ölçümü henüz yapılmadı.")
            else:
                boot_short = (
                    f" · Açılış {boot_eval['total_s']:.1f} sn"
                    if (boot_eval and boot_eval.get("available") and isinstance(boot_eval.get("total_s"), (int, float)))
                    else ""
                )
                boot_note = (
                    f" Açılış süresi {boot_eval['total_s']:.1f} sn ile normal aralıkta."
                    if (boot_eval and boot_eval.get("available") and isinstance(boot_eval.get("total_s"), (int, float)))
                    else ""
                )
                if coverage_pct >= 100 and not incomplete_notes:
                    written_lines.append(f"Sistem Sağlığı: İzlenen donanım ve servislerde sorun görünmüyor.{boot_note}")
                    card_items.append({"label": "Sistem Sağlığı", "value": f"Normal{boot_short}", "tone": "ok"})
                    if not has_critical:
                        spoken_parts.append("İzlenen sistem kontrolleri normal.")
                else:
                    # "Partial, 100 %" contradicts itself: the share is shown only when some hardware check is missing.
                    scope_txt = f"kısmi kapsam %{coverage_pct}" if coverage_pct < 100 else "bazı kaynaklar eksik"
                    written_lines.append(
                        f"Sistem Sağlığı ({scope_txt}): Ölçülen donanım normal; "
                        f"eksik kontroller nedeniyle tam sistem sağlığı doğrulanamadı.{boot_note}"
                    )
                    card_items.append({
                        "label": "Sistem Sağlığı",
                        "value": f"Ölçülenler normal ({scope_txt}){boot_short}",
                        "tone": "partial",
                    })
                    if not has_critical:
                        if vuln_status and vuln_status["applicability"] == "unknown":
                            spoken_parts.append("Bazı sistem ve donanım kontrolleri de eksik kaldığı için tam sağlık doğrulanmadı.")
                        else:
                            spoken_parts.append("İzlenen temel sistem metrikleri normal, ancak bazı kontroller eksik olduğu için tam kapsam doğrulanmadı.")

            if hw_findings and has_boot_anomaly and boot_eval:
                written_lines.append(
                    f"Açılış Süresi: Ayrıca açılış {boot_eval['total_s']:.1f} sn sürdü (taban: {boot_eval.get('baseline_s')} sn)."
                )
                spoken_parts.append(f"Ayrıca açılış da yaklaşık {int(round(float(boot_eval['total_s'])))} saniye sürdü.")

            # Compact local vitals summary when explicitly injected or notable values exist
            if isinstance(system_vitals, dict):
                vital_parts: list[str] = []
                if isinstance(system_vitals.get("cpu_c"), (int, float)):
                    vital_parts.append(f"CPU {float(system_vitals['cpu_c']):.0f}°C")
                if isinstance(system_vitals.get("ram_used_pct"), (int, float)):
                    vital_parts.append(f"RAM %{float(system_vitals['ram_used_pct']):.0f}")
                elif isinstance(system_vitals.get("ram_available_gib"), (int, float)):
                    vital_parts.append(f"boş RAM {float(system_vitals['ram_available_gib']):.1f} GiB")
                if isinstance(system_vitals.get("disk_root_pct"), (int, float)):
                    vital_parts.append(f"Disk %{float(system_vitals['disk_root_pct']):.0f}")
                is_notable_vital = bool(
                    "system_vitals" in ov
                    or (isinstance(system_vitals.get("cpu_c"), (int, float)) and float(system_vitals["cpu_c"]) >= 80.0)
                    or (isinstance(system_vitals.get("disk_root_pct"), (int, float)) and float(system_vitals["disk_root_pct"]) >= 85.0)
                    or (isinstance(system_vitals.get("ram_used_pct"), (int, float)) and float(system_vitals["ram_used_pct"]) >= 85.0)
                )
                if vital_parts and is_notable_vital:
                    written_lines.append(f"Sistem Özeti: {' · '.join(vital_parts)}.")

        # --- Pending Updates (verified security fixes separated; full package/CVE lists in `technical_details`) ---
        if updates_data is not None:
            if updates_data.get("available"):
                tot = int(updates_data.get("total_count") or 0)
                confirmed_fixes = [
                    it for it in (updates_data.get("confirmed_security_fixes") or [])
                    if isinstance(it, dict) and it.get("name")
                ]
                sec_p = list(updates_data.get("security_packages") or [])
                if confirmed_fixes:
                    for it in confirmed_fixes:
                        technical_details["updates"].append({
                            "name": str(it.get("name") or ""),
                            "severity": str(it.get("severity") or ""),
                            "issues": list(it.get("issues") or []),
                            "is_standby_kernel": bool(it.get("is_standby_kernel")),
                        })
                    fix_names = [str(it["name"]) for it in confirmed_fixes[:2]]
                    extra_fix = f" ve {len(confirmed_fixes) - 2} paket daha" if len(confirmed_fixes) > 2 else ""
                    written_lines.append(
                        f"Güncellemeler: {tot} paket bekliyor; doğrulanmış güvenlik güncellemesi: {', '.join(fix_names)}{extra_fix}. "
                        "Öneri: Güvenli tam sistem güncellemesi (onayın olmadan kurulmaz)."
                    )
                    card_items.append({
                        "label": "Güncellemeler",
                        "value": f"{len(confirmed_fixes)} doğrulanmış güvenlik düzeltmesi ({', '.join(fix_names)}{extra_fix})",
                        "tone": "warning",
                    })
                    if not has_critical:
                        update_sentence = f"Doğrulanmış güvenlik düzeltmeleri dâhil {tot} güncelleme bekliyor."
                elif sec_p and not updates_data.get("security_classified"):
                    for p_name in sec_p:
                        technical_details["updates"].append({"name": str(p_name), "verified": False})
                    extra_sec = f" ve {len(sec_p) - 2} paket daha" if len(sec_p) > 2 else ""
                    written_lines.append(
                        f"Güncellemeler: {tot} paket güncellemesi bekliyor; güvenlik açısından önemli paketler: {', '.join(sec_p[:2])}{extra_sec}. "
                        "Öneri: Güvenli tam sistem güncellemesi (onayın olmadan kurulmaz)."
                    )
                    card_items.append({
                        "label": "Güncellemeler",
                        "value": f"{tot} paket bekliyor (güvenlik: {', '.join(sec_p[:2])}{extra_sec})",
                        "tone": "warning",
                    })
                    if not has_critical:
                        update_sentence = f"Güvenlik açısından önemli paketler dâhil {tot} güncelleme bekliyor."
                elif tot > 0:
                    written_lines.append(
                        f"Güncellemeler: {tot} bekleyen paket güncellemesi var; doğrulanmış güvenlik düzeltmesi görünmüyor."
                    )
                    card_items.append({"label": "Güncellemeler", "value": f"{tot} olağan paket bekliyor", "tone": "muted"})
                    if not has_critical:
                        update_sentence = f"{tot} paket güncellemesi bekliyor."
                else:
                    card_items.append({"label": "Güncellemeler", "value": "Güncel", "tone": "ok"})
            else:
                written_lines.append("Güncellemeler: Bekleyen paket listesi şu an alınamadı.")

        # --- Weather (ONLY configured, verified, and fresh <=6h location — NEVER silently Istanbul!) ---
        if weather_data is not None:
            if weather_data.get("unconfigured"):
                written_lines.append("Hava Durumu: Kayıtlı konum ayarlanmadığı için atlandı (Ayarlar → Kişisel tercihler bölümünden ekleyebilirsin).")
            elif weather_data.get("location_verified") is False:
                written_lines.append("Hava Durumu: Konum doğrulanamadığı için güncel tahmin sunulmadı.")
            elif weather_data.get("stale"):
                age_note = (
                    f" ({float(weather_data['age_hours']):.1f} saat önce)"
                    if isinstance(weather_data.get("age_hours"), (int, float))
                    else ""
                )
                written_lines.append(f"Hava Durumu: Veri bayat{age_note} olduğu için güncel tahmin olarak sunulmadı.")
            elif weather_data.get("available"):
                loc = weather_data.get("location") or "Bölgende"
                t_c = weather_data.get("temp_c")
                cond = weather_data.get("condition_tr") or ""
                temp_s = f"{t_c:.0f}°C" if isinstance(t_c, (int, float)) else ""
                range_s = (
                    f" (en düşük {weather_data['min_c']:.0f}°C, en yüksek {weather_data['max_c']:.0f}°C)"
                    if isinstance(weather_data.get("min_c"), (int, float)) and isinstance(weather_data.get("max_c"), (int, float))
                    else ""
                )
                warn = f" Uyarı: {weather_data['warning_tr']}." if weather_data.get("warning_tr") else ""
                written_lines.append(f"Hava Durumu: {loc} {temp_s} {cond}{range_s}.{warn}".replace("  ", " "))
                card_items.append({
                    "label": "Hava Durumu",
                    "value": f"{loc} · {temp_s} {cond}".strip() + (f" ({weather_data['warning_tr']})" if weather_data.get("warning_tr") else ""),
                    "tone": "warning" if weather_data.get("warning_tr") else "accent",
                })
                sp_temp = _spoken_temp_tr(t_c)
                loc_in = _turkish_locative(loc) if loc and loc != "Bölgende" else "Bölgende"
                reading = " ve ".join(filter(None, (sp_temp, cond)))
                if reading:
                    weather_sentence = f"{loc_in} hava {reading}."
                elif weather_data.get("max_c") is not None:
                    weather_sentence = f"{loc_in} bugün en yüksek sıcaklık {_spoken_temp_tr(weather_data['max_c'])}."
                if weather_data.get("warning_tr"):
                    weather_sentence += f" {weather_data['warning_tr'].split(', ', 1)[0].capitalize()} var."
            else:
                written_lines.append("Hava Durumu: Güncel tahmin verisi alınamadı veya doğrulanamadı.")

        position = len(spoken_parts) if has_critical else 1
        spoken_parts[position:position] = [part for part in (weather_sentence, update_sentence) if part.strip()]

        # --- Major News (mention ONLY when genuinely significant; silent on quiet days in spoken!) ---
        if news_data is not None:
            if not news_data.get("available") or news_data.get("stale"):
                written_lines.append("Gündem: Haber verisi güncel değil veya erişilemedi.")
            elif news_data.get("items"):
                n_items = news_data["items"][:2]
                joined = " | ".join(
                    f"{it['headline']}" + (f" ({it['source']})" if it.get("source") else "")
                    for it in n_items
                )
                written_lines.append(f"Öne Çıkan Gündem: {joined}.")
                card_items.append({"label": "Gündem", "value": n_items[0]["headline"], "tone": "accent"})
                spoken_parts.append(f"Gündemde öne çıkan haber: {n_items[0]['headline']}.")
            else:
                written_lines.append("Gündem: Şu an acil veya olağanüstü bir son dakika başlığı görünmüyor.")

        # --- Relevant Upcoming Reminders & Tasks (ONLY future, non-expired, non-completed) ---
        shown_reminder_ids: set[str] = set()
        if cfg.get("reminders", True) and reminders_list:
            r_str = ", ".join(f"{r['due_local']} {r['title']}" for r in reminders_list[:3])
            written_lines.append(f"Yaklaşan Hatırlatmalar: {r_str}.")
            card_items.append({"label": "Hatırlatmalar", "value": r_str, "tone": "accent"})
            shown_reminder_ids = {str(r.get("id") or r.get("title") or "") for r in reminders_list}
            if not has_critical and not tasks_list:
                r0 = reminders_list[0]
                spoken_parts.append(f"Ayrıca saat {r0['due_local']}'de {r0['title'].lower()} hatırlatman var.")

        non_dup_tasks = [
            t for t in tasks_list
            if str(t.get("id") or t.get("title") or "") not in shown_reminder_ids
        ]
        if cfg.get("tasks", True) and non_dup_tasks:
            t_str = ", ".join(f"{t['due_local']} {t['title']}" for t in non_dup_tasks[:3])
            written_lines.append(f"Yaklaşan Görevler: {t_str}.")
            card_items.append({"label": "Görevler", "value": t_str, "tone": "accent"})
            if not has_critical:
                t0 = non_dup_tasks[0]
                spoken_parts.append(f"Ayrıca saat {t0['due_local']}'de {t0['title'].lower()} görevin var.")

        # --- Resumable Interrupted Work (`task_checkpoints`) ---
        if cfg.get("interrupted_tasks", True) and interrupted_list:
            cp_str = "; ".join(
                f"{c['goal']}" + (f" ({c['status_tr']})" if c.get("status_tr") else "")
                for c in interrupted_list[:3]
            )
            written_lines.append(f"Yarım Kalan Çalışmalar: {cp_str}.")
            card_items.append({
                "label": "Yarım Kalan",
                "value": f"{len(interrupted_list)} çalışma devam bekliyor: {interrupted_list[0]['goal'][:64]}",
                "tone": "accent",
            })
            if not has_critical:
                spoken_parts.append(
                    f"Kaldığın yerden devam ettirebileceğin {len(interrupted_list)} yarım kalan çalışma bulunuyor."
                )

        # --- Single, Deduplicated, Non-Contradictory Scope Note ---
        dedup_notes = list(dict.fromkeys(str(n).strip() for n in incomplete_notes if str(n).strip()))[:3]
        technical_details["incomplete_notes"] = list(dedup_notes)
        scope_note_tr = ""
        if dedup_notes:
            scope_note_tr = f"Kısmi kapsam notu: {'; '.join(dedup_notes)}."
            written_lines.append(scope_note_tr)
            if len(spoken_parts) == 1:
                spoken_parts.append("Bazı veri kaynaklarına şu an ulaşılamadığı için özet kısmi kaldı.")

        # Missing sources are one sentence for the listener; the written report keeps each of them.
        unsure = [p for p in spoken_parts if p in _UNSURE_SENTENCES]
        if unsure:
            spoken_parts = [p for p in spoken_parts if p not in _UNSURE_SENTENCES]
            spoken_parts[0] = spoken_parts[0].replace(", bazı veri kaynaklarına şu an erişilemedi.", ".")
            spoken_parts.append("Güvenlik duyurularına şu an ulaşamadım, o tarafı henüz doğrulayamadım."
                                if _UNSURE_SENTENCES[0] in unsure else "Birkaç kontrolü tamamlayamadım; ölçebildiklerim normal.")
        if len(spoken_parts) > 1 and spoken_parts[0].count(" ") < 3 and spoken_parts[1].startswith("Ayrıca "):
            rest = spoken_parts[1].removeprefix("Ayrıca ")  # nothing was said before it
            spoken_parts[1] = rest[:1].upper() + rest[1:]
        text_tr = "\n".join(written_lines).strip()
        spoken_tr = " ".join(p.strip() for p in spoken_parts if p.strip())

        coverage_complete = len(dedup_notes) == 0 and coverage_pct >= 100
        card_tone = "critical" if has_critical else ("warning" if has_issues else ("partial" if not coverage_complete else "ok"))
        card_badge = (
            "Öncelikli uyarı" if has_critical else
            ("Dikkat gerekiyor" if has_issues else ("Kısmi kapsam" if not coverage_complete else "Her şey yolunda"))
        )
        card_payload = {
            "title_tr": opening,
            "subtitle_tr": now_local.strftime("%d.%m.%Y · %H:%M"),
            "status_tone": card_tone,
            "status_badge_tr": card_badge,
            "items": card_items[:6],
            "scope_note_tr": scope_note_tr,
        }

        if not force and "state" not in ov:
            new_state = {
                "last_date": today_str,
                "last_period": period,
                "last_bucket": bucket,
                "variant_idx": (variant_idx + 1) % 12,
                "last_alert_fingerprints": sorted(set(alert_fingerprints))[:50],
                "last_briefing_hash": hashlib.sha256(text_tr.encode("utf-8")).hexdigest()[:16],
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            if state.get("scheduled_last_date"):
                new_state["scheduled_last_date"] = state["scheduled_last_date"]
            self._save_state(new_state)

        notif_title = (
            "Yaver Başlangıç Özeti (Öncelikli Uyarı)"
            if has_critical
            else "Yaver Başlangıç Özeti"
        )
        notif_body = spoken_tr[:220] if spoken_tr else (written_lines[1] if len(written_lines) > 1 else written_lines[0])

        return {
            "delivered": True,
            "suppressed": False,
            "reason_tr": "",
            "text_tr": text_tr,
            "chat_tr": spoken_tr,
            "spoken_tr": spoken_tr,
            "spoken_details_tr": " ".join(p.strip() for p in spoken_parts[1:] if p.strip()),
            "notification_title": notif_title,
            "notification_body": notif_body[:240],
            "has_critical": has_critical,
            "period": period,
            "date": today_str,
            "coverage_complete": coverage_complete,
            "card": card_payload,
            "technical_details": technical_details,
            "sections": {
                "weather": weather_data,
                "news": news_data,
                "security": vuln_status,
                "boot": boot_eval,
                "system_vitals": system_vitals,
                "updates": updates_data,
                "tasks": tasks_list,
                "reminders": reminders_list,
                "interrupted_tasks": interrupted_list,
                "hw_findings_count": len(hw_findings),
                "incomplete_notes": incomplete_notes,
            },
        }


def run_scheduled_briefing_tick(
    runtime_dir: Path,
    prefs: dict[str, Any] | None = None,
    *,
    now_dt: datetime | None = None,
    allow_network: bool = True,
    send_notification: bool = True,
    notifier: Callable[[str, str, str], Any] | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Headless entry point for `yaver-zamanlayici.timer` when Yaver GUI is closed.

    Invariants:
    - If `enabled` is False, does NOTHING (zero side effects, never enables briefing automatically).
    - Runs at most ONCE per calendar day (Europe/Istanbul) after `scheduled_time` (`HH:MM`).
    - Persists latest delivered briefing to `last_scheduled_briefing.json` (`0o600`) and optionally
      dispatches a single desktop notification when `notify_desktop` is enabled.
    """
    rt = Path(runtime_dir)
    cfg = _load_briefing_prefs_from_profile(rt)
    if isinstance(prefs, dict):
        cfg.update(prefs)

    if not bool(cfg.get("enabled", False)):
        return {
            "triggered": False,
            "delivered": False,
            "notified": False,
            "reason": "disabled",
            "reason_tr": "Sabah brifingi kapalı; kullanıcı izni olmadan çalıştırılmaz.",
        }

    now_local = (now_dt or datetime.now(ISTANBUL_TZ)).astimezone(ISTANBUL_TZ)
    today_str = now_local.strftime("%Y-%m-%d")
    svc = StartupBriefingService(rt)
    state = svc._load_state()
    due, reason = is_briefing_due_now(cfg, state, now_dt=now_local)
    if not due:
        return {
            "triggered": False,
            "delivered": False,
            "notified": False,
            "reason": reason,
            "reason_tr": (
                "Seçili sabah brifingi saati henüz gelmedi."
                if reason == "before_scheduled_time"
                else "Bugünün sabah brifingi daha önce sunuldu."
            ),
        }

    result = svc.run_briefing(
        cfg,
        now_dt=now_local,
        force=False,
        allow_network=allow_network,
        overrides=overrides,
    )
    if not result.get("delivered"):
        return {
            "triggered": False,
            "delivered": False,
            "notified": False,
            "reason": "suppressed",
            "reason_tr": str(result.get("reason_tr") or "Brifing bastırıldı."),
            "briefing": result,
        }

    # Mark scheduled_last_date so repeated timer ticks on the same day never re-fire
    updated_state = svc._load_state()
    updated_state["scheduled_last_date"] = today_str
    updated_state["last_date"] = today_str
    svc._save_state(updated_state)

    try:
        _write_json_0600(
            rt / "last_scheduled_briefing.json",
            {
                "date": today_str,
                "scheduled_time": str(cfg.get("scheduled_time") or "08:30"),
                "delivered_at": now_local.isoformat(),
                "notification_title": result.get("notification_title") or "Yaver Sabah Brifingi",
                "notification_body": result.get("notification_body") or "",
                "text_tr": result.get("text_tr") or "",
                "spoken_tr": result.get("spoken_tr") or "",
                "card": result.get("card") or {},
            },
        )
    except OSError:
        pass

    notified = False
    if send_notification and bool(cfg.get("notify_desktop", True)):
        title = str(result.get("notification_title") or "Yaver Sabah Brifingi")
        body = str(result.get("notification_body") or result.get("spoken_tr") or "")[:240]
        urgency = "critical" if result.get("has_critical") else "normal"
        if callable(notifier):
            try:
                notifier(title, body, urgency)
                notified = True
            except Exception:
                notified = False
        else:
            try:
                from ..desktop_notifications import send_desktop_notification
                send_desktop_notification(
                    title,
                    body,
                    urgency=urgency,
                    category="yaver.briefing",
                    route_page="chat",
                )
                notified = True
            except Exception:
                notified = False

    return {
        "triggered": True,
        "delivered": True,
        "notified": notified,
        "reason": "delivered",
        "reason_tr": "Kişisel sabah brifingi oluşturuldu.",
        "date": today_str,
        "briefing": result,
    }
