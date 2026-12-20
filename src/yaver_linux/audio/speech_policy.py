"""Which speech a finished turn or background event produces (pure decisions, no audio).

Four independent owner preferences (Ayarlar > Sesli Asistan):
* ``spokenReplies``                 — chat answers are read aloud;
* ``spokenTaskCompletions``         — one short spoken notice when a task ends (completed/partial/failed);
* ``spokenAutomationNotifications`` — scheduled tasks and background operations;
* ``spokenSecurityAlerts``          — critical Guardian (health/security) alerts.

A finished turn produces at most ONE utterance: the answer itself when it will be read aloud, otherwise one
completion notice. A user cancellation never produces a completion notice.
"""
from __future__ import annotations

import re

SPEECH_PREFERENCES = ("spokenReplies", "spokenTaskCompletions", "spokenAutomationNotifications", "spokenSecurityAlerts")

_NOTICE = {
    "completed": "Görev tamamlandı. Sonucu ekranda paylaştım.",
    "partial": "Görev kısmen tamamlandı. Eksik kalan adımları ekranda yazdım.",
    "failed": "Görev tamamlanamadı. Nedenini ekranda paylaştım.",
}


def turn_speech(status: str, *, voice_turn: bool, task_turn: bool, cancelled: bool, prefs: dict, force_voice_reply: bool = False) -> tuple[str, str]:
    """Return (kind, text): kind is 'answer' (speak the answer), 'notice' (speak text) or 'none'."""
    status = status if status in _NOTICE else ("failed" if status not in ("interrupted",) else status)
    if cancelled or status == "interrupted":
        return "none", ""
    replies = bool(prefs.get("spokenReplies", True)) or bool(force_voice_reply)
    completions = bool(prefs.get("spokenTaskCompletions", True))
    if voice_turn:
        # The owner spoke: the answer (or the outcome) is the single reply.
        if status == "completed":
            return ("answer", "") if replies else ("none", "")
        return ("notice", _NOTICE[status]) if (replies or completions) else ("none", "")
    if status == "completed" and replies:
        return "answer", ""
    if task_turn and completions:
        return "notice", _NOTICE[status]
    return "none", ""


def whole_sentences(text: str, limit: int = 280) -> str:
    """Shorten a spoken notice at a sentence end, never mid-sentence; a lone long sentence ends at a word."""
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    head = clean[:limit + 1]
    ends = [m.end() for m in re.finditer(r"(?<!\d)[.!?…](?=\s)", head)]
    if ends:
        return head[:ends[-1]]
    return head[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:-") + "."


def background_speech_allowed(kind: str, prefs: dict) -> bool:
    """kind: 'automation' | 'security' | 'operation'."""
    if kind == "security":
        return bool(prefs.get("spokenSecurityAlerts", True))
    return bool(prefs.get("spokenAutomationNotifications", True))
