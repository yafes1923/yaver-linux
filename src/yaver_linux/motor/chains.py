"""The way a finished task went, for the next time the user asks for exactly the same: it is gone again without a model.

Only the way is kept: bringing a window up, pressing a named control, scrolling. What enters text, sends, buys, deletes, confirms or
changes something ends the chain, and so does a place without words; from there on the model works as always. What stood on the screen
is not written down: a step points at the words of the request itself, or is one of a few names every program has. Every step is checked against the
screen (the same page, the same words in the same place) and passes the tool gate. The first difference hands over to the model.

Kept in the learning store beside a lesson the user sees; without that lesson, or with learning off, there is no chain."""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

from ..agent.boundaries import _EDITOR_SUBMIT_RE, PUBLISH_TEXT_RE, _pressed_boundary
from ..agent.contracts import detect_runtime_prompt_injection
from . import alike
from .program import Step
from .world import fold

MAX_STEPS = 10
_DECIDES_RE = re.compile(r"\b(?:evet|hay[ıi]r|tamam|onay\w*|kabul|iptal|vazge[çc]\w*|kald[ıi]r\w*|temizle\w*|s[ıi]f[ıi]rla\w*|takip\w*|abone\w*|kat[ıi]l\w*|"
                         r"kaydet\w*|uygula|be[ğg]en\w*|engelle\w*|izin\w*|reddet\w*|devam|bitir|kapat\w*|yes|no|ok|confirm|accept|agree|cancel|"
                         r"remove|clear|reset|follow|subscribe|join|save|apply|like|block|allow|deny|continue|finish|close|install|y[üu]kle|kur|[çc][ıi]k[ıi][şs]\w*|etkinle[şs]\w*|ba[şs]lat\w*|durdur\w*|"
                         r"start|stop|enable|disable|log\s?out|sign\s?out)\b", re.I)
_EVERYWHERE = frozenset(map(fold, ("Dosya", "Düzen", "Görünüm", "Araçlar", "Ayarlar", "Yardım", "Menü", "Ana sayfa", "Geçmiş", "İndirilenler", "Ara",
                                   "File", "Edit", "View", "Tools", "Settings", "Help", "Menu", "Home", "History", "Downloads", "Search")))
# "the last topic" is another one tomorrow, and "it" means something else in another chat.
_TODAY_RE = re.compile(r"\b(?:son|ilk|en|yeni(?!\s+(?:bir\s+)?(?:konu|mesaj|sayfa|sekme|pencere|dosya|klas[öo]r|belge|not|proje|liste)\s+(?:sayfa|a[çc]|olu[şs]tur|ekle|ba[şs]lat))|g[üu]ncel|bug[üu]n\w*|d[üu]n\w*|s[ıi]radaki|sonraki|[öo]nceki|rastgele|herhangi|hangi|\w+(?:[ıiuü]nc[ıiuü])|\d+)\b", re.I)
_POINTS_BACK_RE = re.compile(r"\b(?:onu|bunu|[şs]unu|onlar\w*|bunlar\w*|ona|buna|onun|bunun|oradaki|di[ğg]er\w*|[öo]b[üu]r\w*|devam|tekrar|yine)\b", re.I)


def key_of(task: str) -> str:
    return hashlib.sha256(fold(task).encode()).hexdigest()[:32]


def page_key(app: str, title: str) -> str:
    """Pages are only compared, so their titles are not written down."""
    from .ways import page_name
    return hashlib.sha256("\n".join(page_name(app, title)).encode()).hexdigest()[:24]


_TURN_S = 1.0  # a saved model turn is worth this much: it spares quota even where it spares no time
_REST_S = 7 * 86400  # a way that brought nothing is tried again after this


class Chains:
    def __init__(self, store):
        self.store = store

    def pays(self, key: str) -> bool:
        """Whether going this way without a model was reliable and saved time or quota. A new way gets three tries to show it."""
        w = self.store.motor_chain_worth(key)
        if (w.get("used") or 0) < 3 or time.time() - w["updated_at"] > _REST_S:
            return True
        if w["worked"] < .6 * w["used"]:
            return False
        if None in (w["normal_s"], w["used_s"], w["normal_rounds"], w["used_rounds"]):
            return True
        return w["normal_s"] - w["used_s"] + _TURN_S * (w["normal_rounds"] - w["used_rounds"]) > 0

    def note(self, keys: list[str], *, used: bool, worked: bool, seconds: float | None = None, rounds: int | None = None) -> None:
        for key in keys:
            self.store.note_motor_chain(key, used=used, worked=worked, seconds=seconds, rounds=rounds)

    def known(self, task: str) -> list[dict[str, Any]]:
        if _POINTS_BACK_RE.search(task):
            return []
        try:
            kept = json.loads(self.store.motor_chain(key_of(task)) or "[]")
            asked, steps = fold(task), []
            for step in kept:
                words = asked[slice(*step["at"])] if "at" in step else str(step.get("words") or "")
                if step["verb"] not in ("click", "scroll") or (step["verb"] == "click" and not _names_a_way(words)):
                    break
                steps.append(step | {"words": words})
            return steps
        except (ValueError, TypeError, KeyError, AttributeError):
            return []

    def alike(self, task: str) -> tuple[str, list[dict[str, Any]]]:
        """(pattern, steps) of a request of the same shape that went well, filled with the names of this one; ("", []) without one."""
        if _POINTS_BACK_RE.search(task):
            return "", []
        try:
            patterns = self.store.motor_patterns()
            found = {}
            for pattern, names in alike.readings(task) if patterns else ():
                if (key := alike.key(pattern)) in patterns and all(_names_a_way(n) and not _TODAY_RE.search(n) and n not in _EVERYWHERE for n in names):
                    found[key] = names
            if len(found) != 1:
                return "", []  # none, or it can be read in two ways
            (key, names), = found.items()
            steps = []
            for step in json.loads(patterns[key]):
                words = names[step["name"]] if "name" in step else str(step.get("words") or "")
                if step["verb"] not in ("click", "scroll") or (step["verb"] == "click" and not _names_a_way(words)):
                    break
                steps.append(step | {"words": words})
            return key, steps
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            return "", []

    def failed_alike(self, key: str) -> None:
        self.store.drop_motor_pattern(key)

    def _learned_shape(self, task: str, key: str, steps: list[dict[str, Any]], asked: str) -> str:
        """The same steps for other names. Pages behind an open name have other titles, so only the first page is kept."""
        words = [asked[slice(*s["at"])] if "at" in s else str(s.get("words") or "") for s in steps]
        pressed = [w for s, w in zip(steps, words) if s["verb"] == "click"]
        names = [w for w in dict.fromkeys(pressed) if w not in _EVERYWHERE][:2]
        if not names or any(_TODAY_RE.search(n) for n in names) or (found := alike.pattern_of(task, names)) is None:
            return ""
        pattern, spans = found
        order = sorted(range(len(names)), key=lambda i: spans[i])  # the names are read from left to right
        kept: list[dict[str, Any]] = []
        for step, said in zip(steps, words):
            new = {k: step[k] for k in ("verb", "app", "amount") if k in step}
            if step["verb"] == "click":
                if said in names:
                    new["name"] = order.index(names.index(said))
                elif said in _EVERYWHERE:
                    new["words"] = said
                else:
                    break
            kept.append(new)
        if kept:
            kept[0]["page"] = steps[0]["page"]
            self.store.keep_motor_chain(f"{key}/{alike.key(pattern)}", json.dumps(kept, ensure_ascii=False))
            return alike.key(pattern)
        return ""

    def failed(self, task: str) -> None:
        self.store.drop_motor_chain(key_of(task))

    def learned(self, task: str, trail: list[dict[str, Any]], end: str) -> list[str]:
        """trail: the steps of a task that ended well, each with the page it was done on; end: the page behind the last one.
        Returns the keys of the ways that were kept."""
        steps: list[dict[str, Any]] = []
        while trail and trail[0]["verb"] == "window":
            trail = trail[1:]  # the page of the first press says which window it is
        if _POINTS_BACK_RE.search(task):
            return []
        asked, varies = fold(task), bool(_TODAY_RE.search(task))
        for i, step in enumerate(trail[:MAX_STEPS]):
            words = str(step.get("words") or "")
            at = asked.find(fold(words)) if words else -1
            named = at >= 0 or (not varies and fold(words) in _EVERYWHERE)
            if not step.get("safe") or (step["verb"] == "click" and not (named and _names_a_way(words))) or detect_runtime_prompt_injection(words):
                break
            after = trail[i + 1]["page"] if i + 1 < len(trail) else end
            kept = {k: step[k] for k in ("verb", "app", "page", "spot", "amount") if k in step} | {"after": after}
            steps.append(kept | ({"at": [at, at + len(fold(words))]} if at >= 0 else {"words": words}))
        if sum(s["verb"] == "click" for s in steps) == 0:
            return []
        count, app, key = len(steps), str(steps[0].get("app") or "uygulama")[:60], key_of(task)
        kept = self.store.upsert_lesson(
            kind="working_method", scope_key=f"chain:{key}", title_tr=f"Tekrarlanan bir isteğin yolu ({app}, {count} adım)",
            lesson_tr=f"Bir isteğin {app} içindeki ilk {count} adımı biliniyor; aynısı istenince bu adımlar ekranda denetlenerek modelsiz yapılır.",
            source_origin="verified_episode", provider_origin="shared", trust_tier="verified_auto", status="active", half_life_days=60.0)
        if kept.get("ok", True):
            self.store.keep_motor_chain(key, json.dumps(steps, ensure_ascii=False))
            return [k for k in (key, self._learned_shape(task, key, steps, asked)) if k]
        return []


def _names_a_way(words: str) -> bool:
    return bool(words) and not (_DECIDES_RE.search(words) or _EDITOR_SUBMIT_RE.search(words) or PUBLISH_TEXT_RE.search(words)
                                or _pressed_boundary({"purpose": words}, None, ""))


def step_of(kept: dict[str, Any]) -> Step:
    return Step(kept["verb"], str(kept.get("words") or ""), amount=float(kept.get("amount") or 0))
