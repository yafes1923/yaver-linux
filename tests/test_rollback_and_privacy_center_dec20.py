"""Focused tests for Priority 7: Safe Rollback Manager, Privacy Center, and PrivacyRollbackPanel.qml.

All tests run strictly inside isolated temporary directories (zero mutation to real user files,
real KWallet, real KDE Portal tokens, or personal profile).
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest

from yaver_linux.knowledge_hub import KnowledgeHub
from yaver_linux.learning.store import LearningStore
from yaver_linux.memory_store import MemoryStore
from yaver_linux.preferences import Preferences
from yaver_linux.privacy_center import PrivacyCenterService
from yaver_linux.rollback_manager import (
    IRREVERSIBLE_CATEGORIES,
    RollbackManager,
    is_critical_system_path,
    mask_home_path,
)
from yaver_linux.storage import EventStore


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class RollbackManagerTests(unittest.TestCase):
    def test_reversible_change_backup_permissions_and_sha256_verified_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            target = base / "app.conf"
            original_bytes = b"fps_max=240\ntheme=obsidian\n"
            updated_bytes = b"fps_max=144\ntheme=sandstone\n"
            target.write_bytes(original_bytes)
            os.chmod(target, 0o640)

            mgr = RollbackManager(runtime, enforce_isolation=False)
            committed = mgr.record_reversible_change(
                target,
                updated_bytes,
                tool="settings_editor",
                reason="Örnek yapılandırma güncellemesi",
                title="Uygulama yapılandırması güncellendi",
            )
            self.assertTrue(committed["reversible"])
            self.assertTrue(committed["can_rollback"])
            self.assertEqual(committed["status"], "committed")
            self.assertTrue(committed["existed_before"])
            self.assertEqual(committed["sha256_before"], _sha256(original_bytes))
            self.assertEqual(committed["sha256_after"], _sha256(updated_bytes))
            self.assertEqual(target.read_bytes(), updated_bytes)

            # Verify 0o700 directory and 0o600 manifest/blob permissions
            tx_dir = runtime / "rollbacks" / committed["tx_id"]
            self.assertEqual(stat.S_IMODE((runtime / "rollbacks").lstat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(tx_dir.lstat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE((tx_dir / "manifest.json").lstat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((tx_dir / "original.bin").lstat().st_mode), 0o600)

            # Rollback with SHA-256 verification
            rb = mgr.rollback_entry(committed["tx_id"])
            self.assertTrue(rb["ok"], rb)
            self.assertEqual(rb["status"], "rolled_back")
            self.assertEqual(rb["verified_sha256"], _sha256(original_bytes))
            self.assertEqual(target.read_bytes(), original_bytes)
            self.assertEqual(stat.S_IMODE(target.lstat().st_mode), 0o640)

            # Second rollback is rejected cleanly
            rb2 = mgr.rollback_entry(committed["tx_id"])
            self.assertFalse(rb2["ok"])
            self.assertEqual(rb2["status"], "rolled_back")

    def test_newly_created_file_records_existed_before_false_and_removes_on_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            new_file = base / "created_by_yaver.txt"
            self.assertFalse(new_file.exists())

            mgr = RollbackManager(runtime, enforce_isolation=False)
            entry = mgr.record_reversible_change(
                new_file,
                "Yeni oluşturulan dosya içeriği",
                tool="file_writer",
                reason="Test dosyası oluşturuldu",
            )
            self.assertFalse(entry["existed_before"])
            self.assertTrue(entry["can_rollback"])
            self.assertTrue(new_file.is_file())

            rb = mgr.rollback_entry(entry["tx_id"])
            self.assertTrue(rb["ok"], rb)
            self.assertFalse(new_file.exists())

    def test_external_modification_rejected_fail_closed_and_never_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            target = base / "notes.conf"
            target.write_text("v1=initial\n", encoding="utf-8")

            mgr = RollbackManager(runtime, enforce_isolation=False)
            entry = mgr.record_reversible_change(
                target,
                "v2=yaver_change\n",
                tool="config_tool",
                reason="Ayar değişikliği",
            )

            # User edits the file afterwards
            user_later_content = "v3=user_manual_edit_must_survive\n"
            target.write_text(user_later_content, encoding="utf-8")

            # Live listing must detect external modification
            entries = mgr.list_entries()
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["status"], "externally_modified")
            self.assertTrue(entries[0]["external_modification_detected"])
            self.assertFalse(entries[0]["can_rollback"])

            # Default rollback MUST fail-closed and leave user's edit untouched
            res = mgr.rollback_entry(entry["tx_id"])
            self.assertFalse(res["ok"])
            self.assertTrue(res["external_modification_detected"])
            self.assertEqual(res["status"], "externally_modified")
            self.assertEqual(target.read_text(encoding="utf-8"), user_later_content)

            # Only explicit allow_overwrite_external=True may overwrite
            res_force = mgr.rollback_entry(entry["tx_id"], allow_overwrite_external=True)
            self.assertTrue(res_force["ok"], res_force)
            self.assertTrue(res_force["overwrote_external_edit"])
            self.assertEqual(target.read_text(encoding="utf-8"), "v1=initial\n")

    def test_irreversible_external_actions_marked_and_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "runtime"
            mgr = RollbackManager(runtime, enforce_isolation=False)

            for cat in IRREVERSIBLE_CATEGORIES:
                rec = mgr.record_irreversible_action(
                    category=cat,
                    title=f"Harici işlem ({cat})",
                    reason_tr=f"Özel Türkçe neden ({cat}): uzak sistemde tamamlandı.",
                    tool="external_runner",
                    target_label="/home/testuser/Desktop/rapor.pdf",
                )
                self.assertFalse(rec["reversible"])
                self.assertFalse(rec["can_rollback"])
                self.assertEqual(rec["status"], "irreversible")
                self.assertNotIn("/home/testuser", rec["path_masked"])
                self.assertIn("~/", rec["path_masked"])

                rb = mgr.rollback_entry(rec["tx_id"])
                self.assertFalse(rb["ok"])
                self.assertEqual(rb["status"], "irreversible")
                self.assertIn("geri alınamaz", rb["error_tr"].casefold())

    def test_critical_system_path_requires_explicit_approval(self) -> None:
        self.assertTrue(is_critical_system_path("/etc/fstab"))
        self.assertTrue(is_critical_system_path("/usr/lib/systemd/system/yaver.service"))
        self.assertTrue(is_critical_system_path("/.snapshots/42/info.xml"))
        self.assertTrue(is_critical_system_path("/home/alice/.bashrc", real_home=Path("/home/alice")))
        self.assertFalse(is_critical_system_path("/tmp/normal-note.txt"))

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            target = base / "critical-unit.service"
            target.write_text("[Unit]\nDescription=Original\n", encoding="utf-8")

            mgr = RollbackManager(runtime, enforce_isolation=False)
            entry = mgr.record_reversible_change(
                target,
                "[Unit]\nDescription=Updated\n",
                tool="systemd_editor",
                reason="Kritik birim değişikliği",
                requires_explicit_approval=True,
            )
            self.assertTrue(entry["requires_explicit_approval"])

            # Without explicit approval -> rejected with approval_required=True
            denied = mgr.rollback_entry(entry["tx_id"], approved=False)
            self.assertFalse(denied["ok"])
            self.assertTrue(denied["approval_required"])
            self.assertEqual(denied["status"], "approval_required")
            self.assertEqual(target.read_text(encoding="utf-8"), "[Unit]\nDescription=Updated\n")

            # With explicit approval -> restored & verified
            allowed = mgr.rollback_entry(entry["tx_id"], approved=True)
            self.assertTrue(allowed["ok"], allowed)
            self.assertEqual(target.read_text(encoding="utf-8"), "[Unit]\nDescription=Original\n")

    def test_corrupted_backup_sha256_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            target = base / "settings.ini"
            target.write_text("key=original\n", encoding="utf-8")

            mgr = RollbackManager(runtime, enforce_isolation=False)
            entry = mgr.record_reversible_change(
                target,
                "key=changed\n",
                tool="ini_editor",
                reason="INI değişikliği",
            )

            # Corrupt original.bin on disk
            blob = runtime / "rollbacks" / entry["tx_id"] / "original.bin"
            blob.write_text("key=CORRUPTED_TAMPERED\n", encoding="utf-8")

            # list_entries reports backup_missing & can_rollback=False
            listed = mgr.inspect_entry(entry["tx_id"])
            self.assertEqual(listed["status"], "backup_missing")
            self.assertFalse(listed["can_rollback"])
            self.assertTrue(listed["backup_corrupted"])

            # rollback_entry refuses fail-closed and preserves current file
            res = mgr.rollback_entry(entry["tx_id"], approved=True, allow_overwrite_external=True)
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "backup_missing")
            self.assertTrue(res["backup_corrupted"])
            self.assertEqual(target.read_text(encoding="utf-8"), "key=changed\n")

    def test_mask_home_path_never_exposes_raw_username(self) -> None:
        fake_home = Path("/home/gizli_kullanici")
        masked = mask_home_path("/home/gizli_kullanici/.config/yaver/test.json", real_home=fake_home)
        self.assertEqual(masked, "~/.config/yaver/test.json")
        self.assertNotIn("gizli_kullanici", masked)

    def test_newly_created_file_edited_by_user_is_not_deleted_silently_and_prune_keeps_committed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            mgr = RollbackManager(runtime, enforce_isolation=False)

            # Newly created file later edited by user -> fail-closed refusal
            new_doc = base / "report.md"
            entry = mgr.record_reversible_change(
                new_doc,
                "# İlk taslak\n",
                tool="doc_writer",
                reason="Taslak oluşturuldu",
            )
            new_doc.write_text("# İlk taslak\nKullanıcının eklediği önemli not.\n", encoding="utf-8")
            refused = mgr.rollback_entry(entry["tx_id"])
            self.assertFalse(refused["ok"])
            self.assertTrue(refused["external_modification_detected"])
            self.assertTrue(new_doc.is_file())
            self.assertIn("önemli not", new_doc.read_text(encoding="utf-8"))

            # Symlink target must be rejected fail-closed even with force overwrite
            decoy = base / "decoy.txt"
            decoy.write_text("do-not-touch", encoding="utf-8")
            sym_target = base / "sym.conf"
            sym_target.write_text("orig=1\n", encoding="utf-8")
            sym_entry = mgr.record_reversible_change(sym_target, "orig=2\n", tool="editor", reason="Değişiklik")
            sym_target.unlink()
            sym_target.symlink_to(decoy)
            sym_res = mgr.rollback_entry(sym_entry["tx_id"], approved=True, allow_overwrite_external=True)
            self.assertFalse(sym_res["ok"])
            self.assertEqual(decoy.read_text(encoding="utf-8"), "do-not-touch")

            # Prune preserves active committed entries while removing already rolled-back ones
            done_file = base / "done.conf"
            done_file.write_text("x=1\n", encoding="utf-8")
            done_entry = mgr.record_reversible_change(done_file, "x=2\n", tool="editor", reason="Geri alınacak")
            self.assertTrue(mgr.rollback_entry(done_entry["tx_id"])["ok"])
            pruned = mgr.prune_old_rollbacks(keep_latest=0, only_completed=True)
            self.assertTrue(pruned["ok"])
            self.assertGreaterEqual(pruned["removed_count"], 1)
            remaining_ids = {e["tx_id"] for e in mgr.list_entries()}
            self.assertNotIn(done_entry["tx_id"], remaining_ids)
            self.assertIn(entry["tx_id"], remaining_ids)


class PrivacyCenterTests(unittest.TestCase):
    def _setup_populated_profile(self, base: Path) -> tuple[Path, Path, Path, Preferences]:
        runtime = base / "runtime"
        runtime.mkdir(mode=0o700)
        memory_dir = base / "personal"
        memory_dir.mkdir(mode=0o700)
        portal_dir = runtime / "screen-portal"
        portal_dir.mkdir(mode=0o700)

        prefs = Preferences(runtime)
        prefs.set(
            chatProvider="codex",
            selectedMode="Root",
            autoOpenApps=True,
            wakeWordEnabled=True,
            voiceEnabled=True,
            screenSharingAllowed=True,
            freeQuotaSaverEnabled=True,
            openrouterFreeConfigured=True,
            braveConfigured=True,
            startupBriefingEnabled=True,
            desktopNotifications=True,
            shareMetrics=False,
            accountProfiles={
                "codex": {
                    "email": "private.owner@example.com",
                    "name": "Owner",
                    "plan": "plus",
                    "workspace": "",
                    "tier_id": "",
                }
            },
        )

        # Populate fake portal restore tokens (NEVER touch real system portal tokens!)
        for fname, secret_tok in (
            ("remote-desktop.json", "SUPER-SECRET-PORTAL-TOKEN-99999"),
            ("screen-share.json", "ANOTHER-SECRET-PORTAL-TOKEN-88888"),
            ("screencast.json", "SCREENCAST-SECRET-TOKEN-77777"),
        ):
            (portal_dir / fname).write_text(
                json.dumps({"version": 1, "token": secret_tok}),
                encoding="utf-8",
            )

        # Populate isolated memory.sqlite3 with personal notes + conversation
        mem_store = MemoryStore(memory_dir)
        mem_store.save_memory("Kısa ve net Türkçe yanıtları tercih ederim.")
        mem_store.append_turn(
            "conv-1",
            [
                {"role": "user", "text": "Merhaba Yaver", "time": "10:00", "status": "ok", "source": "typed"},
                {"role": "assistant", "text": "Merhaba, nasıl yardımcı olabilirim?", "time": "10:00", "status": "ok", "source": "typed"},
            ],
        )
        mem_store.close()

        # Populate isolated learning.sqlite3
        lstore = LearningStore(runtime / "learning" / "learning.sqlite3")
        lstore.close()

        # Populate isolated KnowledgeHub with a sample doc
        docs_dir = base / "sample_docs"
        docs_dir.mkdir()
        sample_doc = docs_dir / "notlar.md"
        sample_doc.write_text("# Deneme Notu\nBu yerel belge silinmemelidir.\n", encoding="utf-8")
        hub = KnowledgeHub(runtime / "knowledge_hub.sqlite3")
        try:
            hub.index_folder(docs_dir)
        finally:
            hub.close()

        # Populate events + research cache + quarantine + rollback
        ev = EventStore(runtime)
        ev.add("search", "Örnek arama olayı")
        ev.close()
        (runtime / "research-cache.sqlite3").write_bytes(b"cache-bytes-123456")
        qdir = runtime / "quarantine" / "q1"
        qdir.mkdir(parents=True)
        (qdir / "item.bin").write_bytes(b"quarantine-payload")

        return runtime, memory_dir, sample_doc, prefs

    def test_summary_honest_data_flow_zero_secrets_and_masked_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime, memory_dir, _, prefs = self._setup_populated_profile(base)

            svc = PrivacyCenterService(runtime, preferences=prefs, memory_dir=memory_dir)
            summary = svc.summary()

            # All 7 categories present
            for key in (
                "connected_providers",
                "local_only_data",
                "external_data_categories",
                "permissions",
                "sharing_preferences",
                "retention_policies",
                "revoke_options",
            ):
                self.assertIn(key, summary)

            serialized = json.dumps(summary, ensure_ascii=False)

            # ZERO secrets / portal tokens / personal email / raw /home/<user> paths!
            self.assertNotIn("SUPER-SECRET-PORTAL-TOKEN-99999", serialized)
            self.assertNotIn("ANOTHER-SECRET-PORTAL-TOKEN-88888", serialized)
            self.assertNotIn("SCREENCAST-SECRET-TOKEN-77777", serialized)
            self.assertNotIn("private.owner@example.com", serialized)
            real_home_str = str(Path.home().resolve())
            if real_home_str.startswith("/home/"):
                self.assertNotIn(real_home_str, serialized)

            # Honest data flow (never makes fake "nothing goes to cloud" claims when cloud provider active)
            ext = summary["external_data_categories"]
            self.assertTrue(ext["any_external_provider_active"])
            self.assertNotIn("hiçbir veri buluta gitmez", ext["honest_summary_tr"].casefold())
            self.assertGreaterEqual(len(ext["can_be_sent"]), 3)
            self.assertGreaterEqual(len(ext["never_sent"]), 4)

            # OpenRouter :free policy explicitly mentions data_collection: deny & max_price: 0
            or_prov = next(p for p in summary["connected_providers"] if p["id"] == "openrouter_free")
            self.assertTrue(or_prov["connected"])
            self.assertIn("data_collection: deny", or_prov["policy_summary_tr"])
            self.assertIn("max_price: 0", or_prov["policy_summary_tr"])

            # Local-only data reports real disk counts/sizes
            mem_entry = next(x for x in summary["local_only_data"] if x["id"] == "personal_memory")
            self.assertTrue(mem_entry["exists"])
            self.assertGreater(mem_entry["size_bytes"], 0)

            # Permission matrix reflects real portal token count, Root mode, wake word, indexed folder
            perms = {p["id"]: p for p in summary["permissions"]}
            self.assertEqual(perms["screen_portal"]["token_count"], 3)
            self.assertTrue(perms["root_mode"]["active"])
            self.assertTrue(perms["voice_wake"]["active"])
            self.assertIn("1 klasör", perms["knowledge_index"]["status_tr"])

    def test_revoke_permissions_and_preserve_personal_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime, memory_dir, sample_doc, prefs = self._setup_populated_profile(base)
            svc = PrivacyCenterService(runtime, preferences=prefs, memory_dir=memory_dir)

            # 1. screen_portal revocation deletes local portal tokens & disables screenSharingAllowed
            res_portal = svc.revoke_permission("screen_portal")
            self.assertTrue(res_portal["ok"])
            self.assertEqual(res_portal["removed_token_files"], 3)
            self.assertFalse((runtime / "screen-portal" / "remote-desktop.json").exists())
            self.assertFalse((runtime / "screen-portal" / "screen-share.json").exists())
            self.assertFalse((runtime / "screen-portal" / "screencast.json").exists())
            self.assertFalse(prefs.values["screenSharingAllowed"])

            # 2. root_mode revocation pulls back to safe Sadece Öneri mode
            res_root = svc.revoke_permission("root_mode")
            self.assertTrue(res_root["ok"])
            self.assertEqual(prefs.values["selectedMode"], "Sadece Öneri")
            self.assertFalse(prefs.values["autoOpenApps"])

            # 3. voice_wake revocation turns off wake word & microphone listening
            res_voice = svc.revoke_permission("voice_wake")
            self.assertTrue(res_voice["ok"])
            self.assertFalse(prefs.values["wakeWordEnabled"])
            self.assertFalse(prefs.values["voiceEnabled"])

            # 4. memory_learning pauses recording WITHOUT deleting existing personal memories!
            res_mem = svc.revoke_permission("memory_learning")
            self.assertTrue(res_mem["ok"])
            self.assertTrue(res_mem["personal_data_preserved"])
            conn = sqlite3.connect(str(memory_dir / "memory.sqlite3"))
            mem_enabled = conn.execute("SELECT enabled FROM settings WHERE id = 1").fetchone()[0]
            mem_count = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            conv_count = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            conn.close()
            self.assertEqual(mem_enabled, 0)
            self.assertEqual(mem_count, 1)
            self.assertEqual(conv_count, 1)

            # Learning DB also paused
            lconn = sqlite3.connect(str(runtime / "learning" / "learning.sqlite3"))
            lsettings = json.loads(lconn.execute("SELECT settings_json FROM learning_settings WHERE id = 1").fetchone()[0])
            lconn.close()
            self.assertFalse(lsettings["enabled"])

            # 5. knowledge_index clears FTS5 index WITHOUT touching real document on disk!
            res_hub = svc.revoke_permission("knowledge_index")
            self.assertTrue(res_hub["ok"])
            self.assertTrue(res_hub["cleared"])
            self.assertTrue(sample_doc.is_file())
            self.assertIn("silinmemelidir", sample_doc.read_text(encoding="utf-8"))

            after = svc.summary()
            after_perms = {p["id"]: p for p in after["permissions"]}
            self.assertFalse(after_perms["screen_portal"]["active"])
            self.assertFalse(after_perms["root_mode"]["active"])
            self.assertFalse(after_perms["voice_wake"]["active"])
            self.assertFalse(after_perms["memory_learning"]["active"])
            self.assertFalse(after_perms["knowledge_index"]["active"])

            # 6. Cleanup actions work safely
            c1 = svc.run_cleanup("clear_cache")
            self.assertTrue(c1["ok"])
            self.assertFalse((runtime / "research-cache.sqlite3").exists())

            c2 = svc.run_cleanup("clear_search_history")
            self.assertTrue(c2["ok"])
            after2 = svc.summary()
            self.assertEqual(after2["retention_policies"]["event_log_count"], 0)
            # Personal memories STILL untouched after cleanups!
            self.assertEqual(after2["retention_policies"]["memory_note_count"], 1)


class PrivacyRollbackQmlTests(unittest.TestCase):
    def test_privacy_rollback_panel_loads_with_zero_errors_and_zero_warnings_in_both_themes(self) -> None:
        qml_path = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui" / "PrivacyRollbackPanel.qml"
        self.assertTrue(qml_path.is_file())

        # Build realistic payloads from real PrivacyCenterService & RollbackManager in a temp dir
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            prefs = Preferences(runtime)
            prefs.set(chatProvider="codex", selectedMode="Root", wakeWordEnabled=True, freeQuotaSaverEnabled=True)
            svc = PrivacyCenterService(runtime, preferences=prefs)
            summary_json = json.dumps(svc.summary(), ensure_ascii=False)

            rb_mgr = RollbackManager(runtime, enforce_isolation=False)
            f1 = base / "demo.conf"
            f1.write_text("a=1\n", encoding="utf-8")
            rb_mgr.record_reversible_change(f1, "a=2\n", tool="editor", reason="Örnek ayar değişikliği")
            f2 = base / "edited.conf"
            f2.write_text("b=1\n", encoding="utf-8")
            rb_mgr.record_reversible_change(f2, "b=2\n", tool="editor", reason="Sonradan değişen ayar")
            f2.write_text("b=3_user_edit\n", encoding="utf-8")
            rb_mgr.record_irreversible_action(
                category="external_send",
                title="E-posta gönderimi",
                reason_tr="Harici sunucuya iletildi; geri alınamaz.",
                tool="mail_tool",
            )
            entries_json = json.dumps(rb_mgr.list_entries(), ensure_ascii=False)

        code = f"""
import json, sys
from PySide6.QtCore import QObject, Property, Slot, QUrl, qInstallMessageHandler, QtMsgType
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent

warnings = []
def _handler(mode, ctx, msg):
    if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
        if "QFontDatabase" in msg or "Fontconfig" in msg:
            return
        warnings.append(msg)

SUMMARY = json.loads({summary_json!r})
ENTRIES = json.loads({entries_json!r})

class DummyBackend(QObject):
    def __init__(self, theme_name):
        super().__init__()
        self._theme = theme_name
    @Property(str, constant=True)
    def themeName(self): return self._theme
    @Property(bool, constant=True)
    def reducedMotion(self): return True
    @Property("QVariantMap", constant=True)
    def privacySummary(self): return SUMMARY
    @Property("QVariantList", constant=True)
    def rollbackEntries(self): return ENTRIES
    @Property(str, constant=True)
    def privacyRollbackStatus(self): return "Güncel durum yüklendi."
    @Slot()
    def refreshPrivacyRollback(self): pass
    @Slot(str)
    def revokePrivacyPermission(self, perm_id): pass
    @Slot(str)
    def runPrivacyCleanup(self, action_id): pass
    @Slot(str, bool, bool)
    def rollbackEntry(self, tx_id, approved, allow_overwrite): pass

qInstallMessageHandler(_handler)
app = QGuiApplication(["qml-privacy-rollback-check"])
for theme_name in ("obsidian", "sandstone"):
    engine = QQmlApplicationEngine()
    backend = DummyBackend(theme_name)
    engine.rootContext().setContextProperty("backend", backend)
    comp = QQmlComponent(engine, QUrl.fromLocalFile({str(qml_path)!r}))
    if comp.status() != QQmlComponent.Ready:
        print("ERRORS:", theme_name, [e.toString() for e in comp.errors()])
        sys.exit(2)
    obj = comp.create()
    if obj is None:
        print("CREATE_FAILED:", theme_name, [e.toString() for e in comp.errors()])
        sys.exit(3)
    obj.setProperty("width", 780)
    obj.setProperty("embedded", theme_name == "sandstone")
    obj.setProperty("activeTab", 0)
    app.processEvents()
    obj.setProperty("activeTab", 1)
    app.processEvents()
if warnings:
    print("WARNINGS:", warnings)
    sys.exit(4)
print("QML_PRIVACY_ROLLBACK_OK")
"""
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        proc = subprocess.run(
            [sys.executable, "-c", code],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=25,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"PrivacyRollbackPanel.qml doğrulama başarısız:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}",
        )
        self.assertIn("QML_PRIVACY_ROLLBACK_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
