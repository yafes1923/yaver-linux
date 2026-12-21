"""Tests for Checkpoint 3 — Section 6 (Protection Tiers, Smart Maintenance, Permanent Delete)
and Section 7 (Learning Resource Guard, Hysteresis, Manual/Auto Pause Separation, QML Bridge Contract).
"""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

from yaver_linux.learning.bundled_skills import (
    MANDATORY_CORE_SKILLS,
    MANDATORY_CORE_SLUGS,
    USER_SKILL_CATEGORIES,
    BundledSkillLibrary,
)
from yaver_linux.learning.maintenance import LearningMaintenanceEngine
from yaver_linux.learning.presenter import build_learning_trend_summary, present_lesson
from yaver_linux.learning.skills import SkillCompiler
from yaver_linux.learning.store import (
    BACKUP_MAX_AGE_DAYS,
    BACKUP_MAX_FILES,
    BACKUP_MAX_TOTAL_BYTES,
    LearningStore,
    classify_lesson_protection,
)
from yaver_linux.preferences import DEFAULTS, Preferences
from yaver_linux.workload_state import (
    LearningResourceGuard,
    evaluate_learning_resource_gate,
    is_category_deferrable,
    is_learning_allowed,
    learning_runtime_status,
    read_mem_available_pct,
)


class ProtectionTiersAndSkillsTests(unittest.TestCase):
    def test_mandatory_core_skills_exist_and_cannot_be_deleted_or_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                compiler = SkillCompiler(store)
                core = compiler.list_core_skills()
                self.assertEqual(len(core), 10)
                self.assertEqual(len(MANDATORY_CORE_SKILLS), 10)

                for sk in core:
                    self.assertEqual(sk["protection_tier"], "mandatory_core")
                    self.assertEqual(sk["user_category_tr"], "Temel sistem becerileri")
                    self.assertFalse(sk["can_permanently_delete"])
                    self.assertFalse(sk["can_disable"])
                    self.assertTrue(sk["plain_summary_tr"].strip())
                    self.assertTrue(sk["example_command_tr"].strip())
                    # Mandatory core skills cannot be deleted or disabled
                    self.assertFalse(compiler.delete_skill(sk["slug"]))
                    self.assertFalse(compiler.set_skill_enabled(sk["slug"], False))

                # Separate learned app method record CAN be disabled/edited while core skill stays intact
                app_les = store.upsert_lesson(
                    kind="working_method",
                    scope_key="app:firefox",
                    title_tr="Firefox hızlı kaydırma yöntemi",
                    lesson_tr="Firefox sayfasında PageDown ile kaydır.",
                )
                self.assertTrue(app_les["ok"])
                self.assertTrue(store.set_lesson_enabled(app_les["id"], False))
                upd = store.update_lesson_text(
                    app_les["id"],
                    lesson_tr="Firefox penceresinde erişilebilirlik ağacıyla gezin.",
                )
                self.assertTrue(upd["ok"])
                # Core capability itself remains untouched & active
                self.assertIn("core_fast_keyboard", MANDATORY_CORE_SLUGS)
                self.assertIn("core_fast_mouse", MANDATORY_CORE_SLUGS)
                self.assertEqual(len(compiler.list_core_skills()), 10)
            finally:
                store.close()

    def test_six_user_skill_categories_and_plain_fields(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                compiler = SkillCompiler(store)
                # Add one personal learned skill
                compiler.create_candidate_skill(
                    slug="my_daily_notes_flow",
                    title_tr="Günlük not şablonu hazırlama",
                    description_tr="Her sabah kişisel günlük not dosyamı tarih başlığıyla hazırlar.",
                    steps_markdown="1. Tarih başlığını ekle.\n2. Yapılacaklar bölümünü aç.",
                    allowed_capabilities=["notes.daily"],
                    auto_activate=True,
                    verified_success_count=3,
                )
                grouped = compiler.list_skills_by_category()
                expected_labels = [lbl for _, lbl in USER_SKILL_CATEGORIES]
                self.assertEqual([g["label_tr"] for g in grouped], expected_labels)
                self.assertEqual(
                    expected_labels,
                    [
                        "Temel sistem becerileri",
                        "Masaüstü ve tarayıcı",
                        "Araştırma ve haberler",
                        "Dosya ve belge işlemleri",
                        "Sistem ve güvenlik",
                        "Kişisel beceriler",
                    ],
                )
                total_skills = 0
                for grp in grouped:
                    self.assertEqual(grp["count"], len(grp["skills"]))
                    for sk in grp["skills"]:
                        total_skills += 1
                        self.assertTrue(str(sk.get("plain_summary_tr") or "").strip(), sk["slug"])
                        self.assertTrue(str(sk.get("example_command_tr") or "").strip(), sk["slug"])
                        self.assertIn(
                            sk.get("protection_tier"),
                            ("mandatory_core", "protected_valuable", "cleanable"),
                        )
                        self.assertTrue(str(sk.get("protection_label_tr") or "").strip())
                self.assertGreaterEqual(total_skills, 10 + BundledSkillLibrary().count + 1)
                personal_grp = next(g for g in grouped if g["label_tr"] == "Kişisel beceriler")
                self.assertTrue(any(s["slug"] == "my_daily_notes_flow" for s in personal_grp["skills"]))
            finally:
                store.close()

    def test_three_tier_lesson_classification_and_legacy_protected_column_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "learning.sqlite3"
            store = LearningStore(db_path)
            try:
                # Verify `protected` column exists after init/upgrade
                cols = {
                    r["name"]
                    for r in store._conn.execute("PRAGMA table_info(learned_lessons)").fetchall()
                }
                self.assertIn("protected", cols)

                # 1. Mandatory core lesson
                r_core = store.upsert_lesson(
                    kind="working_method",
                    scope_key="core:fast_keyboard",
                    title_tr="Hızlı klavye kontrolü çekirdek kuralı",
                    lesson_tr="Doğrudan odak doğrulamasıyla klavye girdisi gönder.",
                    trust_tier="mandatory_core",
                    source_origin="mandatory_core",
                )
                # 2. Protected valuable domain lessons
                r_sec = store.upsert_lesson(
                    kind="working_method",
                    scope_key="security:cve_check",
                    title_tr="Güvenlik açıklarını değerlendirme yöntemi",
                    lesson_tr="Kurulu paketleri güvenlik açığı ve CVE kayıtlarıyla karşılaştır.",
                )
                r_news = store.upsert_lesson(
                    kind="research_finding",
                    scope_key="news:verify",
                    title_tr="Haber toplama ve doğrulama yöntemi",
                    lesson_tr="Haberleri en az iki resmî kaynakla doğrula ve yayın tarihini belirt.",
                )
                r_doc = store.upsert_lesson(
                    kind="working_method",
                    scope_key="office:docx_report",
                    title_tr="Belge hazırlama biçimi",
                    lesson_tr="PDF ve DOCX belge hazırlarken Türkçe karakterleri ve başlık yapısını koru.",
                )
                r_rec = store.upsert_lesson(
                    kind="working_method",
                    scope_key="recovery:btrfs_snapper",
                    title_tr="Sistem kurtarma snapshot adımı",
                    lesson_tr="Btrfs anlık görüntü ile sistem kurtarma adımlarını salt okunur doğrula.",
                )
                # 3. Cleanable lesson (later marked protected=1)
                r_clean = store.upsert_lesson(
                    kind="working_method",
                    scope_key="app:temp_tool",
                    title_tr="Geçici uygulama tıklama kısayolu",
                    lesson_tr="Pencere kenarındaki yan sekmeye tıkla.",
                )

                by_id = {l["id"]: l for l in store.list_lessons(limit=50)}
                self.assertEqual(by_id[r_core["id"]]["protection_tier"], "mandatory_core")
                self.assertFalse(by_id[r_core["id"]]["can_permanently_delete"])

                for rid in (r_sec["id"], r_news["id"], r_doc["id"], r_rec["id"]):
                    self.assertEqual(by_id[rid]["protection_tier"], "protected_valuable")

                self.assertEqual(by_id[r_clean["id"]]["protection_tier"], "cleanable")
                self.assertTrue(by_id[r_clean["id"]]["can_permanently_delete"])

                # Mark protected=1 -> becomes protected_valuable & not permanently deletable
                self.assertTrue(store.set_lesson_protected(r_clean["id"], True))
                by_id2 = {l["id"]: l for l in store.list_lessons(limit=50)}
                self.assertTrue(by_id2[r_clean["id"]]["protected"])
                self.assertEqual(by_id2[r_clean["id"]]["protection_tier"], "protected_valuable")
                self.assertFalse(by_id2[r_clean["id"]]["can_permanently_delete"])

                # Presenter plain-Turkish fields contract
                pres = present_lesson(by_id2[r_clean["id"]])
                for field in (
                    "plain_what_learned_tr",
                    "plain_benefit_tr",
                    "plain_when_used_tr",
                    "plain_usefulness_tr",
                    "last_used_tr",
                    "protection_tier",
                    "protection_label_tr",
                    "can_permanently_delete",
                ):
                    self.assertIn(field, pres)
                    if field != "can_permanently_delete":
                        self.assertTrue(str(pres[field]).strip(), field)
            finally:
                store.close()


class MaintenancePermanentDeleteAndBackupTests(unittest.TestCase):
    def test_permanent_delete_protects_core_pinned_protected_and_cleans_fts_with_backup_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                r_core = store.upsert_lesson(
                    kind="working_method",
                    scope_key="core:screen_ocr",
                    title_tr="Ekran analizi çekirdek becerisi",
                    lesson_tr="Erişilebilirlik ağacını oku.",
                    trust_tier="mandatory_core",
                    source_origin="mandatory_core",
                )
                r_pin = store.upsert_lesson(
                    kind="working_method",
                    scope_key="app:kate",
                    title_tr="Kate sabitlenen kural",
                    lesson_tr="Kate editöründe sekme genişliğini koru.",
                    pinned=True,
                )
                r_prot = store.upsert_lesson(
                    kind="working_method",
                    scope_key="app:dolphin",
                    title_tr="Dolphin korunan kural",
                    lesson_tr="Dolphin görünümünde ayrıntılı listeyi kullan.",
                    protected=True,
                )
                r_del = store.upsert_lesson(
                    kind="working_method",
                    scope_key="app:old_demo",
                    title_tr="Silinecek eski deneme yöntemi",
                    lesson_tr="BenzersizSilmeTestKelimesi ile demo sekmesini aç.",
                )
                # Create a maintenance backup so backup_status_tr reports existing backup retention
                store.backup("maint-daily")

                # Refusals
                res_core = store.permanently_delete_lesson(r_core["id"])
                self.assertFalse(res_core["ok"])
                self.assertTrue(res_core.get("blocked"))
                self.assertFalse(store.delete_lesson(r_core["id"]))
                self.assertFalse(store.set_lesson_state(r_core["id"], status="archived"))

                res_pin = store.permanently_delete_lesson(r_pin["id"])
                self.assertFalse(res_pin["ok"])
                self.assertTrue(res_pin.get("blocked"))

                res_prot = store.permanently_delete_lesson(r_prot["id"])
                self.assertFalse(res_prot["ok"])
                self.assertTrue(res_prot.get("blocked"))

                # Allowed permanent delete -> removed from SQLite + both FTS5 tables + tombstone + backup_status_tr
                res_ok = store.permanently_delete_lesson(r_del["id"])
                self.assertTrue(res_ok["ok"], res_ok)
                self.assertTrue(res_ok["deleted"])
                self.assertTrue(res_ok["fts_cleaned"])
                self.assertTrue(res_ok["tombstone_recorded"])
                self.assertIn("backup_status_tr", res_ok)
                self.assertIn("30 gün", res_ok["backup_status_tr"])
                self.assertIn("5 MiB", res_ok["backup_status_tr"])

                # Verify real SQLite & FTS5 removal
                row_check = store._conn.execute(
                    "SELECT COUNT(*) FROM learned_lessons WHERE id=?", (r_del["id"],)
                ).fetchone()[0]
                fts_w = store._conn.execute(
                    "SELECT COUNT(*) FROM learned_lessons_fts_word WHERE id=?", (r_del["id"],)
                ).fetchone()[0]
                fts_t = store._conn.execute(
                    "SELECT COUNT(*) FROM learned_lessons_fts_tri WHERE id=?", (r_del["id"],)
                ).fetchone()[0]
                self.assertEqual(row_check, 0)
                self.assertEqual(fts_w, 0)
                self.assertEqual(fts_t, 0)
                self.assertEqual(store.search_lessons("BenzersizSilmeTestKelimesi"), [])
            finally:
                store.close()

    def test_never_delete_solely_for_age_and_auto_permanent_delete_opt_in_and_undo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                now = time.time()
                old_120d = now - (120 * 86400.0)
                old_45d = now - (45 * 86400.0)

                # 1. Old (120d) cleanable lesson WITH proven usefulness -> MUST NOT be archived or deleted solely for age!
                r_useful_old = store.upsert_lesson(
                    kind="working_method",
                    scope_key="app:kcalc",
                    title_tr="Hesap makinesi eski ama faydalı yöntem",
                    lesson_tr="KCalc penceresinde doğrudan sayısal tuşları kullan.",
                    now_ts=old_120d,
                )
                with store._lock, store._conn:
                    store._conn.execute(
                        "UPDATE learned_lessons SET use_count=4, success_count=4, failure_count=0, "
                        "last_used_at=?, created_at=?, updated_at=? WHERE id=?",
                        (old_120d, old_120d, old_120d, r_useful_old["id"]),
                    )

                # 2. Old (120d) unused zero-benefit cleanable lesson -> archived on monthly cleanup
                r_unused_old = store.upsert_lesson(
                    kind="working_method",
                    scope_key="app:unused_widget",
                    title_tr="Hiç kullanılmamış tek seferlik yöntem",
                    lesson_tr="Tek seferlik pencere düğmesi denemesi.",
                    now_ts=old_120d,
                )
                with store._lock, store._conn:
                    store._conn.execute(
                        "UPDATE learned_lessons SET use_count=0, success_count=0, failure_count=0, "
                        "last_used_at=0.0, created_at=?, updated_at=? WHERE id=?",
                        (old_120d, old_120d, r_unused_old["id"]),
                    )

                # 3. Old (120d) protected_valuable domain lesson (never used) -> MUST stay active!
                r_valuable_old = store.upsert_lesson(
                    kind="working_method",
                    scope_key="recovery:limine",
                    title_tr="Sistem kurtarma anlık görüntü yöntemi",
                    lesson_tr="Limine önyükleyiciden Btrfs sistem kurtarma girişini doğrula.",
                    now_ts=old_120d,
                )
                with store._lock, store._conn:
                    store._conn.execute(
                        "UPDATE learned_lessons SET use_count=0, success_count=0, last_used_at=0.0, "
                        "created_at=?, updated_at=? WHERE id=?",
                        (old_120d, old_120d, r_valuable_old["id"]),
                    )

                # 4. Already archived cleanable lesson older than 30 days (45d)
                r_expired_arch = store.upsert_lesson(
                    kind="working_method",
                    scope_key="app:retired_tool",
                    title_tr="Arşivde 45 gün bekleyen ders",
                    lesson_tr="Artık kullanılmayan eski arşiv kaydı.",
                    status="archived",
                    now_ts=old_45d,
                )
                with store._lock, store._conn:
                    store._conn.execute(
                        "UPDATE learned_lessons SET updated_at=? WHERE id=?",
                        (old_45d, r_expired_arch["id"]),
                    )

                # 5. Already archived pinned lesson older than 30 days -> NEVER auto-permanently deleted
                r_arch_pin = store.upsert_lesson(
                    kind="working_method",
                    scope_key="app:pinned_arch",
                    title_tr="Sabitli arşiv kaydı",
                    lesson_tr="Sabitlenmiş eski kayıt.",
                    status="archived",
                    pinned=True,
                    now_ts=old_45d,
                )
                with store._lock, store._conn:
                    store._conn.execute(
                        "UPDATE learned_lessons SET updated_at=? WHERE id=?",
                        (old_45d, r_arch_pin["id"]),
                    )

                # Default settings: unused_eval_days=90, archive_retention_days=30, auto_permanent_delete=False
                cfg = store.get_settings()
                self.assertEqual(cfg["unused_eval_days"], 90)
                self.assertEqual(cfg["archive_retention_days"], 30)
                self.assertFalse(cfg["auto_permanent_delete"])

                eng = LearningMaintenanceEngine(store, idle_check_fn=lambda: (True, ""))
                res1 = eng.run_maintenance(cadence="monthly", force=True, now_ts=now)
                self.assertTrue(res1["ok"])

                rows1 = {r["id"]: r for r in store.lesson_rows()}
                # Useful old lesson survived untouched!
                self.assertEqual(rows1[r_useful_old["id"]]["status"], "active")
                # Valuable domain old lesson survived untouched!
                self.assertEqual(rows1[r_valuable_old["id"]]["status"], "active")
                # Zero-benefit 120d cleanable lesson moved to temporary archive
                self.assertEqual(rows1[r_unused_old["id"]]["status"], "archived")
                # auto_permanent_delete=False -> expired archive record NOT permanently deleted!
                self.assertIn(r_expired_arch["id"], rows1)
                self.assertIn(r_arch_pin["id"], rows1)

                # Undo last maintenance restores r_unused_old back to active!
                undo_res = eng.undo_last_maintenance()
                self.assertTrue(undo_res["ok"], undo_res)
                rows_undone = {r["id"]: r for r in store.lesson_rows()}
                self.assertEqual(rows_undone[r_unused_old["id"]]["status"], "active")

                # Explicit opt-in auto_permanent_delete=True -> deletes ONLY expired archived cleanable record!
                store.update_settings(auto_permanent_delete=True)
                res2 = eng.run_maintenance(cadence="monthly", force=True, now_ts=now)
                self.assertTrue(res2["ok"])
                rows2 = {r["id"]: r for r in store.lesson_rows()}
                self.assertNotIn(r_expired_arch["id"], rows2)
                self.assertIn(r_arch_pin["id"], rows2)
                self.assertEqual(rows2[r_useful_old["id"]]["status"], "active")
                self.assertEqual(rows2[r_valuable_old["id"]]["status"], "active")
            finally:
                store.close()

    def test_backup_pruning_enforces_count_age_and_size_limits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            try:
                bdir = store.learning_dir / "backups"
                bdir.mkdir(mode=0o700, parents=True, exist_ok=True)
                now = time.time()

                # Create 13 recent backups + 2 expired (>30d) backups
                for idx in range(13):
                    p = bdir / f"learning-maint-recent-{idx:02d}.sqlite3"
                    p.write_bytes(b"X" * (128 * 1024))
                    ts = now - (idx * 60.0)
                    os.utime(p, (ts, ts))
                for idx in range(2):
                    p = bdir / f"learning-maint-old-{idx:02d}.sqlite3"
                    p.write_bytes(b"Y" * (64 * 1024))
                    ts = now - ((BACKUP_MAX_AGE_DAYS + 5 + idx) * 86400.0)
                    os.utime(p, (ts, ts))

                removed = store.prune_backups(
                    keep=BACKUP_MAX_FILES,
                    max_age_days=BACKUP_MAX_AGE_DAYS,
                    max_total_bytes=BACKUP_MAX_TOTAL_BYTES,
                    now_ts=now,
                )
                self.assertEqual(removed, 5)
                remaining = list(bdir.glob("*.sqlite3"))
                self.assertLessEqual(len(remaining), BACKUP_MAX_FILES)
                self.assertTrue(all("old-" not in p.name for p in remaining))

                # Size cap check (e.g. 6 files x 1.2 MiB = 7.2 MiB > 5 MiB -> pruned to <= 5 MiB)
                for p in remaining:
                    p.unlink()
                for idx in range(6):
                    p = bdir / f"learning-maint-big-{idx:02d}.sqlite3"
                    p.write_bytes(b"Z" * (1200 * 1024))
                    ts = now - (idx * 30.0)
                    os.utime(p, (ts, ts))

                store.prune_backups(
                    keep=BACKUP_MAX_FILES,
                    max_age_days=BACKUP_MAX_AGE_DAYS,
                    max_total_bytes=BACKUP_MAX_TOTAL_BYTES,
                    now_ts=now,
                )
                rem_big = list(bdir.glob("*.sqlite3"))
                total_sz = sum(p.stat().st_size for p in rem_big)
                self.assertLessEqual(total_sz, BACKUP_MAX_TOTAL_BYTES)
                self.assertGreaterEqual(len(rem_big), 1)
            finally:
                store.close()


class ResourceGuardAndPreferencesTests(unittest.TestCase):
    def test_meminfo_memavailable_ignores_page_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proc_dir = Path(td)
            # Low MemFree (300 MiB) because Linux uses 10 GiB for page cache,
            # but MemAvailable is 12 GiB out of 16 GiB (75%) -> MUST NOT trigger RAM pressure!
            (proc_dir / "meminfo").write_text(
                "MemTotal:       16384000 kB\n"
                "MemFree:          307200 kB\n"
                "MemAvailable:   12288000 kB\n"
                "Buffers:          512000 kB\n"
                "Cached:         10240000 kB\n",
                encoding="ascii",
            )
            info = read_mem_available_pct(proc_root=proc_dir)
            self.assertEqual(info["mem_available_pct"], 75.0)
            guard = LearningResourceGuard()
            st = guard.evaluate(
                dict(DEFAULTS),
                mem_available_pct=info["mem_available_pct"],
                cpu_pct=25.0,
                gaming=False,
                cooldown_active=False,
                sample_live=False,
            )
            self.assertEqual(st["state"], "active")
            self.assertTrue(st["allowed"])
            self.assertTrue(st["guardian_always_active"])
            self.assertFalse(st["guardian_affected"])

    def test_hysteresis_and_strict_manual_vs_auto_pause_separation(self) -> None:
        guard = LearningResourceGuard()
        prefs = dict(DEFAULTS)

        # 1. Active when idle
        s0 = guard.evaluate(prefs, mem_available_pct=50.0, cpu_pct=20.0, gaming=False, cooldown_active=False, sample_live=False)
        self.assertEqual(s0["state"], "active")
        self.assertTrue(s0["allowed"])

        # 2. RAM hysteresis: pause < 20%, hold at 24% (<= 28%), resume at 30% (> 28%)
        s_ram_pause = guard.evaluate(prefs, mem_available_pct=18.0, cpu_pct=20.0, gaming=False, cooldown_active=False, sample_live=False)
        self.assertEqual(s_ram_pause["state"], "auto_paused")
        self.assertFalse(s_ram_pause["allowed"])

        s_ram_hold = guard.evaluate(prefs, mem_available_pct=24.0, cpu_pct=20.0, gaming=False, cooldown_active=False, sample_live=False)
        self.assertEqual(s_ram_hold["state"], "auto_paused")
        self.assertFalse(s_ram_hold["allowed"])

        s_ram_resume = guard.evaluate(prefs, mem_available_pct=30.0, cpu_pct=20.0, gaming=False, cooldown_active=False, sample_live=False)
        self.assertEqual(s_ram_resume["state"], "active")
        self.assertTrue(s_ram_resume["allowed"])

        # 3. CPU hysteresis: pause > 85%, hold at 75% (>= 70%), resume at 65% (< 70%)
        s_cpu_pause = guard.evaluate(prefs, mem_available_pct=55.0, cpu_pct=88.0, gaming=False, cooldown_active=False, sample_live=False)
        self.assertEqual(s_cpu_pause["state"], "auto_paused")
        s_cpu_hold = guard.evaluate(prefs, mem_available_pct=55.0, cpu_pct=75.0, gaming=False, cooldown_active=False, sample_live=False)
        self.assertEqual(s_cpu_hold["state"], "auto_paused")
        s_cpu_resume = guard.evaluate(prefs, mem_available_pct=55.0, cpu_pct=65.0, gaming=False, cooldown_active=False, sample_live=False)
        self.assertEqual(s_cpu_resume["state"], "active")

        # 4. Game + cooldown hysteresis
        s_game = guard.evaluate(prefs, mem_available_pct=55.0, cpu_pct=30.0, gaming=True, cooldown_active=False, active_games=["cs2"], sample_live=False)
        self.assertEqual(s_game["state"], "auto_paused")
        s_cool = guard.evaluate(prefs, mem_available_pct=55.0, cpu_pct=25.0, gaming=False, cooldown_active=True, sample_live=False)
        self.assertEqual(s_cool["state"], "auto_paused")
        s_done = guard.evaluate(prefs, mem_available_pct=55.0, cpu_pct=25.0, gaming=False, cooldown_active=False, sample_live=False)
        self.assertEqual(s_done["state"], "active")

        # 5. Manual temporary pause NEVER auto-resumes when system is completely idle!
        prefs_manual_pause = {**prefs, "learningAutoEnabled": True, "learningManualPaused": True, "learningManualPauseReason": "Sunum yapıyorum"}
        for _ in range(3):
            sm = evaluate_learning_resource_gate(
                prefs_manual_pause,
                guard=guard,
                mem_available_pct=80.0,
                cpu_pct=5.0,
                gaming=False,
                cooldown_active=False,
                sample_live=False,
            )
            self.assertEqual(sm["state"], "manually_paused")
            self.assertFalse(sm["allowed"])
            self.assertFalse(sm["auto_resume_allowed"])
            self.assertIn("Sunum yapıyorum", sm["pause_reason_tr"])
            self.assertTrue(sm["guardian_always_active"])

        # 6. Manual OFF NEVER auto-resumes when system is completely idle!
        prefs_off = {**prefs, "learningAutoEnabled": False, "learningManualPaused": False}
        so = learning_runtime_status(
            prefs_off,
            guard=guard,
            mem_available_pct=80.0,
            cpu_pct=5.0,
            gaming=False,
            cooldown_active=False,
            sample_live=False,
        )
        self.assertEqual(so["state"], "manually_off")
        self.assertFalse(so["allowed"])
        self.assertFalse(is_learning_allowed(prefs_off, guard=guard, mem_available_pct=80.0, cpu_pct=5.0, gaming=False, cooldown_active=False, sample_live=False))
        # Guardian is NEVER deferrable or disabled
        self.assertFalse(is_category_deferrable("realtime_guardian"))
        self.assertTrue(so["guardian_always_active"])

    def test_preferences_defaults_and_clamping_persistence(self) -> None:
        required_defaults = {
            "learningAutoEnabled": True,
            "learningManualPaused": False,
            "learningPauseInGames": True,
            "learningPauseOnHighRam": True,
            "learningPauseOnHighCpu": True,
            "learningAutoMergeDuplicates": True,
            "learningAutoEvaluateLowSuccess": True,
            "learningAutoCleanUnused": True,
            "learningAutoPermanentDelete": False,
            "learningArchiveRetentionDays": 30,
            "learningUnusedEvalDays": 90,
        }
        for k, expected in required_defaults.items():
            self.assertIn(k, DEFAULTS)
            self.assertEqual(DEFAULTS[k], expected)

        with tempfile.TemporaryDirectory() as td:
            p = Preferences(td)
            p.set(
                learningAutoEnabled=False,
                learningManualPaused=True,
                learningAutoPermanentDelete=True,
                learningArchiveRetentionDays=2,     # clamped to 7
                learningUnusedEvalDays=9999,        # clamped to 730
            )
            p2 = Preferences(td)
            self.assertFalse(p2.values["learningAutoEnabled"])
            self.assertTrue(p2.values["learningManualPaused"])
            self.assertTrue(p2.values["learningAutoPermanentDelete"])
            self.assertEqual(p2.values["learningArchiveRetentionDays"], 7)
            self.assertEqual(p2.values["learningUnusedEvalDays"], 730)


class QtBridgeContractTests(unittest.TestCase):
    def test_qt_bridge_properties_and_slots_contract(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QCoreApplication
        from yaver_linux.learning.qt_bridge import LearningCenterBridge

        app = QCoreApplication.instance() or QCoreApplication([])
        _ = app

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            prefs = Preferences(td_path)
            store = LearningStore(td_path / "learning.sqlite3")
            state = {"wl": "idle", "cpu": 15.0, "ram": 40.0}
            try:
                # Seed an episode and two lessons
                store.record_episode(
                    provider="codex",
                    model_id="gpt-5",
                    mode="advice",
                    goal_signature="Disk sağlık raporu oluştur",
                    domain_tags=["system"],
                    tool_chain=[{"cap": "system.disk_health"}],
                    superseded_failures=[],
                    applied_lesson_ids=[],
                    outcome_class="first_attempt_success",
                    verified=True,
                    duration_ms=900,
                )
                l1 = store.upsert_lesson(
                    kind="working_method",
                    scope_key="app:demo_one",
                    title_tr="Demo pencere yöntemi",
                    lesson_tr="Önce erişilebilirlik düğmesini oku.",
                )
                l2 = store.upsert_lesson(
                    kind="working_method",
                    scope_key="app:demo_two",
                    title_tr="Silinecek demo yöntemi",
                    lesson_tr="Eski tek seferlik tıklama adımı.",
                )

                bridge = LearningCenterBridge(
                    store,
                    preferences=prefs,
                    workload_getter=lambda: (state["wl"], state["cpu"], state["ram"]),
                )

                # Verify all required properties
                self.assertEqual(bridge.learningState, "active")
                self.assertTrue(bridge.learningStateLabelTr)
                self.assertEqual(bridge.learningPauseReasonTr, "")
                self.assertTrue(bridge.learningAutoEnabled)
                self.assertFalse(bridge.learningManualPaused)
                self.assertIsInstance(bridge.learningResourcePrefs, dict)
                self.assertTrue(bridge.learningResourcePrefs["guardianAlwaysActive"])

                trend = bridge.learningTrendSummary
                for key in ("last7d", "last30d", "usefulCount", "reviewNeededCount", "recentHighlights"):
                    self.assertIn(key, trend)
                self.assertGreaterEqual(trend["last7d"]["episodes"], 1)

                cats = bridge.skillsByCategory
                self.assertEqual(len(cats), 6)

                # Verify slots: pauseLearningManually -> stays manually_paused even when idle!
                bridge.pauseLearningManually("Oyun yayını")
                self.assertEqual(bridge.learningState, "manually_paused")
                self.assertTrue(bridge.learningManualPaused)
                self.assertIn("Oyun yayını", bridge.learningPauseReasonTr)
                bridge.refresh()
                self.assertEqual(bridge.learningState, "manually_paused")

                # Resume manually -> back to active
                bridge.resumeLearningManually()
                self.assertEqual(bridge.learningState, "active")
                self.assertFalse(bridge.learningManualPaused)

                # Auto-pause on high CPU -> recovers when CPU drops below 70%
                state["cpu"] = 92.0
                bridge.refresh()
                self.assertEqual(bridge.learningState, "auto_paused")
                state["cpu"] = 30.0
                bridge.refresh()
                self.assertEqual(bridge.learningState, "active")

                # setLearningAutoEnabled(False) -> manually_off, persists in Preferences
                bridge.setLearningAutoEnabled(False)
                self.assertEqual(bridge.learningState, "manually_off")
                self.assertFalse(bridge.learningAutoEnabled)
                self.assertFalse(prefs.values["learningAutoEnabled"])
                bridge.setLearningAutoEnabled(True)
                self.assertEqual(bridge.learningState, "active")

                # updateLearningPerfSetting
                bridge.updateLearningPerfSetting("learningArchiveRetentionDays", 45)
                self.assertEqual(prefs.values["learningArchiveRetentionDays"], 45)
                self.assertEqual(store.get_settings()["archive_retention_days"], 45)

                # protectLesson + pinLesson + archiveLesson + permanentlyDeleteLesson
                bridge.protectLesson(l1["id"], True)
                blocked_del = bridge.permanentlyDeleteLesson(l1["id"])
                self.assertFalse(blocked_del["ok"])
                self.assertTrue(blocked_del["blocked"])

                bridge.pinLesson(l1["id"], True)
                bridge.archiveLesson(l2["id"])
                arch_ids = {l["id"] for l in store.list_lessons(status="archived")}
                self.assertIn(l2["id"], arch_ids)

                # runMaintenanceNow() (0-arg) + undoLastMaintenance()
                bridge.runMaintenanceNow()
                undo_res = bridge.undoLastMaintenance()
                self.assertTrue(undo_res["ok"], undo_res)

                # permanentlyDeleteLesson on unprotected l2
                ok_del = bridge.permanentlyDeleteLesson(l2["id"])
                self.assertTrue(ok_del["ok"], ok_del)
                self.assertTrue(ok_del["fts_cleaned"])
                self.assertIn("backup_status_tr", ok_del)
                bridge.close()
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
