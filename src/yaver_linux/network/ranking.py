"""General evidence ranking and Reciprocal Rank Fusion (RRF) for Yaver research.

Replaces brittle keyword/order heuristics with a principled, zero-dependency
lexical + structural ranking model:
- Okapi BM25 over folded Turkish/English tokens with field weighting
  (title > URL slug > snippet/text) and entity-token coverage.
- General source authority classes (official/docs > independent technical >
  community/forum > generic > retail/social/unfetchable redirect).
- Technical compatibility & accessibility guards (penalizes google.com/goto
  redirects, retail storefronts, and social video traps on technical queries).
- Proportional recency scoring when freshness is requested without letting
  irrelevant fresh posts outrank exact authoritative documentation.
- Reciprocal Rank Fusion (`rrf_merge`) across multi-query or multi-provider sets.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
import re
import unicodedata
from typing import Any
from urllib.parse import unquote, urlsplit

from ..presentation import canonical_source_url


def _fold(value: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", str(value or "").casefold().replace("ı", "i"))
        if not unicodedata.combining(c)
    )


_STOPWORDS = frozenset({
    # Turkish common & non-entity query words (including "guvenli", "nasil", "yontemi"!)
    "acaba", "ama", "ancak", "arastir", "arasinda", "arasindaki", "ayrica", "bak", "bana",
    "baska", "benim", "bi", "bir", "bu", "cok", "da", "daha", "de", "degil", "diye",
    "dogru", "en", "fark", "farki", "gibi", "gore", "guvenli", "hangi", "hangisi",
    "hakkinda", "icin", "ile", "iyi", "kac", "kadar", "ki", "mi", "mu", "nasil", "ne",
    "neden", "nedir", "neler", "nerede", "nicin", "niye", "olan", "olarak", "olur",
    "oluyor", "oner", "onerir", "peki", "sadece", "sen", "sey", "seyler", "simdi",
    "sonra", "su", "teshis", "uzerinde", "var", "ve", "veya", "ya", "yani", "yap",
    "yapilir", "yok", "yontemi", "yontem", "cozum", "cozumu", "cozulur",
    # English common stopwords
    "a", "about", "an", "and", "are", "as", "at", "be", "best", "by", "can", "do",
    "for", "from", "guide", "how", "in", "is", "it", "latest", "of", "on", "or",
    "safe", "the", "this", "to", "what", "when", "where", "which", "who", "why", "with",
})

_UNFETCHABLE_REDIRECT_HOSTS = frozenset({
    "google.com", "www.google.com", "news.google.com",
})

_LOW_VALUE_SOCIAL_HOSTS = frozenset({
    "instagram.com", "facebook.com", "fb.watch", "tiktok.com", "pinterest.com",
    "x.com", "twitter.com", "linkedin.com",
})

_DIRECT_SELLER_HOSTS = frozenset({
    "hepsiburada.com", "trendyol.com", "n11.com", "amazon.com", "amazon.com.tr",
    "vatanbilgisayar.com", "incehesap.com", "itopya.com", "sinerji.gen.tr",
    "gaming.gen.tr", "teknosa.com", "mediamarkt.com.tr", "ebay.com", "newegg.com",
    "bestbuy.com", "walmart.com", "aliexpress.com", "apple.com", "samsung.com",
})

_PRICE_AGGREGATOR_HOSTS = frozenset({
    "akakce.com", "cimri.com", "epey.com",
})

_RETAIL_HOSTS = _DIRECT_SELLER_HOSTS | _PRICE_AGGREGATOR_HOSTS

_PRODUCT_URL_PATH_RE = re.compile(r"(?i)(?:-p-[a-z0-9]+|/dp/[a-z0-9]+|/p/[^/]+|/urun/|/product/|/pd/)")

_AUTHORITATIVE_TECH_HOSTS = frozenset({
    "wiki.archlinux.org", "man.archlinux.org", "archlinux.org",
    "wiki.cachyos.org", "cachyos.org",
    "docs.kernel.org", "kernel.org",
    "docs.python.org", "peps.python.org",
    "docs.kde.org", "kde.org", "invent.kde.org", "userbase.kde.org", "techbase.kde.org",
    "freedesktop.org", "gitlab.freedesktop.org", "wayland.freedesktop.org",
    "pipewire.org", "docs.pipewire.org", "docs.mesa3d.org", "mesa3d.org",
    "wiki.debian.org", "sources.debian.org", "packages.debian.org", "docs.fedoraproject.org", "wiki.gentoo.org", "help.ubuntu.com",
    "developer.mozilla.org", "doc.rust-lang.org", "docs.docker.com",
    "support.claude.com", "docs.anthropic.com", "support.google.com",
    "docs.cloud.google.com", "developers.google.com", "platform.openai.com",
    "help.openai.com", "learn.microsoft.com", "doc.qt.io",
})

_INDEPENDENT_TECH_REVIEW_HOSTS = frozenset({
    "phoronix.com", "lwn.net", "tomshardware.com", "techspot.com", "techpowerup.com",
    "notebookcheck.net", "anandtech.com", "gamersnexus.net", "pcgamer.com",
    "arstechnica.com", "gamingonlinux.com", "artificialanalysis.ai", "tbench.ai",
})

_COMMUNITY_FORUM_HOSTS = frozenset({
    "bbs.archlinux.org", "discuss.cachyos.org", "discuss.kde.org",
    "stackoverflow.com", "superuser.com", "unix.stackexchange.com", "askubuntu.com",
    "serverfault.com", "github.com", "gitlab.com", "reddit.com", "old.reddit.com",
})


def tokenize(text: str, *, drop_stopwords: bool = True) -> list[str]:
    """Extract normalized alphanumeric tokens preserving technical identifiers."""
    folded = _fold(text)
    raw = re.findall(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", folded)
    out: list[str] = []
    for tok in raw:
        # Also split compound slug tokens so "pacman-restore" matches "pacman"
        parts = [tok]
        if any(ch in tok for ch in "._-"):
            parts.extend(p for p in re.split(r"[._-]+", tok) if p)
        for p in parts:
            if len(p) < 2:
                continue
            if drop_stopwords and p in _STOPWORDS:
                continue
            out.append(p)
    return out


def classify_source_authority(url: str, *, official_domains: tuple[str, ...] = ()) -> tuple[str, float]:
    """Classify a URL into a general authority tier and return (label, score_bonus).

    Uses general host patterns (docs.*, wiki.*, man.*, support.*, developer.*)
    plus known technical references rather than a closed fixed URL universe.
    """
    try:
        parsed = urlsplit(str(url or "").strip())
    except ValueError:
        return "invalid", -10.0
    host = (parsed.hostname or "").casefold().removeprefix("www.")
    path = (parsed.path or "").casefold()
    if not host:
        return "invalid", -10.0

    # Unfetchable Google redirect wrappers (recorded Serper failure mode!)
    if host in _UNFETCHABLE_REDIRECT_HOSTS and (path.startswith("/goto") or path.startswith("/url")):
        return "redirect_unfetchable", -12.0

    # Explicit official domains supplied for the active subject
    for dom in official_domains:
        d = str(dom or "").casefold().removeprefix("www.")
        if d and (host == d or host.endswith("." + d)):
            return "official", 3.2

    if host in _DIRECT_SELLER_HOSTS or any(host.endswith("." + r) for r in _DIRECT_SELLER_HOSTS):
        return "direct_seller", -3.5

    if host in _PRICE_AGGREGATOR_HOSTS or any(host.endswith("." + r) for r in _PRICE_AGGREGATOR_HOSTS):
        return "price_aggregator", -3.5

    if host in _LOW_VALUE_SOCIAL_HOSTS or any(host.endswith("." + s) for s in _LOW_VALUE_SOCIAL_HOSTS):
        return "social", -4.0

    if host in _AUTHORITATIVE_TECH_HOSTS:
        return "official_docs", 3.0

    if host.startswith(("docs.", "wiki.", "man.", "developer.", "developers.", "support.", "help.")):
        return "official_docs", 2.4

    if host.endswith((".gov", ".gov.tr", ".edu", ".edu.tr")):
        return "official_institution", 2.4

    if host in _INDEPENDENT_TECH_REVIEW_HOSTS:
        return "independent_tech", 2.0

    if host in _COMMUNITY_FORUM_HOSTS or host.startswith(("discuss.", "forum.", "forums.", "community.")):
        return "community_forum", 0.8

    if host == "doi.org":
        return "scholarly", 1.8

    if "/docs/" in path or "/documentation/" in path or "/manual/" in path or "/wiki/" in path:
        return "docs_path", 1.5

    return "general_web", 0.0


def _parse_age_days(published: str, now_utc: datetime | None = None) -> float | None:
    s = str(published or "").strip()
    if not s:
        return None
    now = now_utc or datetime.now(timezone.utc)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (now - dt.astimezone(timezone.utc)).total_seconds() / 86400.0)
    except ValueError:
        m = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", s)
        if m:
            try:
                dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)
                return max(0.0, (now - dt).total_seconds() / 86400.0)
            except ValueError:
                return None
    return None


def _token_matches(q_tok: str, doc_tokens: set[str]) -> bool:
    if q_tok in doc_tokens:
        return True
    if len(q_tok) >= 5:
        prefix = q_tok[:5]
        return any(len(dt) >= 5 and dt[:5] == prefix for dt in doc_tokens)
    return False


def score_and_rank_hits(
    query: str,
    hits: list[dict[str, Any]],
    *,
    recent: bool = False,
    official_domains: tuple[str, ...] = (),
    allow_retail: bool = False,
    allow_social: bool = False,
    query_expansion_terms: tuple[str, ...] = (),
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """Rank search hits using Okapi BM25 + entity coverage + authority + recency + accessibility.

    Returns a new list of hits ordered best-first, annotating each hit with
    `_rank_score`, `_authority_tier`, and `_bm25_score` for transparent diagnostics.
    """
    if not hits:
        return []

    q_tokens = tokenize(query, drop_stopwords=True)
    if query_expansion_terms:
        seen_q = set(q_tokens)
        for t in query_expansion_terms:
            ft = _fold(t)
            if len(ft) >= 2 and ft not in seen_q and ft not in _STOPWORDS:
                q_tokens.append(ft)
                seen_q.add(ft)
    unique_q = list(dict.fromkeys(q_tokens))

    # Build weighted field token lists per document for BM25
    docs_tokens: list[list[str]] = []
    docs_title_set: list[set[str]] = []
    docs_url_set: list[set[str]] = []
    docs_all_set: list[set[str]] = []

    for h in hits:
        title_t = tokenize(str(h.get("title") or ""), drop_stopwords=True)
        url_path = unquote(str(h.get("url") or ""))
        url_t = tokenize(url_path, drop_stopwords=True)
        body_t = tokenize(f"{h.get('snippet') or ''} {h.get('text') or ''}"[:2400], drop_stopwords=True)
        # Field weighting: title x3, url x2, body x1
        weighted = title_t * 3 + url_t * 2 + body_t
        docs_tokens.append(weighted)
        docs_title_set.append(set(title_t))
        docs_url_set.append(set(url_t))
        docs_all_set.append(set(title_t) | set(url_t) | set(body_t))

    n_docs = len(hits)
    avgdl = sum(len(d) for d in docs_tokens) / max(1, n_docs)
    k1 = 1.5
    b = 0.75

    # Document frequencies for IDF
    df: dict[str, int] = {}
    for qt in unique_q:
        df[qt] = sum(1 for dset in docs_all_set if _token_matches(qt, dset))

    # Entity tokens (digits, uppercase/tech terms, or long non-stop tokens)
    entity_tokens = [t for t in unique_q if any(ch.isdigit() for ch in t) or len(t) >= 4]

    scored: list[tuple[float, int, dict[str, Any]]] = []
    for idx, h in enumerate(hits):
        url = str(h.get("url") or "")
        tier, auth_bonus = classify_source_authority(url, official_domains=official_domains)
        if allow_retail and tier == "direct_seller":
            auth_bonus = 2.2 if _PRODUCT_URL_PATH_RE.search(url) else 1.4
        elif allow_retail and tier in ("price_aggregator", "retail"):
            auth_bonus = 0.4
        if allow_social and tier == "social":
            auth_bonus = 0.0

        # BM25 lexical score
        dl = len(docs_tokens[idx]) or 1
        tf_map: dict[str, int] = {}
        for tok in docs_tokens[idx]:
            tf_map[tok] = tf_map.get(tok, 0) + 1
        bm25 = 0.0
        for qt in unique_q:
            tf = tf_map.get(qt, 0)
            if tf == 0 and len(qt) >= 5:
                pref = qt[:5]
                tf = sum(cnt for tk, cnt in tf_map.items() if len(tk) >= 5 and tk[:5] == pref)
            if tf <= 0:
                continue
            idf = math.log(1.0 + (n_docs - df[qt] + 0.5) / (df[qt] + 0.5))
            bm25 += idf * ((tf * (k1 + 1.0)) / (tf + k1 * (1.0 - b + b * (dl / max(1.0, avgdl)))))

        # Entity coverage bonus (ensures exact subject match beats single-word coincidence!)
        ent_cov = 0.0
        if entity_tokens:
            matched_ent = sum(1 for et in entity_tokens if _token_matches(et, docs_all_set[idx]))
            title_url_ent = sum(
                1 for et in entity_tokens
                if _token_matches(et, docs_title_set[idx]) or _token_matches(et, docs_url_set[idx])
            )
            ent_cov = 3.5 * (matched_ent / len(entity_tokens)) + 2.5 * (title_url_ent / len(entity_tokens))

        # Provider rank prior (gentle reciprocal prior so rank #1-#3 matter without overriding authority/BM25)
        raw_rank = h.get("rank")
        prov_rank = int(raw_rank) if isinstance(raw_rank, int) and raw_rank > 0 else (idx + 1)
        prov_prior = 1.6 / (1.0 + 0.35 * (prov_rank - 1))

        # Recency score (stronger when freshness requested, mild otherwise)
        recency_bonus = 0.0
        age_days = _parse_age_days(str(h.get("published") or ""), now_utc=now_utc)
        if age_days is not None:
            if recent:
                if age_days <= 2:
                    recency_bonus = 2.0
                elif age_days <= 14:
                    recency_bonus = 1.2
                elif age_days <= 90:
                    recency_bonus = 0.3
                else:
                    recency_bonus = -1.2
            else:
                if age_days <= 365:
                    recency_bonus = 0.35
                elif age_days > 365 * 4:
                    recency_bonus = -0.35

        # Content completeness / accessibility adjustment
        access_adj = 0.0
        if h.get("live_read_failed") or h.get("read_error"):
            access_adj -= 2.5
        if h.get("is_page_read") and len(str(h.get("text") or "")) >= 300:
            access_adj += 0.8
        # Penalize non-English localized ArchWiki pages (e.g. Pacman_(Ελληνικά)) when query is TR/EN
        if re.search(r"\([^)]*[^\x00-\x7fçğıöşüÇĞİÖŞÜ][^)]*\)", unquote(url)):
            access_adj -= 2.0

        total = bm25 + ent_cov + auth_bonus + prov_prior + recency_bonus + access_adj
        enriched = dict(h)
        enriched["_rank_score"] = round(total, 4)
        enriched["_bm25_score"] = round(bm25, 4)
        enriched["_authority_tier"] = tier
        scored.append((total, -prov_rank, enriched))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored]


def rrf_merge(
    ranked_lists: list[list[dict[str, Any]]],
    *,
    k: int = 60,
    max_items: int = 20,
) -> list[dict[str, Any]]:
    """Reciprocal Rank Fusion (Cormack et al.) across multiple query or provider result lists."""
    scores: dict[str, float] = {}
    best_hit: dict[str, dict[str, Any]] = {}
    for rlist in ranked_lists:
        seen_in_list: set[str] = set()
        for rank_idx, hit in enumerate(rlist, start=1):
            # The same page with a tracking tail, "www." or a closing slash is one source.
            url = canonical_source_url(hit.get("url") or "") if hit.get("url") else ""
            if not url or url in seen_in_list:
                continue
            seen_in_list.add(url)
            scores[url] = scores.get(url, 0.0) + 1.0 / (k + rank_idx)
            if url not in best_hit or len(str(hit.get("snippet") or "")) > len(str(best_hit[url].get("snippet") or "")):
                best_hit[url] = dict(hit)
    ordered = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    out: list[dict[str, Any]] = []
    for pos, (url, rrf_sc) in enumerate(ordered[:max_items], start=1):
        row = dict(best_hit[url])
        row["_rrf_score"] = round(rrf_sc, 6)
        row["rank"] = pos
        out.append(row)
    return out
