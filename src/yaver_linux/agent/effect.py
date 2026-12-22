"""What pressing something does to the world: the one judgement that every way of pressing goes through.

A click by the model, a learned way, a key, the accessibility tree, a browser element and a step inside a batch all end in
`press_boundary`. The names in `boundaries` are only the first evidence: they recognise buttons that say what they do. Everything else
is judged by the situation. On a page that holds what Yaver wrote, a button can hand that text over whatever it is called, in any
language. So there the question is turned round: a button is free when it is known to be harmless or when the owner asked for it by name;
otherwise the owner is asked. A gap in the harmless names costs one question, never a message sent by mistake."""
from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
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
    r"(?i)\s*(?:[BIUSx]|[\d\s.,:/%+\-×✕…]+|"
    r"(?:[öo]n\s?izle(?:me)?|pre-?view|g[öo]ster|gizle|show|hide|(?:daha\s+)?(?:fazla|more)(?:\s+\w+)?|details?|ayr[ıi]nt[ıi]\w*|men[üu]|men[üu]y[üu]\s+a[çc])(?:\s+(?:g[öo]ster|et|yap))?|"
    r"(?:iptal(?:\s+et)?|vazge[çc]|cancel|kapat|close|dismiss|geri(?:\s+(?:al|d[öo]n))?|back|undo|redo|yinele|hay[ıi]r|no|[öo]nceki|previous)|"
    r"(?:kal[ıi]n|italik|alt[ıi]\s+[çc]izili|bold|italic|underline|code|kod|quote|al[ıi]nt[ıi]\w*|liste|list|table|tablo|heading|emoji|gif|spoiler|link|ba[ğg]lant[ıi]\w*|format\w*|bi[çc]im\w*)(?:\s+ekle)?|"
    r"(?:(?:dosya|g[öo]rsel|resim|foto[ğg]raf|medya|etiket|sat[ıi]r|alan|file|image|photo|media|tag|row|field)\w*\s+(?:ekle|se[çc]|add|y[üu]kle)|"
    r"(?:add|choose|select|attach|insert)\s+(?:an?\s+)?\w+|attach|browse|g[öo]z\s?at|dosya\s+se[çc]\w*|se[çc]|select|choose)|"
    r"(?:ara|search|filtre\w*|filter\w*|s[ıi]rala\w*|sort\w*|listele|hesapla|calculate|[çc]evir|translate|yenile|refresh|kopyala|copy|kes|cut|"
    r"yap[ıi][şs]t[ıi]r|paste|d[üu]zenle|edit|geni[şs]let|expand|daralt|collapse|yard[ıi]m|help)(?:\s+(?:et|yap))?)\s*[.…▾▼⌄›»×✕]*\s*")
# The next page of a form. The text goes to the site but nothing is finished; personal data is another matter.
_NEXT_STEP_RE = re.compile(r"(?i)\s*(?:ileri|sonraki(?:\s+(?:ad[ıi]m|sayfa))?|devam(?:\s+et)?|next(?:\s+(?:step|page))?|continue)\s*[.…›»>→]*\s*")


def _plain(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(ch)).replace("ı", "i")


def effect_of(seen: dict[str, Any], *names: Any) -> Effect:
    """`seen`: what the host itself read of the control and the page. `names`: what the caller says it presses."""
    button = seen.get("button")
    label = visible_text(button if isinstance(button, str) and button else seen.get("label")).strip()
    # The caller's own word for it proves nothing, except where the reader dropped a letter of that very name.
    alike = next((n for n in (visible_text(n).strip() for n in names) if n and SequenceMatcher(None, _plain(n), _plain(label)).ratio() > .75), "")
    holds = bool(seen.get("typed") or seen.get("typed_before"))
    carries = "personal" if holds and seen.get("personal") else "text" if holds else ""
    known = any(n and (_ON_THE_PAGE_RE.fullmatch(n) or (carries != "personal" and _NEXT_STEP_RE.fullmatch(n))) for n in (label, alike))
    return Effect(label, bool(carries and button and not seen.get("local")), known, carries)


def asked_for(name: str, instruction: str) -> bool:
    """The owner named this very button or its work ("kaydet" for “Değişiklikleri kaydet”), and did not forbid it."""
    said = visible_text(instruction).casefold()
    stems = [w[:max(4, len(w) - 2)] for w in re.findall(r"[^\W\d_]{4,}", name.casefold())]
    if not stems or social_ban(instruction):
        return False
    last = stems[-1]  # in Turkish and on most buttons of two words the verb stands last; every word has to be the owner's
    if re.search(rf"(?<!\w){re.escape(last)}\w{{0,3}}?m[ae](?:d[ae]n|y[ıi]n\w*|s[ıi]n)?(?!\w)", said) or re.search(
            rf"(?:don'?t|do\s+not|never|without)\s+(?:\w+\s+){{0,2}}?{re.escape(last)}", said):
        return False
    return all(re.search(rf"(?<!\w){re.escape(stem)}", said) for stem in stems)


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
