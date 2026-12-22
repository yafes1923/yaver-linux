"""Unified, evidence-based SSD/NVMe SMART health evaluation and Turkish terminology.

Single source of truth for:
- HealthSecurityPage / Guardian UI cards
- Guardian findings, desktop notifications, and spoken alerts
- Chat storage-health and privileged smartctl reports
- Voice summaries

Terminology rules:
- NEVER display "Kalan ömür" or compute misleading `100 - percentage_used` percentages.
- Always display NVMe `percentage_used` as "Tahmini aşınma".
- Always classify SSD health into exactly four canonical Turkish states:
    1. Sağlıklı          (`healthy`    / UI card `ok`)
    2. Dikkat Gerekiyor  (`attention`  / UI card `attention`)
    3. Kritik            (`critical`   / UI card `critical`)
    4. Doğrulanamadı     (`unverified` / UI card `partial`)
- Never report missing or stale SMART readings as fresh or "Sağlıklı".
"""
from __future__ import annotations

from datetime import datetime
import time
from typing import Any
from zoneinfo import ZoneInfo

TURKEY_TZ = ZoneInfo("Europe/Istanbul")

STATUS_HEALTHY = "healthy"
STATUS_ATTENTION = "attention"
STATUS_CRITICAL = "critical"
STATUS_UNVERIFIED = "unverified"

STATUS_LABELS_TR: dict[str, str] = {
    STATUS_HEALTHY: "Sağlıklı",
    STATUS_ATTENTION: "Dikkat Gerekiyor",
    STATUS_CRITICAL: "Kritik",
    STATUS_UNVERIFIED: "Doğrulanamadı",
}

STATUS_CARD_MAP: dict[str, str] = {
    STATUS_HEALTHY: "ok",
    STATUS_ATTENTION: "attention",
    STATUS_CRITICAL: "critical",
    STATUS_UNVERIFIED: "partial",
}

WEAR_LABEL_TR = "Tahmini aşınma"

# Measurements older than 36 hours are considered stale and cannot verify current health as "Sağlıklı".
SMART_STALE_AFTER_S = 36 * 3600

# NVMe/SSD thresholds aligned with hardware specifications and Guardian defaults.
WEAR_WARN_PCT = 80
WEAR_CRIT_PCT = 95
DEFAULT_TEMP_WARN_C = 65.0
DEFAULT_TEMP_CRIT_C = 75.0


def _to_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return int(val)
    try:
        return int(str(val).strip())
    except (ValueError, TypeError):
        return None


def _to_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    try:
        return float(str(val).strip())
    except (ValueError, TypeError):
        return None


def _parse_measured_epoch(device: dict[str, Any], fallback_epoch: float | None = None) -> float | None:
    for key in ("smart_updated_epoch", "measured_at_epoch"):
        v = _to_float(device.get(key))
        if v is not None and v > 0:
            return v
    raw_iso = str(device.get("collected_at") or "").strip()
    if raw_iso:
        try:
            dt = datetime.fromisoformat(raw_iso.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=TURKEY_TZ)
            return dt.timestamp()
        except ValueError:
            pass
    if fallback_epoch is not None and fallback_epoch > 0:
        return float(fallback_epoch)
    return None


def _format_epoch_tr(epoch: float | None) -> str:
    if epoch is None or epoch <= 0:
        return ""
    try:
        dt = datetime.fromtimestamp(epoch, TURKEY_TZ)
        return dt.strftime("%d.%m.%Y %H:%M")
    except (OSError, OverflowError, ValueError):
        return ""


def _format_age_tr(age_s: float | None) -> str:
    if age_s is None or age_s < 0:
        return ""
    if age_s < 90:
        return "az önce"
    mins = int(round(age_s / 60.0))
    if mins < 60:
        return f"{mins} dk önce"
    hours = age_s / 3600.0
    if hours < 48:
        return f"{hours:.1f} saat önce"
    days = hours / 24.0
    return f"{days:.1f} gün önce"


def _has_nonzero_critical_warning(device: dict[str, Any]) -> tuple[bool, str]:
    if device.get("critical_warning_clean") is False:
        raw = str(device.get("critical_warning") or "aktif").strip()
        return True, raw or "aktif"
    cw = device.get("critical_warning")
    if isinstance(cw, int):
        return (cw != 0), (str(cw) if cw != 0 else "")
    if isinstance(cw, str):
        s = cw.strip()
        if s and s.casefold() not in ("0", "[]", "none", "yok"):
            return True, s
    return False, ""


def evaluate_ssd_device(
    device: dict[str, Any] | None,
    *,
    now_epoch: float | None = None,
    fallback_measured_epoch: float | None = None,
    nvme_temp_c: float | None = None,
    temp_warn_c: float = DEFAULT_TEMP_WARN_C,
    temp_crit_c: float = DEFAULT_TEMP_CRIT_C,
    stale_after_s: float = SMART_STALE_AFTER_S,
) -> dict[str, Any]:
    """Evaluate a single SSD/NVMe/ATA device using all available SMART indicators."""
    now_ts = float(now_epoch if now_epoch is not None else time.time())
    if not isinstance(device, dict) or not device:
        return _build_result(
            status=STATUS_UNVERIFIED,
            wear_pct=None,
            critical_reasons=[],
            attention_reasons=[],
            unverified_reasons=["SMART verisi alınamadı."],
            fresh=False,
            stale=False,
            age_s=None,
            measured_epoch=None,
            metrics={},
        )

    if device.get("kind") in ("emmc", "sd"):
        return _evaluate_emmc(device, now_ts=now_ts, stale_after_s=stale_after_s)
    noun = "Sabit disk" if device.get("kind") == "hdd" else "SSD"

    # Extract all available SMART indicators uniformly across UDisks2 & smartctl formats
    wear_pct = _to_int(
        device["percentage_used"]
        if "percentage_used" in device and device.get("percentage_used") is not None
        else device.get("wear_percentage_used")
    )
    avail_spare = _to_int(
        device["available_spare"]
        if "available_spare" in device and device.get("available_spare") is not None
        else device.get("available_spare_pct")
    )
    spare_thresh = _to_int(
        device["available_spare_threshold"]
        if "available_spare_threshold" in device and device.get("available_spare_threshold") is not None
        else device.get("available_spare_threshold_pct")
    )
    media_errors = _to_int(device.get("media_errors"))
    err_log_entries = _to_int(device.get("num_err_log_entries"))
    unsafe_shutdowns = _to_int(device.get("unsafe_shutdowns"))
    power_cycles = _to_int(device.get("power_cycles"))
    power_on_hours = _to_int(device.get("power_on_hours"))
    warn_temp_time = _to_int(device.get("warning_temp_time"))
    crit_temp_time = _to_int(device.get("critical_temp_time"))
    reallocated = _to_int(device.get("reallocated_sectors"))
    pending = _to_int(device.get("pending_sectors"))
    bad_sectors = _to_int(device.get("bad_sectors"))
    written_tb = _to_float(device.get("total_data_written_tb"))
    if written_tb is None:
        duw = _to_int(device.get("data_units_written"))
        if duw is not None and duw >= 0:
            # NVMe spec: 1 data unit = 1000 * 512 bytes = 512,000 bytes
            written_tb = round((duw * 512_000) / (1000 ** 4), 2)

    temp_c = _to_float(device.get("temperature_c"))
    if temp_c is None:
        temp_c = _to_float(device.get("temperature"))
    if temp_c is None and nvme_temp_c is not None:
        temp_c = _to_float(nvme_temp_c)

    passed = device.get("passed")
    smart_failing = bool(device.get("smart_failing") is True or device.get("failing") is True)
    selftest = str(device.get("selftest_status") or "").strip()
    cw_active, cw_desc = _has_nonzero_critical_warning(device)

    measured_epoch = _parse_measured_epoch(device, fallback_epoch=fallback_measured_epoch)
    age_s = (now_ts - measured_epoch) if measured_epoch is not None else None
    stale = bool(age_s is not None and (age_s > stale_after_s or age_s < -300.0))
    fresh = bool(measured_epoch is not None and not stale)

    iface = str(device.get("interface") or device.get("protocol") or device.get("device") or "").upper()
    is_ata = ("ATA" in iface or "SATA" in iface) and "NVME" not in iface

    # Determine whether core SMART indicators were actually read
    smart_flag = device.get("smart_available")
    if is_ata:
        has_core_smart = (smart_flag is not False) and (
            device.get("smart_failing") is not None
            or passed is not None
            or reallocated is not None
            or pending is not None
            or bad_sectors is not None
        )
    else:
        has_core_smart = (smart_flag is not False) and (
            wear_pct is not None and media_errors is not None
        )

    critical_reasons: list[str] = []
    attention_reasons: list[str] = []
    unverified_reasons: list[str] = []

    # --- 1. Critical SMART conditions (NEVER masked by staleness or partial coverage) ---
    if passed is False or smart_failing:
        critical_reasons.append("SMART genel sağlık denetimi başarısız (FAILED)")
    if cw_active:
        critical_reasons.append(f"NVMe kritik uyarı bayrağı aktif ({cw_desc})")
    if media_errors is not None and media_errors > 0:
        critical_reasons.append(f"Medya ve veri bütünlüğü hatası saptandı ({media_errors})")
    if avail_spare is not None:
        eff_thresh = spare_thresh if spare_thresh is not None else 10
        if avail_spare <= eff_thresh:
            critical_reasons.append(f"Yedek blok alanı kritik eşikte veya altında (%{avail_spare}, eşik %{eff_thresh})")
        elif avail_spare <= eff_thresh + 10:
            attention_reasons.append(f"Yedek blok alanı eşiğe yaklaşıyor (%{avail_spare}, eşik %{eff_thresh})")
    if wear_pct is not None:
        if wear_pct >= WEAR_CRIT_PCT:
            critical_reasons.append(f"{WEAR_LABEL_TR} kritik düzeyde (%{wear_pct})")
        elif wear_pct >= WEAR_WARN_PCT:
            attention_reasons.append(f"{WEAR_LABEL_TR} yüksek düzeyde (%{wear_pct})")
    if selftest and selftest.casefold() in ("failed", "fail", "error", "aborted_failed"):
        critical_reasons.append(f"SMART kendi kendine test (self-test) başarısız ({selftest})")
    if temp_c is not None:
        if temp_c >= temp_crit_c:
            critical_reasons.append(f"{noun} sıcaklığı kritik düzeyde ({temp_c:.1f} °C)")
        elif temp_c >= temp_warn_c:
            attention_reasons.append(f"{noun} sıcaklığı yüksek ({temp_c:.1f} °C)")
    if crit_temp_time is not None and crit_temp_time > 0:
        critical_reasons.append(f"Kritik sıcaklık süresi kaydedilmiş ({crit_temp_time} dk)")
    if bad_sectors is not None and bad_sectors > 0:
        critical_reasons.append(f"Bozuk sektör saptandı ({bad_sectors})")

    # --- 2. Warning / Attention SMART conditions ---
    if warn_temp_time is not None and warn_temp_time > 0:
        attention_reasons.append(f"Uyarı sıcaklığı eşiği aşılmış ({warn_temp_time} dk)")
    if reallocated is not None and reallocated > 0:
        attention_reasons.append(f"Yeniden eşlenmiş sektör var ({reallocated})")
    if pending is not None and pending > 0:
        attention_reasons.append(f"Bekleyen kararsız sektör var ({pending})")
    if err_log_entries is not None and err_log_entries >= 10:
        attention_reasons.append(f"SMART hata günlüğünde artmış kayıt var ({err_log_entries})")

    # --- 3. Missing or Stale SMART data checks (NEVER report missing/stale as "Sağlıklı") ---
    if not has_core_smart:
        unverified_reasons.append("Tam SMART göstergeleri (tahmini aşınma ve medya hata sayacı) okunamadı")
    if measured_epoch is None:
        unverified_reasons.append("SMART ölçüm zamanı doğrulanamadı")
    elif stale:
        unverified_reasons.append(f"SMART ölçümü güncel değil ({_format_age_tr(age_s)})")

    if critical_reasons:
        status = STATUS_CRITICAL
    elif not has_core_smart or not fresh:
        # Missing or stale measurements must NEVER be reported as fresh/healthy.
        # If there are concrete attention findings on top of stale data, preserve attention only when data was read;
        # otherwise stale/incomplete health is explicitly "Doğrulanamadı".
        status = STATUS_ATTENTION if (attention_reasons and fresh) else STATUS_UNVERIFIED
    elif attention_reasons:
        status = STATUS_ATTENTION
    else:
        status = STATUS_HEALTHY

    metrics = {
        "kind": str(device.get("kind") or ""),
        "model": str(device.get("model") or device.get("model_name") or "").strip(),
        "device": str(device.get("device") or device.get("interface") or "").strip(),
        "passed": passed,
        "percentage_used": wear_pct,
        "available_spare": avail_spare,
        "available_spare_threshold": spare_thresh,
        "media_errors": media_errors,
        "num_err_log_entries": err_log_entries,
        "unsafe_shutdowns": unsafe_shutdowns,
        "power_cycles": power_cycles,
        "power_on_hours": power_on_hours,
        "temperature_c": temp_c,
        "warning_temp_time": warn_temp_time,
        "critical_temp_time": crit_temp_time,
        "reallocated_sectors": reallocated,
        "pending_sectors": pending,
        "bad_sectors": bad_sectors,
        "total_data_written_tb": written_tb,
        "critical_warning_active": cw_active,
        "critical_warning": cw_desc,
        "selftest_status": selftest,
        "source": str(device.get("source") or "").strip(),
    }
    return _build_result(
        status=status,
        wear_pct=wear_pct,
        critical_reasons=critical_reasons,
        attention_reasons=attention_reasons,
        unverified_reasons=unverified_reasons,
        fresh=fresh,
        stale=stale,
        age_s=age_s,
        measured_epoch=measured_epoch,
        metrics=metrics,
    )


def _evaluate_emmc(device: dict[str, Any], *, now_ts: float, stale_after_s: float) -> dict[str, Any]:
    """eMMC reports its wear in steps of ten percent and whether its spare blocks run out; nothing else, and no SMART."""
    step, eol = _to_int(device.get("wear_step")), _to_int(device.get("pre_eol"))
    measured = _parse_measured_epoch(device)
    age_s = (now_ts - measured) if measured is not None else None
    stale = bool(age_s is not None and (age_s > stale_after_s or age_s < -300.0))
    wear = "" if not step else "%100 üzeri (öngörülen ömür doldu)" if step >= 11 else f"%{(step - 1) * 10}–{step * 10}"
    critical, attention, unverified = [], [], []
    if step and step >= 11:
        critical.append("eMMC öngörülen ömrünü doldurmuş")
    elif step and step >= 9:
        attention.append(f"{WEAR_LABEL_TR} yüksek düzeyde ({wear})")
    if eol == 3:
        critical.append("Yedek blokların %90'ı kullanılmış")
    elif eol == 2:
        attention.append("Yedek blokların %80'i kullanılmış")
    if not step and eol is None:
        unverified.append(str(device.get("uncertainty") or "eMMC aşınma kaydı okunamadı"))
    elif stale:
        unverified.append(f"Ölçüm güncel değil ({_format_age_tr(age_s)})")
    status = (STATUS_CRITICAL if critical else STATUS_UNVERIFIED if unverified else STATUS_ATTENTION if attention else STATUS_HEALTHY)
    return _build_result(
        status=status, wear_pct=None, critical_reasons=critical, attention_reasons=attention, unverified_reasons=unverified,
        fresh=measured is not None and not stale and not unverified, stale=stale, age_s=age_s, measured_epoch=measured,
        metrics={"kind": device.get("kind"), "model": str(device.get("model") or ""), "device": str(device.get("device") or ""),
                 "wear_range_tr": wear, "source": str(device.get("source") or ""), "health_gap": str(device.get("health_gap") or ""),
                 "spare_tr": {1: "Normal", 2: "%80'i kullanılmış", 3: "%90'ı kullanılmış"}.get(eol, "")},
    )


def _build_result(
    *,
    status: str,
    wear_pct: int | None,
    critical_reasons: list[str],
    attention_reasons: list[str],
    unverified_reasons: list[str],
    fresh: bool,
    stale: bool,
    age_s: float | None,
    measured_epoch: float | None,
    metrics: dict[str, Any],
) -> dict[str, Any]:
    status_tr = STATUS_LABELS_TR[status]
    card_status = STATUS_CARD_MAP[status]
    wear_range = str(metrics.get("wear_range_tr") or "")
    wear_text_tr = f"{WEAR_LABEL_TR}: " + (f"%{wear_pct}" if wear_pct is not None else wear_range or "doğrulanamadı")
    noun = {"emmc": "eMMC", "sd": "SD kart", "hdd": "Sabit disk"}.get(str(metrics.get("kind") or ""), "SSD")
    measured_at_tr = _format_epoch_tr(measured_epoch)
    age_tr = _format_age_tr(age_s)

    media_errs = metrics.get("media_errors")
    spare = metrics.get("available_spare")

    # Concise subtitle & spoken summary using identical canonical terminology
    if status == STATUS_CRITICAL:
        reasons = critical_reasons + attention_reasons
        subtitle_tr = reasons[0] if reasons else "Kritik SMART sağlık bulgusu saptandı"
        spoken_tr = (
            f"{noun} sağlığı: {status_tr}. {subtitle_tr}. "
            + (f"{WEAR_LABEL_TR} yüzde {wear_pct}. " if wear_pct is not None else "")
            + "Önemli verilerinizi harici bir ortama yedeklemeniz önerilir."
        )
    elif status == STATUS_ATTENTION:
        reasons = attention_reasons
        subtitle_tr = f"{wear_text_tr} · {reasons[0]}" if reasons else wear_text_tr
        spoken_tr = (
            f"{noun} sağlığı: {status_tr}. "
            + (f"{reasons[0]}. " if reasons else "")
            + (f"{WEAR_LABEL_TR} yüzde {wear_pct}." if wear_pct is not None else "")
        ).strip()
    elif status == STATUS_UNVERIFIED:
        reasons = unverified_reasons
        if stale and wear_pct is not None:
            subtitle_tr = f"Son ölçüm eski ({age_tr}) · {wear_text_tr} (güncel değil)"
        elif reasons:
            subtitle_tr = reasons[0]
        else:
            subtitle_tr = "SMART verisi doğrulanamadı"
        spoken_tr = (
            f"{noun} sağlığı: {status_tr}. "
            + (f"{reasons[0]}." if reasons else "Güncel SMART verisi okunamadığı için sağlıklı olduğu iddia edilemiyor.")
        )
    else:
        reasons = []
        sub_parts = [wear_text_tr]
        if media_errs is not None:
            sub_parts.append(f"Medya hatası: {media_errs}")
        subtitle_tr = " · ".join(sub_parts)
        spoken_tr = (
            f"{noun} sağlığı: {status_tr}. "
            + (f"{WEAR_LABEL_TR} yüzde {wear_pct}" if wear_pct is not None else f"{WEAR_LABEL_TR} {wear_range}" if wear_range else "Tüm SMART göstergeleri normal")
            + (f", medya hatası {media_errs}" if media_errs is not None else "")
            + (f", yedek blok yüzde {spare}" if spare is not None else "")
            + "."
        )

    return {
        "status": status,
        "noun_tr": noun,
        "status_tr": status_tr,
        "card_status": card_status,
        "headline_tr": status_tr,
        "wear_pct": wear_pct,
        "wear_text_tr": wear_text_tr,
        "subtitle_tr": subtitle_tr,
        "spoken_tr": spoken_tr,
        "reasons_tr": list(dict.fromkeys(critical_reasons + attention_reasons + unverified_reasons)),
        "critical_reasons_tr": critical_reasons,
        "attention_reasons_tr": attention_reasons,
        "unverified_reasons_tr": unverified_reasons,
        "fresh": fresh,
        "stale": stale,
        "age_s": round(age_s, 1) if age_s is not None else None,
        "age_tr": age_tr,
        "measured_at_epoch": measured_epoch,
        "measured_at_tr": measured_at_tr,
        "metrics": metrics,
    }


def evaluate_smart_payload(
    smart: dict[str, Any] | None,
    *,
    now_epoch: float | None = None,
    nvme_temp_c: float | None = None,
    temp_warn_c: float = DEFAULT_TEMP_WARN_C,
    temp_crit_c: float = DEFAULT_TEMP_CRIT_C,
    stale_after_s: float = SMART_STALE_AFTER_S,
) -> dict[str, Any]:
    """Evaluate a Guardian `smart` snapshot payload across all detected devices."""
    sm = smart if isinstance(smart, dict) else {}
    fallback_ts = _to_float(sm.get("measured_at_epoch"))
    devices = [d for d in (sm.get("devices") or []) if isinstance(d, dict)]
    udisks = [d for d in (sm.get("udisks_drives") or []) if isinstance(d, dict)]
    candidates = devices if devices else udisks
    if not candidates:
        return evaluate_ssd_device(
            None,
            now_epoch=now_epoch,
            nvme_temp_c=nvme_temp_c,
            temp_warn_c=temp_warn_c,
            temp_crit_c=temp_crit_c,
            stale_after_s=stale_after_s,
        )

    evals = [
        evaluate_ssd_device(
            dev,
            now_epoch=now_epoch,
            fallback_measured_epoch=fallback_ts,
            nvme_temp_c=nvme_temp_c if idx == 0 else None,
            temp_warn_c=temp_warn_c,
            temp_crit_c=temp_crit_c,
            stale_after_s=stale_after_s,
        )
        for idx, dev in enumerate(candidates)
    ]
    # Worst-case precedence: critical > attention > unverified > healthy
    rank = {STATUS_CRITICAL: 3, STATUS_ATTENTION: 2, STATUS_UNVERIFIED: 1, STATUS_HEALTHY: 0}
    worst = max(evals, key=lambda e: rank[e["status"]])
    out = dict(worst)
    out["devices_evaluated"] = evals
    return out
