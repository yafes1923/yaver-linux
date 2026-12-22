"""What pressing something does to the world: the one judgement that every way of pressing goes through.

A click by the model, a learned way, a key, the accessibility tree, a browser element and a step inside a batch all end in
`press_boundary`. The names in `boundaries` are only the first evidence: they recognise buttons that say what they do. Everything else
is judged by the situation. On a page that holds what Yaver wrote, a button can hand that text over whatever it is called, in any
language. So there the question is turned round: a button is free when it is known to be harmless or when the owner asked for it by name;
otherwise the owner is asked. A gap in the harmless names costs one question, never a message sent by mistake."""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata
from typing import Any

from .boundaries import social_ban, Boundary, _pressed_boundary, _seen_boundary, visible_text


@dataclass(frozen=True)
class Effect:
    name: str
    reaches_out: bool  # what the page holds may leave this computer with it
    known: bool  # what it does is told by evidence and not assumed
    carries: str  # "" | "text" | "personal": the most sensitive thing Yaver wrote there

    @property
    def free(self) -> bool:
        return not self.reaches_out or self.known


# Looks, edits or opens something on the page itself. Whole names only: "Önizle ve gönder" is not among them.
_ON_THE_PAGE_RE = re.compile(
    r"(?i)\s*(?:[×✕✖←‹«+]\s*)?(?:[BIUSx]|[\d\s.,:/%+\-×✕…]+|"
    r"(?:[öo]n\s?izle(?:me)?|pre-?view|g[öo]ster|gizle|show|hide|(?:daha\s+)?(?:fazla|more)(?:\s+\w+)?|details?|ayr[ıi]nt[ıi]\w*|men[üu]|men[üu]y[üu]\s+a[çc])(?:\s+(?:g[öo]ster|et|yap))?|"
    r"(?:iptal(?:\s+et)?|vazge[çc]|cancel|kapat|close|dismiss|geri(?:\s+(?:al|d[öo]n))?|back|undo|redo|yinele|hay[ıi]r|no|[öo]nceki|previous)|"
    r"(?:kal[ıi]n|italik|alt[ıi]\s+[çc]izili|bold|italic|underline|code|kod|quote|al[ıi]nt[ıi]\w*|liste|list|table|tablo|heading|emoji|gif|spoiler|link|ba[ğg]lant[ıi]\w*|format\w*|bi[çc]im\w*)(?:\s+ekle)?|"
    r"(?:(?:dosya|g[öo]rsel|resim|foto[ğg]raf|medya|etiket|sat[ıi]r|alan|file|image|photo|media|tag|row|field)\w*\s+(?:ekle|se[çc]|add|y[üu]kle)|"
    r"(?:add|choose|select|attach|insert)\s+(?:an?\s+)?(?:files?|images?|photos?|media|tags?|rows?|fields?|links?|tables?|emojis?|lists?|quotes?|columns?)|attach|browse|g[öo]z\s?at|dosya\s+se[çc]\w*|se[çc]|select|choose)|"
    r"(?:(?:t[üu]m[üu]n[üu]|hepsini)\s+(?:kabul\s+et|reddet|se[çc])|(?:accept|reject|select)\s+all|anlad[ıi]m|got\s+it)|"  # cookies, a selection
    r"(?:ara|search|filtre\w*|filter\w*|s[ıi]rala\w*|sort\w*|listele|hesapla|calculate|[çc]evir|translate|yenile|refresh|kopyala|copy|kes|cut|"
    r"yap[ıi][şs]t[ıi]r|paste|d[üu]zenle|edit|geni[şs]let|expand|daralt|collapse|yard[ıi]m|help)(?:\s+(?:et|yap))?)\s*[.…▾▼⌄›»×✕]*\s*")
# The next page of a form. The text goes to the site but nothing is finished; personal data is another matter.
_NEXT_STEP_RE = re.compile(r"(?i)\s*(?:ileri|sonraki(?:\s+(?:ad[ıi]m|sayfa))?|devam(?:\s+et)?|next(?:\s+(?:step|page))?|continue)\s*[.…›»>→]*\s*")


def _plain(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(ch)).replace("ı", "i")


def _one_letter_off(a: str, b: str) -> bool:
    """The reader dropped or added one letter; "Edit" is not a misread "Credit"."""
    long, short = sorted((_plain(a), _plain(b)), key=len, reverse=True)
    return long == short or len(long) == len(short) + 1 and any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def effect_of(seen: dict[str, Any], *names: Any) -> Effect:
    """`seen`: what the host itself read of the control and the page. `names`: what the caller says it presses."""
    button = seen.get("button")
    label = visible_text(button if isinstance(button, str) and button else seen.get("label")).strip()
    # The caller's own word for it proves nothing, except where the reader dropped a letter of that very name.
    alike = next((n for n in (visible_text(n).strip() for n in names) if n and _one_letter_off(n, label)), "")
    holds = bool(seen.get("typed") or seen.get("typed_before"))
    carries = "personal" if holds and seen.get("personal") else "text" if holds else ""
    known = any(n and (_ON_THE_PAGE_RE.fullmatch(n) or (carries != "personal" and _NEXT_STEP_RE.fullmatch(n))) for n in (label, alike))
    return Effect(label, bool(carries and button and not seen.get("local")), known, carries)


# What a Turkish verb takes when somebody asks for it: "gönder|ip", "tamamla|r mısın", "ilet|ir misin". Never "ilet|işim".
_VERB_ENDING = (r"(?:y?[iu](?:p|n(?:[iu]z)?|ver\w*|r|yor\w*)|[ae]?r|s[ae]n\w*|y?[ae](?:bil\w*|lim|rak)|y?[ae]ca[kg]\w*|y?ece[kg]\w*|"
                r"m[ae](?:k|n(?:i|iz\w*)?|si\w*|yi|li\w*)|[td]?[iu]r\w*|s)?")
_FILLER_RE = re.compile(r"degisiklik\w*|form\w*|hepsi\w*|tumu\w*|changes?|all|and|the|now|simdi|ve")


_THEN_LEAVE_RE = re.compile(r"(?<=\w)\s+(?:ve|and)\s+(?:kapat|cik|close|exit|devam(?:\s+et)?|continue)$")
_SAME_WORD = {"save": "kaydet", "apply": "uygula", "kaydet": "save", "uygula": "apply"}
_DRAFT_RE = re.compile(r"(?<!\w)(?:taslak|taslag|draft)")
# Somebody who asks to write a comment has not yet asked to post it: these verbs name the writing itself.
_COMPOSING_RE = re.compile(r"(?:ekle|yaz|olustur|ac|hazirla|add|create|write|compose|comment|reply|cevapla|yanitla)$")
_POST_RE = re.compile(r"(?<!\w)(?:konu|yorum|gonderi|ileti|mesaj|cevab|cevap|yanit|post|comment|repl(?:y|ies)|topic|thread|message|tweet)")


def asked_for(name: str, instruction: str) -> bool:
    """The owner named this very button or its work ("kaydet" for “Değişiklikleri kaydet”), and did not forbid it."""
    said, called = _plain(visible_text(instruction)), _THEN_LEAVE_RE.sub("", _plain(name).strip())
    if _DRAFT_RE.search(said) and not _DRAFT_RE.search(called) and not re.search(r"(?:kaydet|save)$", called):
        return False
    if _COMPOSING_RE.search(called) and _POST_RE.search(f"{called} {said}"):
        from .policy import user_explicitly_authorized_social_action
        return user_explicitly_authorized_social_action(instruction, "desktop.click", {"purpose": name})
    return _named_in(called, said, instruction) or any(
        _named_in(re.sub(rf"\b{a}\b", b, called), said, instruction) for a, b in _SAME_WORD.items() if re.search(rf"\b{a}\b", called))


def _named_in(called: str, said: str, instruction: str) -> bool:
    words = re.findall(r"[^\W\d_]{3,}", called)
    if not words or social_ban(instruction):
        return False
    if words and words[0] in ("save", "apply", "kaydet", "uygula"):
        words = [*words[1:], words[0]]
    *others, last = words  # in Turkish and on most buttons of two words the verb stands last
    root = re.sub(r"(?<=\w{4})[iu]n(?:[iu]z)?$", "", last)  # "Gönderin"
    root = re.escape(root[:-1]) + {"t": "[td]", "k": "[kg]"}.get(root[-1], re.escape(root[-1]))
    if re.search(rf"(?<!\w){root}\w{{0,3}}?m[ae](?:d[ae]n|yin\w*|sin)?(?!\w)", said) or re.search(
            rf"(?:don'?t|do\s+not|never|without)\s+(?:\w+\s+){{0,2}}?{root}", said):
        return False
    return bool(re.search(rf"(?<!\w)(?:{root}{_VERB_ENDING}|{re.escape(last)})(?!\w)", said)) and all(
        re.search(rf"(?<!\w){re.escape(w[:max(3, len(w) - 2)])}", said) for w in others if not _FILLER_RE.fullmatch(w))


def press_boundary(params: dict[str, Any], seen: dict[str, Any] | None, instruction: str = "", history: str = "") -> Boundary | None:
    """Why the owner must confirm this press, or None. `params`: as the caller describes it; `seen`: as the host read it."""
    seen, whole = seen or {}, history or instruction
    names = [params.get(k) for k in ("target_text", "name", "purpose") if params.get(k)]
    if seen:
        found = _seen_boundary({**seen, "named": names[0] if names else ""}, instruction)
        if found is not None:
            return found
    found = _pressed_boundary(params, seen, whole)
    if found is not None:
        return found
    effect = effect_of(seen, *names)
    if effect.free or asked_for(effect.name, instruction):
        return None
    what = "yazdığım kişisel bilgiyi" if effect.carries == "personal" else "sayfaya yazdığımı"
    return Boundary("hand_over", f"“{effect.name[:60] or 'Bu düğme'}” düğmesinin ne yaptığı belli değil; {what} gönderebilir. Basayım mı?")


def other_button(seen: dict[str, Any], judged: str) -> bool:
    """What stands there now is not the button that was judged under this name."""
    real = visible_text(seen.get("button") if isinstance(seen.get("button"), str) and seen.get("button") else seen.get("label")).strip()
    then = press_boundary({}, {**seen, "label": judged, "unreadable": False, **({"button": judged} if seen.get("button") else {})})
    now = press_boundary({}, seen)
    return then is None or now is not None and then.kind != now.kind or bool(real) and len(real.split()) != len(judged.split())
