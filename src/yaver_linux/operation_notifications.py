"""Reusable asynchronous operation lifecycle notification builder and deduplicating queue.

Formats verified start / completion / partial / failure / cancellation events for
background Yaver operations (system updates, package installs/removals, backups/snapshots,
file generation, agent tasks, desktop workflows, and scheduled reminders) using existing
`yaver-card` rich-content blocks with semantic status tones and natural Turkish speech.

Strict honesty rules:
- Never claims success unless verified terminal completion state is confirmed.
- Reports verified package counts, snapshot status, reboot recommendations, and errors
  strictly from actual execution metadata (zero invented values).
- Prevents duplicate notifications via bounded `(op_id, phase)` and terminal-ID tracking.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import time
from typing import Any

from .plain_turkish import humanize_error


TERMINAL_PHASES = frozenset(("completed", "partial", "failed", "cancelled"))
VALID_PHASES = frozenset(("started", "completed", "partial", "failed", "cancelled"))
PHASE_BY_STATE = {
    "Tamamlandı": "completed",
    "Kısmen tamamlandı": "partial",
    "Başarısız": "failed",
    "İptal edildi": "cancelled",
    "Reddedildi": "cancelled",
}
CHAT_STATUS_BY_PHASE = {
    "completed": "",
    "partial": "Kısmen tamamlandı",
    "failed": "Tamamlanamadı",
    "cancelled": "Durduruldu",
}

_KERNEL_PACKAGES = frozenset((
    "linux",
    "linux-cachyos",
    "linux-cachyos-lts",
    "linux-cachyos-bore",
    "linux-cachyos-eevdf",
    "linux-lts",
    "linux-zen",
    "linux-hardened",
))


@dataclass(frozen=True)
class OperationEvent:
    """Normalized lifecycle event emitted by an asynchronous Yaver operation."""

    op_id: str
    kind: str
    title: str
    phase: str
    state_label: str = ""
    summary: str = ""
    details: dict[str, Any] = field(default_factory=dict)
    files: tuple[str, ...] = ()
    duration_s: float | None = None


def _natural_completion_sentence(title: str, summary: str, *, kind: str = "") -> str:
    """Turn a routine single-step completion into concise, natural Turkish without robotic boilerplate."""
    clean_sum = _clean_line(summary, 240)
    if kind == "reminder":
        return clean_sum or title
    if clean_sum:
        low_sum = clean_sum.casefold()
        low_title = title.casefold()
        if low_sum != low_title and not re.fullmatch(
            r"(?:işlem\s+)?(?:başarıyla\s+)?tamamlandı\.?", low_sum
        ):
            return clean_sum if clean_sum[-1] in ".!?" else f"{clean_sum}."
    return f"{title} tamamlandı."


def _clean_line(text: str, limit: int = 240) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(value) > limit:
        return value[: limit - 1].rstrip() + "…"
    return value


def _extract_error_reason(summary: str, details: dict[str, Any]) -> str:
    tech = _clean_line(str(details.get("technical_error") or ""), 200)
    err = _clean_line(str(details.get("error") or ""), 200)
    warnings = [
        _clean_line(str(w), 180)
        for w in (details.get("warnings") or [])
        if str(w or "").strip()
    ]
    for ln in str(summary or "").splitlines():
        stripped = ln.strip()
        if stripped.startswith(("Neden:", "Hata:")):
            return humanize_error(_clean_line(stripped.split(":", 1)[1].strip(), 200), fallback="İşlem tamamlanamadı.")
    if err:
        return humanize_error(err, fallback="İşlem tamamlanamadı.")
    if warnings:
        return humanize_error(warnings[0], fallback="İşlem sırasında bir uyarı oluştu.")
    if tech:
        return humanize_error(tech, fallback="Teknik bir hata nedeniyle işlem tamamlanamadı.")
    lines = [ln.strip() for ln in str(summary or "").splitlines() if ln.strip()]
    if lines:
        return humanize_error(_clean_line(lines[0], 200), fallback="İşlem tamamlanamadı.")
    return ""


def _verified_package_metrics(summary: str, details: dict[str, Any]) -> dict[str, Any]:
    """Derive strictly verified package counts, snapshot status, and reboot info."""
    changes = [r for r in (details.get("changes") or []) if isinstance(r, dict)]
    total = len(changes)
    verified = sum(1 for r in changes if r.get("observed") == r.get("new") and r.get("new") is not None)
    updated = details.get("updated")
    if updated is None and changes:
        updated = sum(
            1 for r in changes
            if r.get("observed") == r.get("new") and r.get("old") and r.get("new") and r.get("old") != r.get("new")
        )
    if total == 0:
        m_counts = re.search(r"Doğrulanan değişiklik:\s*(\d+)\s*/\s*(\d+)", str(summary or ""))
        if m_counts:
            verified = int(m_counts.group(1))
            total = int(m_counts.group(2))
        m_upd = re.search(r"Güncellenen paket:\s*(\d+)", str(summary or ""))
        if m_upd and updated is None:
            updated = int(m_upd.group(1))

    pre_snap = int(details.get("snapshot_id") or 0)
    post_snap = int(details.get("post_snapshot_id") or 0)
    limine_ok = bool(details.get("limine_verified"))
    if not pre_snap:
        m_pre = re.search(r"Ön snapshot #(\d+)", str(summary or ""))
        if m_pre:
            pre_snap = int(m_pre.group(1))
    if not post_snap:
        m_post = re.search(r"Son snapshot #(\d+)", str(summary or ""))
        if m_post:
            post_snap = int(m_post.group(1))
    if not limine_ok and "Limine kurtarma girdisi ve çekirdek dosyaları doğrulandı" in str(summary or ""):
        limine_ok = True

    upgraded_kernels = [
        str(r.get("name"))
        for r in changes
        if str(r.get("name") or "") in _KERNEL_PACKAGES
        and r.get("observed") == r.get("new")
        and r.get("old") != r.get("new")
    ]
    hook_reboot = bool(details.get("reboot_recommended")) or (
        "Sistem yeniden başlatmayı önerdi" in str(summary or "")
    )
    reboot_needed = hook_reboot or bool(upgraded_kernels)

    duration = details.get("execution_duration")
    if duration is None:
        duration = details.get("duration")
    if duration is None:
        m_dur = re.search(r"(?:İşlem\s+süresi|Süre):\s*([0-9]+(?:[.,][0-9]+)?)\s*sn", str(summary or ""))
        if m_dur:
            try:
                duration = float(m_dur.group(1).replace(",", "."))
            except ValueError:
                duration = None

    return {
        "total": total,
        "verified": verified,
        "updated": int(updated) if updated is not None else 0,
        "pre_snapshot": pre_snap,
        "post_snapshot": post_snap,
        "limine_verified": limine_ok,
        "hook_reboot": hook_reboot,
        "upgraded_kernels": upgraded_kernels,
        "reboot_needed": reboot_needed,
        "duration": float(duration) if isinstance(duration, (int, float)) else None,
        "execution_duration": float(duration) if isinstance(duration, (int, float)) else None,
        "warnings": [str(w).strip() for w in (details.get("warnings") or []) if str(w or "").strip()],
    }


def _phase_meta(phase: str, state_label: str) -> tuple[str, str]:
    """Return `(card_tone, badge_text)` using existing InfoBlockCard semantic tones."""
    if phase == "started":
        return "info", state_label or "Başladı"
    if phase == "completed":
        return "success", state_label or "Tamamlandı"
    if phase == "partial":
        return "warning", state_label or "Kısmen tamamlandı"
    if phase == "cancelled":
        return "warning", state_label or "İptal edildi"
    return "danger", state_label or "Başarısız"


def build_operation_notification(event: OperationEvent) -> dict[str, Any]:
    """Build a rich `yaver-card` markdown message + concise Turkish voice announcement.

    Returns dict with keys:
      - `op_id`, `phase`, `kind`, `title`, `tone`, `badge`
      - `markdown`: full assistant message text with validated `yaver-card` JSON fence
      - `spoken_text`: concise natural Turkish announcement (no JSON/code/long lists)
      - `files`: verified existing file paths (for FilePreviewCard attachment)
    """
    phase = event.phase if event.phase in VALID_PHASES else "failed"
    tone, badge = _phase_meta(phase, event.state_label)
    title = _clean_line(event.title or "Arka plan işlemi", 120)
    details = dict(event.details or {})
    is_pkg = event.kind in ("system_update", "package_install", "package_remove")

    items: list[dict[str, str]] = []
    subtitle = ""
    card_summary = ""
    spoken_parts: list[str] = []

    if is_pkg:
        metrics = _verified_package_metrics(event.summary, details)
        exec_dur = metrics["execution_duration"]
        total_dur = event.duration_s
        dur = total_dur if total_dur is not None else exec_dur

        if phase == "started":
            subtitle = "Arka plan işlem takibi etkin · Sohbetine devam edebilirsin"
            card_summary = _clean_line(event.summary, 240) or f"{title} arka planda yürütülüyor."
            if metrics["pre_snapshot"]:
                items.append({
                    "label": "Snapshot koruması",
                    "value": f"Ön snapshot #{metrics['pre_snapshot']} doğrulandı",
                    "tone": "success",
                })
            else:
                items.append({
                    "label": "Durum",
                    "value": event.state_label or "Çalışıyor",
                    "tone": "info",
                })
            items.append({
                "label": "Takip",
                "value": "Tamamlandığında doğrulanmış sonuç otomatik bildirilecek",
                "tone": "neutral",
            })
            spoken_parts.append(f"{title} arka planda başladı; tamamlandığında sonucu bildireceğim.")
        else:
            # Terminal package states — strictly verified results only!
            clean_sum = _clean_line(event.summary.splitlines()[0] if str(event.summary or "").splitlines() else event.summary, 240)
            if phase == "completed":
                if total_dur is not None and exec_dur is not None and abs(total_dur - exec_dur) >= 0.5:
                    subtitle = f"Doğrulandı · toplam {total_dur:.1f} sn"
                elif dur is not None:
                    subtitle = f"Doğrulandı · {dur:.1f} sn"
                else:
                    subtitle = "Kurulu sürümler doğrulandı"
                if clean_sum and not clean_sum.startswith("Paket işlemi başarıyla tamamlandı"):
                    card_summary = f"{title} başarıyla tamamlandı. {clean_sum}"
                else:
                    card_summary = f"{title} başarıyla tamamlandı."
                spoken_parts.append(f"{title} başarıyla tamamlandı.")
            elif phase == "partial":
                subtitle = f"Kısmi sonuç · {dur:.1f} sn" if dur is not None else "Kısmi sonuç"
                card_summary = f"{title} kısmen tamamlandı; tüm paketler doğrulanmadı."
                spoken_parts.append(f"{title} kısmen tamamlandı; bazı paketler doğrulanmadı.")
            elif phase == "cancelled":
                subtitle = "Kullanıcı veya yetkilendirme iptali"
                card_summary = _clean_line(event.summary, 240) or f"{title} iptal edildi; sistemde değişiklik yapılmadı."
                spoken_parts.append(f"{title} iptal edildi; sistemde değişiklik yapılmadı.")
            else:
                subtitle = "Doğrulanmış hata"
                card_summary = f"{title} tamamlanamadı; otomatik tekrar yapılmadı."
                spoken_parts.append(f"{title} başarısız oldu.")

            if phase in ("completed", "partial") and exec_dur is not None and total_dur is not None and abs(total_dur - exec_dur) >= 0.5:
                items.append({
                    "label": "Süre",
                    "value": f"Yürütme {exec_dur:.1f} sn · Toplam doğrulama {total_dur:.1f} sn",
                    "tone": "neutral",
                })

            if metrics["total"] > 0:
                pkg_tone = "success" if (phase == "completed" and metrics["verified"] == metrics["total"]) else "warning"
                pkg_val = f"{metrics['verified']}/{metrics['total']} doğrulandı"
                if metrics["updated"] and event.kind == "system_update":
                    pkg_val = f"{metrics['updated']} güncellendi ({metrics['verified']}/{metrics['total']} doğrulandı)"
                items.append({"label": "Paketler", "value": pkg_val, "tone": pkg_tone})
                if phase in ("completed", "partial"):
                    spoken_parts.append(f"{metrics['verified']} paket doğrulandı.")

            if phase != "cancelled":
                if metrics["pre_snapshot"] and metrics["post_snapshot"]:
                    snap_txt = f"Ön #{metrics['pre_snapshot']} + Son #{metrics['post_snapshot']} doğrulandı"
                    if metrics["limine_verified"]:
                        snap_txt += " · Limine doğrulandı"
                    items.append({"label": "Snapshot / Kurtarma", "value": snap_txt, "tone": "success"})
                    if phase == "completed":
                        spoken_parts.append(
                            f"Ön snapshot {metrics['pre_snapshot']} ve son snapshot {metrics['post_snapshot']} doğrulandı."
                        )
                elif metrics["pre_snapshot"]:
                    snap_txt = f"Ön snapshot #{metrics['pre_snapshot']} doğrulandı"
                    if metrics["limine_verified"]:
                        snap_txt += " · Limine doğrulandı"
                    items.append({"label": "Snapshot / Kurtarma", "value": snap_txt, "tone": "success"})
                    if phase == "completed":
                        spoken_parts.append(f"Ön snapshot {metrics['pre_snapshot']} doğrulandı.")
                elif details.get("provider") == "flatpak":
                    items.append({"label": "Snapshot / Kurtarma", "value": "Flatpak işlemi (sistem snapshot’ı gerekmez)", "tone": "neutral"})
                else:
                    items.append({
                        "label": "Snapshot / Kurtarma",
                        "value": "Kayıtta doğrulanmış snapshot kimliği yok",
                        "tone": "warning" if phase == "completed" else "neutral",
                    })

                if phase in ("completed", "partial"):
                    if metrics["reboot_needed"]:
                        if metrics["upgraded_kernels"]:
                            k_list = ", ".join(metrics["upgraded_kernels"][:3])
                            rb_txt = f"Önerilir (çekirdek güncellendi: {k_list})"
                        else:
                            rb_txt = "Önerilir (sistem güncelleme kancası bildirdi)"
                        items.append({"label": "Yeniden başlatma", "value": rb_txt, "tone": "warning"})
                        spoken_parts.append("Çekirdek veya sistem bileşenleri güncellendiği için yeniden başlatma önerilir.")
                    else:
                        items.append({"label": "Yeniden başlatma", "value": "Gerekmiyor", "tone": "success"})

            err_reason = _extract_error_reason(event.summary, details)
            if phase in ("failed", "partial") and err_reason:
                items.append({"label": "Hata / Uyarı", "value": err_reason, "tone": "danger" if phase == "failed" else "warning"})
                spoken_parts.append(f"Neden: {err_reason}")
            elif metrics["warnings"]:
                items.append({"label": "Uyarı", "value": _clean_line(metrics["warnings"][0], 180), "tone": "warning"})
    else:
        dur = event.duration_s
        if dur is None and isinstance(details.get("duration_ms"), (int, float)):
            dur = float(details["duration_ms"]) / 1000.0
        elif dur is None and isinstance(details.get("duration"), (int, float)):
            dur = float(details["duration"])

        if phase == "started":
            subtitle = "Arka planda çalışıyor"
            card_summary = _clean_line(event.summary, 240) or f"{title} arka planda başlatıldı."
            items.append({"label": "Durum", "value": event.state_label or "Çalışıyor", "tone": "info"})
            spoken_parts.append(f"{title} arka planda başladı; tamamlandığında haber vereceğim.")
        elif phase == "completed":
            subtitle = f"Doğrulandı · {dur:.1f} sn" if dur is not None else "Doğrulandı"
            card_summary = _natural_completion_sentence(title, event.summary, kind=event.kind)
            if dur is not None:
                items.append({"label": "Süre", "value": f"{dur:.1f} sn", "tone": "neutral"})
            if event.kind == "reminder":
                spoken_parts.append(f"Hatırlatıcı: {card_summary}")
            else:
                spoken_parts.append(card_summary)
        elif phase == "partial":
            subtitle = f"Kısmi sonuç · {dur:.1f} sn" if dur is not None else "Kısmi sonuç"
            card_summary = _clean_line(event.summary, 260) or f"{title} kısmen tamamlandı."
            items.append({"label": "Durum", "value": "Kısmen tamamlandı", "tone": "warning"})
            spoken_parts.append(f"{title} kısmen tamamlandı.")
        elif phase == "cancelled":
            subtitle = "İşlem durduruldu"
            card_summary = _clean_line(event.summary, 240) or f"{title} iptal edildi."
            items.append({"label": "Durum", "value": event.state_label or "İptal edildi", "tone": "warning"})
            spoken_parts.append(f"{title} iptal edildi.")
        else:
            subtitle = "Hata oluştu"
            err_reason = _extract_error_reason(event.summary, details)
            card_summary = f"{title} tamamlanamadı."
            items.append({"label": "Durum", "value": "Başarısız", "tone": "danger"})
            if err_reason:
                items.append({"label": "Hata", "value": err_reason, "tone": "danger"})
                spoken_parts.append(f"{title} başarısız oldu. {err_reason}")
            else:
                spoken_parts.append(f"{title} başarısız oldu.")

    verified_files: list[str] = []
    for raw_path in event.files:
        try:
            p = Path(str(raw_path)).expanduser()
            if p.is_file():
                verified_files.append(str(p))
        except OSError:
            continue
    if verified_files:
        # Helper scripts and drafts are neither shown as cards nor announced as results.
        from .agent.deliverables import select_outputs
        verified_files = select_outputs(title, event.summary, verified_files).final
        names = ", ".join(Path(p).name for p in verified_files[:3])
        if len(verified_files) > 3:
            names += f" (+{len(verified_files) - 3})"
        items.append({"label": "Oluşturulan dosya", "value": names, "tone": "info"})
        if phase == "completed":
            spoken_parts.append(f"{len(verified_files)} dosya hazırlandı.")

    card_payload = {
        "title": title,
        "subtitle": subtitle,
        "tone": tone,
        "badge": badge,
        "summary": card_summary,
        "items": items[:8],
    }
    markdown = "```yaver-card\n" + json.dumps(card_payload, ensure_ascii=False) + "\n```"
    spoken_text = " ".join(p.strip() for p in spoken_parts if p and p.strip())

    return {
        "op_id": event.op_id,
        "kind": event.kind,
        "phase": phase,
        "title": title,
        "tone": tone,
        "badge": badge,
        "natural_summary": card_summary,
        "markdown": markdown,
        "spoken_text": spoken_text,
        "files": verified_files,
    }


class OperationNotificationManager:
    """Deduplicating lifecycle tracker & non-intrusive delivery queue for background operations."""

    def __init__(self, *, max_seen: int = 256, max_queue: int = 12) -> None:
        self._max_seen = max_seen
        self._max_queue = max_queue
        self._seen: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._terminal_ids: OrderedDict[str, str] = OrderedDict()
        self._chat_queue: list[dict[str, Any]] = []

    def mark_handled(self, op_id: str, phase: str) -> None:
        """Record that a phase was already delivered synchronously so no duplicate card is emitted."""
        key = (str(op_id or "").strip(), str(phase or "").strip())
        if not key[0] or not key[1]:
            return
        self._record_seen(key)
        if key[1] in TERMINAL_PHASES:
            self._record_terminal(key[0], key[1])

    def accept(self, event: OperationEvent) -> dict[str, Any] | None:
        """Validate, deduplicate, and build a notification payload, or return None if duplicate."""
        op_id = str(event.op_id or "").strip()
        phase = str(event.phase or "").strip()
        if not op_id or phase not in VALID_PHASES:
            return None
        key = (op_id, phase)
        if key in self._seen:
            return None
        # Once any terminal phase has been announced for this op_id, suppress late starts or duplicate terminals.
        if op_id in self._terminal_ids:
            return None
        self._record_seen(key)
        if phase in TERMINAL_PHASES:
            self._record_terminal(op_id, phase)
        return build_operation_notification(event)

    def enqueue_chat(self, payload: dict[str, Any]) -> None:
        """Hold a notification until the active unrelated foreground conversation turn finishes.

        If a terminal notification arrives for an operation whose `started` card is still waiting
        in the queue, replace/coalesce the stale `started` entry so no duplicate or obsolete
        in-progress card is flushed after completion.
        """
        op_id = str(payload.get("op_id") or "")
        phase = str(payload.get("phase") or "")
        if op_id and phase in TERMINAL_PHASES:
            self._chat_queue = [
                item for item in self._chat_queue
                if not (str(item.get("op_id") or "") == op_id and str(item.get("phase") or "") == "started")
            ]
        elif op_id and phase == "started":
            if any(str(item.get("op_id") or "") == op_id for item in self._chat_queue):
                return
        if len(self._chat_queue) >= self._max_queue:
            self._chat_queue.pop(0)
        self._chat_queue.append(payload)

    def drain_chat_queue(self) -> list[dict[str, Any]]:
        queued = list(self._chat_queue)
        self._chat_queue.clear()
        return queued

    @property
    def pending_chat_count(self) -> int:
        return len(self._chat_queue)

    def _record_seen(self, key: tuple[str, str]) -> None:
        self._seen[key] = time.monotonic()
        self._seen.move_to_end(key)
        while len(self._seen) > self._max_seen:
            self._seen.popitem(last=False)

    def _record_terminal(self, op_id: str, phase: str) -> None:
        self._terminal_ids[op_id] = phase
        self._terminal_ids.move_to_end(op_id)
        while len(self._terminal_ids) > self._max_seen:
            self._terminal_ids.popitem(last=False)
