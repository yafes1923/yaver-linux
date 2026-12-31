"""Production PySide6 QML Bridge for the Phase 6 Learning Center (`LearningCenterPage.qml`)."""
from __future__ import annotations

from datetime import datetime
import sqlite3
import threading
import time
from typing import Any, Callable

from PySide6.QtCore import Property, QObject, QTimer, Qt, Signal, Slot

from ..desktop_notifications import desktop_side_effects_allowed
from ..plain_turkish import humanize_error, humanize_workload
from ..preferences import DEFAULTS as PREF_DEFAULTS
from ..workload_state import LearningResourceGuard
from .desktop_profiler import DesktopMethodProfiler, METHOD_LABELS_TR
from .guardian_profiler import GuardianBehaviorProfiler, detect_active_workload, workload_label_tr
from .observation import LearningObservationTracker
from .presenter import (
    MIN_DESKTOP_PROFILE_SAMPLES,
    MIN_GUARDIAN_BASELINE_SAMPLES,
    build_learning_trend_summary,
    build_research_status_summary,
    fmt_ts_tr,
    mode_tr,
    partition_and_coalesce_research_runs,
    present_episode,
    present_lesson,
    present_measurable_stats,
    present_proposal,
    proposal_status_tr,
)
from .proposals import ControlledProposalManager
from .researcher import AutonomousResearchService, _read_system_load
from .skills import SkillCompiler
from .store import LearningStore


_ACTION_LABELS = {
    "click": "Tıklama",
    "scroll": "Kaydırma",
    "type": "Yazma",
    "type_text": "Yazma",
    "focus": "Pencere odaklama",
    "list_windows": "Pencere listeleme",
    "get_app_state": "Pencere içeriğini okuma",
    "run_batch": "Toplu adım",
    "navigate": "Sayfa gezinme",
    "screenshot": "Ekran görüntüsü",
    "read_text": "Dosya okuma",
    "write_text": "Dosya yazma",
}

_METRIC_LABELS = {
    "cpu_temp_c": ("İşlemci sıcaklığı", "°C"),
    "gpu_temp_c": ("Ekran kartı sıcaklığı", "°C"),
    "ram_pct": ("Bellek kullanımı", "%"),
    "cpu_pct": ("İşlemci kullanımı", "%"),
}


def _action_label_tr(app_id: str, kind: str) -> str:
    """A Turkish name for every recorded action; the tool's own id was shown for actions without an entry above."""
    if kind in _ACTION_LABELS:
        return _ACTION_LABELS[kind]
    from ..plain_turkish import CAPABILITY_LABELS_TR, CAPABILITY_TITLES_TR, capitalize_tr
    for family in (app_id, "desktop", "browser", "files", "system", "office", "interaction"):
        if f"{family}.{kind}" in CAPABILITY_LABELS_TR:
            return capitalize_tr(CAPABILITY_LABELS_TR[f"{family}.{kind}"])
        if CAPABILITY_TITLES_TR.get(f"{family}.{kind}"):
            return CAPABILITY_TITLES_TR[f"{family}.{kind}"]
    return "Diğer işlem"


def _app_label_tr(app_id: str) -> str:
    raw = str(app_id or "").strip()
    mapping = {
        "org.kde.kcalc": "Hesap Makinesi (KCalc)",
        "brave-browser": "Brave Tarayıcı",
        "org.kde.dolphin": "Dolphin Dosya Yöneticisi",
        "org.kde.okular": "Okular Belge Görüntüleyici",
        "libreoffice": "LibreOffice",
        "desktop": "Masaüstü",
        "browser": "Tarayıcı",
        "files": "Dosya işlemleri",
        "system": "Sistem kontrolleri",
        "office": "Belge işlemleri",
        "interaction": "Arayüz kontrolleri",
    }
    return mapping.get(raw, raw)


def _empty_progress() -> dict[str, Any]:
    return {
        "running": False,
        "stage_index": 0,
        "stage_total": 4,
        "percent": 0,
        "stage_tr": "",
        "topic_title_tr": "",
        "sources": [],
        "blocker_tr": "",
        "blocker_tone": "",
        "outcome_tr": "",
        "auto_resumed": False,
    }


_LEARNING_PREF_KEYS: tuple[str, ...] = (
    "learningAutoEnabled",
    "learningManualPaused",
    "learningManualPauseReason",
    "learningPauseInGames",
    "learningPauseOnHighRam",
    "learningPauseOnHighCpu",
    "learningAutoMergeDuplicates",
    "learningAutoEvaluateLowSuccess",
    "learningAutoCleanUnused",
    "learningAutoPermanentDelete",
    "learningArchiveRetentionDays",
    "learningUnusedEvalDays",
)

_PREF_TO_STORE_KEY: dict[str, str] = {
    "learningAutoEnabled": "enabled",
    "learningAutoMergeDuplicates": "auto_merge_duplicates",
    "learningAutoEvaluateLowSuccess": "auto_evaluate_low_success",
    "learningAutoCleanUnused": "auto_clean_unused",
    "learningAutoPermanentDelete": "auto_permanent_delete",
    "learningArchiveRetentionDays": "archive_retention_days",
    "learningUnusedEvalDays": "unused_eval_days",
}

_STORE_TO_PREF_KEY: dict[str, str] = {v: k for k, v in _PREF_TO_STORE_KEY.items()}
# Ayarlar sayfasının kullandığı kısa adlar: pauseOnHighRam -> learningPauseOnHighRam
_UI_TO_PREF_KEY: dict[str, str] = {k[8].lower() + k[9:]: k for k in _LEARNING_PREF_KEYS}


class LearningCenterBridge(QObject):
    """Live Qt QObject bridge connecting LearningStore + Profilers + Skills + Research + Proposals to QML."""

    changed = Signal()
    # The long lists have their own signals: sending every skill text to QML after each click took 140 ms and rebuilt the cards.
    lessonsChanged = Signal()
    skillsChanged = Signal()
    statusMessageChanged = Signal()
    researchProgressChanged = Signal()
    _researchDone = Signal(dict)
    _researchProgressUpdated = Signal(dict)

    def __init__(
        self,
        store: LearningStore,
        *,
        skills: SkillCompiler | None = None,
        desktop_profiler: DesktopMethodProfiler | None = None,
        guardian_profiler: GuardianBehaviorProfiler | None = None,
        proposals: ControlledProposalManager | None = None,
        researcher: AutonomousResearchService | None = None,
        quota_pct_getter: Callable[[], float | None] | None = None,
        workload_getter: Callable[[], tuple[str, float, float]] | None = None,
        preferences: Any = None,
        resource_guard: LearningResourceGuard | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._announced: dict[str, Any] = {}
        self.changed.connect(self._announce_lists)
        self.store = store
        self.skills = skills or SkillCompiler(store)
        self.desktop_profiler = desktop_profiler or DesktopMethodProfiler(store)
        self.guardian_profiler = guardian_profiler or GuardianBehaviorProfiler(store)
        self.proposals = proposals or ControlledProposalManager(store)
        self.researcher = researcher or AutonomousResearchService(store, proposals=self.proposals)
        self._maintenance = None
        self._preferences = preferences if preferences is not None else getattr(parent, "preferences", None)
        self._resource_guard = resource_guard or LearningResourceGuard()
        self._local_resource_prefs: dict[str, Any] = {
            k: PREF_DEFAULTS[k] for k in _LEARNING_PREF_KEYS if k in PREF_DEFAULTS
        }
        pref_values = getattr(self._preferences, "values", None)
        if getattr(store, "recovered_at", 0.0) and isinstance(pref_values, dict):
            # Ayrı dosyadaki tercihler geri yazılır, "açık" hariç: Gizlilik Merkezi öğrenmeyi yalnız kaybolan
            # kayıtta kapatmış olabilir. Öğrenme, kullanıcı yeniden açana kadar kapalı kalır.
            from ..db_recovery import acknowledge
            store.update_settings(**{sk: pref_values[pk] for pk, sk in _PREF_TO_STORE_KEY.items()
                                     if pk in pref_values and sk != "enabled"})
            self._preferences.set(learningAutoEnabled=False)
            acknowledge(store.db_path)
            store.recovered_at = 0.0
        # Seed initial local prefs from store settings when no Preferences object was injected
        st_init = self.store.get_settings()
        for pk, sk in _PREF_TO_STORE_KEY.items():
            if sk in st_init:
                self._local_resource_prefs[pk] = st_init[sk]
        self._learning_runtime: dict[str, Any] = {}
        self._learning_resource_prefs: dict[str, Any] = dict(self._local_resource_prefs)
        self._learning_trend_summary: dict[str, Any] = {}
        self._skills_by_category: list[dict[str, Any]] = []
        self._maintenance_summary: dict[str, Any] = {}
        self._sweeper: threading.Thread | None = None
        self._quota_pct_getter = quota_pct_getter
        self._workload_getter = workload_getter
        self._search_query = ""
        self._lesson_filter = "all"
        self._skill_category_filter = "all"
        self._skill_search_query = ""
        self._bundled_skills: list[dict[str, Any]] = []
        self._learned_skills: list[dict[str, Any]] = []
        self._skill_categories: list[dict[str, Any]] = []
        self._env_summary: dict[str, Any] = {}
        self._status_message = ""
        self._status_tone = "success"
        self._research_busy = False
        self._closed = False
        self._last_refreshed_tr = ""
        self._shown = False  # the page is open
        self._behind = False  # something was learned since the page was last worked out
        self._research_guard_events: list[dict[str, Any]] = []
        self._worked_out = 0.0
        self._unannounced = False  # worked out by a read: what was read just before it still shows the old values
        self._research_progress: dict[str, Any] = _empty_progress()
        self._observation = LearningObservationTracker(store)
        self._observation_summary: dict[str, Any] = {}
        self._measurable_stats: dict[str, Any] = {}
        self._stale_lessons: list[dict[str, Any]] = []
        self._settings = dict(st_init)
        self._counts = self.store.summary_counts()
        self._impact_metrics: dict[str, Any] = {}
        self._episodes: list[dict[str, Any]] = []
        self._recent_lessons: list[dict[str, Any]] = []
        self._lessons: list[dict[str, Any]] = []
        self._skills: list[dict[str, Any]] = []
        self._desktop_profiles: list[dict[str, Any]] = []
        self._guardian_profiles: list[dict[str, Any]] = []
        self._proposals: list[dict[str, Any]] = []
        self._research_runs: list[dict[str, Any]] = []
        self._research_status: dict[str, Any] = {}
        self._hydrated = False
        self._researchDone.connect(self._on_research_done, Qt.ConnectionType.QueuedConnection)
        self._researchProgressUpdated.connect(self._on_research_progress, Qt.ConnectionType.QueuedConnection)

        # Lightweight 45s auto-resume watchdog: detects when gaming/render/heavy load clears and resumes due research!
        self._auto_resume_timer = QTimer(self)
        self._auto_resume_timer.setInterval(45_000)
        self._auto_resume_timer.timeout.connect(self._on_auto_resume_tick)

        self._sync_auto_resume_timer()
        self._hydrate_timer = QTimer(self)
        self._hydrate_timer.setSingleShot(True)
        self._hydrate_timer.setInterval(450)
        self._hydrate_timer.timeout.connect(self._deferred_hydrate)
        self._hydrate_timer.start()

    @property
    def maintenance(self):
        if self._maintenance is None:
            from .maintenance import LearningMaintenanceEngine
            self._maintenance = LearningMaintenanceEngine(self.store)
        return self._maintenance

    @maintenance.setter
    def maintenance(self, value) -> None:
        self._maintenance = value

    def _ensure_hydrated(self) -> None:
        if not self._hydrated and not self._closed and not getattr(self.store, "_closed", False) and not self._behind:
            self._cache_refresh()
            self._unannounced = True

    def _deferred_hydrate(self) -> None:
        if self._closed or getattr(self.store, "_closed", False) or self._hydrated:
            return
        try:
            self._cache_refresh()
        except sqlite3.ProgrammingError:
            return
        if not self._closed and not getattr(self.store, "_closed", False):
            self.changed.emit()

    def close(self) -> None:
        self._closed = True
        for timer_attr in ("_hydrate_timer", "_auto_resume_timer"):
            timer = getattr(self, timer_attr, None)
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass

    def _sync_auto_resume_timer(self) -> None:
        if self._closed:
            return
        should_run = bool(
            self._settings.get("enabled")
            and (
                self._settings.get("auto_maintenance_enabled", True)
                or (
                    self._settings.get("self_improvement_research")
                    and str(self._settings.get("research_frequency") or "weekly") != "manual"
                )
            )
        )
        if should_run:
            if not self._auto_resume_timer.isActive():
                self._auto_resume_timer.start()
        else:
            if self._auto_resume_timer.isActive():
                self._auto_resume_timer.stop()

    def _sample_live_system(self) -> tuple[str, float, float]:
        if callable(self._workload_getter):
            try:
                wl, cpu, ram = self._workload_getter()
                return str(wl or "idle"), float(cpu), float(ram)
            except Exception:
                pass
        try:
            cpu, ram = _read_system_load()
            wl = detect_active_workload(cpu_pct=cpu)
            return wl, cpu, ram
        except Exception:
            return "idle", 0.0, 0.0

    def _read_resource_prefs(self) -> dict[str, Any]:
        out = dict(self._local_resource_prefs)
        pref_vals = getattr(self._preferences, "values", None)
        if isinstance(pref_vals, dict):
            for k in _LEARNING_PREF_KEYS:
                if k in pref_vals:
                    out[k] = pref_vals[k]
        # Respect env kill-switch (`YAVER_LEARNING_ENABLED=0`)
        if self.store.is_env_disabled():
            out["learningAutoEnabled"] = False
        return out

    def _write_resource_prefs(self, updates: dict[str, Any]) -> None:
        clean: dict[str, Any] = {}
        store_updates: dict[str, Any] = {}
        for raw_k, val in updates.items():
            k = _STORE_TO_PREF_KEY.get(str(raw_k), str(raw_k))
            if k in _LEARNING_PREF_KEYS:
                if k in ("learningArchiveRetentionDays", "learningUnusedEvalDays"):
                    try:
                        iv = int(val)
                    except (TypeError, ValueError):
                        continue
                    lo, hi = (7, 365) if k == "learningArchiveRetentionDays" else (30, 730)
                    iv = max(lo, min(hi, iv))
                    clean[k] = iv
                    store_updates[_PREF_TO_STORE_KEY[k]] = iv
                elif k == "learningManualPauseReason":
                    clean[k] = str(val or "").strip()[:160]
                else:
                    bv = bool(val)
                    clean[k] = bv
                    if k in _PREF_TO_STORE_KEY:
                        store_updates[_PREF_TO_STORE_KEY[k]] = bv
        if clean:
            self._local_resource_prefs.update(clean)
            if self._preferences is not None and hasattr(self._preferences, "set"):
                try:
                    self._preferences.set(**clean)
                except Exception:
                    pass
        if store_updates:
            self.store.update_settings(**store_updates)

    def _evaluate_learning_runtime(self, *, active_wl: str | None = None, cpu_now: float | None = None, ram_now: float | None = None) -> dict[str, Any]:
        prefs = self._read_resource_prefs()
        if callable(self._workload_getter):
            wl = active_wl
            cpu = cpu_now
            ram = ram_now
            if wl is None or cpu is None or ram is None:
                wl, cpu, ram = self._sample_live_system()
            mem_avail_pct = round(max(0.0, min(100.0, 100.0 - float(ram))), 1)
            return self._resource_guard.evaluate(
                prefs,
                mem_available_pct=mem_avail_pct,
                cpu_pct=float(cpu),
                gaming=(str(wl) == "gaming"),
                cooldown_active=False,
                sample_live=False,
            )
        return self._resource_guard.evaluate(prefs)

    def _cache_refresh(self) -> None:
        """Everything the Learning Centre shows. Half a second of work, so it runs for a page that is open, not after every answer."""
        if self._closed or getattr(self.store, "_closed", False):
            return
        self._hydrated = True
        self._behind = False
        self._refresh_content()
        self._refresh_status()

    @Slot()
    def _announce_lists(self) -> None:
        for name, signal, value in (
            ("lessons", self.lessonsChanged, self._lessons),
            ("skills", self.skillsChanged, (self._skills_by_category, self._bundled_skills, self._learned_skills)),
        ):
            if name not in self._announced or self._announced[name] != value:
                self._announced[name] = value
                signal.emit()

    def turn_finished(self) -> None:
        """After an answer: only the counts that stand outside the page. The rest waits until somebody looks at it."""
        if self._shown:
            self.refresh()
            return
        self._behind = True
        self._counts.update(self.store.summary_counts())
        self.changed.emit()

    @Slot(bool)
    def setShown(self, shown: bool) -> None:
        self._shown = bool(shown)
        # A page being built reads everything first and says it is shown afterwards; that is not worked out a second time.
        if self._shown and (self._behind or time.monotonic() - self._worked_out > 3.0):
            self.refresh()
        elif self._shown and self._unannounced:
            self.changed.emit()
        if self._shown:
            self._unannounced = False

    def _refresh_content(self) -> None:
        self._behind = False
        self._worked_out = time.monotonic()
        self._settings = self.store.get_settings()
        self._counts = self.store.summary_counts()
        self._impact_metrics = self.store.compute_impact_metrics()
        usage_map = self.store.get_lessons_usage_summary()
        stale_raw = self.store.detect_stale_lessons()
        stale_by_id = {str(x["id"]): x for x in stale_raw}
        self._counts["lessons_stale"] = len(stale_raw)
        try:
            self._maintenance_summary = self.maintenance.plain_summary()
        except Exception:
            self._maintenance_summary = {}
        # The overview & trend summary are independent of the search and archive filters.
        all_lessons_raw = self.store.list_lessons(include_quarantined=True, limit=250)
        all_lessons_presented = [
            present_lesson(
                lesson,
                usage_info=usage_map.get(lesson["id"]),
                stale_info=stale_by_id.get(lesson["id"]),
            )
            for lesson in all_lessons_raw
        ]
        recent = sorted(
            [l for l in all_lessons_presented if l.get("status") == "active"],
            key=lambda lesson: lesson.get("created_at") or lesson.get("updated_at") or 0,
            reverse=True,
        )
        self._recent_lessons = recent[:3]

        self._episodes = [
            present_episode(ep)
            for ep in self.store.list_episodes(limit=40)
        ]
        try:
            trend_episodes = self.store.list_episode_outcomes_since(datetime.now().timestamp() - 30 * 86400.0)
        except Exception:
            trend_episodes = self._episodes
        self._learning_trend_summary = build_learning_trend_summary(
            trend_episodes,
            all_lessons_presented,
        )

        if self._search_query.strip():
            raw_lessons = self.store.search_lessons(
                self._search_query,
                limit=40,
                include_candidates=True,
            )
            if self._lesson_filter == "quarantined":
                raw_lessons = [
                    les for les in self.store.list_lessons(status="quarantined", include_quarantined=True)
                    if self._search_query.casefold() in f"{les['title_tr']} {les['lesson_tr']}".casefold()
                ]
            elif self._lesson_filter == "stale":
                raw_lessons = [les for les in raw_lessons if les["id"] in stale_by_id]
        else:
            if self._lesson_filter == "quarantined":
                raw_lessons = self.store.list_lessons(status="quarantined", include_quarantined=True)
            elif self._lesson_filter in ("active", "candidate", "disabled", "archived", "deprecated"):
                raw_lessons = self.store.list_lessons(status=self._lesson_filter)
            elif self._lesson_filter == "pinned":
                raw_lessons = [les for les in self.store.list_lessons(limit=100) if les["pinned"]]
            elif self._lesson_filter == "stale":
                raw_lessons = [les for les in self.store.list_lessons(limit=200) if les["id"] in stale_by_id]
            else:
                raw_lessons = self.store.list_lessons(include_quarantined=True, limit=100)

        self._lessons = [
            present_lesson(
                les,
                usage_info=usage_map.get(les["id"]),
                stale_info=stale_by_id.get(les["id"]),
            )
            for les in raw_lessons
        ]

        learned_out: list[dict[str, Any]] = []
        sq = self._skill_search_query.strip().casefold()
        for sk in self.skills.list_skills(include_bundled=False):
            content_res = self.skills.read_skill_content(sk["slug"], allow_candidate=True)
            conf_pct = int(round(sk["confidence"] * 100))
            succ = int(sk.get("success_count") or 0)
            fail = int(sk.get("failure_count") or 0)
            if sk["status"] == "candidate":
                conf_meaning = f"Güven %{conf_pct} (doğrulanıyor): Yeterli doğrulanmış başarı kanıtı ve güvenlik taraması tamamlandığında otomatik etkinleşir."
            elif conf_pct >= 80:
                conf_meaning = f"Güven %{conf_pct}: {succ} başarılı, {fail} başarısız denemeye göre otomatik doğrulanmış güvenilir beceri."
            else:
                conf_meaning = f"Güven %{conf_pct}: Son denemelerde dalgalanma var ({succ} başarılı, {fail} başarısız); dikkatle değerlendirilir."
            item = {
                **sk,
                "origin": "learned",
                "is_bundled": False,
                "is_evolved": False,
                "origin_badge_tr": "Sonradan Öğrenildi",
                "updated_tr": fmt_ts_tr(sk["updated_at"]),
                "confidence_pct": conf_pct,
                "confidence_meaning_tr": conf_meaning,
                "content_md": content_res.get("content_md", "") if content_res.get("ok") else content_res.get("reason", ""),
                "caps_text": ", ".join(sk["allowed_capabilities"]),
                "mode_tr": mode_tr(str(sk["min_mode"])),
                "preconditions_text": " · ".join(sk.get("preconditions") or []),
                "verification_text": " · ".join(sk.get("verification") or []),
                "technical_details_tr": (
                    f"Beceri kodu: skill:{sk['slug']} v{sk.get('version', 1)} · Kaynak: Sonradan öğrenildi · İzin modu: {sk['min_mode']}\n"
                    f"Yetenekler: {', '.join(sk['allowed_capabilities']) or 'salt-okunur'}\n"
                    f"Bütünlük: {'SHA-256 + HMAC doğrulandı' if sk['integrity_ok'] else 'Bütünlük bozuk'} · "
                    f"Başarı/Hata: {succ}/{fail}\n"
                    f"Geri alma: {sk.get('rollback_tr') or 'Salt okunur / geri alınabilir'}"
                ),
            }
            if not sq or sq in f"{item['title_tr']} {item['description_tr']} {item['slug']}".casefold():
                learned_out.append(item)
        self._learned_skills = learned_out
        self._skills = list(learned_out)

        all_bundled = self.skills.list_bundled_skills(only_active=False)
        bundled_active_cnt = sum(1 for b in all_bundled if b["status"] == "active")
        bundled_evolved_cnt = sum(1 for b in all_bundled if b.get("is_evolved"))
        self._counts["skills_bundled_total"] = len(all_bundled)
        self._counts["skills_bundled_active"] = bundled_active_cnt
        self._counts["skills_bundled_evolved"] = bundled_evolved_cnt
        self._counts["skills_learned_total"] = int(self._counts.get("skills_active", 0)) + int(self._counts.get("skills_candidate", 0))
        # Mandatory core skills are part of the catalogue shown in the category groups;
        # the tab total must equal the sum of those groups (core + bundled + learned).
        core_all = self.skills.list_core_skills()
        core_active_cnt = sum(1 for c in core_all if c.get("status", "active") == "active")
        self._counts["skills_core_total"] = len(core_all)
        self._counts["skills_core_active"] = core_active_cnt
        self._counts["skills_total_active"] = (
            int(self._counts.get("skills_active", 0)) + bundled_active_cnt + core_active_cnt
        )
        try:
            groups = self.skills.list_skills_by_category(bundled=all_bundled)
            self._counts["skills_catalog_total"] = sum(int(g.get("count") or 0) for g in groups)
        except Exception:
            groups = []
            self._counts["skills_catalog_total"] = (
                len(core_all) + len(all_bundled) + int(self._counts["skills_learned_total"])
            )

        cat_counts: dict[str, int] = {}
        for b in all_bundled:
            ck = str(b.get("category") or "")
            cat_counts[ck] = cat_counts.get(ck, 0) + 1
        cat_list: list[dict[str, Any]] = [{"key": "all", "label": "Tümü", "count": len(all_bundled)}]
        for ck, clbl in self.skills.bundled.categories.items():
            if cat_counts.get(ck, 0) > 0:
                cat_list.append({"key": ck, "label": clbl, "count": cat_counts[ck]})
        self._skill_categories = cat_list

        bundled_out: list[dict[str, Any]] = []
        cat_f = str(self._skill_category_filter or "all").strip().lower()
        for b in all_bundled:
            if cat_f and cat_f != "all" and b.get("category") != cat_f:
                continue
            if sq and sq not in f"{b['title_tr']} {b['description_tr']} {b['category_tr']} {' '.join(b.get('keywords') or [])}".casefold():
                continue
            conf_pct = int(round(float(b["confidence"]) * 100))
            succ = int(b.get("success_count") or 0)
            fail = int(b.get("failure_count") or 0)
            is_evo = bool(b.get("is_evolved"))
            origin_badge = "Hazır · Geliştirildi" if is_evo else "Hazır Beceri"
            evo_note = f" · Geliştirme nedeni: {b['evolved_reason_tr']}" if (is_evo and b.get("evolved_reason_tr")) else ""
            usage_str = f"{succ} başarılı, {fail} başarısız kullanım" if (succ + fail) > 0 else "İlk kullanımdan itibaren hazır"
            bundled_out.append({
                **b,
                "origin_badge_tr": origin_badge,
                "updated_tr": fmt_ts_tr(b["updated_at"]) if b.get("updated_at") else "Uygulamayla birlikte",
                "confidence_pct": conf_pct,
                "confidence_meaning_tr": f"{b['verification_badge_tr']} · {usage_str}{evo_note}",
                "caps_text": ", ".join(b["allowed_capabilities"]),
                "mode_tr": mode_tr(str(b["min_mode"])),
                "preconditions_text": " · ".join(b.get("preconditions") or []),
                "verification_text": " · ".join(b.get("verification") or []),
                "technical_details_tr": (
                    f"Beceri kodu: skill:{b['slug']} v{b.get('version', 1)} · Kategori: {b['category_tr']} · Çalışma yolu: {b['execution_mode_tr']}\n"
                    f"İzin modu: {b['min_mode']} · Yetenekler: {', '.join(b['allowed_capabilities']) or 'salt-okunur'}\n"
                    f"Doğrulama: {b['verification_badge_tr']} · Bütünlük: Katalog SHA-256 doğrulandı · Başarı/Hata: {succ}/{fail}\n"
                    f"Geri alma: {b.get('rollback_tr') or 'Salt okunur / geri alınabilir'}"
                ),
            })
        self._bundled_skills = bundled_out
        self._skills_by_category = groups if groups and not self._skill_search_query.strip() else (
            self.skills.list_skills_by_category(search_query=self._skill_search_query, bundled=all_bundled))

        envp = self.skills.bundled.env_profile
        is_ver, _, ver_badge = envp.verification_status(["cachyos-kde-wayland"])
        self._env_summary = {
            "distro_name": envp.distro_name,
            "desktop_label": envp.desktop_label_tr,
            "pkg_manager": envp.pkg_manager_label_tr,
            "gpu_stack": envp.gpu_stack_label_tr,
            "audio_stack": envp.audio_stack_label_tr,
            "verified_on_current_os": is_ver,
            "verification_badge_tr": ver_badge,
            "catalog_version": self.skills.bundled.catalog_version,
        }

        desk_out: list[dict[str, Any]] = []
        for p in self.desktop_profiler.list_profiles(limit=50):
            sample_cnt = int(p.get("sample_count", int(p["success_count"]) + int(p["failure_count"])))
            min_s = int(p.get("min_samples", MIN_DESKTOP_PROFILE_SAMPLES))
            ready = bool(p.get("ready", sample_cnt >= min_s))
            method_lbl = METHOD_LABELS_TR.get(str(p["method_tier"]), str(p["method_tier"]))
            if ready:
                summary_tr = f"Tercih edilen yöntem: {method_lbl} · Başarı: {p['success_count']}/{sample_cnt}"
                badge_tr = f"~{round(float(p['ewma_latency_ms']))} ms"
            else:
                summary_tr = f"Yeterli ölçüm toplanıyor ({sample_cnt}/{min_s} ölçüm) · Henüz kesin hız profili belirlenmedi"
                badge_tr = "Öğrenme devam ediyor"
            desk_out.append({
                **p,
                "sample_count": sample_cnt,
                "min_samples": min_s,
                "ready": ready,
                "updated_tr": fmt_ts_tr(p["updated_at"]),
                "app_label_tr": _app_label_tr(p["app_id"]),
                "action_label_tr": _action_label_tr(str(p["app_id"]), str(p["action_kind"])),
                "method_label_tr": method_lbl,
                "summary_tr": summary_tr,
                "badge_tr": badge_tr,
                "confidence_pct": int(round(p["confidence"] * 100)),
                "scroll_text": f"{p['scroll_ticks_ema']:.1f} adım" if p["scroll_ticks_ema"] is not None else "—",
                "settling_text": f"{int(p['settling_ms_p90'])} ms" if p["settling_ms_p90"] is not None else "—",
                "technical_details_tr": (
                    f"Uygulama: {p['app_id']} · İşlem: {p['action_kind']} · Katman: {p['method_tier']}\n"
                    f"EWMA gecikme: {p['ewma_latency_ms']:.1f} ms · Ekran görüntüsü ort.: {p.get('screenshots_ema', 0.0):.2f} · "
                    f"Ölçüm: {sample_cnt}/{min_s} · Güven: %{int(round(p['confidence'] * 100))}"
                ),
            })
        self._desktop_profiles = desk_out

        guardian_out: list[dict[str, Any]] = []
        for g in self.guardian_profiler.list_profiles():
            m_label, unit = _METRIC_LABELS.get(str(g["metric_key"]), (str(g["metric_key"]), ""))
            w_label = workload_label_tr(str(g["workload_mode"]))
            sample_cnt = int(g["sample_count"])
            min_s = int(g.get("min_samples", MIN_GUARDIAN_BASELINE_SAMPLES))
            drift = bool(g["drift_flagged"])
            ready = bool(g.get("ready", sample_cnt >= min_s and not drift))

            if drift:
                normal_tr = "Yalnız bu profil duraklatıldı (genel öğrenme etkin)"
                status_tone = "warning"
                med_val = float(g["median_val"])
                anch_val = float(g["frozen_anchor_val"])
                rem_s = float(g.get("cooldown_remaining_s") or 0.0)
                rem_h = max(1, int(round(rem_s / 3600.0))) if rem_s > 0 else 0
                drift_reason = str(g.get("drift_reason_tr") or "").strip()
                cause_txt = (
                    drift_reason
                    if drift_reason
                    else f"{w_label} modunda {m_label.lower()} ölçümü ~{anch_val:.1f}{unit} temelinden ~{med_val:.1f}{unit} düzeyine sürekli yükseldi."
                )
                resume_txt = (
                    f"Yaklaşık {rem_h} saat sonra otomatik yeniden değerlendirilir veya bu profili tekil sıfırlayarak hemen devam ettirebilirsiniz."
                    if rem_h > 0
                    else "Bir sonraki temiz ölçümde otomatik yeniden değerlendirilir veya bu profili tekil sıfırlayarak hemen devam ettirebilirsiniz."
                )
                progress_tr = f"{cause_txt} {resume_txt} ({sample_cnt} ölçüm · {fmt_ts_tr(g['updated_at'])})"
            elif not ready:
                normal_tr = "Öğrenme devam ediyor"
                status_tone = "muted"
                progress_tr = f"Yeterli ölçüm toplanıyor ({sample_cnt}/{min_s} ölçüm) · Henüz normal davranış sonucu üretilmedi · Son ölçüm: {fmt_ts_tr(g['updated_at'])}"
            else:
                normal_tr = f"Normal aralık: ~{float(g['median_val']):.1f} {unit}".strip()
                status_tone = "success"
                progress_tr = f"{sample_cnt} ölçümle öğrenildi · Son güncelleme: {fmt_ts_tr(g['updated_at'])}"

            ceil = g.get("critical_ceiling")
            ceil_txt = f" · Değişmez kritik tavan: {ceil}{unit}" if ceil is not None else ""
            guardian_out.append({
                **g,
                "min_samples": min_s,
                "ready": ready,
                "status_tone": status_tone,
                "updated_tr": fmt_ts_tr(g["updated_at"]),
                "metric_label_tr": m_label,
                "workload_label_tr": w_label,
                "normal_summary_tr": normal_tr,
                "progress_tr": progress_tr,
                "technical_details_tr": (
                    f"Metrik: {g['metric_key']} ({g['workload_mode']}) · Medyan: {float(g['median_val']):.1f} · "
                    f"MAD: {float(g['mad_val']):.2f} · Temiz çapa: {float(g['frozen_anchor_val']):.1f}{ceil_txt}\n"
                    f"Ölçüm: {sample_cnt}/{min_s} · Güncelleme: {fmt_ts_tr(g['updated_at'])}"
                ),
            })
        self._guardian_profiles = guardian_out

        self._proposals = [
            present_proposal(pr)
            for pr in self.proposals.list_proposals()
        ]

        measurable_raw = self.store.compute_measurable_impact()
        self._measurable_stats = present_measurable_stats(measurable_raw, stale_raw, self._counts)
        self._stale_lessons = list(self._measurable_stats.get("stale_lessons") or [])

    def _refresh_status(self) -> None:
        """Whether learning and research may run now, and why not."""
        self._settings = self.store.get_settings()
        raw_runs = self.researcher.list_runs(limit=120)
        real_runs, guard_events = partition_and_coalesce_research_runs(raw_runs)
        self._research_runs = real_runs
        self._research_guard_events = guard_events

        quota_now = self._read_current_quota_pct()
        active_wl, cpu_now, ram_now = self._sample_live_system()
        self._learning_runtime = self._evaluate_learning_runtime(
            active_wl=active_wl,
            cpu_now=cpu_now,
            ram_now=ram_now,
        )
        res_prefs = self._read_resource_prefs()
        res_prefs["guardianAlwaysActive"] = True
        res_prefs["guardianNoteTr"] = str(self._learning_runtime.get("guardian_note_tr") or "")
        res_prefs["memAvailablePct"] = self._learning_runtime.get("mem_available_pct")
        res_prefs["cpuPct"] = self._learning_runtime.get("cpu_pct")
        res_prefs["gaming"] = bool(self._learning_runtime.get("gaming"))
        self._learning_resource_prefs = res_prefs

        self._research_status = build_research_status_summary(
            settings=self._settings,
            real_runs=self._research_runs,
            guard_events=self._research_guard_events,
            busy=self._research_busy,
            quota_now=quota_now,
            active_workload=active_wl,
            weekly_completed_count=self.researcher.weekly_completed_count(),
            daily_quota_used_pct=self.researcher.daily_quota_used_pct(),
            cpu_pct=cpu_now,
            ram_pct=ram_now,
            last_refreshed_tr=self._last_refreshed_tr,
        )
        self._observation_summary = self._observation.summarize()

    def _read_current_quota_pct(self) -> float | None:
        if callable(self._quota_pct_getter):
            try:
                val = self._quota_pct_getter()
                return float(val) if val is not None else None
            except Exception:
                return None
        return None

    def _set_status(self, msg: str, tone: str = "success") -> None:
        self._status_message = msg
        self._status_tone = tone
        self.statusMessageChanged.emit()

    # ---- Properties ----

    @Property("QVariantMap", notify=changed)
    def settings(self) -> dict[str, Any]:
        return dict(self._settings)

    @Property("QVariantMap", notify=changed)
    def counts(self) -> dict[str, Any]:
        return dict(self._counts)

    @Property("QVariantMap", notify=changed)
    def impactMetrics(self) -> dict[str, Any]:
        self._ensure_hydrated()
        return dict(self._impact_metrics)

    @Property("QVariantMap", notify=changed)
    def measurableStats(self) -> dict[str, Any]:
        self._ensure_hydrated()
        return dict(self._measurable_stats)

    @Property("QVariantList", notify=changed)
    def staleLessons(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._stale_lessons)

    @Property("QVariantList", notify=changed)
    def comparisonRows(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._measurable_stats.get("comparisons") or [])

    @Property("QVariantList", notify=changed)
    def episodes(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._episodes)

    @Property("QVariantList", notify=changed)
    def recentLessons(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._recent_lessons)

    @Property("QVariantList", notify=lessonsChanged)
    def lessons(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._lessons)

    @Property("QVariantList", constant=True)
    def builtinMethods(self) -> list[dict[str, Any]]:
        """What Yaver came with, step by step. It is read from the package every time and never written among what was learned here."""
        return [{"slug": m["slug"], "title": m["title_tr"], "what": m["description_tr"], "group": m["category_tr"], "steps": list(m.get("steps") or []),
                 "check": " · ".join(m.get("verification") or []), "tested": m["verification_badge_tr"]}
                for m in self.skills.bundled.list_adapted()]

    @Property("QVariantList", notify=skillsChanged)
    def skillsList(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._skills)

    @Property("QVariantList", notify=skillsChanged)
    def bundledSkillsList(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._bundled_skills)

    @Property("QVariantList", notify=skillsChanged)
    def learnedSkillsList(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._learned_skills)

    @Property("QVariantList", notify=changed)
    def skillCategories(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._skill_categories)

    @Property("QVariantMap", notify=changed)
    def environmentSummary(self) -> dict[str, Any]:
        self._ensure_hydrated()
        return dict(self._env_summary)

    @Property(str, notify=changed)
    def skillCategoryFilter(self) -> str:
        return self._skill_category_filter

    @Property(str, notify=changed)
    def skillSearchQuery(self) -> str:
        return self._skill_search_query

    @Property("QVariantList", notify=changed)
    def desktopProfiles(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._desktop_profiles)

    @Property("QVariantList", notify=changed)
    def guardianProfiles(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._guardian_profiles)

    @Property("QVariantList", notify=changed)
    def proposalsList(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._proposals)

    @Property("QVariantList", notify=changed)
    def researchRuns(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._research_runs)

    @Property("QVariantList", notify=changed)
    def researchGuardEvents(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._research_guard_events)

    @Property("QVariantMap", notify=changed)
    def researchStatus(self) -> dict[str, Any]:
        self._ensure_hydrated()
        return dict(self._research_status)

    @Property("QVariantMap", notify=changed)
    def observationSummary(self) -> dict[str, Any]:
        self._ensure_hydrated()
        return dict(self._observation_summary)

    @Property("QVariantMap", notify=researchProgressChanged)
    def researchProgress(self) -> dict[str, Any]:
        return dict(self._research_progress)

    @Property(bool, notify=changed)
    def researchBusy(self) -> bool:
        return bool(self._research_busy)

    @Property(str, notify=statusMessageChanged)
    def statusMessage(self) -> str:
        return self._status_message

    @Property(str, notify=statusMessageChanged)
    def statusTone(self) -> str:
        return self._status_tone

    @Property(str, notify=changed)
    def lessonFilter(self) -> str:
        return self._lesson_filter

    @Property(str, notify=changed)
    def learningState(self) -> str:
        self._ensure_hydrated()
        return str(self._learning_runtime.get("state") or "active")

    @Property(str, notify=changed)
    def learningStateLabelTr(self) -> str:
        self._ensure_hydrated()
        return str(self._learning_runtime.get("state_label_tr") or "Etkin")

    @Property(str, notify=changed)
    def learningPauseReasonTr(self) -> str:
        self._ensure_hydrated()
        return str(self._learning_runtime.get("pause_reason_tr") or "")

    @Property(bool, notify=changed)
    def learningAutoEnabled(self) -> bool:
        self._ensure_hydrated()
        return bool(self._learning_resource_prefs.get("learningAutoEnabled", True))

    @Property(bool, notify=changed)
    def learningManualPaused(self) -> bool:
        self._ensure_hydrated()
        return bool(self._learning_resource_prefs.get("learningManualPaused", False))

    @Property("QVariantMap", notify=changed)
    def learningResourcePrefs(self) -> dict[str, Any]:
        self._ensure_hydrated()
        prefs = dict(self._learning_resource_prefs)
        prefs.update({ui: prefs[pref] for ui, pref in _UI_TO_PREF_KEY.items() if pref in prefs})
        return prefs

    @Property("QVariantMap", notify=changed)
    def learningTrendSummary(self) -> dict[str, Any]:
        self._ensure_hydrated()
        return dict(self._learning_trend_summary)

    @Property("QVariantList", notify=skillsChanged)
    def skillsByCategory(self) -> list[dict[str, Any]]:
        self._ensure_hydrated()
        return list(self._skills_by_category)

    # ---- Auto-Resume & Research Runner ----

    def _start_research_thread(
        self,
        *,
        force_manual: bool,
        trigger_mode: str,
        allow_network: bool = True,
        auto_resumed: bool = False,
        workload_mode: str | None = None,
        cpu_pct: float | None = None,
        ram_pct: float | None = None,
    ) -> bool:
        if self._research_busy or self._closed:
            return False
        self._research_busy = True
        self._research_progress = {
            "running": True,
            "stage_index": 1,
            "stage_total": 4,
            "percent": 15,
            "stage_tr": (
                "Duraklatma nedeni kalktı; otonom araştırma otomatik olarak devam ediyor…"
                if auto_resumed
                else "Sistem durumu, iş yükü ve kota korumaları denetleniyor…"
            ),
            "topic_title_tr": "",
            "sources": [],
            "blocker_tr": "",
            "blocker_tone": "",
            "outcome_tr": "",
            "auto_resumed": auto_resumed,
        }
        self._cache_refresh()
        self.changed.emit()
        self.researchProgressChanged.emit()
        quota_now = self._read_current_quota_pct()

        def _emit_prog(payload: dict[str, Any]) -> None:
            if not self._closed:
                self._researchProgressUpdated.emit({**payload, "auto_resumed": auto_resumed})

        def _worker() -> None:
            try:
                res = self.researcher.run_cycle(
                    provider="local_only",
                    uses_model=False,
                    remaining_quota_pct=quota_now,
                    allow_network=allow_network,
                    gui_open=True,
                    trigger_mode=trigger_mode,
                    workload_mode=workload_mode,
                    cpu_pct=cpu_pct,
                    ram_pct=ram_pct,
                    force_manual=force_manual,
                    # Do NOT spam guard rows on manual UI clicks or automatic UI resume checks!
                    record_blocked=False,
                    on_progress=_emit_prog,
                )
            except Exception as exc:
                err_tr = humanize_error(exc, fallback="Araştırma tamamlanamadı.")
                _emit_prog({
                    "running": False,
                    "stage_index": 0,
                    "stage_total": 4,
                    "percent": 0,
                    "stage_tr": "Araştırma tamamlanamadı",
                    "topic_title_tr": "",
                    "sources": [],
                    "blocker_tr": err_tr,
                    "blocker_tone": "danger",
                    "outcome_tr": "",
                })
                res = {"ok": False, "reason_tr": err_tr}
            if not self._closed:
                self._researchDone.emit({**res, "_auto_resumed": auto_resumed})

        threading.Thread(target=_worker, daemon=True, name="jarvis-learning-research").start()
        return True

    def check_and_auto_resume(
        self,
        *,
        trigger_mode: str = "gui_auto_resume",
        allow_network: bool | None = None,
    ) -> bool:
        """Automatically resume due autonomous research when pause conditions (game/load) clear."""
        if self._research_busy or self._closed:
            return False
        if not bool(self._learning_runtime.get("allowed", True)):
            return False
        cfg = self.store.get_settings()
        if not cfg.get("enabled") or not cfg.get("self_improvement_research"):
            return False
        if str(cfg.get("research_frequency") or "weekly") == "manual":
            return False
        quota_now = self._read_current_quota_pct()
        wl, cpu_now, ram_now = self._sample_live_system()
        gate = self.researcher.check_preconditions(
            provider="local_only",
            uses_model=False,
            remaining_quota_pct=quota_now,
            gui_open=True,
            workload_mode=wl,
            cpu_pct=cpu_now,
            ram_pct=ram_now,
            force_manual=False,
        )
        if not gate.get("allowed"):
            return False
        if self.researcher._pick_next_topic() is None:
            return False
        use_net = desktop_side_effects_allowed() if allow_network is None else bool(allow_network)
        started = self._start_research_thread(
            force_manual=False,
            trigger_mode=trigger_mode,
            allow_network=use_net,
            auto_resumed=True,
            workload_mode=wl,
            cpu_pct=cpu_now,
            ram_pct=ram_now,
        )
        if started:
            self._set_status("Duraklatma nedeni ortadan kalktı; otonom araştırma otomatik olarak devam ediyor…", "success")
        return started

    def _clear_stale_progress_blocker(self) -> None:
        if self._research_busy:
            return
        if self._research_progress.get("blocker_tr") and not self._research_status.get("blocker_tr"):
            self._research_progress = _empty_progress()
            self.researchProgressChanged.emit()

    def _on_auto_resume_tick(self) -> None:
        if self._closed or self._research_busy:
            return
        # Always refresh live workload status cleanly (zero DB writes)
        prev_state = str(self._research_status.get("current_state_tr") or "")
        prev_blocker = str(self._research_status.get("blocker_tr") or "")
        if self._shown:
            self._cache_refresh()
        else:
            self._refresh_status()
        self._clear_stale_progress_blocker()
        if (
            str(self._research_status.get("current_state_tr") or "") != prev_state
            or str(self._research_status.get("blocker_tr") or "") != prev_blocker
        ):
            self.changed.emit()
        # In real desktop sessions (never uninvited in unit tests), run due idle learning maintenance
        # (0 LLM quota) and auto-resume due research as soon as pause clears — NEVER when manually off/paused!
        if desktop_side_effects_allowed() and bool(self._learning_runtime.get("allowed", True)):
            if self._settings.get("auto_maintenance_enabled", True) and self.maintenance.due_cadences():
                try:
                    m_res = self.maintenance.run_maintenance(cadence="auto", force=False)
                    if m_res.get("status") == "completed":
                        self._cache_refresh()
                        self.changed.emit()
                except Exception:
                    pass
            if self._settings.get("auto_maintenance_enabled", True) and not (self._sweeper and self._sweeper.is_alive()):
                from ..retention import RecordArchive
                archive = RecordArchive(self.store.learning_dir.parent)
                if archive.due():  # once a day, off the window's thread
                    self._sweeper = threading.Thread(target=archive.due_sweep, name="record-sweep", daemon=True)
                    self._sweeper.start()
            if self._settings.get("self_improvement_research"):
                self.check_and_auto_resume(trigger_mode="gui_auto_resume", allow_network=True)

    # ---- Slots ----

    @Slot()
    def refresh(self) -> None:
        self._cache_refresh()
        self._clear_stale_progress_blocker()
        self._sync_auto_resume_timer()
        self.changed.emit()

    @Slot()
    def refreshFromUser(self) -> None:
        """Explicit user click on 'Yenile': updates live status, gives immediate feedback, and resumes if unblocked."""
        self._last_refreshed_tr = datetime.now().strftime("%H:%M:%S")
        self._cache_refresh()
        self._clear_stale_progress_blocker()
        self._sync_auto_resume_timer()
        self.changed.emit()

        if self._research_busy:
            self._set_status(f"Güncellendi ({self._last_refreshed_tr}) · Otonom araştırma şu an devam ediyor…", "success")
            return

        # If autonomous research is due and pause condition has cleared, resume immediately!
        if desktop_side_effects_allowed() and self.check_and_auto_resume(trigger_mode="user_refresh_resume", allow_network=True):
            return

        cur_state = str(self._research_status.get("current_state_tr") or "Güncel")
        tone = str(self._research_status.get("current_state_tone") or "success")
        badge_tone = "warning" if tone == "warning" else "success"
        self._set_status(f"Güncellendi ({self._last_refreshed_tr}) · Araştırma durumu: {cur_state}", badge_tone)

    @Slot(str, bool)
    def setSettingBool(self, key: str, value: bool) -> None:
        if key in _STORE_TO_PREF_KEY:
            self._write_resource_prefs({_STORE_TO_PREF_KEY[key]: bool(value)})
        else:
            self.store.update_settings(**{key: bool(value)})
        self._cache_refresh()
        self._sync_auto_resume_timer()
        self.changed.emit()
        self._set_status("Öğrenme ayarı güncellendi.", "success")
        if key == "self_improvement_research" and value and desktop_side_effects_allowed():
            self.check_and_auto_resume(trigger_mode="enabled_resume", allow_network=True)

    @Slot(bool)
    def setLearningAutoEnabled(self, enabled: bool) -> None:
        flag = bool(enabled)
        self._write_resource_prefs({"learningAutoEnabled": flag})
        self._cache_refresh()
        self._sync_auto_resume_timer()
        self.changed.emit()
        self._set_status(
            "Otomatik öğrenme etkinleştirildi."
            if flag
            else "Otomatik öğrenme kapatıldı. Zorunlu Muhafız güvenlik izlemesi etkin kalmaya devam eder.",
            "success",
        )

    @Slot()
    @Slot(str)
    def pauseLearningManually(self, reason: str = "") -> None:
        clean_reason = str(reason or "").strip()[:160]
        self._write_resource_prefs({
            "learningManualPaused": True,
            "learningManualPauseReason": clean_reason,
        })
        self._cache_refresh()
        self._sync_auto_resume_timer()
        self.changed.emit()
        self._set_status(
            "Öğrenme elle duraklatıldı; siz devam ettirene kadar kendiliğinden açılmaz. Muhafız güvenliği etkin kalır.",
            "warning",
        )

    @Slot()
    def resumeLearningManually(self) -> None:
        self._write_resource_prefs({
            "learningManualPaused": False,
            "learningManualPauseReason": "",
        })
        self._cache_refresh()
        self._sync_auto_resume_timer()
        self.changed.emit()
        if not self.learningAutoEnabled:
            self._set_status(
                "Geçici duraklatma kaldırıldı; otomatik öğrenme ana anahtarı kapalı olduğu için etkinleşmedi.",
                "warning",
            )
        elif self.learningState == "auto_paused":
            self._set_status(
                f"Elle duraklatma kaldırıldı; şu an kaynak/oyun koruması nedeniyle beklemede ({self.learningPauseReasonTr}).",
                "warning",
            )
        else:
            self._set_status("Öğrenme yeniden etkinleştirildi.", "success")

    @Slot(str, "QVariant")
    def updateLearningPerfSetting(self, key: str, value: Any) -> None:
        k = str(key or "").strip()
        k = _UI_TO_PREF_KEY.get(k, k)
        if not k:
            return
        if k in _LEARNING_PREF_KEYS or k in _STORE_TO_PREF_KEY:
            self._write_resource_prefs({k: value})
        elif k in self._settings:
            self.store.update_settings(**{k: value})
        else:
            self._set_status("Bu öğrenme ayarı tanınmadığı için kaydedilmedi.", "warning")
            return
        self._cache_refresh()
        self._sync_auto_resume_timer()
        self.changed.emit()
        self._set_status("Öğrenme ve kaynak ayarı güncellendi.", "success")

    @Slot(str, bool)
    def protectLesson(self, lesson_id: str, protected: bool) -> None:
        ok = self.store.set_lesson_protected(str(lesson_id), bool(protected))
        self._cache_refresh()
        self.changed.emit()
        if ok:
            self._set_status(
                "Ders korumaya alındı; otomatik temizlik ve kalıcı silmeden korunur."
                if protected
                else "Ders koruması kaldırıldı.",
                "success",
            )
        else:
            self._set_status("Ders koruması güncellenemedi.", "warning")

    @Slot(str, bool)
    def pinLesson(self, lesson_id: str, pinned: bool) -> None:
        self.togglePinLesson(lesson_id, pinned)

    @Slot(str)
    def archiveLesson(self, lesson_id: str) -> None:
        ok = self.store.set_lesson_state(str(lesson_id), status="archived")
        self._cache_refresh()
        self.changed.emit()
        if ok:
            self._set_status(
                "Ders geçici arşive alındı; istediğinizde yeniden etkinleştirebilirsiniz.",
                "success",
            )
        else:
            self._set_status("Zorunlu temel beceri veya geçersiz kayıt arşivlenemez.", "warning")

    @Slot(str, result="QVariantMap")
    def permanentlyDeleteLesson(self, lesson_id: str) -> dict[str, Any]:
        res = self.store.permanently_delete_lesson(str(lesson_id))
        self._cache_refresh()
        self.changed.emit()
        if res.get("ok"):
            self._set_status(
                str(res.get("backup_status_tr") or "Ders kalıcı olarak silindi."),
                "success",
            )
        else:
            self._set_status(
                str(res.get("reason_tr") or "Ders kalıcı olarak silinemedi."),
                "warning" if res.get("blocked") else "error",
            )
        return dict(res)

    @Slot(str, int)
    def setSettingInt(self, key: str, value: int) -> None:
        self.store.update_settings(**{key: int(value)})
        self._cache_refresh()
        self._sync_auto_resume_timer()
        self.changed.emit()
        self._set_status("Araştırma sınırı güncellendi.", "success")

    @Slot(str, str)
    def setSettingStr(self, key: str, value: str) -> None:
        self.store.update_settings(**{key: str(value)})
        self._cache_refresh()
        self._sync_auto_resume_timer()
        self.changed.emit()
        self._set_status("Araştırma tercihi güncellendi.", "success")

    @Slot(str)
    def setSearchQuery(self, query: str) -> None:
        self._search_query = str(query or "")
        self._cache_refresh()
        self.changed.emit()

    @Slot(str)
    def setLessonFilter(self, filt: str) -> None:
        self._lesson_filter = str(filt or "all")
        self._cache_refresh()
        self.changed.emit()

    @Slot(str, bool)
    def togglePinLesson(self, lesson_id: str, pinned: bool) -> None:
        if self.store.set_lesson_state(lesson_id, pinned=bool(pinned)):
            self._cache_refresh()
            self.changed.emit()
            self._set_status(
                "Ders sabitlendi; zamanla unutulmayacak." if pinned else "Ders sabitlemesi kaldırıldı.",
                "success",
            )

    @Slot(str, bool)
    def setLessonEnabled(self, lesson_id: str, enabled: bool) -> None:
        self.toggleLessonEnabled(lesson_id, enabled)

    @Slot(str, bool)
    def toggleLessonEnabled(self, lesson_id: str, enabled: bool) -> None:
        ok = self.store.set_lesson_enabled(lesson_id, bool(enabled))
        self._cache_refresh()
        self.changed.emit()
        if ok:
            self._set_status(
                "Ders etkinleştirildi." if enabled else "Ders devre dışı bırakıldı (silinmedi; istediğinizde tekrar açabilirsiniz).",
                "success",
            )
        else:
            self._set_status("Güvenlik filtresine takılan ders etkinleştirilemez.", "error")

    @Slot(str, str, str)
    def editLesson(self, lesson_id: str, title: str, body: str) -> None:
        res = self.store.update_lesson_text(lesson_id, title_tr=title, lesson_tr=body)
        self._cache_refresh()
        self.changed.emit()
        if res.get("ok"):
            self._set_status("Ders güncellendi.", "success")
        else:
            self._set_status(str(res.get("reason") or "Ders güncellenemedi."), "error")

    @Slot()
    def cleanupStaleLessons(self) -> None:
        res = self.store.cleanup_stale_lessons()
        self._cache_refresh()
        self.changed.emit()
        if res.get("ok"):
            self._set_status(
                str(res.get("summary_tr") or "Kullanılmayan ve eskiyen dersler temizlendi."),
                "success",
            )
        else:
            self._set_status(str(res.get("reason") or "Eskiyen ders temizliği tamamlanamadı."), "error")

    @Slot(str, str)
    def setLessonStatus(self, lesson_id: str, status: str) -> None:
        ok = self.store.set_lesson_state(lesson_id, status=status)
        self._cache_refresh()
        self.changed.emit()
        if ok:
            self._set_status("Ders etkinleştirildi." if status == "active" else "Ders durumu güncellendi.", "success")
        else:
            self._set_status("Güvenlik filtresine takılan veya geçersiz ders etkinleştirilemez.", "error")

    @Slot(str)
    def deleteLesson(self, lesson_id: str) -> None:
        if self.store.delete_lesson(lesson_id):
            self._cache_refresh()
            self.changed.emit()
            self._set_status("Ders kalıcı olarak silindi ve kendiliğinden geri gelmesi engellendi.", "success")

    @Slot(str)
    def deleteEpisode(self, episode_id: str) -> None:
        if self.store.delete_episode(episode_id):
            self._cache_refresh()
            self.changed.emit()
            self._set_status("Görev deneyimi kaydı silindi.", "success")

    @Slot(str)
    def deleteResearchRun(self, run_id: str) -> None:
        if self.researcher.delete_run(run_id):
            self._cache_refresh()
            self.changed.emit()
            self._set_status("Araştırma kaydı silindi.", "success")

    @Slot(str)
    def deleteResearchRunsCsv(self, ids_csv: str) -> None:
        ids = [x.strip() for x in str(ids_csv or "").split(",") if x.strip()]
        deleted = self.researcher.delete_runs(ids)
        if deleted > 0:
            self._cache_refresh()
            self.changed.emit()
            self._set_status(
                f"{deleted} koruma kaydı silindi." if deleted > 1 else "Kayıt silindi.",
                "success",
            )

    @Slot(str)
    def clearResearchHistory(self, scope: str = "all") -> None:
        sc = str(scope or "all").strip().lower()
        deleted = self.researcher.clear_runs(scope=sc)
        self._cache_refresh()
        self.changed.emit()
        if deleted <= 0:
            self._set_status("Temizlenecek kayıt bulunamadı.", "success")
        elif sc == "guard":
            self._set_status(f"Koruma ve duraklatma kayıtları temizlendi ({deleted} kayıt).", "success")
        elif sc == "research":
            self._set_status(f"Gerçek araştırma geçmişi temizlendi ({deleted} kayıt). Öğrenilen dersler korundu.", "success")
        else:
            self._set_status(f"Tüm araştırma geçmişi temizlendi ({deleted} kayıt). Öğrenilen dersler korundu.", "success")

    def _skill_display_title(self, slug: str) -> str:
        for sk in (*self._learned_skills, *self._bundled_skills):
            if sk.get("slug") == slug and sk.get("title_tr"):
                return str(sk["title_tr"])
        return "Beceri"

    @Slot(str)
    def setSkillCategoryFilter(self, category: str) -> None:
        self._skill_category_filter = str(category or "all").strip().lower() or "all"
        self._cache_refresh()
        self.changed.emit()

    @Slot(str)
    def setSkillSearchQuery(self, query: str) -> None:
        self._skill_search_query = str(query or "")[:120]
        self._cache_refresh()
        self.changed.emit()

    @Slot(str)
    def resetBundledSkill(self, slug: str) -> None:
        title = self._skill_display_title(slug)
        res = self.skills.reset_bundled_skill(slug)
        self._cache_refresh()
        self.changed.emit()
        if res.get("ok"):
            self._set_status(f"«{title}» becerisi varsayılan hazır sürümüne döndürüldü.", "success")
        else:
            self._set_status(str(res.get("reason") or "Hazır beceri sıfırlanamadı."), "error")

    @Slot(str)
    def approveSkill(self, slug: str) -> None:
        title = self._skill_display_title(slug)
        res = self.skills.approve_skill(slug)
        self._cache_refresh()
        self.changed.emit()
        if res.get("ok"):
            self._set_status(f"«{title}» becerisi onaylandı ve etkinleştirildi.", "success")
        else:
            self._set_status(str(res.get("reason") or "Beceri onaylanamadı."), "error")

    @Slot(str, bool)
    def setSkillEnabled(self, slug: str, enabled: bool) -> None:
        if self.skills.is_mandatory_core_slug(slug) and not enabled:
            self._set_status("Zorunlu temel beceriler devre dışı bırakılamaz.", "warning")
            return
        ok = self.skills.set_skill_enabled(slug, bool(enabled))
        self._cache_refresh()
        self.changed.emit()
        if ok:
            self._set_status("Beceri açıldı." if enabled else "Beceri kapatıldı.", "success")
        else:
            self._set_status("Beceri dosyası bütünlük doğrulamasından geçemedi.", "error")

    @Slot(str)
    def deleteSkill(self, slug: str) -> None:
        if self.skills.is_mandatory_core_slug(slug):
            self._set_status("Zorunlu temel beceriler silinemez.", "warning")
            return
        title = self._skill_display_title(slug)
        if self.skills.delete_skill(slug):
            self._cache_refresh()
            self.changed.emit()
            self._set_status(f"«{title}» becerisi kalıcı olarak kaldırıldı.", "success")

    # ---- Selective clean-up (2026-12-13): preview with reasons -> backup -> reversible archive ----
    @Property("QVariantMap", notify=changed)
    def cleanupPreview(self) -> dict:
        return getattr(self, "_cleanup_preview", {}) or {}

    @Slot()
    def previewCleanup(self) -> None:
        from .cleanup import plan_episode_corrections, plan_lesson_cleanup
        lessons = plan_lesson_cleanup(self.store.lesson_rows())
        episodes = plan_episode_corrections(self.store.list_episodes(limit=200))
        self._cleanup_preview = {
            "lessons": lessons,
            "episodes": episodes,
            "lessonCount": len(lessons),
            "episodeCount": len(episodes),
        }
        self.changed.emit()
        self._set_status(
            f"Önizleme: {len(lessons)} ders arşivlenecek, {len(episodes)} yanlış başarı kaydı düzeltilecek. "
            "Hiçbir şey silinmez; uygulamadan önce yedek alınır.", "info")

    @Slot()
    def applyCleanup(self) -> None:
        plan = self.cleanupPreview
        if not plan:
            self._set_status("Önce temizlik önizlemesini aç.", "warning")
            return
        try:
            dest = self.store.backup("before-cleanup")
        except (OSError, sqlite3.Error):
            self._set_status("Yedek alınamadı; hiçbir kayıt değiştirilmedi.", "error")
            return
        n_les = self.store.set_lessons_status([x["id"] for x in plan.get("lessons", [])], "archived")
        n_ep = self.store.mark_episodes_corrected([x["id"] for x in plan.get("episodes", [])])
        self._cleanup_preview = {}
        self._cache_refresh()
        self.changed.emit()
        self._set_status(f"{n_les} ders arşivlendi, {n_ep} kayıt düzeltildi. Yedek: {dest.name}", "success")

    @Slot(str, str)
    def setCategoryStatus(self, kind: str, status: str) -> None:
        """Category reset: archive (or re-activate) every non-pinned lesson of one kind."""
        if status not in ("archived", "active"):
            return
        rows = [r for r in self.store.lesson_rows()
                if r.get("kind") == kind and not r.get("pinned") and r.get("status") != "quarantined"]
        if status == "archived":
            try:
                self.store.backup(f"before-{kind}")
            except (OSError, sqlite3.Error):
                self._set_status("Yedek alınamadı; hiçbir kayıt değiştirilmedi.", "error")
                return
        n = self.store.set_lessons_status([r["id"] for r in rows if r.get("status") != status], status)
        self._cache_refresh()
        self.changed.emit()
        from .cleanup import CATEGORY_LABELS
        label = CATEGORY_LABELS.get(kind, kind)
        self._set_status(f"{label}: {n} ders {'arşivlendi' if status == 'archived' else 'yeniden etkinleştirildi'}.", "success")

    @Slot()
    def archiveAllLessons(self) -> None:
        """Bulk reset: every non-pinned lesson is archived (pinned and research findings stay)."""
        try:
            dest = self.store.backup("before-bulk-reset")
        except (OSError, sqlite3.Error):
            self._set_status("Yedek alınamadı; hiçbir kayıt değiştirilmedi.", "error")
            return
        ids = [r["id"] for r in self.store.lesson_rows()
               if not r.get("pinned") and r.get("kind") != "research_finding"
               and r.get("status") not in ("archived", "quarantined")]
        n = self.store.set_lessons_status(ids, "archived")
        self._cache_refresh()
        self.changed.emit()
        self._set_status(f"{n} ders arşivlendi (sabitlenenler ve araştırma bulguları korundu). Yedek: {dest.name}", "success")

    @Slot()
    def resetDesktopProfiles(self) -> None:
        # Archive the old measurements first: a reset is a new baseline, not data loss (2026-12-13).
        try:
            self.store.backup("before-profile-reset")
        except (OSError, sqlite3.Error):
            self._set_status("Yedek alınamadı; hız profilleri sıfırlanmadı.", "error")
            return
        self.desktop_profiler.reset_profiles()
        self._cache_refresh()
        self.changed.emit()
        self._set_status("Uygulama hız profilleri sıfırlandı.", "success")

    @Property("QVariantMap", notify=changed)
    def maintenanceSummary(self) -> dict:
        self._ensure_hydrated()
        return dict(self._maintenance_summary)

    @Slot()
    @Slot(str)
    def runMaintenanceNow(self, cadence: str = "auto") -> None:
        res = self.maintenance.run_maintenance(cadence=str(cadence or "auto"), force=True)
        self._cache_refresh()
        self.changed.emit()
        self._set_status(str(res.get("summary_tr") or "Öğrenme bakımı tamamlandı."), "success" if res.get("ok") else "error")

    @Slot(result="QVariantMap")
    def undoLastMaintenance(self) -> dict[str, Any]:
        res = self.maintenance.undo_last_maintenance()
        self._cache_refresh()
        self.changed.emit()
        self._set_status(
            str(res.get("summary_tr") or "Son bakım geri alındı."),
            "success" if res.get("ok") else "warning",
        )
        return dict(res)

    @Slot(str)
    def restoreLearningBackup(self, filename: str) -> None:
        res = self.store.restore_backup(filename)
        self._cache_refresh()
        self.changed.emit()
        if res.get("ok"):
            self._set_status(
                f"Yedek geri yüklendi: {res.get('restored')} (önceki durum korundu: {res.get('safety_backup')}).",
                "success",
            )
        else:
            self._set_status(str(res.get("reason") or "Yedek geri yüklenemedi."), "error")

    @Slot(str)
    def reactivateLesson(self, lesson_id: str) -> None:
        ok = self.store.set_lesson_state(str(lesson_id), status="active")
        self._cache_refresh()
        self.changed.emit()
        self._set_status(
            "Arşivlenen ders yeniden etkinleştirildi." if ok else "Ders yeniden etkinleştirilemedi.",
            "success" if ok else "warning",
        )

    @Slot(str, str)
    def resetSingleGuardianProfile(self, workload_mode: str, metric_key: str) -> None:
        try:
            self.store.backup("before-single-guardian-profile-reset")
        except (OSError, sqlite3.Error):
            self._set_status("Yedek alınamadı; profil sıfırlanmadı.", "error")
            return
        ok = self.guardian_profiler.reset_single_profile(workload_mode, metric_key)
        self._cache_refresh()
        self.changed.emit()
        if ok:
            m_label, _ = _METRIC_LABELS.get(str(metric_key), (str(metric_key), ""))
            w_label = workload_label_tr(str(workload_mode))
            self._set_status(
                f"«{w_label} · {m_label}» profili sıfırlandı; yeni ölçümlerle öğrenmeye devam edecek.",
                "success",
            )
        else:
            self._set_status("Sıfırlanacak eşleşen donanım profili bulunamadı.", "warning")

    @Slot()
    def resetGuardianProfiles(self) -> None:
        try:
            self.store.backup("before-guardian-profile-reset")
        except (OSError, sqlite3.Error):
            self._set_status("Yedek alınamadı; normal davranış profilleri sıfırlanmadı.", "error")
            return
        self.guardian_profiler.reset_profiles()
        self._cache_refresh()
        self.changed.emit()
        self._set_status("Sistemin normal davranış profilleri sıfırlandı.", "success")

    @Slot(str, str)
    def actOnProposal(self, proposal_id: str, action: str) -> None:
        props = {p["id"]: p for p in self.proposals.list_proposals()}
        pr = props.get(str(proposal_id)) or {}
        is_real_worktree = bool((pr.get("test_report") or {}).get("isolated_worktree"))
        res = self.proposals.transition_proposal(
            proposal_id,
            action,
            owner_physical_confirmed=(action == "approve_apply"),
            apply_to_disk=is_real_worktree and action in ("approve_apply", "rollback"),
        )
        self._cache_refresh()
        self.changed.emit()
        if res.get("ok"):
            st = str(res.get("status") or "")
            if st == "applied":
                self._set_status("Geliştirme önerisi onaylandı ve uygulandı.", "success")
            elif st == "rejected":
                self._set_status("Geliştirme önerisi reddedildi.", "success")
            elif st == "rolled_back":
                self._set_status("Uygulanan değişiklik önceki sürüme geri alındı.", "success")
            else:
                self._set_status(f"Öneri durumu güncellendi: {proposal_status_tr(st)}.", "success")
        else:
            self._set_status(
                humanize_error(res.get("reason"), fallback="Geliştirme önerisi işlemi uygulanamadı."),
                "error",
            )

    @Slot(str)
    def deleteProposal(self, proposal_id: str) -> None:
        if self.proposals.delete_proposal(proposal_id):
            self._cache_refresh()
            self.changed.emit()
            self._set_status("Geliştirme önerisi silindi.", "success")

    @Slot()
    def runResearchNow(self) -> None:
        """Manually trigger one bounded, zero-paid-API research cycle with live progress & source streaming."""
        if self._research_busy:
            return
        wl: str | None = None
        cpu_now: float | None = None
        ram_now: float | None = None
        if callable(self._workload_getter):
            wl, cpu_now, ram_now = self._sample_live_system()
        self._start_research_thread(
            force_manual=True,
            trigger_mode="manual_ui",
            allow_network=True,
            auto_resumed=False,
            workload_mode=wl,
            cpu_pct=cpu_now,
            ram_pct=ram_now,
        )

    @Slot(dict)
    def _on_research_progress(self, payload: dict) -> None:
        if self._closed:
            return
        self._research_progress = {**_empty_progress(), **dict(payload or {})}
        self.researchProgressChanged.emit()

    @Slot(dict)
    def _on_research_done(self, res: dict) -> None:
        if self._closed:
            return
        self._research_busy = False
        self._last_refreshed_tr = datetime.now().strftime("%H:%M:%S")
        self._cache_refresh()
        self.changed.emit()
        self.researchProgressChanged.emit()
        auto_res = bool(res.get("_auto_resumed"))
        if res.get("ok"):
            prefix = "Otonom araştırma otomatik devam etti ve tamamlandı" if auto_res else "Araştırma tamamlandı"
            self._set_status(f"{prefix}: {res.get('topic_title_tr', '')}", "success")
        else:
            msg = str(res.get("reason_tr") or res.get("pause_reason_tr") or "Araştırma şu an başlatılmadı.")
            self._set_status(humanize_error(msg, fallback="Araştırma şu an başlatılmadı."), "warning")
