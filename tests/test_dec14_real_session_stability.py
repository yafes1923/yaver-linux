"""Kalıcı 14 Aralık 20:28–21:05 Gerçek Kullanıcı Oturumu Kararlılık ve Regresyon Testleri.

Kapsanan kök nedenler:
1. Codex thread/compact/start çakışması ve zehirlenmiş thread sonrası 'hey' hatası + net hata mesajı.
2. Tam Yetki V3: doğal Türkçe devam ('yav hadi bitir şunu'), konu aç/düzenle/paylaş, izole tarayıcı yükleme,
   yasak/kapsam-dışı/finansal/parola korumasının sürmesi.
3. Çok sekmeli tarayıcıda (Brave) aynı window_id üzerinde sekme kayması (tab_drift) güvenliği.
4. Sesli görüşmeyi bitirmenin ('endVoiceConversation') aktif görevi iptal etmemesi.
5. Doğal Türkçe kalıcı tercih ('forum rehberlerinde şema/resim Türkçe olsun') kaydı ve sonraki konuda geri çağrımı.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from yaver_linux.agent.authorization import AuthorizationEngine, AuthorizationRequest
from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel, TrustBoundary
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.controller import Controller
from yaver_linux.learning.distiller import EpisodeInput, detect_user_correction_turn
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.store import LearningStore
from yaver_linux.providers.codex import CodexProvider
from yaver_linux.providers.failure import model_failure
from yaver_linux.security import Mode


class _FakePortal:
    def __init__(self) -> None:
        self.active = True
        self.pending = False
        self._shared_session = True
        self.status = "Etkin"
        self.calls: list[tuple[str, object]] = []

    def execute_action(self, action, payload, cancel_event=None):
        self.calls.append((action, payload))
        return {"ok": True, "verified": True}

    def send_shortcut(self, key, target_app=""):
        self.calls.append(("shortcut", key))

    def paste_png(self, payload, target_app="", window_id=None, cancel_event=None):
        self.calls.append(("paste_png", len(payload)))
        return {"ok": True, "verified": True}


class Dec14RealSessionStabilityTests(unittest.TestCase):
    def test_failure_taxonomy_and_codex_compaction_and_poisoned_thread_recovery(self):
        cat, msg = model_failure({"code": -32000, "message": "thread is compacting"})
        self.assertEqual(cat, "thread_state")
        self.assertIn("sıkıştırma", msg.casefold())

        # Opaque provider errors must NEVER leak raw secret payloads into user-facing text
        cat2, msg2 = model_failure({"code": -32602, "message": "fixture secret-value"})
        self.assertEqual(cat2, "unknown")
        self.assertNotIn("secret-value", msg2)

        # CodexSession compacting -> fresh thread rotation + poisoned-thread auto-retry once
        sess = CodexProvider()
        sent_methods: list[tuple[str, dict]] = []
        sess.ready = True
        sess.authenticated = True
        sess._threads["chat"] = "thr-old"
        sess._thread_models["chat"] = "gpt-5"
        sess._thread_tool_fingerprints["chat"] = ""
        sess._write = lambda data: sent_methods.append((str(data.get("method") or ""), dict(data.get("params") or {})))

        self.assertTrue(sess.compact_thread("chat"))
        self.assertIn("chat", sess._compacting_scopes)

        # Sending immediately while compacting must rotate cleanly to thread/start instead of colliding
        sess.send("hani renkli başlık?", model="gpt-5", recovery_context="Özet bağlam")
        self.assertEqual(sent_methods[-1][0], "thread/start")
        self.assertNotIn("chat", sess._compacting_scopes)

        # Simulate reusing a thread that fails with status=failed + empty error -> drops thread & retries fresh once
        sess.busy = False
        sess._threads["chat"] = "thr-poisoned"
        sess._thread_models["chat"] = "gpt-5"
        sess._thread_tool_fingerprints["chat"] = ""
        sent_methods.clear()
        sess.send("hey", model="gpt-5", recovery_context="Önceki sohbet")
        self.assertEqual(sent_methods[-1][0], "turn/start")
        self.assertEqual(sent_methods[-1][1]["threadId"], "thr-poisoned")

        # Server fails turn on poisoned thread -> automatic fresh thread/start retry, no error emitted yet
        errors: list[str] = []
        sess.error.connect(errors.append)
        sess._active_thread_id = "thr-poisoned"
        sess._dispatch({"method": "turn/completed", "params": {"threadId": "thr-poisoned", "turn": {"status": "failed", "error": {}}}})
        self.assertEqual(errors, [])
        self.assertNotIn("chat", sess._threads)
        self.assertEqual(sent_methods[-1][0], "thread/start")
        sess.close()

    def test_tam_yetki_v3_real_dec14_forum_flow_and_fail_closed_boundaries(self):
        with tempfile.TemporaryDirectory() as td:
            eng = AuthorizationEngine(db_path=Path(td) / "auth.sqlite3")
            cid = "conv-tht-real-1"
            # 1. Explicit forum publish & upload instruction
            s1 = eng.begin_task_scope(
                conversation_id=cid,
                user_query="O zaman resimleri 3. parti resim ekleme sitelerine yükle oradan linki al forumda linki ekle öyle paylaş.",
                mode=Mode.ROOT,
                provider="codex",
            )
            self.assertIsNotNone(s1)
            self.assertEqual(s1.expires_at, 0.0)
            self.assertIn("social_forum_publish", s1.allowed_domains)

            # 2. Natural Turkish nudge MUST inherit active scope (not wipe it out)
            s2 = eng.begin_task_scope(
                conversation_id=cid,
                user_query="yav hadi bitir şunu deli etme beni",
                mode=Mode.ROOT,
                provider="codex",
            )
            self.assertEqual(s2.scope_id, s1.scope_id)

            click_spec = CapabilitySpec(
                name="desktop.click", title_tr="Tıkla", description_tr="Tıkla",
                category="desktop", risk=RiskLevel.MEDIUM, read_only=False, reversible=False, idempotent=False,
                input_schema={}, handler=lambda p, c, h: {},
            )
            dec_click = eng.authorize(
                AuthorizationRequest(
                    capability="desktop.click",
                    params={"label": "Konuyu aç / Paylaş", "app_id": "brave-browser"},
                    mode=Mode.ROOT,
                    spec=click_spec,
                    origin=TrustBoundary.USER,
                    conversation_id=cid,
                    provider="codex",
                    user_query="yav hadi bitir şunu deli etme beni",
                    allow_low_risk_root=True,
                    desktop_control_active=True,
                )
            )
            self.assertEqual(dec_click.outcome, "allow_direct_root")

            upload_spec = CapabilitySpec(
                name="browser.upload_file", title_tr="Dosya yükle", description_tr="Yükle",
                category="browser", risk=RiskLevel.MEDIUM, read_only=False, reversible=False, idempotent=False,
                input_schema={}, handler=lambda p, c, h: {},
            )
            dec_up = eng.authorize(
                AuthorizationRequest(
                    capability="browser.upload_file",
                    params={"selector": "input[type=file]", "path": "/tmp/img.png"},
                    mode=Mode.ROOT,
                    spec=upload_spec,
                    origin=TrustBoundary.USER,
                    conversation_id=cid,
                    provider="codex",
                    user_query="yav hadi bitir şunu deli etme beni",
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(dec_up.outcome, "allow_direct_root")

            # 3. Prohibition ('paylaşma, sadece ön izle') MUST still require approval on publish
            cid_preview = "conv-tht-preview-only"
            eng.begin_task_scope(
                conversation_id=cid_preview,
                user_query="Şimdi bir değişiklik yap. Ama konuyu paylaşma, sadece ön izle.",
                mode=Mode.ROOT,
                provider="codex",
            )
            dec_blocked = eng.authorize(
                AuthorizationRequest(
                    capability="desktop.click",
                    params={"label": "Publish / Yayınla", "app_id": "brave-browser"},
                    mode=Mode.ROOT,
                    spec=click_spec,
                    origin=TrustBoundary.USER,
                    conversation_id=cid_preview,
                    provider="codex",
                    user_query="Ama konuyu paylaşma, sadece ön izle.",
                    allow_low_risk_root=True,
                    desktop_control_active=True,
                )
            )
            self.assertEqual(dec_blocked.outcome, "require_approval")

    def test_brave_multitab_focus_drift_blocks_paste_and_enter(self):
        portal = _FakePortal()
        backend = DesktopBackendAdapter(portal_input=portal, input_allowed=lambda: True)
        backend._guard_input_target = lambda **kwargs: ""
        backend._ensure_target_focused = lambda app_id, window_id=None, cancel_event=None: {
            "window_id": 77, "app_id": "brave-browser", "title": current_title["v"],
        }
        current_title = {"v": "Yeni konu aç | TurkHackTeam - Brave"}
        backend.focused_target = lambda app_id, fresh=False, window_id=None: {
            "window_id": 77, "app_id": "brave-browser", "title": current_title["v"],
        }
        backend.focused_window = lambda cancel_event=None, fresh=False: {
            "ok": True, "window": {"window_id": 77, "app_id": "brave-browser", "title": current_title["v"]},
        }

        # Observe initial THT tab
        backend.record_observed_window_title({"window_id": 77, "title": "Yeni konu aç | TurkHackTeam - Brave"})

        # Dirty-editor marker on SAME tab is allowed
        current_title["v"] = "* Yeni konu aç | TurkHackTeam - Brave"
        ok_res = backend.portal_type_text(text="Merhaba", app_id="brave-browser")
        self.assertTrue(ok_res.get("ok"))
        self.assertEqual(len(portal.calls), 1)

        # Silent tab switch to WhatsApp (same window_id=77, same app_id='brave-browser') MUST BLOCK!
        current_title["v"] = "(2) WhatsApp - Brave"
        blocked_type = backend.portal_type_text(text="Forum makalesi", app_id="brave-browser")
        self.assertFalse(blocked_type.get("ok"))
        self.assertTrue(blocked_type.get("tab_drift"))
        self.assertFalse(blocked_type.get("input_sent", True))

        blocked_paste = backend.portal_press_key(key="Ctrl+V", app_id="brave-browser")
        self.assertFalse(blocked_paste.get("ok"))
        self.assertTrue(blocked_paste.get("tab_drift"))

        blocked_enter = backend.portal_press_key(key="Return", app_id="brave-browser")
        self.assertFalse(blocked_enter.get("ok"))
        self.assertTrue(blocked_enter.get("tab_drift"))
        # Zero additional physical inputs reached portal!
        self.assertEqual(len(portal.calls), 1)

        # Intentional tab navigation shortcut (Ctrl+Tab) IS allowed and refreshes observed title
        nav_res = backend.portal_press_key(key="Ctrl+Tab", app_id="brave-browser")
        self.assertTrue(nav_res.get("ok"))
        self.assertEqual(len(portal.calls), 2)

    def test_end_voice_conversation_does_not_cancel_active_task(self):
        ctrl = Controller.__new__(Controller)
        ctrl._voice_turn = True
        ctrl._cancel_pending_voice_announce = True
        ctrl._busy = True
        ctrl._voice = MagicMock()
        ctrl._record = MagicMock()
        ctrl.stateChanged = MagicMock()
        ctrl._cancel_active_turn = MagicMock()

        ctrl.endVoiceConversation()

        ctrl._voice.stop.assert_called_once_with(reason="ui_end_voice_button", initiator="controller_cancel")
        ctrl._cancel_active_turn.assert_not_called()
        self.assertFalse(ctrl._voice_turn)
        self.assertTrue(ctrl._busy)

    def test_turkish_visual_preference_saved_and_recalled_on_next_forum_topic(self):
        pref_msg = "forum rehberlerinde eğer bir şema falan kullanacaksan yada yazılı resim mümkün olduğunca türkçe olsun"
        is_corr, extracted = detect_user_correction_turn(pref_msg)
        self.assertTrue(is_corr)
        self.assertIn("türkçe", extracted.casefold())

        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            rt = SharedLearningRuntimeBridge(store)
            rt.on_turn_completed(
                EpisodeInput(
                    provider="codex",
                    model_id="gpt-5",
                    mode="Root",
                    goal_signature=pref_msg,
                    domain_tags=["forum"],
                    outcome_class="first_attempt_success",
                    verified=True,
                    user_corrected=is_corr,
                    user_correction_text=extracted,
                    duration_ms=500,
                )
            )
            # Next forum topic query MUST recall the Turkish visual preference!
            adv_forum = rt.build_per_turn_advisory_context(
                provider="codex",
                user_query="bir konu daha açalım linux ile ilgili",
            )
            self.assertTrue(adv_forum["injected"])
            self.assertIn("türkçe", adv_forum["turn_context_block"].casefold())

            # Casual greeting 'hey' MUST NOT be bloated by forum preferences
            adv_hey = rt.build_per_turn_advisory_context(provider="codex", user_query="hey")
            self.assertNotIn("şema", adv_hey["turn_context_block"].casefold())

    def test_voice_approval_alert_speaks_once_without_repeating(self):
        ctrl = Controller.__new__(Controller)
        ctrl._voice_turn = True
        ctrl._voice = MagicMock()
        ctrl._voice.continuous = True
        ctrl._desktop_window = None
        ctrl.preferences = MagicMock()
        ctrl.preferences.values = {"desktopNotifications": False, "addressName": ""}

        approval = MagicMock()
        approval.approval_id = "apr-unique-42"
        approval.title_tr = "Dosya silme"
        approval.capability = "files.trash"
        approval.summary_tr = "Dosya çöp kutusuna taşınacak."

        ctrl._notify_pending_approval(approval)

        ctrl._voice.reply.assert_not_called()
        ctrl._voice.notify_approval_speech.assert_called_once()
        aid, spoken_msg = ctrl._voice.notify_approval_speech.call_args[0]
        self.assertEqual(aid, "apr-unique-42")
        self.assertIn("onayınızı bekliyorum", spoken_msg)

    def test_partial_news_verification_uses_partial_not_failed_in_controller(self):
        src = Path("/home/enes/Projects/yaver-linux/src/yaver_linux/controller.py").read_text(encoding="utf-8")
        self.assertIn("status = 'partial'", src)
        self.assertNotIn(
            "answer += '\\n\\nBazı maddelerin doğrudan makale bağlantısı ve yayın tarihi doğrulanamadı.'\n                            status = 'failed'",
            src,
        )


if __name__ == "__main__":
    unittest.main()
