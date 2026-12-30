"""Opt-in automatic provider fallback policy and quota-group evaluation.

Default priority chain:
    codex (default model) -> antigravity_acp (Gemini 4 Hydrogen) -> openai_api (authorized paid API)

Safety invariants:
- Default OFF (must be explicitly opted in by the user).
- Separate explicit paid API consent required before `openai_api` is ever selected.
- Enforces local USD spending limit (`budget_exceeded` / remaining budget) for `openai_api`.
- Respects actual provider quota groups (Codex rate limits, ACP Gemini vs 3P buckets, per-model cooldowns).
- Never replays a turn that already executed mutating side effects (prevents duplicate actions).
- Supports automatic return to the preferred provider on the next task once its quota recovers.
- The paid API is chosen only after every usable subscription, and is left as soon as any subscription renews.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any

DEFAULT_FALLBACK_ORDER: tuple[str, ...] = ("codex", "antigravity_acp", "openai_api")
VALID_FALLBACK_PROVIDERS: frozenset[str] = frozenset(DEFAULT_FALLBACK_ORDER)
DEFAULT_ACP_FALLBACK_MODEL = "gemini-4-hydrogen-medium"
GEMINI_HYDROGEN_PREFIX = "gemini-4-hydrogen"
MAX_FALLBACK_HOPS = 2
MAX_NETWORK_RETRIES = 2

PROVIDER_DISPLAY_NAMES: dict[str, str] = {
    "codex": "ChatGPT (Codex)",
    "antigravity_acp": "Google AI Pro (Gemini 4 Hydrogen)",
    "openai_api": "OpenAI API (Ücretli)",
}


def normalize_fallback_order(order: Any) -> list[str]:
    """Validate and deduplicate a user-configured provider priority list."""
    if not isinstance(order, (list, tuple)):
        return list(DEFAULT_FALLBACK_ORDER)
    cleaned: list[str] = []
    for item in order:
        key = str(item or "").strip()
        if key in VALID_FALLBACK_PROVIDERS and key not in cleaned:
            cleaned.append(key)
    for default_key in DEFAULT_FALLBACK_ORDER:
        if default_key not in cleaned:
            cleaned.append(default_key)
    return cleaned


def select_gemini_hydrogen_model(models: list[dict] | None, preferred: str = DEFAULT_ACP_FALLBACK_MODEL) -> str:
    """Pick the best available Gemini 4 Hydrogen model ID from ACP's model list."""
    ids = [str(m.get("id") or "").strip() for m in (models or []) if isinstance(m, dict)]
    if preferred and preferred in ids:
        return preferred
    for mid in ids:
        if mid.lower().startswith(GEMINI_HYDROGEN_PREFIX):
            return mid
    return preferred or DEFAULT_ACP_FALLBACK_MODEL


def is_codex_quota_exhausted(provider: Any, now: float | None = None) -> tuple[bool, str]:
    """Check whether Codex's active quota group is currently exhausted."""
    now_ts = time.time() if now is None else float(now)
    from .quota_state import provider_ledger
    led = provider_ledger(provider)
    if led is not None:
        # Persistent fact: survives an app restart and the idle Codex process being closed.
        hit, info = led.is_exhausted("codex", now=now_ts)
        if hit:
            return True, str(info.get("message_tr") or "Codex kota sınırında.")
    if provider is None:
        return False, ""
    # Reset time unknown: the ledger bounds the wait. Without this the live flag never fell and Codex was never retried.
    open_ended = led is None
    if getattr(provider, "failure_category", "") == "model_quota":
        try:
            reset_at = float(getattr(provider, "_quota_reset_at", 0.0) or 0.0)
        except (TypeError, ValueError):
            reset_at = 0.0
        if (reset_at == 0.0 and open_ended) or reset_at > now_ts:
            return True, "Codex kota sınırına ulaşıldı."
    # Server snapshot from account/rateLimits/read (CodexProvider._quota), valid until its reset time.
    if getattr(provider, "_quota_exhausted", False) is True:
        try:
            reset_at = float(getattr(provider, "_quota_reset_at", 0.0) or 0.0)
        except (TypeError, ValueError):
            reset_at = 0.0
        if (reset_at == 0.0 and open_ended) or reset_at > now_ts:
            window = str(getattr(provider, "_quota_exhausted_window", "") or "").strip()
            return True, f"Codex {window.lower() + ' ' if window else ''}kotası tükendi.".replace("  ", " ")
    limits = getattr(provider, "_rate_limits", None)
    if isinstance(limits, dict):
        for key in ("primary", "secondary"):
            bucket = limits.get(key)
            if not isinstance(bucket, dict):
                continue
            used = bucket.get("usedPercent")
            if used is None:
                used = bucket.get("used_percent")
            resets_at = bucket.get("resetsAt") or bucket.get("resets_at") or 0
            try:
                used_f = float(used) if used is not None else -1.0
                resets_f = float(resets_at) if resets_at else 0.0
            except (TypeError, ValueError):
                continue
            if used_f >= 100.0 and (resets_f == 0.0 or resets_f > now_ts):
                return True, f"Codex {key} kotası tükendi (%0 kaldı)."
    return False, ""


REFUSAL_HOLDS_S = 3600.0


def _gemini_left(provider: Any) -> dict | None:
    read = getattr(provider, "quota_left", None)
    return read() if callable(read) else None


def _worth_another_try(provider: Any, info: dict, now_ts: float) -> bool:
    """agy may refuse a request while Google still reports quota left. Such a refusal holds for an hour, not for days."""
    buckets = _gemini_left(provider)
    if not isinstance(buckets, dict) or info.get("source") == "snapshot":
        return False
    left = [(buckets.get(name) or {}).get("remaining_pct") for name in ("gemini-5h", "gemini-weekly")]
    return (all(isinstance(pct, (int, float)) and not isinstance(pct, bool) and pct > 0 for pct in left)
            and now_ts - float(info.get("recorded_at") or now_ts) > REFUSAL_HOLDS_S)


def is_acp_gemini_quota_exhausted(
    provider: Any,
    model_id: str = DEFAULT_ACP_FALLBACK_MODEL,
    now: float | None = None,
) -> tuple[bool, str]:
    """Check ACP's Gemini quota group (ignoring unrelated 3P/Claude buckets)."""
    now_ts = time.time() if now is None else float(now)
    from .quota_state import provider_ledger
    led = provider_ledger(provider)
    if led is not None:
        hit, info = led.is_exhausted("antigravity_acp", model=str(model_id or ""), now=now_ts)
        if hit and not _worth_another_try(provider, info, now_ts):
            return True, str(info.get("message_tr") or "Google AI Pro Gemini kotası tükendi.")
    if provider is None:
        return False, ""
    # 1. Check live official Gemini quota buckets (gemini-5h, gemini-weekly) — ignore 3p-* buckets!
    buckets = _gemini_left(provider)
    if isinstance(buckets, dict):
        for bname in ("gemini-5h", "gemini-weekly"):
            info = buckets.get(bname)
            if not isinstance(info, dict):
                continue
            rem = info.get("remaining_pct")
            reset_ts = info.get("reset_ts") or 0
            try:
                rem_i = int(rem) if rem is not None else 100
                reset_f = float(reset_ts) if reset_ts else 0.0
            except (TypeError, ValueError):
                continue
            if rem_i <= 0 and (reset_f == 0.0 or reset_f > now_ts):
                return True, f"Google AI Pro Gemini kota grubu ({bname}) tükendi (%0 kaldı)."
    # 2. Check per-model cooldown map for Gemini 4 Hydrogen specifically
    model_limits = getattr(provider, "_model_quota_limits", None)
    if isinstance(model_limits, dict):
        for mid, entry in model_limits.items():
            if not str(mid or "").lower().startswith(GEMINI_HYDROGEN_PREFIX) and mid != model_id:
                continue
            if not isinstance(entry, dict):
                continue
            until = float(entry.get("until") or entry.get("reset_ts") or 0.0)
            if (until <= 0.0 or until > now_ts) and not _worth_another_try(provider, entry, now_ts):
                return True, f"{mid} modeli geçici kota sınırında."
    return False, ""


@dataclass(frozen=True)
class FallbackDecision:
    should_fallback: bool
    target_provider: str = ""
    target_model: str = ""
    reason: str = ""
    blocked_by_mutation: bool = False
    skipped: dict[str, str] = field(default_factory=dict)
    # True when the turn already changed something: the next provider continues from a handoff record of the
    # completed actions (observe first, never repeat them) instead of replaying the request from the start.
    continuation: bool = False


@dataclass
class FallbackContext:
    enabled: bool
    order: list[str]
    allow_paid_api: bool
    current_provider: str
    tried_providers: set[str]
    mutating_actions: list[str]
    manual_disconnect: dict[str, bool]
    codex_available: bool
    codex_provider: Any
    acp_available: bool
    acp_provider: Any
    acp_models: list[dict]
    openai_api_configured: bool
    openai_api_provider: Any
    openai_api_model: str = ""
    now: float | None = None
    allow_continuation: bool = False
    user_text: str = ""
    has_image: bool = False
    active_capabilities: list[str] = field(default_factory=list)


def choose_fallback(ctx: FallbackContext) -> FallbackDecision:
    """Select the next eligible fallback provider according to policy and actual quota groups."""
    if not ctx.enabled:
        return FallbackDecision(
            should_fallback=False,
            reason="Otomatik sağlayıcı yedekleme kapalı.",
        )

    if len(set(ctx.tried_providers or ()) - {ctx.current_provider}) >= MAX_FALLBACK_HOPS:
        return FallbackDecision(
            should_fallback=False,
            reason=f"Otomatik sağlayıcı geçiş sınırı ({MAX_FALLBACK_HOPS} deneme) doldu; sonsuz geçiş durduruldu.",
        )

    if ctx.mutating_actions and not ctx.allow_continuation:
        return FallbackDecision(
            should_fallback=False,
            blocked_by_mutation=True,
            reason=(
                "Bu turda değişiklik yapan işlemler zaten çalıştırıldığı için tekrarlanmasını önlemek amacıyla "
                "otomatik sağlayıcı geçişi durduruldu."
            ),
        )
    decision = _choose_target(ctx)
    if decision.should_fallback and ctx.mutating_actions:
        from dataclasses import replace
        decision = replace(decision, continuation=True)
    return decision


def build_handoff_context(records, mutating_actions, *, max_records: int = 25) -> str:
    """Model-only preamble for a provider switch in the middle of a task (bounded, no secrets: tool summaries only)."""
    lines = []
    for rec in list(records or [])[-max_records:]:
        cap = str(getattr(rec, "capability", "") or (rec.get("capability", "") if isinstance(rec, dict) else ""))
        if not cap:
            continue
        ok = getattr(rec, "ok", None) if not isinstance(rec, dict) else rec.get("ok")
        summary = getattr(rec, "summary_tr", "") if not isinstance(rec, dict) else rec.get("summary_tr", "")
        summary = " ".join(str(summary or "").split())[:160]
        state = "başarılı" if ok else "başarısız"
        lines.append(f"- {cap} ({state}): {summary}" if summary else f"- {cap} ({state})")
    changed = ", ".join(dict.fromkeys(str(a) for a in (mutating_actions or [])))[:600]
    return (
        "SAĞLAYICI DEVRİ: Önceki model sağlayıcısı kota sınırı nedeniyle bu görevin ortasında durdu; görevi sen "
        "sürdürüyorsun. Görevi baştan başlatma ve tamamlanmış işlemleri tekrarlama.\n"
        + (f"Bu görevde değişiklik yapan işlemler zaten çalıştı: {changed}.\n" if changed else "")
        + ("Önceki adımların kaydı (eskiden yeniye):\n" + "\n".join(lines) + "\n" if lines else "")
        + "Önce hedefin güncel durumunu salt okunur araçlarla gözlemle ve yapılmış olanı doğrula; daha önce yazılmış "
        "veya yapıştırılmış metni yeniden yazma, gönderilmiş/kaydedilmiş bir şeyi yeniden gönderme. Sonra yalnız "
        "kalan adımlarla devam et ve sonunda neyin önceki sağlayıcıda, neyin sende yapıldığını kısaca belirt."
    )


def _choose_target(ctx: FallbackContext) -> FallbackDecision:

    order = normalize_fallback_order(ctx.order)
    if getattr(ctx.openai_api_provider, "is_free_service", False) is not True:
        # The paid API comes after every subscription, whatever order was saved.
        order.sort(key=lambda p: p == "openai_api")
    tried = set(ctx.tried_providers) | {ctx.current_provider}
    skipped: dict[str, str] = {}

    for candidate in order:
        if candidate in tried:
            continue
        if ctx.manual_disconnect.get(candidate, False):
            skipped[candidate] = "Kullanıcı tarafından bağlantısı kesildi."
            continue

        if candidate == "codex":
            if not ctx.codex_available:
                skipped[candidate] = "Codex CLI kurulu veya erişilebilir değil."
                continue
            exhausted, detail = is_codex_quota_exhausted(ctx.codex_provider, now=ctx.now)
            if exhausted:
                skipped[candidate] = detail
                continue
            return FallbackDecision(
                should_fallback=True,
                target_provider="codex",
                target_model="",  # Codex default model
                reason="ChatGPT (Codex) varsayılan modeline otomatik yedek geçiş.",
                skipped=skipped,
            )

        if candidate == "antigravity_acp":
            if not ctx.acp_available:
                skipped[candidate] = "Google AI Pro (Antigravity ACP / agy) kullanılamıyor."
                continue
            target_model = select_gemini_hydrogen_model(ctx.acp_models)
            exhausted, detail = is_acp_gemini_quota_exhausted(
                ctx.acp_provider, model_id=target_model, now=ctx.now
            )
            if exhausted:
                skipped[candidate] = detail
                continue
            return FallbackDecision(
                should_fallback=True,
                target_provider="antigravity_acp",
                target_model=target_model,
                reason=f"Google AI Pro ({target_model}) sağlayıcısına otomatik yedek geçiş.",
                skipped=skipped,
            )

        if candidate == "openai_api":
            free = getattr(ctx.openai_api_provider, "is_free_service", False) is True
            if not free and not ctx.allow_paid_api:
                skipped[candidate] = "Ücretli API otomatik yedekleme izni kapalı."
                continue
            if not ctx.openai_api_configured or ctx.openai_api_provider is None:
                skipped[candidate] = "OpenAI API anahtarı yapılandırılmamış."
                continue
            if free:
                from .free_api import assess_free_task_suitability
                model_for_vision = ctx.openai_api_model or str(getattr(ctx.openai_api_provider, "_model", "") or "")
                vision_fn = getattr(ctx.openai_api_provider, "_model_supports_vision", None)
                supports_vis = bool(vision_fn(model_for_vision)) if (callable(vision_fn) and model_for_vision) else False
                ok_free, _cat, free_reason = assess_free_task_suitability(
                    ctx.user_text,
                    mutating_actions=ctx.mutating_actions,
                    active_capabilities=ctx.active_capabilities,
                    has_image=ctx.has_image,
                    model_supports_vision=supports_vis,
                )
                if not ok_free:
                    skipped[candidate] = free_reason
                    continue
                return FallbackDecision(
                    should_fallback=True,
                    target_provider="openai_api",
                    target_model=ctx.openai_api_model or "",
                    reason="Ücretsiz OpenRouter modeline otomatik yedek geçiş (uygun görev kategorisi).",
                    skipped=skipped,
                )
            usage_fn = getattr(ctx.openai_api_provider, "usage_summary", None)
            summary = (usage_fn() or {}) if callable(usage_fn) else {}
            raw_budget = summary.get("budget_usd", getattr(ctx.openai_api_provider, "budget_usd", None))
            try:
                import math as _math
                budget_f = float(raw_budget) if raw_budget is not None else float("nan")
            except (TypeError, ValueError):
                budget_f = float("nan")
            if not (_math.isfinite(budget_f) and budget_f > 0.0):
                skipped[candidate] = "OpenAI API için geçerli bütçe sınırı tanımlı değil; ücretli geçiş kapalı."
                continue
            if summary.get("budget_exceeded"):
                skipped[candidate] = (
                    f"OpenAI API harcama sınırı (${budget_f:.2f}) doldu."
                )
                continue
            return FallbackDecision(
                should_fallback=True,
                target_provider="openai_api",
                target_model=ctx.openai_api_model or "",
                reason="Onaylı OpenAI API (ücretli) sağlayıcısına otomatik yedek geçiş.",
                skipped=skipped,
            )

    return FallbackDecision(
        should_fallback=False,
        reason="Uygun ve kotası müsait yedek sağlayıcı bulunamadı.",
        skipped=skipped,
    )


def can_return_to_preferred(
    preferred_provider: str,
    *,
    manual_disconnect: dict[str, bool],
    codex_available: bool,
    codex_provider: Any,
    acp_available: bool,
    acp_provider: Any,
    acp_model: str = DEFAULT_ACP_FALLBACK_MODEL,
    openai_api_configured: bool = False,
    openai_api_provider: Any = None,
    now: float | None = None,
) -> tuple[bool, str]:
    """Check whether the user's preferred provider is available again for the next task."""
    if not preferred_provider or manual_disconnect.get(preferred_provider, False):
        return False, "Tercih edilen sağlayıcı kapalı."
    if preferred_provider == "codex":
        if not codex_available:
            return False, "Codex kullanılamıyor."
        exhausted, reason = is_codex_quota_exhausted(codex_provider, now=now)
        return (not exhausted), reason
    if preferred_provider == "antigravity_acp":
        if not acp_available:
            return False, "Antigravity ACP kullanılamıyor."
        exhausted, reason = is_acp_gemini_quota_exhausted(
            acp_provider, model_id=acp_model or DEFAULT_ACP_FALLBACK_MODEL, now=now
        )
        return (not exhausted), reason
    if preferred_provider == "openai_api":
        if not openai_api_configured or openai_api_provider is None:
            return False, "OpenAI API yapılandırılmamış."
        usage_fn = getattr(openai_api_provider, "usage_summary", None)
        if callable(usage_fn) and (usage_fn() or {}).get("budget_exceeded"):
            return False, "OpenAI API harcama sınırı doldu."
        return True, ""
    return False, "Bilinmeyen sağlayıcı."


def choose_reliable_recovery(ctx: FallbackContext) -> FallbackDecision:
    """Controlled one-way recovery from an insufficient/rate-limited free OpenRouter model back to a
    trusted non-paid provider (`codex` or `antigravity_acp`). Never falls back to a paid API and never
    loops back into already-tried providers."""
    if ctx.current_provider != "openai_api":
        return FallbackDecision(should_fallback=False, reason="Etkin sağlayıcı ücretsiz servis değil.")
    if getattr(ctx.openai_api_provider, "is_free_service", False) is not True:
        return FallbackDecision(should_fallback=False, reason="Etkin API servisi ücretsiz değil.")
    if "openai_api" in set(ctx.tried_providers):
        return FallbackDecision(should_fallback=False, reason="Ücretsiz sağlayıcıdan geçiş daha önce denendi; döngü engellendi.")
    safe_order = [p for p in normalize_fallback_order(ctx.order) if p in ("codex", "antigravity_acp")]
    recovery_ctx = FallbackContext(
        enabled=True,
        order=safe_order,
        allow_paid_api=False,
        current_provider="openai_api",
        tried_providers=set(ctx.tried_providers) | {"openai_api"},
        mutating_actions=list(ctx.mutating_actions),
        manual_disconnect=dict(ctx.manual_disconnect),
        codex_available=ctx.codex_available,
        codex_provider=ctx.codex_provider,
        acp_available=ctx.acp_available,
        acp_provider=ctx.acp_provider,
        acp_models=list(ctx.acp_models),
        openai_api_configured=False,
        openai_api_provider=None,
        openai_api_model="",
        now=ctx.now,
        allow_continuation=ctx.allow_continuation,
        user_text=ctx.user_text,
        has_image=ctx.has_image,
        active_capabilities=list(ctx.active_capabilities),
    )
    decision = choose_fallback(recovery_ctx)
    if decision.should_fallback:
        from dataclasses import replace
        return replace(
            decision,
            reason=f"Ücretsiz model yetersiz/sınırda kaldı; güvenilir sağlayıcıya ({PROVIDER_DISPLAY_NAMES.get(decision.target_provider, decision.target_provider)}) kontrollü geçiş yapıldı.",
        )
    return decision
