"""Provider-Agnostic Shared Learning Bridge for Codex, Antigravity ACP (Gemini) & Future Providers.

Guarantees:
- Identical learned lessons, skills, and desktop priors across Codex, Gemini ACP, and future providers.
- Stable prompt-cache fingerprints (`build_base_instructions` and `tools_root` stay untouched).
- Strictly bounded per-turn `turn_context` injection (<=1200 chars normal, <=600 chars under pressure).
- Zero extra LLM calls on normal turns.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .auto_curator import LearningAutoCurator
from .desktop_profiler import DesktopMethodProfiler
from .distiller import EpisodeInput, LearningDistiller, PREVIEW_QUALITY_LABELS, detect_followup_dissatisfaction, detect_user_correction_turn
from .observation import LearningObservationTracker
from ..plain_turkish import capitalize_tr, humanize_capability
from .presenter import present_lesson
from .procedures import EVOLVE_SUPPORT, MIN_SUPPORT, is_generic, repeated_path, specific_steps, trusted_episodes, verified_caps
from .skills import SkillCompiler
from .store import LearningStore
from .turkish_nlp import strip_internal_prompt_context, tokenize_turkish


# Passive read-only observation tools must NEVER be paired as an alternative_strategy
# replacement for a failed write / UI-interaction / navigation action.
_READ_ONLY_OBSERVATION_CAPS: frozenset[str] = frozenset({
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

_ALLOWED_READONLY_RECOVERY_CAPS: frozenset[str] = frozenset({
    "browser.open_local_preview",
    "web.read_page",
    "web.read_pages",
    "web.search",
})


def _paired_alternative(records, failed, verified, *, is_read_only=None) -> str:
    """The verified step that replaced ``failed``: a later, different capability of the same family.

    Never pairs a passive read-only observation tool (e.g. `desktop.get_app_state`,
    `desktop.list_windows`, `desktop.capture_screen`, `browser.screenshot`) as the
    replacement for a failed mutating/interaction tool.
    """
    try:
        start = next(i for i, r in enumerate(records) if r is failed)
    except StopIteration:
        return ""
    failed_cap = str(getattr(failed, "capability", "") or "")
    family = failed_cap.split(".", 1)[0]
    failed_is_obs = failed_cap in _READ_ONLY_OBSERVATION_CAPS or (
        callable(is_read_only) and bool(is_read_only(failed_cap)) and failed_cap not in _ALLOWED_READONLY_RECOVERY_CAPS
    )
    for r in records[start + 1:]:
        cand_cap = str(getattr(r, "capability", "") or "")
        if r not in verified or cand_cap == failed_cap or cand_cap.split(".", 1)[0] != family:
            continue
        if not failed_is_obs:
            if cand_cap in _READ_ONLY_OBSERVATION_CAPS:
                continue
            if (
                callable(is_read_only)
                and bool(is_read_only(cand_cap))
                and cand_cap not in _ALLOWED_READONLY_RECOVERY_CAPS
            ):
                continue
        return cand_cap
    return ""


_CONTINUATION_PROMPT_RE = re.compile(
    r"(?i)(?:otonom\s+düzeltme|eksik\s+kriter|tamamlama\s+turu|kalan\s+ölçüt|önceki\s+turda\s+tamamlanmayan)"
)
_EXPLICIT_PREV_CORRECTION_RE = re.compile(
    r"(?:^(?:hayır|hayir|yanlış|yanlis|düzeltme|duzeltme|öyle\s+değil|oyle\s+degil|böyle\s+yapma|boyle\s+yapma)\b"
    r"|\bdoğrusu\s*[:\-]|\bdüzelt(?:me)?\s*[:\-])",
    re.I,
)
_FAMILY_QUERY_CUES: tuple[tuple[str, frozenset[str]], ...] = (
    ("web.", frozenset({"arastir", "internet", "web", "kaynak", "haber", "rapor", "video", "sayfa", "guncel", "link", "url"})),
    ("research.", frozenset({"arastir", "internet", "web", "kaynak", "haber", "rapor", "surum", "dokuman"})),
    ("desktop.", frozenset({"pencere", "ekran", "tikla", "uygulama", "masa", "masaustu", "klavye", "imlec", "hover", "pano"})),
    ("browser.", frozenset({"tarayici", "sayfa", "onizleme", "html", "forum", "site", "taslak", "brave", "firefox", "chromium"})),
    ("system.", frozenset({"sistem", "donanim", "disk", "smart", "bellek", "ram", "cpu", "gpu", "sicaklik", "ag", "dns", "servis", "systemd", "gunluk", "journal", "performans"})),
    ("office.", frozenset({"docx", "pdf", "xlsx", "pptx", "donustur", "tablo", "csv", "slayt", "sunum", "belge"})),
    ("files.", frozenset({"dosya", "klasor", "dizin", "arsiv", "zip", "kopyala", "tasi", "sil", "yedek"})),
    ("kde.", frozenset({"kde", "plasma", "kwin", "tema", "panel", "widget", "duvar", "renk", "simge", "ikon", "ozellestir"})),
)


class SharedLearningRuntimeBridge:
    """Single host-side learning coordinator shared by Codex, Gemini ACP, and future providers."""

    NORMAL_CHAR_BUDGET = 1200
    PRESSURE_CHAR_BUDGET = 600

    def __init__(
        self,
        store: LearningStore,
        *,
        distiller: LearningDistiller | None = None,
        skills: SkillCompiler | None = None,
        desktop_profiler: DesktopMethodProfiler | None = None,
        memory_notes_getter=None,
        contract_store=None,
    ) -> None:
        self.store = store
        self._previous_turn: tuple[str, str] | None = None
        self._last_advisory_by_conv: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {}
        self._last_advisory_chars_by_conv: dict[str, int] = {}
        self.distiller = distiller or LearningDistiller(store)
        self.skills = skills or SkillCompiler(store)
        self.desktop_profiler = desktop_profiler or DesktopMethodProfiler(store)
        self.curator = LearningAutoCurator(store, skills=self.skills)
        self.observation = LearningObservationTracker(store)
        self.memory_notes_getter = memory_notes_getter
        self.contract_store = contract_store

    def stable_provider_catalog_fingerprint(self, *, provider: str, mode: str, capabilities: list[str]) -> str:
        """Compute session-stable prompt-cache key (MUST NOT depend on dynamic learning rows)."""
        payload = json.dumps(
            {"provider": provider, "mode": mode, "capabilities": sorted(capabilities)},
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def build_per_turn_advisory_context(
        self,
        *,
        provider: str,
        user_query: str,
        app_id: str = "",
        conversation_id: str = "",
        context_pressure_high: bool = False,
        lesson_limit: int = 4,
        skill_limit: int = 2,
    ) -> dict[str, Any]:
        """Build bounded per-turn advisory text for ANY provider (`codex`, `antigravity_acp`, etc.)."""
        settings = self.store.get_settings()
        if not settings["enabled"] or settings["observe_only"]:
            if self.contract_store is not None and conversation_id:
                self.contract_store.clear_conversation(conversation_id)
            return {
                "provider": provider,
                "injected": False,
                "reason": "disabled_or_observe_only",
                "turn_context_block": "",
                "lesson_ids": [],
                "skill_slugs": [],
                "chars": 0,
                "injected_context_chars": 0,
            }

        clean_query = strip_internal_prompt_context(user_query)
        q_toks = set(tokenize_turkish(clean_query))
        is_continuation_turn = bool(_CONTINUATION_PROMPT_RE.search(user_query or ""))
        if is_continuation_turn and conversation_id and conversation_id in self._last_advisory_by_conv:
            # Round 2+ continuation prompts already carry the prior turn's context; avoid re-injecting
            # the exact same advisory block and bloating input tokens on continuation rounds.
            return {
                "provider": provider,
                "injected": False,
                "reason": "continuation_dedup",
                "turn_context_block": "",
                "lesson_ids": [],
                "skill_slugs": [],
                "contract_criteria": [],
                "chars": 0,
                "injected_context_chars": 0,
            }

        eff_lesson_cap = max(1, min(4, int(lesson_limit)))
        eff_skill_cap = max(1, min(2, int(skill_limit)))

        from ..memory_store import guide_preference_applies
        from ..agent.preference_contract import (
            _check_current_turn_override, _preference_applies_to_query, shares_topic,
        )
        from .places import SCOPE_PREFIX, place_fits
        from .procedures import teaches_nothing
        from .store import GENERIC_WORKFLOW_STEMS
        from .turkish_nlp import _TR_STOPWORDS, turkish_light_stem

        q_topic_stems = {
            turkish_light_stem(t)
            for t in q_toks
            if len(t) >= 3
            and t not in _TR_STOPWORDS
            and t not in GENERIC_WORKFLOW_STEMS
            and turkish_light_stem(t) not in GENERIC_WORKFLOW_STEMS
        }
        q_all_stems = q_toks | q_topic_stems
        active_families = {fam for fam, cues in _FAMILY_QUERY_CUES if q_all_stems & cues}
        is_web_research_q = bool(q_all_stems & {"arastir", "kaynak", "internet", "web", "haber", "btrfs", "pipewire", "url", "link"})
        wants_office_convert = bool(q_all_stems & {"docx", "pdf", "xlsx", "pptx", "donustur", "tablo", "csv", "slayt", "sunum", "belge"})
        wants_desktop_ui = bool(
            app_id
            or (q_all_stems & {"pencere", "ekran", "tikla", "uygulama", "masa", "masaustu", "klavye", "imlec", "hover", "pano", "kwrite", "kate", "dolphin", "kcalc", "steam"})
        )
        wants_hover_ui = bool(q_all_stems & {"imlec", "hover", "liste", "fare", "mouse", "kart", "masaustu", "pencere"})
        wants_kde_ui = bool(q_all_stems & {"kde", "plasma", "kwin", "tema", "panel", "widget", "duvar", "renk", "simge", "ikon", "ozellestir"})
        wants_browser_ui = bool(q_all_stems & {"tarayici", "sayfa", "onizleme", "onizle", "html", "forum", "site", "taslak", "brave", "firefox", "chromium"})
        wants_system_ops = bool(q_all_stems & {"sistem", "donanim", "disk", "smart", "bellek", "ram", "cpu", "gpu", "sicaklik", "ag", "dns", "servis", "systemd", "gunluk", "journal", "performans", "paket", "pacman", "yay", "flatpak", "ses", "pil", "batarya"})
        wants_files_ops = bool(q_all_stems & {"dosya", "klasor", "dizin", "arsiv", "zip", "kopyala", "tasi", "sil", "yedek", "taslak", "html"})
        wants_python_ops = bool(q_all_stems & {"python", "betik", "script", "pip", "venv", "pytest", "modul", "modulu"})
        app_id_low = str(app_id or "").strip().casefold()

        def _scope_excluded(les: dict[str, Any]) -> bool:
            kind = str(les.get("kind") or "").strip().lower()
            scope = str(les.get("scope_key") or "").strip().casefold()
            if scope.startswith("efficiency:") or teaches_nothing(les):
                return True
            if scope.startswith(SCOPE_PREFIX):
                return not place_fits(les, clean_query)
            if kind == "user_correction":
                return False

            # Strict isolation for missing_dependency / tool_error / app_limitation lessons:
            # only allow when the turn's domain/tool family genuinely matches the failing capability.
            is_dep_or_err = (
                ":missing_dependency" in scope
                or ":unsupported_capability" in scope
                or ":infrastructure_defect" in scope
                or kind in ("tool_error", "app_limitation")
            )
            if is_dep_or_err:
                if "python" in scope and not wants_python_ops:
                    return True
                if scope.startswith(("desktop.", "desktop:", "interaction.", "interaction:")) and not wants_desktop_ui:
                    return True
                if scope.startswith(("browser.", "browser:")) and not wants_browser_ui:
                    return True
                if scope.startswith(("office.", "office:")) and not wants_office_convert:
                    return True
                if scope.startswith(("kde.", "kde:")) and not wants_kde_ui:
                    return True
                if scope.startswith(("web.", "web:", "research.", "research:")) and not (is_web_research_q or wants_browser_ui):
                    return True
                if scope.startswith(("system.", "system:", "packages.", "packages:")) and not (wants_system_ops or wants_python_ops):
                    return True
                if scope.startswith(("files.", "files:")) and not (wants_files_ops or wants_office_convert):
                    return True

            # Strict domain/tool-family matching so desktop.hover / desktop.* never leaks into web/kde/system turns
            if "desktop.hover" in scope or "list_inspection" in scope:
                if not (wants_desktop_ui and wants_hover_ui):
                    return True
            if scope.startswith("app:"):
                app_slug = scope.split(":", 1)[1].strip()
                if app_id_low and (app_slug in app_id_low or app_id_low in app_slug):
                    return False
                if app_slug and app_slug not in q_all_stems and not any(app_slug in t for t in q_toks):
                    return True
            if scope.startswith(("desktop:", "desktop.", "interaction:", "interaction.", "clipboard:")):
                if not wants_desktop_ui:
                    return True
            if scope.startswith(("kde:", "kde.")):
                if not wants_kde_ui:
                    return True
            if scope.startswith(("office:", "office.")):
                if not wants_office_convert:
                    return True
            if scope.startswith(("browser:", "browser.")):
                if not (wants_browser_ui or is_web_research_q):
                    return True
            if scope.startswith(("web:", "web.", "research:", "research.")):
                if not (is_web_research_q or wants_browser_ui):
                    return True
            if scope.startswith(("system:", "system.", "packages:", "packages.")):
                if "python" in scope:
                    if not wants_python_ops:
                        return True
                elif not wants_system_ops:
                    return True
            if scope.startswith(("files:", "files.")):
                if not (wants_files_ops or wants_office_convert):
                    return True
            return False

        def _user_correction_relevant(les: dict[str, Any]) -> bool:
            text = str(les.get("lesson_tr") or "")
            if not guide_preference_applies(text, clean_query):
                return False
            return bool(_preference_applies_to_query(text, clean_query) or shares_topic(text, clean_query))

        searched = self.store.search_lessons(
            clean_query, limit=eff_lesson_cap, include_candidates=False, require_relevance=True,
        )
        candidates_by_id: dict[str, dict[str, Any]] = {}
        for les in searched:
            lid = str(les.get("id") or "")
            if not lid or not guide_preference_applies(str(les.get("lesson_tr") or ""), clean_query):
                continue
            if _scope_excluded(les):
                continue
            if str(les.get("kind") or "") == "user_correction" and not _user_correction_relevant(les):
                continue
            candidates_by_id[lid] = les

        # Recall active standing user preferences (`user_correction`) whose domain/topic genuinely applies.
        try:
            standing_prefs = self.store.list_lessons(status="active", kind="user_correction", limit=12)
        except Exception:
            standing_prefs = []
        for pref in standing_prefs:
            pid = str(pref.get("id") or "")
            if pid and pid not in candidates_by_id and _user_correction_relevant(pref):
                candidates_by_id[pid] = pref

        # Recall relevant `working_method` lessons scored by scope alignment, shorter-way utility, and topic overlap
        # (never blind `updated_at DESC` preemption).
        try:
            quality_methods = self.store.list_lessons(status="active", kind="working_method", limit=24)
        except Exception:
            quality_methods = []
        for method in quality_methods:
            mid = str(method.get("id") or "")
            text = str(method.get("lesson_tr") or "")
            if not mid or mid in candidates_by_id or _scope_excluded(method):
                continue
            if guide_preference_applies(text, clean_query) and (
                shares_topic(text, clean_query) or _preference_applies_to_query(text, clean_query)
            ):
                candidates_by_id[mid] = method

        # The page where this kind of work was done before: at most one, and only when the same site is named again.
        try:
            places = self.store.list_place_lessons()
        except Exception:
            places = []
        fitting = [row for row in places if not _scope_excluded(row)]
        for row in places:
            candidates_by_id.pop(str(row.get("id") or ""), None)
        if fitting:
            candidates_by_id[str(fitting[0]["id"])] = fitting[0]

        # Allow verified `alternative_strategy` lessons matching the query's active tool family.
        if active_families:
            try:
                alt_lessons = self.store.list_lessons(status="active", kind="alternative_strategy", limit=12)
            except Exception:
                alt_lessons = []
            for alt in alt_lessons:
                aid = str(alt.get("id") or "")
                ascope = str(alt.get("scope_key") or "").casefold()
                if aid and aid not in candidates_by_id and not _scope_excluded(alt):
                    if any(ascope.startswith(fam) for fam in active_families):
                        candidates_by_id[aid] = alt

        def _lesson_rank(les: dict[str, Any]) -> tuple[int, int, int, int, int, float]:
            kind = str(les.get("kind") or "")
            scope = str(les.get("scope_key") or "").casefold()
            body = str(les.get("lesson_tr") or "")
            title = str(les.get("title_tr") or "")
            is_uc = 1 if kind == "user_correction" else 0
            # Direct scope match against active query families (e.g. research: / web. on web research)
            scope_prefixes = tuple(f.rstrip(".") for f in active_families)
            scope_match = 1 if (
                (scope_prefixes and any(scope.startswith((p + ":", p + ".")) for p in scope_prefixes))
                or (wants_kde_ui and scope.startswith("kde:"))
                or (wants_office_convert and scope.startswith("office:"))
                or (wants_desktop_ui and scope.startswith(("desktop:", "app:")))
            ) else 0
            has_shorter = 1 if "Daha kısa yol:" in body else 0
            l_stems = {
                turkish_light_stem(t)
                for t in tokenize_turkish(f"{scope} {title} {body}")
                if len(t) >= 3
                and t not in _TR_STOPWORDS
                and t not in GENERIC_WORKFLOW_STEMS
                and turkish_light_stem(t) not in GENERIC_WORKFLOW_STEMS
            }
            topic_overlap = len(q_topic_stems & l_stems)
            conf = float(les.get("confidence") or 0.5)
            # Prefer user_correction, then scope-aligned working_methods with shorter_way, then topic overlap & confidence.
            kind_weight = 2 if kind == "working_method" else (1 if kind == "alternative_strategy" else 0)
            return (is_uc, int(scope.startswith(SCOPE_PREFIX)), scope_match, has_shorter, kind_weight + topic_overlap, conf)

        lessons = sorted(candidates_by_id.values(), key=_lesson_rank, reverse=True)
        if not settings["cross_provider_sync"]:
            lessons = [
                les for les in lessons
                if les.get("provider_origin") in (provider, "shared") or les.get("kind") == "user_correction"
            ]

        # Do not reintroduce a superseded instruction through the parallel
        # learning advisory after excluding it from the preference contract.
        lessons = [
            row for row in lessons
            if not _check_current_turn_override(str(row.get("lesson_tr") or ""), clean_query)
        ][:eff_lesson_cap]
        matched_skills = [
            sk for sk in self.skills.match_skills_for_query(clean_query, limit=eff_skill_cap)
            if not _check_current_turn_override(str(sk.get("description_tr") or ""), clean_query)
        ][:eff_skill_cap]
        budget = self.PRESSURE_CHAR_BUDGET if context_pressure_high else self.NORMAL_CHAR_BUDGET

        if app_id and settings["desktop_profiling"]:
            prior = self.desktop_profiler.format_advisory_hint(app_id)
            if prior:
                lessons = list(lessons) + [{
                    "id": f"prior:{app_id}",
                    "kind": "working_method",
                    "scope_key": f"app:{app_id}",
                    "title_tr": f"{app_id} hızlı yöntem profili",
                    "lesson_tr": prior,
                    "alternative_tr": "",
                    "confidence": 0.90,
                    "needs_revalidation": False,
                }]

        block, kept_lids, kept_slugs = self.store.guard.wrap_advisory_context_with_meta(
            lessons, matched_skills, max_chars=budget,
        )

        # Unified Active Preferences & Task Contract Layer (merges memory.sqlite3 + learning.sqlite3)
        contract_criteria: list[dict[str, Any]] = []
        contract_block = ""
        try:
            from ..agent.preference_contract import resolve_active_preferences
            mem_notes = list(self.memory_notes_getter() or []) if callable(self.memory_notes_getter) else []
            contract = resolve_active_preferences(
                conversation_id=conversation_id,
                user_query=clean_query,
                memory_notes=mem_notes,
                learning_lessons=lessons,
                skills=matched_skills,
            )
            if self.contract_store is not None and conversation_id:
                kinds = {c.kind for c in contract.criteria}
                contract.criteria.extend(c for c in self.contract_store.continuing_criteria(conversation_id, clean_query)
                                         if c.kind not in kinds)
                if contract.criteria:
                    self.contract_store.save_contract(contract)
                else:
                    self.contract_store.clear_conversation(conversation_id)
            contract_criteria = [
                {"criterion_id": c.criterion_id, "kind": c.kind, "description_tr": c.description_tr}
                for c in contract.criteria
            ]
            if contract.personal_preferences or contract.criteria:
                contract_block = contract.to_prompt_block(max_chars=max(600, budget))
                # Both blocks used to carry the same methods; the advisory has them with their context.
                shown = {f"les:{lid}" for lid in kept_lids}
                methods = [m for m in contract.working_methods if m.id not in shown]
                if block and len(methods) < len(contract.working_methods):
                    contract.working_methods = methods
                    shorter = contract.to_prompt_block(max_chars=max(600, budget))
                    if len(shorter) + len(block) + 2 <= budget + 600:
                        contract_block = shorter
        except Exception:
            contract_block = ""

        combined_block = "\n\n".join(part for part in (contract_block, block) if part).strip()
        if len(combined_block) > budget + 600:
            combined_block = (contract_block or block)[: budget + 600]

        res_lids = list(kept_lids)
        res_slugs = list(kept_slugs)
        injected_chars = len(combined_block)
        if conversation_id:
            if len(self._last_advisory_by_conv) >= 64:
                self._last_advisory_by_conv.clear()
                self._last_advisory_chars_by_conv.clear()
            self._last_advisory_by_conv[conversation_id] = (clean_query[:160], tuple(res_lids), tuple(res_slugs))
            self._last_advisory_chars_by_conv[conversation_id] = injected_chars
        return {
            "provider": provider,
            "injected": bool(combined_block),
            "turn_context_block": combined_block,
            "lesson_ids": res_lids,
            "skill_slugs": res_slugs,
            "contract_criteria": contract_criteria,
            "chars": injected_chars,
            "injected_context_chars": injected_chars,
        }

    def on_turn_completed(self, episode: EpisodeInput) -> dict[str, Any]:
        """Unified post-turn hook called identically after Codex or Gemini ACP turns."""
        res = self.distiller.ingest_turn(episode)
        if not res.get("ok"):
            return res
        # Update outcome of any applied skills as well
        if episode.applied_skill_slugs and episode.outcome_class in ("first_attempt_success", "recovered_success", "failed", "partial"):
            if episode.outcome_class == "partial":
                for slug in episode.applied_skill_slugs[:5]:
                    if not self._skill_was_used(slug, episode.tool_chain):
                        continue
                    try:
                        caps = self._skill_caps(slug)
                        skill_failed = any(
                            isinstance(t, dict)
                            and not t.get("ok", True)
                            and str(t.get("cap") or t.get("capability") or "") in caps
                            for t in (episode.tool_chain or [])
                        )
                        if episode.user_corrected or skill_failed:
                            self.skills.record_skill_outcome(
                                slug,
                                succeeded=False,
                                reason="Kısmi turda beceri adımı başarısız oldu veya düzeltildi.",
                            )
                        else:
                            # Balanced mild negative/stagnant signal without triggering aggressive consecutive_failures deprecation
                            clean_slug = str(slug or "").strip().lower()
                            with self.store._lock, self.store._conn:
                                self.store._conn.execute(
                                    "UPDATE learned_skills SET confidence = MAX(0.05, ROUND(confidence - 0.04, 4)), "
                                    "updated_at = ? WHERE slug = ? AND status = 'active'",
                                    (float(self.store._conn.execute("SELECT strftime('%s','now')").fetchone()[0]), clean_slug),
                                )
                    except Exception:
                        pass
            else:
                succeeded = episode.verified and episode.outcome_class != "failed" and not episode.user_corrected
                for slug in episode.applied_skill_slugs[:5]:
                    if not self._skill_was_used(slug, episode.tool_chain):
                        continue  # it was only offered to the model; that proves nothing about the skill
                    try:
                        self.skills.record_skill_outcome(slug, succeeded=succeeded)
                    except Exception:
                        pass
        # Genuine Experience -> Lesson -> Skill automatic activation & safe bundled skill evolution
        # (No mandatory manual approval; skills are strictly advisory and never expand permissions)
        if (
            res.get("ok")
            and episode.verified
            and not episode.had_untrusted_input
            and not episode.user_corrected
            and episode.outcome_class in ("first_attempt_success", "recovered_success")
        ):
            try:
                self._maybe_evolve_bundled_skill(episode)  # first: a step added here needs no second skill
                self._maybe_learn_repeated_path(episode)
                self._maybe_promote_candidate_skill(episode, res.get("lessons_created") or [])
                self.curator.curate_all()
            except Exception:
                pass
        if res.get("ok"):
            try:
                self.observation.record_sample(
                    event_kind="turn_completed",
                    duration_ms=episode.duration_ms,
                    note=f"{episode.provider}:{episode.outcome_class}",
                )
            except Exception:
                pass
        return res

    def correct_previous_episode(self, *, conversation_id: str, max_age_s: float = 1800.0) -> dict[str, Any]:
        """A follow-up reported the previous result as wrong: un-verify that episode and penalize
        the skills & lessons it applied, so a wrong 'success' never keeps teaching."""
        prev = self.store.latest_episode(max_age_s=max_age_s)
        if (not conversation_id or prev is None or prev["user_corrected"]
                or self._previous_turn != (conversation_id, prev["id"])):
            return {"ok": False, "reason": "no_recent_episode"}
        res = self.store.mark_episode_corrected(prev["id"])
        if res.get("ok"):
            res["episode_id"] = prev["id"]
            if res.get("was_success"):
                for slug in res.get("applied_skill_slugs", [])[:5]:
                    try:
                        self.skills.record_skill_outcome(slug, succeeded=False)
                    except Exception:
                        pass
        return res

    def record_runtime_turn(
        self, *, status, provider, model_id, mode, scope, query, records, registry,
        lesson_ids, skill_slugs, duration_ms, conversation_id="",
        usage_metrics: dict[str, Any] | None = None,
        injected_context_chars: int | None = None,
    ) -> dict[str, Any]:
        """Derive one learning result from the terminal turn and host tool evidence."""
        from ..agent.operational_memory import classify_failure
        from ..agent.turn_outcome import assess_turn_outcome, failed_observation
        from .places import clean_address, route_of
        from .procedures import user_stepped_in

        if not self.store.get_settings()["enabled"]:
            self._previous_turn = None
            return {"ok": False, "reason": "disabled"}
        # Attachment-scoped turns stay private; clipboard tool calls NEVER store clipboard text in
        # learning_episodes (only sanitized capability names & telemetry), so forum/editor turns that
        # used clipboard.read (e.g. THT draft verification) are still properly recorded!
        if scope == "attachment":
            self._previous_turn = None
            return {"ok": False, "reason": "private_turn"}

        clean_query = strip_internal_prompt_context(query).strip()
        corrected, correction = detect_user_correction_turn(query)
        dissatisfied = detect_followup_dissatisfaction(query)
        explicit_prev_corr = bool(corrected and _EXPLICIT_PREV_CORRECTION_RE.search(clean_query))
        corrected_prev_id = ""
        if dissatisfied or explicit_prev_corr:
            corr_res = self.correct_previous_episode(conversation_id=conversation_id)
            if corr_res.get("ok"):
                corrected_prev_id = str(corr_res.get("episode_id") or "")
        self._previous_turn = None

        status_norm = str(status or "").strip().lower()
        is_approval_wait = status_norm in ("awaiting_approval", "awaiting_authorization", "approval_pending")
        if not (records or corrected or skill_slugs or is_approval_wait or corrected_prev_id):
            return {"ok": False, "reason": "no_learning_evidence"}

        def read_only(capability):
            spec = registry.get(capability)
            return spec is None or spec.read_only

        outcome = assess_turn_outcome(records, is_read_only=read_only)
        verified = [
            r for r in records
            if r.ok and r.verified is True and not r.denied and registry.get(r.capability) is not None
        ]
        latest_checks = {
            (r.capability, r.arguments_digest or r.targets): r for r in records
            if read_only(r.capability) and r not in outcome.superseded and not r.denied
        }
        failed_check = any(failed_observation(r) for r in latest_checks.values())
        any_mutation = any(not read_only(r.capability) and not r.denied for r in records)
        # Transient physical inputs (desktop.click/press_key/scroll) return verified=False and are
        # confirmed by a subsequent observation (outcome.status == "completed", outcome.completed_changes > 0).
        mutation_verified = (
            any(not read_only(r.capability) for r in verified)
            or (outcome.status == "completed" and not outcome.unresolved and outcome.completed_changes > 0)
        )
        had_recovery = bool(outcome.superseded) or bool(outcome.denied)
        if status_norm in ("interrupted", "cancelled"):
            outcome_class = "cancelled"
        elif is_approval_wait:
            outcome_class = "approval_pending"
        elif status_norm == "failed" or outcome.only_denied:
            outcome_class = "failed"
        elif (
            status_norm != "completed"
            or outcome.unresolved
            or failed_check
            or not verified
            or (any_mutation and not mutation_verified)
        ):
            outcome_class = "partial"
        else:
            outcome_class = "recovered_success" if had_recovery else "first_attempt_success"

        failures = []
        failed_records = outcome.superseded if outcome_class == "recovered_success" else records
        for r in failed_records:
            if r.ok or r.denied:
                continue
            reason = str(r.data.get("error") or r.summary_tr)
            if r.data.get("user_takeover") or r.data.get("cancelled") or user_stepped_in(reason):
                continue
            diagnosis = classify_failure(capability=r.capability, error=reason)
            verdict = self.store.guard.inspect_text(reason, max_len=160)
            failures.append({
                "cap": r.capability,
                "category": diagnosis.category.value,
                "reason": verdict.sanitized_text if verdict.allowed else "",
                "alternative": _paired_alternative(records, r, verified, is_read_only=read_only),
            })
        for r in records:
            prefix = r.capability.split(".", 1)[0]
            if r.elapsed_ms <= 0 or r.denied or prefix not in (
                "desktop", "interaction", "browser", "files", "system", "office",
            ):
                continue
            if r.ok and r.verified is not True:
                continue  # sent, but this step alone proves neither success nor failure ("0/39" for working clicks)
            visual = r.capability in ("desktop.capture_screen", "desktop.inspect_region", "browser.screenshot")
            tier = ("vision_gui" if visual else "playwright_dom" if prefix == "browser"
                    else "run_batch" if r.capability == "desktop.run_batch"
                    else "atspi_native" if prefix in ("desktop", "interaction") else "cli_native")
            self.desktop_profiler.record_observation(
                app_id=str(r.data.get("app_id") or r.data.get("app") or r.data.get("window_app") or prefix),
                action_kind=r.capability.split(".", 1)[-1], method_tier=tier,
                succeeded=r.ok and r.verified is True, latency_ms=float(r.elapsed_ms),
                screenshots_used=int(visual),
            )
        um = usage_metrics if isinstance(usage_metrics, dict) else {}
        ocr_calls = sum(
            1 for r in records
            if r.ok and (
                r.capability == "desktop.inspect_region"
                or bool((r.data or {}).get("ocr_text") or (r.data or {}).get("ocr_used"))
            )
        )
        failed_calls = sum(1 for r in records if not r.ok and not r.denied)
        denied_calls = sum(1 for r in records if r.denied)
        result = self.on_turn_completed(EpisodeInput(
            provider=provider, model_id=model_id, mode=mode, goal_signature=query,
            domain_tags=list(dict.fromkeys(r.capability.split(".", 1)[0] for r in records)),
            tool_chain=[
                {
                    "cap": r.capability, "ok": r.ok, "verified": r in verified, "read_only": read_only(r.capability),
                    **({"hover_changed": r.data.get("hover_changed") is True}
                       if r in verified and r.capability == "desktop.hover" else {}),
                    **({"url": page} if r.ok and r.capability in ("desktop.open_url", "browser.navigate")
                       and (page := clean_address(r.data.get("url"))) else {}),
                    **({"typed": True} if r.ok and r.capability == "desktop.run_batch"
                       and re.search(r"\b(?:type_text|set_value|paste_image)\(ok\)", str(r.summary_tr)) else {}),
                    **({"route": route} if r.ok and (route := route_of(r.capability, r.data)) else {}),
                    **({"app_name": str(r.data.get("app_name") or "")[:60]}
                       if r.ok and r.capability == "desktop.launch_app" else {}),
                    **({"key": str(r.data.get("key") or "")[:40]}
                       if r.ok and r.capability == "desktop.press_key" else {}),
                    **({"quality_checks": {
                        key: (r.data.get("quality_checks") or {}).get(key) is True
                        for key in PREVIEW_QUALITY_LABELS if key in (r.data.get("quality_checks") or {})
                    }} if r in verified and r.capability == "browser.verify_preview_images"
                        and isinstance(r.data.get("quality_checks"), dict) else {}),
                }
                for r in records if not r.denied
            ],
            superseded_failures=failures, applied_lesson_ids=list(lesson_ids),
            applied_skill_slugs=list(skill_slugs), outcome_class=outcome_class,
            verified=outcome_class in ("first_attempt_success", "recovered_success"),
            user_corrected=corrected, user_correction_text=correction,
            had_untrusted_input=any(r.capability.startswith(("web.", "browser.", "research.")) for r in records),
            duration_ms=duration_ms,
            screenshots_count=sum(r.capability in (
                "desktop.capture_screen", "desktop.inspect_region", "browser.screenshot",
            ) and r.ok for r in records),
            input_tokens=int(um.get("input_tokens") or um.get("inputTokens") or 0),
            cached_input_tokens=int(um.get("cached_input_tokens") or um.get("cachedReadTokens") or 0),
            uncached_input_tokens=int(um.get("uncached_input_tokens") or 0),
            output_tokens=int(um.get("output_tokens") or um.get("outputTokens") or 0),
            model_calls_count=int(um.get("model_calls_count") or 1),
            ocr_calls_count=ocr_calls,
            failed_calls_count=failed_calls,
            denied_calls_count=denied_calls,
            user_interventions_count=int(um.get("user_interventions_count") or 0),
            provider_switched=bool(um.get("provider_switched")),
            fallback_from=str(um.get("fallback_from") or ""),
            continuation_rounds=int(um.get("continuation_rounds") or 0),
        ))
        eff_injected_chars = (
            max(0, int(injected_context_chars))
            if injected_context_chars is not None
            else max(
                0,
                int(um.get("injected_context_chars") or self._last_advisory_chars_by_conv.get(conversation_id, 0) or 0),
            )
        )
        if result.get("episode_id"):
            self.store.update_episode_metadata(
                str(result["episode_id"]),
                injected_context_chars=eff_injected_chars,
                corrected_episode_id=corrected_prev_id,
            )
        result["injected_context_chars"] = eff_injected_chars
        result["corrected_previous_episode_id"] = corrected_prev_id
        result["previous_episode_corrected"] = bool(corrected_prev_id)
        if conversation_id and result.get("episode_id"):
            self._previous_turn = (conversation_id, result["episode_id"])
        return result

    def record_local_skill_execution(
        self,
        *,
        slug: str,
        conversation_id: str = "",
        user_query: str,
        capability: str,
        succeeded: bool,
        duration_ms: int,
        mode: str = "advice",
        domain_tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Record a zero-LLM local skill run so speed, success rate, and quota savings are measured honestly."""
        if not self.store.get_settings().get("enabled"):
            return {"ok": False, "reason": "disabled"}
        clean_slug = str(slug or "").strip().lower()
        clean_q = strip_internal_prompt_context(user_query)[:220]
        outcome = "first_attempt_success" if succeeded else "failed"
        tool_chain = [{"cap": capability, "ok": bool(succeeded), "elapsed_ms": int(max(1, duration_ms))}] if capability else []
        ep_res = self.store.record_episode(
            provider="local_skill",
            model_id="zero_llm",
            mode=mode,
            goal_signature=clean_q or f"Hazır beceri: {clean_slug}",
            domain_tags=list(domain_tags or ["local_skill"]),
            tool_chain=tool_chain,
            superseded_failures=[],
            applied_lesson_ids=[],
            applied_skill_slugs=[clean_slug] if clean_slug else [],
            outcome_class=outcome,
            verified=bool(succeeded),
            duration_ms=int(max(1, duration_ms)),
            tool_calls_count=1 if capability else 0,
            screenshots_count=0,
        )
        if clean_slug:
            try:
                self.skills.record_skill_outcome(clean_slug, succeeded=bool(succeeded))
            except Exception:
                pass
        if ep_res.get("ok"):
            try:
                self.observation.record_sample(
                    event_kind="local_skill_run",
                    duration_ms=int(max(1, duration_ms)),
                    quota_used_pct=0.0,
                    note=f"local_skill:{clean_slug}:{outcome}",
                )
            except Exception:
                pass
        self._previous_turn = (conversation_id, ep_res["id"]) if conversation_id and ep_res.get("id") else None
        return ep_res

    def _skill_caps(self, slug: str) -> set[str]:
        raw = self.skills.bundled.get_raw(slug)
        if raw is not None:
            return set(raw.get("allowed_capabilities") or [])
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT allowed_capabilities_json FROM learned_skills WHERE slug=?", (str(slug),)).fetchone()
        return set(json.loads(row["allowed_capabilities_json"] or "[]")) if row is not None else set()

    def _skill_was_used(self, slug: str, chain: list[dict[str, Any]]) -> bool:
        caps = self._skill_caps(slug)
        used = {str(t.get("cap") or t.get("capability") or "") for t in chain or [] if isinstance(t, dict)}
        return not caps or not used or bool(caps & used)

    def _path_is_known(self, path: tuple[str, ...]) -> bool:
        steps = set(path)
        if any(steps <= set(sk.get("allowed_capabilities") or []) for sk in self.skills.bundled._raw_skills):
            return True
        with self.store._lock:
            rows = self.store._conn.execute("SELECT allowed_capabilities_json FROM learned_skills").fetchall()
        return any(steps <= set(json.loads(r["allowed_capabilities_json"] or "[]")) for r in rows)

    def _maybe_learn_repeated_path(self, episode: EpisodeInput) -> None:
        """Turn a working path proven in at least three separate turns into one reusable advisory skill."""
        current = specific_steps(episode.tool_chain)
        if len(current) < 2:
            return
        episodes = trusted_episodes(self.store)
        path, support = repeated_path(current, [specific_steps(e["chain"]) for e in episodes])
        if not path or self._path_is_known(path):
            return
        # Words shared by every proving request name the kind of task; the requests themselves are not stored.
        proofs = [set(tokenize_turkish(e["goal"])) for e in episodes
                  if repeated_path(path, [specific_steps(e["chain"])] * MIN_SUPPORT)[0] == path]
        shared = sorted(w for w in set.intersection(*proofs) if len(w) >= 4 and w.isalpha())[:4] if proofs else []
        names = [cap if (name := humanize_capability(cap)) == "ilgili işlem" else name for cap in path]
        title = " → ".join(dict.fromkeys(names))
        self.skills.create_candidate_skill(
            slug="yol_" + re.sub(r"[^a-z0-9]+", "_", "_".join(path))[:32].strip("_") + "_"
                 + hashlib.sha256(">".join(path).encode()).hexdigest()[:6],
            title_tr=capitalize_tr(title)[:120],
            description_tr=(f"{support} ayrı görevde doğrulanan çalışma sırası: {title}."
                            + (f" İlgili konu: {', '.join(shared)}." if shared else ""))[:320],
            steps_markdown="\n".join(f"{i}. `{cap}` ile {name}; sonucu doğrulamadan sonraki adıma geçme."
                                     for i, (cap, name) in enumerate(zip(path, names), start=1)),
            min_mode="root" if episode.mode == "root" else "advice",
            allowed_capabilities=list(path),
            preconditions=["İstek gerçekten bu adımların tümünü gerektirmeli; gerekmeyen adımı atla."],
            verification=["Her adımın çıktısı sonraki adımdan önce doğrulanmalı."],
            rollback_tr="Oluşturulan yeni dosyalar çöpe taşınabilir; değiştirilen dosyanın önceki içeriği geri yüklenir.",
            provider_origin=episode.provider or "shared", auto_activate=True, verified_success_count=support,
        )

    def _maybe_evolve_bundled_skill(self, episode: EpisodeInput) -> None:
        """Add a step to a bundled skill only when that same step was proven while the skill was really used.

        Counting any extra tool seen in the same turn had filled 11 skills with unrelated ones (files.mkdir in
        the animation skill), which then cost prompt space on every use.
        """
        current = list(dict.fromkeys(c for c in verified_caps(episode.tool_chain) if not is_generic(c)))
        if not current:
            return
        episodes: list[dict[str, Any]] | None = None
        for slug in (episode.applied_skill_slugs or [])[:2]:
            raw = self.skills.bundled.get_raw(slug)
            if raw is None:
                continue
            base = set(raw.get("allowed_capabilities") or [])
            families = {c.split(".", 1)[0] for c in base}
            with self.store._lock:
                row = self.store._conn.execute(
                    "SELECT allowed_capabilities_json FROM learned_skills WHERE slug=?", (slug,)).fetchone()
            known = base | set(json.loads(row["allowed_capabilities_json"] or "[]") if row is not None else [])
            novel = [c for c in current if c not in known and c.split(".", 1)[0] in families]
            if not novel:
                continue
            episodes = trusted_episodes(self.store) if episodes is None else episodes
            used = [set(verified_caps(e["chain"])) for e in episodes if slug in e["skills"]]
            support = {c: sum(c in caps and bool(caps & base) for caps in used) for c in novel}
            proven = [c for c in novel if support[c] >= EVOLVE_SUPPORT][:3]
            if not proven:
                continue
            count = min(support[c] for c in proven)
            steps = list(self.skills.bundled.adapt_skill(raw).get("steps") or [])
            steps.append("Deneyimle doğrulanan ek yöntem: "
                         f"{', '.join(f'`{c}`' for c in proven)} aracını doğrulanmış parametrelerle kullan.")
            self.skills.evolve_bundled_skill(
                slug,
                improved_steps_markdown="\n".join(f"{idx}. {st}" for idx, st in enumerate(steps, start=1)),
                reason_tr=f"{count} doğrulanmış gerçek kullanımda {', '.join(proven[:2])} yöntemi işe yaradı.",
                new_capabilities=sorted(known - base) + proven,
                verified_evidence_count=count,
            )

    def _maybe_promote_candidate_skill(self, episode: EpisodeInput, lesson_ids: list[str]) -> None:
        import re as _re
        ok_caps = [
            str(t.get("cap") or t.get("capability") or "").strip()
            for t in (episode.tool_chain or [])
            if isinstance(t, dict) and t.get("ok", True) and t.get("verified", True)
            and (t.get("cap") or t.get("capability"))
        ]
        unique_caps = list(dict.fromkeys(ok_caps))
        specific = tuple(c for c in unique_caps if not is_generic(c))
        if not unique_caps or (specific and self._path_is_known(specific)):
            return
        for lid in lesson_ids[:2]:
            with self.store._lock:
                row = self.store._conn.execute(
                    "SELECT * FROM learned_lessons WHERE id=? AND status='active'",
                    (str(lid),),
                ).fetchone()
            # Uses that failed are no proof; the working ones must also outweigh them.
            worked = int(row["use_count"]) - int(row["failure_count"] or 0) if row is not None else 0
            if worked < 3 or worked <= 2 * int(row["failure_count"] or 0):
                continue
            raw_slug = _re.sub(r"[^a-z0-9]+", "_", str(row["scope_key"] or "").lower()).strip("_")[:40]
            if len(raw_slug) < 3:
                continue
            with self.store._lock:
                exists = self.store._conn.execute(
                    "SELECT slug FROM learned_skills WHERE slug=?",
                    (raw_slug,),
                ).fetchone()
            if exists is not None:
                continue
            steps_md = "\n".join(f"{idx}. `{cap}` aracını doğrulanmış parametrelerle çağır." for idx, cap in enumerate(unique_caps[:5], start=1))
            presented = present_lesson(dict(row, confidence=0.85, decay_weight=1.0))
            self.skills.create_candidate_skill(
                slug=raw_slug,
                title_tr=str(presented.get("display_title_tr") or row["title_tr"] or raw_slug)[:120],
                description_tr=str(presented.get("what_learned_tr") or row["lesson_tr"] or "")[:320],
                steps_markdown=steps_md,
                min_mode="root" if episode.mode == "root" else "advice",
                allowed_capabilities=unique_caps[:6],
                preconditions=["Gerekli yerel hedef veya çalışma alanı erişilebilir olmalı."],
                verification=["İşlem çıktısı ve hedef durum doğrulaması başarıyla tamamlanmalı."],
                rollback_tr="Salt okunur adımlar değişiklik yapmaz; dosya değişikliği varsa önceki içeriği geri yükle.",
                provider_origin=episode.provider or "shared",
                auto_activate=True,
                verified_success_count=worked,
            )

    def read_only_tool_dispatch(self, tool_name: str, params: dict[str, Any]) -> dict[str, Any]:
        """Shared R0 read-only `learning.*` tools exposed as deferred tools to Codex & Gemini MCP."""
        if tool_name == "learning.search_lessons":
            q = str(params.get("query") or "")
            lim = max(1, min(10, int(params.get("limit") or 5)))
            rows = self.store.search_lessons(q, limit=lim)
            compact = [
                {
                    "id": r["id"],
                    "kind": r["kind"],
                    "scope_key": r["scope_key"],
                    "title_tr": r["title_tr"],
                    "lesson_tr": r["lesson_tr"],
                    "alternative_tr": r["alternative_tr"],
                    "confidence": r["confidence"],
                    "provider_origin": r["provider_origin"],
                    "needs_revalidation": r["needs_revalidation"],
                }
                for r in rows
            ]
            return {"ok": True, "verified": True, "read_only": True, "count": len(compact), "lessons": compact}
        if tool_name == "learning.list_skills":
            source = str(params.get("source") or "all").strip().lower()
            category = str(params.get("category") or "").strip().lower()
            query = str(params.get("query") or "").strip()
            lim = max(1, min(80, int(params.get("limit") or 24)))
            if query:
                rows = self.skills.match_skills_for_query(
                    query,
                    limit=min(lim, 6),
                    include_bundled=(source in ("all", "bundled")),
                )
                if source == "bundled":
                    rows = [r for r in rows if r.get("is_bundled")]
                elif source == "learned":
                    rows = [r for r in rows if not r.get("is_bundled")]
            else:
                rows = []
                if source in ("all", "learned"):
                    rows.extend(self.skills.list_skills(only_active=True, include_bundled=False))
                if source in ("all", "bundled"):
                    rows.extend(self.skills.list_bundled_skills(only_active=True, category=category))
            compact = [
                {
                    "slug": r["slug"],
                    "title_tr": r["title_tr"],
                    "description_tr": r["description_tr"],
                    "origin": r.get("origin", "learned"),
                    "category": r.get("category", "learned"),
                    "execution_mode": r.get("execution_mode", "ai_assisted"),
                    "verified_on_current_os": bool(r.get("verified_on_current_os", True)),
                    "min_mode": r["min_mode"],
                    "version": r["version"],
                    "confidence": r["confidence"],
                    "needs_revalidation": r["needs_revalidation"],
                }
                for r in rows[:lim]
            ]
            return {
                "ok": True,
                "verified": True,
                "read_only": True,
                "count": len(compact),
                "total_available": len(rows),
                "skills": compact,
            }
        if tool_name == "learning.get_skill":
            slug = str(params.get("slug") or "")
            res = self.skills.read_skill_content(slug, allow_candidate=False)
            res["verified"] = bool(res.get("ok"))
            return res
        return {"ok": False, "error": "Bilinmeyen veya yazma yetkili öğrenme aracı reddedildi."}
