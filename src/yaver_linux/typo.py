"""Shared Turkish-aware typo tolerance helper (stdlib only, no model calls).

Single source of truth for:
- Turkish letter folding (ç/c, ğ/g, ı/i, ö/o, ş/s, ü/u) and suffix stripping
- Damerau-Levenshtein distance (adjacent transposition counts as 1)
- Length-based edit distance budget: <=3 -> 0, 4-7 -> 1, 8+ -> 2
- App name matching (auto-apply only for a single clear best candidate)
- Package name matching (never auto-apply; suggestion card only)
- Action verb matching (destructive verbs like kaldır/sil limited to max distance 1)
- File name checking (never auto-apply on delete/move/overwrite; ask if close match exists)
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import unicodedata
from typing import Any, Iterable, Sequence

from . import _native

TR_CHAR_MAP = str.maketrans({
    'I': 'i',
    'İ': 'i',
    'ı': 'i',
    'ç': 'c',
    'Ç': 'c',
    'ğ': 'g',
    'Ğ': 'g',
    'ö': 'o',
    'Ö': 'o',
    'ş': 's',
    'Ş': 's',
    'ü': 'u',
    'Ü': 'u',
})

# Turkish possessive/accusative/dative/plural suffixes ordered longest-first.
# Applied after fold_tr() so ASCII equivalents cover all vowel harmonies.
_TR_SUFFIXES: tuple[str, ...] = (
    'sini', 'sunu',
    'ini', 'unu',
    'leri', 'lari',
    'si', 'su',
    'yi', 'yu',
    'ni', 'nu',
    'ye', 'ya',
    'in', 'un',
    'i', 'u',
    'e', 'a',
)

_APOS_SUFFIX_RE = re.compile(
    r"^(.+?)['’](?:sini|sunu|ini|unu|leri|lari|yi|yu|ni|nu|ye|ya|de|da|te|ta|den|dan|ten|tan|in|un|i|u|e|a)$"
)
_PUNCT_RE = re.compile(r"[,.;:!?\"“”`()\[\]{}]+")
_WORD_SPLIT_RE = re.compile(r"[\s._-]+")

DESTRUCTIVE_VERBS = frozenset({'kaldir', 'sil'})


def _split_words(value: str) -> list[str]:
    """Split a folded string on whitespace, hyphen, dot, or underscore."""
    return [w for w in _WORD_SPLIT_RE.split(fold_tr(value)) if w]


def fold_tr(value: str) -> str:
    """Lowercase and fold Turkish diacritics to ASCII equivalents."""
    raw = str(value or '')
    if not raw:
        return ''
    if _native.is_available() and (raw.isascii() or unicodedata.is_normalized('NFKC', raw)):
        native_folded = _native.fold_tr(raw)
        if native_folded is not None:
            return native_folded
    text = unicodedata.normalize('NFKC', raw)
    text = text.translate(TR_CHAR_MAP).casefold().replace('i\u0307', 'i')
    text = text.replace('ı', 'i').replace('’', "'")
    text = _PUNCT_RE.sub(' ', text)
    return ' '.join(text.split())


def max_edit_distance(length: int) -> int:
    """Allowed Damerau-Levenshtein distance for a normalized token length.

    - 3 chars and shorter: 0 (no typo correction)
    - 4 to 7 chars: 1
    - 8+ chars: 2
    """
    if length <= 3:
        return 0
    if length <= 7:
        return 1
    return 2


def damerau_levenshtein(a: str, b: str, *, limit: int | None = None) -> int:
    """Compute optimal string alignment (Damerau-Levenshtein) distance.

    Adjacent character transpositions count as a single edit (cost 1).
    """
    if a == b:
        return 0
    if _native.is_available():
        native_dist = _native.damerau_levenshtein(a, b, limit=limit)
        if native_dist is not None:
            return native_dist
    la, lb = len(a), len(b)
    if la == 0:
        return lb
    if lb == 0:
        return la
    if limit is not None and abs(la - lb) > limit:
        return limit + 1

    # Full OSA matrix is fast for short app/package/verb names.
    prev2: list[int] | None = None
    prev1 = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        ca = a[i - 1]
        row_min = cur[0]
        for j in range(1, lb + 1):
            cb = b[j - 1]
            cost = 0 if ca == cb else 1
            val = min(
                prev1[j] + 1,          # deletion
                cur[j - 1] + 1,        # insertion
                prev1[j - 1] + cost,   # substitution
            )
            if (
                i > 1
                and j > 1
                and ca == b[j - 2]
                and a[i - 2] == cb
                and prev2 is not None
            ):
                trans = prev2[j - 2] + 1  # adjacent transposition
                if trans < val:
                    val = trans
            cur[j] = val
            if val < row_min:
                row_min = val
        if limit is not None and row_min > limit:
            return limit + 1
        prev2 = prev1
        prev1 = cur
    return prev1[lb]


def strip_tr_suffixes(value: str) -> set[str]:
    """Return normalized base form plus Turkish suffix-stripped stems."""
    folded = fold_tr(value).removesuffix('.desktop').strip()
    if not folded:
        return set()
    forms: set[str] = {folded}
    apos = _APOS_SUFFIX_RE.fullmatch(folded)
    if apos:
        stem = apos.group(1).strip()
        if stem:
            forms.add(stem)
        return forms

    # Strip suffixes from the entire string (which affects the final word).
    words = folded.split()
    last = words[-1]
    prefix = ' '.join(words[:-1])

    def _add(stem_last: str) -> None:
        if len(stem_last) >= 3 or (prefix and len(stem_last) >= 2):
            forms.add(f'{prefix} {stem_last}' if prefix else stem_last)

    for suffix in _TR_SUFFIXES:
        if last.endswith(suffix) and len(last) > len(suffix) + 1:
            stem_last = last[:-len(suffix)]
            _add(stem_last)
            # Handle double-suffix chains like "makinesi-ni" -> "makine-si" -> "makine"
            if suffix in ('i', 'u', 'ni', 'nu'):
                for inner in ('si', 'su', 's'):
                    if stem_last.endswith(inner) and len(stem_last) > len(inner) + 2:
                        _add(stem_last[:-len(inner)])
    return forms


def name_forms(value: str) -> set[str]:
    """Return folded/stripped comparison forms for a name or alias."""
    return strip_tr_suffixes(value)


def _compact(value: str) -> str:
    return value.replace(' ', '').replace('-', '').replace('_', '')


def _effective_distance(query_forms: set[str], alias_forms: set[str]) -> tuple[int, int, int]:
    """Return best (distance, effective_length_neg, exact_flag) across form pairs.

    exact_flag is 0 for exact match, 1 for fuzzy match.
    """
    common = query_forms & alias_forms
    if common:
        best_len = max(len(_compact(c)) for c in common)
        if best_len > 0:
            return (0, -best_len, 0)
    if _native.is_available() and len(query_forms) * len(alias_forms) >= 4:
        native_res = _native.effective_distance(query_forms, alias_forms)
        if native_res is not None:
            return native_res
    best_dist = 999
    best_len = 0
    for q in query_forms:
        q_c = _compact(q)
        if not q_c:
            continue
        for a in alias_forms:
            a_c = _compact(a)
            if not a_c:
                continue
            if q == a or q_c == a_c:
                return (0, -len(a_c), 0)
            eff_len = min(len(q_c), len(a_c))
            budget = max_edit_distance(eff_len)
            if budget <= 0:
                continue
            # Check raw form distance and compact form distance; take minimum.
            d = damerau_levenshtein(q, a, limit=budget)
            dc = damerau_levenshtein(q_c, a_c, limit=budget) if (q != q_c or a != a_c) else d
            best_pair = d if d < dc else dc
            if best_pair <= budget:
                if best_pair < best_dist or (best_pair == best_dist and eff_len > best_len):
                    best_dist = best_pair
                    best_len = eff_len
    return (best_dist, -best_len, 1)


@dataclass(frozen=True)
class TypoMatch:
    """One ranked candidate match."""
    key: str
    item: Any
    distance: int
    matched_alias: str
    score_len: int


@dataclass(frozen=True)
class TypoMatchResult:
    """Outcome of shared typo-tolerant candidate matching."""
    status: str  # 'exact' | 'single' | 'ambiguous' | 'none'
    best: Any = None
    candidates: tuple[TypoMatch, ...] = field(default_factory=tuple)
    distance: int = -1
    corrected: bool = False
    auto_apply: bool = False


def match_candidates(
    query: str,
    candidates: Iterable[tuple[str, Any, Sequence[str]]],
    *,
    max_suggestions: int = 3,
    allow_fuzzy: bool = True,
    auto_apply_fuzzy: bool = True,
    allow_prefix: bool = False,
) -> TypoMatchResult:
    """Match a user query against candidates (key, item, aliases).

    Decision rules:
    - Exact match on folded/suffix-stripped form takes strict priority.
    - If allow_prefix is True, leading whole-word prefix match (separators:
      space, hyphen, dot, underscore) runs next: 1 match -> single/exact,
      2+ matches -> ambiguous (capped at max_suggestions).
    - If still no match and allow_fuzzy is True, use Damerau-Levenshtein with
      budget: <=3 chars -> 0, 4-7 chars -> 1, 8+ chars -> 2 (also checking
      leading whole words when allow_prefix is True, e.g. 'fierfox' -> 'Firefox ESR').
    - A single fuzzy winner (unique candidate, or strictly lower distance than
      runner-up) returns status='single' (auto_apply=auto_apply_fuzzy).
    - Two or more tied best candidates return status='ambiguous' with at most
      `max_suggestions` (default 3) choices and auto_apply=False.
    - No candidates within budget returns status='none'.
    """
    q_forms = name_forms(query)
    if not q_forms:
        return TypoMatchResult(status='none')

    q_exact_raw = fold_tr(query).removesuffix('.desktop').strip()
    exact_hits: list[TypoMatch] = []
    prefix_hits: list[TypoMatch] = []
    fuzzy_hits: list[TypoMatch] = []
    seen_exact: set[str] = set()
    seen_prefix: set[str] = set()

    q_word_sets = [_split_words(f) for f in q_forms if _split_words(f)]
    q_word_sets.sort(key=len, reverse=True)

    for key, item, aliases in candidates:
        alias_list = [str(a) for a in aliases if a and str(a).strip()]
        if not alias_list:
            continue
        best_pair = (999, 0, 1)
        best_alias = alias_list[0]
        raw_exact = False
        prefix_matched = False
        prefix_alias = alias_list[0]
        prefix_len = 0
        for alias in alias_list:
            a_raw = fold_tr(alias).removesuffix('.desktop').strip()
            if a_raw == q_exact_raw or _compact(a_raw) == _compact(q_exact_raw):
                best_pair = (0, -len(_compact(a_raw)), 0)
                best_alias = alias
                raw_exact = True
                break
            a_forms = name_forms(alias)
            pair = _effective_distance(q_forms, a_forms)
            if pair < best_pair:
                best_pair = pair
                best_alias = alias
            if allow_prefix:
                a_words = _split_words(alias.removesuffix('.desktop'))
                if len(a_words) >= 2:
                    for q_words in q_word_sets:
                        qn = len(q_words)
                        if 1 <= qn < len(a_words) and a_words[:qn] == q_words:
                            # Whole-word leading prefix match (e.g. 'firefox' in 'Firefox ESR' / 'firefox-esr')
                            plen = len(''.join(q_words))
                            if not prefix_matched or plen > prefix_len:
                                prefix_matched = True
                                prefix_alias = alias
                                prefix_len = plen
                            break
                        if allow_fuzzy and 1 <= qn < len(a_words):
                            # Distinctive leading word(s) with typo (e.g. 'fierfox' in 'Firefox ESR')
                            head_q = ' '.join(q_words)
                            head_a = ' '.join(a_words[:qn])
                            hq_c = _compact(head_q)
                            ha_c = _compact(head_a)
                            eff_len = min(len(hq_c), len(ha_c))
                            budget = max_edit_distance(eff_len)
                            if budget > 0:
                                d = damerau_levenshtein(hq_c, ha_c, limit=budget)
                                if 0 < d <= budget:
                                    fpair = (d, -eff_len, 1)
                                    if fpair < best_pair:
                                        best_pair = fpair
                                        best_alias = alias

        dist, neg_len, is_fuzzy = best_pair
        if dist == 0 and is_fuzzy == 0:
            if key not in seen_exact:
                seen_exact.add(key)
                exact_hits.append(TypoMatch(key=key, item=item, distance=0, matched_alias=best_alias, score_len=-neg_len + (1 if raw_exact else 0)))
        elif allow_prefix and prefix_matched:
            if key not in seen_prefix:
                seen_prefix.add(key)
                prefix_hits.append(TypoMatch(key=key, item=item, distance=0, matched_alias=prefix_alias, score_len=prefix_len))
        elif allow_fuzzy and dist < 999 and dist > 0:
            fuzzy_hits.append(TypoMatch(key=key, item=item, distance=dist, matched_alias=best_alias, score_len=-neg_len))

    if exact_hits:
        exact_hits.sort(key=lambda m: (-m.score_len, m.key))
        if len(exact_hits) == 1:
            top = exact_hits[0]
            return TypoMatchResult(
                status='exact',
                best=top.item,
                candidates=(top,),
                distance=0,
                corrected=False,
                auto_apply=True,
            )
        # Multiple exact matches (e.g. generic role like "browser" or duplicate display names)
        return TypoMatchResult(
            status='ambiguous',
            best=None,
            candidates=tuple(exact_hits[:max_suggestions]),
            distance=0,
            corrected=False,
            auto_apply=False,
        )

    if prefix_hits:
        prefix_hits.sort(key=lambda m: (-m.score_len, m.key))
        if len(prefix_hits) == 1:
            top = prefix_hits[0]
            return TypoMatchResult(
                status='exact',
                best=top.item,
                candidates=(top,),
                distance=0,
                corrected=False,
                auto_apply=True,
            )
        return TypoMatchResult(
            status='ambiguous',
            best=None,
            candidates=tuple(prefix_hits[:max_suggestions]),
            distance=0,
            corrected=False,
            auto_apply=False,
        )

    if not fuzzy_hits:
        return TypoMatchResult(status='none')

    fuzzy_hits.sort(key=lambda m: (m.distance, -m.score_len, m.key))
    # Deduplicate by key preserving best rank
    dedup: list[TypoMatch] = []
    seen_keys: set[str] = set()
    for hit in fuzzy_hits:
        if hit.key in seen_keys:
            continue
        seen_keys.add(hit.key)
        dedup.append(hit)

    if len(dedup) == 1 or dedup[0].distance < dedup[1].distance:
        top = dedup[0]
        return TypoMatchResult(
            status='single',
            best=top.item,
            candidates=tuple(dedup[:max_suggestions]),
            distance=top.distance,
            corrected=True,
            auto_apply=bool(auto_apply_fuzzy),
        )

    return TypoMatchResult(
        status='ambiguous',
        best=None,
        candidates=tuple(dedup[:max_suggestions]),
        distance=dedup[0].distance,
        corrected=True,
        auto_apply=False,
    )


# Canonical action verbs mapped to (canonical_label, folded_forms, is_destructive)
_ACTION_VERB_DEFS: tuple[tuple[str, tuple[str, ...], bool], ...] = (
    ('aç', ('ac', 'acsana', 'acarmisin', 'acabilir misin', 'acar misin', 'acabilirmisin'), False),
    ('başlat', ('baslat', 'baslatsana', 'baslatir misin', 'baslatirmisin'), False),
    ('çalıştır', ('calistir', 'calistirsana', 'calistirir misin', 'calistirirmisin'), False),
    ('kapat', ('kapat', 'kapatsana', 'kapatir misin', 'kapatirmisin'), False),
    ('kur', ('kur', 'kursana', 'yukle', 'yuklesene', 'indir', 'indirsene'), False),
    ('kaldır', ('kaldir', 'kaldirsana'), True),
    ('sil', ('sil', 'silsene'), True),
)


def _collapse_repeated_tail(word: str) -> str:
    """Collapse repeated trailing characters (e.g. 'acc' -> 'ac', 'kapatt' -> 'kapat')."""
    if len(word) >= 2 and word[-1] == word[-2]:
        ch = word[-1]
        return word.rstrip(ch) + ch
    return word


def match_action_verb(raw_verb: str, *, allowed: Iterable[str] | None = None) -> str | None:
    """Match a Turkish action verb tolerating common typos.

    Safety rules:
    - Multi-word polite forms (e.g. 'açar mısın', 'kapatır mısın') match ONLY
      exactly after Turkish folding so unrelated questions ('yazar mısın',
      'okur musun') never trigger an action.
    - Repeated trailing letter typos on non-destructive verbs ('açç', 'kapatt')
      are accepted.
    - Destructive verbs ('kaldır', 'sil') only accept at most 1 edit distance
      (and short <=3 char verbs like 'sil', 'kur', 'ac' require exact folded match).
    """
    folded = fold_tr(raw_verb)
    if not folded:
        return None
    compact = _compact(folded)
    is_multi_word = ' ' in folded
    allowed_set = set(allowed) if allowed is not None else None

    # First pass: exact folded match (covers "ac", "acsana", "kur", "sil", "kapat", "kaldir", "açar mısın")
    for canonical, forms, _destructive in _ACTION_VERB_DEFS:
        if allowed_set is not None and canonical not in allowed_set:
            continue
        for form in forms:
            if folded == form or compact == _compact(form):
                return canonical

    # Never fuzzy-match multi-word polite questions (prevents "yazar mısın" -> "açar mısın").
    if is_multi_word:
        return None

    # Second pass: repeated trailing letter on non-destructive single-word verbs (e.g. "açç" -> "ac")
    collapsed = _collapse_repeated_tail(compact)
    if collapsed != compact:
        for canonical, forms, destructive in _ACTION_VERB_DEFS:
            if destructive:
                continue
            if allowed_set is not None and canonical not in allowed_set:
                continue
            if collapsed in {_compact(f) for f in forms}:
                return canonical

    # Third pass: fuzzy Damerau-Levenshtein match on single-word forms only
    best_dist = 999
    best_verbs: set[str] = set()
    for canonical, forms, destructive in _ACTION_VERB_DEFS:
        if allowed_set is not None and canonical not in allowed_set:
            continue
        for form in forms:
            if ' ' in form:
                continue
            form_c = _compact(form)
            eff_len = min(len(compact), len(form_c))
            budget = max_edit_distance(eff_len)
            if destructive and budget > 1:
                budget = 1
            if budget <= 0:
                continue
            d = damerau_levenshtein(compact, form_c, limit=budget)
            if d <= budget:
                if d < best_dist:
                    best_dist = d
                    best_verbs = {canonical}
                elif d == best_dist:
                    best_verbs.add(canonical)

    if len(best_verbs) == 1:
        return next(iter(best_verbs))
    return None


def match_destructive_verb_suggestion(raw_verb: str) -> str | None:
    """Return 'sil' or 'kaldır' when a single-word verb is a 1-edit typo (e.g. 'sli' -> 'sil').

    Used ONLY to surface a 'Şunu mu demek istedin?' suggestion card — NEVER to execute.
    """
    folded = fold_tr(raw_verb)
    if not folded or ' ' in folded:
        return None
    compact = _compact(folded)
    for canonical in ('sil', 'kaldır'):
        target = 'sil' if canonical == 'sil' else 'kaldir'
        if compact == target:
            return None  # exact match is handled by normal path
        if len(compact) >= 3 and damerau_levenshtein(compact, target, limit=1) == 1:
            return canonical
    return None


def split_destructive_verb_suggestion(text: str) -> tuple[str, str] | None:
    """If '<target> <typo_of_sil_or_kaldir>' matches, return (target, canonical_verb)."""
    cleaned = str(text or '').strip().strip('.!? ,').replace('’', "'")
    cleaned = re.sub(r'\s+l[üu]tfen$', '', cleaned, flags=re.I).strip()
    parts = cleaned.split()
    if len(parts) < 2:
        return None
    sugg = match_destructive_verb_suggestion(parts[-1])
    if sugg is None:
        return None
    return (' '.join(parts[:-1]).strip(), sugg)


def split_trailing_action_verb(
    text: str,
    *,
    allowed: Iterable[str] | None = None,
) -> tuple[str, str] | None:
    """Split '<target> <verb>' where <verb> may contain a typo.

    Returns (target_text, canonical_verb) or None.
    """
    cleaned = str(text or '').strip().strip('.!? ,').replace('’', "'")
    if not cleaned:
        return None
    # Strip optional trailing "lütfen"
    cleaned = re.sub(r'\s+l[üu]tfen$', '', cleaned, flags=re.I).strip()
    parts = cleaned.split()
    if len(parts) < 2:
        return None
    # Try two-word verb first (e.g. "açar mısın", "kapatır mısın", "açabilir misin")
    if len(parts) >= 3:
        tail2 = ' '.join(parts[-2:])
        verb2 = match_action_verb(tail2, allowed=allowed)
        if verb2 is not None:
            return (' '.join(parts[:-2]).strip(), verb2)
    tail1 = parts[-1]
    verb1 = match_action_verb(tail1, allowed=allowed)
    if verb1 is not None:
        return (' '.join(parts[:-1]).strip(), verb1)
    return None


def check_file_name_candidates(requested_name: str, existing_names: Sequence[str], *, max_suggestions: int = 3) -> TypoMatchResult:
    """Check file names for delete/move/overwrite operations.

    SAFETY INVARIANT: fuzzy correction is NEVER auto-applied to file names.
    Exact match returns auto_apply=True; close matches return auto_apply=False
    so the caller must ask the user before touching any file.
    """
    cands = [(name, name, (name,)) for name in existing_names if name]
    return match_candidates(
        requested_name,
        cands,
        max_suggestions=max_suggestions,
        allow_fuzzy=True,
        auto_apply_fuzzy=False,
    )
