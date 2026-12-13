"""Selective, reversible clean-up of the learning store (2026-12-13).

The old distiller produced generic "X için hızlı yöntem" templates, lessons from raw tracebacks and from
infrastructure defects, and counted "devam et" turns as first-attempt successes even when the owner corrected
the result in the very next message. This module only *classifies*; the store applies the result as the
reversible ``archived`` status (never a permanent delete) and the UI shows every reason before anything changes.

Kept by rule: pinned lessons, lessons the user taught directly, research findings and lessons that carry a
concrete technique (e.g. the hover-to-read-tooltip strategy).
"""
from __future__ import annotations

import re
from typing import Any

from .turkish_nlp import normalize_turkish_text as _norm

_TEMPLATE_RE = re.compile(
    r"yontemini kullan ve sonucu yeniden oku|gorevlerinde dogrulanan hizli yontem:"
)
_RAW_OUTPUT_RE = re.compile(r"traceback|cikis kodu \d|file /\S+ line \d+")
_LOOP_GUARD_RE = re.compile(r"ayni girdi .{0,80}kez basariyla gonderildi")
_CONTINUE_ONLY_RE = re.compile(r"^(?:devam(?: et)?|hadi|ac|tamam|bir daha dene|devam niye duruyo?n?)\W*$")
_CORRECTION_RE = re.compile(
    r"\b(?:hani|nerede|degil|degis|degs|sacma|alakasiz|yanlis|neden|niye|olmamis|boyle degildi|duzelt|eksik|"
    r"bozul|cikis yapildi|hata)\w*"
)

REASONS = {
    "template": "Genel şablon: somut bir teknik içermiyor, her işe aynı cümleyi uyguluyor.",
    "raw_output": "Ham hata çıktısından üretilmiş; yeniden kullanılabilir bir yöntem değil.",
    "infrastructure": "Yaver'in kendi altyapı arızasından üretilmiş; uygulamanın gerçek kısıtı değil.",
    "loop_guard": "Tekrar korumasının iletisinden türemiş; doğrulanmış bir alternatif değil.",
    "untrusted": "Doğrulanmamış aday; güvenilmeyen girdiyle oluştu.",
    "duplicate": "Aynı içerikli başka bir dersin tekrarı.",
}

CATEGORY_LABELS = {
    "working_method": "Hızlı yöntemler",
    "alternative_strategy": "Alternatif yöntemler",
    "tool_error": "Araç hataları",
    "app_limitation": "Uygulama kısıtları",
    "research_finding": "Araştırma bulguları",
    "user_preference": "Kullanıcı tercihleri",
    "user_correction": "Kullanıcı düzeltmeleri",
}


def _protected(lesson: dict[str, Any]) -> bool:
    origin = str(lesson.get("source_origin") or "")
    return bool(lesson.get("pinned")) or origin.startswith("user") or lesson.get("kind") == "research_finding"


def lesson_cleanup_reason(lesson: dict[str, Any]) -> str:
    """Return a reason key if the lesson should be archived, '' to keep it."""
    if _protected(lesson):
        return ""
    body = _norm(str(lesson.get("lesson_tr") or ""))
    scope = str(lesson.get("scope_key") or "")
    kind = str(lesson.get("kind") or "")
    if "infrastructure_defect" in scope:
        return "infrastructure"
    if kind == "tool_error" and _RAW_OUTPUT_RE.search(body):
        return "raw_output"
    if _LOOP_GUARD_RE.search(body):
        return "loop_guard"
    if kind == "working_method" and _TEMPLATE_RE.search(body):
        return "template"
    if str(lesson.get("trust_tier") or "") == "untrusted_candidate":
        return "untrusted"
    return ""


def plan_lesson_cleanup(lessons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Archive candidates among non-archived lessons, with a Turkish reason for each."""
    out: list[dict[str, Any]] = []
    seen: dict[str, str] = {}
    for lesson in sorted(lessons, key=lambda x: -float(x.get("alpha") or 0)):
        if str(lesson.get("status") or "") in ("archived", "quarantined"):
            continue
        key = lesson_cleanup_reason(lesson)
        sig = _norm(str(lesson.get("lesson_tr") or ""))
        if not key and sig in seen and not _protected(lesson):
            key = "duplicate"
        seen.setdefault(sig, str(lesson.get("id")))
        if key:
            out.append({
                "id": str(lesson.get("id")),
                "kind": str(lesson.get("kind") or ""),
                "title": str(lesson.get("title_tr") or ""),
                "status": str(lesson.get("status") or ""),
                "reason_key": key,
                "reason": REASONS[key],
            })
    return out


def plan_episode_corrections(episodes: list[dict[str, Any]], *, window_s: float = 3600.0) -> list[dict[str, Any]]:
    """Successes the owner corrected in the next message are not successes.

    ``episodes`` may be in any order. Only the immediately following turn counts, within ``window_s``.
    """
    eps = sorted(episodes, key=lambda e: float(e.get("created_at") or 0))
    out: list[dict[str, Any]] = []
    for cur, nxt in zip(eps, eps[1:]):
        if str(cur.get("outcome_class")) not in ("first_attempt_success", "recovered_success"):
            continue
        if cur.get("user_corrected"):
            continue
        gap = float(nxt.get("created_at") or 0) - float(cur.get("created_at") or 0)
        if gap > window_s:
            continue
        nxt_goal = _norm(str(nxt.get("goal_signature") or ""))
        if _CORRECTION_RE.search(nxt_goal) and not _CONTINUE_ONLY_RE.match(nxt_goal):
            out.append({
                "id": str(cur.get("id")),
                "goal": str(cur.get("goal_signature") or "")[:90],
                "next_goal": str(nxt.get("goal_signature") or "")[:90],
                "reason": "Sonraki mesajda kullanıcı sonucu düzeltti; ilk denemede başarı sayılmaz.",
            })
    return out
