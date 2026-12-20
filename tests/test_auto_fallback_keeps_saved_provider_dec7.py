"""Dec 7 live failover finding: a quota-triggered automatic switch went through setChatProvider, which persisted
chatProvider=antigravity_acp. After an app restart the owner's preferred Codex was gone for good and the
"return to preferred" memory (in RAM only) was lost. An automatic switch must stay temporary."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import os  # noqa: E402

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from yaver_linux.providers.fallback import FallbackDecision  # noqa: E402

# A GUI-capable shared app (like tests/__init__.py): a bare QCoreApplication created here first would make every
# later window test in the same run abort with "no screens available".
if QCoreApplication.instance() is None and not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
app = QCoreApplication.instance() or QGuiApplication([])


class AutoFallbackKeepsSavedProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        from yaver_linux.controller import Controller
        self.ctrl = Controller(self.root / "rt", auto_connect=False, memory_directory=self.root / "mem")
        self.ctrl.preferences.set(chatProvider="codex", autoFallbackEnabled=True)

    def tearDown(self):
        self.ctrl.close()
        self.tmp.cleanup()

    def _fallback(self):
        c = self.ctrl
        c._busy = True
        c._turn_id = "t1"
        c._turn_requested_provider = "t1"
        c._turn_query = "selam"
        decision = FallbackDecision(should_fallback=True, target_provider="antigravity_acp", target_model="")
        with patch("yaver_linux.providers.fallback.choose_fallback", return_value=decision), \
                patch.object(type(c), "connectAntigravityAcp", lambda self: None):
            return c._try_auto_fallback("model_quota", "kota")

    def test_automatic_switch_does_not_persist_provider_preference(self):
        self.assertTrue(self._fallback())
        self.assertEqual(self.ctrl._chat_provider, "antigravity_acp")
        self.assertEqual(self.ctrl.preferences.values.get("chatProvider"), "codex")

    def test_automatic_switch_is_not_logged_as_user_choice(self):
        self._fallback()
        import sqlite3
        db = self.root / "rt" / "events.sqlite3"
        rows = [str(r[-1]) for r in sqlite3.connect(db).execute("select * from events")] if db.exists() else []
        self.assertFalse([r for r in rows if "kullanıcı onayıyla" in r], rows)


if __name__ == "__main__":
    unittest.main()


class FallbackChatTranscriptTests(unittest.TestCase):
    """Dec 7 live GUI: after the quota switch the chat showed the user's message twice and a stuck empty
    "Yedek sağlayıcıya geçiliyor…" bubble; the switch itself was only visible on the Settings page."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        from yaver_linux.controller import Controller
        self.ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
        self.ctrl.preferences.set(chatProvider="codex", autoFallbackEnabled=True)

    def tearDown(self):
        self.ctrl.close()
        self.tmp.cleanup()

    def test_resumed_turn_replaces_failed_placeholder_and_carries_note(self):
        c = self.ctrl
        c._messages = [{"role": "user", "text": "kod adı: mavi-kuş", "status": "", "attachments": [{"name": "a.txt"}]},
                       {"role": "assistant", "text": "", "status": "Yanıt bekleniyor"}]
        c._turn_start_index = 0
        c._assistant_index = 1
        c._busy = True
        c._turn_id = c._turn_requested_provider = "t1"
        c._turn_query = "kod adı: mavi-kuş"
        decision = FallbackDecision(should_fallback=True, target_provider="antigravity_acp", target_model="")
        sent = []
        with patch("yaver_linux.providers.fallback.choose_fallback", return_value=decision), \
                patch.object(type(c), "connectAntigravityAcp", lambda self: None):
            self.assertTrue(c._try_auto_fallback("model_quota", "kota"))
        # The failed pair stays visible (with the switch status) until the resumed turn starts.
        self.assertEqual(len(c._messages), 2)
        self.assertIn("Yedek sağlayıcıya geçiliyor", c._messages[1]["status"])
        c._turn_fallback_active = True
        c._replace_failed_fallback_turn("kod adı: mavi-kuş")
        self.assertEqual(c._messages, [])
        self.assertEqual(c._fallback_carry_attachments, [{"name": "a.txt"}])
        self.assertIn("Kota sınırı nedeniyle", c._take_provider_note())
        self.assertEqual(c._take_provider_note(), "")

    def test_unrelated_history_is_never_removed(self):
        c = self.ctrl
        c._messages = [{"role": "user", "text": "eski"}, {"role": "assistant", "text": "yanıt", "status": ""}]
        c._fallback_replace_from = 0
        c._turn_fallback_active = True
        c._replace_failed_fallback_turn("yeni soru")
        self.assertEqual(len(c._messages), 2)


class ReturnToPreferredTests(unittest.TestCase):
    """Dec 7 live GUI: one turn after the quota switch Yaver went back to Codex although its quota was still
    exhausted (the check read SessionManager, which has no quota state, so it always said "available"), and it
    switched mid-turn before Codex had reconnected, so the turn died with "Kayıtlı model ... kullanılamıyor"."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        from yaver_linux.controller import Controller
        self.ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
        c = self.ctrl
        c._chat_provider = "antigravity_acp"
        c.provider = c.acp_provider
        c._preferred_provider_before_fallback = ("codex", "gpt-x")

    def tearDown(self):
        self.ctrl.close()
        self.tmp.cleanup()

    def _try_return(self):
        with patch("yaver_linux.controller.shutil.which", return_value="/usr/bin/codex"), \
                patch.object(type(self.ctrl), "setChatProvider", lambda self, p, **kw: setattr(self, "_chat_provider", p)):
            return self.ctrl._maybe_return_to_preferred_provider()

    def test_live_codex_quota_state_blocks_return(self):
        # A failed Codex turn sets the live category and records the wall in the ledger (providers/codex.py).
        self.ctrl.codex_provider.failure_category = "model_quota"
        self.ctrl._quota_ledger.mark_exhausted("codex", source="turn")
        self.assertFalse(self._try_return())
        self.assertEqual(self.ctrl._chat_provider, "antigravity_acp")

    def test_cooldown_blocks_return_until_it_expires(self):
        import time
        self.ctrl._fallback_return_after = time.time() + 300
        self.assertFalse(self._try_return())
        self.ctrl._fallback_return_after = time.time() - 1
        self.assertTrue(self._try_return())
        self.assertEqual(self.ctrl._chat_provider, "codex")

    def test_fallback_arms_cooldown_from_known_reset_time(self):
        import time
        c = self.ctrl
        c._chat_provider = "codex"
        c.provider = c.codex_provider
        c._preferred_provider_before_fallback = None
        c.preferences.set(autoFallbackEnabled=True)
        c.codex_provider._quota_reset_at = time.time() + 3600
        c._busy = True
        c._turn_id = c._turn_requested_provider = "t1"
        c._turn_query = "soru"
        decision = FallbackDecision(should_fallback=True, target_provider="antigravity_acp", target_model="")
        with patch("yaver_linux.providers.fallback.choose_fallback", return_value=decision), \
                patch.object(type(c), "connectAntigravityAcp", lambda self: None):
            self.assertTrue(c._try_auto_fallback("model_quota", "kota"))
        self.assertGreater(c._fallback_return_after, time.time() + 3500)

    def test_return_waits_for_preferred_provider_before_sending(self):
        c = self.ctrl
        c._chat_provider = "codex"  # already switched back by _maybe_return_to_preferred_provider
        c.provider = c.codex_provider
        c._authenticated = False
        c._models = []
        c._turn_fallback_active = False
        c._messages = []
        connected = []
        with patch.object(type(c), "connectCodex", lambda self: connected.append(1)):
            c._defer_turn_until_provider_ready("yeni soru")
        self.assertEqual(c._deferred_typed_command[0], "yeni soru")
        self.assertTrue(c._turn_fallback_active)
        self.assertEqual([m["role"] for m in c._messages], ["user", "assistant"])
        self.assertIn("bağlanılıyor", c._messages[1]["status"])
        self.assertEqual(connected, [1])


class DeferredChainTests(unittest.TestCase):
    """Dec 7 live GUI (2nd return run): the fallback provider had idle-hibernated. Sending woke it (deferred send),
    the resumed send then switched back to Codex and deferred again, but _resume_deferred_typed's `finally` cleared
    the new deferral's _turn_fallback_active flag, so the connecting placeholder was never replaced (question shown
    twice). The sleeping fallback provider was also woken only to be dropped."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        from yaver_linux.controller import Controller
        self.ctrl = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")

    def tearDown(self):
        self.ctrl.close()
        self.tmp.cleanup()

    def test_resume_keeps_flag_of_a_new_deferral(self):
        c = self.ctrl
        c._authenticated = True
        c._models = [{"id": "m", "default": True}]
        c._deferred_typed_command = ("soru", c._conversation_id, c.provider, c._mode)
        c._turn_fallback_active = True

        def fake_send(self, text):
            self._deferred_typed_command = (text, self._conversation_id, self.provider, self._mode)
            self._turn_fallback_active = True
            return True
        with patch.object(type(c), "sendMessage", fake_send):
            c._resume_deferred_typed(c._models)
        self.assertTrue(c._turn_fallback_active)

    def test_sleeping_fallback_provider_is_not_woken_when_preferred_is_back(self):
        c = self.ctrl
        c._chat_provider = "antigravity_acp"
        c.provider = c.acp_provider
        c._authenticated = False
        c._hibernated_provider = "antigravity_acp"
        c._preferred_provider_before_fallback = ("codex", "")
        woke, deferred = [], []
        with patch("yaver_linux.controller.shutil.which", return_value="/usr/bin/codex"), \
                patch.object(type(c), "_retry_auto_reconnect", lambda self: woke.append(self._chat_provider)), \
                patch.object(type(c), "connectCodex", lambda self: None), \
                patch.object(type(c), "setChatProvider", lambda self, p, **kw: setattr(self, "_chat_provider", p)), \
                patch.object(type(c), "_defer_turn_until_provider_ready", lambda self, t: deferred.append(t) or True):
            c.sendMessage("iki dizelik kısa bir şiir yazar mısın")
        self.assertEqual(woke, [])
        self.assertEqual(deferred, ["iki dizelik kısa bir şiir yazar mısın"])
        self.assertEqual(c._chat_provider, "codex")
