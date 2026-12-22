"""Faz 6 Görev 4/11 — Antigravity kota yönetimi (modelsiz).

Kök nedenler (18 Aralık sahip kayıtları + agy günlükleri):
- Kota sıfırlanma bilgisi yalnız sağlayıcı nesnesinin belleğindeydi: uygulama yeniden başlayınca (19:59 → 20:00)
  ve Codex süreci boşta kapatılınca kayboldu; her yeni mesaj önce tükenmiş Codex'e, sonra tükenmiş Antigravity'ye
  gidip ancak sonra yedeğe geçti.
- Görsel üretimi (`agy` Nano Banana) 429 "Individual quota reached … Resets in 45h" yanıtını tanımadı; 14 dakikada
  15 ayrı agy süreci aynı kota duvarına çarptı.
- "ResourceExhausted" kelimesi tek başına kesin kota sayılıyordu; dakikalık hız sınırı da 429 ResourceExhausted
  döner ve ücretli yedeğe gereksiz geçişe yol açabilir.
"""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication  # noqa: E402

from yaver_linux.providers import quota_state  # noqa: E402
from yaver_linux.providers.quota_state import (  # noqa: E402
    ProviderQuotaLedger,
    classify_quota_text,
)

REAL_429 = ("generating and executing: transport error (ResourceExhausted, HTTP 429): Individual quota reached. "
            "Please upgrade your subscription to increase your limits. Resets in 38h14m52s.: RESOURCE_EXHAUSTED "
            "(code 429): Individual quota reached.")
MODEL_CAP = "transport error (ResourceExhausted, HTTP 429): You have exhausted your capacity on this model"
THIRD_PARTY = "transport error (ResourceExhausted, HTTP 429): 5-hour third-party usage limit reached"


class _LedgerCase(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="yaver-quota-")
        self.addCleanup(self.td.cleanup)
        self.path = Path(self.td.name) / "provider-quota.json"
        self.ledger = ProviderQuotaLedger(self.path)
        prev = quota_state.default_ledger()
        quota_state.set_default_ledger(self.ledger)
        self.addCleanup(quota_state.set_default_ledger, prev)


class ClassificationTests(unittest.TestCase):
    def test_real_individual_quota_is_account_level_quota_with_reset(self):
        c = classify_quota_text(REAL_429)
        self.assertEqual(c.kind, "quota")
        self.assertEqual(c.scope, "account")
        self.assertAlmostEqual(c.reset_seconds, 38 * 3600 + 14 * 60 + 52, delta=2)

    def test_model_capacity_and_third_party_scopes(self):
        self.assertEqual(classify_quota_text(MODEL_CAP).scope, "model")
        self.assertEqual(classify_quota_text(MODEL_CAP).kind, "quota")
        self.assertEqual(classify_quota_text(THIRD_PARTY).scope, "third_party")

    def test_bare_429_resource_exhausted_is_transient_rate_limit(self):
        for raw in ("HTTP 429 Too Many Requests", "rpc error: ResourceExhausted", "RESOURCE_EXHAUSTED (code 429)",
                    "Rate limit exceeded, retry in 20s"):
            self.assertEqual(classify_quota_text(raw).kind, "rate_limit", raw)

    def test_unrelated_text_is_none(self):
        self.assertIsNone(classify_quota_text("connection refused").kind)


class LedgerTests(_LedgerCase):
    def test_survives_restart_and_expires(self):
        self.ledger.mark_exhausted("antigravity_acp", scope="account", reset_ts=time.time() + 3600,
                                   message_tr="Google AI Pro kota sınırında.")
        fresh = ProviderQuotaLedger(self.path)  # a new app process
        ok, info = fresh.is_exhausted("antigravity_acp", model="gemini-4-hydrogen-medium")
        self.assertTrue(ok)
        self.assertIn("kota", info["message_tr"])
        self.assertFalse(fresh.is_exhausted("antigravity_acp", model="x", now=time.time() + 7200)[0])
        self.assertFalse(fresh.is_exhausted("codex")[0])

    def test_unknown_reset_uses_bounded_cooldown(self):
        self.ledger.mark_exhausted("codex", reset_ts=0, message_tr="Codex kota sınırında.")
        ok, info = self.ledger.is_exhausted("codex")
        self.assertTrue(ok)
        self.assertLessEqual(info["reset_ts"] - time.time(), quota_state.UNKNOWN_RESET_COOLDOWN_S + 2)

    def test_definite_reset_in_the_past_is_not_recorded(self):
        self.assertEqual(self.ledger.mark_exhausted("codex", reset_ts=time.time() - 5, message_tr="x"), {})
        self.assertFalse(self.ledger.is_exhausted("codex")[0])

    def test_model_scope_only_blocks_that_model(self):
        self.ledger.mark_exhausted("antigravity_acp", scope="model", model="gemini-4-hydrogen-medium",
                                   reset_ts=time.time() + 600, message_tr="m")
        self.assertTrue(self.ledger.is_exhausted("antigravity_acp", model="gemini-4-hydrogen-medium")[0])
        self.assertFalse(self.ledger.is_exhausted("antigravity_acp", model="gemini-4-flash")[0])

    def test_third_party_scope_does_not_block_gemini(self):
        self.ledger.mark_exhausted("antigravity_acp", scope="third_party", reset_ts=time.time() + 600,
                                   message_tr="t")
        self.assertFalse(self.ledger.is_exhausted("antigravity_acp", model="gemini-4-hydrogen-medium")[0])
        self.assertTrue(self.ledger.is_exhausted("antigravity_acp", model="claude-sonnet-5")[0])

    def test_clear_and_corrupt_file_tolerated_and_no_raw_secrets(self):
        self.ledger.mark_exhausted("codex", reset_ts=time.time() + 60,
                                   message_tr="Codex kota sınırında.",
                                   technical="token sk-abcdefghijklmnopqrstuvwx /home/kisi/.codex m@example.com")
        raw = self.path.read_text()
        for leak in ("sk-abcdefghijklmnopqrstuvwx", "/home/kisi", "m@example.com"):
            self.assertNotIn(leak, raw)
        self.ledger.clear("codex")
        self.assertFalse(self.ledger.is_exhausted("codex")[0])
        self.path.write_text("{bozuk")
        self.assertFalse(ProviderQuotaLedger(self.path).is_exhausted("codex")[0])


class ProviderIntegrationTests(_LedgerCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def _acp(self):
        from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
        prov = AntigravityAcpProvider()
        prov.requested_model = "gemini-4-hydrogen-medium"
        self.addCleanup(prov.close)
        return prov

    def test_acp_real_429_marks_persistent_ledger(self):
        prov = self._acp()
        prov._map_acp_error("session/prompt", {"message": REAL_429})
        self.assertEqual(prov.failure_category, "model_quota")
        ok, info = ProviderQuotaLedger(self.path).is_exhausted("antigravity_acp", model="gemini-4-hydrogen-medium")
        self.assertTrue(ok)
        self.assertGreater(info["reset_ts"], time.time() + 37 * 3600)

    def test_acp_bare_rate_limit_is_not_quota_and_not_recorded(self):
        prov = self._acp()
        prov._map_acp_error("session/prompt", {"message": "rpc error: code = ResourceExhausted"})
        self.assertEqual(prov.failure_category, "model_rate_limit")
        self.assertFalse(self.ledger.is_exhausted("antigravity_acp", model="gemini-4-hydrogen-medium")[0])

    def test_fallback_sees_exhaustion_after_restart(self):
        from yaver_linux.providers.fallback import can_return_to_preferred, is_acp_gemini_quota_exhausted
        self.ledger.mark_exhausted("antigravity_acp", scope="account", reset_ts=time.time() + 3600, message_tr="m")
        fresh_provider = SimpleNamespace(quota_left=lambda: None, _model_quota_limits={})  # new process, no memory
        self.assertTrue(is_acp_gemini_quota_exhausted(fresh_provider)[0])
        ok, _ = can_return_to_preferred("antigravity_acp", manual_disconnect={}, codex_available=True,
                                        codex_provider=None, acp_available=True, acp_provider=fresh_provider)
        self.assertFalse(ok)
        ok2, _ = can_return_to_preferred("antigravity_acp", manual_disconnect={}, codex_available=True,
                                         codex_provider=None, acp_available=True, acp_provider=fresh_provider,
                                         now=time.time() + 7200)
        self.assertTrue(ok2, "quota renewed: safe return to the preferred provider")

    def test_codex_quota_survives_provider_close(self):
        from yaver_linux.providers.fallback import is_codex_quota_exhausted
        self.ledger.mark_exhausted("codex", reset_ts=time.time() + 3600, message_tr="Codex kota sınırında.")
        closed = SimpleNamespace(failure_category="", _quota_exhausted=False, _quota_reset_at=0.0, _rate_limits={})
        self.assertTrue(is_codex_quota_exhausted(closed)[0])

    def test_codex_fresh_snapshot_saying_usable_clears_ledger(self):
        from yaver_linux.providers.codex import CodexProvider
        self.ledger.mark_exhausted("codex", reset_ts=time.time() + 3600, message_tr="Codex kota sınırında.")
        prov = CodexProvider()
        self.addCleanup(prov.close)
        prov._quota({"rateLimits": {"primary": {"usedPercent": 10, "windowDurationMins": 300},
                                    "secondary": {"usedPercent": 20, "windowDurationMins": 10080}}})
        self.assertFalse(self.ledger.is_exhausted("codex")[0])

    def test_codex_snapshot_reached_marks_ledger(self):
        from yaver_linux.providers.codex import CodexProvider
        prov = CodexProvider()
        self.addCleanup(prov.close)
        reset = int(time.time()) + 5000
        prov._quota({"rateLimits": {"primary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": reset}}})
        ok, info = self.ledger.is_exhausted("codex")
        self.assertTrue(ok)
        self.assertAlmostEqual(info["reset_ts"], reset, delta=2)

    def test_paid_api_never_chosen_without_consent(self):
        from yaver_linux.providers.fallback import FallbackContext, choose_fallback
        self.ledger.mark_exhausted("codex", reset_ts=time.time() + 600, message_tr="c")
        self.ledger.mark_exhausted("antigravity_acp", scope="account", reset_ts=time.time() + 600, message_tr="a")
        api = SimpleNamespace(usage_summary=lambda: {"budget_usd": 5.0, "budget_exceeded": False})
        base = dict(enabled=True, order=["codex", "antigravity_acp", "openai_api"], current_provider="codex",
                    tried_providers=set(), mutating_actions=[], manual_disconnect={}, codex_available=True,
                    codex_provider=SimpleNamespace(), acp_available=True,
                    acp_provider=SimpleNamespace(_model_quota_limits={}), acp_models=[],
                    openai_api_configured=True, openai_api_provider=api)
        d = choose_fallback(FallbackContext(allow_paid_api=False, **base))
        self.assertFalse(d.should_fallback)
        self.assertIn("openai_api", d.skipped)
        d2 = choose_fallback(FallbackContext(allow_paid_api=True, **base))
        self.assertEqual(d2.target_provider, "openai_api")


class MediaGenerationQuotaTests(_LedgerCase):
    def _svc(self, agy):
        from yaver_linux.agent.media_generation import MediaGenerationService
        calls = {"codex": 0}

        def codex(*_a, **_k):
            calls["codex"] += 1
            raise RuntimeError("Codex görsel üretimi bu testte kapalı")
        out = Path(self.td.name) / "ws"
        out.mkdir()
        svc = MediaGenerationService(workspace_root_getter=lambda: out, codex_generator=codex, agy_generator=agy)
        return svc, calls

    def test_agy_quota_error_is_recorded_and_not_retried(self):
        from yaver_linux.providers.quota_state import ProviderQuotaError
        hits = {"n": 0}

        def agy(*_a, **_k):
            hits["n"] += 1
            raise ProviderQuotaError("antigravity_acp", REAL_429)
        svc, _ = self._svc(agy)
        r1 = svc.generate_image(prompt="Linux kurtarma rehberi kapak görseli", provider="antigravity_acp")
        self.assertFalse(r1["ok"])
        self.assertEqual(hits["n"], 1)
        self.assertTrue(self.ledger.is_exhausted("antigravity_acp", model="")[0])
        r2 = svc.generate_image(prompt="İkinci görsel", provider="antigravity_acp")
        self.assertEqual(hits["n"], 1, "exhausted agy is not launched again")
        self.assertIn("kota", (r2.get("error") or "").lower())

    def test_parse_agy_stream_detects_quota(self):
        from yaver_linux.agent.media_generation import _agy_quota_text
        upd = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "⚠ " + REAL_429}}
        self.assertTrue(_agy_quota_text(upd))
        self.assertFalse(_agy_quota_text({"sessionUpdate": "agent_message_chunk",
                                          "content": {"type": "text", "text": "Görsel hazır"}}))


if __name__ == "__main__":
    unittest.main()


class ControllerPrerouteTests(unittest.TestCase):
    """Gerçek Controller (ekransız): kotası bilinen sağlayıcıya tur başında hiç istek gönderilmez."""

    @classmethod
    def setUpClass(cls):
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def _controller(self):
        from yaver_linux.controller import Controller
        td = tempfile.TemporaryDirectory(prefix="yaver-preroute-")
        self.addCleanup(td.cleanup)
        d = Path(td.name)
        c = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
        self.addCleanup(c.close)
        c.preferences.set(chatProvider="codex", autoFallbackEnabled=True, autoFallbackAllowPaidApi=False,
                          autoFallbackOrder=["codex", "antigravity_acp", "openai_api"], openaiApiConfigured=True)
        c.setChatProvider("codex")
        self.sent = []
        for prov in (c.codex_provider, c.acp_provider, c.openai_provider):
            prov.send = (lambda *a, _p=prov, **k: self.sent.append(_p))
        return c

    def _pump(self, ms=300):
        from PySide6.QtCore import QEventLoop, QTimer
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def test_all_free_providers_exhausted_and_no_paid_consent_answers_locally(self):
        c = self._controller()
        c._quota_ledger.mark_exhausted("codex", reset_ts=time.time() + 3600, message_tr="Codex kotası tükendi.")
        c._quota_ledger.mark_exhausted("antigravity_acp", reset_ts=time.time() + 7200,
                                       message_tr="Google AI Pro kota sınırında.")
        c.sendMessage("Linux'ta açılış sorunlarını nasıl çözerim?")
        self._pump()
        self.assertEqual(self.sent, [], "no request to an exhausted provider, none to the paid API")
        self.assertEqual(c._chat_provider, "codex")
        reply = str(c.messages[-1].get("text") or "")
        self.assertIn("kota", reply.lower())
        self.assertIn("Ücretli OpenAI API", reply)

    def test_exhausted_preferred_is_skipped_without_a_request_and_saved_choice_kept(self):
        c = self._controller()
        c._quota_ledger.mark_exhausted("codex", reset_ts=time.time() + 3600, message_tr="Codex kotası tükendi.")
        c.sendMessage("Bana dört dizelik özgün bir kış şiiri yaz")
        self._pump()
        self.assertNotIn(c.codex_provider, self.sent)
        self.assertEqual(c._chat_provider, "antigravity_acp")
        self.assertEqual(c.preferences.values.get("chatProvider"), "codex", "owner's saved provider unchanged")
        self.assertEqual(c._preferred_provider_before_fallback[0], "codex")
        self.assertGreater(c._fallback_return_after, time.time() + 3500, "return waits for the real reset")

    def test_return_to_preferred_after_reset(self):
        c = self._controller()
        c._quota_ledger.mark_exhausted("codex", reset_ts=time.time() + 3600, message_tr="Codex kotası tükendi.")
        c.sendMessage("Bana dört dizelik özgün bir kış şiiri yaz")
        self._pump()
        self.assertEqual(c._chat_provider, "antigravity_acp")
        # Quota renewed: the server snapshot lifts the wall and the return window has passed.
        c._quota_ledger.clear("codex")
        c._fallback_return_after = 0.0
        c._turn_fallback_active = False
        self.assertTrue(c._maybe_return_to_preferred_provider())
        self.assertEqual(c._chat_provider, "codex")
