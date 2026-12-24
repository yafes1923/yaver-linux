"""Plain-Turkish UX Presentation Engine for the Phase 6 Learning Center.

Guarantees:
- Applies natural, clear, jargon-free Turkish to BOTH existing database records (including
  migrated v0 lessons, low-sample profiles, and repeated pause rows) AND newly created records.
- Preserves 100% of raw technical data (IDs, scope keys, tool names, tracebacks, alpha/beta,
  EWMA/MAD values, diffs, worktree branches) exclusively inside collapsible technical details.
- Zero LLM calls.
"""
from __future__ import annotations

from datetime import datetime
import re
from typing import Any

from ..plain_turkish import (
    WORKLOAD_LABELS_TR,
    WORKLOAD_PAUSE_PHRASES_TR,
    humanize_capability,
    humanize_error,
    humanize_error_category,
    humanize_workload,
    strip_technical_jargon,
)
from .store import PROTECTION_LABELS_TR, classify_lesson_protection

# Minimum measurements before profiles may claim a settled "normal" / "fast" conclusion
MIN_GUARDIAN_BASELINE_SAMPLES = 5
MIN_DESKTOP_PROFILE_SAMPLES = 3

_PROVIDER_LABELS_TR: dict[str, str] = {
    "codex": "Codex",
    "antigravity_acp": "Gemini",
    "gemini": "Gemini",
    "shared": "Ortak hafıza",
    "bundled": "Hazır kütüphane",
    "local_skill": "Hazır beceri (0 kota)",
    "local_only": "Yerel ve resmî kaynak",
    "local": "Yerel",
    "none": "Yerel",
}

_MODE_LABELS_TR: dict[str, str] = {
    "advice": "Sadece Öneri",
    "root": "Root",
}

_KIND_TITLES_TR: dict[str, str] = {
    "working_method": "Hızlı çalışma yöntemi",
    "alternative_strategy": "Alternatif çalışma yöntemi",
    "tool_error": "Karşılaşılan teknik hata",
    "app_limitation": "Bilinen uygulama sınırlaması",
    "verification_strategy": "Doğrulama yöntemi",
    "user_correction": "Sizin belirttiğiniz tercih",
    "research_finding": "Resmî kaynak bulgusu",
}

_RAW_PREFIX_RE = re.compile(
    r"^(?:alternative_strategy|working_method|app_limitation|tool_error|"
    r"verification_strategy|user_correction|research_finding)\s*:\s*",
    re.I,
)

_KEY_NAMES_TR: dict[str, str] = {
    "pageup": "Sayfa Yukarı (Page Up)",
    "pagedown": "Sayfa Aşağı (Page Down)",
    "escape": "Esc",
    "return": "Enter",
    "backspace": "Geri Silme",
    "tab": "Sekme (Tab)",
}

_FREQ_INTERVAL_SECONDS: dict[str, float] = {
    "daily": 86400.0,
    "every_3_days": 3 * 86400.0,
    "weekly": 7 * 86400.0,
    "manual": float("inf"),
}

_PROPOSAL_STATUS_LABELS_TR: dict[str, str] = {
    "verified_awaiting_owner": "Onayınızı bekliyor",
    "applied": "Uygulandı",
    "rejected": "Reddedildi",
    "rolled_back": "Önceki sürüme geri alındı",
    "failed_verification": "Doğrulamadan geçemedi",
}


def fmt_ts_tr(ts: float | None) -> str:
    if not ts or ts <= 0:
        return "—"
    return datetime.fromtimestamp(float(ts)).strftime("%d.%m.%Y %H:%M")


def fmt_clock_tr(ts: float | None) -> str:
    if not ts or ts <= 0:
        return ""
    return datetime.fromtimestamp(float(ts)).strftime("%H:%M")


def fmt_duration_tr(ms: int) -> str:
    if not ms or ms <= 0:
        return "—"
    if ms >= 1000:
        return f"{ms / 1000.0:.2f} sn"
    return f"{int(ms)} ms"


def provider_tr(provider: str) -> str:
    return _PROVIDER_LABELS_TR.get(str(provider or "").strip().lower(), "Ortak hafıza")


def mode_tr(mode: str) -> str:
    return _MODE_LABELS_TR.get(str(mode or "").strip().lower(), str(mode or "Sadece Öneri"))


def proposal_status_tr(status: str) -> str:
    return _PROPOSAL_STATUS_LABELS_TR.get(str(status or "").strip().lower(), "Bilinmiyor")


def _replace_known_keys(text: str) -> str:
    out = str(text or "")
    for raw_k, tr_k in _KEY_NAMES_TR.items():
        out = re.sub(rf"\b{re.escape(raw_k)}\b", tr_k, out, flags=re.I)
    return out


def _humanize_lesson_title(les: dict[str, Any]) -> str:
    raw_title = str(les.get("title_tr") or "").strip()
    kind = str(les.get("kind") or "").strip().lower()
    scope = str(les.get("scope_key") or "").strip()

    # Check if raw title is an internal technical pattern (`kind: scope`, `Doğrulanmış yöntem: cap`, etc.)
    is_technical_title = bool(
        _RAW_PREFIX_RE.match(raw_title)
        or re.search(r"\b(?:desktop|files|system|browser|office|packages|web|guardian|video)\.[a-z0-9_.\-]+\b", raw_title, re.I)
        or re.search(r":(?:missing_dependency|unsupported_capability|infrastructure_defect|tool_error)\b", raw_title, re.I)
        or re.match(r"^Kullanıcı düzeltmesi\s*\([^)]*[.:/][^)]*\)$", raw_title)
    )
    if not is_technical_title and raw_title:
        return strip_technical_jargon(raw_title, max_len=120)

    # Derive natural Turkish title from kind + scope
    cap_label = humanize_capability(scope)
    if cap_label:
        cap_cap = cap_label[0].upper() + cap_label[1:]
    else:
        cap_cap = "İlgili işlem"

    if kind == "user_correction":
        return f"Sizin belirttiğiniz çalışma tercihi ({cap_label})"
    if kind == "alternative_strategy":
        if "list_inspection" in scope.lower():
            return "Listelerde hızlı önizleme yöntemi"
        return f"{cap_cap} için doğrulanmış alternatif yöntem"
    if kind == "working_method":
        return f"{cap_cap} için hızlı yöntem"
    if kind == "tool_error":
        if "missing_dependency" in scope.lower():
            return f"{cap_cap}: eksik bileşen hatası"
        return f"{cap_cap}: karşılaşılan hata"
    if kind == "app_limitation":
        if "unsupported_capability" in scope.lower():
            return f"{cap_cap}: desteklenmeyen işlem sınırlaması"
        if "infrastructure_defect" in scope.lower():
            return f"{cap_cap}: hedef veya altyapı sınırlaması"
        return f"{cap_cap} sınırlaması"
    if kind == "research_finding":
        return strip_technical_jargon(raw_title, max_len=120) or "Resmî kaynak bulgusu"
    return _KIND_TITLES_TR.get(kind, "Öğrenilen yöntem")


def _humanize_what_learned(les: dict[str, Any]) -> str:
    raw_body = str(les.get("lesson_tr") or "").strip()
    kind = str(les.get("kind") or "").strip().lower()
    scope = str(les.get("scope_key") or "").strip().lower()
    status = str(les.get("status") or "").strip().lower()

    if status == "quarantined":
        return "Bu kayıt güvenlik süzgecinden geçemediği için öğrenme hafızasına alınmadı ve karantinaya ayrıldı."

    # Handle raw traceback records (e.g. legacy migrated system.verify_python_script error)
    if "traceback (most recent call last):" in raw_body.casefold():
        cap_label = humanize_capability(scope)
        if "missing_dependency" in scope or "modulenotfounderror" in raw_body.casefold() or "no module named" in raw_body.casefold():
            return f"{cap_label.capitalize()} çalıştırılırken gerekli bir yazılım bileşeni veya modül eksik olduğu için işlem başarısız oldu."
        return f"{cap_label.capitalize()} çalıştırılırken beklenmeyen bir teknik hata oluştu; ham hata dökümü teknik ayrıntılarda saklandı."

    # Clean technical tokens & raw key names
    cleaned = _replace_known_keys(strip_technical_jargon(raw_body, max_len=300))

    # Smooth common raw templates from older distiller/migration records
    cleaned = re.sub(
        r"\b(missing_dependency|unsupported_capability|infrastructure_defect|tool_error)\b",
        lambda m: humanize_error_category(m.group(1)),
        cleaned,
        flags=re.I,
    )
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()

    if not cleaned:
        cap_label = humanize_capability(scope)
        if kind == "app_limitation":
            return f"{cap_label.capitalize()} sırasında bu yöntemin belirli koşullarda desteklenmediği görüldü."
        if kind == "tool_error":
            return f"{cap_label.capitalize()} sırasında tekrar eden bir hata oluştuğu kaydedildi."
        return f"{cap_label.capitalize()} için doğrulanmış bir çalışma yöntemi kaydedildi."

    if not cleaned.endswith((".", "!", "?")):
        cleaned += "."
    return cleaned


def _humanize_why_learned(les: dict[str, Any]) -> str:
    status = str(les.get("status") or "").strip().lower()
    source = str(les.get("source_origin") or "").strip().lower()
    kind = str(les.get("kind") or "").strip().lower()
    tier = str(les.get("trust_tier") or "").strip().lower()
    alpha = float(les.get("alpha") or 0.0)
    beta = float(les.get("beta") or 0.0)
    use_count = int(les.get("use_count") or 0)

    if status == "quarantined":
        return "Güvenlik kurallarına aykırı veya şüpheli metin kalıbı tespit edildiği için otomatik olarak engellendi."
    if source == "user_correction" or kind == "user_correction":
        return "Sohbet sırasında sizin doğrudan verdiğiniz düzeltme ve tercihten öğrenildi."
    if source == "autonomous_research" or kind == "research_finding":
        return "Çoklu resmî ve bilimsel kaynak karşılaştırması doğrulanarak otomatik öğrenmeye eklendi."
    if tier == "untrusted_candidate":
        return "Dış web veya belge içeriği içeren bir görevden çıkarıldığı için doğrulanmamış aday olarak bekletiliyor."
    if source == "recovered_episode" or kind == "alternative_strategy":
        return "İlk denenen yöntem yetersiz kalınca başka bir doğrulanmış yolla daha hızlı veya güvenli sonuç alındığı için öğrenildi."
    if source == "verified_failure" or kind in ("tool_error", "app_limitation"):
        return "Görev yürütülürken karşılaşılan bir hata veya teknik sınırlama tekrar yaşanmasın diye kaydedildi."
    if source == "migrated_v0":
        if beta >= alpha:
            return "Önceki çalışma geçmişinde karşılaşılan bir hata veya sınırlama kaydından aktarıldı; henüz yeterli yeni doğrulaması yok."
        return "Önceki çalışma geçmişinde başarıyla kullanılan deneyim kaydından aktarıldı."
    if use_count >= 2:
        return f"Benzer görevler {use_count} kez doğrulanarak başarıyla tamamlandığı için öğrenildi."
    return "Doğrulanan bir görev tamamlandığı için başlangıç dersi olarak kaydedildi."


def _humanize_how_used(les: dict[str, Any], *, is_unverified: bool) -> str:
    status = str(les.get("status") or "").strip().lower()
    kind = str(les.get("kind") or "").strip().lower()
    raw_alt = str(les.get("alternative_tr") or "").strip()
    alt_plain = _replace_known_keys(strip_technical_jargon(raw_alt, max_len=200))
    # Avoid repeating if alt_plain is just a single short phrase identical to a capability chain
    if "→" in alt_plain:
        steps = [s.strip() for s in alt_plain.split("→") if s.strip()]
        alt_plain = ", ardından ".join(dict.fromkeys(steps))

    if status == "quarantined":
        return "Engelli durumda olduğu için hiçbir görevde kullanılmaz."
    if status == "candidate":
        return "Şu an onay beklediği için görevlerde otomatik kullanılmaz. Etkinleştirirseniz benzer işlemlerde yol gösterici ipucu olarak değerlendirilir."
    if status in ("deprecated", "archived"):
        return "Güncelliğini yitirdiği veya arşivlendiği için artık görevlerde kullanılmaz."

    if is_unverified:
        if alt_plain and len(alt_plain) > 12:
            return (
                f"Henüz kesin bilgi sayılmadığı için yalnız dikkatli bir ön ipucu olarak değerlendirilir; "
                f"benzer durumda alternatif olarak şu yol denenebilir: {alt_plain.rstrip('.')}."
            )
        return "Henüz yeterli doğrulaması olmadığı için kesin kural gibi uygulanmaz; benzer görevlerde yalnızca dikkatli ön bilgi olarak değerlendirilir."

    if kind == "user_correction":
        return "Benzer isteklerinizde belirttiğiniz bu tercihi hem Codex hem Gemini oturumlarında öncelikli olarak uygular."
    if kind in ("alternative_strategy", "tool_error", "app_limitation"):
        if alt_plain and len(alt_plain) > 10:
            return f"Aynı sorunla tekrar karşılaşmamak için benzer görevlerde şu alternatifi önceliklendirir: {alt_plain.rstrip('.')}."
        return "Aynı hataya takılmamak için benzer görevlerde baştan farklı ve güvenilir bir yöntem seçer."
    if kind == "working_method":
        if alt_plain and len(alt_plain) > 6:
            return f"Benzer görevlerde gereksiz denemeler yapmadan doğrudan şu yöntemi kullanır: {alt_plain.rstrip('.')}."
        return "Benzer görevlerde gereksiz adım atmadan doğrudan bu doğrulanmış hızlı yöntemi uygular."
    return "Benzer görevlerde daha hızlı ve tutarlı sonuç almak için yol gösterici rehber olarak kullanılır."


def describe_lesson_confidence(les: dict[str, Any]) -> dict[str, Any]:
    """Explain confidence percentage honestly; NEVER present unverified or low-confidence lessons as certain fact."""
    status = str(les.get("status") or "").strip().lower()
    tier = str(les.get("trust_tier") or "").strip().lower()
    conf_pct = int(round(float(les.get("confidence") or 0.0) * 100))
    use_count = int(les.get("use_count") or 0)
    alpha = float(les.get("alpha") or 1.0)
    beta = float(les.get("beta") or 1.0)

    if status == "quarantined":
        return {
            "confidence_pct": conf_pct,
            "is_unverified": True,
            "confidence_badge_tr": "Engellendi",
            "confidence_tone": "danger",
            "confidence_meaning_tr": "Güvenlik süzgeci bu kaydı engellediği için güven puanı geçersizdir.",
        }

    is_candidate = status == "candidate" or tier == "untrusted_candidate"
    is_user_confirmed = tier == "user_confirmed"
    is_low_evidence = (not is_user_confirmed) and (conf_pct < 60 or beta >= alpha)
    is_preliminary = (not is_user_confirmed) and (not is_candidate) and (not is_low_evidence) and (use_count <= 1 and conf_pct < 75)
    is_unverified = bool(is_candidate or is_low_evidence)

    if is_candidate:
        return {
            "confidence_pct": conf_pct,
            "is_unverified": True,
            "confidence_badge_tr": f"Doğrulanmadı · %{conf_pct}",
            "confidence_tone": "warning",
            "confidence_meaning_tr": (
                f"Güven %{conf_pct} (doğrulanmamış aday): Bu kayıt kesin bilgi değildir; "
                "siz etkinleştirmeden veya gerçek görevlerde doğrulanmadan uygulanmaz."
            ),
        }

    if is_user_confirmed:
        return {
            "confidence_pct": conf_pct,
            "is_unverified": False,
            "confidence_badge_tr": f"Onaylı tercih · %{conf_pct}",
            "confidence_tone": "success",
            "confidence_meaning_tr": f"Güven %{conf_pct}: Sizin doğrudan verdiğiniz düzeltmeye dayanır; yüksek öncelikle dikkate alınır.",
        }

    if is_low_evidence:
        return {
            "confidence_pct": conf_pct,
            "is_unverified": True,
            "confidence_badge_tr": f"Düşük güven (Kesin değil) · %{conf_pct}",
            "confidence_tone": "warning",
            "confidence_meaning_tr": (
                f"Güven %{conf_pct}: Başarısız veya belirsiz denemeler fazla olduğu için kesin bilgi sayılmaz; "
                "yeni görevlerde doğrulandıkça güveni güncellenir."
            ),
        }

    if is_preliminary:
        return {
            "confidence_pct": conf_pct,
            "is_unverified": False,
            "confidence_badge_tr": f"İlk doğrulama · %{conf_pct}",
            "confidence_tone": "accent",
            "confidence_meaning_tr": (
                f"Güven %{conf_pct}: Şu ana kadar 1 doğrulanmış görevden çıkarıldı; "
                "benzer görevlerde tekrar başarılı oldukça güven puanı yükselir."
            ),
        }

    if conf_pct >= 80:
        return {
            "confidence_pct": conf_pct,
            "is_unverified": False,
            "confidence_badge_tr": f"Yüksek güven · %{conf_pct}",
            "confidence_tone": "success",
            "confidence_meaning_tr": (
                f"Güven %{conf_pct}: {max(1, use_count)} doğrulanmış kullanımda tutarlı başarı sağladı."
            ),
        }

    return {
        "confidence_pct": conf_pct,
        "is_unverified": False,
        "confidence_badge_tr": f"Orta güven · %{conf_pct}",
        "confidence_tone": "accent",
        "confidence_meaning_tr": (
            f"Güven %{conf_pct}: {max(1, use_count)} kullanımda gözlemlendi; ek doğrulamalarla güven puanı artar."
        ),
    }


def _outcome_short_tr(oc: str) -> str:
    return {
        "first_attempt_success": "İlk denemede başarı",
        "recovered_success": "Alternatifle başarı",
        "partial": "Kısmi",
        "failed": "Başarısız",
        "cancelled": "İptal",
    }.get(str(oc or ""), "Tamamlandı")


def present_lesson(
    les: dict[str, Any],
    *,
    usage_info: dict[str, Any] | None = None,
    stale_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return UI-ready plain-Turkish lesson dict while preserving ALL raw technical fields."""
    conf_meta = describe_lesson_confidence(les)
    display_title = _humanize_lesson_title(les)
    what_learned = _humanize_what_learned(les)
    why_learned = _humanize_why_learned(les)
    how_used = _humanize_how_used(les, is_unverified=conf_meta["is_unverified"])
    decay_pct = int(round(float(les.get("decay_weight") or 0.0) * 100))

    raw_title = str(les.get("title_tr") or "")
    raw_body = str(les.get("lesson_tr") or "")
    raw_alt = str(les.get("alternative_tr") or "")
    q_reason_raw = str(les.get("quarantine_reason") or "")
    q_reason_plain = strip_technical_jargon(re.sub(r"\s*\([a-z0-9_]+\)\.?$", ".", q_reason_raw)) if q_reason_raw else ""

    u = usage_info if isinstance(usage_info, dict) else {}
    ep_uses = int(u.get("episode_usage_count") or 0)
    succ = max(int(les.get("success_count") or 0), int(u.get("episode_success_count") or 0))
    fail = max(int(les.get("failure_count") or 0), int(u.get("episode_failure_count") or 0))
    decided = succ + fail
    succ_rate_pct = round((succ / decided) * 100.0, 1) if decided > 0 else None
    success_rate_tr = f"%{succ_rate_pct:.0f} ({succ}/{decided})" if succ_rate_pct is not None else "Ölçüm yok"

    used_tasks_out: list[dict[str, Any]] = []
    for t in (u.get("used_tasks") or [])[:5]:
        tot_tok = int(t.get("total_tokens") or 0)
        used_tasks_out.append({
            "episode_id": str(t.get("episode_id") or ""),
            "goal_tr": strip_technical_jargon(str(t.get("goal_signature") or "Görev"), max_len=110) or "Görev",
            "outcome_tr": _outcome_short_tr(str(t.get("outcome_class") or "")),
            "duration_tr": fmt_duration_tr(int(t.get("duration_ms") or 0)),
            "tokens_tr": f"{tot_tok} token" if tot_tok > 0 else "—",
            "created_tr": fmt_ts_tr(t.get("created_at")),
        })

    if ep_uses > 0:
        avg_d = u.get("avg_duration_ms")
        avg_t = u.get("avg_tokens")
        parts = [f"{ep_uses} görevde kullanıldı"]
        if succ_rate_pct is not None:
            parts.append(f"Başarı {success_rate_tr}")
        if avg_d is not None and float(avg_d) > 0:
            parts.append(f"Ort. süre {fmt_duration_tr(int(round(float(avg_d))))}")
        if avg_t is not None and float(avg_t) > 0:
            parts.append(f"Ort. {int(round(float(avg_t)))} token")
        usage_summary_tr = " · ".join(parts)
    elif decided > 0:
        usage_summary_tr = f"Başarı {success_rate_tr} · Kullanım: {int(les.get('use_count') or 0)}"
    else:
        usage_summary_tr = "Henüz görevlerde kullanılmadı"

    st_info = stale_info if isinstance(stale_info, dict) else {}
    is_stale = bool(st_info)
    stale_reason_key = str(st_info.get("stale_reason_key") or "")
    stale_reason_tr = str(st_info.get("stale_reason_tr") or "")
    if stale_reason_key == "low_success":
        stale_badge_tr = "Düşük başarı"
    elif stale_reason_key in ("unused_stale", "inactive_stale"):
        stale_badge_tr = "Eskiyen · kullanılmıyor"
    else:
        stale_badge_tr = ""

    tech_lines = [
        f"Ders ID: {les['id']} · Kapsam: {les['scope_key']} · Tür: {les['kind']}",
        f"Güven sınıfı: {les['trust_tier']} · α={les['alpha']:.1f} / β={les['beta']:.1f} · Tazelik: %{decay_pct} · Kullanım: {les['use_count']}",
        f"Görev kullanımı: {ep_uses} · Başarı/Hata: {succ}/{fail} · Kaynak: {les['source_origin']} ({les['provider_origin']})",
        f"Sistem imzası: {les.get('os_fingerprint') or '—'}",
    ]
    if raw_title:
        tech_lines.append(f"Ham başlık: {raw_title}")
    if raw_body:
        tech_lines.append(f"Ham kayıt: {raw_body}")
    if raw_alt:
        tech_lines.append(f"Ham alternatif/araç zinciri: {raw_alt}")
    if q_reason_raw:
        tech_lines.append(f"Ham engel nedeni: {q_reason_raw}")

    prot_tier = str(les.get("protection_tier") or classify_lesson_protection(les))
    prot_label = str(les.get("protection_label_tr") or PROTECTION_LABELS_TR.get(prot_tier, "Temizlenebilir"))
    is_protected = bool(les.get("protected"))
    can_perm_delete = bool(
        prot_tier != "mandatory_core"
        and not bool(les.get("pinned"))
        and not is_protected
    )

    last_used_ts = max(float(les.get("last_used_at") or 0.0), float(u.get("last_episode_at") or 0.0))
    last_used_tr = fmt_ts_tr(last_used_ts) if last_used_ts > 0 else "Henüz kullanılmadı"

    kind_l = str(les.get("kind") or "").strip().lower()
    status_l = str(les.get("status") or "").strip().lower()
    if status_l == "quarantined":
        plain_benefit_tr = "Güvenlik süzgecinden geçemediği için kullanılmaz; sistem güvenliğini korur."
    elif kind_l == "user_correction":
        plain_benefit_tr = "Sizin çalışma tarzınıza ve belirttiğiniz tercihlere birebir uyum sağlar."
    elif kind_l == "alternative_strategy":
        plain_benefit_tr = "İlk yöntem yetersiz kaldığında zaman kaybetmeden güvenilir alternatife geçmeyi sağlar."
    elif kind_l in ("tool_error", "app_limitation"):
        plain_benefit_tr = "Aynı hataya tekrar düşmeyi ve gereksiz denemeleri önler."
    elif kind_l == "research_finding":
        plain_benefit_tr = "Resmî ve doğrulanmış kaynaklara dayalı güncel çözüm sunar."
    else:
        plain_benefit_tr = "Benzer görevleri daha hızlı ve daha az denemeyle tamamlamaya yardımcı olur."
    if decided >= 2 and succ_rate_pct is not None and status_l != "quarantined":
        plain_benefit_tr = f"{plain_benefit_tr} (Gerçek başarı: {success_rate_tr})"

    if status_l == "quarantined":
        plain_usefulness_tr = "Güvenlik filtresine takıldı · Kullanılmıyor"
    elif prot_tier == "mandatory_core":
        plain_usefulness_tr = "Zorunlu temel beceri · Her zaman etkin"
    elif decided > 0 and succ_rate_pct is not None:
        if succ_rate_pct >= 75.0:
            plain_usefulness_tr = f"Yüksek fayda · {success_rate_tr}"
        elif succ_rate_pct >= 45.0:
            plain_usefulness_tr = f"Orta fayda · {success_rate_tr}"
        else:
            plain_usefulness_tr = f"Düşük başarı · Gözden geçirilmeli ({success_rate_tr})"
    elif ep_uses > 0 or int(les.get("use_count") or 0) > 0:
        cnt_u = ep_uses if ep_uses > 0 else int(les.get("use_count") or 0)
        plain_usefulness_tr = f"Etkin kullanımda · {cnt_u} kez uygulandı"
    elif bool(les.get("pinned")) or is_protected:
        plain_usefulness_tr = "Korunan kayıt · Kullanıma hazır"
    else:
        plain_usefulness_tr = "Henüz görevlerde denenmedi"

    return {
        **les,
        "protected": is_protected,
        "protection_tier": prot_tier,
        "protection_label_tr": prot_label,
        "can_permanently_delete": can_perm_delete,
        "raw_title_tr": raw_title,
        "raw_lesson_tr": raw_body,
        "raw_alternative_tr": raw_alt,
        "display_title_tr": display_title,
        "plain_what_learned_tr": what_learned,
        "plain_benefit_tr": plain_benefit_tr,
        "plain_when_used_tr": how_used,
        "plain_usefulness_tr": plain_usefulness_tr,
        "last_used_tr": last_used_tr,
        "what_learned_tr": what_learned,
        "why_learned_tr": why_learned,
        "how_used_tr": how_used,
        "quarantine_reason_plain_tr": q_reason_plain,
        "updated_tr": fmt_ts_tr(les.get("updated_at")),
        "learned_at_tr": fmt_ts_tr(les.get("created_at") or les.get("updated_at")),
        "provider_tr": provider_tr(les.get("provider_origin", "")),
        "decay_pct": decay_pct,
        "episode_usage_count": ep_uses,
        "success_rate_pct": succ_rate_pct,
        "success_rate_tr": success_rate_tr,
        "usage_summary_tr": usage_summary_tr,
        "usage_tasks": used_tasks_out,
        "is_stale": is_stale,
        "stale_reason_key": stale_reason_key,
        "stale_reason_tr": stale_reason_tr,
        "stale_badge_tr": stale_badge_tr,
        **conf_meta,
        "technical_details_tr": "\n".join(tech_lines),
    }


def present_episode(ep: dict[str, Any]) -> dict[str, Any]:
    """Return UI-ready plain-Turkish episode dict with raw tool chain kept in technical details."""
    tool_caps = [str(t.get("cap") or t.get("capability") or "").strip() for t in (ep.get("tool_chain") or []) if isinstance(t, dict)]
    tool_caps = [c for c in tool_caps if c]
    plain_steps = list(dict.fromkeys(humanize_capability(c) for c in tool_caps[:4]))
    method_plain = ", ".join(plain_steps) if plain_steps else "Doğrudan yanıt"
    goal_plain = strip_technical_jargon(str(ep.get("goal_signature") or "Görev"), max_len=180) or "Görev"
    tech = (
        f"Kayıt ID: {ep['id']} · Sağlayıcı/Model: {ep['provider']} ({ep['model_id'] or '—'})\n"
        f"Mod: {ep['mode']} · Araçlar: {' → '.join(tool_caps[:6]) or 'yok'}\n"
        f"Ekran görüntüsü: {ep.get('screenshots_count', 0)} · Kullanılan ders: {len(ep.get('applied_lesson_ids') or [])} · "
        f"Sistem imzası: {ep.get('os_fingerprint', '')}"
    )
    return {
        **ep,
        "goal_display_tr": goal_plain,
        "method_summary_tr": method_plain,
        "created_tr": fmt_ts_tr(ep.get("created_at")),
        "provider_tr": provider_tr(ep.get("provider", "")),
        "mode_tr": mode_tr(ep.get("mode", "")),
        "duration_tr": fmt_duration_tr(int(ep.get("duration_ms") or 0)),
        "tools_summary": " → ".join(tool_caps[:5]) or "Doğrudan yanıt",
        "technical_details_tr": tech,
    }


def present_proposal(pr: dict[str, Any]) -> dict[str, Any]:
    """Present a proposal with 4 clear plain-Turkish sections: Ne bulundu / Faydası / Riski / Yapılacak işlem."""
    files = list(pr.get("target_files") or [])
    file_count = len(files)
    test_rep = pr.get("test_report") if isinstance(pr.get("test_report"), dict) else {}
    tests_ok = bool(test_rep.get("regression_passed") and test_rep.get("security_passed"))
    has_rb = bool(pr.get("has_rollback", bool(str(pr.get("rollback_patch") or "").strip())))
    status = str(pr.get("status") or "")

    finding_tr = strip_technical_jargon(str(pr.get("summary_tr") or ""), max_len=360)
    if not finding_tr:
        finding_tr = "Yaver çalışma kayıtları ve resmî kaynaklar incelenerek bir iyileştirme fırsatı tespit edildi."

    raw_impact = strip_technical_jargon(str(pr.get("impact_risk_tr") or ""), max_len=280)
    raw_sec_risk = strip_technical_jargon(str(pr.get("security_risk_tr") or ""), max_len=240)

    # Separate benefit vs risk cleanly from existing or new records
    benefit_parts: list[str] = []
    risk_parts: list[str] = []
    if raw_impact:
        for chunk in re.split(r"\s*[·;]\s*", raw_impact):
            c = chunk.strip()
            if not c:
                continue
            if "risk" in c.casefold():
                risk_parts.append(c)
            else:
                benefit_parts.append(c)
    benefit_tr = " · ".join(benefit_parts) if benefit_parts else (
        raw_impact if raw_impact and not risk_parts else "Daha hızlı, daha kararlı ve daha verimli çalışma bekleniyor."
    )

    if raw_sec_risk and raw_sec_risk.lower() not in ("yok", "—"):
        risk_parts.append(raw_sec_risk)
    elif raw_sec_risk.lower() == "yok":
        risk_parts.append("Güvenlik riski tespit edilmedi")
    if not risk_parts:
        risk_parts.append("Düşük risk")
    risk_tr = " · ".join(dict.fromkeys(risk_parts))
    if "güvenlik kural" not in risk_tr.casefold():
        risk_tr += ". Güvenlik kurallarına, izinlere ve sistem ayarlarına dokunmaz."

    if status == "applied":
        action_plan_tr = (
            f"Bu iyileştirme {file_count} dosya üzerinde uygulandı. "
            + ("İsterseniz tek tıkla önceki sürüme geri dönebilirsiniz." if has_rb else "")
        ).strip()
    elif status == "rolled_back":
        action_plan_tr = "Uygulanan değişiklik önceki sürüme geri alındı; dosyalar başlangıç durumundadır."
    elif status == "rejected":
        action_plan_tr = "Bu öneri reddedildi; hiçbir dosyada değişiklik yapılmadı."
    elif status == "failed_verification":
        action_plan_tr = "Yalıtılmış ortam testlerinden geçemediği için uygulanmasına izin verilmez."
    else:
        target_phrase = f"{file_count} uygulama dosyasında" if file_count > 0 else "ilgili bileşende"
        rb_phrase = " Uygulamadan önce tek tıkla geri alma yedeği saklanır." if has_rb else ""
        action_plan_tr = f"Onaylarsanız {target_phrase} yalıtılmış ortamda test edilen güncelleme uygulanır.{rb_phrase}"

    tests_plain = (
        "Yalıtılmış test ortamında uyumluluk ve güvenlik kontrollerinden geçti · Geri alma hazır"
        if tests_ok
        else "Doğrulama testleri tamamlanmadı"
    )
    tech_lines = [
        f"Öneri ID: {pr['id']} · Tür: {pr.get('kind') or '—'} · Durum: {status}",
        f"Etkilenen dosyalar: {', '.join(files) or 'yok'}",
        f"Lisans: {pr.get('license_name') or '—'} · Uyumluluk: {pr.get('compatibility_tr') or '—'}",
        f"İzole test alanı: {pr.get('worktree_branch') or '—'} · Geri alma yaması: {'Var' if has_rb else 'Yok'}",
        f"Test raporu: {test_rep}",
    ]
    return {
        **pr,
        "updated_tr": fmt_ts_tr(pr.get("updated_at")),
        "provider_tr": provider_tr(pr.get("provider_used", "")),
        "status_tr": proposal_status_tr(status),
        "files_text": ", ".join(files),
        "finding_tr": finding_tr,
        "benefit_tr": benefit_tr,
        "risk_tr": risk_tr,
        "action_plan_tr": action_plan_tr,
        "tests_plain_tr": tests_plain,
        "technical_details_tr": "\n".join(tech_lines),
    }


def _humanize_pause_reason(raw_reason: str, workload_mode: str, status: str) -> str:
    wm = str(workload_mode or "").strip().lower()
    raw = str(raw_reason or "").strip()
    low = raw.casefold()

    if wm in ("gaming", "compile", "render") or any(f"({k})" in low for k in ("gaming", "compile", "render")):
        if "(gaming)" in low or wm == "gaming":
            return "Oyun oynandığı için otonom araştırma duraklatıldı."
        if "(compile)" in low or wm == "compile":
            return "Yoğun derleme işlemi sürdüğü için otonom araştırma duraklatıldı."
        if "(render)" in low or wm == "render":
            return "Video veya görsel işleme sürdüğü için otonom araştırma duraklatıldı."
    if "kota" in low and ("bilinmiyor" in low or "bilinmediği" in low):
        return "Abonelik kota bilgisi henüz okunamadığı için model kullanan araştırma başlatılmadı."
    if "koruma sınırının altında" in low or "koruma eşiğinin" in low:
        return strip_technical_jargon(raw, max_len=240)
    if "ücretli api" in low:
        return "Ücretli API kullanımı kapalı olduğu için araştırma engellendi."
    if "kaynak sınırı" in low or "cpu %" in low:
        return "İşlemci veya bellek kullanımı belirlenen sınırın üzerinde olduğu için araştırma ertelendi."
    if status == "failed":
        return humanize_error(raw, fallback="Resmî kaynağa şu an ulaşılamadı; daha sonra tekrar denenebilir.")
    return strip_technical_jargon(raw, max_len=240) or (
        "Sistem koruması nedeniyle araştırma duraklatıldı." if status == "paused" else "Araştırma güvenlik sınırı nedeniyle başlatılmadı."
    )


def _is_guard_run(r: dict[str, Any]) -> bool:
    return (
        str(r.get("category") or "").strip().lower() == "guard"
        or str(r.get("topic_key") or "").strip().lower() == "guard_gate"
    )


def partition_and_coalesce_research_runs(raw_runs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Separate real research runs from guard checks, and coalesce repeated pause/block guard rows."""
    real_runs: list[dict[str, Any]] = []
    guard_raw: list[dict[str, Any]] = []

    for r in raw_runs:
        if _is_guard_run(r):
            guard_raw.append(r)
        else:
            status = str(r.get("status") or "")
            status_tr = {
                "completed": "Tamamlandı",
                "no_new_gain": "Yeni kazanım yok",
                "paused": "Duraklatıldı",
                "blocked": "Engellendi",
                "failed": "Erişilemedi",
            }.get(status, status or "Bilinmiyor")
            wl_mode = str(r.get("workload_mode") or "idle")
            wl_tr = humanize_workload(wl_mode)
            sources = list(r.get("sources") or [])
            first_src = sources[0] if sources and isinstance(sources[0], dict) else {}
            result_plain = (
                strip_technical_jargon(str(r.get("summary_tr") or ""), max_len=360)
                if status in ("completed", "no_new_gain")
                else _humanize_pause_reason(str(r.get("pause_reason_tr") or ""), wl_mode, status)
            )
            tech = (
                f"Çalıştırma ID: {r['id']} · Konu anahtarı: {r['topic_key']} · Tetikleyici: {r['trigger_mode']}\n"
                f"Arayüz: {'Açık' if r.get('gui_open') else 'Kapalı (arka plan)'} · İş yükü: {wl_mode} · "
                f"CPU: {r['cpu_pct'] if r.get('cpu_pct') is not None else '—'}% · "
                f"RAM: {r['ram_pct'] if r.get('ram_pct') is not None else '—'}%\n"
                + (
                    f"Kalan kota: %{float(r['remaining_quota_pct']):.0f}"
                    if r.get("remaining_quota_pct") is not None
                    else "Kalan kota: Bilinmiyor (model kotası harcanmadı)"
                )
            )
            if r.get("technical_note"):
                tech += f"\nTeknik not: {r['technical_note']}"
            elif status == "failed" and r.get("pause_reason_tr"):
                tech += f"\nHam hata: {r['pause_reason_tr']}"

            real_runs.append({
                **r,
                "is_guard": False,
                "merged_ids": [r["id"]],
                "merged_ids_csv": str(r["id"]),
                "repeat_count": int(r.get("repeat_count") or 1),
                "created_tr": fmt_ts_tr(r.get("created_at")),
                "status_tr": status_tr,
                "provider_tr": provider_tr(r.get("provider_used", "")),
                "workload_tr": wl_tr,
                "result_plain_tr": result_plain,
                "learned_count": len(r.get("learned_lesson_ids") or []),
                "sources_count": len(sources),
                "first_source_url": str(first_src.get("url") or ""),
                "first_source_title": str(first_src.get("title") or ""),
                "technical_details_tr": tech,
            })

    # Coalesce repeated guard/pause checks that share the same status + workload + normalized plain reason (within same day / consecutive window)
    guard_groups: list[dict[str, Any]] = []
    for r in guard_raw:
        status = str(r.get("status") or "paused")
        wl_mode = str(r.get("workload_mode") or "unknown")
        plain_reason = _humanize_pause_reason(str(r.get("pause_reason_tr") or ""), wl_mode, status)
        created_ts = float(r.get("created_at") or 0.0)
        finished_ts = float(r.get("finished_at") or created_ts)
        day_key = datetime.fromtimestamp(created_ts).strftime("%Y-%m-%d") if created_ts > 0 else ""
        group_key = (status, wl_mode, plain_reason, day_key)
        row_rep = max(1, int(r.get("repeat_count") or 1))

        if guard_groups and guard_groups[-1]["_group_key"] == group_key:
            grp = guard_groups[-1]
            grp["merged_ids"].append(r["id"])
            grp["repeat_count"] += row_rep
            grp["first_at"] = min(grp["first_at"], created_ts)
            grp["last_at"] = max(grp["last_at"], finished_ts, created_ts)
            continue

        guard_groups.append({
            "_group_key": group_key,
            "id": r["id"],
            "merged_ids": [r["id"]],
            "repeat_count": row_rep,
            "first_at": created_ts,
            "last_at": max(finished_ts, created_ts),
            "status": status,
            "status_tr": "Duraklatıldı" if status == "paused" else "Engellendi",
            "workload_mode": wl_mode,
            "workload_tr": humanize_workload(wl_mode),
            "title_tr": (
                f"{WORKLOAD_PAUSE_PHRASES_TR.get(wl_mode, 'Koruma kuralı nedeniyle')} duraklatıldı"
                if status == "paused"
                else "Güvenlik veya kota sınırı nedeniyle başlatılmadı"
            ),
            "reason_plain_tr": plain_reason,
            "trigger_mode": str(r.get("trigger_mode") or ""),
            "gui_open": bool(r.get("gui_open")),
            "cpu_pct": r.get("cpu_pct"),
            "ram_pct": r.get("ram_pct"),
            "remaining_quota_pct": r.get("remaining_quota_pct"),
            "raw_reason": str(r.get("pause_reason_tr") or ""),
        })

    guard_out: list[dict[str, Any]] = []
    for grp in guard_groups:
        rep = grp["repeat_count"]
        first_tr = fmt_ts_tr(grp["first_at"])
        last_clock = fmt_clock_tr(grp["last_at"])
        first_clock = fmt_clock_tr(grp["first_at"])
        if rep > 1 and first_clock and last_clock and first_clock != last_clock:
            time_span_tr = f"{first_tr} – {last_clock} · {rep} kontrol birleştirildi"
        elif rep > 1:
            time_span_tr = f"{first_tr} · {rep} kontrol birleştirildi"
        else:
            time_span_tr = first_tr

        tech = (
            f"Birleştirilen kayıt sayısı: {rep} · Satır ID'leri: {', '.join(grp['merged_ids'][:6])}"
            + (f" (+{len(grp['merged_ids']) - 6})" if len(grp["merged_ids"]) > 6 else "")
            + f"\nTetikleyici: {grp['trigger_mode']} · İş yükü kodu: {grp['workload_mode']} · "
            f"CPU: {grp['cpu_pct'] if grp['cpu_pct'] is not None else '—'}% · "
            f"RAM: {grp['ram_pct'] if grp['ram_pct'] is not None else '—'}%\n"
            f"Ham kayıt metni: {grp['raw_reason']}"
        )
        guard_out.append({
            "id": grp["id"],
            "is_guard": True,
            "merged_ids": grp["merged_ids"],
            "merged_ids_csv": ",".join(grp["merged_ids"]),
            "repeat_count": rep,
            "status": grp["status"],
            "status_tr": grp["status_tr"],
            "workload_tr": grp["workload_tr"],
            "title_tr": grp["title_tr"],
            "reason_plain_tr": grp["reason_plain_tr"],
            "time_span_tr": time_span_tr,
            "created_tr": fmt_ts_tr(grp["last_at"]),
            "technical_details_tr": tech,
        })

    return real_runs, guard_out


def build_research_status_summary(
    *,
    settings: dict[str, Any],
    real_runs: list[dict[str, Any]],
    guard_events: list[dict[str, Any]],
    busy: bool,
    quota_now: float | None,
    active_workload: str,
    weekly_completed_count: int,
    daily_quota_used_pct: float = 0.0,
    cpu_pct: float | None = None,
    ram_pct: float | None = None,
    last_refreshed_tr: str = "",
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Compute clear Turkish current status, next scheduled research time, quota/blocker note, and latest real result."""
    now = float(now_ts if now_ts is not None else datetime.now().timestamp())
    enabled = bool(settings.get("enabled"))
    res_enabled = bool(settings.get("self_improvement_research"))
    freq = str(settings.get("research_frequency") or "weekly")
    weekly_cap = int(settings.get("max_weekly_research_runs") or 3)
    reserve_pct = int(settings.get("min_quota_reserve_pct") or 25)
    daily_budget = int(settings.get("daily_quota_budget_pct") or 10)
    max_cpu = int(settings.get("research_max_cpu_pct") or 45)
    max_ram = int(settings.get("research_max_ram_pct") or 75)
    idle_only = bool(settings.get("research_idle_only", True))

    # Latest real research run & latest completed run
    last_real = real_runs[0] if real_runs else {}
    last_completed = next((r for r in real_runs if r.get("status") == "completed"), {})
    last_completed_at = float(last_completed.get("created_at") or 0.0)
    load_exceeded = bool(
        idle_only
        and ((cpu_pct is not None and cpu_pct > max_cpu) or (ram_pct is not None and ram_pct > max_ram))
    )

    blocker_tr = ""
    blocker_tone = ""

    # Current status + tone (ALWAYS reflects LIVE workload/resources, NEVER stuck on old pause rows!)
    if not enabled:
        current_state_tr = "Öğrenme kapalı"
        current_state_tone = "muted"
        next_run_tr = "Öğrenme açılana kadar planlanmaz"
    elif busy:
        current_state_tr = "Şu an araştırma yapılıyor…"
        current_state_tone = "accent"
        next_run_tr = "Şu an devam ediyor"
    elif not res_enabled:
        current_state_tr = "Otomatik araştırma kapalı (elle başlatabilirsiniz)"
        current_state_tone = "muted"
        next_run_tr = "Otomatik zamanlama kapalı"
    elif freq == "manual":
        current_state_tr = "Yalnızca elle çalıştırma modunda"
        current_state_tone = "muted"
        next_run_tr = "Yalnız «Şimdi Araştır» ile çalışır"
    else:
        interval_s = _FREQ_INTERVAL_SECONDS.get(freq, 7 * 86400.0)
        next_ts = (last_completed_at + interval_s) if last_completed_at > 0 else 0.0
        if active_workload in ("gaming", "compile", "render"):
            pause_phrase = WORKLOAD_PAUSE_PHRASES_TR.get(active_workload, "Yoğun kullanım nedeniyle")
            current_state_tr = f"{pause_phrase} duraklatıldı"
            current_state_tone = "warning"
            blocker_tr = f"{pause_phrase} araştırma bekletiliyor; işlem bitince otomatik devam eder."
            blocker_tone = "warning"
            if next_ts > now:
                next_run_tr = f"{fmt_ts_tr(next_ts)} ({humanize_workload(active_workload).lower()} bitince)"
            else:
                next_run_tr = f"{humanize_workload(active_workload)} bitip bilgisayar boşa geçince otomatik devam eder"
        elif load_exceeded:
            current_state_tr = "İşlemci veya bellek kullanımı yüksek olduğu için duraklatıldı"
            current_state_tone = "warning"
            blocker_tr = (
                f"Sistem yükü sınırın üzerinde (işlemci %{cpu_pct or 0:.0f}/{max_cpu} · bellek %{ram_pct or 0:.0f}/{max_ram}); "
                "yük düşünce otomatik devam eder."
            )
            blocker_tone = "warning"
            next_run_tr = "Sistem yükü düşünce otomatik devam eder"
        elif weekly_completed_count >= weekly_cap:
            current_state_tr = f"Haftalık araştırma sınırına ulaşıldı ({weekly_completed_count}/{weekly_cap})"
            current_state_tone = "muted"
            blocker_tr = f"Bu hafta {weekly_cap} araştırma tamamlandı; haftalık sınır dolduğu için sonraki hafta devam eder."
            blocker_tone = "info"
            next_run_tr = fmt_ts_tr(next_ts) if next_ts > now else "Önümüzdeki hafta uygun boş zamanda"
        elif next_ts > now:
            rem_s = max(0.0, next_ts - now)
            if rem_s < 3600:
                rem_tr = f"{max(1, int(round(rem_s / 60)))} dk sonra"
            elif rem_s < 86400:
                rem_tr = f"{max(1, int(round(rem_s / 3600)))} saat sonra"
            else:
                rem_tr = f"{max(1, int(round(rem_s / 86400)))} gün sonra"
            current_state_tr = "Etkin · Sonraki zamanını bekliyor"
            current_state_tone = "success"
            next_run_tr = f"{fmt_ts_tr(next_ts)} ({rem_tr})"
        else:
            current_state_tr = "Etkin ve hazır · Bilgisayar boşa geçince otomatik başlar"
            current_state_tone = "success"
            next_run_tr = "Bilgisayar boşa geçtiğinde (en yakın uygun anda)"

    # Explicit, honest quota protection notice (never loosens quota guards!)
    daily_used = round(max(0.0, float(daily_quota_used_pct or 0.0)), 1)
    daily_quota_label_tr = f"Günlük kullanılan kota: %{daily_used:.1f} / %{daily_budget}"
    if quota_now is None:
        quota_label_tr = f"{daily_quota_label_tr} · Abonelik kotası okunamadı (yalnızca ücretsiz resmî kaynaklar taranır)"
        if res_enabled and not blocker_tr:
            blocker_tr = "Abonelik kota bilgisi şu an okunamadığı için model kullanan analiz kapalı; yalnızca ücretsiz resmî kaynaklar kontrol edilir."
            blocker_tone = "info"
    elif quota_now < reserve_pct:
        quota_label_tr = f"Kalan kota %{quota_now:.0f} (koruma sınırı %{reserve_pct}) · {daily_quota_label_tr}"
        if res_enabled and not blocker_tr:
            blocker_tr = (
                f"Kalan abonelik kotanız (%{quota_now:.0f}) belirlediğiniz %{reserve_pct} koruma sınırının altında. "
                "Model kullanan analiz duraklatıldı; yalnızca ücretsiz resmî kaynaklar kontrol edilebilir."
            )
            blocker_tone = "warning"
    else:
        quota_label_tr = f"Kalan kota %{quota_now:.0f} (en az %{reserve_pct} korunur) · {daily_quota_label_tr}"

    # Separate: Last SUCCESSFUL research vs Last ATTEMPT (could be success, no_new_gain, failed, or paused guard)
    if last_completed:
        last_success_tr = (
            f"{last_completed.get('topic_title_tr', '—')} ({last_completed.get('created_tr', '—')})"
        )
        last_success_summary_tr = str(last_completed.get("result_plain_tr") or "")
    else:
        last_success_tr = "Henüz yeni kazanımlı araştırma tamamlanmadı"
        last_success_summary_tr = ""

    if last_real:
        last_run_tr = str(last_real.get("created_tr") or "—")
        last_topic_tr = str(last_real.get("topic_title_tr") or "—")
        last_status_tr = str(last_real.get("status_tr") or "Tamamlandı")
        last_summary_tr = str(last_real.get("result_plain_tr") or "")
        last_attempt_tr = f"{last_topic_tr} · {last_status_tr} ({last_run_tr})"
    else:
        last_run_tr = "Henüz yapılmadı"
        last_topic_tr = "—"
        last_status_tr = current_state_tr
        last_summary_tr = ""
        last_attempt_tr = (
            f"{guard_events[0]['reason_plain_tr']} ({guard_events[0]['created_tr']})"
            if guard_events
            else "Henüz girişim yapılmadı"
        )

    latest_guard_note_tr = ""
    if guard_events:
        g0 = guard_events[0]
        latest_guard_note_tr = f"Son koruma kontrolü: {g0['reason_plain_tr']} ({g0['time_span_tr']})"

    return {
        "enabled": res_enabled,
        "busy": bool(busy),
        "active_workload": active_workload,
        "active_workload_tr": humanize_workload(active_workload),
        "current_state_tr": current_state_tr,
        "current_state_tone": current_state_tone,
        "next_run_tr": next_run_tr,
        "blocker_tr": blocker_tr,
        "blocker_tone": blocker_tone,
        "last_run_tr": last_run_tr,
        "last_topic_tr": last_topic_tr,
        "last_status_tr": last_status_tr,
        "last_summary_tr": last_summary_tr,
        "last_success_tr": last_success_tr,
        "last_success_summary_tr": last_success_summary_tr,
        "last_attempt_tr": last_attempt_tr,
        "latest_guard_note_tr": latest_guard_note_tr,
        "last_refreshed_tr": last_refreshed_tr,
        "total_runs": len(real_runs),
        "total_guard_groups": len(guard_events),
        "quota_known": quota_now is not None,
        "quota_label_tr": quota_label_tr,
        "daily_quota_used_pct": daily_used,
        "daily_quota_label_tr": daily_quota_label_tr,
        "min_quota_reserve_pct": reserve_pct,
        "daily_quota_budget_pct": daily_budget,
        "frequency": freq,
    }


_DOMAIN_LABELS_TR: dict[str, str] = {
    "general": "Genel görevler",
    "files": "Dosya işlemleri",
    "desktop": "Masaüstü kontrolü",
    "browser": "Tarayıcı işlemleri",
    "system": "Sistem kontrolleri",
    "packages": "Paket yönetimi",
    "office": "Belge ve ofis",
    "web": "Web ve araştırma",
    "guardian": "Güvenlik ve Muhafız",
    "video": "Video ve medya",
    "audio": "Ses ve konuşma",
    "network": "Ağ ve bağlantı",
}


def _domain_label_tr(key: str) -> str:
    k = str(key or "general").strip().lower()
    if k in _DOMAIN_LABELS_TR:
        return _DOMAIN_LABELS_TR[k]
    return humanize_capability(k) or k


def _fmt_signed_pct_tr(val: float | None, *, positive_label: str, negative_label: str) -> str:
    if val is None:
        return "Henüz yeterli eşdeğer ölçüm yok"
    if abs(val) < 0.05:
        return "%0,0 (fark yok)"
    if val > 0:
        return f"%{val:.1f} {positive_label}"
    return f"%{abs(val):.1f} {negative_label}"


def present_measurable_stats(
    measurable: dict[str, Any],
    stale_lessons: list[dict[str, Any]],
    counts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Present strictly real SQLite learning statistics & before/after A/B table for QML (zero fabrication)."""
    cnt = counts or {}
    sufficient = bool(measurable.get("sufficient_data"))
    no_data_tr = "Henüz yeterli eşdeğer ölçüm yok"

    dur_pct = measurable.get("duration_saved_pct")
    dur_ms = measurable.get("duration_saved_ms")
    if sufficient and dur_pct is not None and dur_ms is not None:
        sec_abs = abs(float(dur_ms)) / 1000.0
        if float(dur_pct) > 0:
            duration_saving_tr = f"%{float(dur_pct):.1f} daha hızlı (-{sec_abs:.2f} sn)"
        elif float(dur_pct) < 0:
            duration_saving_tr = f"%{abs(float(dur_pct)):.1f} daha yavaş (+{sec_abs:.2f} sn)"
        else:
            duration_saving_tr = "Fark yok (0,00 sn)"
    else:
        duration_saving_tr = no_data_tr

    tok_pct = measurable.get("token_saved_pct")
    tok_cnt = measurable.get("token_saved_count")
    if sufficient and tok_pct is not None and tok_cnt is not None:
        tok_abs = int(round(abs(float(tok_cnt))))
        if float(tok_pct) > 0:
            token_saving_tr = f"%{float(tok_pct):.1f} tasarruf (-{tok_abs} token)"
        elif float(tok_pct) < 0:
            token_saving_tr = f"%{abs(float(tok_pct)):.1f} artış (+{tok_abs} token)"
        else:
            token_saving_tr = "Fark yok (0 token)"
    else:
        token_saving_tr = no_data_tr

    tool_saved = measurable.get("tool_calls_saved")
    if sufficient and tool_saved is not None:
        if float(tool_saved) > 0:
            tool_saving_tr = f"-{float(tool_saved):.1f} araç çağrısı"
        elif float(tool_saved) < 0:
            tool_saving_tr = f"+{abs(float(tool_saved)):.1f} araç çağrısı"
        else:
            tool_saving_tr = "Fark yok"
    else:
        tool_saving_tr = no_data_tr

    overall_rate = measurable.get("overall_success_rate_pct")
    succ_cnt = int(measurable.get("overall_success_count") or 0)
    dec_cnt = int(measurable.get("overall_decided_count") or 0)
    if overall_rate is not None and dec_cnt > 0:
        overall_success_rate_tr = f"%{float(overall_rate):.1f} ({succ_cnt}/{dec_cnt})"
    else:
        overall_success_rate_tr = "Henüz ölçüm yok"

    comp_rows: list[dict[str, Any]] = []
    for c in (measurable.get("comparisons") or []):
        bd = c.get("before_avg_duration_ms")
        ad = c.get("after_avg_duration_ms")
        dp = c.get("duration_saved_pct")
        bt = c.get("before_avg_tokens")
        at = c.get("after_avg_tokens")
        tp = c.get("token_saved_pct")
        b_tools = c.get("before_avg_tool_calls")
        a_tools = c.get("after_avg_tool_calls")
        sd = c.get("success_rate_delta_pp")
        # Same domain/provider/model does not mean equal task size: when the median
        # tool-call count differs >=1.5x the duration delta mostly reflects task
        # complexity, not learning. Flag it; never hide the measured value.
        mismatch = False
        if b_tools is not None and a_tools is not None:
            lo, hi = sorted((float(b_tools), float(a_tools)))
            mismatch = hi >= 3.0 and (lo <= 0.0 or hi / lo >= 1.5)
        comparability_tr = (
            f"Gruplar eşdeğer değil: araç çağrısı {float(b_tools):.1f} → {float(a_tools):.1f}; "
            "süre farkı büyük ölçüde görev karmaşıklığından kaynaklanabilir."
            if mismatch else ""
        )
        comp_rows.append({
            "complexity_mismatch": mismatch,
            "comparability_tr": comparability_tr,
            "domain_key": str(c.get("domain_key") or "general"),
            "domain_label_tr": _domain_label_tr(str(c.get("domain_key") or "general")),
            "model_id": str(c.get("model_id") or "—"),
            "provider_tr": provider_tr(str(c.get("provider") or "")),
            "samples_tr": f"Önce {int(c.get('before_count') or 0)} · Sonra {int(c.get('after_count') or 0)}",
            "before_duration_tr": fmt_duration_tr(int(round(float(bd)))) if bd is not None else "—",
            "after_duration_tr": fmt_duration_tr(int(round(float(ad)))) if ad is not None else "—",
            "duration_diff_tr": _fmt_signed_pct_tr(dp, positive_label="daha hızlı", negative_label="daha yavaş") if dp is not None else "—",
            "before_tokens_tr": f"{int(round(float(bt)))}" if bt is not None else "—",
            "after_tokens_tr": f"{int(round(float(at)))}" if at is not None else "—",
            "token_diff_tr": _fmt_signed_pct_tr(tp, positive_label="tasarruf", negative_label="artış") if tp is not None else "Ölçüm yok",
            "tools_tr": f"{float(b_tools):.1f} → {float(a_tools):.1f}" if (b_tools is not None and a_tools is not None) else "—",
            "success_diff_tr": (
                f"{float(c.get('before_success_rate_pct') or 0):.0f}% → {float(c.get('after_success_rate_pct') or 0):.0f}%"
                + (f" ({float(sd):+.1f} puan)" if sd is not None else "")
            ),
            "duration_improved": bool(dp is not None and float(dp) > 0),
            "token_improved": bool(tp is not None and float(tp) > 0),
        })

    stale_out: list[dict[str, Any]] = []
    for s in (stale_lessons or []):
        stale_out.append({
            "id": str(s.get("id") or ""),
            "title_tr": strip_technical_jargon(str(s.get("title_tr") or "Ders"), max_len=100),
            "status": str(s.get("status") or ""),
            "stale_reason_key": str(s.get("stale_reason_key") or ""),
            "stale_reason_tr": str(s.get("stale_reason_tr") or ""),
            "age_days": int(round(float(s.get("age_days") or 0))),
            "use_count": int(s.get("use_count") or 0),
            "pinned": bool(s.get("pinned")),
            "cleanable": bool(s.get("cleanable")),
        })

    avg_dur = measurable.get("avg_episode_duration_ms")
    cached_tokens = int(measurable.get("total_cached_tokens") or 0)
    # Antigravity reports input without the cached part, Codex with it: the sum of the parts means the same for both.
    tot_in = measurable.get("total_uncached_input_tokens")
    tot_in = int(measurable.get("total_input_tokens") or 0) if tot_in is None else int(tot_in) + cached_tokens
    tot_tokens = tot_in + int(measurable.get("total_output_tokens") or 0)

    return {
        "sufficient_data": sufficient,
        "status_message_tr": str(
            measurable.get("message_tr") or "Yeterli karşılaştırma verisi henüz oluşmadı"
        ),
        "duration_saving_tr": duration_saving_tr,
        "token_saving_tr": token_saving_tr,
        "tool_saving_tr": tool_saving_tr,
        "overall_success_rate_tr": overall_success_rate_tr,
        "avg_episode_duration_tr": fmt_duration_tr(int(round(float(avg_dur)))) if avg_dur else "—",
        "total_tokens_tr": (
            f"{tot_tokens:,} token (önbellekli: {cached_tokens:,})".replace(",", ".")
            if tot_tokens > 0
            else "Token ölçümü yok"
        ),
        "total_episodes": int(measurable.get("total_episodes") or 0),
        "verified_episodes": int(measurable.get("verified_episodes") or 0),
        "lessons_active": int(measurable.get("lessons_active") or cnt.get("lessons_active") or 0),
        "lessons_disabled": int(measurable.get("lessons_disabled") or cnt.get("lessons_disabled") or 0),
        "lessons_used": int(measurable.get("lessons_used") or 0),
        "skills_learned_active": int(cnt.get("skills_active") or measurable.get("skills_active") or 0),
        "skills_bundled_active": int(cnt.get("skills_bundled_active") or 0),
        "stale_count": len(stale_out),
        "cleanable_stale_count": sum(1 for x in stale_out if x.get("cleanable")),
        "comparisons": comp_rows,
        "complexity_mismatch_count": sum(1 for r in comp_rows if r["complexity_mismatch"]),
        "complexity_note_tr": (
            f"{sum(1 for r in comp_rows if r['complexity_mismatch'])}/{len(comp_rows)} karşılaştırma grubunda "
            "görev karmaşıklığı (araç çağrısı sayısı) farklı; hız farkı yalnız öğrenmenin etkisi değildir."
            if any(r["complexity_mismatch"] for r in comp_rows) else ""
        ),
        "stale_lessons": stale_out,
        "duration_saved_pct": dur_pct,
        "token_saved_pct": tok_pct,
    }


def build_learning_trend_summary(
    episodes: list[dict[str, Any]],
    presented_lessons: list[dict[str, Any]],
    *,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Build real 7d/30d trend summary, useful/review counts, and recent highlights (zero fabrication)."""
    now = float(now_ts if now_ts is not None else datetime.now().timestamp())
    c7 = now - 7 * 86400.0
    c30 = now - 30 * 86400.0

    # Archived, deprecated and disabled records are intentionally out of use:
    # they are neither useful nor awaiting review.
    in_scope_statuses = ("active", "candidate", "quarantined")
    in_scope = [
        l for l in presented_lessons
        if str(l.get("status") or "").strip().lower() in in_scope_statuses
    ]
    out_of_scope = len(presented_lessons) - len(in_scope)

    def _window_stats(cutoff: float) -> dict[str, Any]:
        eps = [e for e in episodes if float(e.get("created_at") or 0.0) >= cutoff]
        # Maintenance bumps updated_at; only lessons first learned in the window count.
        les = [l for l in in_scope if float(l.get("created_at") or 0.0) >= cutoff]
        succ = sum(
            1 for e in eps
            if str(e.get("outcome_class") or "") in ("first_attempt_success", "recovered_success")
            and not bool(e.get("user_corrected"))
        )
        decided = sum(
            1 for e in eps
            if str(e.get("outcome_class") or "") in ("first_attempt_success", "recovered_success", "failed", "partial")
            or bool(e.get("user_corrected"))
        )
        rate = round((succ / decided) * 100.0, 1) if decided > 0 else None
        return {
            "episodes": len(eps),
            "lessons": len(les),
            "verifiedSuccesses": succ,
            "successRatePct": rate,
            "labelTr": f"{len(eps)} görev · {len(les)} ders" + (f" · %{rate:.0f} başarı" if rate is not None else ""),
        }

    useful_lessons: list[dict[str, Any]] = []
    review_needed = 0
    revalidation_pending = 0
    for les in in_scope:
        st = str(les.get("status") or "").strip().lower()
        val_st = str(les.get("validity_status") or "valid").strip().lower()
        rate = les.get("success_rate_pct")
        needs_rev = bool(
            st in ("candidate", "quarantined")
            or les.get("is_stale")
            or val_st in ("needs_review", "low_success_disabled")
            or (rate is not None and float(rate) < 50.0)
        )
        # OS/app drift is re-verified automatically on next use; it is neither
        # a user review item nor proven useful on the current environment.
        env_drift = bool(les.get("needs_revalidation") or val_st == "needs_revalidation")
        if needs_rev:
            review_needed += 1
        elif env_drift:
            revalidation_pending += 1
        is_useful = bool(
            st == "active"
            and not needs_rev
            and not env_drift
            and (
                les.get("pinned")
                or les.get("protected")
                or str(les.get("trust_tier") or "") == "user_confirmed"
                or (int(les.get("success_count") or 0) > 0 and (rate is None or float(rate) >= 60.0))
                or (float(les.get("confidence") or 0.0) >= 0.65 and int(les.get("failure_count") or 0) == 0)
            )
        )
        if is_useful:
            useful_lessons.append(les)

    # "Son öğrenilen" follows the day a lesson was learned: use and maintenance touch updated_at and would keep the same few on top.
    useful_lessons.sort(key=lambda x: float(x.get("created_at") or x.get("updated_at") or 0.0), reverse=True)
    highlights = [
        {
            "id": str(l.get("id") or ""),
            "title_tr": str(l.get("display_title_tr") or l.get("title_tr") or ""),
            "plain_what_learned_tr": str(l.get("plain_what_learned_tr") or l.get("what_learned_tr") or ""),
            "plain_benefit_tr": str(l.get("plain_benefit_tr") or ""),
            "plain_usefulness_tr": str(l.get("plain_usefulness_tr") or ""),
            "protection_tier": str(l.get("protection_tier") or "cleanable"),
            "protection_label_tr": str(l.get("protection_label_tr") or "Temizlenebilir"),
            "updated_tr": str(l.get("updated_tr") or "—"),
            "learned_at_tr": fmt_ts_tr(l.get("created_at") or l.get("updated_at")),
        }
        for l in useful_lessons[:4]
    ]

    return {
        "last7d": _window_stats(c7),
        "last30d": _window_stats(c30),
        "usefulCount": len(useful_lessons),
        "reviewNeededCount": review_needed,
        "revalidationPendingCount": revalidation_pending,
        "inScopeLessonCount": len(in_scope),
        "outOfScopeLessonCount": out_of_scope,
        "scopeNoteTr": (
            f"Kullanımdaki {len(in_scope)} kayıt sayılır: {len(useful_lessons)} faydalı, "
            f"{review_needed} incelenmeli, {revalidation_pending} sistem/uygulama güncellemesi "
            f"sonrası ilk kullanımda yeniden doğrulanacak. "
            f"Arşivlenmiş veya kullanımdan kaldırılmış {out_of_scope} kayıt bu sayılara katılmaz."
        ),
        "recentHighlights": highlights,
    }
