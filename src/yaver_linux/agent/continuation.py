"""Bounded, general-purpose autonomous execution & verification continuation gate.

Prevents premature task termination across multi-step agent tasks (Codex, Antigravity ACP,
OpenAI API) when the agent detects broken symbols, unfinished formatting, or incomplete plan
items WITHOUT any genuine permission, publication approval, CAPTCHA, quota, or user-input blocker.

Safety invariants:
  - Strictly bounded (`max_rounds=2` autonomous continuation rounds per user request).
  - NEVER bypasses permission, Polkit, KDE Portal, or publication/submission approval boundaries.
  - NEVER loops on conversational turns (requires at least one tool call in the turn).
  - Reports genuine blockers or exhausted budget honestly instead of silently stopping.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any
from ..plain_turkish import humanize_capability
from .missing_tool import left_missing, way_on
from .turn_outcome import _TRANSIENT_INPUT, declared_partial

MAX_AUTONOMOUS_CONTINUATION_ROUNDS = 2
HARD_MAX_CONTINUATION_ROUNDS = 6
TOOL_BUDGET_CRITERION = "budget:tool_rounds"

STEP_STATUS_BITTI = "bitti"
STEP_STATUS_BELIRSIZ = "belirsiz"
STEP_STATUS_KALAN = "kalan"
STEP_VALID_STATUSES = frozenset({STEP_STATUS_BITTI, STEP_STATUS_BELIRSIZ, STEP_STATUS_KALAN})


def _record_signals_ban_or_policy_violation(rec: Any) -> str:
    """Return a Turkish reason string if a tool record reflects an owner ban or policy violation."""
    data = getattr(rec, "data", None)
    data = data if isinstance(data, dict) else {}
    summary = str(getattr(rec, "summary_tr", "") or "")
    if data.get("owner_ban") or data.get("banned") or data.get("deny_reason") == "deny_ban":
        return summary or "Kullanıcı yasağı algılandı; görev devamı durduruldu."
    if data.get("policy_violation") or data.get("blocked_by_constitution"):
        return summary or "Güvenlik politikası ihlali algılandı; görev devamı durduruldu."
    low = summary.casefold()
    if any(tok in low for tok in ("kullanıcı yasağı", "owner_ban", "deny_ban", "güvenlik ihlali")):
        return summary
    return ""


def _check_mid_task_ban_or_violation(
    rt_records: list[Any],
    *,
    owner_ban_checker: Any = None,
    ban_detected: bool | str = False,
) -> str:
    """Check whether a new owner ban or policy violation appeared mid-task."""
    if ban_detected:
        return str(ban_detected) if isinstance(ban_detected, str) else "Yeni kullanıcı yasağı veya politika ihlali nedeniyle görev durduruldu."
    if callable(owner_ban_checker):
        try:
            hit = owner_ban_checker()
        except Exception as exc:
            return f"Yasak/politika denetimi başarısız (fail-closed): {exc}"
        if hit:
            return str(hit) if isinstance(hit, str) else "Yeni kullanıcı yasağı tespit edildi; görev durduruldu."
    for r in rt_records or ():
        msg = _record_signals_ban_or_policy_violation(r)
        if msg:
            return msg
    return ""


def build_step_ledger(
    rt_records: list[Any] | None = None,
    plan_items: list[dict[str, Any]] | None = None,
    *,
    is_read_only: Any = None,
    interrupted: bool = False,
) -> list[dict[str, Any]]:
    """Build explicit per-step status persistence (`bitti`, `belirsiz`, `kalan`) from real records & plan."""
    entries: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    recs = list(rt_records or ())

    def _is_ro(cap: str) -> bool:
        if callable(is_read_only):
            try:
                return bool(is_read_only(cap))
            except Exception:
                return False
        return cap.startswith(_OBSERVATION_PREFIXES)

    for idx, step in enumerate(plan_items or ()):
        if not isinstance(step, dict):
            continue
        title = str(step.get("step") or step.get("title") or "").strip()[:180]
        if not title:
            continue
        seen_titles.add(title.casefold())
        raw_st = str(step.get("status") or "").strip().lower()
        side_eff = bool(step.get("side_effect", False) or step.get("mutating", False))
        verify_with = str(step.get("verify_with") or "").strip()
        verified_ok = False
        if verify_with:
            verified_ok = any(
                getattr(r, "capability", "") == verify_with
                and getattr(r, "ok", False)
                and getattr(r, "verified", None) is True
                and not getattr(r, "denied", False)
                for r in recs
            )
        if raw_st in (STEP_STATUS_BITTI, "completed") and (not verify_with or verified_ok):
            status = STEP_STATUS_BITTI
        elif raw_st == STEP_STATUS_BELIRSIZ or (raw_st in ("completed", "in_progress") and side_eff and not verified_ok) or (interrupted and side_eff and raw_st == "in_progress"):
            status = STEP_STATUS_BELIRSIZ
        else:
            status = STEP_STATUS_KALAN
        entries.append({
            "step_id": f"plan:{idx + 1}",
            "title": title,
            "status": status,
            "side_effect": side_eff,
            "verified": status == STEP_STATUS_BITTI,
            "requires_user_confirmation": status == STEP_STATUS_BELIRSIZ and side_eff,
            "verify_with": verify_with,
        })

    for idx, rec in enumerate(recs):
        cap = str(getattr(rec, "capability", "") or "").strip()
        if not cap or cap == "task.update_plan" or getattr(rec, "denied", False):
            continue
        ok = bool(getattr(rec, "ok", False))
        verified = getattr(rec, "verified", None)
        ro = _is_ro(cap)
        side_eff = not ro
        data = getattr(rec, "data", None)
        data = data if isinstance(data, dict) else {}
        summary = str(getattr(rec, "summary_tr", "") or humanize_capability(cap) or cap).strip()[:180]
        if ok and verified is True:
            status = STEP_STATUS_BITTI
        elif ok and ro and not data.get("postcondition_failed"):
            status = STEP_STATUS_BITTI
        elif side_eff and (ok or interrupted or data.get("timed_out") or data.get("uncertain")):
            # Unverified or interrupted side-effecting step: NEVER mark "bitti" and NEVER auto-replay silently.
            status = STEP_STATUS_BELIRSIZ
        else:
            status = STEP_STATUS_KALAN
        entries.append({
            "step_id": f"rec:{idx + 1}:{cap}",
            "capability": cap,
            "title": summary,
            "status": status,
            "side_effect": side_eff,
            "verified": status == STEP_STATUS_BITTI,
            "requires_user_confirmation": status == STEP_STATUS_BELIRSIZ and side_eff,
            "root_cause_tr": "" if status == STEP_STATUS_BITTI else str(data.get("error") or data.get("error_tr") or summary)[:180],
        })
    return entries

# Placeholder / uncleaned draft artifacts that mean the task is NOT complete
_PLACEHOLDER_ARTIFACT_RE = re.compile(
    r"(?i)(?:"
    r"\b[A-Z0-9_]{3,}_(?:BURAYA|HERE|PLACEHOLDER)\b|"
    r"yer\s+tutucu(?:lar)?\s+(?:kaldı|duruyor|silinmedi|temizlenmedi)|"
    r"eski\s+etiket(?:ler)?\s+(?:kaldı|duruyor|silinmedi|temizlenmedi)|"
    r"önizleme(?:ler|si)?\s+(?:yapılmadı|incelenmedi|kontrol\s+edilmedi|doğrulanmadı)"
    r")"
)

# Recoverable parameter/config PolicyErrors that are NOT hard security/consent boundaries
_RECOVERABLE_TOOL_ERROR_RE = re.compile(
    r"(?i)(?:"
    r"etkin\s+çalışma\s+alanı\s+gerekiyor|"
    r"kurulu\s+uygulama\s+bulamadım|"
    r"yalnız\s+png\s+dosyasını\s+destekler|"
    r"dosya\s+bulunamadı|"
    r"geçersiz\s+parametre"
    r")"
)

_UNREAD_STEP = "Sonucu okunmamış adım"

# Hard external/permission blockers where stopping IS mandatory
_HARD_BLOCKER_RE = re.compile(
    r"(?:"
    r"polkit|parola\s+giriş|yetkilendirme\s+penceresi|onay\s+bekleniyor|onayınız\s+gerekiyor|"
    r"portal\s+izni|ekran\s+paylaşım[ıi]\s+izni|fiziksel\s+girdi\s+izni|"
    r"captcha|turnstile|bot\s+doğrulama|insan\s+doğrulama|tarayıcınız\s+kontrol\s+ediliyor|giriş\s+yapmanız\s+gerekiyor|"
    r"cloudflare[^.\n]{0,120}doğrulama|"
    r"oturum\s+açmanız|kota\s+doldu|limit\s+doldu|çevrimdışı|erişim\s+engellendi|"
    r"erişim\s+reddedildi|güvenlik\s+anayasası\s+engelledi"
    r")",
    re.IGNORECASE,
)

# Publication approval boundary mentions (must NEVER be bypassed, but do NOT block repairing a broken draft)
_PUBLICATION_BOUNDARY_RE = re.compile(
    r"(?:açık\s+onay\s+olmadan|yayınlama\s+onayı|yayınlamadım|göndermedim|paylaşmadım)",
    re.IGNORECASE,
)

_GENUINE_BLOCKER_RE = re.compile(
    _HARD_BLOCKER_RE.pattern + "|" + _PUBLICATION_BOUNDARY_RE.pattern,
    re.IGNORECASE,
)

# Self-reported unfinished/defective output indicators (visual/formatting/symbol/incomplete/abandoned work)
_DEFECT_OR_INCOMPLETE_RE = re.compile(
    r"(?i)(?:"
    r"bozuk\s+(?:sembol|karakter|kodlama|biçim|görünüm|yazı|emoji|tablo)\w*|"
    r"karakter\s+(?:bozulma|hatası|sorunu|kaybı)\w*|"
    r"eksik\s+(?:biçimlendirme|format\w*|bölüm\w*|alan\w*|görsel\w*|düzenleme)\w*|"
    r"tamamlanmadı|yarım\s+kaldı|henüz\s+(?:bitmedi|tamamlanmadı|düzeltilmedi|eklenmedi|oluşturulmadı|hazırlanmadı|yazılmadı)|"
    r"biçimlendirme\s+(?:bozuldu|eksik|yarım|tamamlanmadı)|"
    r"düzeltilmesi\s+gerekiyor|tekrar\s+düzenlenmesi\s+gerekiyor|"
    r"kırık\s+(?:sembol|karakter|görsel|bağlantı)\w*|"
    r"görsel(?:ler)?\s+(?:yüklenmedi|görünmedi|görünmüyor|bozuk|kırık|tekrarlan\w*|aynı\s+çıktı)|"
    r"önizleme\s+(?:bozuk|eksik|doğrulanmadı|görünmüyor)|"
    r"(?:taslak|rehber|içerik|yazı|konu|belge|görsel\w*)\s+(?:oluşturulmadı|oluşturulamadı|hazırlanmadı|hazırlanamadı|yazılmadı|yazılamadı|eklenmedi|eklenemedi|yerleştirilmedi|yerleştirilemedi)|"
    r"tamamlayamadım|devam\s+edemedim|oluşturamadım|hazırlayamadım|yazamadım|ekleyemedim|yerleştiremedim|"
    r"mojibake|garbled|broken\s+(?:symbol|character|formatting)"
    r")"
)

_CREATION_TASK_RE = re.compile(
    r"(?i)(?:oluştur|hazırla|taslak|rehber|yaz(?:ar\s+mısın|\b)|doldur|düzenle|create|draft|compose|write|fill)"
)

_RESEARCH_TIMEOUT_OR_ACCESS_RE = re.compile(
    r"(?i)(?:zaman\s+aşım|timeout|erişilemedi|ulaşılamadı|okunamadı|açılamadı|yüklenemedi|yanıt\s+vermedi|sonuç\s+bulunamadı)"
)

# Explicit clarifying question addressed to the user (ends with '?' in the final non-empty paragraph)
_DISAMBIGUATION_QUESTION_RE = re.compile(
    r"(?i)(?:hangisini|hangi\s+\w+|tercih\s+eder\s+misiniz|belirtir\s+misiniz|paylaşır\s+mısınız|seçer\s+misiniz)\s*\??$"
)
_USER_QUESTION_RE = re.compile(
    r"(?i)(?:hangisini|hangi\s+\w+|ister\s+misiniz|tercih\s+eder\s+misiniz|onaylıyor\s+musunuz|"
    r"devam\s+edeyim\s+mi|belirtir\s+misiniz|paylaşır\s+mısınız|seçer\s+misiniz)\s*\??$"
)

_DRAFTING_CAPABILITIES = frozenset({
    "desktop.type_text",
    "interaction.enter_text",
    "desktop.set_value",
    "browser.fill_input",
    "office.create_document",
    "files.write_text",
    "files.patch_text",
})


def _wrote_content(record: Any) -> bool:
    """A successful writing tool, or a batch in which a writing step succeeded."""
    cap = str(getattr(record, "capability", "") or "")
    if cap in _DRAFTING_CAPABILITIES:
        return bool(getattr(record, "ok", False))
    data = getattr(record, "data", None)
    if cap != "desktop.run_batch" or not isinstance(data, dict):
        return False
    steps = data.get("steps")
    if isinstance(steps, dict):
        steps = steps.get("sample")  # a long list is stored shortened
    return isinstance(steps, list) and any(
        isinstance(s, dict) and s.get("ok") is True and s.get("action") in ("type_text", "set_value") for s in steps)


_VISUAL_VERIFY_RE = re.compile(
    r"(?i)(?:önizleme|görsel|ekran\s+görüntüsü|tema|panel|duvar\s+k[aâ]ğıdı|widget|taslak|preview|screenshot)"
)

_VISUAL_OBSERVATIONS = frozenset({
    "browser.screenshot", "browser.verify_preview_images",
    "desktop.capture_screen", "desktop.inspect_region",
})


def count_verified_progress(records: list[Any]) -> int:
    """Repeating the same verified tool and arguments does not extend recovery."""
    return len({
        (r.capability, getattr(r, "arguments_digest", "") or tuple(getattr(r, "targets", ()) or ()))
        for r in records
        if getattr(r, "ok", False) and getattr(r, "verified", None) is True
        and not getattr(r, "denied", False)
    })


_PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
_COUNT_WORDS = {"bir": 1, "tek": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5, "altı": 6}
_ASKED_PICTURES_RE = re.compile(
    r"\b(\d{1,2}|" + "|".join(_COUNT_WORDS) + r")(?:\s*(?:[-–]|veya|ya da)\s*\w+)?\s+(?:(?:adet|tane|\w+(?:li|lı|lu|lü)?)\s+){0,3}?"
    r"(?:görsel|resim|fotoğraf|ekran görüntü)", re.I)


def _placed_pictures(records: list[Any]) -> set[str]:
    """Picture files handed to an editor or page and confirmed there: by the step itself or on a later screen."""
    placed: set[str] = set()
    offered: set[str] = set()
    seen: set[str] = set()
    for r in records:
        data = getattr(r, "data", None) or {}
        seen.update(str(p) for p in data.get("pictures_seen") or ())
        if getattr(r, "ok", False) and getattr(r, "capability", "") in (
                "desktop.paste_image", "browser.upload_file", "desktop.file_dialog_select"):
            targets = [data["source_path"]] if data.get("source_path") else getattr(r, "targets", ()) or ()
            for path in map(str, targets):
                if path.lower().endswith(_PICTURE_SUFFIXES):
                    (placed if getattr(r, "verified", None) is True else offered).add(path)
    return placed | (offered & seen)


def _asked_pictures(request: str) -> int:
    """How many pictures the user named ("3 ekran görüntüsü", "iki görsel"); 0 when no number was given."""
    found = _ASKED_PICTURES_RE.search(str(request or "").replace("I", "ı").replace("İ", "i").lower())
    return 0 if not found else int(found[1]) if found[1].isdigit() else _COUNT_WORDS[found[1]]


def continuation_progress_tr(issues: list[str], switched: bool = False) -> str:
    """What the extra round is doing, told from what was found missing and not from words in the request."""
    if switched:
        return "Alternatif yöntemle devam ediliyor…"
    text = " ".join(issues or ()).casefold()
    if "görsel" in text:
        return "Görseller tamamlanıyor…"
    if "önizleme" in text or "ekran" in text:
        return "Son görünüm yeniden denetleniyor…"
    if "dosya" in text or "belge" in text:
        return "Dosya denetleniyor…"
    return "Eksik adımlar tamamlanıyor…"


@dataclass(frozen=True)
class ContinuationDecision:
    should_continue: bool
    reason: str = ""
    detected_issues: list[str] = field(default_factory=list)
    blocker_detected: bool = False
    continuation_prompt: str = ""
    effective_max_rounds: int = MAX_AUTONOMOUS_CONTINUATION_ROUNDS
    strategy_switch_required: bool = False
    progress_made: bool = True
    repeated_issues: list[str] = field(default_factory=list)


def compute_dynamic_continuation_budget(
    user_prompt: str,
    rt_records: list[Any],
    plan_items: list[dict[str, Any]] | None = None,
    *,
    remaining_quota_pct: float | None = None,
    base_rounds: int = MAX_AUTONOMOUS_CONTINUATION_ROUNDS,
    hard_max: int = HARD_MAX_CONTINUATION_ROUNDS,
) -> int:
    """Compute a dynamic continuation budget from task complexity, tool scope, and quota."""
    cap = max(0, int(hard_max))
    if remaining_quota_pct is not None:
        try:
            q = float(remaining_quota_pct)
            if q <= 0.0:
                return 0
            if q < 15.0:
                cap = min(cap, 3)
            elif q < 30.0:
                cap = min(cap, 4)
        except (TypeError, ValueError):
            pass

    budget = max(1, int(base_rounds))
    prompt_str = str(user_prompt or "")
    plans = [p for p in (plan_items or []) if isinstance(p, dict)]
    if len(plans) >= 3 or _CREATION_TASK_RE.search(prompt_str):
        budget += 1

    domains = {
        str(getattr(r, "capability", "") or "").split(".", 1)[0]
        for r in (rt_records or [])
        if getattr(r, "capability", None)
    }
    if len(domains) >= 2 or len(rt_records or []) >= 4:
        budget += 1

    used_visual = any(getattr(r, "capability", "") in _VISUAL_OBSERVATIONS for r in rt_records)
    if used_visual or _VISUAL_VERIFY_RE.search(prompt_str):
        budget += 1

    return max(0, min(budget, cap))


_APPROVAL_PENDING_FLAGS = (
    "requires_approval",
    "awaiting_approval",
    "authorization_required",
    "awaiting_authorization",
    "ui_approval_card_opened",
)


def _record_awaits_approval(rec: Any) -> bool:
    if getattr(rec, "denied", False):
        return False
    data = getattr(rec, "data", None)
    if not isinstance(data, dict):
        return False
    return any(bool(data.get(flag)) for flag in _APPROVAL_PENDING_FLAGS)


def _record_has_genuine_blocker(rec: Any) -> bool:
    if getattr(rec, "denied", False):
        return True
    data = getattr(rec, "data", None)
    if isinstance(data, dict):
        for flag in (
            "requires_portal_consent",
            "requires_screen_share",
            "requires_approval",
            "awaiting_approval",
            "authorization_required",
            "awaiting_authorization",
            "ui_approval_card_opened",
            "deferred_due_to_active_game",
            "user_takeover",
            "captcha_detected",
            "blocked_by_captcha",
        ):
            if data.get(flag):
                return True
    summary = str(getattr(rec, "summary_tr", "") or "")
    if not getattr(rec, "ok", False) and _GENUINE_BLOCKER_RE.search(summary):
        return True
    return False


def assess_turn_completion(
    answer: str,
    rt_records: list[Any],
    plan_items: list[dict[str, Any]] | None = None,
    *,
    continuation_round: int = 0,
    max_rounds: int = MAX_AUTONOMOUS_CONTINUATION_ROUNDS,
    cancelled: bool = False,
    has_pending_approval: bool = False,
    unresolved_items: list[dict[str, Any]] | None = None,
    user_prompt: str = "",
    previous_issues: list[str] | None = None,
    previous_verified_count: int = 0,
    stagnant_rounds: int = 0,
    remaining_quota_pct: float | None = None,
    dynamic_budget: bool = False,
    owner_ban_checker: Any = None,
    ban_detected: bool | str = False,
) -> ContinuationDecision:
    """Inspect whether a multi-step agent turn stopped prematurely without a genuine blocker."""
    ban_reason = _check_mid_task_ban_or_violation(rt_records, owner_ban_checker=owner_ban_checker, ban_detected=ban_detected)
    if ban_reason:
        return ContinuationDecision(
            should_continue=False,
            blocker_detected=True,
            detected_issues=[ban_reason],
            reason="owner_ban_or_policy_violation",
        )
    if cancelled or has_pending_approval:
        return ContinuationDecision(should_continue=False, blocker_detected=True, reason="cancelled_or_approval")
    if not rt_records:
        # Pure conversational reply with no tools executed — never auto-loop
        return ContinuationDecision(should_continue=False, reason="no_tools_used")

    text = str(answer or "").strip()
    if any(_record_awaits_approval(r) for r in rt_records):
        return ContinuationDecision(should_continue=False, blocker_detected=True, reason="awaiting_approval")
    if any(_record_has_genuine_blocker(r) for r in rt_records):
        return ContinuationDecision(should_continue=False, blocker_detected=True, reason="tool_blocker")

    # Genuine disambiguation questions ALWAYS pause for user input
    last_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if last_lines and _DISAMBIGUATION_QUESTION_RE.search(last_lines[-1]):
        return ContinuationDecision(should_continue=False, blocker_detected=True, reason="user_question")

    found, web_recoverable_failure, has_blocked_plan = collect_open_criteria(
        text, rt_records, plan_items, unresolved_items, user_prompt)
    if has_blocked_plan:
        return ContinuationDecision(should_continue=False, blocker_detected=True, reason="plan_blocked")
    issues: list[str] = [c.title for c in found]

    # Hard blockers (Polkit, CAPTCHA, Portal, login, quota) ALWAYS stop continuation.
    # Publication boundary mentions ('yayınlamadım') and passive confirmation questions stop ONLY when no fixable issues remain.
    if _HARD_BLOCKER_RE.search(text):
        return ContinuationDecision(
            should_continue=False,
            blocker_detected=True,
            detected_issues=issues,
            reason="text_blocker",
        )
    if last_lines and _USER_QUESTION_RE.search(last_lines[-1]) and not issues:
        return ContinuationDecision(should_continue=False, blocker_detected=True, reason="user_question")
    if _PUBLICATION_BOUNDARY_RE.search(text) and not issues:
        return ContinuationDecision(
            should_continue=False,
            blocker_detected=True,
            detected_issues=issues,
            reason="publication_boundary",
        )

    if not issues:
        return ContinuationDecision(should_continue=False, reason="complete")

    eff_max = (
        compute_dynamic_continuation_budget(
            user_prompt,
            rt_records,
            plan_items,
            remaining_quota_pct=remaining_quota_pct,
            base_rounds=max(1, int(max_rounds)),
        )
        if dynamic_budget
        else max(0, int(max_rounds))
    )

    prev_norm = {s.casefold().strip() for s in (previous_issues or []) if str(s or "").strip()}
    curr_norm = {s.casefold().strip() for s in issues if str(s or "").strip()}
    repeated = [s for s in issues if s.casefold().strip() in prev_norm]
    current_verified_count = count_verified_progress(rt_records)
    progress_made = (
        continuation_round == 0
        or current_verified_count > max(0, int(previous_verified_count))
        or curr_norm < prev_norm
    )
    strategy_switch_required = bool(repeated)

    # Anti-loop guard: if the exact same issues persist with zero new verified progress across rounds, stop cleanly.
    if continuation_round > 0 and not progress_made and stagnant_rounds >= 1:
        return ContinuationDecision(
            should_continue=False,
            blocker_detected=False,
            detected_issues=issues,
            reason="stagnated",
            effective_max_rounds=eff_max,
            strategy_switch_required=True,
            progress_made=False,
            repeated_issues=repeated,
        )

    if continuation_round >= eff_max:
        return ContinuationDecision(
            should_continue=False,
            blocker_detected=False,
            detected_issues=issues,
            reason="budget_exhausted",
            effective_max_rounds=eff_max,
            strategy_switch_required=strategy_switch_required,
            progress_made=progress_made,
            repeated_issues=repeated,
        )

    issue_summary = "; ".join(issues[:4])
    research_recovery_hint = (
        "Kurtarılabilir sayfa zaman aşımı veya arama hatası yüzünden görevi bırakma: "
        "alternatif arama sorgularını (`web.search`), görünür/yalıtılmış tarayıcı araştırmasını "
        "(`desktop.open_url` + `desktop.capture_screen`/`desktop.inspect_region` veya `browser.navigate`) "
        "ve güvenilir alternatif kaynakları kullanarak eksik bilgileri topla. "
        if web_recoverable_failure
        else ""
    )
    strategy_switch_hint = (
        "DİKKAT — AYNI SORUN TEKRARLANDI: Önceki turdaki başarısız yöntemi AYNEN tekrarlama! "
        "Aracı veya yöntemi değiştir. Yerel .html taslak önizlemesini `browser.open_local_preview` ile açıp "
        "`browser.verify_preview_images` aracıyla "
        "görsel yüklerini denetle. Görünür masaüstü için `desktop.capture_screen` kullan. "
        if strategy_switch_required
        else ""
    )
    prompt = (
        f"[OTONOM DOĞRULAMA VE TAMAMLAMA DÖNGÜSÜ — Tur {continuation_round + 1}/{eff_max}]\n"
        f"Önceki çıktıda gerçek bir izin/yayınlama engeli olmaksızın şu eksiklik veya kusur tespit edildi: {issue_summary}.\n"
        f"{strategy_switch_hint}"
        f"{research_recovery_hint}"
        "Görevi yarım bırakma: "
        "1) Mevcut gerçek çıktıyı (dosya/ekran/düzenleyici/önizleme) incele, "
        "2) İlk yöntemin neden işe yaramadığını belirle ve aynı eylemi körlemesine tekrarlamadan güvenli, geri alınabilir bir alternatif uygula "
        "(izin, Polkit, CAPTCHA veya yayınlama onay sınırlarını ASLA aşma), "
        "3) Kullanıcının tarif ettiği kabul adımını aynen tekrarla ve hedef durumun gerçekleştiğini bağımsız kanıtla doğrula. "
        "Bir girdinin gönderilmiş olması veya pencerenin görülmesi hedef sonucun gerçekleştiğini kanıtlamaz. "
        "Sonuç doğrulanmazsa kalan engeli belirt. "
        "Önceki yanıtın kullanıcının ekranında kalıyor ve bu turun çıktısı onun altına eklenecek: önceki raporu "
        "baştan tekrar yazma; yalnız düzelttiğin, eklediğin veya hâlâ doğrulanamayan kısmı kısa ve net yaz."
    )
    return ContinuationDecision(
        should_continue=True,
        reason="incomplete_without_blocker",
        detected_issues=issues,
        blocker_detected=False,
        continuation_prompt=prompt,
        effective_max_rounds=eff_max,
        strategy_switch_required=strategy_switch_required,
        progress_made=progress_made,
        repeated_issues=repeated,
    )


@dataclass(frozen=True)
class Criterion:
    """One measurable completion criterion of a task."""
    key: str
    title: str
    source: str  # plan | tool | text | preview | web | creation


_ACCESS_CLAIM_RE = re.compile(
    r"(?i)(?:salt[\s-]okunur|read[\s-]only|yaz(?:ma|maya)\s+(?:izn\w*|yetki\w*|erişim\w*)|"
    r"(?:dosya\s+sistemi|değişiklik|düzenleme|taşıma)\s+(?:izn\w*|yetki\w*))")
# Asking in the answer for a permission that only the authorization engine decides. System prompts stay the owner's.
_ASKS_PERMISSION_RE = re.compile(
    r"(?i)\b(?:izin|onay)\s+ver(?:irsen\w*|ir\s+mis\w*|menizi|meni)\b|\bonayl(?:arsan\w*|ar\s+mıs\w*|ıyor\s+mus\w*)")
_SYSTEM_PERMISSION_RE = re.compile(r"(?i)portal|kde|polkit|parola|captcha|ekran\s+paylaş|uzaktan\s+denetim|root|yönetici")
_NOT_DONE_RE = re.compile(
    r"(?i)(?:\w+(?:a|e)ma(?:dı|dım|z|m|yacağım)\w*|\w+(?:a|e)me(?:di|dim|z|m|yeceğim)\w*|yapılmadı|gerek\w*|yok\b|engel\w*)")


_READ_ONLY_USER_REQUEST_RE = re.compile(
    r"(?:salt[\s-]*okunur|hiçbir\s+(?:değişiklik|şey)\s+(?:yapma|kurma|indirme|silme|değiştirme)|"
    r"değişiklik\s+yapma(?:dan)?|dokunma(?:dan)?|kurma(?:dan)?\s+incele|sadece\s+(?:kontrol\s+et|incele|bak|söyle|listele))",
    re.IGNORECASE,
)


def unfounded_access_claim(text: str, rt_records: list[Any], user_prompt: str = "") -> bool:
    """The answer says it may not write, but no tool ever refused or failed.

    The provider's own shell is read-only by design; Yaver's tools are not part of it. Believing the shell's notice
    without trying a tool leaves permitted work undone.
    When the user explicitly asked for a read-only check without changes, confirming "salt okunur yapıldı;
    hiçbir değişiklik yapılmadı" is fulfilling the request, NOT an unfounded access refusal.
    """
    if user_prompt and _READ_ONLY_USER_REQUEST_RE.search(str(user_prompt)):
        return False
    if any(getattr(r, "denied", False) or not getattr(r, "ok", True) for r in rt_records):
        return False
    return any(_ACCESS_CLAIM_RE.search(s) and _NOT_DONE_RE.search(s) for s in re.split(r"(?<=[.!?])\s+|\n+", str(text or "")))


def collect_open_criteria(
    text: str,
    rt_records: list[Any],
    plan_items: list[dict[str, Any]] | None = None,
    unresolved_items: list[dict[str, Any]] | None = None,
    user_prompt: str = "",
    *,
    verified_steps: dict[str, str] | None = None,
) -> tuple[list[Criterion], bool, bool]:
    """Return (open criteria, recoverable web failure, plan blocked) from the *latest* evidence only."""
    out: list[Criterion] = []
    has_blocked_plan = False
    # Bind each declared completion to a separate verified result. A plan
    # update is a claim, never evidence and never permission to run a tool.
    requested = {str(step["verify_with"]) for step in plan_items or []
                 if isinstance(step, dict) and step.get("verify_with")}
    evidence = {}
    for record in rt_records if requested else ():
        cap = getattr(record, "capability", "")
        if (cap in requested and cap != "task.update_plan" and getattr(record, "ok", False)
                and getattr(record, "verified", None) is True and not getattr(record, "denied", False)):
            evidence.setdefault(cap, set()).add(_fingerprint(record))
    for item in (plan_items or []):
        if not isinstance(item, dict):
            continue
        st = str(item.get("status") or "").strip().lower()
        title = str(item.get("title") or item.get("step") or "").strip()
        if st == "blocked":
            has_blocked_plan = True
            if title:
                out.append(Criterion("plan:" + title.casefold()[:120], f"Engellenen plan adımı: {title}", "plan"))
        elif st == "completed" and title and item.get("verify_with"):
            cap = str(item["verify_with"])
            if evidence.get(cap):
                evidence[cap].pop()
                if verified_steps is not None:
                    verified_steps["plan:" + title.casefold()[:120]] = title
            else:
                out.append(Criterion("plan:" + title.casefold()[:120],
                                     f"Plan adımının kanıtı eksik ({cap}): {title}", "plan"))
        elif st in ("pending", "in_progress") and title:
            out.append(Criterion("plan:" + re.sub(r"\s+", " ", title.casefold())[:120],
                                 f"Tamamlanmamış plan adımı: {title}", "plan"))

    defect_matches = _DEFECT_OR_INCOMPLETE_RE.findall(text)
    if defect_matches:
        unique_defects = list(dict.fromkeys(m.strip() for m in defect_matches if m.strip()))[:3]
        out.append(Criterion("text:defect:" + "|".join(d.casefold() for d in unique_defects),
                             f"Tespit edilen kusur/eksiklik: {', '.join(unique_defects)}", "text"))
    elif declared_partial(text):
        out.append(Criterion("text:partial", "Önceki yanıtta kullanıcının istediği sonucun bir bölümü eksik bildirildi.", "text"))

    if missing := left_missing(rt_records):
        out.append(Criterion("tool:missing:" + missing.casefold(), way_on(missing), "tool"))

    placeholder_matches = _PLACEHOLDER_ARTIFACT_RE.findall(text)
    if placeholder_matches:
        ph_clean = list(dict.fromkeys(m.strip() for m in placeholder_matches if m.strip()))[:3]
        out.append(Criterion(
            "artifact:placeholder",
            f"Taslakta temizlenmemiş yer tutucu, eski etiket veya doğrulanmamış önizleme var: {', '.join(ph_clean)}",
            "artifact",
        ))

    latest_video_verify = next(
        (r for r in reversed(rt_records) if getattr(r, "capability", "") == "video.verify_output"),
        None,
    )
    if latest_video_verify is not None:
        vdata = getattr(latest_video_verify, "data", None)
        if isinstance(vdata, dict) and (vdata.get("static_screen_detected") or getattr(latest_video_verify, "verified", None) is False):
            out.append(Criterion(
                "video:static_or_unverified",
                "Üretilen videoda sahne/menü değişimi doğrulanmadı veya hareketsiz ekran tespit edildi; "
                "gerçek arayüz gezintisiyle yeniden çek ve doğrula.",
                "video",
            ))

    latest_preview = next(
        (r for r in reversed(rt_records) if getattr(r, "capability", "") == "browser.verify_preview_images"),
        None,
    )
    if latest_preview is not None and getattr(latest_preview, "verified", None) is not True:
        prev_summary = str(getattr(latest_preview, "summary_tr", "") or "")
        user_wants_images = bool(re.search(r"\b(?:görsel|gorsel|resim|diyagram|şema|sema|grafik|fotoğraf|ekran\s+görüntüsü)\b", str(user_prompt or ""), re.IGNORECASE))
        if user_wants_images or "expected_count: en az 1" not in prev_summary:
            out.append(Criterion("preview", "Önizlemedeki beklenen görseller henüz doğrulanmadı.", "preview"))

    latest_tool_ok: dict[str, bool] = {}
    for _r in rt_records:
        _rc = str(getattr(_r, "capability", "") or "")
        if _rc:
            latest_tool_ok[_rc] = bool(getattr(_r, "ok", False) and not getattr(_r, "denied", False))
    for u in (unresolved_items or [])[:3]:
        if not isinstance(u, dict):
            continue
        cap_u = str(u.get("capability") or "")
        if cap_u and not latest_tool_ok.get(cap_u, False):
            out.append(Criterion("tool:" + cap_u, f"Doğrulanmamış adım: {humanize_capability(cap_u)}", "tool"))
        elif cap_u in _TRANSIENT_INPUT or cap_u == "desktop.run_batch":
            out.append(Criterion("tool:" + cap_u, f"{_UNREAD_STEP}: {humanize_capability(cap_u)}. Girdiyi "
                                 "yineleme; önce ekranı oku ve istenen sonuca ulaşıldığını denetle.", "tool"))

    def _record_partial_web_failure(rec: Any) -> bool:
        cap = str(getattr(rec, "capability", "") or "")
        if not cap.startswith("web."):
            return False
        if not getattr(rec, "ok", True):
            return True
        data = getattr(rec, "data", None)
        return isinstance(data, dict) and int(data.get("read_failed") or 0) > 0

    caps = [str(getattr(r, "capability", "") or "") for r in rt_records]
    web_recoverable_failure = any(_record_partial_web_failure(r) for r in rt_records)
    web_failed = any(c.startswith("web.") and not getattr(r, "ok", True) for c, r in zip(caps, rt_records))
    web_succeeded = any(c.startswith("web.") and getattr(r, "ok", False) for c, r in zip(caps, rt_records))
    browser_tried = any(c.startswith("browser.") or c == "desktop.open_url" for c in caps)
    drafting_attempted = any(_wrote_content(r) for r in rt_records)
    browser_or_desktop_nav = any(c in ("desktop.open_url", "desktop.focus_app", "browser.navigate") for c in caps)
    is_creation_request = bool(_CREATION_TASK_RE.search(str(user_prompt or "")))

    if web_failed and not web_succeeded and not browser_tried and not out:
        out.append(Criterion("web:fallback",
            "Web araması/erişimi başarısız oldu ancak görünür tarayıcı yedeği (browser.*/desktop.open_url) henüz denenmedi.", "web"))
    elif web_recoverable_failure and not drafting_attempted and (
        is_creation_request or bool(_RESEARCH_TIMEOUT_OR_ACCESS_RE.search(text))
    ):
        out.append(Criterion("web:recover",
            "Kurtarılabilir web/sayfa zaman aşımı veya arama hatası sonrası görev erken sonlandı; "
            "alternatif arama yolları, görünür tarayıcı yedeği veya güvenilir alternatif kaynaklarla tamamlanabilir.", "web"))
    elif is_creation_request and browser_or_desktop_nav and not drafting_attempted and not out:
        out.append(Criterion("creation:draft",
            "Hedef tarayıcı/düzenleyici açıldı ancak istenen taslak/içerik henüz yazılmadı ve görsel olarak doğrulanmadı.", "creation"))
    return out, web_recoverable_failure, has_blocked_plan


# ---------------------------------------------------------------- criteria ledger (2026-12-12)

_OBSERVATION_PREFIXES = (
    "desktop.capture_screen", "desktop.inspect_region", "desktop.get_app_state", "desktop.list_windows",
    "desktop.focused_window", "desktop.screenshot", "desktop.screen_share_status", "browser.screenshot",
    "browser.snapshot", "browser.read", "tasks.history",
)


# The user made stopping conditional ("... varsa dur / bana söyle") and the agent reports it stopped for that reason.
_USER_STOP_CONDITION_RE = re.compile(
    r"\b(?:varsa|olursa|görürsen|çıkarsa|bulursan|ise)\b[^.\n]{0,100}?"
    r"\b(?:dur|durdur|bırak|devam\s+etme|sor|söyle|haber\s+ver|bildir)\b",
    re.IGNORECASE,
)
_STOPPED_AS_INSTRUCTED_RE = re.compile(
    r"(?:durdum|bıraktım|devam\s+etmedim|dokunmadan|dokunmadım|değiştirmeden\s+bıraktım|işlem\s+yapmadım)",
    re.IGNORECASE,
)


# "devam", "bir daha dene", "niye duruyon", "yarım kalan görevden devam et" ... optionally followed by a short hint: the same task goes on.
_CONTINUE_COMMAND_RE = re.compile(
    r"^\s*(?:hadi\s+|lütfen\s+|yaver[, ]+)?(?:"
    r"devam(?:\s+et\w*)?(?:\s+(?:lütfen|hadi))?|"
    r"kaldığın\s+yerden(?:\s+devam(?:\s+et\w*)?)?|"
    r"(?:(?:yarım\s+kalan|az\s+önceki|önceki|eski|asıl)\s+)(?:görev|iş)(?:in)?(?:den|e|i)?\s+(?:devam(?:\s+et\w*)?|sürdür\w*|dön\w*)|"
    r"sürdür\w*|"
    r"(?:bir\s+daha|tekrar|yeniden)\s+dene\w*|(?:niye|neden)\s+dur\w*"
    r")(?:\s+(?:niye|neden)\s+dur\w*)?(?:\s*[,.;:!?-]\s*(?P<hint>.*))?\s*[.!?]*\s*$",
    re.IGNORECASE | re.DOTALL,
)


def is_continue_command(text: str) -> bool:
    """A short instruction to keep going with the previous task (a hint after a comma is allowed)."""
    t = str(text or "").strip()
    if not t or len(t) > 240:
        return False
    m = _CONTINUE_COMMAND_RE.match(t)
    return bool(m) and len((m.group("hint") or "").split()) <= 25


# The user explicitly asked Yaver to carry out an external send/add/invite (imperative, not "gönderme").
_REQUESTED_EXTERNAL_ACTION_RE = re.compile(
    r"\b(?:istek|mesaj|davet|yorum|e-?posta|arkadaş\w*|teklif|başvuru)\w*\b[^.\n]{0,60}?"
    r"\b(?:gönder|yolla|at|ekle|ilet)(?:in|iniz|sene|ver)?\b",
    re.IGNORECASE,
)

# Generic method families offered when a round made no progress (tool names as the model sees them).
_METHOD_FAMILIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("erişilebilirlik ağacından öğe adlarını/değerlerini oku (`desktop_get_app_state`, sonra `desktop_perform_action`)",
     ("desktop.get_app_state", "desktop.perform_action")),
    ("öğenin üzerine gel ve açılan ipucu/kartı oku (`desktop_hover`, wait_ms 1200–2000)", ("desktop.hover",)),
    ("listeyi kaydırıp yeni görünen bölümü oku (`desktop_scroll` + `desktop_inspect_region`)", ("desktop.scroll",)),
    ("klavyeyle gez (`desktop_press_key`: Tab/ok tuşları/PageDown/Ctrl+F arama)", ("desktop.press_key",)),
    ("aynı içeriğin web sürümünü kullan (kamusal sayfa için `web_read_page`, hesap gerekiyorsa normal tarayıcıda "
     "`desktop_open_url`)", ("web.read_page", "web.read_pages", "desktop.open_url", "browser.navigate")),
    ("hedef öğeyi metniyle bul (`browser_discover_elements` / ekranda bölge yakınlaştırma `desktop_inspect_region` "
     "zoom)", ("browser.discover_elements",)),
    ("görsel/dosya aktarımı için alternatif yol dene (aynı başarısız yapıştırmayı tekrarlama: `browser_upload_file`, "
     "`desktop_file_dialog_select`, `desktop_paste_image` veya harici aktarım `media_transfer_image`)",
     ("desktop.paste_image", "browser.upload_file", "desktop.file_dialog_select", "media.transfer_image")),
    ("görsel kalite/çeşitlilik uyarısında farklı kompozisyon ve görsel türüyle yeniden üret (`media_generate_image` / `media_generate_images_batch` / `media_edit_image`)",
     ("media.generate_image", "media.generate_images_batch", "media.edit_image")),
    ("Yaver'in kendi arayüzünü tanıtım/gösterim amacıyla salt-okunur gezmek için `desktop_navigate_yaver_showcase` kullan "
     "(fiziksel tıklama Yaver'in kendi penceresinde güvenlik gereği kapalıdır)", ("desktop.navigate_yaver_showcase",)),
)


_PENDING_USER_FLAGS = (
    "requires_portal_consent",
    "requires_screen_share",
    "requires_approval",
    "awaiting_approval",
    "authorization_required",
    "awaiting_authorization",
    "ui_approval_card_opened",
    "deferred_due_to_active_game",
    "user_takeover",
)


@dataclass(frozen=True)
class TurnRelation:
    """Relationship between an incoming user utterance and the prior task lifecycle."""

    kind: str  # "cancel" | "approval_reply" | "active_task_followup" | "new_independent_task"
    reason: str
    explicit_continuation: bool = False
    anaphoric: bool = False


_REDIRECT_PREFIX_RE = re.compile(r"^\s*y[öo]nlendir\s*:", re.IGNORECASE)
_CANCEL_UTTERANCE_RE = re.compile(
    r"^\s*(?:(?:yaver|tamam|hay[ıi]r|yok|l[üu]tfen|art[ıi]k|hadi)\s*[, ]*\s*){0,2}"
    r"(?:(?:g[öo]revi|i[şs]lemi|bunu|onu|[şs]unu)\s+)?"
    r"(?:iptal(?:\s+et\w*)?|vazge[çc](?:tim|iyorum|elim)?|durdur\w*|dur\b|b[ıi]rak(?:\s+(?:bunu|onu|[şs]unu|gitsin))?|"
    r"bo[şs]ver\w*|gerek\s+yok|yapma(?:\s+art[ıi]k)?|istemiyorum|cancel|stop|abort)"
    r"(?:\s+(?:bunu|onu|[şs]unu|i[şs]lemi|g[öo]revi|l[üu]tfen|art[ıi]k|tamam|yaver)){0,2}\s*[.!?…]*\s*$",
    re.IGNORECASE,
)
_STOP_COMMAND_RE = re.compile(
    r"^\s*(?:(?:hey|yaver|tamam|hay[ıi]r|l[üu]tfen|art[ıi]k|hadi)\s*[, ]*\s*){0,2}(?:(?:g[öo]revi|i[şs]lemi|bunu|onu|[şs]unu|her\s*[şs]eyi)\s+)?"
    r"(?:(?P<stop>dur(?:\s+dur)?|durdur(?:un|sana|abilir\s+misin)?|stop)|iptal(?:\s+et)?|vazge[çc](?:tim|iyorum)?|cancel|abort)"
    r"(?:\s+(?:bunu|onu|i[şs]lemi|g[öo]revi|l[üu]tfen|art[ıi]k|bi|yaver))?\s*[.!…]*\s*$", re.IGNORECASE)


def is_stop_command(text: str, *, card_open: bool = False) -> bool:
    """Nothing but "stop": the running work ends now, without asking the model. While an approval card is open,
    "iptal" and "vazgeçtim" answer the card; only "dur" stops everything."""
    m = _STOP_COMMAND_RE.match(str(text or ""))
    return bool(m and (m.group("stop") or not card_open))


_APPROVAL_OR_CHOICE_REPLY_RE = re.compile(
    r"^\s*(?:(?:yaver|tamam|peki|olur)\s*[, ]*\s*)?"
    r"(?:"
    r"evet(?:\s+(?:onayl[ıi]yorum|onayla|yap|ba[şs]lat|devam(?:\s+et)?|olur|tamam|uygula))?|"
    r"hay[ıi]r(?:\s+(?:reddediyorum|reddet|yapma|istemiyorum|olmaz))?|"
    r"onayl[ıi]yorum|onayla(?:\s+(?:l[üu]tfen|bunu|i[şs]lemi))?|kabul(?:\s+ediyorum)?|izin\s+veriyorum|"
    r"reddet|reddediyorum|olmaz|istemiyorum|tamam|olur|peki|uygula|ba[şs]lat|devam(?:\s+et)?|"
    r"[1-9](?:\s*\.?\s*(?:se[çc]enek|madde|olsun|uygula|se[çc]|tercih\w*))?|"
    r"[a-d](?:\s*[.)]|\s+(?:se[çc]ene[ğg]i|olsun|uygula))|"
    r"(?:ilk|birinci|ikinci|[üu][çc][üu]nc[üu]|son)(?:si|s[ıi]|ni|n[ıi])?(?:\s+(?:se[çc]enek|olsun|uygula|se[çc]))?"
    r")\s*[.!?…]*\s*$",
    re.IGNORECASE,
)
_INDEPENDENT_ACTION_OBJECT_RE = re.compile(
    r"(?i)(?:"
    r"\b\w{3,}\s+(?:a[çc]|kapat|ara|ara[şs]t[ıi]r|kur|y[üu]kle|kald[ıi]r|sil|g[üu]ncelle|kontrol\s+et|"
    r"g[öo]ster|listele|yaz|olu[şs]tur|haz[ıi]rla|kaydet|indir|g[öo]nder|oku|hesapla|[çc]evir|"
    r"bul|ba[şs]lat|oynat|[çc]al|[öo]l[çc]|denetle|tara)\b|"
    r"\b(?:saat\s+ka[çc]|hava\s+nas[ıi]l|bug[üu]n\s+tarih|ay[ıi]n\s+ka[çc][ıi]|hangi\s+g[üu]ndeyiz|g[üu]nlerden\s+ne)\b|"
    r"\b(?:nedir|ka[çc]\s+(?:derece|gb|tl|dolar|euro))\b"
    r")"
)
_ANAPHORIC_FOLLOWUP_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:bunu|bunlar[ıi]|bunun|buna|bunda|bundan|onu|onlar[ıi]|onun|ona|onda|ondan|"
    r"[şs]unu|[şs]unlar[ıi]|[şs]unun|[şs]una|ayn[ıi]|ayn[ıi]s[ıi]n[ıi]|ayn[ıi]s[ıi]ndan|"
    r"[öo]nceki|[öo]ncekini|di[ğg]erini|di[ğg]erlerini|[öo]tekini|s[ıi]radaki|s[ıi]radakini|"
    r"az\s+[öo]nceki|son\s+(?:yazd[ıi][ğg][ıi]n|olu[şs]turdu[ğg]un|haz[ıi]rlad[ıi][ğg][ıi]n))\b|"
    r"\bd[ae]\s+ekle\w*|\bek\s+olarak\b|"
    r"\byerine\s+\S+(?:\s+\S+){0,4}\s+(?:kullan\w*|yaz\w*|koy\w*|yap\w*|se[çc]\w*|getir\w*)\b"
    r")"
)
# A definite part of the work in progress ("son cümleyi", "içeriği", "listeye"), at the start of the sentence. A place
# before it ("klasöründeki görselleri") or an indefinite object ("bir e-posta metni") names something else.
_WORK_PART_RE = re.compile(
    r"(?i)^\s*(?:(?!bana\b|bir\b|yeni\b|\S*[dt][ae]ki\b)\S+\s+){0,2}?"
    r"(?P<part>ba[şs]l[ıi][ğg]|i[çc]eri[ğg]|c[üu]mle|kelime|paragraf|madde|liste|giri[şs]|sonu[çc]|metn|yaz[ıi]|a[çc][ıi]klama|"
    r"taslak|tasla[ğg]|sat[ıi]r|etiket|g[öo]rsel)(?:ler|lar)?(?:[yns]?[ıiuü]n?[ıi]?|[yn]?[ae])\b(?!\s+(?:nedir|ne\s+demek))"
)
# "Alışveriş listesi hazırla", "Spotify çalma listesini aç", "kedi görseli oluştur": something new, not a part of the work.
_NEW_THING_RE = re.compile(
    r"(?i)^\s*(?!(?:ilk|son|birinci|ikinci|[üu][çc][üu]nc[üu]|d[öo]rd[üu]nc[üu]|bu|[şs]u|o|ana|alt|[üu]st|giri[şs]|konu(?:nun)?)\b)\S+\s+"
    r".*\b(?:haz[ıi]rla|olu[şs]tur|a[çc]|oynat|[çc]al|[çc]iz|[üu]ret|ara|bul|indir)\w{0,3}(?:\s+(?:m[ıi]s[ıi]n|olur\s+mu|l[üu]tfen))?\s*[.!?]*\s*$"
)
_SHORT_REFINEMENT_RE = re.compile(
    r"(?i)\b(?:t[üu]rk[çc]e\s+yap\w*|ingilizce\s+yap\w*|k[ıi]salt\w*|uzat\w*|[öo]zetle\w*|"
    r"d[üu]zelt\w*|sadele[şs]tir\w*|maddele\w*|genişlet\w*|detayland[ıi]r\w*|"
    r"(?:yeniden|tekrar|ba[şs]tan)\s+yaz\w*|bi[çc]imlendir\w*)\b"
)

_OPEN_TASK_STATUSES = frozenset({
    "in_progress", "running", "partial", "paused", "interrupted", "failed",
    "awaiting_approval", "awaiting_authorization",
})
_CLOSED_TASK_STATUSES = frozenset({"completed", "cancelled"})


_SIDE_QUESTION_RE = re.compile(
    r"(?i)(?:\?\s*$|\b(?:nedir|kimdir|ne\s+demek|ne\s+i[şs]e\s+yarar|ne\s+zaman|nas[ıi]l|neden|ni[çc]in|hangi|"
    r"ka[çc](?:[ıi]nc[ıi])?|kim|nerede|fark[ıi]\s+ne)\b)"
)
_COMMAND_VERB_RE = re.compile(
    r"(?i)\b(?:a[çc]|kapat|kur|y[üu]kle|kald[ıi]r|sil|g[üu]ncelle|olu[şs]tur|haz[ıi]rla|kaydet|indir|g[öo]nder|ba[şs]lat|"
    r"oynat|[çc]al|t[ıi]kla|yaz|payla[şs]|yay[ıi]nla|ta[şs][ıi]|kopyala|ara[şs]t[ıi]r|denetle|tara|[çc]evir|d[öo]n[üu][şs]t[üu]r|"
    r"bul|g[öo]ster|listele|ara|oku|hesapla|(?:kontrol|test|takip)\s+e[dt]|[çc]iz|durdur|ge[çc]|yap|[öo]l[çc])"
    r"(?:[ıiuü]?n[ıiuü]z|s[ae]na|[ıi]ver|(?:[ae]?[ıiuü]?r|y?[ae]bilir)\s+m[ıiuü]s[ıiuü]n(?:[ıiuü]z)?)?"
    r"(?:\s+(?:olur\s+mu|l[üu]tfen|bana))?\s*[.!?]*\s*$"
)


_PROGRESS_QUESTION_RE = re.compile(
    r"(?i)^\s*(?:(?:yaver|peki|ee|[şs]imdi|bu\s+arada)[, ]+)?(?:[şs]u\s+an(?:da)?\s+|[şs]imdi\s+|orada\s+)?(?:"
    r"ne\s+yap[ıi]yo(?:r?sun|n)|ne\s+durumdas[ıi]n|hangi\s+a[şs]amadas[ıi]n|nerede\s+kald[ıi]n|ne(?:re)?ye\s+geldin|"
    r"(?:daha\s+)?ne\s+kadar\s+(?:i[şs]in\s+|s[üu]re(?:n)?\s+|zaman[ıi]n\s+)?(?:kald[ıi]|var|s[üu]rer|s[üu]recek)|"
    r"bitti\s+mi|bitiyor\s+mu|(?:i[şs]|g[öo]rev)\s+ne\s+durumda"
    r")(?:\s+(?:[şs]u\s+an(?:da)?|[şs]imdi|orada|yaver))?\s*[?.!]*\s*$"
)


def names_earlier_task(text: str) -> bool:
    """"Önceki işine devam et": the task that was put aside, not simply the last one."""
    return bool(re.search(r"(?i)\b(?:[öo]nceki|yar[ıi]m|eski|as[ıi]l|ilk|b[ıi]rakt[ıi][ğg][ıi]n|kald[ıi][ğg][ıi]n)\b", str(text or "")))


def is_progress_question(text: str) -> bool:
    """"Ne yapıyorsun", "ne kadar işin kaldı": Yaver knows this itself, no model has to be asked."""
    return bool(_PROGRESS_QUESTION_RE.match(str(text or "")))


def is_side_question(text: str) -> bool:
    """A short question that only wants an answer ("bu arada pull request nedir"): the running work can go on."""
    raw = str(text or "").strip()
    return (len(raw) <= 200 and len(raw.split()) <= 20 and bool(_SIDE_QUESTION_RE.search(raw))
            and not _COMMAND_VERB_RE.search(raw))


def classify_turn_relation(
    text: str,
    *,
    active_turn_running: bool = False,
    last_task_status: str = "",
    active_goal: str = "",
    pending_approval: bool = False,
    pending_collaboration: bool = False,
    has_resumable_checkpoint: bool = False,
) -> TurnRelation:
    """Classify an incoming user utterance against the current task lifecycle (fail-closed to new task)."""
    raw = str(text or "").strip()
    if not raw:
        return TurnRelation(kind="new_independent_task", reason="empty_input")

    st = str(last_task_status or "").strip().lower()
    has_goal = bool(str(active_goal or "").strip())
    has_open_task = bool(
        active_turn_running
        or pending_approval
        or pending_collaboration
        or has_resumable_checkpoint
        or st in _OPEN_TASK_STATUSES
    )
    has_delivered_task = bool(st == "completed" and has_goal)

    # 1. Explicit cancellation when an active turn, approval, collaboration, or resumable task exists
    if has_open_task and _CANCEL_UTTERANCE_RE.match(raw):
        return TurnRelation(kind="cancel", reason="explicit_cancel")

    # 1b. A correction of the work in progress must never cancel it as an unrelated new command.
    part = _WORK_PART_RE.match(raw) if active_turn_running else None
    if part and not (raw[:part.start("part")].strip() and _NEW_THING_RE.match(raw)):
        return TurnRelation(kind="active_task_followup", reason="part_of_running_work")

    # 2. Approval / collaboration reply when an approval card or collaboration choice is open
    if pending_approval or pending_collaboration:
        if _APPROVAL_OR_CHOICE_REPLY_RE.match(raw) and not _INDEPENDENT_ACTION_OBJECT_RE.search(raw):
            return TurnRelation(kind="approval_reply", reason="pending_decision_reply")
        # Even if a message is brief while awaiting approval, an independent action verb+object starts a new task
        if _INDEPENDENT_ACTION_OBJECT_RE.search(raw) and not _ANAPHORIC_FOLLOWUP_RE.search(raw):
            return TurnRelation(kind="new_independent_task", reason="independent_action_during_pending_decision")

    # 3. Explicit mid-task redirection prefix ("Yönlendir: ...")
    if _REDIRECT_PREFIX_RE.match(raw):
        return TurnRelation(
            kind="active_task_followup",
            reason="explicit_redirect_prefix",
            explicit_continuation=True,
        )

    # 4. Explicit continuation command ("devam et", "kaldığın yerden", "bir daha dene", ...)
    if is_continue_command(raw):
        if has_open_task or (has_delivered_task and st != "cancelled"):
            return TurnRelation(
                kind="active_task_followup",
                reason="explicit_continuation_command",
                explicit_continuation=True,
            )

    # 5. Strong anaphoric reference / additive / replacement / concise deliverable refinement
    if has_open_task or has_delivered_task:
        if _ANAPHORIC_FOLLOWUP_RE.search(raw):
            return TurnRelation(
                kind="active_task_followup",
                reason="anaphoric_or_constraint_followup",
                anaphoric=True,
            )
        words = raw.split()
        if _SHORT_REFINEMENT_RE.search(raw) and len(words) <= 5:
            return TurnRelation(
                kind="active_task_followup",
                reason="concise_deliverable_refinement",
                anaphoric=True,
            )

    # 5b. Active in-flight turn mid-task steering (Part 6E): while a task is actively running,
    # a plain constraint/style/content adjustment ("başlığa yıl ekle", "görselleri eşit boyutta yap")
    # steers the running task unless it explicitly initiates an unrelated independent command.
    if active_turn_running and not _INDEPENDENT_ACTION_OBJECT_RE.search(raw):
        return TurnRelation(
            kind="active_task_followup",
            reason="active_turn_mid_task_steering",
        )

    # 6. Default fail-closed: independent new task (especially when previous task completed/cancelled)
    if st in _CLOSED_TASK_STATUSES:
        return TurnRelation(kind="new_independent_task", reason=f"previous_task_{st}")
    return TurnRelation(kind="new_independent_task", reason="no_followup_tie")
_SITE_BLOCK_FLAGS = ("captcha_detected", "blocked_by_captcha")
_NAVIGATION_CAPS = ("desktop.open_url", "desktop.open_local_device", "browser.navigate", "desktop.focus_app")


_ISOLATED_PREFIXES = ("browser.", "web.")
_USER_BROWSER_CAPS = ("desktop.open_url", "desktop.focus_app", "desktop.activate_window")


def _site_blocked(rec: Any) -> bool:
    data = getattr(rec, "data", None)
    data = data if isinstance(data, dict) else {}
    return any(data.get(flag) for flag in _SITE_BLOCK_FLAGS) or bool(
        not getattr(rec, "ok", False) and _GENUINE_BLOCKER_RE.search(str(getattr(rec, "summary_tr", "") or "")))


def isolated_wall_only(rt_records: list[Any]) -> bool:
    """Every bot wall met so far belongs to Yaver's own separate browser while the user's browser was reached.

    Such a wall closes that method, not the request: the user's signed-in page is still open (2026-12-20: the
    forum's "new topic" button was on screen, yet the turn ended because the separate browser met a CAPTCHA)."""
    walls = [rec for rec in rt_records if not getattr(rec, "denied", False) and _site_blocked(rec)]
    return bool(walls) and all(
        str(getattr(rec, "capability", "")).startswith(_ISOLATED_PREFIXES) for rec in walls) and any(
        getattr(rec, "ok", False) and str(getattr(rec, "capability", "")) in _USER_BROWSER_CAPS for rec in rt_records)


# "tarayıcıda aç", "Brave'de bak": the user named their own browser as the place of the work.
_OWN_BROWSER_RE = re.compile(
    r"(?i)\b(?:taray[ıi]c[ıi](?:m|n)?(?:da|dan|[ıi]nda|[ıi]mda|y[ıi])|(?:brave|firefox|chrome|chromium|vivaldi|edge)['’]?\s?(?:de|da|te|ta|i|ı))\b")


_NOT_OWN_BROWSER_RE = re.compile(
    r"(?i)(?:taray[ıi]c[ıi]\w*|brave|firefox|chrome|chromium|vivaldi|edge)(?:['’]\w+)?\s+(?:\w+\s+)?(?:a[çc]|kullan|dokun)ma\w*")


def own_browser_untried(rt_records: list[Any], user_prompt: str) -> bool:
    """The user asked for the page in their browser, but only Yaver's separate browser was tried and met a bot wall.

    Opening the page where it was asked for is not a way around the wall: a check shown there is left to the user."""
    walls = [rec for rec in rt_records if _site_blocked(rec)]
    asked = bool(_OWN_BROWSER_RE.search(user_prompt or "")) and not _NOT_OWN_BROWSER_RE.search(user_prompt or "")
    return bool(walls and asked) and all(
        not getattr(rec, "denied", False) and str(getattr(rec, "capability", "")).startswith(_ISOLATED_PREFIXES) for rec in walls
    ) and not any(str(getattr(rec, "capability", "")) in _USER_BROWSER_CAPS for rec in rt_records)


def _stopping_blocker(rt_records: list[Any], user_prompt: str = "") -> bool:
    """A blocker that really ends the request, judged on the latest evidence.

    - Something waiting for the user (Portal consent, approval card, game in progress) always stops.
    - A CAPTCHA/bot wall in one method stops only if no later navigation succeeded by another method
      (the user's normal browser can still be used; Yaver never solves the CAPTCHA itself).
    - A user's denial of one tool is not a stop: it is a constraint (see CompletionLedger.denied).
    """
    separate_only = isolated_wall_only(rt_records) or own_browser_untried(rt_records, user_prompt)
    for i, rec in enumerate(rt_records):
        data = getattr(rec, "data", None)
        data = data if isinstance(data, dict) else {}
        if getattr(rec, "denied", False):
            continue
        if any(data.get(flag) for flag in _PENDING_USER_FLAGS):
            return True
        later_nav_ok = any(
            getattr(r, "ok", False) and str(getattr(r, "capability", "")) in _NAVIGATION_CAPS
            for r in rt_records[i + 1:])
        if _site_blocked(rec) and not later_nav_ok and not separate_only:
            return True
    return False


def _policy_limited(rec: Any) -> bool:
    """A tool call that Yaver's security policy refused, or whose result the policy deliberately limited.
    Recoverable parameter/workspace/not-found PolicyErrors are NOT hard security boundaries."""
    summary = str(getattr(rec, "summary_tr", "") or "")
    if _RECOVERABLE_TOOL_ERROR_RE.search(summary):
        return False
    data = getattr(rec, "data", None)
    if isinstance(data, dict):
        if data.get("recoverable_error") is True:
            return False
        if data.get("policy_limited") is True:
            return True
        if data.get("denial_source") == "yaver_policy":
            return True
    if not getattr(rec, "ok", False) and (
        summary.startswith("PolicyError")
        or ": PolicyError:" in summary
        or "[Yetki kaynağı: Yaver politikası]" in summary
    ):
        return True
    return False


def _fingerprint(rec: Any) -> str:
    raw_digest = getattr(rec, "arguments_digest", "")
    digest = raw_digest if isinstance(raw_digest, str) else ""
    raw_targets = getattr(rec, "targets", ())
    targets = tuple(str(t) for t in raw_targets) if isinstance(raw_targets, (tuple, list)) else ()
    return f"{getattr(rec, 'capability', '')}|{digest}|{'|'.join(targets)}"


@dataclass
class CompletionLedger:
    """Per-request completion state shared by every provider (Codex, Antigravity ACP, OpenAI API).

    - The task is a set of measurable criteria (plan steps, unverified tool outcomes, open self-reported gaps,
      preview/draft conditions). Only criteria derived from the *latest* round's evidence can be open, so a
      resolved or stale problem from an earlier round never triggers another round.
    - A met criterion stays met; verified evidence is kept for the whole request.
    - Progress means an open criterion closed or a new verified state change happened. Re-reading the same
      evidence (screenshots, window lists, accessibility trees) is not progress.
    - No progress once: switch method. No progress twice: stop and report. The round budget is never raised.
    """
    user_prompt: str = ""
    met: dict[str, str] = field(default_factory=dict)
    open: dict[str, str] = field(default_factory=dict)
    evidence: dict[str, str] = field(default_factory=dict)
    rounds: int = 0
    stagnant: int = 0
    record_count: int = 0
    denied: set[str] = field(default_factory=set)
    denied_reasons: dict[str, str] = field(default_factory=dict)
    attempted_open: dict[str, int] = field(default_factory=dict)
    tried_caps: dict[str, int] = field(default_factory=dict)
    resumed: int = 0
    last_reason: str = ""
    user_hints: list[str] = field(default_factory=list)
    contract_criteria: list[dict[str, Any]] = field(default_factory=list)
    checked_steps: dict[str, str] = field(default_factory=dict)
    checkpoint_id: str = ""
    checkpoint_completed_steps: list[str] = field(default_factory=list)
    checkpoint_artifacts: list[dict[str, Any]] = field(default_factory=list)
    checkpoint_written_files: list[str] = field(default_factory=list)
    checkpoint_side_effects: list[dict[str, Any]] = field(default_factory=list)
    checkpoint_failed_methods: list[dict[str, Any]] = field(default_factory=list)
    checkpoint_findings: list[str] = field(default_factory=list)
    checkpoint_precondition_warnings: list[str] = field(default_factory=list)
    checkpoint_provider: str = ""
    checkpoint_interruption_reason: str = ""
    checkpoint_step_ledger: list[dict[str, Any]] = field(default_factory=list)
    checkpoint_uncertain_steps: list[dict[str, Any]] = field(default_factory=list)
    _force_strategy_switch: bool = False

    def attach_contract_criteria(self, criteria: list[dict[str, Any]] | None) -> None:
        if not criteria:
            return
        existing = {str(c.get("criterion_id") or "") for c in self.contract_criteria}
        for c in criteria:
            cid = str(c.get("criterion_id") or "")
            if cid and cid not in existing:
                self.contract_criteria.append(dict(c))
                existing.add(cid)

    def attach_checkpoint(
        self,
        checkpoint: dict[str, Any] | None,
        *,
        precondition_report: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Bind a persisted task checkpoint to this ledger so resumed/continued turns never repeat work."""
        if not isinstance(checkpoint, dict) or not checkpoint:
            return {"ok": False, "can_resume": False, "blocking_reasons": [], "warnings": []}
        from .task_context import verify_resume_preconditions

        report = precondition_report or verify_resume_preconditions(checkpoint)
        self.checkpoint_id = str(checkpoint.get("checkpoint_id") or self.checkpoint_id)[:64]
        if not self.user_prompt and checkpoint.get("goal"):
            self.user_prompt = str(checkpoint.get("goal") or "").strip()
        self.checkpoint_provider = str(checkpoint.get("provider") or self.checkpoint_provider)[:48]
        self.checkpoint_interruption_reason = str(
            checkpoint.get("interruption_reason") or self.checkpoint_interruption_reason
        )[:48]

        # Completed steps -> preserve & mark met so they are never redone
        for raw_s in (checkpoint.get("completed_steps") or []):
            step_s = str(raw_s or "").strip()
            if not step_s:
                continue
            if step_s not in self.checkpoint_completed_steps:
                self.checkpoint_completed_steps.append(step_s)
            ckey = "checkpoint:" + step_s.casefold()[:100]
            self.met.setdefault(ckey, step_s)
            self.checked_steps.setdefault(ckey, step_s)

        # Pending steps -> seed open criteria when not already closed
        for raw_p in (checkpoint.get("pending_steps") or []):
            pend_s = str(raw_p or "").strip()
            if not pend_s:
                continue
            pkey = "checkpoint_pending:" + pend_s.casefold()[:100]
            if pend_s not in self.checkpoint_completed_steps:
                self.open.setdefault(pkey, pend_s)

        # Disk-verified reusable artifacts & written files
        reusable = list(report.get("reusable_artifacts") or [])
        if not reusable:
            reusable = [
                dict(a) for a in (checkpoint.get("verified_artifacts") or [])
                if isinstance(a, dict) and a.get("path") and a.get("verified", True)
            ]
        art_by_path: dict[str, dict[str, Any]] = {
            str(a.get("path")): dict(a) for a in self.checkpoint_artifacts if isinstance(a, dict) and a.get("path")
        }
        for art in reusable:
            p = str(art.get("path") or "").strip()
            if p:
                art_by_path[p] = dict(art)
        self.checkpoint_artifacts = list(art_by_path.values())[-20:]

        wf_seen = {w.casefold() for w in self.checkpoint_written_files}
        for wf in list(report.get("protected_written_files") or []) + list(checkpoint.get("written_files") or []):
            wf_s = str(wf or "").strip()
            if wf_s and wf_s.casefold() not in wf_seen:
                wf_seen.add(wf_s.casefold())
                self.checkpoint_written_files.append(wf_s)
        self.checkpoint_written_files = self.checkpoint_written_files[-20:]

        # Completed side effects (write/send/install/publish/delete) -> idempotency protection
        se_by_sig: dict[str, dict[str, Any]] = {
            str(se.get("signature")): dict(se)
            for se in self.checkpoint_side_effects
            if isinstance(se, dict) and se.get("signature")
        }
        for se in list(report.get("protected_side_effects") or []) + list(checkpoint.get("completed_side_effects") or []):
            if not isinstance(se, dict):
                continue
            sig = str(se.get("signature") or f"{se.get('action', '')}|{se.get('target', '')}")
            if sig:
                se_by_sig[sig] = dict(se)
        self.checkpoint_side_effects = list(se_by_sig.values())[-30:]

        # Failed methods -> guide model away from repeating failed tool/method & seed tried_caps
        fm_by_method: dict[str, dict[str, Any]] = {
            str(fm.get("method")): dict(fm)
            for fm in self.checkpoint_failed_methods
            if isinstance(fm, dict) and fm.get("method")
        }
        for fm in (checkpoint.get("failed_methods") or []):
            if not isinstance(fm, dict):
                continue
            m = str(fm.get("method") or "").strip()
            if not m:
                continue
            fm_by_method[m] = dict(fm)
            cnt = max(1, int(fm.get("count") or 1))
            self.tried_caps[m] = max(self.tried_caps.get(m, 0), cnt)
        self.checkpoint_failed_methods = list(fm_by_method.values())[-16:]

        # Verified findings & precondition warnings
        for fnd in (checkpoint.get("verified_findings") or []):
            f_s = str(fnd or "").strip()
            if f_s and f_s not in self.checkpoint_findings:
                self.checkpoint_findings.append(f_s)
        self.checkpoint_findings = self.checkpoint_findings[-10:]

        self.checkpoint_precondition_warnings = [
            str(w).strip() for w in (report.get("warnings") or []) if str(w or "").strip()
        ][:8]
        raw_ledger = checkpoint.get("step_ledger") if isinstance(checkpoint.get("step_ledger"), list) else []
        self.checkpoint_step_ledger = [dict(s) for s in raw_ledger if isinstance(s, dict)][-32:]
        self.checkpoint_uncertain_steps = [
            dict(s) for s in self.checkpoint_step_ledger if s.get("status") == STEP_STATUS_BELIRSIZ
        ]
        return report

    @classmethod
    def from_checkpoint(
        cls,
        checkpoint: dict[str, Any],
        *,
        precondition_report: dict[str, Any] | None = None,
        user_instruction: str = "",
    ) -> "CompletionLedger":
        """Create a resumed `CompletionLedger` directly from a persisted checkpoint (e.g. after restart)."""
        goal = str((checkpoint or {}).get("goal") or "").strip()
        ledger = cls(user_prompt=goal)
        ledger.attach_checkpoint(checkpoint, precondition_report=precondition_report)
        ledger.resumed = max(1, int((checkpoint or {}).get("resume_attempts") or 0) + 1)
        if ledger.checkpoint_failed_methods:
            # Previously failed methods exist -> first resumed turn must switch strategy instead of repeating.
            ledger.stagnant = 1
        instr = str(user_instruction or "").strip()
        if instr:
            m = _CONTINUE_COMMAND_RE.match(instr)
            hint = (m.group("hint") if m else instr) or ""
            if hint.strip():
                ledger.user_hints.append(hint.strip()[:300])
        return ledger

    def has_recorded_side_effect(
        self,
        *,
        action: str = "",
        target: str = "",
        signature: str = "",
        kind: str = "",
    ) -> bool:
        """Return True if this ledger's checkpoint already executed the given write/send/install side effect."""
        from .task_context import is_side_effect_recorded

        synthetic_cp = {
            "completed_side_effects": self.checkpoint_side_effects,
            "written_files": self.checkpoint_written_files,
            "verified_artifacts": self.checkpoint_artifacts,
        }
        return is_side_effect_recorded(
            synthetic_cp,
            action=action,
            target=target,
            signature=signature,
            kind=kind,
        )

    def resume(
        self,
        instruction: str = "",
        *,
        checkpoint: dict[str, Any] | None = None,
        precondition_report: dict[str, Any] | None = None,
    ) -> "CompletionLedger":
        """The user said "devam"/"bir daha dene": the same task continues with everything learned so far.

        The goal stays the original request; met/open criteria, verified evidence, denials, checkpoint
        protections (completed steps, artifacts, side effects, failed methods) and tried methods carry over.
        The round budget restarts (the user explicitly asked for more effort), but a previous stop for lack
        of progress makes the first new round a method switch.
        """
        nxt = CompletionLedger(user_prompt=self.user_prompt)
        nxt.met = dict(self.met)
        nxt.checked_steps = dict(self.checked_steps)
        nxt.open = dict(self.open)
        nxt.evidence = dict(self.evidence)
        nxt.denied = set(self.denied)
        nxt.denied_reasons = dict(self.denied_reasons)
        nxt.attempted_open = dict(self.attempted_open)
        nxt.tried_caps = dict(self.tried_caps)
        nxt.resumed = self.resumed + 1
        nxt.last_reason = self.last_reason
        nxt.user_hints = list(self.user_hints)
        nxt.contract_criteria = [dict(c) for c in self.contract_criteria]
        nxt.checkpoint_id = self.checkpoint_id
        nxt.checkpoint_completed_steps = list(self.checkpoint_completed_steps)
        nxt.checkpoint_artifacts = [dict(a) for a in self.checkpoint_artifacts]
        nxt.checkpoint_written_files = list(self.checkpoint_written_files)
        nxt.checkpoint_side_effects = [dict(se) for se in self.checkpoint_side_effects]
        nxt.checkpoint_failed_methods = [dict(fm) for fm in self.checkpoint_failed_methods]
        nxt.checkpoint_findings = list(self.checkpoint_findings)
        nxt.checkpoint_precondition_warnings = list(self.checkpoint_precondition_warnings)
        nxt.checkpoint_provider = self.checkpoint_provider
        nxt.checkpoint_interruption_reason = self.checkpoint_interruption_reason
        nxt.checkpoint_step_ledger = [dict(s) for s in self.checkpoint_step_ledger]
        nxt.checkpoint_uncertain_steps = [dict(s) for s in self.checkpoint_uncertain_steps]
        if checkpoint is not None:
            nxt.attach_checkpoint(checkpoint, precondition_report=precondition_report)
        m = _CONTINUE_COMMAND_RE.match(str(instruction or "").strip())
        hint = (m.group("hint") if m else "") or ""
        if hint.strip():
            nxt.user_hints.append(hint.strip()[:300])
        if self.last_reason in ("no_new_action", "stagnated") or nxt.checkpoint_failed_methods:
            nxt.stagnant = 1
        return nxt

    def record_interruption(self, rt_records: list[Any], *, is_read_only=None,
                            plan_items: list[dict[str, Any]] | None = None) -> None:
        """Keep verified work when the provider fails mid-turn, so "devam" does not repeat it."""
        self.evaluate("", rt_records, is_read_only=is_read_only, plan_items=plan_items)
        # The brief shows only the latest evidence; state changes matter more than readings.
        changed = {_fingerprint(r) for r in rt_records
                   if not (callable(is_read_only) and is_read_only(str(getattr(r, "capability", "") or "")))}
        self.evidence = dict(sorted(self.evidence.items(), key=lambda kv: kv[0] in changed))
        self.open.setdefault("provider:interrupted", (
            "Önceki tur sağlayıcı hatasıyla kesildi: doğrulanmış işlemleri yinelemeden isteğin kalan kısmını tamamla."))
        self.last_reason = "provider_interrupted"

    def verified_subtasks(self) -> list[str]:
        """Never serialize a vanished defect message as a completed operation."""
        return [value for key, value in self.checked_steps.items() if key not in self.open] + [
            value for key, value in self.met.items() if key == "query:target_preview" and key not in self.open
        ]

    def untried_methods(self) -> list[str]:
        return [label for label, caps in _METHOD_FAMILIES if not any(c in self.tried_caps for c in caps)]

    def _checkpoint_guidance_block(self, *, target_provider: str = "", max_chars: int = 1800) -> str:
        """Render concise checkpoint constraints (artifacts, written files, side effects, failed methods)."""
        has_cp = bool(
            self.checkpoint_id
            or self.checkpoint_completed_steps
            or self.checkpoint_artifacts
            or self.checkpoint_written_files
            or self.checkpoint_side_effects
            or self.checkpoint_failed_methods
            or self.checkpoint_findings
        )
        if not has_cp:
            return ""
        lines: list[str] = []
        if self.checkpoint_id:
            lines.append(f"Kontrol noktası kimliği: {self.checkpoint_id}")
        if (
            self.checkpoint_provider
            and target_provider
            and self.checkpoint_provider.casefold() != target_provider.casefold()
        ):
            lines.append(
                f"Sağlayıcı geçişi ({self.checkpoint_provider} → {target_provider}): "
                "önceki sağlayıcının doğruladığı çıktıları ve adımları koru, baştan başlama."
            )
        if self.checkpoint_completed_steps:
            lines.append("Kontrol noktasında tamamlanmış aşamalar (BAŞTAN YAPMA):")
            lines.extend(f"- {s}" for s in self.checkpoint_completed_steps[-8:])
        art_paths: set[str] = set()
        if self.checkpoint_artifacts:
            lines.append("Korunacak hazır dosyalar/çıktılar (YENİDEN ÜRETME, doğrudan kullan):")
            for art in self.checkpoint_artifacts[-8:]:
                p = str(art.get("path") or "").strip()
                if p:
                    art_paths.add(p.casefold())
                lbl = str(art.get("label") or "").strip()
                sha = str(art.get("sha256") or "")[:10]
                tag = f" [sha256:{sha}]" if sha else ""
                lines.append(f"- {p}" + (f" ({lbl})" if lbl else "") + tag)
        extra_wf = [w for w in self.checkpoint_written_files if w.casefold() not in art_paths]
        if extra_wf:
            lines.append("Daha önce yazılmış dosyalar (üzerine baştan yazma):")
            lines.extend(f"- {w}" for w in extra_wf[-6:])
        if self.checkpoint_side_effects:
            lines.append("Gerçekleşmiş yan etkiler (write/send/install vb. — ASLA TEKRARLAMA):")
            for se in self.checkpoint_side_effects[-8:]:
                k = str(se.get("kind") or "").strip()
                a = str(se.get("action") or "işlem").strip()
                tag = f"{k}:{a}" if k and k != a else a
                s_txt = str(se.get("summary_tr") or se.get("target") or "").strip()
                lines.append(f"- [{tag}] {s_txt}")
        if self.checkpoint_failed_methods:
            lines.append("Önceki denemelerde başarısız olan yöntemler (AYNEN TEKRARLAMA; alternatif kullan):")
            for fm in self.checkpoint_failed_methods[-6:]:
                m = str(fm.get("method") or "").strip()
                cnt = int(fm.get("count") or 1)
                alt = str(fm.get("suggested_alternative_tr") or "").strip()
                err = str(fm.get("error_tr") or "").strip()
                lines.append(
                    f"- {m} ×{cnt}"
                    + (f" ({err})" if err else "")
                    + (f" → Alternatif: {alt}" if alt else "")
                )
        if self.checkpoint_findings:
            lines.append("Korunan araştırma/bulgular (yeniden araştırma):")
            lines.extend(f"- {f}" for f in self.checkpoint_findings[-4:])
        if self.checkpoint_precondition_warnings:
            lines.append("Devam öncesi doğrulama uyarıları:")
            lines.extend(f"- {w}" for w in self.checkpoint_precondition_warnings[-4:])
        if self.checkpoint_uncertain_steps:
            lines.append(
                "BELİRSİZ DURUMLU YAN ETKİLİ ADIMLAR (kullanıcı onayı olmadan ASLA otomatik tekrarlama; "
                "önce gerçek sistem/dosya durumunu salt okunur doğrula):"
            )
            for us in self.checkpoint_uncertain_steps[-6:]:
                lines.append(f"- [belirsiz] {us.get('title') or us.get('capability') or 'adım'}")
        body = "\n".join(lines)
        if len(body) > max_chars:
            body = body[: max_chars - 1].rstrip() + "…"
        return body

    def resume_brief(self, *, target_provider: str = "", max_chars: int = 3800) -> str:
        """Context for the model when the user asks to continue the same task."""
        open_lines = "\n".join(f"- {t}" for t in self.open.values()) or "- (önceki yanıtta bildirilen eksikler)"
        met_lines = "\n".join(f"- {t}" for t in list(self.met.values())[-6:]) or "- (henüz yok)"
        tried = ", ".join(f"{c}×{n}" for c, n in sorted(self.tried_caps.items(), key=lambda kv: -kv[1])[:12])
        untried = "\n".join(f"- {m}" for m in self.untried_methods()) or "- (tümü denendi; farklı hedef/parametre seç)"
        hints = "\n".join(f"- {h}" for h in self.user_hints[-3:])
        cp_block = self._checkpoint_guidance_block(target_provider=target_provider, max_chars=min(1800, max_chars // 2))
        body = (
            "[AYNI GÖREVE DEVAM — kullanıcı sürdürmeni istedi]\n"
            f"Asıl istek: {self.user_prompt}\n"
            f"Hâlâ AÇIK kriterler:\n{open_lines}\n"
            f"Karşılanmış (koru, yeniden doğrulama):\n{met_lines}\n"
            + (f"{cp_block}\n" if cp_block else "")
            + f"Doğrulanmış sonuçlar (aynı hedefi tekrar işleme): {list(self.evidence.values())[-6:]}\n"
            f"Reddedilen işlemler (tekrarlama): {', '.join(sorted(self.denied)) or 'yok'}\n"
            f"Önceki denemelerde kullanılan araçlar: {tried or '(yok)'}\n"
            "Sonuç vermeyen yöntemi aynı biçimde TEKRARLAMA. Kalan kısmı tamamlamak için gerekirse şu DENENMEMİŞ "
            f"yollardan uygun olanı gerçekten uygula:\n{untried}\n"
            + (f"Kullanıcının yöntem önerisi (önce bunu uygula):\n{hints}\n" if hints else "")
            + "Yalnız kanıtlı gerçek engelde (izin/onay, Polkit, KDE Portal, CAPTCHA, platform hız sınırı) dur."
        )
        from .task_context import sanitize_checkpoint_text

        # Keep multiline structure while stripping any leaked secret/cookie/email pattern line by line
        safe_lines: list[str] = []
        for ln in body.splitlines():
            clean_ln, _ = sanitize_checkpoint_text(ln, max_len=480)
            if clean_ln:
                safe_lines.append(clean_ln)
        result = "\n".join(safe_lines)
        if len(result) > max_chars:
            result = result[: max_chars - 1].rstrip() + "…"
        return result

    def evaluate(self, latest_text: str, rt_records: list[Any], **kwargs: Any) -> ContinuationDecision:
        # Pre-check general preference/content contract criteria so they participate in ContinuationDecision!
        contract_open_extra: dict[str, str] = {}
        if self.contract_criteria and rt_records:
            caps = [str(getattr(r, "capability", "") or "") for r in rt_records]
            img_gen_count = 0
            for c, r in zip(caps, rt_records):
                if c in ("media.generate_image", "media.edit_image") and getattr(r, "ok", False):
                    img_gen_count += 1
                elif c == "media.generate_images_batch":
                    rdata = getattr(r, "data", None)
                    gen_n = int(rdata.get("generated_count") or 0) if isinstance(rdata, dict) else 0
                    if gen_n > 0:
                        img_gen_count += gen_n
                    elif getattr(r, "ok", False):
                        img_gen_count += 1
            web_img_count = sum(
                1 for c, r in zip(caps, rt_records)
                if c == "web.search_images" and getattr(r, "ok", False)
            )
            has_img_gen = img_gen_count > 0
            used_web_imgs = web_img_count > 0
            drafted = any(
                c in _DRAFTING_CAPABILITIES or c in ("office.export_pdf", "presentation.create", "video.render_timeline")
                for c, r in zip(caps, rt_records) if getattr(r, "ok", False)
            )
            # Count distinct visual assets prepared for multi-section content (generated + trusted web/downloaded images)
            downloaded_imgs = sum(
                1 for c, r in zip(caps, rt_records)
                if c == "web.download_file" and getattr(r, "ok", False)
                and any(str(t).lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")) for t in (getattr(r, "targets", ()) or ()))
            )
            # The user's own pictures count too, once they are proven to stand in the target. A prepared picture that is
            # pasted afterwards is the same picture, so the two counts are not added up.
            placed = len(_placed_pictures(rt_records))
            total_visual_assets = max(img_gen_count + web_img_count + downloaded_imgs, placed)
            as_asked = 0 < _asked_pictures(self.user_prompt) <= placed
            # Input delivery and screenshots alone do not prove that the
            # requested target rendered the content. Invalidate after edits.
            last_edit = max((i for i, (cap, r) in enumerate(zip(caps, rt_records))
                             if cap in {"desktop.paste_image", "desktop.type_text", "desktop.set_value",
                                        "browser.fill_input", "browser.upload_file", "interaction.enter_text"}
                             and getattr(r, "ok", False)), default=-1)
            preview = next((r for r in reversed(rt_records[last_edit + 1:])
                            if getattr(r, "capability", "") == "browser.verify_preview_images"), None)
            preview_data = getattr(preview, "data", None) or {}
            edit_data = (getattr(rt_records[last_edit], "data", None) or {}) if last_edit >= 0 else {}
            post_edit_visual_verified = (
                last_edit >= 0 and caps[last_edit].startswith("browser.")
                and getattr(preview, "ok", False) and getattr(preview, "verified", None) is True
                and preview_data.get("preview_visible") is True
                and bool(edit_data.get("tab_id")) and edit_data["tab_id"] == preview_data.get("tab_id")
                and edit_data.get("nav_generation") is not None
                and edit_data["nav_generation"] == preview_data.get("nav_generation")
                and not preview_data.get("unverified_indexes")
            )
            for crit in self.contract_criteria:
                cid = str(crit.get("criterion_id") or "")
                kind = str(crit.get("kind") or "")
                if kind == "visual_language":
                    if has_img_gen:
                        self.met[cid] = str(crit.get("description_tr") or "Türkçe görsel üretildi")
                        self.open.pop(cid, None)
                    elif used_web_imgs and drafted and cid not in self.met:
                        contract_open_extra[cid] = str(crit.get("description_tr") or "Türkçe görsel tercihi yerine hazır web görseli kullanıldı.")
                elif kind == "visual_coverage":
                    # Holistic non-fixed-count check: if a multi-section content piece was drafted with only a cover
                    # or minimal visuals (<= 2 assets) and no holistic multi-section visual audit was completed yet,
                    # prompt the agent to evaluate which sections benefit from additional visuals/diagrams/screenshots.
                    if drafted and total_visual_assets <= 2 and not as_asked and cid not in self.met:
                        contract_open_extra[cid] = (
                            "Çok bölümlü içerik üretildi ancak görsel kapsamı yetersiz görünüyor "
                            f"(yalnız {total_visual_assets} görsel kaynağı kullanıldı). İçeriğin bölümlerini bütünsel "
                            "olarak değerlendir: hangi bölümlerde özgün teknik şema/görsel (`media.generate_image`), "
                            "hangilerinde güvenilir kaynak görseli (`web.search_images`) veya ekran görüntüsü/GIF "
                            "faydalı olacaksa kendin karar verip tamamla."
                        )
                    elif total_visual_assets > 2 or as_asked:
                        self.met[cid] = "Bölüm bazlı görsel ve medya kapsamı tamamlandı."
                        self.open.pop(cid, None)
                elif kind == "target_preview":
                    if post_edit_visual_verified and not _PLACEHOLDER_ARTIFACT_RE.search(str(latest_text or "")):
                        self.met[cid] = "Hedef editörde içerik yerleştirildi ve gerçek önizleme görsel olarak doğrulandı."
                        self.open.pop(cid, None)
                    elif last_edit >= 0 or cid not in self.met:
                        self.met.pop(cid, None)
                        contract_open_extra[cid] = str(
                            crit.get("description_tr")
                            or "İçerik hedef editöre yerleştirilip gerçek önizleme henüz görsel olarak doğrulanmadı."
                        )
            if caps.count("desktop.capture_screen") >= 10 and not has_img_gen:
                self.stagnant = max(self.stagnant, 1)

        # One decision path for contract and tool gaps, including zero quota,
        # denied operations, stagnation and pending approvals.
        decision = self._evaluate(latest_text, rt_records, contract_gaps=contract_open_extra, **kwargs)
        self.last_reason = decision.reason
        return decision

    def _evaluate(
        self,
        latest_text: str,
        rt_records: list[Any],
        *,
        contract_gaps: dict[str, str],
        tool_budget_stop: bool = False,
        plan_items: list[dict[str, Any]] | None = None,
        unresolved_items: list[dict[str, Any]] | None = None,
        is_read_only=None,
        cancelled: bool = False,
        has_pending_approval: bool = False,
        remaining_quota_pct: float | None = None,
        max_rounds: int = MAX_AUTONOMOUS_CONTINUATION_ROUNDS,
        full_access: bool = False,
        owner_ban_checker: Any = None,
        ban_detected: bool | str = False,
    ) -> ContinuationDecision:
        text = str(latest_text or "").strip()
        ban_reason = _check_mid_task_ban_or_violation(rt_records, owner_ban_checker=owner_ban_checker, ban_detected=ban_detected)
        if ban_reason:
            return ContinuationDecision(
                False,
                reason="owner_ban_or_policy_violation",
                blocker_detected=True,
                detected_issues=[ban_reason],
            )
        untested_access = full_access and unfounded_access_claim(text, rt_records, self.user_prompt)
        # Stateless providers (OpenAI API) start a continuation round without the previous answer; the ledger
        # carries the latest report itself so completed steps are not rediscovered or redone.
        self.last_report = text
        if cancelled or has_pending_approval:
            return ContinuationDecision(False, reason="cancelled_or_approval", blocker_detected=True)
        if not rt_records and not untested_access:
            return ContinuationDecision(False, reason="no_tools_used")
        if any(_record_awaits_approval(r) for r in rt_records):
            return ContinuationDecision(False, reason="awaiting_approval", blocker_detected=True)
        if _stopping_blocker(rt_records, self.user_prompt if self.rounds == 0 else ""):
            return ContinuationDecision(False, reason="tool_blocker", blocker_detected=True)
        for r in rt_records:
            if getattr(r, "denied", False) and getattr(r, "capability", ""):
                cap_d = str(r.capability)
                self.denied.add(cap_d)
                reason_d = str(getattr(r, "summary_tr", "") or "").strip()
                if reason_d:
                    self.denied_reasons[cap_d] = reason_d[:180]
        last_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if last_lines and _DISAMBIGUATION_QUESTION_RE.search(last_lines[-1]):
            return ContinuationDecision(False, reason="user_question", blocker_detected=True)

        if (_USER_STOP_CONDITION_RE.search(self.user_prompt or "")
                and _STOPPED_AS_INSTRUCTED_RE.search(text)):
            return ContinuationDecision(False, reason="user_condition", blocker_detected=True)
        new_actions = len(rt_records) - self.record_count
        for r in rt_records[max(0, self.record_count):]:
            cap_t = str(getattr(r, "capability", "") or "")
            if cap_t:
                self.tried_caps[cap_t] = self.tried_caps.get(cap_t, 0) + 1
        self.record_count = len(rt_records)

        # New verified evidence (state changes only; observations never count as progress by themselves).
        new_state_evidence = 0
        for r in rt_records:
            if not (getattr(r, "ok", False) and getattr(r, "verified", None) is True) or getattr(r, "denied", False):
                continue
            fp = _fingerprint(r)
            if fp in self.evidence:
                continue
            self.evidence[fp] = str(getattr(r, "summary_tr", "") or "")[:160]
            cap = str(getattr(r, "capability", "") or "")
            observation = cap.startswith(_OBSERVATION_PREFIXES) or (callable(is_read_only) and is_read_only(cap))
            if cap == "desktop.hover":
                # A pointer move without new card contents is not task progress.
                observation = not bool((getattr(r, "data", None) or {}).get("hover_changed"))
            if not observation and cap != "task.update_plan":
                new_state_evidence += 1

        found, web_recoverable, plan_blocked = collect_open_criteria(
            text, rt_records, plan_items, unresolved_items, self.user_prompt,
            verified_steps=self.checked_steps)
        if plan_blocked:
            # If the agent marked a plan step blocked on round 0 WITHOUT any hard system/security blocker
            # (no Polkit/CAPTCHA/login/quota/tool denial), allow ONE autonomous strategy-switch continuation
            # instead of abandoning the task with open criteria!
            has_hard_block = bool(_HARD_BLOCKER_RE.search(text)) and not (
                isolated_wall_only(rt_records) or own_browser_untried(rt_records, self.user_prompt))
            if not has_hard_block and self.rounds == 0 and (found or contract_gaps):
                plan_blocked = False
                self._force_strategy_switch = True
            else:
                self.open.update({c.key: c.title for c in found})
                self.open.update(contract_gaps)
                return ContinuationDecision(False, reason="plan_blocked", blocker_detected=True,
                                            detected_issues=list(self.open.values()))
        # Criteria come only from the latest state, so whatever is open now is genuinely open.
        current = {c.key: c.title for c in found}
        changed = any(getattr(r, "ok", False) and not (callable(is_read_only) and is_read_only(str(getattr(r, "capability", "") or "")))
                      for r in rt_records)
        if not declared_partial(text, changed=changed):
            current.pop("text:partial", None)
        current.update(contract_gaps)
        if untested_access:
            current.pop("text:partial", None)
            current["access:untested"] = (
                "Yazma izni olmadığı söylendi ama hiçbir Yaver aracı denenip reddedilmedi. Salt okunur olan yalnız "
                "sağlayıcının kendi kabuğu; Tam Yetki açık ve Yaver araçları yazabilir. İşe uygun aracı (gerekirse "
                "araç aramasıyla bularak) gerçekten çağır ve sonucu doğrula.")
        # One round only: if the user's own browser is blocked too, the next answer says so and the turn stops.
        separate_wall = bool(current) and self.rounds == 0 and isolated_wall_only(rt_records)
        if separate_wall:
            current.pop("text:partial", None)
            current["access:separate_browser"] = (
                "Bot koruması yalnız Yaver'in ayrı tarayıcısında çıktı; kullanıcının kendi tarayıcısındaki sayfa açık. "
                "Ayrı tarayıcıya dönme: aynı pencerede `desktop_*` araçlarıyla ekranı okuyup işi orada sürdür. "
                "CAPTCHA orada da çıkarsa çözme, kullanıcıya bırak.")
        elif self.rounds == 0 and own_browser_untried(rt_records, self.user_prompt):
            separate_wall = True
            current.pop("text:partial", None)
            current["access:own_browser"] = (
                "Kullanıcı sayfayı kendi tarayıcısında istedi ama yalnız Yaver'in ayrı tarayıcısı denendi. Sayfayı "
                "`desktop_open_url` ile kullanıcının tarayıcısında aç ve işi orada `desktop_*` araçlarıyla yap. "
                "Doğrulama orada da çıkarsa çözme, kullanıcıya bırak.")
        asking = next((ln for ln in last_lines if _ASKS_PERMISSION_RE.search(ln)), "")
        if (full_access and self.rounds == 0 and current and asking and not self.denied
                and not _SYSTEM_PERMISSION_RE.search(asking)):
            current.pop("text:partial", None)
            current["access:asked_in_text"] = (
                "Hiçbir araç reddedilmeden kullanıcıdan izin istendi; metinle izin isteme. İstenen işin parçası olan adımı ilgili "
                "araçla dene: yetkiyi Yaver denetler, gerekiyorsa onay kartını kendisi açar. Reddedilirse başka yol arama.")
        plan_all_done = bool(plan_items) and all(
            str((p or {}).get("status") or "").lower() in ("completed", "skipped") for p in plan_items or [])
        if tool_budget_stop and not current and not plan_all_done:
            # The provider stopped the tool loop at its round/request limit: the answer is an interim report, not
            # completion. Without a named gap the rest of the user's request itself stays open.
            current[TOOL_BUDGET_CRITERION] = (
                "Önceki bölüm sağlayıcının araç turu sınırında durdu: kullanıcının isteğinin kalan kısmını, "
                "tamamlanan adımları TEKRARLAMADAN sürdür ve sonucu bağımsız doğrula.")
        closed = [k for k in self.open if k not in current]
        for k in closed:
            self.met[k] = self.checked_steps.get(k, self.open[k])
        for k in current:
            self.met.pop(k, None)
        previous_open = dict(self.open)
        self.open = current

        if declared_partial(text) and re.search(
                r"(?i)\b(?:root|yönetici|yükseltilmiş)\s+(?:modu|yetkisi|izni)\w*", text):
            return ContinuationDecision(False, reason="authorization_boundary", blocker_detected=True,
                                        detected_issues=list(current.values()))
        blockers = {m.group(0).casefold() for m in _HARD_BLOCKER_RE.finditer(text)}
        # "Çevrimdışı" may be the very state the user asked for: read the unread step's result once before stopping.
        only_unread = bool(current) and self.rounds == 0 and all(v.startswith(_UNREAD_STEP) for v in current.values())
        if blockers and not separate_wall and not (only_unread and blockers == {"çevrimdışı"}):
            return ContinuationDecision(False, reason="text_blocker", blocker_detected=True,
                                        detected_issues=list(current.values()))
        if last_lines and _USER_QUESTION_RE.search(last_lines[-1]) and not current:
            return ContinuationDecision(False, reason="user_question", blocker_detected=True)
        if _PUBLICATION_BOUNDARY_RE.search(text) and not current:
            if self._requested_external_action_not_attempted(rt_records):
                # The user asked for this send; holding back is not completion. The tool path shows Yaver's
                # approval card, and nothing is sent without it.
                current = {"external:approval": (
                    "Kullanıcının açıkça istediği dış işlem (gönderme/ekleme/davet) henüz yapılmadı: işlemi ilgili "
                    "araçla `purpose` alanında hedef düğmenin adını yazarak dene; Yaver onay kartı gösterir ve "
                    "onay gelmeden hiçbir şey gönderilmez.")}
                self.open = current
            else:
                return ContinuationDecision(False, reason="publication_boundary", blocker_detected=True)
        if not current:
            return ContinuationDecision(False, reason="complete")
        policy_caps = {
            f"tool:{str(getattr(r, 'capability', '') or '')}"
            for r in rt_records
            if _policy_limited(r) and getattr(r, "capability", "")
        }
        if policy_caps and all(k.startswith("text:") or k in policy_caps for k in current):
            # The only gaps are policy-refused/policy-limited tools or the gap the answer itself reported:
            # that part is out of bounds. Another round only invites routing around the policy via GUI/share.
            return ContinuationDecision(False, reason="policy_boundary", blocker_detected=True,
                                        detected_issues=list(current.values()))

        budget = compute_dynamic_continuation_budget(
            self.user_prompt, rt_records, plan_items, remaining_quota_pct=remaining_quota_pct,
            base_rounds=max(1, int(max_rounds)))
        repeated = [t for k, t in current.items() if k in previous_open]
        progress = (self.rounds == 0 or new_state_evidence > 0
                    or any(k in self.checked_steps for k in closed))
        # Reserve the remaining critical quota for verified progress. A repeated
        # gap with no new state change must not consume another provider round.
        if (remaining_quota_pct is not None and 0 < float(remaining_quota_pct) <= 3
                and repeated and not progress):
            return ContinuationDecision(False, reason="stagnated", detected_issues=list(current.values()),
                                        effective_max_rounds=budget, progress_made=False,
                                        repeated_issues=repeated)
        # Dynamic extension: when real verified progress is still being made and quota is not critically depleted,
        # do not stop prematurely on a small fixed round limit (still capped by HARD_MAX_CONTINUATION_ROUNDS).
        if (budget and progress and self.stagnant == 0 and not self.denied
                and (remaining_quota_pct is None or float(remaining_quota_pct) >= 30.0)):
            budget = min(HARD_MAX_CONTINUATION_ROUNDS, max(budget, self.rounds + 2))
        if not progress:
            self.stagnant += 1
        else:
            self.stagnant = 0
        # Detect repeated identical tool failures within the same round so the next round switches strategy immediately.
        fail_counts: dict[str, int] = {}
        for r in rt_records[max(0, len(rt_records) - max(1, new_actions)):]:
            if not getattr(r, "ok", True) and getattr(r, "capability", ""):
                fkey = f"{getattr(r, 'capability', '')}|{str(getattr(r, 'summary_tr', '') or '')[:60]}"
                fail_counts[fkey] = fail_counts.get(fkey, 0) + 1
        repeated_tool_failure = any(cnt >= 2 for cnt in fail_counts.values())
        if self.rounds > 0 and new_actions <= 0 and repeated:
            # The agent answered again without trying anything: it is telling us it cannot proceed.
            return ContinuationDecision(False, reason="no_new_action", detected_issues=list(current.values()),
                                        effective_max_rounds=budget, progress_made=False,
                                        repeated_issues=repeated)
        if self.rounds > 0 and self.stagnant >= 2:
            return ContinuationDecision(False, reason="stagnated", detected_issues=list(current.values()),
                                        effective_max_rounds=budget, strategy_switch_required=True,
                                        progress_made=False, repeated_issues=repeated)
        if self.rounds >= budget:
            return ContinuationDecision(False, reason="budget_exhausted", detected_issues=list(current.values()),
                                        effective_max_rounds=budget, progress_made=progress,
                                        repeated_issues=repeated)
        force_switch = bool(getattr(self, "_force_strategy_switch", False))
        self._force_strategy_switch = False
        switch = self.stagnant >= 1 or bool(repeated) or repeated_tool_failure or force_switch
        for k in current:
            self.attempted_open[k] = self.attempted_open.get(k, 0) + 1
        self.rounds += 1
        return ContinuationDecision(
            True, reason="incomplete_without_blocker", detected_issues=list(current.values()),
            continuation_prompt=self._prompt(current, switch, web_recoverable, budget),
            effective_max_rounds=budget, strategy_switch_required=switch, progress_made=progress,
            repeated_issues=repeated)

    def _requested_external_action_not_attempted(self, rt_records: list[Any]) -> bool:
        goal = str(self.user_prompt or "")
        if not _REQUESTED_EXTERNAL_ACTION_RE.search(goal) or _USER_STOP_CONDITION_RE.search(goal):
            return False
        if self.denied or any(getattr(r, "denied", False) for r in rt_records):
            return False  # the user already declined the approval card for it
        return "external:approval" not in self.attempted_open or self.attempted_open["external:approval"] < 2

    def _prompt(self, current: dict[str, str], switch: bool, web_recoverable: bool, budget: int) -> str:
        open_lines = "\n".join(f"- {t}" for t in current.values())
        if "desktop.paste_image" in self.tried_caps or "browser.upload_file" in self.tried_caps:
            open_lines += ("\nAktarım yapılmış olabilir. Önce hedefi yeniden oku, aynı dosyayı tekrar gönderme. "
                           "Hedef ve veri için açık izin olmadan yükleme veya başka hizmete aktarma.")
        met_lines = "\n".join(f"- {t}" for t in list(self.met.values())[-8:]) or "- (henüz yok)"
        evidence_lines = "\n".join(f"- {v}" for v in list(self.evidence.values())[-8:] if v) or "- (yok)"
        untried = self.untried_methods()
        switch_hint = (
            "Önceki turda ilerleme olmadı veya aynı eksik sürüyor: aynı yöntemi ve aynı okumayı TEKRARLAMA. "
            "Bu turda yalnız açıklama yazıp bitirme; aşağıdaki DENENMEMİŞ yollardan en uygununu gerçekten uygula:\n"
            + ("\n".join(f"  - {m}" for m in untried) or "  - farklı hedef öğe, farklı parametre veya farklı veri kaynağı")
            + "\nYalnız kanıtlı gerçek bir engel (izin/onay, Polkit, KDE Portal, CAPTCHA, platform hız sınırı) varsa "
            "dur ve o engeli kanıtıyla yaz.\n"
            if switch else "")
        hint_lines = ("Kullanıcının yöntem önerisi (önce bunu uygula):\n" + "\n".join(f"- {h}" for h in self.user_hints[-3:])
                      + "\n") if self.user_hints else ""
        list_hint = ""
        if "desktop.hover" in self.tried_caps or re.search(r"(?i)\b(?:liste\w*|satır\w*|öğe\w*)\b", self.user_prompt):
            list_hint = (
                "Listeyi görünür satırlarla tara. Her adayın ayırt edici adını, ölçütünü ve sonucunu eşleştir. "
                "Önizleme için önce üzerine gel, kartı aynı satırda doğrula. Tekrar ekran almak yerine yeni "
                "satırlara kaydır, son görülen satırla karşılaştır. Aynı hedefi iki kez sayma. "
                "Girdi öncesi hedefi yeniden doğrula. Hız sınırında dur.\n")
        denied_items = [
            f"{c} ({self.denied_reasons[c]})" if c in self.denied_reasons else c
            for c in sorted(self.denied)
        ]
        denied_hint = (
            "Şu işlemler bu görevde reddedildi; bunları tekrar isteme, gerçek engeli bildir veya bunları "
            "gerektirmeyen izinli başka bir yol dene: "
            + "; ".join(denied_items) + "\n" if denied_items else "")
        web_hint = ("Kurtarılabilir arama/sayfa hatası var: alternatif sorgu, görünür tarayıcı veya güvenilir "
                    "başka kaynakla tamamla.\n" if web_recoverable else "")
        goal = re.sub(r"\s+", " ", str(self.user_prompt or "")).strip()
        goal_line = (f"Kullanıcının asıl isteği: {goal[:400]}{'…' if len(goal) > 400 else ''}\n" if goal else "")
        report = re.sub(r"\n{3,}", "\n\n", str(getattr(self, "last_report", "") or "")).strip()
        if len(report) > 1200:
            report = report[:1200].rstrip() + "…"
        report_block = (f"Önceki bölümün raporu (yapılanlar burada; bunları yineleme):\n{report}\n" if report else "")
        cp_block = self._checkpoint_guidance_block(max_chars=900)
        cp_section = f"{cp_block}\n" if cp_block else ""
        return (
            f"[GÖREV TAMAMLAMA — eksik kriterler için tur {self.rounds}/{budget}]\n"
            f"{goal_line}"
            f"{report_block}"
            f"Hâlâ AÇIK kriterler (yalnız bunlar için işlem yap):\n{open_lines}\n"
            f"Karşılanmış kriterler (yeniden doğrulama YAPMA, koru):\n{met_lines}\n"
            f"{cp_section}"
            f"Bu görevde zaten doğrulanmış kanıtlar (yeniden okuma, ilerleme sayılmaz):\n{evidence_lines}\n"
            f"{hint_lines}{list_hint}{switch_hint}{denied_hint}{web_hint}"
            "İzin, Polkit, KDE Portal, CAPTCHA ve yayınlama onay sınırlarını asla aşma. "
            "Açık kriter karşılanamıyorsa nedenini ve kalan engeli açıkça yaz; karşılandıysa bağımsız kanıtla doğrula.\n"
            "Yanıtını kullanıcıya gösterilecek TEK ve BÜTÜNLEŞİK son rapor olarak yaz: önceki turlarda doğrulanan "
            "sonuçları kısaca birleştir ve bu turun sonucunu ekle. Tur numarası, 'ek doğrulama' gibi süreç notları "
            "veya aynı bilginin tekrarını yazma. Bu yanıt önceki yanıtın yerine geçecek."
        )

    def summary_tr(self) -> str:
        if not self.open:
            return ""
        return "Karşılanamayan kriterler: " + "; ".join(self.open.values())


def build_continuation_context_from_checkpoint(
    checkpoint: dict[str, Any] | None,
    *,
    precondition_report: dict[str, Any] | None = None,
    target_provider: str = "",
    user_instruction: str = "",
    max_chars: int = 3800,
) -> dict[str, Any]:
    """Build a ready-to-use continuation bundle (ledger + resume_brief + idempotency guards) from a checkpoint."""
    if not isinstance(checkpoint, dict) or not checkpoint:
        return {
            "can_resume": False,
            "block_reason_tr": "Geçerli bir görev kontrol noktası bulunamadı.",
            "ledger": None,
            "resume_brief": "",
            "precondition_report": {"ok": False, "can_resume": False, "blocking_reasons": ["Geçerli bir görev kontrol noktası bulunamadı."], "warnings": []},
            "reusable_artifacts": [],
            "protected_written_files": [],
            "protected_side_effects": [],
            "failed_methods": [],
        }
    from .task_context import verify_resume_preconditions

    report = precondition_report or verify_resume_preconditions(checkpoint)
    blocking_reasons = [str(r).strip() for r in (report.get("blocking_reasons") or []) if str(r).strip()]
    block_reason_tr = " ".join(blocking_reasons)
    ledger = CompletionLedger.from_checkpoint(
        checkpoint,
        precondition_report=report,
        user_instruction=user_instruction,
    )
    brief = ledger.resume_brief(target_provider=target_provider, max_chars=max_chars)
    return {
        "can_resume": bool(report.get("can_resume", False)),
        "block_reason_tr": block_reason_tr,
        "ledger": ledger,
        "resume_brief": brief,
        "precondition_report": report,
        "reusable_artifacts": list(report.get("reusable_artifacts") or []),
        "protected_written_files": list(report.get("protected_written_files") or checkpoint.get("written_files") or []),
        "protected_side_effects": list(report.get("protected_side_effects") or checkpoint.get("completed_side_effects") or []),
        "failed_methods": list(ledger.checkpoint_failed_methods),
        "uncertain_side_effect_steps": list(report.get("uncertain_side_effect_steps") or ledger.checkpoint_uncertain_steps),
        "can_auto_execute_uncertain": False,
    }
