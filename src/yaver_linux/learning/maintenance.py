"""Smart Learning V2 — Automatic Idle-Aware Learning Maintenance & Capacity Management.

Design invariants:
- 100% SQLite + local deterministic algorithms (ZERO LLM tokens/quota consumed).
- Soft maintenance targets (never hard-stop learning):
  * Active learned lessons: 200
  * Active learned skills: 100
  * Pending verification lessons: 50
  * Raw episodes: 500
  * Archived lessons: 1000
  * App method profiles: 200
- Keeps the 67 bundled Linux skills (`ready_skills.json` / `bundled_skill_state`) and
  personal memory (`memory.sqlite3`) completely separate and untouched.
- Never deletes explicitly taught user preferences (`trust_tier='user_confirmed'`),
  pinned lessons (`pinned=1`), or key verified skills solely because of age.
- Always creates a reversible SQLite backup before any merge, archive, or cleanup mutation.
- Defers automatically during fullscreen gaming or high CPU/RAM load.
- Produces a plain Turkish summary of what was updated, merged, archived, and cleaned.
"""
from __future__ import annotations

import json
import time
from typing import Any

from .store import (
    BACKUP_MAX_AGE_DAYS,
    BACKUP_MAX_FILES,
    BACKUP_MAX_TOTAL_BYTES,
    DEFAULT_SETTINGS,
    LearningStore,
    classify_lesson_protection,
    fademem_confidence,
    is_lesson_explicitly_protected,
    obsolete_method,
)
from .turkish_nlp import _TR_STOPWORDS, build_fts_search_text, normalize_turkish_text, turkish_light_stem


CADENCE_INTERVAL_S: dict[str, float] = {
    "daily": 86400.0,
    "weekly": 7 * 86400.0,
    "monthly": 30 * 86400.0,
}


def _stem_set(text: str) -> set[str]:
    norm = normalize_turkish_text(text)
    out: set[str] = set()
    for tok in norm.split():
        if len(tok) < 3 or tok in _TR_STOPWORDS:
            continue
        st = turkish_light_stem(tok)
        if len(st) >= 3 and st not in _TR_STOPWORDS:
            out.add(st)
    return out


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _is_protected_lesson(row: dict[str, Any]) -> bool:
    """Mandatory core, pinned, protected=1, user_confirmed, and active user_correction lessons."""
    return is_lesson_explicitly_protected(row)


def _lesson_utility_score(row: dict[str, Any], now_ts: float) -> float:
    conf, decay = fademem_confidence(
        float(row.get("alpha") or 2.0),
        float(row.get("beta") or 1.0),
        last_activity_ts=max(
            float(row.get("last_used_at") or 0.0),
            float(row.get("last_verified_at") or row.get("updated_at") or now_ts),
        ),
        now_ts=now_ts,
        use_count=int(row.get("use_count") or 0),
        half_life_days=float(row.get("half_life_days") or 45.0),
        pinned=bool(row.get("pinned")),
    )
    succ = int(row.get("success_count") or 0)
    uses = int(row.get("use_count") or 0)
    bonus = 0.25 if _is_protected_lesson(row) else 0.0
    return round(conf * decay + min(0.5, (uses + succ) * 0.03) + bonus, 4)


def check_system_idle(*, max_cpu_pct: float = 55.0, max_ram_pct: float = 82.0) -> tuple[bool, str]:
    """Return `(is_idle, reason_tr)`. Defers during games, post-game cooldown, memory pressure, or heavy load."""
    try:
        from ..workload_state import detect_workload
        wl = detect_workload()
        if wl.get("gaming"):
            gname = ", ".join((wl.get("active_games") or [])[:2]) or "oyun"
            return False, f"Oyun etkin ({gname}); öğrenme bakımı ertelendi."
        if wl.get("cooldown_active"):
            return False, "Oyun sonrası sakinleşme penceresi sürüyor; öğrenme bakımı ertelendi."
        if wl.get("memory_pressure"):
            return False, "Bellek baskısı yüksek; öğrenme bakımı ertelendi."
        if wl.get("high_gpu_load"):
            return False, "Ekran kartı yükü yüksek; öğrenme bakımı ertelendi."
    except Exception:
        pass
    try:
        from ..agent.portal_input import detect_active_fullscreen_game
        game = detect_active_fullscreen_game()
        if game:
            return False, f"Oyun etkin ({game}); öğrenme bakımı ertelendi."
    except Exception:
        pass
    try:
        import psutil
        cpu = float(psutil.cpu_percent(interval=0.05))
        ram = float(psutil.virtual_memory().percent)
        if cpu > max_cpu_pct:
            return False, f"İşlemci yoğun (%{cpu:.0f}); öğrenme bakımı bilgisayar boşta olunca çalışacak."
        if ram > max_ram_pct:
            return False, f"Bellek kullanımı yüksek (%{ram:.0f}); öğrenme bakımı ertelendi."
    except Exception:
        pass
    return True, ""


class LearningMaintenanceEngine:
    """Zero-LLM SQLite automatic maintenance engine for Smart Learning V2."""

    def __init__(self, store: LearningStore, *, idle_check_fn=None) -> None:
        self.store = store
        self._idle_check = idle_check_fn or check_system_idle

    def capacity_targets(self) -> dict[str, int]:
        s = self.store.get_settings()
        return {
            "active_lessons": max(10, int(s.get("max_active_lessons", DEFAULT_SETTINGS["max_active_lessons"]))),
            "active_skills": max(10, int(s.get("max_active_skills", DEFAULT_SETTINGS["max_active_skills"]))),
            "pending_lessons": max(5, int(s.get("max_pending_lessons", DEFAULT_SETTINGS["max_pending_lessons"]))),
            "raw_episodes": max(20, int(s.get("max_raw_episodes", DEFAULT_SETTINGS["max_raw_episodes"]))),
            "archived_lessons": max(50, int(s.get("max_archived_lessons", DEFAULT_SETTINGS["max_archived_lessons"]))),
            "app_profiles": max(10, int(s.get("max_app_profiles", DEFAULT_SETTINGS["max_app_profiles"]))),
        }

    def capacity_snapshot(self) -> dict[str, Any]:
        """Current usage vs soft maintenance targets (67 bundled skills kept separate)."""
        targets = self.capacity_targets()
        with self.store._lock:
            c = self.store._conn
            active_lessons = c.execute("SELECT COUNT(*) FROM learned_lessons WHERE status='active'").fetchone()[0]
            pending_lessons = c.execute("SELECT COUNT(*) FROM learned_lessons WHERE status='candidate'").fetchone()[0]
            archived_lessons = c.execute(
                "SELECT COUNT(*) FROM learned_lessons WHERE status IN ('archived', 'deprecated')"
            ).fetchone()[0]
            active_skills = c.execute("SELECT COUNT(*) FROM learned_skills WHERE status='active'").fetchone()[0]
            raw_episodes = c.execute("SELECT COUNT(*) FROM learning_episodes").fetchone()[0]
            app_profiles = c.execute("SELECT COUNT(*) FROM desktop_method_profiles").fetchone()[0]
        from .bundled_skills import BundledSkillLibrary
        try:
            bundled_count = len(BundledSkillLibrary().list_all())
        except Exception:
            bundled_count = 67
        return {
            "active_lessons": int(active_lessons),
            "active_lessons_target": targets["active_lessons"],
            "active_skills": int(active_skills),
            "active_skills_target": targets["active_skills"],
            "bundled_skills_protected": int(bundled_count),
            "pending_lessons": int(pending_lessons),
            "pending_lessons_target": targets["pending_lessons"],
            "raw_episodes": int(raw_episodes),
            "raw_episodes_target": targets["raw_episodes"],
            "archived_lessons": int(archived_lessons),
            "archived_lessons_target": targets["archived_lessons"],
            "app_profiles": int(app_profiles),
            "app_profiles_target": targets["app_profiles"],
        }

    def due_cadences(self, *, now_ts: float | None = None) -> list[str]:
        now = float(now_ts if now_ts is not None else time.time())
        last_by_cadence: dict[str, float] = {}
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT cadence, MAX(created_at) AS last_at "
                "FROM learning_maintenance_runs "
                "WHERE status = 'completed' "
                "GROUP BY cadence"
            ).fetchall()
        for r in rows:
            cad = str(r["cadence"] or "")
            ts = float(r["last_at"] or 0.0)
            if cad:
                last_by_cadence[cad] = ts
        due: list[str] = []
        for cad in ("monthly", "weekly", "daily"):
            if (now - last_by_cadence.get(cad, 0.0)) >= CADENCE_INTERVAL_S[cad]:
                due.append(cad)
        return due

    def merge_similar_lessons(self, *, now_ts: float | None = None, threshold: float = 0.72) -> int:
        """Merge near-duplicate active/candidate lessons (`Jaccard >= threshold`, including different domain
        prefixes) while strictly preserving pinned and user-protected lessons."""
        now = float(now_ts if now_ts is not None else time.time())
        with self.store._lock:
            rows = [
                dict(r) for r in self.store._conn.execute(
                    "SELECT * FROM learned_lessons WHERE status IN ('active', 'candidate') "
                    "ORDER BY pinned DESC, (trust_tier='user_confirmed') DESC, use_count DESC, updated_at DESC"
                ).fetchall()
            ]
        if len(rows) < 2:
            return 0
        stems = {r["id"]: _stem_set(f"{r.get('title_tr', '')} {r.get('lesson_tr', '')}") for r in rows}
        body_stems = {r["id"]: _stem_set(str(r.get("lesson_tr") or "")) for r in rows}
        consumed: set[str] = set()
        merged_count = 0

        for i, keeper in enumerate(rows):
            kid = keeper["id"]
            if kid in consumed:
                continue
            k_stems = stems[kid]
            if len(k_stems) < 2:
                continue
            for dup in rows[i + 1:]:
                did = dup["id"]
                if did in consumed:
                    continue
                if dup.get("kind") != keeper.get("kind"):
                    continue
                # Never touch pinned or user-protected lessons as merge victims
                if _is_protected_lesson(dup):
                    continue
                k_scope = str(keeper.get("scope_key") or "").strip().casefold()
                d_scope = str(dup.get("scope_key") or "").strip().casefold()
                sim_full = _jaccard(k_stems, stems[did])
                sim_body = _jaccard(body_stems[kid], body_stems[did])
                sim = max(sim_full, sim_body)
                same_norm = normalize_turkish_text(dup.get("lesson_tr", "")) == normalize_turkish_text(keeper.get("lesson_tr", ""))
                same_scope = bool(k_scope and k_scope == d_scope)
                if k_scope and d_scope and not same_scope:
                    # Keep distinct per-app scopes separate (e.g. app:kcalc vs app:dolphin) and respect version locks
                    if k_scope.startswith("app:") and d_scope.startswith("app:"):
                        continue
                    if k_scope.startswith("place:") or d_scope.startswith("place:"):
                        continue  # the same sentence about two pages is two facts
                    k_compat = str(keeper.get("app_version_compat") or "").strip()
                    d_compat = str(dup.get("app_version_compat") or "").strip()
                    if k_compat and d_compat and k_compat != d_compat:
                        continue
                    # Different domain prefixes merge when normalized token Jaccard >= threshold (default 0.72) or exact norm match
                    if not (same_norm or sim >= threshold):
                        continue
                k_rel = float(keeper.get("alpha") or 2.0) / max(1.0, float(keeper.get("alpha") or 2.0) + float(keeper.get("beta") or 1.0))
                d_rel = float(dup.get("alpha") or 2.0) / max(1.0, float(dup.get("alpha") or 2.0) + float(dup.get("beta") or 1.0))
                same_title = normalize_turkish_text(dup.get("title_tr", "")) == normalize_turkish_text(keeper.get("title_tr", ""))
                better_newer_method = (
                    not _is_protected_lesson(keeper)
                    and same_scope
                    and (sim >= 0.25 or same_title)
                    and float(dup.get("updated_at") or 0.0) > float(keeper.get("updated_at") or 0.0)
                    and int(dup.get("success_count") or 0) >= 1
                    and d_rel >= k_rel + 0.20
                )
                if not (same_norm or sim >= threshold or better_newer_method):
                    continue
                if better_newer_method:
                    # Promote the newer, demonstrably better method and supersede the older one
                    with self.store._lock:
                        with self.store._conn:
                            self.store._conn.execute(
                                "UPDATE learned_lessons SET status='archived', validity_status='superseded', "
                                "superseded_by=?, valid_until=?, archived_reason='daha_iyi_yontem_ogrenildi', updated_at=? WHERE id=?",
                                (did, now, now, kid),
                            )
                            self.store._delete_fts_row(kid)
                    consumed.add(kid)
                    merged_count += 1
                    break
                # Merge evidence & metrics into keeper, archive duplicate with superseded_by link
                try:
                    k_ev = json.loads(keeper.get("evidence_episode_ids") or "[]")
                except Exception:
                    k_ev = []
                try:
                    d_ev = json.loads(dup.get("evidence_episode_ids") or "[]")
                except Exception:
                    d_ev = []
                ev_merged = list(dict.fromkeys([*k_ev, *d_ev]))[-20:]
                new_alpha = float(keeper.get("alpha") or 2.0) + max(0.0, float(dup.get("alpha") or 2.0) - 1.5)
                new_use = int(keeper.get("use_count") or 0) + int(dup.get("use_count") or 0)
                new_succ = int(keeper.get("success_count") or 0) + int(dup.get("success_count") or 0)
                new_fail = int(keeper.get("failure_count") or 0) + int(dup.get("failure_count") or 0)
                new_merged = int(keeper.get("merged_count") or 0) + int(dup.get("merged_count") or 0) + 1
                new_pin = 1 if (int(keeper.get("pinned") or 0) or int(dup.get("pinned") or 0)) else 0
                better_lesson = keeper.get("lesson_tr") or ""
                if len(str(dup.get("lesson_tr") or "")) > len(str(better_lesson)) + 25 and not _is_protected_lesson(keeper):
                    better_lesson = dup["lesson_tr"]
                new_search_text = build_fts_search_text(
                    str(keeper.get("scope_key") or ""),
                    str(keeper.get("title_tr") or ""),
                    str(better_lesson or ""),
                    str(keeper.get("alternative_tr") or ""),
                )
                ev_json = json.dumps(ev_merged, ensure_ascii=False)
                with self.store._lock:
                    with self.store._conn:
                        self.store._conn.execute(
                            "UPDATE learned_lessons SET alpha=?, use_count=?, success_count=?, failure_count=?, "
                            "merged_count=?, pinned=?, lesson_tr=?, search_text=?, evidence_episode_ids=?, updated_at=? WHERE id=?",
                            (new_alpha, new_use, new_succ, new_fail, new_merged, new_pin, better_lesson,
                             new_search_text, ev_json, now, kid),
                        )
                        self.store._sync_fts_row(
                            kid,
                            str(keeper.get("title_tr") or ""),
                            str(better_lesson or ""),
                            str(keeper.get("alternative_tr") or ""),
                            new_search_text,
                        )
                        self.store._conn.execute(
                            "UPDATE learned_lessons SET status='archived', validity_status='superseded', "
                            "superseded_by=?, valid_until=?, archived_reason='benzer_kayit_birlestirildi', updated_at=? WHERE id=?",
                            (kid, now, now, did),
                        )
                        self.store._delete_fts_row(did)
                keeper["alpha"] = new_alpha
                keeper["use_count"] = new_use
                keeper["success_count"] = new_succ
                keeper["failure_count"] = new_fail
                keeper["merged_count"] = new_merged
                keeper["pinned"] = new_pin
                keeper["lesson_tr"] = better_lesson
                keeper["search_text"] = new_search_text
                keeper["evidence_episode_ids"] = ev_json
                consumed.add(did)
                merged_count += 1
        return merged_count

    def _check_disproven_and_revalidation(
        self,
        *,
        now_ts: float,
        app_versions: dict[str, str] | None = None,
    ) -> tuple[int, int]:
        """Flag OS-drifted or app-version-drifted lessons/skills for revalidation and disable disproven records."""
        updated = 0
        disabled = 0
        ver_map = {str(k).strip().casefold(): str(v).strip() for k, v in (app_versions or {}).items() if k and v}

        def _app_version_drifted(compat_raw: Any) -> bool:
            if not ver_map or not compat_raw:
                return False
            raw = str(compat_raw).strip()
            for part in raw.split(","):
                part = part.strip()
                if ":" in part:
                    app_k, ver_v = part.split(":", 1)
                    cur_v = ver_map.get(app_k.strip().casefold())
                    if cur_v and ver_v.strip() and cur_v != ver_v.strip():
                        return True
            return False

        # 0. Automatically disable non-protected lessons with low real success rate (>=5 uses, <40% success)
        low_succ_disabled = self.store.auto_disable_low_success_lessons(now_ts=now_ts)
        disabled += len(low_succ_disabled)

        with self.store._lock:
            with self.store._conn:
                # 1. Disable demonstrably disproven non-protected active/candidate lessons
                rows = [
                    dict(r) for r in self.store._conn.execute(
                        "SELECT * FROM learned_lessons WHERE status IN ('active', 'candidate')"
                    ).fetchall()
                ]
                for r in rows:
                    if _is_protected_lesson(r):
                        continue
                    a = float(r.get("alpha") or 2.0)
                    b = float(r.get("beta") or 1.0)
                    conf = a / max(1.0, a + b)
                    if b >= 3.0 and conf < 0.35:
                        self.store._conn.execute(
                            "UPDATE learned_lessons SET status='deprecated', validity_status='disproven', "
                            "disable_reason_tr='Tekrarlayan çelişkili veya başarısız denemeler nedeniyle devre dışı bırakıldı.', "
                            "archived_reason='yanlis_kanitlandi', updated_at=? WHERE id=?",
                            (now_ts, r["id"]),
                        )
                        self.store._delete_fts_row(r["id"])
                        disabled += 1
                        continue
                    fp = str(r.get("os_fingerprint") or "")
                    os_drifted = bool(fp) and not self.store.os_fingerprint_matches(fp)
                    drifted = os_drifted or _app_version_drifted(r.get("app_version_compat"))
                    val_st = str(r.get("validity_status") or "valid")
                    if drifted and val_st == "valid":
                        self.store._conn.execute(
                            "UPDATE learned_lessons SET validity_status='needs_revalidation', updated_at=? WHERE id=?",
                            (now_ts, r["id"]),
                        )
                        updated += 1
                    elif (
                        val_st == "needs_revalidation"
                        and fp
                        and not os_drifted
                        and (not r.get("app_version_compat") or (ver_map and not drifted))
                    ):
                        # Flag came only from a kernel patch update (old full-version fingerprint);
                        # environment is unchanged, so restore without touching evidence or counters.
                        self.store._conn.execute(
                            "UPDATE learned_lessons SET validity_status='valid' WHERE id=?",
                            (r["id"],),
                        )
                        updated += 1
                # 2. Flag OS-drifted or app-version-drifted learned skills for revalidation
                s_rows = self.store._conn.execute(
                    "SELECT slug, os_fingerprint, app_version_compat, needs_revalidation FROM learned_skills WHERE status='active'"
                ).fetchall()
                for sr in s_rows:
                    fp = str(sr["os_fingerprint"] or "")
                    drifted = (bool(fp) and not self.store.os_fingerprint_matches(fp)) or _app_version_drifted(sr["app_version_compat"])
                    if drifted and not int(sr["needs_revalidation"] or 0):
                        self.store._conn.execute(
                            "UPDATE learned_skills SET needs_revalidation=1, validity_status='needs_revalidation', "
                            "revalidation_reason_tr='Sistem/uygulama sürümü güncellendi; beceri yeniden doğrulanmalı.', updated_at=? WHERE slug=?",
                            (now_ts, sr["slug"]),
                        )
                        updated += 1
        return updated, disabled

    def _enforce_capacity(self, *, cadence: str, now_ts: float) -> dict[str, int]:
        """Enforce soft maintenance targets without deleting protected user preferences/pinned items."""
        targets = self.capacity_targets()
        archived = 0
        cleaned = 0
        with self.store._lock:
            c = self.store._conn
            with c:
                # Pending verification lessons cap (default 50)
                pend = [dict(r) for r in c.execute("SELECT * FROM learned_lessons WHERE status='candidate'").fetchall()]
                if len(pend) > targets["pending_lessons"]:
                    pend.sort(key=lambda r: _lesson_utility_score(r, now_ts))
                    overflow = len(pend) - targets["pending_lessons"]
                    for r in pend:
                        if overflow <= 0:
                            break
                        if _is_protected_lesson(r):
                            continue
                        c.execute(
                            "UPDATE learned_lessons SET status='archived', validity_status='archived', "
                            "archived_reason='bekleyen_kapasite_bakimi', updated_at=? WHERE id=?",
                            (now_ts, r["id"]),
                        )
                        self.store._delete_fts_row(r["id"])
                        archived += 1
                        overflow -= 1

                # Raw episodes cap (default 500)
                ep_cnt = c.execute("SELECT COUNT(*) FROM learning_episodes").fetchone()[0]
                if ep_cnt > targets["raw_episodes"]:
                    to_drop = ep_cnt - targets["raw_episodes"]
                    c.execute(
                        "DELETE FROM learning_episodes WHERE id IN ("
                        "SELECT id FROM learning_episodes ORDER BY created_at ASC LIMIT ?)",
                        (to_drop,),
                    )
                    cleaned += to_drop

                # Every run keeps the limits, the daily one too: together they are the 300 the learning centre promises.
                # Active lessons soft cap (default 200) -> archive lowest-value cleanable records only
                act = [dict(r) for r in c.execute("SELECT * FROM learned_lessons WHERE status='active'").fetchall()]
                if len(act) > targets["active_lessons"]:
                    act.sort(key=lambda r: _lesson_utility_score(r, now_ts))
                    overflow = len(act) - targets["active_lessons"]
                    for r in act:
                        if overflow <= 0:
                            break
                        if _is_protected_lesson(r) or classify_lesson_protection(r) != "cleanable":
                            continue
                        c.execute(
                            "UPDATE learned_lessons SET status='archived', validity_status='archived', "
                            "archived_reason='dusuk_degerli_kapasite_arsivleme', updated_at=? WHERE id=?",
                            (now_ts, r["id"]),
                        )
                        self.store._delete_fts_row(r["id"])
                        archived += 1
                        overflow -= 1

                # Active learned skills soft cap (default 100; 67 bundled skills completely separate!)
                sk = [dict(r) for r in c.execute(
                    "SELECT slug, success_count, failure_count, confidence, updated_at, provider_origin "
                    "FROM learned_skills WHERE status='active'"
                ).fetchall()]
                if len(sk) > targets["active_skills"]:
                    sk.sort(key=lambda r: (float(r["confidence"] or 0.5), int(r["success_count"] or 0), float(r["updated_at"] or 0.0)))
                    overflow = len(sk) - targets["active_skills"]
                    for r in sk[:overflow]:
                        c.execute(
                            "UPDATE learned_skills SET status='archived', validity_status='archived', "
                            "archived_reason='beceri_kapasite_bakimi', updated_at=? WHERE slug=?",
                            (now_ts, r["slug"]),
                        )
                        archived += 1

                # App profiles soft cap (default 200)
                prof_cnt = c.execute("SELECT COUNT(*) FROM desktop_method_profiles").fetchone()[0]
                if prof_cnt > targets["app_profiles"]:
                    to_drop = prof_cnt - targets["app_profiles"]
                    c.execute(
                        "DELETE FROM desktop_method_profiles WHERE id IN ("
                        "SELECT id FROM desktop_method_profiles ORDER BY (success_count + failure_count) ASC, updated_at ASC LIMIT ?)",
                        (to_drop,),
                    )
                    cleaned += to_drop

                if cadence == "monthly":
                    # Clean stale tombstones older than 180 days (archived lessons are ONLY permanently
                    # deleted when explicit user opt-in `auto_permanent_delete=True` is enabled!)
                    # What the user deleted by hand (it carries its kind or "skill:") is remembered for good.
                    c.execute("DELETE FROM deleted_tombstones WHERE deleted_at < ? AND kind = '' AND content_hash NOT LIKE 'skill:%'", (now_ts - 180 * 86400.0,))

        return {"archived": archived, "cleaned": cleaned}

    def _clean_unused_or_invalid_lessons(
        self,
        *,
        now_ts: float,
        unused_eval_days: int = 90,
        app_exists_fn=None,
    ) -> int:
        """Archive genuinely non-useful/obsolete/invalid/missing-app cleanable lessons (NEVER solely for age)."""
        eval_s = max(1, int(unused_eval_days)) * 86400.0
        archived = 0
        with self.store._lock:
            rows = [
                dict(r) for r in self.store._conn.execute(
                    "SELECT * FROM learned_lessons WHERE superseded_by='' AND status IN ('active', 'candidate')"
                ).fetchall()
            ]
            with self.store._conn:
                for r in rows:
                    if _is_protected_lesson(r):
                        continue
                    if classify_lesson_protection(r) != "cleanable":
                        continue
                    scope = str(r.get("scope_key") or "").strip()
                    lesson_tr = str(r.get("lesson_tr") or "")
                    succ = int(r.get("success_count") or 0)
                    fail = int(r.get("failure_count") or 0)
                    uses = int(r.get("use_count") or 0)
                    last_used = float(r.get("last_used_at") or 0.0)
                    ref_ts = last_used if last_used > 0 else float(r.get("updated_at") or r.get("created_at") or now_ts)
                    inactive_s = max(0.0, now_ts - ref_ts)

                    reason = ""
                    # 1. Missing/removed application scope
                    if app_exists_fn is not None and scope.lower().startswith("app:"):
                        app_name = scope.split(":", 1)[1].strip()
                        if app_name and not app_exists_fn(app_name):
                            reason = "uygulama_artik_mevcut_degil"
                    # 2. Obsolete generated tautology or failing alternative
                    if not reason and obsolete_method(lesson_tr):
                        reason = "gecerliligini_yitirmis_yontem"
                    if not reason and str(r.get("kind") or "") == "alternative_strategy" and fail > succ and fail >= 2:
                        reason = "basarisiz_alternatif_yontem"
                    # 3. Never used / zero demonstrated benefit over evaluation window (default 90 days)
                    # NOTE: A lesson with proven usefulness (succ >= 1 and good rate) is NEVER archived solely for age!
                    if (
                        not reason
                        and inactive_s >= eval_s
                        and succ == 0
                        and uses == 0
                    ):
                        reason = "fayda_saglamayan_kullanilmayan_kayit"

                    if not reason:
                        continue
                    self.store._conn.execute(
                        "UPDATE learned_lessons SET status='archived', validity_status='archived', "
                        "archived_reason=?, updated_at=? WHERE id=?",
                        (reason, now_ts, r["id"]),
                    )
                    self.store._delete_fts_row(r["id"])
                    archived += 1
        return archived

    def _auto_permanently_delete_expired_archive(
        self,
        *,
        now_ts: float,
        archive_retention_days: int = 30,
    ) -> int:
        """Permanently delete expired archived cleanable records ONLY when `auto_permanent_delete=True`.

        NEVER touches `mandatory_core`, `protected_valuable`, `pinned=1`, `protected=1`, or `user_confirmed`.
        """
        cutoff = now_ts - max(1, int(archive_retention_days)) * 86400.0
        deleted = 0
        with self.store._lock:
            rows = [
                dict(r) for r in self.store._conn.execute(
                    "SELECT * FROM learned_lessons WHERE status IN ('archived', 'deprecated') AND updated_at < ?",
                    (cutoff,),
                ).fetchall()
            ]
            with self.store._conn:
                for r in rows:
                    if _is_protected_lesson(r):
                        continue
                    if classify_lesson_protection(r) != "cleanable":
                        continue
                    chash = str(r.get("content_hash") or "")
                    if chash:
                        self.store._conn.execute(
                            "INSERT OR REPLACE INTO deleted_tombstones(content_hash, scope_key, deleted_at) VALUES (?, ?, ?)",
                            (chash, str(r.get("scope_key") or ""), now_ts),
                        )
                    self.store._delete_fts_row(r["id"])
                    self.store._conn.execute("DELETE FROM learned_lessons WHERE id = ?", (r["id"],))
                    deleted += 1
        return deleted

    def undo_last_maintenance(self) -> dict[str, Any]:
        """Restore the pre-maintenance SQLite backup from the most recent completed maintenance run."""
        runs = self.store.list_maintenance_runs(limit=10, status="completed")
        target_backup = ""
        for r in runs:
            bp = str(r.get("backup_path") or "").strip()
            if bp:
                target_backup = bp
                break
        if not target_backup:
            for b in self.store.list_backups(limit=10):
                name = str(b.get("name") or "")
                if name.startswith("learning-maint-"):
                    target_backup = name
                    break
        if not target_backup:
            return {
                "ok": False,
                "reason_tr": "Geri alınabilecek bir bakım yedeği bulunamadı.",
                "summary_tr": "Geri alınabilecek bir bakım yedeği bulunamadı.",
            }
        res = self.store.restore_backup(target_backup)
        if res.get("ok"):
            return {
                "ok": True,
                "restored": res.get("restored", target_backup),
                "safety_backup": res.get("safety_backup", ""),
                "summary_tr": f"Son öğrenme bakımı geri alındı (yedek: {target_backup}).",
            }
        err = str(res.get("reason") or "Son bakım geri alınamadı.")
        return {"ok": False, "reason_tr": err, "summary_tr": err}

    def prune_invalid_alternative_strategies(self, *, now_ts: float | None = None) -> int:
        """Archive unpinned alternative_strategy lessons whose failed->alt pair is invalid
        (e.g. passive observation tool replacing a mutating action or unrelated tool families)."""
        from .distiller import _is_valid_alternative_pair
        now = float(now_ts if now_ts is not None else time.time())
        archived = 0
        rows = self.store.list_lessons(status="active", kind="alternative_strategy", limit=300)
        with self.store._lock:
            for row in rows:
                if row.get("pinned"):
                    continue
                scope = str(row.get("scope_key") or "").strip()
                if "->" not in scope:
                    continue
                failed_cap, alt_cap = [p.strip() for p in scope.split("->", 1)]
                if not _is_valid_alternative_pair(failed_cap, alt_cap, []):
                    self.store._conn.execute(
                        "UPDATE learned_lessons SET status = 'archived', updated_at = ? WHERE id = ?",
                        (now, row["id"]),
                    )
                    archived += 1
            if archived:
                self.store._conn.commit()
        return archived

    def run_maintenance(
        self,
        *,
        cadence: str = "auto",
        force: bool = False,
        now_ts: float | None = None,
        app_versions: dict[str, str] | None = None,
        app_exists_fn=None,
    ) -> dict[str, Any]:
        """Run automatic idle-aware learning maintenance (0 LLM tokens, reversible backup first)."""
        now = float(now_ts if now_ts is not None else time.time())
        settings = self.store.get_settings()
        if not settings.get("enabled", True):
            return {"ok": False, "status": "disabled", "summary_tr": "Öğrenme kapalı olduğu için bakım çalıştırılmadı."}
        if not force and not settings.get("auto_maintenance_enabled", True):
            return {"ok": True, "status": "disabled", "summary_tr": "Otomatik öğrenme bakımı kapalı."}

        selected = cadence
        if cadence == "auto":
            due = self.due_cadences(now_ts=now)
            if not due and not force:
                return {"ok": True, "status": "up_to_date", "summary_tr": "Öğrenme bakımı güncel; yeni bakım gerekmiyor."}
            selected = due[0] if due else "daily"
        if selected not in ("daily", "weekly", "monthly"):
            selected = "daily"

        if not force:
            idle_ok, defer_reason = self._idle_check()
            if not idle_ok:
                self.store.record_maintenance_run(
                    cadence=selected,
                    status="deferred",
                    deferred_reason=defer_reason,
                    summary_tr=defer_reason,
                )
                return {"ok": True, "status": "deferred", "cadence": selected, "summary_tr": defer_reason}

        # Always create a reversible SQLite backup BEFORE mutating records
        backup_name = ""
        try:
            bpath = self.store.backup(f"maint-{selected}")
            backup_name = bpath.name
        except Exception as exc:
            return {"ok": False, "status": "error", "summary_tr": f"Bakım öncesi yedek alınamadı: {exc}"}

        auto_merge = bool(settings.get("auto_merge_duplicates", True))
        auto_eval_low = bool(settings.get("auto_evaluate_low_success", True))
        auto_clean_unused = bool(settings.get("auto_clean_unused", True))
        auto_perm_del = bool(settings.get("auto_permanent_delete", False))
        unused_eval_days = int(settings.get("unused_eval_days", DEFAULT_SETTINGS["unused_eval_days"]))
        archive_retention_days = int(settings.get("archive_retention_days", DEFAULT_SETTINGS["archive_retention_days"]))

        merged = 0
        updated = 0
        disabled = 0
        unused_archived = 0
        permanently_deleted = 0

        if selected in ("daily", "weekly", "monthly"):
            if auto_merge:
                merged = self.merge_similar_lessons(now_ts=now)
            if auto_eval_low:
                updated, disabled = self._check_disproven_and_revalidation(now_ts=now, app_versions=app_versions)
            disabled += self.prune_invalid_alternative_strategies(now_ts=now)

        if selected == "monthly":
            if auto_clean_unused:
                unused_archived = self._clean_unused_or_invalid_lessons(
                    now_ts=now,
                    unused_eval_days=unused_eval_days,
                    app_exists_fn=app_exists_fn,
                )
            if auto_perm_del:
                permanently_deleted = self._auto_permanently_delete_expired_archive(
                    now_ts=now,
                    archive_retention_days=archive_retention_days,
                )

        cap_res = self._enforce_capacity(cadence=selected, now_ts=now)
        archived = cap_res["archived"] + disabled + unused_archived
        cleaned = cap_res["cleaned"] + permanently_deleted

        with self.store._lock:
            try:
                self.store._conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                if selected == "monthly":
                    self.store._conn.execute("PRAGMA optimize;")
                    if cleaned >= 50:
                        self.store._conn.execute("VACUUM;")
            except Exception:
                pass
        # Always enforce bounded undo backups (max 10 files, 30 days, 5 MiB)
        backups_pruned = self.store.prune_backups(
            keep=BACKUP_MAX_FILES,
            max_age_days=BACKUP_MAX_AGE_DAYS,
            max_total_bytes=BACKUP_MAX_TOTAL_BYTES,
            now_ts=now,
        )

        cad_tr = {"daily": "Günlük", "weekly": "Haftalık", "monthly": "Aylık"}.get(selected, "Günlük")
        if merged == 0 and updated == 0 and archived == 0 and cleaned == 0:
            summary_tr = (
                f"{cad_tr} öğrenme bakımı tamamlandı: kayıtlar düzenli ve temiz, "
                f"değişiklik gerekmedi (yedek: {backup_name})."
            )
        else:
            parts = []
            if updated:
                parts.append(f"{updated} kayıt güncellendi")
            if merged:
                parts.append(f"{merged} benzer kayıt birleştirildi")
            if archived:
                parts.append(f"{archived} kayıt arşivlendi/devre dışı bırakıldı")
            if cleaned:
                parts.append(f"{cleaned} eski/geçersiz kayıt temizlendi")
            summary_tr = f"{cad_tr} öğrenme bakımı tamamlandı: " + ", ".join(parts) + f" (geri alınabilir yedek: {backup_name})."

        stats = {
            "updated": updated,
            "merged": merged,
            "archived": archived,
            "disabled": disabled,
            "unused_archived": unused_archived,
            "permanently_deleted": permanently_deleted,
            "cleaned": cleaned,
            "backups_pruned": backups_pruned,
            "capacity": self.capacity_snapshot(),
        }
        run_id = self.store.record_maintenance_run(
            cadence=selected,
            status="completed",
            backup_path=backup_name,
            summary_tr=summary_tr,
            stats=stats,
        )
        return {
            "ok": True,
            "status": "completed",
            "run_id": run_id,
            "cadence": selected,
            "backup": backup_name,
            "summary_tr": summary_tr,
            "stats": stats,
        }

    def plain_summary(self) -> dict[str, Any]:
        """Plain Turkish summary for Learning Center UI (capacity, last maintenance, backups)."""
        cap = self.capacity_snapshot()
        runs = self.store.list_maintenance_runs(limit=5)
        backups = self.store.list_backups(limit=10)
        last = runs[0] if runs else None
        return {
            "capacity": cap,
            "lastRun": {
                "cadence": last.get("cadence", ""),
                "status": last.get("status", ""),
                "summaryTr": last.get("summary_tr", "Henüz otomatik bakım çalışmadı."),
                "backup": last.get("backup_path", ""),
                "createdAt": last.get("created_at", 0.0),
                "stats": last.get("stats", {}),
            } if last else {
                "cadence": "",
                "status": "never",
                "summaryTr": "Henüz otomatik bakım çalışmadı; bilgisayar boşta olduğunda günlük, haftalık ve aylık olarak kendiliğinden çalışır.",
                "backup": "",
                "createdAt": 0.0,
                "stats": {},
            },
            "recentRuns": [
                {
                    "id": r.get("id", ""),
                    "cadence": r.get("cadence", ""),
                    "status": r.get("status", ""),
                    "summaryTr": r.get("summary_tr", ""),
                    "backup": r.get("backup_path", ""),
                    "createdAt": r.get("created_at", 0.0),
                }
                for r in runs
            ],
            "backups": backups,
            "dueCadences": self.due_cadences(),
        }
