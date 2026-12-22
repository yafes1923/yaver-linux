"""The way a finished task went, for the next time the user asks for exactly the same: it is gone again without a model.

Only the way is kept: bringing a window up, pressing a named control, scrolling. What enters text, sends, buys or deletes ends
the chain, and so does a place without words; from there on the model works as always. Every step is checked against the
screen (the same page, the same words in the same place) and passes the tool gate. The first difference hands over to the model.

Kept in the learning store beside a lesson the user sees; without that lesson, or with learning off, there is no chain."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from ..agent.contracts import detect_runtime_prompt_injection
from ..learning.places import _CONTROL_RE
from .program import Step
from .world import fold

MAX_STEPS = 10
# "the last topic" is another one tomorrow, and "it" means something else in another chat.
_TODAY_RE = re.compile(r"\b(?:son|ilk|en|yeni(?!\s+(?:bir\s+)?(?:konu|mesaj|sayfa|sekme|pencere|dosya|klas[öo]r|belge|not|proje|liste)\s+(?:sayfa|a[çc]|olu[şs]tur|ekle|ba[şs]lat))|g[üu]ncel|bug[üu]n\w*|d[üu]n\w*|s[ıi]radaki|sonraki|[öo]nceki|rastgele|herhangi|hangi|\w+(?:[ıiuü]nc[ıiuü])|\d+)\b", re.I)
_POINTS_BACK_RE = re.compile(r"\b(?:onu|bunu|[şs]unu|onlar\w*|bunlar\w*|ona|buna|onun|bunun|oradaki|di[ğg]er\w*|[öo]b[üu]r\w*|devam|tekrar|yine)\b", re.I)


def key_of(task: str) -> str:
    return hashlib.sha256(fold(task).encode()).hexdigest()[:32]


def page_key(app: str, title: str) -> str:
    """Pages are only compared, so their titles are not written down."""
    from .ways import page_name
    return hashlib.sha256("\n".join(page_name(app, title)).encode()).hexdigest()[:24]


class Chains:
    def __init__(self, store):
        self.store = store

    def known(self, task: str) -> list[dict[str, Any]]:
        if _POINTS_BACK_RE.search(task):
            return []
        try:
            return [s for s in json.loads(self.store.motor_chain(key_of(task)) or "[]")
                    if isinstance(s, dict) and s.get("verb") in ("click", "scroll")]
        except (ValueError, TypeError):
            return []

    def failed(self, task: str) -> None:
        self.store.drop_motor_chain(key_of(task))

    def learned(self, task: str, trail: list[dict[str, Any]], end: str) -> None:
        """trail: the steps of a task that ended well, each with the page it was done on; end: the page behind the last one."""
        steps: list[dict[str, Any]] = []
        while trail and trail[0]["verb"] == "window":
            trail = trail[1:]  # the page of the first press says which window it is
        if _POINTS_BACK_RE.search(task):
            return
        asked, varies = fold(task), bool(_TODAY_RE.search(task))
        for i, step in enumerate(trail[:MAX_STEPS]):
            words = str(step.get("words") or "")
            named = fold(words) in asked or (not varies and bool(_CONTROL_RE.fullmatch(words)))
            if not step.get("safe") or (step["verb"] == "click" and not named) or detect_runtime_prompt_injection(words):
                break
            after = trail[i + 1]["page"] if i + 1 < len(trail) else end
            steps.append({k: step[k] for k in ("verb", "words", "app", "page", "spot", "amount") if k in step} | {"after": after})
        if sum(s["verb"] == "click" for s in steps) == 0:
            return
        way = " → ".join(f"“{s['words']}”" for s in steps if s["verb"] == "click")
        key = key_of(task)
        kept = self.store.upsert_lesson(
            kind="working_method", scope_key=f"chain:{key}", title_tr=f"Tekrarlanan isteğin yolu: {way}"[:120],
            lesson_tr=f"Bu istek daha önce {way} adımlarıyla tamamlandı; aynısı istenince bu adımlar ekranda denetlenerek modelsiz yapılır.",
            source_origin="verified_episode", provider_origin="shared", trust_tier="verified_auto", status="active", half_life_days=60.0)
        if kept.get("ok", True):
            self.store.keep_motor_chain(key, json.dumps(steps, ensure_ascii=False))


def step_of(kept: dict[str, Any]) -> Step:
    return Step(kept["verb"], str(kept.get("words") or ""), amount=float(kept.get("amount") or 0))
