"""Live, robots-compliant official AI subscription & coding-agent usage limit discovery.

Strictly separates:
- Consumer subscription usage limits (rolling windows, weekly caps, dynamic compute weighting)
- Coding-agent usage limits (shared pools, multi-call loops, developer vs consumer entitlements)
- API rate limits (RPM/TPM), context windows, and API pricing (never substituted for subscription quotas!)

Never invents fixed message counts when providers use dynamic or workload-dependent limits.
Zero external dependencies; uses Yaver's existing safe SSRF/robots-checked `read_page`.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import re
import time
from typing import Any

from .web import read_page
from ..time_format import TURKEY_TZ

_CACHE_TTL_S = 1800.0
_LIMIT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}

OFFICIAL_LIMIT_DOCS: dict[str, list[tuple[str, str]]] = {
    "Claude": [
        (
            "Claude Help Center — How do usage and length limits work?",
            "https://support.claude.com/en/articles/11647753-understanding-usage-and-length-limits",
        ),
        (
            "Claude Help Center — Use Claude Code with your Pro, Max, or Ultra plan",
            "https://support.claude.com/en/articles/11145838-using-claude-code-with-your-pro-or-max-plan",
        ),
        (
            "Claude Help Center — Usage limit best practices",
            "https://support.claude.com/en/articles/9797557-usage-limit-best-practices",
        ),
    ],
    "Gemini": [
        (
            "Google Support — Gemini Apps limits & feature availability",
            "https://support.google.com/gemini/answer/16275805",
        ),
        (
            "Google Cloud — Gemini Code Assist quotas and limits",
            "https://developers.google.com/gemini-code-assist/resources/quotas",
        ),
    ],
    "GPT": [
        (
            "OpenAI Help — Using Codex with your ChatGPT plan",
            "https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan",
        ),
    ],
}


def _extract_limit_facts_from_text(family: str, pages: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract strictly grounded subscription limit characteristics from live official doc text."""
    combined = "\n".join(str(p.get("text") or "") for p in pages)
    low = combined.casefold()

    rolling_match = re.search(
        r"(?:every|resets?\s+every|refreshes?\s+every|rolling)\s+(five|\d+)\s*-?\s*hours?",
        low,
    )
    rolling_window = ""
    if rolling_match:
        val = rolling_match.group(1)
        rolling_window = "5 saatlik yenilenen oturum penceresi" if val in ("five", "5") else f"{val} saatlik yenilenen pencere"

    has_weekly = bool(re.search(r"\bweekly\s+(?:limits?|caps?|resets?|usage|quotas?)\b", low))
    has_daily = bool(re.search(r"\b(?:daily\s+(?:limits?|quotas?|requests?)|per\s+day|requests?\s+per\s+(?:user\s+per\s+)?day)\b", low))
    is_dynamic = bool(
        re.search(
            r"\b(?:compute-based|varies|varying|affected\s+by\s+several\s+factors|complexity\s+of\s+your|"
            r"length\s+and\s+complexity|dynamic|depends\s+on\s+(?:the\s+)?(?:length|complexity|model))\b",
            low,
        )
    )
    shared_pool = bool(
        re.search(
            r"\b(?:shar(?:e|es|ed|ing)\s+(?:across|usage|pool)|one\s+unified\s+subscription|all\s+different\s+\w+\s+products|"
            r"same\s+usage\s+limit|shared\s+rate\s+limit)\b",
            low,
            re.S,
        )
    )
    model_specific = bool(
        re.search(
            r"\b(?:which\s+\w+\s+model|models?\s+and\s+features?\s+you\s+use|model-specific|effort\s+level)\b",
            low,
        )
    )

    tiers: list[str] = []
    if family == "Claude":
        for t_re, lbl in (
            (r"\bfree\b", "Free"),
            (r"\bpro\s+plan\b|\bpro,\s*max\b", "Pro"),
            (r"\bmax\s+plan\b|\bpro,\s*max\b", "Max"),
            (r"\bultra\s+plan\b|\bmax,?\s*(?:or|and)\s*ultra\b", "Ultra"),
            (r"\bteam\s+plan\b", "Team"),
            (r"\benterprise\s+plan\b", "Enterprise"),
        ):
            if re.search(t_re, low) and lbl not in tiers:
                tiers.append(lbl)
    elif family == "Gemini":
        for t_re, lbl in (
            (r"\bgoogle\s+ai\s+pro\b|\bgoogle\s+one\b", "Google AI Pro (Google One)"),
            (r"\bgoogle\s+ai\s+ultra\b", "Google AI Ultra"),
            (r"\bgemini\s+code\s+assist\b|\bgoogle\s+cloud\b", "Gemini Code Assist / Google Cloud"),
        ):
            if re.search(t_re, low) and lbl not in tiers:
                tiers.append(lbl)
    elif family == "GPT":
        for t_re, lbl in (
            (r"\bplus\b", "ChatGPT Plus"),
            (r"\bpro\b", "ChatGPT Pro"),
            (r"\bbusiness\b|\bteam\b", "Team/Business"),
            (r"\benterprise\b", "Enterprise"),
        ):
            if re.search(t_re, low) and lbl not in tiers:
                tiers.append(lbl)

    # Extract up to 2 short verbatim evidence excerpts mentioning limits/quotas from actual fetched text
    evidence_excerpts: list[str] = []
    for p in pages:
        for sent in re.split(r"(?<=[.!?])\s+|\n+", str(p.get("text") or "")):
            clean_s = " ".join(sent.split()).strip()
            if 35 <= len(clean_s) <= 220 and re.search(
                r"\b(?:usage\s+limit|rate\s+limit|every\s+(?:five|\d+)\s+hours|weekly\s+limit|quota|shar(?:e|es|ed|ing)\s+(?:across|usage))\b",
                clean_s,
                re.I,
            ):
                if clean_s not in evidence_excerpts:
                    evidence_excerpts.append(clean_s)
                if len(evidence_excerpts) >= 2:
                    break
        if len(evidence_excerpts) >= 2:
            break

    coding_agent_note = ""
    if shared_pool:
        coding_agent_note = (
            "Resmî belgede web/masaüstü ve kodlama aracı kullanımının ortak kota havuzunu paylaştığı belirtiliyor; "
            "çok adımlı kodlama döngüleri oturum/haftalık kotayı düz sohbete göre daha hızlı tüketebilir."
        )
    elif has_daily or any("cloud" in str(p.get("url") or "").casefold() or "developers." in str(p.get("url") or "").casefold() for p in pages):
        coding_agent_note = (
            "Okunan geliştirici/bulut belgesi, geliştirici araçlarına yönelik ayrı kota/istek politikaları tanımlıyor."
        )

    return {
        "family": family,
        "verified": bool(pages),
        "rolling_window": rolling_window,
        "has_weekly_cap": has_weekly,
        "has_daily_cap": has_daily,
        "dynamic_workload_based": is_dynamic,
        "shared_quota_pool": shared_pool,
        "model_and_effort_dependent": model_specific,
        "tiers_found": tiers,
        "coding_agent_note": coding_agent_note,
        "evidence_excerpts": evidence_excerpts,
        "sources": [
            {
                "url": str(p.get("url") or ""),
                "title": str(p.get("title") or p.get("_doc_label") or family),
                "published": str(p.get("published") or ""),
                "retrieved": str(p.get("retrieved") or datetime.now(TURKEY_TZ).isoformat(timespec="seconds")),
                "provenance": "page_read",
                "verification": "Resmî sağlayıcı kullanım limiti belgesi doğrudan okundu.",
            }
            for p in pages
            if p.get("url")
        ],
    }


def fetch_subscription_limit_evidence(
    families: list[str] | tuple[str, ...],
    *,
    reader=None,
    force: bool = False,
    search_broker=None,
    endpoint: str = "",
) -> dict[str, dict[str, Any]]:
    """Fetch official subscription & coding-agent usage limit docs in parallel (0 paid APIs).

    Uses OFFICIAL_LIMIT_DOCS as a fast discovery hint for well-known providers and falls back to
    free search discovery when an unlisted provider family is requested with a search_broker.
    """
    read_fn = reader or (lambda u: read_page(u, structured_tables=True))
    now_m = time.monotonic()
    norm_fams = [str(f).strip() for f in (families or ()) if str(f).strip()]
    if not norm_fams:
        return {}

    out: dict[str, dict[str, Any]] = {}
    to_fetch: list[tuple[str, str, str]] = []
    for fam in dict.fromkeys(norm_fams):
        cached = _LIMIT_CACHE.get(fam)
        if not force and cached and (now_m - cached[0]) < _CACHE_TTL_S and cached[1].get("verified"):
            out[fam] = dict(cached[1])
            continue
        seed_docs = OFFICIAL_LIMIT_DOCS.get(fam)
        if seed_docs:
            for label, url in seed_docs:
                to_fetch.append((fam, label, url))
        elif search_broker is not None:
            try:
                res = search_broker.search(
                    f"{fam} official subscription usage limits quota documentation",
                    "web",
                    False,
                    "searxng",
                    endpoint,
                    False,
                    False,
                    planned=True,
                )
                for h in (res.get("hits") or [])[:2]:
                    u = str(h.get("url") or "").strip()
                    if u.startswith(("https://", "http://")):
                        to_fetch.append((fam, str(h.get("title") or fam), u))
            except Exception:
                pass

    if to_fetch:
        def _load(item: tuple[str, str, str]):
            fam, label, url = item
            try:
                pg = read_fn(url)
                if isinstance(pg, dict) and len(str(pg.get("text") or "")) >= 180:
                    return fam, dict(pg, _doc_label=label)
            except Exception:
                pass
            return fam, None

        by_fam: dict[str, list[dict[str, Any]]] = {fam: [] for fam, _, _ in to_fetch}
        with ThreadPoolExecutor(max_workers=min(5, len(to_fetch))) as pool:
            for fam, pg in pool.map(_load, to_fetch):
                if pg is not None:
                    by_fam.setdefault(fam, []).append(pg)
        for fam, pages in by_fam.items():
            rec = _extract_limit_facts_from_text(fam, pages)
            if rec["verified"]:
                _LIMIT_CACHE[fam] = (now_m, dict(rec))
            out[fam] = rec

    return out


def format_subscription_limit_section(
    families: list[str] | tuple[str, ...],
    evidence_by_family: dict[str, dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]], bool]:
    """Render a clear, structured Turkish subscription-limits comparison section + source list."""
    lines: list[str] = []
    sources: list[dict[str, Any]] = []
    verified_fams: list[str] = []

    lines.append("### 1. Bireysel abonelik ve kodlama ajanı kullanım limitleri (resmî belgeler)")
    lines.append("")
    for fam in families:
        rec = evidence_by_family.get(fam)
        if not rec or not rec.get("verified"):
            lines.append(
                f"- **{fam}:** Resmî kullanım limiti sayfası bu istekte doğrudan okunamadı (erişim/bot kısıtı olabilir); sabit mesaj kotası uydurulmadı."
            )
            continue
        verified_fams.append(fam)
        sources.extend(rec.get("sources") or ())
        facts: list[str] = []
        if rec.get("rolling_window"):
            facts.append(rec["rolling_window"])
        if rec.get("has_weekly_cap"):
            facts.append("haftalık üst sınır")
        if rec.get("has_daily_cap"):
            facts.append("günlük kota/istek sınırı")
        if rec.get("dynamic_workload_based"):
            facts.append("istem karmaşıklığı, sohbet uzunluğu, seçilen model ve özelliklere göre dinamik tüketim (sabit mesaj sayısı yayımlanmıyor)")
        if rec.get("shared_quota_pool"):
            facts.append("web, masaüstü ve terminal kodlama aracı tek ortak kullanım havuzunu paylaşır")
        elif rec.get("model_and_effort_dependent"):
            facts.append("model ve akıl yürütme/özellik seçimine göre kota tüketimi değişir")
        tiers = ", ".join(rec.get("tiers_found") or ())
        tier_txt = f" (Planlar: {tiers}.)" if tiers else ""
        summary_body = "; ".join(facts) if facts else "dinamik abonelik kullanım sınırları"
        lines.append(f"- **{fam}:** {summary_body}.{tier_txt}")
        if rec.get("coding_agent_note"):
            lines.append(f"  - *Kodlama aracı/ajan detayı:* {rec['coding_agent_note']}")
        excerpts = rec.get("evidence_excerpts") or []
        if excerpts:
            lines.append(f"  - *Resmî belge alıntısı:* “{' / '.join(excerpts[:2])}”")

    lines.append("")
    lines.append("### 2. Hangisinin limiti daha iyi? (Koşullu pratik değerlendirme)")
    lines.append("")
    if len(verified_fams) >= 2:
        fam_list_str = ", ".join(verified_fams)
        dyn_fams = [f for f in verified_fams if (evidence_by_family.get(f) or {}).get("dynamic_workload_based")]
        shared_fams = [f for f in verified_fams if (evidence_by_family.get(f) or {}).get("shared_quota_pool")]
        sep_fams = [f for f in verified_fams if f not in shared_fams]
        if dyn_fams:
            lines.append(
                f"- **Doğrudan sayısal eşitlik sınırı:** Okunan resmî belgelerde **{', '.join(dyn_fams)}** abonelikleri "
                "sabit mesaj sayısı yerine istem uzunluğu, model seçimi ve iş yüküne bağlı dinamik kotalar uyguladığı için "
                "*“bir taraf tam olarak X kat daha fazla mesaj verir”* biçiminde doğrulanmış tek bir sayı yoktur."
            )
        else:
            lines.append(
                f"- **Karşılaştırma kapsamı ({fam_list_str}):** Resmî belgelerde tanımlı kota yapıları ve plan katmanları doğrudan karşılaştırılmalıdır; sabit eşdeğer mesaj sayısı doğrulanmamıştır."
            )
        if shared_fams and sep_fams:
            lines.append(
                f"- **Ortak havuz vs ayrık kota:** Okunan belgelere göre **{', '.join(shared_fams)}** tarafında sohbet ve kodlama aracı ortak abonelik havuzunu paylaşırken; "
                f"**{', '.join(sep_fams)}** tarafında geliştirici/bulut belgeleri ayrı kota politikaları tanımlıyor."
            )
        lines.append(
            "- **Pratik tercih ölçütü:** Yoğun çok adımlı kodlama döngülerinde ortak havuz etkisini ve üst katman abonelik sınırlarını; "
            "öngörülebilir token tabanlı kullanım istiyorsan aşağıdaki 1M token API fiyatlarını ve hız sınırlarını (RPM/TPM) ayrı değerlendirmelisin."
        )
    elif verified_fams:
        lines.append(
            f"- Yalnızca **{', '.join(verified_fams)}** için resmî abonelik limiti belgeleri doğrulanabildi; diğer sağlayıcının resmî sayfası okunamadığı için kesin abonelik kazananı ilan edilmedi."
        )
    else:
        lines.append(
            "- Resmî abonelik kullanım limiti sayfaları bu istekte doğrudan okunamadı; tahmini sabit mesaj sayısı verilmedi."
        )

    return lines, sources, bool(verified_fams)
