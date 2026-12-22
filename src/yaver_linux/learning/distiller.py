"""Deterministic Zero-LLM Learning Distiller (6.2 — Learning from Verified Execution Evidence).

Invariants:
- Zero unnecessary LLM calls: distills solely from real verified tool chains, failure diagnoses,
  successful recoveries, and explicit user corrections.
- Unverified outcomes (`verified=False`) NEVER create active lessons.
- Untrusted input turns (`had_untrusted_input=True`) never copy text from that input into a lesson. A lesson
  built only from Yaver's own verified interface actions (capability names + fixed templates) keeps its
  trust; one whose method could have been steered into a high-risk action stays an untrusted candidate.
- Generalizes across capability/domain patterns (NEVER hardcodes task-specific literal answers).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

from ..plain_turkish import capitalize_tr, humanize_capability, humanize_error, humanize_error_category, strip_technical_jargon
from .procedures import build_safe_procedure_template, only_screen_steps, shorter_way, teaches_nothing
from .store import LearningStore
from .turkish_nlp import normalize_turkish_text, strip_internal_prompt_context, turkish_light_stem


@dataclass
class EpisodeInput:
    provider: str
    model_id: str
    mode: str
    goal_signature: str
    domain_tags: list[str] = field(default_factory=list)
    tool_chain: list[dict[str, Any]] = field(default_factory=list)
    superseded_failures: list[dict[str, Any]] = field(default_factory=list)
    applied_lesson_ids: list[str] = field(default_factory=list)
    applied_skill_slugs: list[str] = field(default_factory=list)
    outcome_class: str = "first_attempt_success"  # first_attempt_success | recovered_success | partial | failed | cancelled
    verified: bool = False
    user_corrected: bool = False
    user_correction_text: str = ""
    user_correction_scope: str = ""
    had_untrusted_input: bool = False
    duration_ms: int = 0
    screenshots_count: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    uncached_input_tokens: int = 0
    output_tokens: int = 0
    model_calls_count: int = 0
    ocr_calls_count: int = 0
    failed_calls_count: int = 0
    denied_calls_count: int = 0
    user_interventions_count: int = 0
    provider_switched: bool = False
    fallback_from: str = ""
    continuation_rounds: int = 0


PREVIEW_QUALITY_LABELS = {
    "equal_size": "görseller ekranda aynı boyutta",
    "different_sources": "görsellerin kaynakları ayrı",
    "no_emoji": "metin emojisiz",
    "colored_headings": "başlık rengi gövde renginden farklı",
}


def _verified_tools(ep: EpisodeInput) -> list[dict[str, Any]]:
    return [
        t for t in ep.tool_chain
        if isinstance(t, dict) and t.get("ok", True) and t.get("verified", True)
        and (t.get("cap") or t.get("capability"))
    ]


def _quality_criterion(tool: dict[str, Any]) -> str:
    capability = str(tool.get("cap") or tool.get("capability") or "")
    if capability == "browser.verify_preview_images":
        passed = tool.get("quality_checks") or {}
        conditions = [
            label for key, label in PREVIEW_QUALITY_LABELS.items() if passed.get(key) is True
        ]
        return "Beklenen sayıda görsel görünür ve yüklenmiş" + (", " + ", ".join(conditions) if conditions else "") + "."
    if capability.startswith("kde."):
        return "Uygulanan ayarı Plasma'dan yeniden oku ve istenen değerle karşılaştır."
    if capability.startswith(("files.", "office.")):
        return "Hedef dosya ve beklenen biçim için aracın bağımsız doğrulaması başarılı olmalı."
    if capability.startswith(("desktop.", "interaction.")):
        return "Doğrulamayı aynı hedef pencereye veya erişilebilir öğeye bağla."
    return "İşlem sonucunu hedefe ait bağımsız okumayla doğrula."


def _verified_technique(tool: dict[str, Any]) -> str:
    # Reuse the technique, never the target, OCR text, arguments or a raw user instruction.
    if tool.get("verified") is not True:
        return ""
    cap = tool.get("cap") or tool.get("capability")
    if cap == "desktop.hover" and tool.get("hover_changed") is True:
        return ("Liste öğelerini yeni sayfa açmadan incelemek için imleci öğenin üzerine getir, "
                "gecikmeli açılan kartı bekle ve yalnız değişen bölgeyi oku. "
                "Bilgiyi aynı satırla eşleştir. Kart görünmezse sonuç varsayma.")
    if cap == "desktop.inspect_region":
        return ("Ekrandaki küçük yazıları okurken hedef pencerenin yalnız ilgili bölgesini "
                "yakınlaştır ve metni aynı bölgeden doğrula.")
    if cap == "browser.upload_file":
        return ("Görseli veya dosyayı editöre eklerken editörün kendi yükleme alanını kullan; yükleme bitince "
                "taslak önizlemesinde görselin göründüğünü ve doğru yerde olduğunu doğrula.")
    if cap == "system.verify_python_script":
        return ("Python betiğini çalıştırmadan önce yalıtılmış doğrulamada sözdizimi ve "
                "bağımlılık sonuçlarını denetle.")
    return ""


_APP_NAME_RE = re.compile(r"[\w][\w .+\-]{1,39}")
# Plain key names / combos only ("Escape", "ctrl+shift+n", "F5"); anything with spaces or shell text is dropped.
_SAFE_KEY_RE = re.compile(r"(?i)(?:(?:ctrl|control|alt|shift|super|meta)\+){0,3}[a-z0-9_]{1,12}")

# Interface actions whose verified sequence is Yaver's own operating experience. Web content read in the
# same turn may inform WHAT was typed, but the learned lesson stores only the method, never the content.
_OWN_INTERFACE_PREFIXES = ("desktop.", "interaction.", "browser.", "clipboard.", "office.")


def _own_experience(ep: "EpisodeInput", tools: list[dict[str, Any]]) -> bool:
    """True when a lesson from ``tools`` can be trusted although the turn read untrusted content."""
    if not ep.had_untrusted_input:
        return True
    for tool in tools:
        cap = str(tool.get("cap") or tool.get("capability") or "")
        if tool.get("read_only") or not cap:
            continue
        if not cap.startswith(_OWN_INTERFACE_PREFIXES):
            return False
    return True


# Passive read-only observation tools must not be learned as alternative_strategy replacements
# for failed write/interaction tools.
_PASSIVE_OBSERVATION_CAPS: frozenset[str] = frozenset({
    "desktop.get_app_state",
    "desktop.list_windows",
    "desktop.discover_apps",
    "desktop.focused_window",
    "desktop.capture_screen",
    "desktop.inspect_region",
    "desktop.screenshot",
    "desktop.screen_share_status",
    "desktop.is_running",
    "browser.screenshot",
    "browser.snapshot",
    "browser.read_content",
    "browser.discover_elements",
    "browser.verify_preview_images",
    "files.list",
    "files.list_dir",
    "files.stat",
    "files.find",
    "files.read_text",
    "clipboard.read",
})

_COMPATIBLE_ALT_FAMILIES: tuple[frozenset[str], ...] = (
    frozenset({"web", "browser", "research"}),
    frozenset({"desktop", "interaction", "browser"}),
    frozenset({"files", "office", "system"}),
    frozenset({"packages", "system"}),
)


def _is_valid_alternative_pair(failed_cap: str, alt_cap: str, tool_chain: list[dict[str, Any]]) -> bool:
    """Reject passive observation tools replacing mutating actions and unrelated cross-family pairings."""
    f_cap = str(failed_cap or "").strip()
    a_cap = str(alt_cap or "").strip()
    if not f_cap or not a_cap:
        return False
    f_fam = f_cap.split(".", 1)[0]
    a_fam = a_cap.split(".", 1)[0]
    if f_fam != a_fam and not any(f_fam in grp and a_fam in grp for grp in _COMPATIBLE_ALT_FAMILIES):
        return False
    failed_is_obs = f_cap in _PASSIVE_OBSERVATION_CAPS or any(
        isinstance(t, dict) and (t.get("cap") or t.get("capability")) == f_cap and bool(t.get("read_only"))
        for t in (tool_chain or [])
    )
    if not failed_is_obs and a_cap in _PASSIVE_OBSERVATION_CAPS:
        return False
    return True


def _method_tool(tools: list[dict[str, Any]]) -> dict[str, Any]:
    return next((tool for tool in reversed(tools) if not tool.get("read_only")), tools[-1] if tools else {})


_USER_CORRECTION_RE = re.compile(
    r"(?:^(?:hayır|yanlış|düzeltme|öyle\s+değil|böyle\s+yapma)\b|"
    r"\bbundan\s+sonra\b.{3,160}\b(?:kullan|yap|tercih\s+et|göster|yaz|ekle|ver|hazırla|sun|sırala|ayır|başla|bitir|olsun|uygula|seç|kontrol\s+et)\w*\b|"
    r"\bbir\s+dahaki\s+sefere\b.{3,160}\b(?:kullan|yap|tercih\s+et|göster|yaz|ekle|ver|hazırla|sun|sırala|olsun)\w*\b|"
    r"\bbunu\s+(?:kural|tercih|yöntem|çalışma\s+tercihi)\s+olarak\s+(?:öğren|kaydet|hatırla)\w*\b|"
    r"\b(?:forum\s+rehber\w*|rehber\w*|konular\w*|sunum\w*|pdf\w*)\s*(?:de|da|inde|ında|lerde|larda)\b.{3,180}\b(?:m[üu]mk[üu]n\s+oldu[gğ]unca|her\s+zaman|daima|t[üu]rk[çc]e|renkli|emojisiz|olsun|kullan\w*|ekle\w*|yap\w*)\b|"
    r"\bm[üu]mk[üu]n\s+oldu[gğ]unca\b.{2,120}\b(?:t[üu]rk[çc]e|renkli|emojisiz|olsun|kullan\w*|se[çc]\w*|yap\w*)\b|"
    r"\b(?:her\s+zaman|daima)\b.{2,120}\b(?:t[üu]rk[çc]e|renkli|emojisiz|olsun|kullan\w*|ekle\w*|yap\w*|tercih\s+et\w*)\b|"
    r"\b(?:ba[şs]l[ıi]k\w*\s+renkli|renkli\s+ba[şs]l[ıi]k\w*|t[üu]rk[çc]e\s+(?:g[öo]rsel|resim|[sş]ema)|emojisiz)\b.{0,100}\b(?:olsun|kullan\w*|yap\w*|ekle\w*|istiyorum)\b|"
    r"\bdoğrusu\s*[:\-])",
    re.I,
)

_SCOPE_META_WORDS = frozenset({
    "bundan", "sonra", "bir", "dahaki", "sefere", "her", "zaman", "hayir", "yanlis",
    "duzeltme", "dogrusu", "boyle", "oyle", "degil", "yapma", "lutfen", "bana", "bunu",
    "kural", "tercih", "yontem", "olarak", "ogren", "kaydet", "hatirla", "kullan",
    "yap", "yaz", "ver", "ekle", "goster", "olsun", "mutlaka", "once", "icin", "ile",
    "veya", "ama", "fakat", "gibi", "daha", "cok", "tum", "butun", "calisma", "tercihi",
})


# A follow-up that says the previous result was wrong or incomplete ("Hani resimler nerede?", "bu resimler
# değil", "en alttaki görsel saçma", "niye duruyon"). Generic Turkish dissatisfaction, not task phrases.
_FOLLOWUP_DISSATISFACTION_RE = re.compile(
    r"\bhani\b[^.?!]{0,60}\b(?:nerede|nerde|nerden|yok)\b"
    r"|\b(?:saçma|sacma|alakasız|alakasiz|olmamış|olmamis|olmadı|olmadi|yanlış|yanlis|bozuk|bozulmuş|bozulmus"
    r"|bozdun|çalışmıyor|calismiyor|çalışmadı|calismadi|işe\s+yaramadı|ise\s+yaramadi|eksik\s+kalmış|eksik\s+kaldı)\b"
    r"|\b(?:bu|bunlar|o|onlar|şu|su)\s+(?:\w+\s+){0,2}değil\b"
    r"|\b(?:böyle|boyle|öyle|oyle)\s+değil(?:di)?\b"
    r"|\b(?:niye|neden|niçin)\s+(?:dur\w*|yapma\w*|göndermed\w*|gondermed\w*|eklemed\w*|bitirmed\w*|bırakt\w*)",
    re.I,
)
_PRAISE_RE = re.compile(r"^\s*(?:güzel|guzel|harika|süper|super|mükemmel|tamam|teşekkür|tesekkur|eline\s+sağlık)\b", re.I)


def detect_followup_dissatisfaction(user_text: str) -> bool:
    """True when the user reports that the previous turn's result was wrong, missing or stopped early."""
    raw = strip_internal_prompt_context(user_text).strip()
    if not raw or len(raw) > 600 or _PRAISE_RE.search(raw):
        return False
    return bool(_FOLLOWUP_DISSATISFACTION_RE.search(raw))


def detect_user_correction_turn(user_text: str) -> tuple[bool, str]:
    """Detect explicit Turkish user corrections cleanly without leaking one-off task sentences."""
    raw = strip_internal_prompt_context(user_text).strip()
    if len(raw) < 12 or len(raw) > 1600:
        return False, ""
    if not _USER_CORRECTION_RE.search(raw):
        return False, ""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", raw) if s.strip()]
    matched = [s for s in sentences if _USER_CORRECTION_RE.search(s)]
    if matched:
        extracted = " ".join(matched)
    else:
        extracted = raw
    if len(extracted) > 280:
        cut = extracted[:280].rsplit(" ", 1)[0].rstrip(",;:")
        extracted = cut if len(cut) >= 24 else extracted[:280]
    if len(extracted) < 12:
        return False, ""
    return True, extracted


def _clean_scope(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.:/\->]", "", str(raw or "").strip())[:90]


def _extract_domain_scope(goal_signature: str, domain_tags: list[str], tool_chain: list[dict[str, Any]]) -> str:
    """Derive a generalized, reusable scope key from capability/domain rather than a one-off prompt."""
    caps = [str(t.get("cap") or t.get("capability") or "").strip() for t in tool_chain if isinstance(t, dict)]
    caps = [c for c in caps if c]
    if caps:
        primary = caps[-1]
        if domain_tags:
            tag = _clean_scope(str(domain_tags[0]))
            if tag:
                return _clean_scope(f"{tag}:{primary}")
        return _clean_scope(primary)
    if domain_tags:
        return _clean_scope(f"domain:{domain_tags[0]}")
    # Turkish-aware topic extraction: normalize diacritics, drop meta-instruction stopwords,
    # and stem topic words so unrelated user preferences never collide on 'general:bundan_sonra'.
    folded = normalize_turkish_text(str(goal_signature or ""))
    raw_words = re.findall(r"[a-z0-9]{3,}", folded)
    topic_stems: list[str] = []
    for w in raw_words:
        st = turkish_light_stem(w)
        if w in _SCOPE_META_WORDS or st in _SCOPE_META_WORDS or len(st) < 3:
            continue
        if st not in topic_stems:
            topic_stems.append(st)
        if len(topic_stems) >= 3:
            break
    return _clean_scope("pref:" + "_".join(topic_stems)) if topic_stems else "general:workflow"


class LearningDistiller:
    """Distills real verified turn telemetry into reusable lessons with zero extra model calls."""

    def __init__(self, store: LearningStore) -> None:
        self.store = store

    def _learn_app_procedure(self, ep: EpisodeInput, episode_id: str) -> dict[str, Any] | None:
        """Learn how one desktop app was driven in a verified turn, scoped to that app's name.

        Only the launched app's catalog name, humanized step kinds and plain key names are stored;
        typed text, coordinates, OCR and arguments never enter the lesson."""
        chain = [t for t in ep.tool_chain if isinstance(t, dict)]
        names = list(dict.fromkeys(
            str(t.get("app_name") or "").strip() for t in chain
            if (t.get("cap") or t.get("capability")) == "desktop.launch_app" and t.get("ok", True)
        ))
        names = [n for n in names if n and _APP_NAME_RE.fullmatch(n)]
        if len(names) != 1:
            return None
        app = names[0]
        slug = re.sub(r"[^a-z0-9]+", "_", normalize_turkish_text(app)).strip("_")[:40]
        if len(slug) < 3:
            return None
        keys = list(dict.fromkeys(
            str(t.get("key") or "").strip() for t in chain
            if (t.get("cap") or t.get("capability")) == "desktop.press_key" and t.get("ok", True)
            and _SAFE_KEY_RE.fullmatch(str(t.get("key") or "").strip())
        ))[:6]
        steps = list(dict.fromkeys(
            h for h in (
                humanize_capability(str(t.get("cap") or t.get("capability") or "")) for t in chain
                if t.get("ok", True) and not t.get("read_only")
            ) if h and h != "ilgili işlem"
        ))[:5]
        if not steps or not keys:
            return None  # "open it, click, type" is how every app is used
        body = f"{app} görevinde doğrulanan yol: {' → '.join(steps)}. "
        if keys:
            body += (f"Bu uygulamada kullanılan klavye kısayolları sırasıyla: {', '.join(keys)}; uygunsa "
                     "fareyle aramak yerine önce bunları dene. ")
        body += "Her adımın sonucunu aynı uygulama penceresinde doğrula; bitince kapandığını denetle."
        own = _own_experience(ep, [t for t in chain if t.get("ok", True)])
        return self.store.upsert_lesson(
            kind="working_method",
            scope_key=_clean_scope(f"app:{slug}"),
            title_tr=f"{app} ile doğrulanmış çalışma yolu",
            lesson_tr=body,
            alternative_tr="desktop.press_key" if keys else "desktop.launch_app",
            source_origin="verified_episode",
            provider_origin=ep.provider or "shared",
            trust_tier="verified_auto" if own else "untrusted_candidate",
            status="active" if own else "candidate",
            alpha_delta=1.0,
            episode_id=episode_id,
        )

    def _learn_place(self, ep: EpisodeInput, episode_id: str) -> dict[str, Any] | None:
        from .places import place_lesson, worked_page, worked_route
        page = worked_page(ep.tool_chain, strip_internal_prompt_context(ep.goal_signature))
        if not page:
            return None
        lesson = place_lesson(page, worked_route(ep.tool_chain, page))
        known = next((les for les in self.store.list_place_lessons() if les.get("scope_key") == lesson["scope_key"]), None)
        if known and str(known.get("lesson_tr") or "").startswith(lesson["lesson_tr"]):
            lesson["lesson_tr"] = str(known["lesson_tr"])  # this time without named steps: what is known about them stays
        return self.store.upsert_lesson(
            kind="working_method", **lesson, alternative_tr="desktop.open_url",
            source_origin="verified_episode", provider_origin="shared", trust_tier="verified_auto", status="active",
            alpha_delta=1.0, half_life_days=120.0, episode_id=episode_id,
        )

    def ingest_turn(self, ep: EpisodeInput) -> dict[str, Any]:
        settings = self.store.get_settings()
        if not settings["enabled"]:
            return {"ok": False, "reason": "Öğrenme kapalı.", "lessons_created": []}

        ep_res = self.store.record_episode(
            provider=ep.provider,
            model_id=ep.model_id,
            mode=ep.mode,
            goal_signature=ep.goal_signature,
            domain_tags=ep.domain_tags,
            tool_chain=ep.tool_chain,
            superseded_failures=ep.superseded_failures,
            applied_lesson_ids=ep.applied_lesson_ids,
            applied_skill_slugs=ep.applied_skill_slugs,
            outcome_class=ep.outcome_class,
            verified=ep.verified,
            user_corrected=ep.user_corrected,
            had_untrusted_input=ep.had_untrusted_input,
            duration_ms=ep.duration_ms,
            tool_calls_count=len(ep.tool_chain),
            screenshots_count=ep.screenshots_count,
            input_tokens=ep.input_tokens,
            cached_input_tokens=ep.cached_input_tokens,
            uncached_input_tokens=ep.uncached_input_tokens,
            output_tokens=ep.output_tokens,
            model_calls_count=ep.model_calls_count,
            ocr_calls_count=ep.ocr_calls_count,
            failed_calls_count=ep.failed_calls_count,
            denied_calls_count=ep.denied_calls_count,
            user_interventions_count=ep.user_interventions_count,
            provider_switched=ep.provider_switched,
            fallback_from=ep.fallback_from,
            continuation_rounds=ep.continuation_rounds,
        )
        if not ep_res.get("ok"):
            return {"ok": False, "reason": ep_res.get("reason", ""), "lessons_created": []}

        episode_id = str(ep_res["id"])
        created_ids: list[str] = []
        quarantined_ids: list[str] = []

        # 1. Reinforce or penalize previously applied lessons based on verified turn outcome
        if ep.applied_lesson_ids:
            if ep.verified and ep.outcome_class in ("first_attempt_success", "recovered_success") and not ep.user_corrected:
                self.store.reinforce_lesson_ids(ep.applied_lesson_ids, succeeded=True)
            elif ep.outcome_class == "failed" or ep.user_corrected:
                self.store.reinforce_lesson_ids(ep.applied_lesson_ids, succeeded=False)
            elif ep.outcome_class == "partial":
                # Balanced mild negative/stagnant signal on partial turns (eliminates failure blindness
                # without aggressively deprecating lessons after a single incomplete turn).
                self.store.reinforce_lesson_ids(ep.applied_lesson_ids, succeeded=False, partial=True)

        # 2. Explicit user correction (highest trust tier, supersedes contradicting old knowledge)
        if ep.user_corrected and ep.user_correction_text.strip():
            scope = _clean_scope(ep.user_correction_scope) or _extract_domain_scope(
                ep.goal_signature, ep.domain_tags, ep.tool_chain
            )
            scope_tr = humanize_capability(scope)
            res = self.store.upsert_lesson(
                kind="user_correction",
                scope_key=scope,
                title_tr=f"Sizin belirttiğiniz çalışma tercihi ({scope_tr})",
                lesson_tr=ep.user_correction_text.strip(),
                source_origin="user_correction",
                provider_origin=ep.provider or "shared",
                trust_tier="user_confirmed",
                status="active",
                alpha_delta=3.0,
                pinned=False,
                half_life_days=90.0,
                episode_id=episode_id,
                supersede_contradicting=True,
            )
            if res.get("ok"):
                created_ids.append(str(res["id"]))
            elif res.get("quarantined"):
                quarantined_ids.append(str(res["id"]))

        # 3. NEVER promote unverified outcomes into learned knowledge!
        if not ep.verified:
            return {
                "ok": True,
                "episode_id": episode_id,
                "lessons_created": created_ids,
                "quarantined": quarantined_ids,
                "skipped_unverified": True,
            }

        target_status = "candidate" if ep.had_untrusted_input else "active"

        # 3b. App-scoped working path (app name + step kinds + safe key names), retrievable by the app's name.
        app_res = self._learn_app_procedure(ep, episode_id)
        if app_res is not None:
            if app_res.get("ok"):
                created_ids.append(str(app_res["id"]))
            elif app_res.get("quarantined"):
                quarantined_ids.append(str(app_res["id"]))

        # 3c. The page this work was done on, so the next similar task starts there instead of searching for it.
        place_res = self._learn_place(ep, episode_id)
        if place_res is not None and place_res.get("ok"):
            created_ids.append(str(place_res["id"]))

        # 4. Recovered success: learn exact failed method -> root cause -> verified working alternative
        if ep.outcome_class == "recovered_success" and ep.superseded_failures:
            verified_tools = _verified_tools(ep)
            method = _method_tool(verified_tools)
            working_capability = str(method.get("cap") or method.get("capability") or "")
            preview_tool = next((t for t in reversed(verified_tools)
                                 if (t.get("cap") or t.get("capability")) == "browser.verify_preview_images"), None)
            for fail in ep.superseded_failures[:3]:
                if not isinstance(fail, dict):
                    continue
                failed_cap = str(fail.get("cap") or fail.get("capability") or "").strip()
                err_cat = str(fail.get("category") or fail.get("error_category") or "tool_error").strip()
                err_reason = str(fail.get("reason") or fail.get("error") or "").strip()
                if not failed_cap:
                    continue
                # Never learn permission bypasses from policy denials!
                if err_cat == "insufficient_permissions":
                    continue
                # Prefer the verified step that actually replaced this failure (same tool family, later in
                # the turn); reject passive observation tools replacing writes and unrelated cross-family fallbacks.
                paired = str(fail.get("alternative") or "").strip()
                fail_working = paired or working_capability
                if not _is_valid_alternative_pair(failed_cap, fail_working, ep.tool_chain):
                    continue
                alt_cap = fail_working
                own = _own_experience(ep, [
                    {"cap": c, "read_only": False} for c in (failed_cap, fail_working)
                    if c and not any((t.get("cap") or t.get("capability")) == c and t.get("read_only")
                                     for t in ep.tool_chain if isinstance(t, dict))
                ])
                criterion_tool = (preview_tool if preview_tool and fail_working.startswith("browser.")
                                  else ({"cap": fail_working} if paired else method))
                scope = _clean_scope(f"{failed_cap}->{fail_working or 'alt'}")
                failed_tr = humanize_capability(failed_cap)
                failed_cap_title = capitalize_tr(failed_tr) if failed_tr else "İlgili işlem"
                alt_plain = humanize_capability(fail_working) if fail_working else strip_technical_jargon(alt_cap, max_len=140)
                if ep.had_untrusted_input:
                    # The error text may echo page content; keep only the deterministic category.
                    err_reason = ""
                reason_plain = (
                    humanize_error(err_reason, fallback=humanize_error_category(err_cat), max_len=120)
                    if err_reason
                    else humanize_error_category(err_cat)
                )
                lesson_body = (
                    f"{failed_cap_title} başarısız olduğunda ({reason_plain}), "
                    f"doğrulanmış alternatif yöntem olarak {alt_plain} kullan. "
                    + (_quality_criterion(criterion_tool) if criterion_tool else "")
                )
                lesson_title = f"{failed_cap_title} için doğrulanmış alternatif yöntem"
                if failed_cap == fail_working:
                    # The same tool worked on a later try: "use scrolling instead of scrolling" would teach nothing.
                    lesson_title = f"{failed_cap_title} ilk denemede olmazsa"
                    lesson_body = (f"{failed_cap_title} başarısız olduğunda ({reason_plain}) başka yönteme geçme: bu nedeni "
                                   "gider ve aynı aracı bir kez daha kullan. "
                                   + (_quality_criterion(criterion_tool) if criterion_tool else ""))
                res = self.store.upsert_lesson(
                    kind="alternative_strategy",
                    scope_key=scope,
                    title_tr=lesson_title,
                    lesson_tr=lesson_body,
                    alternative_tr=alt_cap,
                    source_origin="recovered_episode",
                    provider_origin=ep.provider or "shared",
                    trust_tier="verified_auto" if own else "untrusted_candidate",
                    status="active" if own else target_status,
                    alpha_delta=2.0,
                    episode_id=episode_id,
                )
                if res.get("ok"):
                    created_ids.append(str(res["id"]))
                elif res.get("quarantined"):
                    quarantined_ids.append(str(res["id"]))

        # 4b. Pure tool-order recovery: files.write_text failed before files.mkdir succeeded -> actionable active rule.
        if ep.outcome_class == "recovered_success" and ep.superseded_failures:
            failed_caps_set = {str(f.get("cap") or f.get("capability") or "") for f in ep.superseded_failures if isinstance(f, dict)}
            ok_caps_set = {str(t.get("cap") or t.get("capability") or "") for t in _verified_tools(ep)}
            if "files.write_text" in failed_caps_set and "files.mkdir" in ok_caps_set:
                mk_res = self.store.upsert_lesson(
                    kind="working_method",
                    scope_key="files:mkdir_before_write",
                    title_tr="Alt klasöre dosya yazmadan önce klasör oluşturma",
                    lesson_tr=(
                        "Yeni bir alt klasör içine dosya veya taslak yazmadan önce hedef klasörü `files.mkdir` ile oluştur; "
                        "doğrudan `files.write_text` çağırmak üst klasör yoksa gereksiz hata üretir."
                    ),
                    alternative_tr="files.mkdir",
                    source_origin="recovered_episode",
                    provider_origin=ep.provider or "shared",
                    trust_tier="verified_auto",
                    status="active",
                    alpha_delta=2.0,
                    episode_id=episode_id,
                )
                if mk_res.get("ok"):
                    created_ids.append(str(mk_res["id"]))
                elif mk_res.get("quarantined"):
                    quarantined_ids.append(str(mk_res["id"]))

        # 5. Verified success (first-attempt OR recovered) with concrete technique/domain pattern -> reusable working_method
        if ep.outcome_class in ("first_attempt_success", "recovered_success") and ep.tool_chain:
            verified_tools = _verified_tools(ep)
            ok_caps = [
                str(t.get("cap") or t.get("capability") or "").strip()
                for t in verified_tools
            ]
            unique_caps = list(dict.fromkeys(c for c in ok_caps if c))
            preview = next((t for t in reversed(verified_tools)
                            if (t.get("cap") or t.get("capability")) == "browser.verify_preview_images"), None)
            own = _own_experience(ep, verified_tools)
            technique = next((t for t in verified_tools if _verified_technique(t)), None)
            cap_set_pre = set(unique_caps)
            proc_tpl = build_safe_procedure_template(
                verified_tools,
                goal_signature=ep.goal_signature,
                had_untrusted_input=ep.had_untrusted_input,
            )
            _OFFICE_CONVERT_CAPS = frozenset({
                "office.create_document", "office.export_pdf", "office.create_spreadsheet",
                "office.create_presentation", "convert.files", "documents.combine_pdf", "files.scan_threats",
            })
            _SYS_DIAG_CAPS = frozenset({
                "system.process_network_usage", "system.diagnose_network_dns", "system.network_quality",
                "system.diagnose_performance", "system.coredump_inspect", "system.journal_query",
                "system.storage_health", "system.processes_inspect", "system.services_inspect",
            })
            has_research_report = bool(
                (cap_set_pre & {"web.search", "web.read_pages", "web.read_page", "web.inspect_video_transcript"})
                and (cap_set_pre & {"files.write_text", "office.create_document", "browser.open_local_preview"})
            )
            patch_count = sum(1 for c in ok_caps if c == "files.patch_text")
            is_bloated_turn = bool(
                ep.continuation_rounds > 0
                or len(ep.tool_chain) >= 20
                or patch_count >= 4
            )
            has_concrete_recipe = bool(
                preview
                or technique
                or has_research_report
                or (cap_set_pre & {"packages.install_user_release", "packages.build_user_release_from_source", "packages.update_user_release", "packages.run_user_release"})
                or (cap_set_pre & _SYS_DIAG_CAPS)
                or (cap_set_pre & _OFFICE_CONVERT_CAPS)
                or any(c.startswith("kde.") and c != "kde.inspect_desktop" for c in cap_set_pre)
            )
            if is_bloated_turn and not preview:
                # Never promote a slow/bloated multi-round or patch-storm turn as an active "fast method";
                # extract only a concise efficiency note as a candidate so the slow path is not imitated.
                eff_tip = shorter_way(verified_tools).strip()
                if eff_tip and not teaches_nothing({"kind": "working_method", "lesson_tr": eff_tip}):
                    eff_scope = _clean_scope(f"efficiency:{_extract_domain_scope(ep.goal_signature, ep.domain_tags, verified_tools)}")
                    eff_res = self.store.upsert_lesson(
                        kind="working_method",
                        scope_key=eff_scope,
                        title_tr="Daha verimli tamamlama notu",
                        lesson_tr=eff_tip.lstrip(),
                        alternative_tr="",
                        source_origin="verified_episode",
                        provider_origin=ep.provider or "shared",
                        trust_tier="verified_auto" if own else "untrusted_candidate",
                        status="candidate",
                        alpha_delta=1.0,
                        episode_id=episode_id,
                    )
                    if eff_res.get("ok"):
                        created_ids.append(str(eff_res["id"]))
                    elif eff_res.get("quarantined"):
                        quarantined_ids.append(str(eff_res["id"]))
            elif unique_caps and (has_concrete_recipe or (ep.outcome_class == "first_attempt_success" and len(unique_caps) >= 2)):
                scope = _extract_domain_scope(ep.goal_signature, ep.domain_tags, verified_tools)
                _domain_tr_map = {
                    "files": "dosya ve klasör",
                    "desktop": "masaüstü ve pencere",
                    "interaction": "uygulama etkileşimi",
                    "browser": "tarayıcı ve web",
                    "web": "internet araştırması",
                    "research": "araştırma",
                    "system": "sistem ve donanım",
                    "office": "belge ve tablo",
                    "packages": "paket ve yazılım",
                    "guardian": "güvenlik ve sağlık",
                    "video": "video üretimi",
                }
                tr_tags = list(dict.fromkeys(_domain_tr_map.get(str(t).lower(), str(t)) for t in ep.domain_tags[:3]))
                method = _method_tool(verified_tools)
                primary_capability = str(method.get("cap") or method.get("capability"))
                primary_tr = humanize_capability(primary_capability)
                primary_title = capitalize_tr(primary_tr) if primary_tr else "Doğrulanmış işlem"
                human_steps = list(dict.fromkeys(
                    h for h in (humanize_capability(c) for c in unique_caps[:6])
                    if h and h != "ilgili işlem"
                ))
                steps = " → ".join(human_steps[:5])
                if not preview and not technique and len(human_steps) < 2:
                    # Never save tautological junk templates like "internet araştırması → internet araştırması"
                    return {
                        "ok": True,
                        "episode_id": episode_id,
                        "lessons_created": created_ids,
                        "quarantined": quarantined_ids,
                    }
                # Domain-specific reusable method extraction (general patterns, never hardcoded one-off answers)
                cap_set = set(unique_caps)
                if preview:
                    scope = "browser:rendered_draft_quality"
                    primary_title = "Forum ve belge taslağında önizleme doğrulaması"
                    lesson_body = "Taslağın son düzenlemesinden sonra görünür önizlemeyi aç ve yerleşimi denetle. "
                    lesson_body += _quality_criterion(preview)
                elif technique and len(unique_caps) <= 2:
                    primary_capability = str(technique.get("cap") or technique.get("capability"))
                    scope = _clean_scope(primary_capability)
                    primary_title = humanize_capability(primary_capability).capitalize()
                    lesson_body = _verified_technique(technique)
                elif cap_set & {"packages.install_user_release", "packages.build_user_release_from_source", "packages.update_user_release", "packages.run_user_release"}:
                    used_output_dir = any(
                        str(t.get("cap") or t.get("capability") or "") == "packages.run_user_release"
                        and ("output_dir" in str(t.get("args_summary") or "") or "output_dir" in str(t.get("summary") or "") or bool((t.get("args") or {}).get("output_dir")))
                        for t in verified_tools
                    )
                    used_features = any(
                        str(t.get("cap") or t.get("capability") or "") == "packages.build_user_release_from_source"
                        and ("features" in str(t.get("args_summary") or "") or bool((t.get("args") or {}).get("features")))
                        for t in verified_tools
                    )
                    if used_output_dir:
                        scope = "packages:sandbox_output_dir"
                        primary_title = "Kum havuzu sürüm çıktılarında output_dir kullanımı"
                        lesson_body = (
                            "Kum havuzunda (Bubblewrap) çalıştırılan kullanıcı sürümleri dosya üretecekse "
                            "`packages.run_user_release` çağrısında `output_dir` parametresiyle hedef klasörü ver; "
                            "aksi hâlde kum havuzu içinde üretilen dosyalar çıkışta kaybolur."
                        )
                    else:
                        scope = "packages:github_user_release_workflow"
                        primary_title = "GitHub uygulaması güvenli kurulum ve doğrulama yöntemi"
                        lesson_body = (
                            "GitHub'dan uygulama kurarken önce resmî depo, sürüm, mimari ve lisansı doğrula; "
                            "bütünlük özetini denetleyerek kullanıcı alanına kur, KDE menü kaydını kontrol et, "
                            "uygulamayı gerçekten çalıştırıp doğrula ve güncelleme/kaldırma yolunu hazır tut."
                        )
                        if used_features:
                            lesson_body += (
                                " Kaynaktan derlemede isteğe bağlı özellik gerekiyorsa "
                                "`packages.build_user_release_from_source` çağrısında `features` parametresini belirt."
                            )
                    lesson_body += shorter_way(verified_tools)
                elif cap_set & {"system.process_network_usage", "system.diagnose_network_dns", "system.network_quality"}:
                    scope = "system:headless_network_diagnostics"
                    primary_title = "Ekransız ağ ve süreç trafiği teşhis yöntemi"
                    lesson_body = (
                        "Ağ hızı, gecikme, DNS ve süreç başına trafik ölçümünde ekran paylaşımı veya Sistem Monitörü "
                        "açmadan doğrudan yerel ağ teşhis ve soket araçlarını kullan; sonucu canlı ölçümlerle doğrula."
                    ) + shorter_way(verified_tools)
                elif cap_set & _SYS_DIAG_CAPS:
                    scope = "system:diagnostic_verification_workflow"
                    primary_title = "Sistem ve donanım tanılama yöntemi"
                    lesson_body = (
                        f"Sistem ve günlük tanılama görevinde doğrulanmış adım sırası: {steps}. "
                        "Önce yerel salt-okunur ölçüm ve günlük araçlarını kullan, sonucu canlı sistem durumuyla doğrula."
                    ) + shorter_way(verified_tools)
                elif cap_set & _OFFICE_CONVERT_CAPS and (cap_set & {"web.search", "web.read_page", "web.read_pages", "web.inspect_video_transcript"}):
                    scope = "research:web_to_document_workflow"
                    primary_title = "İnternet araştırması ve belge üretme yöntemi"
                    lesson_body = (
                        f"Araştırma ve belge üretimi görevinde doğrulanmış adım sırası: {steps}. "
                        "Birden çok kaynağı `web.read_pages` ile toplu oku, yalnızca doğrulanan bilgileri belgeye yaz. "
                        + _quality_criterion(method)
                        + shorter_way(verified_tools)
                    )
                elif has_research_report:
                    scope = "research:web_to_report_workflow"
                    primary_title = "İnternet araştırması ve rapor üretme yöntemi"
                    lesson_body = (
                        "İnternet araştırması ve rapor görevinde kaynakları `web.read_pages` ile toplu oku, "
                        "Markdown/HTML çıktıyı tek geçişte eksiksiz yaz; yalnız görselli veya önizleme istenen "
                        "raporlarda yerel önizlemeyi tüm düzenlemeler bittikten sonra doğrula."
                        + shorter_way(verified_tools)
                    )
                elif cap_set & _OFFICE_CONVERT_CAPS:
                    scope = (
                        "files:security_scan_workflow"
                        if "files.scan_threats" in cap_set
                        else "office:document_convert_verify"
                    )
                    primary_title = (
                        "Klasör ve dosya güvenlik taraması yöntemi"
                        if "files.scan_threats" in cap_set
                        else "Belge ve dosya dönüştürme doğrulama yöntemi"
                    )
                    lesson_body = (
                        f"Belge, dosya dönüştürme veya güvenlik taraması görevinde doğrulanmış adım sırası: {steps}. "
                        + _quality_criterion(method)
                        + shorter_way(verified_tools)
                    )
                elif any(c.startswith("kde.") and c != "kde.inspect_desktop" for c in cap_set):
                    scope = "kde:reversible_customization_workflow"
                    primary_title = "KDE Plasma geri alınabilir özelleştirme yöntemi"
                    lesson_body = (
                        "KDE Plasma görünüm veya panel değişikliğinden önce mevcut durumu oku, değişikliği doğrulanmış "
                        "araçlarla uygula, canlı Plasma yapılandırmasından yeniden okuyarak doğrula ve geri alma yolunu koru."
                    ) + shorter_way(verified_tools)
                else:
                    if only_screen_steps(unique_caps):
                        # Looking, clicking and typing happen in every task: the order of such steps teaches nothing.
                        return {"ok": True, "episode_id": episode_id, "lessons_created": created_ids, "quarantined": quarantined_ids}
                    if tr_tags:
                        area_str = ", ".join(tr_tags)
                        area_str = area_str[0].upper() + area_str[1:]
                        lesson_body = f"{area_str} görevinde doğrulanan adım sırası: {steps}. " + _quality_criterion(method) + shorter_way(verified_tools)
                    else:
                        lesson_body = f"Benzer görevde doğrulanan adım sırası: {steps}. " + _quality_criterion(method) + shorter_way(verified_tools)
                has_verified_research_report = bool(
                    has_research_report
                    and (
                        not ep.had_untrusted_input
                        or bool(cap_set_pre & {"browser.open_local_preview", "browser.verify_preview_images", "office.create_document"})
                    )
                )
                promote_direct = bool(
                    preview
                    or has_verified_research_report
                    or (technique and len(unique_caps) <= 2)
                    or (not ep.had_untrusted_input and own and (
                        has_concrete_recipe or (proc_tpl is not None and bool(proc_tpl.get("shorter_way_tr")))
                    ))
                )
                desired_status = (
                    "active"
                    if (preview or has_verified_research_report)
                    else (("active" if own else target_status) if promote_direct else "candidate")
                )
                res = self.store.upsert_lesson(
                    kind="working_method",
                    scope_key=scope,
                    title_tr=f"{primary_title} için hızlı yöntem",
                    lesson_tr=lesson_body,
                    alternative_tr="browser.verify_preview_images" if preview else primary_capability,
                    source_origin="verified_episode",
                    provider_origin=ep.provider or "shared",
                    trust_tier="verified_auto" if (preview or has_verified_research_report or own) else "untrusted_candidate",
                    status=desired_status,
                    alpha_delta=1.0,
                    episode_id=episode_id,
                )
                if res.get("ok") and res.get("action") == "reinforced" and res.get("status") == "candidate" and own:
                    try:
                        with self.store._lock:
                            row_chk = self.store._conn.execute(
                                "SELECT alpha, trust_tier FROM learned_lessons WHERE id=?",
                                (str(res["id"]),),
                            ).fetchone()
                        if row_chk is not None and str(row_chk["trust_tier"]) == "verified_auto" and float(row_chk["alpha"]) >= 3.0:
                            self.store.set_lesson_state(str(res["id"]), status="active")
                    except Exception:
                        pass
                if res.get("ok"):
                    created_ids.append(str(res["id"]))
                elif res.get("quarantined"):
                    quarantined_ids.append(str(res["id"]))

        # 6. Verified failure with deterministic root cause -> tool_error / app_limitation
        elif ep.outcome_class == "failed" and ep.superseded_failures:
            for fail in ep.superseded_failures[:2]:
                if not isinstance(fail, dict):
                    continue
                failed_cap = str(fail.get("cap") or fail.get("capability") or "").strip()
                err_cat = str(fail.get("category") or "").strip()
                err_reason = str(fail.get("reason") or fail.get("error") or "").strip()
                if not failed_cap or err_cat == "insufficient_permissions" or not err_reason:
                    continue
                if err_cat in ("missing_dependency", "unsupported_capability", "infrastructure_defect"):
                    scope = _clean_scope(f"err:{failed_cap}:{err_cat}")
                    cap_tr = humanize_capability(failed_cap)
                    cap_title = capitalize_tr(cap_tr) if cap_tr else "İlgili işlem"
                    cat_tr = humanize_error_category(err_cat)
                    reason_plain = humanize_error(err_reason, fallback=cat_tr, max_len=160)
                    res = self.store.upsert_lesson(
                        kind="app_limitation" if err_cat == "unsupported_capability" else "tool_error",
                        scope_key=scope,
                        title_tr=f"{cap_title}: {cat_tr}",
                        lesson_tr=f"{cap_title} sırasında {cat_tr} nedeniyle işlem tamamlanamadı: {reason_plain}",
                        alternative_tr=str(fail.get("alternative") or ""),
                        source_origin="verified_failure",
                        provider_origin=ep.provider or "shared",
                        trust_tier="verified_auto",
                        status=target_status,
                        alpha_delta=1.0,
                        beta_delta=0.0,
                        episode_id=episode_id,
                    )
                    if res.get("ok"):
                        created_ids.append(str(res["id"]))
                    elif res.get("quarantined"):
                        quarantined_ids.append(str(res["id"]))

        return {
            "ok": True,
            "episode_id": episode_id,
            "lessons_created": created_ids,
            "quarantined": quarantined_ids,
        }
