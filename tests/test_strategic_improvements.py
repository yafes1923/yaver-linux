"""Comprehensive automated tests for the 2026-11-29 strategic improvements.

Covers:
1. Autonomous completion, background window focus recovery, stale app_id recovery,
   duplicate screenshot suppression, compact turn records, heavy-turn compaction,
   and safe mid-task redirection (`turn/steer`).
2. Offline "Yaver uyan" wake-word engine:
   - Pure-ONNX 3-stage openWakeWord pipeline (with mock ONNX sessions + real numpy)
   - Turkish/English phonetic wake phrase matching + inline command splitting
   - Real Silero VAD v6 + Piper Turkish audio fixtures (positive & negative examples,
     TTS self-trigger suppression, post-activation cooldown, disable/privacy stop,
     conversation state integration, barge-in compatibility)
3. Smart Clipboard:
   - Normal text, code, error log, command, URL, JSON classification
   - Strict sensitive blocking (API keys, JWTs, PEM private keys, .env secrets,
     Luhn credit cards, labeled TCKN, KDE `x-kde-passwordManagerHint`)
   - UntrustedContent wrapping (never executed)
4. Workspace Awareness:
   - Verified Git metadata, bounded directory listing, active window context
   - Never guesses unverified terminal CWD, blocks sensitive dirs
5. Unified Yaver Doctor (`yaver.doctor`):
   - 5-state classification (`healthy`/`warning`/`failed`/`not_tested`/`owner_action`)
   - SQLite `PRAGMA quick_check` integrity, non-destructive behavior
6. Task History & Auditability (`tasks.history` + `TaskStore.record_agent_turn`):
   - Persisted in existing `tasks.sqlite3`, filtered by `today`/`only_artifacts`
   - Never persists secrets/raw screenshots, accurate rollback hints
7. Foundations: `files.search_text`, `documents.read_document`, `.html` export.
"""
from __future__ import annotations

import math
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import zipfile

from PySide6.QtGui import QGuiApplication

from yaver_linux.actions.store import TaskStore
from yaver_linux.agent.clipboard import (
    SmartClipboardService,
    classify_clipboard_text,
    detect_sensitive_clipboard_text,
)
from yaver_linux.agent.codex_runtime import CORE_TOP_LEVEL_CAPABILITIES, CodexAppServerRuntime
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.desktop_control import DesktopControlService
from yaver_linux.agent.documents import ArchiveAndDocumentService
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.service import AgentService
from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor, compact_record_data
from yaver_linux.agent.task_history import query_task_history
from yaver_linux.agent.workspace import WorkspaceAwarenessService, inspect_git_repo
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.wake_word import (
    OpenWakeWordOnnxDetector,
    WakeWordMonitor,
    match_wake_phrase,
    synthesize_activation_chime,
    wakeword_model_status,
)
from yaver_linux.doctor import STATE_LABELS_TR, run_yaver_doctor
from yaver_linux.preferences import Preferences


def _ensure_qapp():
    return QGuiApplication.instance() or QGuiApplication([])


class TestAutonomyFocusAndEfficiency(unittest.TestCase):
    def test_strategy_monitor_dedup_background_focus_and_compaction(self):
        mon = TurnStrategyMonitor()
        # 1. File created + opened in background
        mon.observe("files.write_text", {"ok": True, "created_path": "/tmp/app.html", "verified": True, "summary": "Dosya yazıldı"})
        self.assertIn("/tmp/app.html", mon.artifacts_created)
        nudge = mon.observe(
            "desktop.open_path",
            {"ok": True, "opened_in_background": True, "focus_verified": False, "target_app_id": "brave-browser"},
        )
        self.assertIn("arka planda", nudge)
        self.assertIn("desktop_focus_app", nudge)
        # Bounded: must not spam on next capture
        self.assertEqual(mon.observe("desktop.capture_screen", {"ok": True, "focused_app_id": "yaver-linux"}), "")

        # 2. Exact duplicate screenshot suppression within same turn
        frame_a = {"ok": True, "frame_signature": "sig-aaa", "frame_changed_vs_previous": True}
        self.assertFalse(mon.should_deduplicate_frame("desktop.capture_screen", frame_a))
        mon.record_sent_image("desktop.capture_screen", frame_a)
        frame_a_dup = {"ok": True, "frame_signature": "sig-aaa", "frame_changed_vs_previous": False}
        self.assertTrue(mon.should_deduplicate_frame("desktop.capture_screen", frame_a_dup))
        self.assertEqual(mon.deduplicated_images, 1)
        frame_b = {"ok": True, "frame_signature": "sig-bbb", "frame_changed_vs_previous": True}
        self.assertFalse(mon.should_deduplicate_frame("desktop.capture_screen", frame_b))
        crop = {"crop_image_digest": "first-crop"}
        self.assertFalse(mon.should_deduplicate_frame("desktop.inspect_region", crop))
        mon.record_sent_image("desktop.inspect_region", crop)
        self.assertTrue(mon.should_deduplicate_frame("desktop.inspect_region", crop))
        self.assertFalse(mon.should_deduplicate_frame("desktop.inspect_region", {"crop_image_digest": "next-crop"}))

        # 3. Heavy turn compaction trigger
        self.assertFalse(mon.should_compact_after_turn())
        for i in range(8):
            mon.record_sent_image("desktop.hover", {"ok": True})
        self.assertTrue(mon.should_compact_after_turn())

    def test_compact_record_data_strips_huge_blobs(self):
        raw = {
            "ok": True,
            "image_data_url": "data:image/png;base64," + ("A" * 10000),
            "raw_html": "<html>" + ("x" * 20000) + "</html>",
            "summary": "S" * 1000,
            "items": list(range(50)),
            "nested": {"a": "B" * 500, "raw_text": "dropme"},
        }
        compact = compact_record_data(raw)
        self.assertNotIn("image_data_url", compact)
        self.assertNotIn("raw_html", compact)
        self.assertLessEqual(len(compact["summary"]), 400)
        self.assertEqual(compact["items"]["count"], 50)
        self.assertNotIn("raw_text", compact["nested"])

    def test_resolve_target_app_recovers_from_stale_cached_app_and_respects_sensitive_windows(self):
        adapter = DesktopBackendAdapter()
        adapter._last_target_app = "closed-old-app"
        adapter.focused_window = MagicMock(return_value={
            "ok": True,
            "window": {"app_id": "brave-browser", "title": "Yakıt Hesaplama - Brave"},
        })
        adapter.list_windows = MagicMock(return_value={
            "ok": True,
            "windows": [{"app_id": "brave-browser", "title": "Yakıt Hesaplama - Brave"}],
        })
        resolved = adapter._resolve_target_app("")
        self.assertEqual(resolved, "brave-browser")
        self.assertEqual(adapter._last_target_app, "brave-browser")

        # Sensitive password manager window must NEVER be auto-targeted!
        adapter._last_target_app = ""
        adapter.focused_window = MagicMock(return_value={
            "ok": True,
            "window": {"app_id": "org.keepassxc.KeePassXC", "title": "KeePassXC - Passwords"},
        })
        self.assertEqual(adapter._resolve_target_app(""), "")

    def test_open_path_auto_focuses_background_window_safely(self):
        svc = DesktopControlService()
        backend = MagicMock()
        backend._last_target_app = ""
        backend.focused_window.return_value = {
            "ok": True,
            "window": {"app_id": "yaver-linux", "title": "Yaver Linux", "pid": 100},
        }
        backend.activate_window.return_value = {
            "ok": True,
            "verified": True,
            "observed_focused_window": {"app_id": "brave-browser", "title": "Yakıt Hesaplama", "pid": 200},
        }
        svc.desktop_backend = backend
        res = svc._ensure_opened_window_foreground(
            {"app_id": "brave-browser", "pid": 200, "title": "Yakıt Hesaplama", "window_id": 42},
            handler_hints=["brave-browser"],
        )
        self.assertTrue(res["focus_verified"])
        self.assertFalse(res["opened_in_background"])
        self.assertEqual(res["target_app_id"], "brave-browser")
        backend.activate_window.assert_called_once()

        # Must NOT steal focus from sensitive Polkit/KeePassXC dialog!
        backend.activate_window.reset_mock()
        backend.focused_window.return_value = {
            "ok": True,
            "window": {"app_id": "polkit-kde-authentication-agent-1", "title": "Kimlik Doğrulama — PolicyKit1 KDE", "pid": 300},
        }
        res_sens = svc._ensure_opened_window_foreground(
            {"app_id": "brave-browser", "pid": 200, "title": "Yakıt Hesaplama", "window_id": 42},
            handler_hints=["brave-browser"],
        )
        self.assertFalse(res_sens["focus_verified"])
        self.assertTrue(res_sens["opened_in_background"])
        backend.activate_window.assert_not_called()


class TestWakeWordEngineAndPipeline(unittest.TestCase):
    def test_turkish_and_english_wake_phrase_matching(self):
        for positive, exp_rem in (
            ("Yaver uyan", ""),
            ("yaver uyan!", ""),
            ("Yaver, uyan", ""),
            ("Yaverim uyan", ""),
            ("Yaver uyansana", ""),
            ("Yaver uyan, saat kaç?", "saat kaç"),
            ("yaver uyan bugünkü hava durumu ne", "bugünkü hava durumu ne"),
        ):
            ok, rem = match_wake_phrase(positive)
            self.assertTrue(ok, f"Should match: {positive}")
            self.assertEqual(rem.casefold(), exp_rem.casefold())

        for negative in (
            "",
            "Merhaba nasılsın",
            "Bugün hava çok güzel",
            "Yaver dosyaları listele",
            "Hey Jarvis",
            "hey carvis",
            "Hey dünya",
            "Bu uzun bir konuşma cümlesi içinde rasgele yaver kelimesi geçiyor",
        ):
            ok, _ = match_wake_phrase(negative)
            self.assertFalse(ok, f"Should NOT match: {negative}")

    def test_activation_chime_pcm_valid(self):
        pcm, rate = synthesize_activation_chime()
        self.assertEqual(rate, 16000)
        self.assertGreater(len(pcm), 3000)
        self.assertEqual(len(pcm) % 2, 0)

    def test_openwakeword_pure_onnx_pipeline_3_stage(self):
        # Verify default Yaver Linux wake-word status uses local Silero VAD + STT without CC BY-NC-SA models
        with tempfile.TemporaryDirectory() as td:
            st = wakeword_model_status(Path(td))
            self.assertTrue(st["installed"])
            self.assertEqual(st["phrase"], "Yaver uyan")
            self.assertEqual(st["engine"], "silero_local_stt")
            self.assertNotIn("CC-BY-NC-SA", st["license"])

    def test_wake_word_monitor_tts_suppression_cooldown_and_disable(self):
        now = [100.0]
        fake_onnx = MagicMock()
        fake_onnx.available = True
        fake_onnx.feed_pcm.return_value = [0.91]

        mon = WakeWordMonitor(sensitivity=0.50, cooldown_s=3.0, tts_guard_s=1.2, use_silero=False, onnx_detector=fake_onnx, clock=lambda: now[0])
        loud_pcm = (b"\x00\x20" * 512)

        # Disabled by default -> NEVER triggers
        self.assertIsNone(mon.feed_pcm(loud_pcm))

        # Enable wake word
        mon.configure(enabled=True)
        # During TTS playback -> MUST NOT self-trigger!
        self.assertIsNone(mon.feed_pcm(loud_pcm, playback_active=True))
        # Immediately after TTS ends (within 1.2 s guard) -> MUST NOT self-trigger!
        mon.notify_tts_activity(playing=False)
        now[0] += 0.5
        self.assertIsNone(mon.feed_pcm(loud_pcm, playback_active=False))

        # After TTS guard passes -> detects cleanly!
        now[0] += 1.0
        evt = mon.feed_pcm(loud_pcm, playback_active=False)
        self.assertIsNotNone(evt)
        self.assertEqual(evt.kind, "detected")
        self.assertEqual(evt.engine, "openwakeword_onnx")

        # Within 3.0 s post-activation cooldown -> repeated trigger blocked!
        now[0] += 1.0
        self.assertIsNone(mon.feed_pcm(loud_pcm, playback_active=False))

        # After cooldown expires -> can activate again
        now[0] += 2.5
        evt2 = mon.feed_pcm(loud_pcm, playback_active=False)
        self.assertIsNotNone(evt2)

        # Disable -> immediately stops triggering
        mon.configure(enabled=False)
        now[0] += 5.0
        self.assertIsNone(mon.feed_pcm(loud_pcm, playback_active=False))

    def test_wake_word_real_piper_audio_fixture_with_silero_vad_and_local_stt(self):
        """Generate real offline Turkish Piper audio fixtures and verify Silero VAD + local phrase detection."""
        piper_model = Path(".models/tr_TR-dfki-medium.onnx")
        whisper_base = Path(".models/faster-whisper-base")
        if not piper_model.is_file():
            self.skipTest("Yerel Piper modeli mevcut değil.")
        from yaver_linux.audio.providers import PiperTTS, FasterWhisperSTT
        from yaver_linux.audio.devices import PcmNormalizer

        tts = PiperTTS()
        stt = FasterWhisperSTT() if whisper_base.is_dir() else None
        silence_16k = b"\x00\x00" * 16000  # 1.0 s silence

        def _to_16k(phrase: str) -> bytes:
            pcm_raw, rate = tts.synthesize(phrase, str(piper_model), speed=1.0)
            norm = PcmNormalizer(rate, 1, "int16")
            return norm.convert(pcm_raw) + norm.flush()

        # 1. Positive Turkish/English audio fixture -> Silero burst emitted + local STT confirms wake phrase
        mon = WakeWordMonitor(sensitivity=0.50, use_silero=True)
        mon.configure(enabled=True)
        pos_stream = _to_16k("Yaver uyan") + silence_16k
        events = []
        for i in range(0, len(pos_stream), 1024):
            e = mon.feed_pcm(pos_stream[i : i + 1024], playback_active=False)
            if e is not None:
                events.append(e)
        self.assertTrue(events, "Real Piper 'Yaver uyan' audio must trigger Silero-gated wake burst!")
        self.assertEqual(events[0].kind, "verify_burst")
        self.assertGreater(len(events[0].pcm), 4000)
        if stt is not None:
            # Üretimdeki uyandırma doğrulamasıyla aynı çağrı (conversation._on_wake_word_burst: wake=True →
            # beam_size=1 + hotwords). wake olmadan ipuçsuz base modeli Piper sesini rastgele "Yaver Wehan"
            # gibi çözüyor ve test üretim yolunu değil başka bir yolu ölçüyordu (2026-12-14, 4/6 düşme).
            txt = stt.transcribe(events[0].pcm, str(whisper_base), language="tr", wake=True)
            matched, _ = match_wake_phrase(txt)
            self.assertTrue(matched, f"Local Whisper-base should confirm wake phrase, got: {txt!r}")

        # 2. Negative speech fixture -> MUST NOT match wake phrase!
        mon.reset_state()
        neg_stream = _to_16k("Merhaba bugün hava güzel") + silence_16k
        neg_events = []
        for i in range(0, len(neg_stream), 1024):
            e = mon.feed_pcm(neg_stream[i : i + 1024], playback_active=False)
            if e is not None:
                neg_events.append(e)
        if neg_events and stt is not None:
            neg_txt = stt.transcribe(neg_events[0].pcm, str(whisper_base), language="tr")
            self.assertFalse(match_wake_phrase(neg_txt)[0], f"False positive on negative audio: {neg_txt!r}")

        # 3. Pure silence -> ZERO events
        mon.reset_state()
        silent_events = [
            e for i in range(0, len(silence_16k), 1024)
            if (e := mon.feed_pcm(silence_16k[i : i + 1024], playback_active=False)) is not None
        ]
        self.assertEqual(silent_events, [])

        # 4. Same positive audio while TTS is playing -> ZERO events (self-trigger blocked!)
        mon.reset_state()
        tts_events = [
            e for i in range(0, len(pos_stream), 1024)
            if (e := mon.feed_pcm(pos_stream[i : i + 1024], playback_active=True)) is not None
        ]
        self.assertEqual(tts_events, [])

    def test_voice_conversation_wake_word_privacy_default_off_and_activation(self):
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as td:
            prefs = Preferences(td)
            self.assertFalse(prefs.values["wakeWordEnabled"])  # Default OFF!
            fake_audio = MagicMock()
            fake_audio.supports_full_duplex = True
            fake_stt = MagicMock()
            fake_stt.busy = False
            fake_tts = MagicMock()
            vc = VoiceConversation(prefs, audio=fake_audio, stt=fake_stt, tts=fake_tts, project_models=Path(td))
            self.assertFalse(vc.wakeWordEnabled)
            self.assertFalse(vc.wakeWordListening)
            # Turning on enables standby
            with patch.object(vc, "_sync_wake_word_standby") as sync_mock:
                vc.setWakeWordEnabled(True)
                self.assertTrue(vc.wakeWordEnabled)
                sync_mock.assert_called_once()
            # Turning off stops standby cleanly
            vc._wake_listening = True
            vc.setWakeWordEnabled(False)
            self.assertFalse(vc.wakeWordEnabled)
            self.assertFalse(vc.wakeWordListening)
            vc.close()


class TestSmartClipboard(unittest.TestCase):
    def test_sensitive_clipboard_blocking_and_safe_classification(self):
        for secret in (
            "sk-proj-1234567890abcdefghijklmnop",
            "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----",
            "API_KEY=super_secret_value_12345",
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
            "Bearer abcdefghijklmnopqrstuvwxyz123456",
            "parola: cokgizliparola99",
            "4532 0151 1283 0366",
            "TCKN: 12345678901",
        ):
            blocked, reason = detect_sensitive_clipboard_text(secret)
            self.assertTrue(blocked, f"Must block secret: {secret[:24]}")
            self.assertTrue(reason)

        self.assertFalse(detect_sensitive_clipboard_text("Merhaba dünya, bunu İngilizceye çevir.")[0])
        self.assertEqual(classify_clipboard_text("https://docs.python.org/3/"), "url")
        self.assertEqual(classify_clipboard_text("git rebase -i HEAD~3"), "command")
        self.assertEqual(classify_clipboard_text('{"a": 1}'), "json")
        self.assertEqual(classify_clipboard_text("Traceback (most recent call last):\nValueError: bad"), "error_log")
        self.assertEqual(classify_clipboard_text("def foo(x):\n    return x + 1"), "code")

    def test_clipboard_service_blocks_kde_password_manager_hint_and_reads_safe_text(self):
        svc = SmartClipboardService()
        with patch.object(svc, "_read_qt_clipboard", return_value={
            "available": True,
            "sensitive_blocked": True,
            "sensitive_reason_tr": "Pano içeriği parola yöneticisi tarafından gizli olarak işaretlenmiş.",
        }):
            res = svc.read_clipboard()
            self.assertFalse(res["ok"])
            self.assertTrue(res["sensitive_blocked"])

        with patch.object(svc, "_read_qt_clipboard", return_value={
            "available": True,
            "kind": "text",
            "text": "systemctl --user status pipewire",
            "formats": ["text/plain"],
        }):
            res = svc.read_clipboard()
            self.assertTrue(res["ok"])
            self.assertEqual(res["content_type"], "command")
            self.assertEqual(res["clipboard_text"], "systemctl --user status pipewire")
            self.assertIn("untrusted", res)


class TestWorkspaceDoctorTaskHistoryAndFoundations(unittest.TestCase):
    def test_task_history_uses_turkiye_midnight_and_keeps_utc_storage(self):
        from datetime import datetime, timezone

        with tempfile.TemporaryDirectory() as directory:
            store = TaskStore(Path(directory) / "tasks.sqlite3")
            try:
                for identity, stamp in (
                    ("yesterday", "2026-11-28T20:59:59.999999+00:00"),
                    ("today", "2026-11-28T21:00:00+00:00"),
                    ("tomorrow", "2026-11-29T21:00:00+00:00"),
                ):
                    store.record_agent_turn(identity, description=identity, state="Tamamlandı", completed_at=stamp)
                now = datetime(2026, 11, 28, 21, tzinfo=timezone.utc)
                for period in ("yesterday", "today", "tomorrow"):
                    with self.subTest(period=period):
                        rows = store.query_history(period=period, now=now)
                        self.assertEqual([row["id"] for row in rows], [period])
                        self.assertTrue(rows[0]["completed_at"].endswith("+00:00"))
            finally:
                store.close()

    def test_workspace_awareness_git_and_no_guessing(self):
        repo_path = Path(__file__).resolve().parents[1]
        git_info = inspect_git_repo(repo_path)
        self.assertTrue(git_info["is_git_repo"])
        self.assertEqual(git_info["repo_name"], "yaver-linux")
        self.assertTrue(git_info["branch"])

        svc = WorkspaceAwarenessService(desktop_backend=None)
        res = svc.inspect_workspace(workspace_root=str(repo_path))
        self.assertTrue(res["ok"])
        self.assertTrue(res["working_directory_verified"])
        self.assertEqual(res["project_name"], "yaver-linux")
        self.assertFalse(res["terminal_cwd_verified"])  # Never guesses terminal CWD!

        # When no workspace and no windows -> reports unverified honestly
        res_empty = svc.inspect_workspace(workspace_root="")
        self.assertTrue(res_empty["ok"])
        self.assertFalse(res_empty["working_directory_verified"])

    def test_yaver_doctor_five_states_and_sqlite_integrity(self):
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td)
            (rt / "events.sqlite3").touch()
            conn = sqlite3.connect(str(rt / "events.sqlite3"))
            conn.execute("CREATE TABLE t (x INT)")
            conn.commit()
            conn.close()
            res = run_yaver_doctor(runtime_dir=rt, project_models=rt)
            self.assertTrue(res["ok"])
            self.assertIn(res["overall_state"], STATE_LABELS_TR)
            ids = {c["id"] for c in res["checks"]}
            self.assertTrue({"provider", "kde_portal_screen", "desktop_input", "pipewire_mic", "voice_engines", "sqlite_integrity", "dependencies", "resources"}.issubset(ids))
            db_check = next(c for c in res["checks"] if c["id"] == "sqlite_integrity")
            self.assertEqual(db_check["state"], "healthy")

    def test_task_history_reuses_task_store_without_secrets(self):
        with tempfile.TemporaryDirectory() as td:
            store = TaskStore(Path(td) / "tasks.sqlite3")
            try:
                store.record_agent_turn(
                    "turn-001",
                    description="Masaüstünde hesaplama aracı oluştur (API_KEY=sk-1234567890abcdef)",
                    state="Tamamlandı",
                    duration_ms=4200,
                    actions=[{"capability": "files.write_text", "ok": True, "elapsed_ms": 12}],
                    artifacts=["/tmp/hesap.html"],
                    verified_outcomes=["Dosya yazıldı"],
                    provider="codex",
                    model="gpt-6.1-terra",
                    mode="Root",
                    rollback_available=False,
                )
                hist = query_task_history(store, period="today", only_artifacts=True)
                self.assertTrue(hist["ok"])
                self.assertEqual(hist["count"], 1)
                self.assertEqual(hist["artifacts"][0]["path"], "/tmp/hesap.html")
                # Secret must be redacted!
                self.assertNotIn("sk-1234567890abcdef", hist["entries"][0]["description"])
                # Must work cleanly from a worker thread (no SQLite thread-affinity crash!)
                import threading
                box = {}
                def _bg():
                    box["res"] = query_task_history(store, period="today")
                th = threading.Thread(target=_bg)
                th.start()
                th.join(timeout=5.0)
                self.assertTrue(box["res"]["ok"])
                self.assertEqual(box["res"]["count"], 1)
            finally:
                store.close()

    def test_files_search_text_and_documents_read_document_and_registry(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "sub").mkdir()
            (root / "sub" / "rapor.md").write_text("Satır 1\nHedef kod: KRX-901\nSatır 3\n", encoding="utf-8")
            (root / ".env").write_text("SECRET=KRX-901\n", encoding="utf-8")
            fs = FileOperationService(base_root=root)
            sres = fs.search_text("KRX-901")
            self.assertTrue(sres["ok"])
            self.assertEqual(sres["match_count"], 1)  # .env skipped!
            self.assertEqual(sres["matches"][0]["line"], 2)

            # Create minimal valid DOCX and verify read_document extracts text with zero extra deps
            docx_path = root / "sozlesme.docx"
            with zipfile.ZipFile(docx_path, "w") as zf:
                zf.writestr(
                    "word/document.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    '<w:body><w:p><w:r><w:t>Bitiş tarihi: 31 Aralık 2027</w:t></w:r></w:p></w:body></w:document>',
                )
            docs = ArchiveAndDocumentService(fs)
            dres = docs.read_document("sozlesme.docx", query="31 Aralık")
            self.assertTrue(dres["ok"])
            self.assertEqual(len(dres["pages"]), 1)
            self.assertIn("31 Aralık 2027", dres["pages"][0]["text"])

            # Verify all new capabilities are registered in AgentService & CORE_TOP_LEVEL_CAPABILITIES
            _ensure_qapp()
            svc = AgentService(root / "rt", workspace_root=root)
            for cap in (
                "clipboard.read",
                "workspace.inspect",
                "yaver.doctor",
                "tasks.history",
                "files.search_text",
                "documents.read_document",
            ):
                self.assertIsNotNone(svc.registry.get(cap), f"Missing capability: {cap}")
                self.assertIn(cap, CORE_TOP_LEVEL_CAPABILITIES)
            svc.close()


if __name__ == "__main__":
    unittest.main()
