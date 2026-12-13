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


def present_lesson(les: dict[str, Any]) -> dict[str, Any]:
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

    tech_lines = [
        f"Ders ID: {les['id']} · Kapsam: {les['scope_key']} · Tür: {les['kind']}",
        f"Güven sınıfı: {les['trust_tier']} · α={les['alpha']:.1f} / β={les['beta']:.1f} · Tazelik: %{decay_pct} · Kullanım: {les['use_count']}",
        f"Kaynak: {les['source_origin']} ({les['provider_origin']}) · Sistem imzası: {les.get('os_fingerprint') or '—'}",
    ]
    if raw_title:
        tech_lines.append(f"Ham başlık: {raw_title}")
    if raw_body:
        tech_lines.append(f"Ham kayıt: {raw_body}")
    if raw_alt:
        tech_lines.append(f"Ham alternatif/araç zinciri: {raw_alt}")
    if q_reason_raw:
        tech_lines.append(f"Ham engel nedeni: {q_reason_raw}")

    return {
        **les,
        "display_title_tr": display_title,
        "what_learned_tr": what_learned,
        "why_learned_tr": why_learned,
        "how_used_tr": how_used,
        "quarantine_reason_plain_tr": q_reason_plain,
        "updated_tr": fmt_ts_tr(les.get("updated_at")),
        "provider_tr": provider_tr(les.get("provider_origin", "")),
        "decay_pct": decay_pct,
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
