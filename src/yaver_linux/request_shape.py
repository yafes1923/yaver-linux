"""Shape of a Turkish request around state-changing verbs.

Turkish marks a conditional ("kurulursa", "yüklersem"), a negated action ("kurma",
"silmeden", "temizleme") and a planned/desired action ("kurmayı düşünüyorum", "yüklemek
istiyorum") with suffixes on the verb itself. Those are different requests from a plain
inspection ("kurulu paketler", "kurulu mu?") and from an imperative ("kur"). The local
deterministic router answers only plain inspections; every shaped action request goes to the
model, which can preview without acting.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from .memory_store import fold

# Folded (ı→i, ü→u, ö→o, ş→s, ç→c, ğ→g) roots of state-changing verbs.
_ROOTS = (
    r"kur|yukle|kaldir|sil|degistir|guncelle|temizle|tasi|indir|kapat|baslat|durdur|"
    r"formatla|bicimlendir|ayarla|etkinlestir|devre\s*disi\s*birak"
)
# Optional voice markers between root and mood: passive/causative (kur-ul, sil-in, kapat-il, degis-tir).
_VOICE = r"(?:ul|il|un|in|n|l)?"

_CONDITIONAL_RE = re.compile(
    rf"\b(?:{_ROOTS}){_VOICE}(?:ir|ur|ar|er|r)?(?:ma|me)?s(?:a|e)(?:m|n|k|niz|lar)?\b"
)
# A negated imperative is a clause-final verb ("kurma, sadece göster", "henüz yükleme") or one
# marked by a prohibitive adverb ("sakın silme"). "güncellemeden önce" (sequencing) and verbal
# nouns ("indirme bitince", "kurma işlemi") are not negations.
_NEGATED_RE = re.compile(
    rf"(?:\b(?:sakin|asla|hic|henuz)\s+(?:\S+\s+)?(?:{_ROOTS}){_VOICE}(?:ma|me)(?:yin|yiniz|sin)?\b"
    rf"|\b(?:{_ROOTS}){_VOICE}(?:ma|me)(?:yin|yiniz|sin)?(?=\s*(?:$|[,.;!]|\s(?:sadece|yalniz|yalnizca|simdilik|ama|fakat|ancak|lutfen|once\s+(?:goster|listele|anlat))\b)))"
)
_PLANNED_RE = re.compile(
    rf"\b(?:{_ROOTS}){_VOICE}(?:mayi|meyi|mak|mek)\s+(?:dusun\w*|ist[ei]\w*|planl\w*|niyet\w*)"
)

# Polite request ("kurar mısın", "siler misiniz", "yükleyebilir misin") or bare imperative ("kur", "sil").
_REQUESTED_RE = re.compile(
    rf"\b(?:{_ROOTS}){_VOICE}(?:(?:ar|er|ir|ur|r|yebilir|abilir|ebilir|yabilir)\s+mi\w*|(?:in|iniz|sene|sana)?(?=\s*(?:$|[,.!])))"
)

# References to an earlier turn's object ("aynı PDF", "bunu", "onu da", "diğerleri"): what they
# point at lives in the conversation, which only the model sees. Discourse markers alone ("peki",
# "ayrıca") are not references: "HDD peki?" names its own subject.
_FOLLOW_UP_RE = re.compile(
    r"\b(?:ayni|bunu|onu|sunu|buna|ona|suna|bunun|onun|bundan|ondan|bunlari|onlari|oraya|buraya|"
    r"digerleri\w*|digerini|onceki|az\s+onceki|demin\w*)\b"
)


@dataclass(frozen=True)
class RequestShape:
    hypothetical: bool = False
    negated_action: bool = False
    planned_action: bool = False
    requested_action: bool = False
    follow_up: bool = False

    @property
    def defer_to_model(self) -> bool:
        """Talk *about* an action (what if / don't / planning) rather than an order or a plain
        question. Every deterministic router (local read-only routes and the action catalog)
        steps aside for these, so the two can never disagree; the model interprets them and
        can preview without acting."""
        return self.hypothetical or self.negated_action or self.planned_action

    @property
    def shaped_action(self) -> bool:
        """The request talks about an action without plainly asking to inspect state."""
        return self.hypothetical or self.negated_action or self.planned_action or self.requested_action


def analyze_request(text: str) -> RequestShape:
    q = fold(str(text or "")).replace("'", " ").replace("’", " ")
    return RequestShape(
        hypothetical=bool(_CONDITIONAL_RE.search(q)),
        negated_action=bool(_NEGATED_RE.search(q)),
        planned_action=bool(_PLANNED_RE.search(q)),
        requested_action=bool(_REQUESTED_RE.search(q.strip(" ?!."))),
        follow_up=bool(_FOLLOW_UP_RE.search(q)),
    )
