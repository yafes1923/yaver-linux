"""Task History & Auditability capability backed by existing `tasks.sqlite3` (`TaskStore`).

Reuses Yaver's existing `TaskStore` without creating a duplicate database.
Never persists or exposes raw screenshots, secrets, or full clipboard contents.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..time_format import format_local_datetime, turkey_now
from .contracts import CapabilitySpec, RiskLevel

PERIOD_LABELS = {
    "today": "bugün", "yesterday": "dün", "tomorrow": "yarın",
    "recent": "son kayıtlar", "all": "tüm kayıtlar",
}


def query_task_history(
    task_store,
    *,
    period: str = "today",
    only_artifacts: bool = False,
    limit: int = 25,
) -> dict[str, Any]:
    """Query bounded, audited task history from the existing TaskStore."""
    if task_store is None:
        return {
            "ok": False,
            "verified": False,
            "entries": [],
            "error": "Görev geçmişi deposu şu anda kullanılamıyor.",
            "summary": "Görev geçmişi deposuna erişilemedi.",
        }
    period = period if period in PERIOD_LABELS else "recent"
    entries = task_store.query_history(
        period=period,
        only_artifacts=bool(only_artifacts),
        limit=max(1, min(60, int(limit or 25))),
    )
    artifacts: list[dict[str, str]] = []
    for e in entries:
        for field in ("time", "started_at", "completed_at"):
            try:
                stamp = datetime.fromisoformat(e.get(field) or "")
            except (TypeError, ValueError):
                continue
            e[field] = turkey_now(stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).isoformat()
        e["time_tr"] = format_local_datetime(e.get("completed_at") or e.get("time")) + " (TSİ)"
        for art in (e.get("artifacts") or []):
            if isinstance(art, str) and art.strip():
                artifacts.append({
                    "path": art,
                    "task": str(e.get("title") or e.get("description") or "")[:120],
                    "time": e["time_tr"],
                    "state": str(e.get("state") or ""),
                })
    last_entry = entries[0] if entries else None
    period_tr = PERIOD_LABELS[period]
    if not entries:
        summary = f"Görev geçmişinde ({period_tr}) kayıtlı bir işlem bulunamadı."
    else:
        lines = [f"Görev geçmişi ({period_tr}): {len(entries)} kayıt bulundu."]
        for e in entries[:8]:
            dur_ms = e.get("duration_ms")
            dur_txt = f" ({dur_ms / 1000.0:.1f} sn)" if isinstance(dur_ms, (int, float)) and dur_ms > 0 else ""
            title = str(e.get("title") or e.get("description") or e.get("action") or "İşlem")[:100]
            lines.append(f"- {e['time_tr']} · [{e.get('state', '')}] {title}{dur_txt}")
        if artifacts:
            lines.append(f"Oluşturulan/değiştirilen dosyalar: {', '.join(a['path'] for a in artifacts[:6])}")
        summary = "\n".join(lines)

    return {
        "ok": True,
        "verified": True,
        "period": period,
        "count": len(entries),
        "entries": entries,
        "artifacts": artifacts[:30],
        "latest": last_entry,
        "summary": summary,
    }


def register_task_history_capability(registry, *, task_store_getter) -> None:
    registry.register(
        CapabilitySpec(
            name="tasks.history",
            title_tr="Yaver işlem ve görev geçmişini sorgula",
            description_tr=(
                "Yaver'in Türkiye takvimine göre bugün, dün, yarın veya son turlardaki işlemlerini, durumlarını, "
                "sürelerini, oluşturduğu/değiştirdiği dosya yollarını, doğrulanmış sonuçlarını ve varsa "
                "desteklenen geri alma seçeneklerini `tasks.sqlite3` kaydından salt okunur okur."
            ),
            category="system",
            risk=RiskLevel.READ_ONLY,
            read_only=True,
            idempotent=True,
            input_schema={
                "type": "object",
                "properties": {
                    "period": {
                        "type": "string",
                        "enum": list(PERIOD_LABELS),
                    },
                    "only_artifacts": {"type": "boolean"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 60},
                },
                "additionalProperties": False,
            },
            handler=lambda p, ctx, h: query_task_history(
                task_store_getter() if callable(task_store_getter) else task_store_getter,
                period=str(p.get("period") or "today"),
                only_artifacts=bool(p.get("only_artifacts", False)),
                limit=int(p.get("limit", 25)),
            ),
            source="task_history",
        ),
        replace=True,
    )
