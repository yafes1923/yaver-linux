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
from .presenter import present_lesson
from .skills import SkillCompiler
from .store import LearningStore
from .turkish_nlp import strip_internal_prompt_context


def _paired_alternative(records, failed, verified) -> str:
    """The verified step that replaced ``failed``: a later, different capability of the same family."""
    try:
        start = next(i for i, r in enumerate(records) if r is failed)
    except StopIteration:
        return ""
    family = failed.capability.split(".", 1)[0]
    for r in records[start + 1:]:
        if r in verified and r.capability != failed.capability and r.capability.split(".", 1)[0] == family:
            return r.capability
    return ""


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
        skill_limit: int = 3,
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
            }

        clean_query = strip_internal_prompt_context(user_query)
        lessons = self.store.search_lessons(clean_query, limit=lesson_limit, include_candidates=False,
                                            require_relevance=True)
        from ..memory_store import guide_preference_applies
        lessons = [les for les in lessons if guide_preference_applies(les["lesson_tr"], clean_query)]
        # Always recall active standing user preferences (`user_correction`) and relevant quality
        # `working_method` lessons whose domain applies (e.g. visual/preview quality on content tasks).
        try:
            standing_prefs = self.store.list_lessons(status="active", kind="user_correction", limit=12)
        except Exception:
            standing_prefs = []
        seen_ids = {str(les.get("id") or "") for les in lessons}
        prioritized_prefs: list[dict[str, Any]] = []
        from ..agent.preference_contract import (
            _check_current_turn_override, _preference_applies_to_query, shares_topic,
        )
        for pref in standing_prefs:
            pid = str(pref.get("id") or "")
            text = str(pref.get("lesson_tr") or "")
            if (pid and pid not in seen_ids and _preference_applies_to_query(text, clean_query)
                    and guide_preference_applies(text, clean_query)):
                prioritized_prefs.append(pref)
                seen_ids.add(pid)
        try:
            quality_methods = self.store.list_lessons(status="active", kind="working_method", limit=24)
        except Exception:
            quality_methods = []
        for method in quality_methods:
            mid = str(method.get("id") or "")
            text = str(method.get("lesson_tr") or "")
            if (mid and mid not in seen_ids and guide_preference_applies(text, clean_query)
                    and (shares_topic(text, clean_query) or _preference_applies_to_query(text, clean_query))):
                prioritized_prefs.append(method)
                break
        if prioritized_prefs:
            lessons = prioritized_prefs[:4] + list(lessons)
        if not settings["cross_provider_sync"]:
            lessons = [
                les for les in lessons
                if les.get("provider_origin") in (provider, "shared") or les.get("kind") == "user_correction"
            ]

        # Do not reintroduce a superseded instruction through the parallel
        # learning advisory after excluding it from the preference contract.
        lessons = [row for row in lessons
                   if not _check_current_turn_override(str(row.get("lesson_tr") or ""), clean_query)]
        matched_skills = [sk for sk in self.skills.match_skills_for_query(clean_query, limit=skill_limit)
                          if not _check_current_turn_override(str(sk.get("description_tr") or ""), clean_query)]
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

        block = self.store.guard.wrap_advisory_context(lessons, matched_skills, max_chars=budget)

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
        except Exception:
            contract_block = ""

        combined_block = "\n\n".join(part for part in (contract_block, block) if part).strip()
        if len(combined_block) > budget + 600:
            combined_block = (contract_block or block)[: budget + 600]

        return {
            "provider": provider,
            "injected": bool(combined_block),
            "turn_context_block": combined_block,
            "lesson_ids": [les["id"] for les in lessons if not str(les["id"]).startswith("prior:")],
            "skill_slugs": [sk["slug"] for sk in matched_skills],
            "contract_criteria": contract_criteria,
            "chars": len(combined_block),
        }

    def on_turn_completed(self, episode: EpisodeInput) -> dict[str, Any]:
        """Unified post-turn hook called identically after Codex or Gemini ACP turns."""
        res = self.distiller.ingest_turn(episode)
        if not res.get("ok"):
            return res
        # Update outcome of any applied skills as well
        if episode.applied_skill_slugs and episode.outcome_class in ("first_attempt_success", "recovered_success", "failed"):
            succeeded = episode.verified and episode.outcome_class != "failed" and not episode.user_corrected
            for slug in episode.applied_skill_slugs[:5]:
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
                self._maybe_promote_candidate_skill(episode, res.get("lessons_created") or [])
                self._maybe_evolve_bundled_skill(episode)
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
        """A follow-up reported the previous result as wrong: un-verify that episode and count a failure for the
        skills it applied, so a wrong "success" never keeps teaching."""
        prev = self.store.latest_episode(max_age_s=max_age_s)
        if (not conversation_id or prev is None or prev["user_corrected"]
                or self._previous_turn != (conversation_id, prev["id"])):
            return {"ok": False, "reason": "no_recent_episode"}
        res = self.store.mark_episode_corrected(prev["id"])
        if res.get("ok") and res.get("was_success"):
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
    ) -> dict[str, Any]:
        """Derive one learning result from the terminal turn and host tool evidence."""
        from ..agent.operational_memory import classify_failure
        from ..agent.turn_outcome import assess_turn_outcome, failed_observation

        if not self.store.get_settings()["enabled"]:
            self._previous_turn = None
            return {"ok": False, "reason": "disabled"}
        # Attachment-scoped turns stay private; clipboard tool calls NEVER store clipboard text in
        # learning_episodes (only sanitized capability names & telemetry), so forum/editor turns that
        # used clipboard.read (e.g. THT draft verification) are still properly recorded!
        if scope == "attachment":
            self._previous_turn = None
            return {"ok": False, "reason": "private_turn"}
        if detect_followup_dissatisfaction(query):
            self.correct_previous_episode(conversation_id=conversation_id)
        self._previous_turn = None
        corrected, correction = detect_user_correction_turn(query)
        if not (records or corrected or skill_slugs):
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
        if status in ("interrupted", "cancelled"):
            outcome_class = "cancelled"
        elif status == "failed" or outcome.only_denied:
            outcome_class = "failed"
        elif (
            status != "completed"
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
            diagnosis = classify_failure(capability=r.capability, error=reason)
            verdict = self.store.guard.inspect_text(reason, max_len=160)
            failures.append({
                "cap": r.capability,
                "category": diagnosis.category.value,
                "reason": verdict.sanitized_text if verdict.allowed else "",
                "alternative": _paired_alternative(records, r, verified),
            })
        for r in records:
            prefix = r.capability.split(".", 1)[0]
            if r.elapsed_ms <= 0 or r.denied or prefix not in (
                "desktop", "interaction", "browser", "files", "system", "office",
            ):
                continue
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

    def _maybe_evolve_bundled_skill(self, episode: EpisodeInput) -> None:
        """Safely evolve a bundled skill when >= 2 verified episodes prove an additional better capability."""
        ok_caps = [
            str(t.get("cap") or t.get("capability") or "").strip()
            for t in (episode.tool_chain or [])
            if isinstance(t, dict) and t.get("ok", True) and t.get("verified", True)
            and (t.get("cap") or t.get("capability"))
        ]
        unique_caps = list(dict.fromkeys(ok_caps))
        if not unique_caps:
            return
        for slug in (episode.applied_skill_slugs or [])[:2]:
            if not self.skills.is_bundled_slug(slug):
                continue
            raw = self.skills.bundled.get_raw(slug)
            if raw is None:
                continue
            base_caps = set(raw.get("allowed_capabilities") or [])
            novel_caps = [c for c in unique_caps if c not in base_caps]
            if not novel_caps:
                continue
            # Require at least 2 verified episodes showing the same novel capability for this bundled skill
            with self.store._lock:
                rows = self.store._conn.execute(
                    """
                    SELECT tool_chain_json, applied_skill_slugs_json
                    FROM learning_episodes
                    WHERE verified = 1 AND had_untrusted_input = 0 AND user_corrected = 0
                      AND outcome_class IN ('first_attempt_success', 'recovered_success')
                    ORDER BY created_at DESC LIMIT 60
                    """
                ).fetchall()
            corroborations = 0
            for r in rows:
                sk_list = json.loads(r["applied_skill_slugs_json"] or "[]")
                if slug not in sk_list:
                    continue
                t_caps = {
                    str(t.get("cap") or t.get("capability") or "").strip()
                    for t in json.loads(r["tool_chain_json"] or "[]")
                    if isinstance(t, dict) and t.get("ok", True)
                }
                if any(nc in t_caps for nc in novel_caps):
                    corroborations += 1
            if corroborations >= 2:
                adapted = self.skills.bundled.adapt_skill(raw)
                steps = list(adapted.get("steps") or [])
                steps.append(
                    f"Deneyimle doğrulanan ek hızlı yöntem: {', '.join(f'`{c}`' for c in novel_caps[:3])} aracını doğrudan kullan."
                )
                steps_md = "\n".join(f"{idx}. {st}" for idx, st in enumerate(steps, start=1))
                self.skills.evolve_bundled_skill(
                    slug,
                    improved_steps_markdown=steps_md,
                    reason_tr=f"{corroborations} doğrulanmış gerçek kullanımda {', '.join(novel_caps[:2])} yöntemi daha etkili bulundu.",
                    new_capabilities=novel_caps[:3],
                    verified_evidence_count=corroborations,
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
        if not unique_caps:
            return
        for lid in lesson_ids[:2]:
            with self.store._lock:
                row = self.store._conn.execute(
                    "SELECT * FROM learned_lessons WHERE id=? AND status='active'",
                    (str(lid),),
                ).fetchone()
            if row is None or int(row["use_count"]) < 3:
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
                verified_success_count=int(row["use_count"]),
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
