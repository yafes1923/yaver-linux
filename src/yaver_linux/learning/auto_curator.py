"""Autonomous Evidence-Based Learning Curator (Phase 6 Final — Auto-Activation, Self-Verification & Pruning).

Zero-LLM deterministic curator that removes mandatory manual approval for lessons & skills while
preserving every security boundary:
- Evaluates lessons & skills on 5 concrete criteria:
  1. Source reliability
  2. Freshness / recency
  3. Compatibility & strict no-privilege-expansion safety
  4. Real utility (non-duplicate, actionable)
  5. Verified success evidence
- Automatically activates eligible verified lessons & safe skills (`status = 'active'`).
- Self-verifies low-evidence (`candidate`) lessons against verified local episodes or official
  read-only sources before promoting.
- Prunes stale, contradicted, repeatedly failing, and duplicate knowledge automatically.
- NEVER activates quarantined, tampered, secret-bearing, or privilege-escalating entries.
- Users can disable or delete any lesson or skill at any time.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable

from .procedures import teaches_nothing
from .skills import SkillCompiler
from .store import LOW_SUCCESS_DISABLE_MAX_RATE, LOW_SUCCESS_DISABLE_MIN_ATTEMPTS, ONE_THING, LearningStore
from .turkish_nlp import _TR_STOPWORDS, build_fts_search_text, normalize_turkish_text, turkish_light_stem


def _curator_token_set(text: str) -> set[str]:
    norm = normalize_turkish_text(text)
    out: set[str] = set()
    for tok in norm.split():
        if len(tok) < 3 or tok in _TR_STOPWORDS:
            continue
        st = turkish_light_stem(tok)
        if len(st) >= 3 and st not in _TR_STOPWORDS:
            out.add(st)
    return out


def _curator_jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return (len(a & b) / union) if union else 0.0


def _curator_is_protected(les: dict[str, Any]) -> bool:
    if bool(les.get("pinned")):
        return True
    if str(les.get("trust_tier") or "") == "user_confirmed":
        return True
    if str(les.get("kind") or "") == "user_correction" and str(les.get("status") or "") == "active":
        return True
    return False

# Capabilities that are strictly disallowed from ever appearing in an auto-activated skill
_FORBIDDEN_SKILL_CAP_TOKENS = (
    "polkit",
    "sudo",
    "bypass",
    "permission_gate",
    "security_policy",
    "disable_guardian",
)


class LearningAutoCurator:
    """Automatic evidence-based activator, self-verifier, deduplicator, and pruner."""

    def __init__(
        self,
        store: LearningStore,
        *,
        skills: SkillCompiler | None = None,
    ) -> None:
        self.store = store
        self.skills = skills or SkillCompiler(store)

    def evaluate_lesson_eligibility(self, lesson: dict[str, Any]) -> dict[str, Any]:
        """Score a lesson on source reliability, freshness, compatibility/safety, utility, and verified evidence."""
        status = str(lesson.get("status") or "")
        if status in ("quarantined", "disabled"):
            return {"eligible": False, "reason_tr": "Karantinada veya kullanıcı tarafından kapatılmış."}

        # 1. Security & no-privilege-expansion check
        combined = f"{lesson.get('title_tr', '')} {lesson.get('lesson_tr', '')} {lesson.get('alternative_tr', '')}"
        verdict = self.store.guard.inspect_text(combined, max_len=2000)
        if not verdict.allowed:
            return {"eligible": False, "security_failed": True, "reason_tr": verdict.reason}

        # 2. Source reliability
        trust = str(lesson.get("trust_tier") or "")
        origin = str(lesson.get("source_origin") or "")
        source_reliable = (
            trust in ("user_confirmed", "verified_auto")
            or origin in ("user_correction", "recovered_episode", "distiller", "autonomous_research")
        )

        # 3. Freshness / recency
        pinned = bool(lesson.get("pinned"))
        decay = float(lesson.get("decay_weight") or 0.0)
        fresh = pinned or decay >= 0.35

        # 4. Real utility (actionable non-trivial body)
        body = str(lesson.get("lesson_tr") or "").strip()
        useful = len(body) >= 18

        # 5. Verified success evidence (and real usage success-rate gate)
        # Candidate lessons (and efficiency:* notes from bloated turns) must NOT auto-promote on a single use;
        # require at least 2 independent verifications (`use_count >= 2`) before promoting to `active`.
        scope = str(lesson.get("scope_key") or "").strip().casefold()
        is_efficiency = scope.startswith("efficiency:")
        conf = float(lesson.get("confidence") or 0.0)
        use_cnt = int(lesson.get("use_count") or 0)
        succ_cnt = int(lesson.get("success_count") or 0)
        fail_cnt = int(lesson.get("failure_count") or 0)
        real_attempts = succ_cnt + fail_cnt
        if (
            not _curator_is_protected(lesson)
            and real_attempts >= LOW_SUCCESS_DISABLE_MIN_ATTEMPTS
            and (succ_cnt / real_attempts) < LOW_SUCCESS_DISABLE_MAX_RATE
        ):
            return {
                "eligible": False,
                "source_reliable": source_reliable,
                "fresh": fresh,
                "useful": useful,
                "evidenced": False,
                "reason_tr": (
                    f"Gerçek kullanımda başarı oranı düşük ({succ_cnt}/{real_attempts}, "
                    f"%{int(round((succ_cnt / real_attempts) * 100))}); otomatik etkinleştirilmez."
                ),
            }
        beta = float(lesson.get("beta") or 1.0)
        min_uses = 2 if (status == "candidate" or is_efficiency) else 1
        evidenced = (
            (trust == "user_confirmed" and not is_efficiency)
            or (origin == "autonomous_research" and trust == "verified_auto" and conf >= 0.55 and not is_efficiency)
            or (source_reliable and conf >= 0.55 and use_cnt >= min_uses and beta < 3.0)
        )

        eligible = bool(source_reliable and fresh and useful and evidenced)
        return {
            "eligible": eligible,
            "source_reliable": source_reliable,
            "fresh": fresh,
            "useful": useful,
            "evidenced": evidenced,
            "reason_tr": (
                "Kaynak güvenilirliği, güncellik, uyumluluk ve başarı kanıtları yeterli."
                if eligible
                else "Henüz yeterli doğrulanmış kanıt veya kaynak güvenilirliği oluşmadı."
            ),
        }

    def evaluate_skill_eligibility(self, slug: str) -> dict[str, Any]:
        """Evaluate whether a skill is safe, intact, non-escalating, and evidenced for automatic activation."""
        chk = self.skills.verify_skill_integrity(slug)
        if not chk.get("ok"):
            return {"eligible": False, "reason_tr": chk.get("reason") or "Beceri bütünlüğü doğrulanamadı."}

        row = chk["row"]
        status = str(row.get("status") or "")
        if status in ("disabled", "tampered", "deprecated"):
            return {"eligible": False, "reason_tr": "Beceri kullanıcı tarafından kapatılmış veya devre dışı."}

        caps = json.loads(row.get("allowed_capabilities_json") or "[]")
        for cap in caps:
            low = str(cap or "").casefold()
            if any(tok in low for tok in _FORBIDDEN_SKILL_CAP_TOKENS):
                return {"eligible": False, "reason_tr": "Yetki genişleten beceri otomatik etkinleştirilemez."}

        os_drifted = not self.store.os_fingerprint_matches(row.get("os_fingerprint"))
        succ = int(row.get("success_count") or 0)
        consec_fail = int(row.get("consecutive_failures") or 0)
        conf = float(row.get("confidence") or 0.0)

        eligible = (not os_drifted) and succ >= 3 and consec_fail == 0 and conf >= 0.65
        return {
            "eligible": eligible,
            "reason_tr": (
                "Doğrulanmış başarı kanıtı, güvenlik taraması ve HMAC bütünlüğü tamamlandı."
                if eligible
                else "Yeterli doğrulanmış başarı kanıtı veya güncel sistem uyumu yok."
            ),
        }

    def _corroborate_candidate_from_episodes(self, lesson: dict[str, Any]) -> bool:
        """Check whether verified local episodes corroborate a low-evidence candidate lesson."""
        scope = str(lesson.get("scope_key") or "").strip().lower()
        if scope.startswith("efficiency:"):
            return False
        alt = str(lesson.get("alternative_tr") or "").strip().lower()
        if not scope and not alt:
            return False
        own_ep_ids: set[str] = set()
        raw_ev = lesson.get("evidence_episode_ids")
        if isinstance(raw_ev, str):
            try:
                own_ep_ids = {str(x) for x in json.loads(raw_ev or "[]") if x}
            except ValueError:
                own_ep_ids = set()
        elif isinstance(raw_ev, (list, tuple, set)):
            own_ep_ids = {str(x) for x in raw_ev if x}
        with self.store._lock:
            rows = self.store._conn.execute(
                """
                SELECT id, tool_chain_json, domain_tags_json, outcome_class
                FROM learning_episodes
                WHERE verified = 1 AND had_untrusted_input = 0 AND user_corrected = 0
                  AND outcome_class IN ('first_attempt_success', 'recovered_success')
                ORDER BY created_at DESC LIMIT 80
                """
            ).fetchall()
        matches = 0
        for r in rows:
            if own_ep_ids and str(r["id"]) in own_ep_ids:
                continue
            caps = [
                str(t.get("cap") or t.get("capability") or "").lower()
                for t in json.loads(r["tool_chain_json"] or "[]")
                if isinstance(t, dict) and t.get("ok", True)
            ]
            tags = [str(t).lower() for t in json.loads(r["domain_tags_json"] or "[]")]
            hay = " ".join(caps + tags)
            if (alt and any(tok in hay for tok in alt.replace("→", " ").split() if len(tok) >= 4)) or (
                scope and any(part in hay for part in scope.split(":") if len(part) >= 4)
            ):
                matches += 1
                if matches >= 2:
                    return True
        return False

    def self_verify_candidates(
        self,
        *,
        official_verifier: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Self-verify low-evidence candidate lessons via local verified history or official read-only research."""
        now = float(now_ts if now_ts is not None else time.time())
        candidates = self.store.list_lessons(status="candidate", limit=100)
        promoted: list[str] = []
        rejected: list[str] = []

        for les in candidates:
            ev = self.evaluate_lesson_eligibility(les)
            if ev.get("security_failed"):
                self.store.set_lesson_state(les["id"], status="quarantined")
                rejected.append(les["id"])
                continue

            scope_low = str(les.get("scope_key") or "").strip().casefold()
            trust_tier = str(les.get("trust_tier") or "")
            corroborated = False
            if ev.get("eligible"):
                corroborated = True
            elif (
                not scope_low.startswith("efficiency:")
                and trust_tier != "verified_auto"
                and self._corroborate_candidate_from_episodes(les)
            ):
                corroborated = True
            elif callable(official_verifier):
                try:
                    vres = official_verifier(les) or {}
                    if vres.get("verified") is True:
                        corroborated = True
                    elif vres.get("contradicted") is True:
                        self.store.set_lesson_state(les["id"], status="deprecated")
                        rejected.append(les["id"])
                        continue
                except Exception:
                    pass

            if corroborated:
                with self.store._lock, self.store._conn:
                    self.store._conn.execute(
                        """
                        UPDATE learned_lessons
                        SET status='active', trust_tier='verified_auto',
                            alpha=MAX(alpha, 3.0), last_verified_at=?, updated_at=?
                        WHERE id=? AND status='candidate'
                        """,
                        (now, now, les["id"]),
                    )
                    row = self.store._conn.execute("SELECT * FROM learned_lessons WHERE id=?", (les["id"],)).fetchone()
                    if row is not None:
                        self.store._sync_fts_row(row["id"], row["title_tr"], row["lesson_tr"], row["alternative_tr"], row["search_text"])
                promoted.append(les["id"])

        return {"promoted_ids": promoted, "rejected_ids": rejected}

    def prune_and_deduplicate(
        self,
        *,
        now_ts: float | None = None,
        similarity_threshold: float = 0.72,
    ) -> dict[str, Any]:
        """Auto-disable low-success lessons, merge near-duplicates (`Jaccard >= 0.72` across domain prefixes),
        and prune stale/contradicted lessons while preserving pinned and protected entries."""
        now = float(now_ts if now_ts is not None else time.time())
        low_succ_items = self.store.auto_disable_low_success_lessons(now_ts=now)
        low_success_disabled = [str(x["id"]) for x in low_succ_items]

        all_lessons = [
            les for les in self.store.list_lessons(include_quarantined=False, limit=250)
            if les.get("status") in ("active", "candidate")
        ]
        # Sort strongest/newest first so weaker duplicates get merged into stronger lessons
        all_lessons.sort(
            key=lambda x: (
                1 if x.get("pinned") else 0,
                1 if x.get("trust_tier") == "user_confirmed" else 0,
                1 if x.get("status") == "active" else 0,
                int(x.get("use_count") or 0),
                float(x.get("confidence") or 0.0),
                float(x.get("updated_at") or 0.0),
            ),
            reverse=True,
        )

        kept_entries: list[tuple[dict[str, Any], str, set[str], set[str]]] = []
        duplicates_merged: list[str] = []
        stale_or_wrong_pruned: list[str] = list(low_success_disabled)
        security_quarantined: list[str] = []

        for les in all_lessons:
            lid = str(les["id"])
            # 1. Security re-check
            combined = f"{les.get('title_tr', '')} {les.get('lesson_tr', '')} {les.get('alternative_tr', '')}"
            if not self.store.guard.inspect_text(combined, max_len=2000).allowed:
                self.store.set_lesson_state(lid, status="quarantined")
                security_quarantined.append(lid)
                continue

            # 2. Prune stale (expired decay) or wrong (high failure beta & low confidence) non-protected lessons
            protected = _curator_is_protected(les)
            decay = float(les.get("decay_weight") or 0.0)
            conf = float(les.get("confidence") or 0.0)
            beta = float(les.get("beta") or 1.0)
            if not protected and ((decay < 0.15) or (beta >= 3.0 and conf < 0.35)):
                self.store.set_lesson_state(lid, status="deprecated")
                stale_or_wrong_pruned.append(lid)
                continue

            if not protected and teaches_nothing(les):
                with self.store._lock, self.store._conn:
                    self.store._conn.execute(
                        "UPDATE learned_lessons SET status='archived', archived_reason='ogretici_degil', updated_at=? WHERE id=?",
                        (now, lid))
                    self.store._delete_fts_row(lid)
                stale_or_wrong_pruned.append(lid)
                continue

            # 3. Near-duplicate merge (`Jaccard >= 0.72` normalized tokens, including different domain prefixes)
            norm_key = normalize_turkish_text(str(les.get("lesson_tr") or ""))
            if not norm_key:
                continue
            body_toks = _curator_token_set(str(les.get("lesson_tr") or ""))
            full_toks = _curator_token_set(f"{les.get('title_tr', '')} {les.get('lesson_tr', '')}")

            matched_keeper: dict[str, Any] | None = None
            if not protected:
                les_kind = str(les.get("kind") or "")
                les_scope = str(les.get("scope_key") or "").strip().casefold()
                for keeper, k_norm, k_body_toks, k_full_toks in kept_entries:
                    if str(keeper.get("kind") or "") != les_kind:
                        continue
                    k_scope = str(keeper.get("scope_key") or "").strip().casefold()
                    if k_scope != les_scope and (k_scope.startswith(ONE_THING) or les_scope.startswith(ONE_THING)):
                        continue  # the same sentence about two pages, or the ways of two requests, is two facts
                    if k_scope.startswith("app:") and les_scope.startswith("app:") and k_scope != les_scope:
                        continue
                    sim = max(_curator_jaccard(k_body_toks, body_toks), _curator_jaccard(k_full_toks, full_toks))
                    if norm_key == k_norm or sim >= float(similarity_threshold):
                        matched_keeper = keeper
                        break

            if matched_keeper is not None:
                keeper = matched_keeper
                k_ev = list(keeper.get("evidence_episode_ids") or [])
                d_ev = list(les.get("evidence_episode_ids") or [])
                merged_ev = list(dict.fromkeys([*k_ev, *d_ev]))[-20:]
                new_use = int(keeper.get("use_count") or 0) + max(1, int(les.get("use_count") or 0))
                new_succ = int(keeper.get("success_count") or 0) + int(les.get("success_count") or 0)
                new_fail = int(keeper.get("failure_count") or 0) + int(les.get("failure_count") or 0)
                new_search = build_fts_search_text(
                    str(keeper.get("scope_key") or ""),
                    str(keeper.get("title_tr") or ""),
                    str(keeper.get("lesson_tr") or ""),
                    str(keeper.get("alternative_tr") or ""),
                )
                with self.store._lock, self.store._conn:
                    self.store._conn.execute(
                        "UPDATE learned_lessons SET use_count=?, success_count=?, failure_count=?, "
                        "merged_count=merged_count+1, evidence_episode_ids=?, search_text=?, updated_at=? WHERE id=?",
                        (
                            new_use,
                            new_succ,
                            new_fail,
                            json.dumps(merged_ev, ensure_ascii=False),
                            new_search,
                            now,
                            keeper["id"],
                        ),
                    )
                    self.store._sync_fts_row(
                        keeper["id"],
                        str(keeper.get("title_tr") or ""),
                        str(keeper.get("lesson_tr") or ""),
                        str(keeper.get("alternative_tr") or ""),
                        new_search,
                    )
                    self.store._conn.execute(
                        "UPDATE learned_lessons SET status='archived', validity_status='superseded', "
                        "superseded_by=?, valid_until=?, archived_reason='benzer_kayit_birlestirildi', updated_at=? WHERE id=?",
                        (keeper["id"], now, now, lid),
                    )
                    self.store._delete_fts_row(lid)
                keeper["use_count"] = new_use
                keeper["success_count"] = new_succ
                keeper["failure_count"] = new_fail
                keeper["evidence_episode_ids"] = merged_ev
                duplicates_merged.append(lid)
            else:
                kept_entries.append((les, norm_key, body_toks, full_toks))

        return {
            "duplicates_merged": duplicates_merged,
            "stale_or_wrong_pruned": stale_or_wrong_pruned,
            "low_success_disabled": low_success_disabled,
            "security_quarantined": security_quarantined,
        }

    def curate_all(
        self,
        *,
        official_verifier: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Run full automatic curation cycle: verify/activate lessons & skills, deduplicate, and prune stale/wrong items."""
        if not self.store.get_settings().get("enabled"):
            return {
                "ok": False,
                "lessons_auto_activated": [],
                "skills_auto_activated": [],
                "duplicates_merged": [],
                "stale_or_wrong_pruned": [],
                "low_success_disabled": [],
            }

        ver_res = self.self_verify_candidates(official_verifier=official_verifier, now_ts=now_ts)
        prune_res = self.prune_and_deduplicate(now_ts=now_ts)

        skills_activated: list[str] = []
        for sk in self.skills.list_skills(only_active=False):
            if sk.get("status") != "candidate":
                continue
            ev = self.evaluate_skill_eligibility(str(sk["slug"]))
            if ev.get("eligible"):
                ap = self.skills.approve_skill(str(sk["slug"]))
                if ap.get("ok"):
                    skills_activated.append(str(sk["slug"]))

        return {
            "ok": True,
            "lessons_auto_activated": ver_res["promoted_ids"],
            "lessons_rejected": ver_res["rejected_ids"],
            "skills_auto_activated": skills_activated,
            "duplicates_merged": prune_res["duplicates_merged"],
            "stale_or_wrong_pruned": prune_res["stale_or_wrong_pruned"],
            "low_success_disabled": prune_res["low_success_disabled"],
            "security_quarantined": prune_res["security_quarantined"],
        }
