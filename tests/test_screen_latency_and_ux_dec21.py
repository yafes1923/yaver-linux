"""2026-12-21: Bölüm 3 (Ekran anlama gecikme optimizasyonu, bölge OCR önbelleği, taze ekran
bağlamı yeniden kullanımı, kısa zamirli takip bağlamı) & Bölüm 4 (Doğal, sakin, hızlı durum
iletişimi ve tekil ilerleme göstergesi) odaklı birim testleri.
"""
from __future__ import annotations

import io
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.observation import compute_window_fingerprint
from yaver_linux.rich_content import _TOOL_PROGRESS_MAP, friendly_tool_progress
from yaver_linux.screen_awareness import (
    build_screen_turn_directive,
    classify_screen_intent,
    gather_screen_awareness,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
UI_DIR = REPO_ROOT / "src" / "yaver_linux" / "ui"


def _make_frame_bytes(color=(42, 98, 174), *, accent=(240, 220, 40), size=(640, 400)) -> bytes:
    img = Image.new("RGB", size, color)
    px = img.load()
    for y in range(20, min(size[1], 120), 4):
        for x in range(20, min(size[0], 160), 4):
            px[x, y] = accent
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakePortal:
    def __init__(self, frame_bytes: bytes, *, generation: int = 3):
        self.active = True
        self.locked = False
        self.generation = generation
        self.streams = [(10, {"logical_size": [640, 400], "position": [0, 0]})]
        self._live_stream = SimpleNamespace(running=True, has_active_consumer=True, _adaptive_ondemand=False)
        self.frame_bytes = frame_bytes
        self.seq = 1
        self.latest_calls = 0

    def latest_frame(self, **_kw):
        self.latest_calls += 1
        self.seq += 1
        return (self.seq, time.monotonic(), self.frame_bytes)


class RegionOcrCacheTests(unittest.TestCase):
    def test_cursor_crop_ocr_cache_hits_on_unchanged_pixels_and_invalidates_on_change_or_mutation(self) -> None:
        frame_a = _make_frame_bytes((30, 80, 140), accent=(250, 240, 200))
        frame_b = _make_frame_bytes((150, 40, 40), accent=(20, 250, 80))
        portal = _FakePortal(frame_a, generation=7)
        adapter = DesktopBackendAdapter(portal_session=portal, enable_mcp=False)
        adapter.focused_window = lambda **_k: {
            "ok": True,
            "window": {
                "window_id": 101,
                "app_id": "org.kde.kate",
                "title": "belge.txt",
                "bounds": {"x": 0, "y": 0, "width": 640, "height": 400},
            },
        }

        ocr_calls: list[int] = []

        def _fake_ocr(_png: bytes, **_kw):
            ocr_calls.append(len(_png))
            return {"ok": True, "text": f"OCR metin #{len(ocr_calls)}", "backend": "rapidocr", "duration_ms": 42}

        with patch("yaver_linux.agent.ocr.extract_text_from_png", side_effect=_fake_ocr):
            r1 = adapter._crop_around_cursor(100, 100, run_ocr=True)
            self.assertTrue(r1["crop_included"])
            self.assertFalse(r1["ocr_cache_hit"])
            self.assertEqual(r1["ocr_text"], "OCR metin #1")
            self.assertEqual(len(ocr_calls), 1)

            # Same pixels -> 0 ms cache hit, ZERO additional RapidOCR calls
            r2 = adapter._crop_around_cursor(100, 100, run_ocr=True)
            self.assertTrue(r2["crop_included"])
            self.assertTrue(r2["ocr_cache_hit"])
            self.assertEqual(r2["ocr_duration_ms"], 0)
            self.assertEqual(r2["ocr_text"], "OCR metin #1")
            self.assertEqual(len(ocr_calls), 1)

            # Different pixels -> cache miss -> fresh OCR
            portal.frame_bytes = frame_b
            r3 = adapter._crop_around_cursor(100, 100, run_ocr=True)
            self.assertFalse(r3["ocr_cache_hit"])
            self.assertEqual(r3["ocr_text"], "OCR metin #2")
            self.assertEqual(len(ocr_calls), 2)

            # Desktop mutation deterministically wipes _region_ocr_cache
            adapter._notify_desktop_mutation("click")
            self.assertEqual(len(adapter._region_ocr_cache), 0)
            r4 = adapter._crop_around_cursor(100, 100, run_ocr=True)
            self.assertFalse(r4["ocr_cache_hit"])
            self.assertEqual(len(ocr_calls), 3)

            # clear_raw_frame_cache also wipes _region_ocr_cache
            adapter.clear_raw_frame_cache()
            self.assertEqual(len(adapter._region_ocr_cache), 0)

    def test_capture_authorized_screen_reuses_content_signed_ocr_cache_and_bounds_lru_to_16(self) -> None:
        frame_a = _make_frame_bytes((24, 60, 110))
        portal = _FakePortal(frame_a, generation=9)
        adapter = DesktopBackendAdapter(portal_session=portal, enable_mcp=False)
        adapter.focused_window = lambda **_k: {
            "ok": True,
            "window": {
                "window_id": 202,
                "app_id": "org.kde.konsole",
                "title": "Konsole",
                "bounds": {"x": 0, "y": 0, "width": 640, "height": 400},
            },
        }
        calls = 0

        def _fake_ocr(_raw: bytes, **_kw):
            nonlocal calls
            calls += 1
            return {"ok": True, "text": "ERR_TIMEOUT 504", "backend": "rapidocr", "duration_ms": 1800}

        with patch("yaver_linux.agent.ocr.extract_text_from_png", side_effect=_fake_ocr):
            c1 = adapter.capture_authorized_screen(fresh=True, run_ocr=True)
            self.assertTrue(c1["ok"])
            self.assertFalse(c1["ocr_cache_hit"])
            self.assertEqual(calls, 1)

            # Even with a higher frame_seq, identical pixels hit content-signed OCR cache at 0 ms!
            c2 = adapter.capture_authorized_screen(fresh=True, run_ocr=True)
            self.assertTrue(c2["ok"])
            self.assertTrue(c2["ocr_cache_hit"])
            self.assertEqual(c2["ocr_duration_ms"], 0)
            self.assertEqual(c2["ocr_text"], "ERR_TIMEOUT 504")
            self.assertEqual(calls, 1)

        # LRU cap: max 16 entries in RAM
        for i in range(24):
            adapter._store_region_ocr(9, (i * 16, 0, 64, 64), f"chunk-{i}".encode(), text=f"t{i}")
        self.assertLessEqual(len(adapter._region_ocr_cache), 16)


class FreshAwarenessSnapshotReuseTests(unittest.TestCase):
    def test_reuses_fresh_frame_when_unchanged_and_invalidates_on_window_mutation_or_sensitive(self) -> None:
        frame = _make_frame_bytes((35, 95, 160))
        portal = _FakePortal(frame, generation=4)
        adapter = DesktopBackendAdapter(portal_session=portal, enable_mcp=False)

        win_a = {
            "window_id": 50,
            "app_id": "org.kde.dolphin",
            "title": "Belgeler — Dolphin",
            "bounds": {"x": 0, "y": 0, "width": 640, "height": 400},
        }
        win_b = {
            "window_id": 51,
            "app_id": "org.kde.kate",
            "title": "kod.py — Kate",
            "bounds": {"x": 0, "y": 0, "width": 640, "height": 400},
        }
        win_sensitive = {
            "window_id": 52,
            "app_id": "org.keepassxc.KeePassXC",
            "title": "KeePassXC — Kasa Kilidini Aç",
            "bounds": {"x": 0, "y": 0, "width": 640, "height": 400},
        }
        current_win = [win_a]
        adapter.focused_window = lambda **_k: {"ok": True, "window": dict(current_win[0])}

        cap = adapter.capture_authorized_screen(fresh=True, run_ocr=False)
        self.assertTrue(cap["ok"])
        self.assertIsNotNone(adapter._last_awareness_snapshot)

        # 1) Unchanged window within 2.5s -> reuses snapshot without portal capture
        fp_a = compute_window_fingerprint(win_a)
        reused = adapter.get_cached_fresh_frame_if_unchanged(max_age_s=2.5, expected_window_fp=fp_a)
        self.assertIsNotNone(reused)
        self.assertTrue(reused["reused_awareness_snapshot"])
        self.assertTrue(reused["screen_verified"])
        self.assertLessEqual(reused["frame_age_s"], 2.5)

        # 2) TTL cap: snapshot older than 2.5s MUST be rejected even if caller passes max_age_s=10.0
        adapter._last_awareness_snapshot["captured_mono"] = time.monotonic() - 3.0
        self.assertIsNone(adapter.get_cached_fresh_frame_if_unchanged(max_age_s=10.0, expected_window_fp=fp_a))
        self.assertIsNone(adapter._last_awareness_snapshot)

        # Re-capture on win_a, then test window change invalidation
        adapter.capture_authorized_screen(fresh=True, run_ocr=False)
        self.assertIsNotNone(adapter._last_awareness_snapshot)
        current_win[0] = win_b
        self.assertIsNone(adapter.get_cached_fresh_frame_if_unchanged(max_age_s=2.5))
        self.assertIsNone(adapter._last_awareness_snapshot)

        # Re-capture on win_b, then test mutation invalidation
        adapter.capture_authorized_screen(fresh=True, run_ocr=False)
        self.assertIsNotNone(adapter._last_awareness_snapshot)
        adapter._notify_desktop_mutation("type_text")
        self.assertIsNone(adapter._last_awareness_snapshot)
        self.assertIsNone(adapter.get_cached_fresh_frame_if_unchanged(max_age_s=2.5))

        # Re-capture on win_b, then switch to sensitive window -> MUST refuse & wipe RAM cache!
        adapter.capture_authorized_screen(fresh=True, run_ocr=False)
        self.assertIsNotNone(adapter._last_awareness_snapshot)
        current_win[0] = win_sensitive
        self.assertIsNone(adapter.get_cached_fresh_frame_if_unchanged(max_age_s=2.5))
        self.assertIsNone(adapter._last_awareness_snapshot)
        self.assertIsNone(adapter._last_raw_frame)

        # Re-capture on win_a, then lock portal -> MUST refuse & wipe
        current_win[0] = win_a
        adapter.capture_authorized_screen(fresh=True, run_ocr=False)
        portal.locked = True
        self.assertIsNone(adapter.get_cached_fresh_frame_if_unchanged(max_age_s=2.5))
        self.assertIsNone(adapter._last_awareness_snapshot)


class ErrorFixMultimodalAndDirectiveTests(unittest.TestCase):
    def test_error_fix_skips_cold_ocr_for_multimodal_and_reuses_fresh_cached_frame(self) -> None:
        capture_calls: list[tuple[bool, bool]] = []
        cached_frame = {
            "ok": True,
            "screen_verified": True,
            "is_stale": False,
            "captured_at": time.time(),
            "frame_age_s": 0.4,
            "image_data_url": "data:image/jpeg;base64,REUSED",
            "ocr_text": "",
        }

        class _MultimodalBackend:
            portal_session = SimpleNamespace(active=True)

            def __init__(self, *, has_cached: bool = False):
                self._has_cached = has_cached

            def get_cursor_context(self, *, include_crop=True, cancel_event=None):
                return {
                    "ok": True,
                    "cursor": {"x": 400, "y": 300},
                    "window_under_cursor": {"window_id": 9, "app_id": "brave-browser", "title": "Hata Ekranı"},
                    "element_under_cursor": None,
                }

            def get_app_state(self, **_kw):
                return {"ok": True, "accessibility_unavailable": True, "state": {"accessibility_tree": []}}

            def get_cached_fresh_frame_if_unchanged(self, *, max_age_s=2.5, expected_window_fp="", require_ocr=False, cancel_event=None):
                if self._has_cached and not require_ocr:
                    return dict(cached_frame)
                return None

            def capture_authorized_screen(self, *, fresh=False, run_ocr=False, max_frame_age_s=4.0, cancel_event=None):
                capture_calls.append((fresh, run_ocr))
                return {
                    "ok": True,
                    "screen_verified": True,
                    "is_stale": False,
                    "captured_at": time.time(),
                    "frame_age_s": 0.15,
                    "image_data_url": "data:image/jpeg;base64,FRESH",
                    "ocr_text": "ERR_502" if run_ocr else "",
                }

        # 1) Default multimodal model -> skips full-screen OCR (run_ocr=False)
        aw_mm = gather_screen_awareness(_MultimodalBackend(has_cached=False), "Şu hatayı çöz")
        self.assertEqual(capture_calls, [(True, False)])
        self.assertTrue(aw_mm["screen_verified"])
        self.assertTrue(aw_mm["visual_frame_verified"])
        directive = build_screen_turn_directive(aw_mm, max_chars=600)
        self.assertLessEqual(len(directive), 600)
        self.assertIn("Taze ekran görüntüsü doğrudan eklendi", directive)
        self.assertIn("desktop_capture_screen", directive)
        self.assertIn("desktop_inspect_region", directive)

        # 2) Non-image model -> runs OCR (run_ocr=True)
        capture_calls.clear()
        aw_no_img = gather_screen_awareness(
            _MultimodalBackend(has_cached=False),
            "Şu hatayı çöz",
            model_supports_image=False,
        )
        self.assertEqual(capture_calls, [(True, True)])
        self.assertEqual(aw_no_img["ocr_text"], "ERR_502")

        # 3) force_ocr=True -> runs OCR even on multimodal model
        capture_calls.clear()
        gather_screen_awareness(_MultimodalBackend(has_cached=False), "Şu hatayı çöz", force_ocr=True)
        self.assertEqual(capture_calls, [(True, True)])

        # 4) Unchanged fresh cached frame <= 2.5s -> ZERO second capture!
        capture_calls.clear()
        aw_cached = gather_screen_awareness(_MultimodalBackend(has_cached=True), "Şu hatayı çöz")
        self.assertEqual(capture_calls, [])
        self.assertIn("cached_fresh_frame_reuse", aw_cached["steps_taken"])
        self.assertEqual(aw_cached["image_data_url"], "data:image/jpeg;base64,REUSED")

    def test_settings_howto_resolves_directive_contradiction_and_preserves_truthfulness(self) -> None:
        # "Bu ayarı nasıl değiştirebilirim?" -> single-turn direct guide, NO desktop.show_step contradiction
        intent_setting = classify_screen_intent("Bu ayarı nasıl değiştirebilirim?")
        self.assertEqual(intent_setting["kind"], "how_to_guide")
        self.assertTrue(intent_setting["is_simple_screen_question"])
        self.assertFalse(intent_setting["wants_visual_guidance"])
        self.assertFalse(intent_setting["explicit_show_step"])

        aw_setting = {
            "active": True,
            "intent": intent_setting,
            "screen_verified": True,
            "visual_frame_verified": True,
            "observation_source": "kwin_cursor_crop",
            "window": {"app_id": "systemsettings", "title": "Sistem Ayarları — Güç Yönetimi"},
            "image_data_url": "data:image/jpeg;base64,XYZ",
            "frame_age_s": 0.1,
        }
        d_setting = build_screen_turn_directive(aw_setting, max_chars=600)
        self.assertLessEqual(len(d_setting), 600)
        self.assertNotIn("desktop.show_step", d_setting)
        self.assertIn("tek turda", d_setting)
        self.assertIn("desktop_capture_screen", d_setting)

        # Explicit "göster" / "buraya mı basacağım" -> DOES recommend desktop.show_step
        for q in ("Buraya mı basacağım?", "Bana burayı göster"):
            it = classify_screen_intent(q)
            self.assertTrue(it["explicit_show_step"], q)
            d = build_screen_turn_directive(
                {
                    "active": True,
                    "intent": it,
                    "screen_verified": True,
                    "visual_frame_verified": False,
                    "observation_source": "kwin_atspi",
                    "window": {"app_id": "org.kde.dolphin", "title": "Dolphin"},
                },
                max_chars=600,
            )
            self.assertIn("desktop.show_step", d)
            self.assertLessEqual(len(d), 600)

        # Unverified screen -> strict truthfulness preserved 100%
        d_unverified = build_screen_turn_directive(
            {
                "active": True,
                "intent": intent_setting,
                "screen_verified": False,
                "visual_frame_verified": False,
                "window": {"app_id": "systemsettings", "title": "Ayarlar"},
                "safe_alternatives": ["desktop.get_app_state"],
            },
            max_chars=600,
        )
        self.assertIn("screen_verified=False", d_unverified)
        self.assertIn("ASLA iddia etme", d_unverified)


class FollowupScreenContextClassificationTests(unittest.TestCase):
    def test_short_pronominal_followups_bind_only_when_active_screen_context_true(self) -> None:
        expected_active = {
            "Peki yanındaki?": "cursor_point",
            "O neden kırmızı?": "error_fix",
            "Evet onu değiştir": "how_to_guide",
            "Aynı yerde mi?": "cursor_point",
            "Peki şuradaki?": "cursor_point",
            "Onu nasıl kapatırım?": "how_to_guide",
        }
        for query, exp_kind in expected_active.items():
            c_on = classify_screen_intent(query, has_active_screen_context=True)
            self.assertEqual(c_on["kind"], exp_kind, f"active=True failed for {query!r}: {c_on}")

        # Without active screen context, non-explicit pronominal follow-ups MUST remain ordinary chat
        for query in (
            "Peki yanındaki?",
            "O neden kırmızı?",
            "Evet onu değiştir",
            "Aynı yerde mi?",
            "Onu nasıl kapatırım?",
        ):
            c_off = classify_screen_intent(query, has_active_screen_context=False)
            self.assertEqual(c_off["kind"], "none", f"active=False must be none for {query!r}: {c_off}")

        # Ordinary chat must stay kind="none" EVEN when has_active_screen_context=True
        for ordinary in (
            "Merhaba, nasılsın?",
            "Teşekkür ederim, sağ ol.",
            "Python'da listeyi nasıl sıralarım?",
            "Bugün hava durumu nasıl?",
            "O filmi beğendin mi?",
        ):
            c = classify_screen_intent(ordinary, has_active_screen_context=True)
            self.assertEqual(c["kind"], "none", f"Ordinary chat misclassified: {ordinary!r} -> {c}")


class NaturalProgressAndNoTechnicalLeakageTests(unittest.TestCase):
    def test_new_tool_progress_map_entries_and_clean_fallbacks(self) -> None:
        required_caps = (
            "desktop.screen_share_start",
            "desktop.cursor_context",
            "desktop.show_step",
            "desktop.wait_for_change",
            "desktop.run_batch",
            "desktop.activate_window",
            "desktop.list_windows",
            "system.diagnose_performance",
            "system.services_failed",
            "system.disks_inspect",
            "web.download_file",
            "agent.delegate_subtasks",
        )
        for cap in required_caps:
            self.assertIn(cap, _TOOL_PROGRESS_MAP)
            msg = friendly_tool_progress(cap)
            self.assertTrue(msg)
            low = msg.casefold()
            for forbidden in ("desktop.", "system.", "web.", "agent.", "(acp)", "çalıştırılıyor:", "işlem gerçekleştiriliyor"):
                self.assertNotIn(forbidden, low, f"{cap} -> {msg!r}")

        # Unknown tool with leaked technical title_tr or mechanical boilerplate -> clean domain fallback
        f1 = friendly_tool_progress("desktop.unknown_probe", title_tr="desktop.unknown_probe")
        self.assertNotIn("desktop.", f1.casefold())
        self.assertEqual(f1, "Ekranı kontrol ediyorum.")

        f2 = friendly_tool_progress("system.custom_check", title_tr="Çalıştırılıyor: system.custom_check")
        self.assertNotIn("çalıştırılıyor", f2.casefold())
        self.assertNotIn("system.", f2.casefold())
        self.assertEqual(f2, "Sistem durumunu kontrol ediyorum.")

        f3 = friendly_tool_progress("web.fetch_custom", title_tr="İşlem gerçekleştiriliyor")
        self.assertNotIn("işlem gerçekleştiriliyor", f3.casefold())
        self.assertEqual(f3, "İnternette bilgileri kontrol ediyorum.")

        f4 = friendly_tool_progress("custom.unlisted", title_tr="", params={"progress_tr": "Gemini (ACP) yanıt hazırlıyor…"})
        self.assertNotIn("(acp)", f4.casefold())

    def test_codex_runtime_and_antigravity_acp_emit_calm_natural_status(self) -> None:
        acp_src = (REPO_ROOT / "src" / "yaver_linux" / "providers" / "antigravity_acp.py").read_text(encoding="utf-8")
        self.assertNotIn("Gemini (ACP) yanıt hazırlıyor", acp_src)
        self.assertIn('self.statusChanged.emit("Yanıt hazırlanıyor…")', acp_src)

        codex_src = (REPO_ROOT / "src" / "yaver_linux" / "agent" / "codex_runtime.py").read_text(encoding="utf-8")
        self.assertNotIn('self.events.statusChanged.emit(f"Çalıştırılıyor:', codex_src)


class ChatPanelAndTaskProgressStripQmlTests(unittest.TestCase):
    def test_single_progress_strip_for_waiting_and_responding_zero_warnings(self) -> None:
        script = f"""
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["YAVER_DESKTOP_SIDE_EFFECTS"] = "0"

from pathlib import Path
from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, Property, Qt, QUrl, Signal, Slot, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow

warnings = []
def handler(mode, ctx, msg):
    text = str(msg or "")
    if any(k in text for k in (
        "ReferenceError", "TypeError", "Error", "Unable to assign",
        "Cannot assign", "Binding loop", "Cannot read property", "Cannot read properties"
    )):
        warnings.append(text)
qInstallMessageHandler(handler)

app = QGuiApplication(sys.argv)
ui_dir = Path({str(UI_DIR)!r})

# 1) Direct compile check for ChatPanel.qml & TaskProgressStrip.qml
comp_engine = QQmlEngine()
comp_engine.addImportPath(str(ui_dir))
for name in ("ChatPanel.qml", "TaskProgressStrip.qml"):
    comp = QQmlComponent(comp_engine, QUrl.fromLocalFile(str(ui_dir / name)))
    assert comp.status() == QQmlComponent.Status.Ready, f"{{name}} compile failed: {{comp.errorString()}}"


class StubChatModel(QAbstractListModel):
    def __init__(self, rows=None):
        super().__init__()
        self._rows = list(rows or [])
    def roleNames(self):
        return {{Qt.ItemDataRole.UserRole + 1: b"modelData"}}
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)
    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        return self._rows[index.row()]
    def set_rows(self, rows):
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()


class StubObj(QObject):
    changed = Signal()
    @Property(bool, notify=changed)
    def ready(self): return True
    @Property(bool, notify=changed)
    def busy(self): return False
    @Property(str, notify=changed)
    def status(self): return ""
    @Property("QVariantList", notify=changed)
    def conversations(self): return []
    @Property(str, notify=changed)
    def transcript(self): return ""
    @Property(bool, notify=changed)
    def active(self): return False
    @Property(bool, notify=changed)
    def continuous(self): return False
    @Property(str, notify=changed)
    def state(self): return "idle"
    @Property(str, notify=changed)
    def lastError(self): return ""
    @Property(int, notify=changed)
    def pendingCount(self): return 0
    @Property(int, notify=changed)
    def conversationCount(self): return 0
    @Property("QVariantList", notify=changed)
    def pendingItems(self): return []
    @Property(bool, notify=changed)
    def processing(self): return False
    @Property(bool, notify=changed)
    def externalConsent(self): return False
    @Property(bool, notify=changed)
    def canApprove(self): return False
    @Property(bool, notify=changed)
    def canExecute(self): return False
    @Property(bool, notify=changed)
    def canStart(self): return False
    @Property(bool, notify=changed)
    def requestedReview(self): return False
    @Property(bool, notify=changed)
    def desktopAllowed(self): return False
    @Property(bool, notify=changed)
    def backupFailed(self): return False
    @Property(str, notify=changed)
    def backupStatus(self): return ""
    @Property(str, notify=changed)
    def output(self): return ""
    @Property(str, notify=changed)
    def reviewDigest(self): return ""
    @Property(int, notify=changed)
    def percent(self): return 0
    @Property(float, notify=changed)
    def progress(self): return 0.0
    @Property(str, notify=changed)
    def displayState(self): return ""
    @Property(str, notify=changed)
    def choiceKind(self): return ""
    @Property("QVariantMap", notify=changed)
    def review(self): return {{}}
    @Property("QVariantMap", notify=changed)
    def meta(self): return {{}}
    @Property("QVariantMap", notify=changed)
    def preview(self): return {{}}
    @Property("QVariantMap", notify=changed)
    def plan(self): return {{}}
    @Property("QVariantList", notify=changed)
    def applicationChoices(self): return []
    @Property("QVariantList", notify=changed)
    def choices(self): return []
    @Property("QVariantList", notify=changed)
    def steps(self): return []
    @Slot(str)
    def searchHistory(self, q): pass
    @Slot(int)
    def historyPage(self, d): pass
    @Slot()
    def dismissError(self): pass


class StubStage(QObject):  # the live steps come from stage.py, not from the message
    changed = Signal()
    rows = []
    running = Property(bool, lambda s: bool(s.rows), notify=changed)
    planned = Property(bool, lambda s: False, notify=changed)
    progress = Property("QVariantList", lambda s: s.rows, notify=changed)
    elapsedSeconds = Property(int, lambda s: -1, notify=changed)


class StubBackend(QObject):
    changed = Signal()
    themeNameChanged = Signal()
    activeVideoIdChanged = Signal()
    def __init__(self):
        super().__init__()
        self._theme = "obsidian"
        self._busy = True
        self._chat_model = StubChatModel([])
        self._stub = StubObj()
        self._stage = StubStage()
    @Property(QObject, constant=True)
    def stage(self): return self._stage
    @Property(str, notify=themeNameChanged)
    def themeName(self): return self._theme
    @Property(bool, constant=True)
    def reducedMotion(self): return True
    @Property(bool, notify=changed)
    def busy(self): return self._busy
    @Property(str, notify=changed)
    def errorMessage(self): return ""
    @Property(str, notify=changed)
    def authRequiredMessage(self): return ""
    @Property(str, notify=changed)
    def authRequiredButtonLabel(self): return ""
    @Property(bool, notify=changed)
    def visionOfferPending(self): return False
    @Property(str, notify=changed)
    def quotaFallbackOffer(self): return ""
    @Property(bool, notify=changed)
    def screenNeedsMonitorChoice(self): return False
    @Property(bool, notify=changed)
    def canRedirectTurn(self): return False
    @Property("QVariantList", notify=changed)
    def messages(self): return self._chat_model._rows
    @Property(QObject, constant=True)
    def chatModel(self): return self._chat_model
    @Property(QObject, constant=True)
    def memory(self): return self._stub
    @Property(QObject, constant=True)
    def network(self): return self._stub
    @Property(QObject, constant=True)
    def voice(self): return self._stub
    @Property(QObject, constant=True)
    def attachments(self): return self._stub
    @Property(QObject, constant=True)
    def images(self): return self._stub
    @Property(QObject, constant=True)
    def packages(self): return self._stub
    @Property(QObject, constant=True)
    def actions(self): return self._stub
    @Property(QObject, constant=True)
    def desktopTasks(self): return self._stub
    @Property(QObject, constant=True)
    def agent(self): return self._stub
    @Slot(str, result=str)
    def displayMessageTime(self, t): return str(t or "")
    @Slot(str, result=str)
    def displaySourceTime(self, t): return str(t or "")
    @Slot("QVariant", result="QVariantList")
    def messageSources(self, m): return []
    @Slot(str, bool, bool, result="QVariant")
    def richMessageBlocks(self, text, show_sources=True, streaming=False):
        return [{{"type": "markdown", "code": False, "text": str(text or "")}}] if text else []
    @Slot(str, bool, "QVariant", bool, result=str)
    def messageHtml(self, text, show_sources=False, verified_sources=None, explicit_links=False):
        return str(text or "")
    @Slot(str, str, result=str)
    def highlightCodeHtml(self, code, lang=""): return str(code or "")
    @Slot()
    def cancelCurrentResponse(self): pass
    @Slot()
    def cancelResponse(self): pass
    @Slot(str, result=bool)
    def sendMessage(self, t): return True


def find_all(root_obj, name):
    out = []
    seen = set()
    queue = [root_obj.contentItem() if hasattr(root_obj, "contentItem") and root_obj.contentItem() is not None else root_obj]
    queue.extend(root_obj.findChildren(QObject))
    idx = 0
    while idx < len(queue):
        n = queue[idx]
        idx += 1
        if n is None or id(n) in seen:
            continue
        seen.add(id(n))
        if hasattr(n, "objectName") and n.objectName() == name:
            out.append(n)
        if hasattr(n, "childItems"):
            queue.extend(n.childItems())
        if hasattr(n, "property"):
            ci = n.property("contentItem")
            if ci is not None and id(ci) not in seen:
                queue.append(ci)
    return out


def is_vis(item):
    return bool(item.isVisible()) if hasattr(item, "isVisible") else bool(item.property("visible"))


backend = StubBackend()
backend._chat_model.set_rows([
    {{
        "role": "assistant",
        "text": "",
        "time": "06:30",
        "status": "Yanıt bekleniyor",
        "progressText": "Güncel ekran görünümünü inceliyorum.",
        "progressPhase": "",
        "planSteps": [],
        "elapsedSeconds": -1,
        "sources": [],
        "images": [],
        "files": [],
    }}
])

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("backend", backend)
engine.addImportPath(str(ui_dir))
host_qml = '''
import QtQuick
import QtQuick.Controls
ApplicationWindow {{
    width: 960; height: 700; visible: true
    ChatPanel {{ anchors.fill: parent }}
}}
'''
engine.loadData(host_qml.encode("utf-8"), QUrl.fromLocalFile(str(ui_dir / "Dec21LatencyUxHost.qml")))
assert engine.rootObjects(), f"ChatPanel load failed: {{warnings}}"
win = engine.rootObjects()[0]
for _ in range(8):
    app.processEvents()

hist = find_all(win, "messageHistory")[0]
if hasattr(hist, "forceLayout"):
    hist.forceLayout()
    for _ in range(4):
        app.processEvents()

# During "Yanıt bekleniyor" with progressText -> single TaskProgressStrip visible, header status hidden
strips = [s for s in find_all(win, "taskProgressStrip") if is_vis(s)]
assert len(strips) == 1, f"Expected 1 visible TaskProgressStrip during 'Yanıt bekleniyor', got {{len(strips)}}"
status_labels = [s for s in find_all(win, "messageStatusLabel") if is_vis(s)]
assert len(status_labels) == 0, "messageStatusLabel must stay hidden while TaskProgressStrip is active"
texts = [str(n.property("text") or "") for n in find_all(win, "taskProgressStatusText") if is_vis(n)]
assert texts == ["Güncel ekran görünümünü inceliyorum."], f"Unexpected status text: {{texts}}"

# Test TaskProgressStrip calm fallbacks directly
strip = strips[0]
assert strip.sanitizeStatusText("1/3") == "Hazırlanıyor…", strip.sanitizeStatusText("1/3")
assert strip.sanitizeStatusText("İşlem gerçekleştiriliyor") == "Kontrol ediliyor…", strip.sanitizeStatusText("İşlem gerçekleştiriliyor")
assert "(ACP)" not in strip.sanitizeStatusText("Gemini (ACP) yanıt hazırlıyor…")
assert not strip.sanitizeStatusText("Çalıştırılıyor: Disk kontrolü").startswith("Çalıştırılıyor")

backend._stage.rows = [{{"title": "Ekranı oku", "status": "in_progress"}}]
backend._stage.changed.emit()
# Switch to "Yanıtlanıyor" with empty progressText + real steps -> displayStatusText falls back to "Kontrol ediliyor…"
backend._chat_model.set_rows([
    {{
        "role": "assistant",
        "text": "",
        "time": "06:30",
        "status": "Yanıtlanıyor",
        "progressText": "",
        "sources": [],
        "images": [],
        "files": [],
    }}
])
for _ in range(8):
    app.processEvents()
texts2 = [str(n.property("text") or "") for n in find_all(win, "taskProgressStatusText") if is_vis(n)]
assert texts2 == ["Kontrol ediliyor…"], f"Expected calm fallback 'Kontrol ediliyor…', got {{texts2}}"

assert not warnings, f"QML runtime warnings: {{warnings}}"
print("DEC21_LATENCY_UX_QML_OK")
"""
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT / "src")
        r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60, env=env, check=False)
        self.assertEqual(r.returncode, 0, f"STDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
        self.assertIn("DEC21_LATENCY_UX_QML_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
