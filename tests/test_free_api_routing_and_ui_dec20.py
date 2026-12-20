from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from yaver_linux.preferences import Preferences
from yaver_linux.providers import free_api
from yaver_linux.providers.fallback import (
    FallbackContext,
    choose_fallback,
    choose_reliable_recovery,
)


class FreeApiQualityRoutingTests(unittest.TestCase):
    def test_high_risk_tasks_blocked_from_unverified_free_models(self) -> None:
        # Complex desktop control
        ok, cat, _ = free_api.assess_free_task_suitability("Brave penceresinde sağ üst menüye tıkla ve ekran kontrolü yap")
        self.assertFalse(ok)
        self.assertEqual(cat, "desktop_control")

        # Critical system/package operation
        ok, cat, _ = free_api.assess_free_task_suitability("pacman ile sistem paketlerini güncelle ve snapshot al")
        self.assertFalse(ok)
        self.assertEqual(cat, "critical_system")

        # Security / Guardian decision
        ok, cat, _ = free_api.assess_free_task_suitability("Muhafız karantina ve parola deposu güvenlik kararını değerlendir")
        self.assertFalse(ok)
        self.assertEqual(cat, "security_decision")

        # Mutating actions already started
        ok, cat, _ = free_api.assess_free_task_suitability("Devam et", mutating_actions=["files.write_text"])
        self.assertFalse(ok)
        self.assertEqual(cat, "mutating_in_progress")

        # Vision required on text-only free model
        ok, cat, _ = free_api.assess_free_task_suitability("Bu ekran görüntüsünü oku", has_image=True, model_supports_vision=False)
        self.assertFalse(ok)
        self.assertEqual(cat, "vision_unsupported")

    def test_lightweight_turkish_chat_summary_and_research_allowed(self) -> None:
        for prompt, expected_cat in (
            ("Merhaba, bugünkü notlarımı kısaca özetle.", "summarize_draft"),
            ("Wayland ile X11 arasındaki temel fark nedir, araştırıp anlat.", "research_light"),
            ("Selam Yaver, nasılsın?", "chat"),
        ):
            ok, cat, _ = free_api.assess_free_task_suitability(prompt)
            self.assertTrue(ok, prompt)
            self.assertEqual(cat, expected_cat)

    def test_fallback_blocks_free_openrouter_for_security_and_desktop_but_allows_chat(self) -> None:
        free_prov = SimpleNamespace(
            is_free_service=True,
            _model="z-ai/glm-5.3:free",
            _model_supports_vision=lambda _m: False,
            usage_summary=lambda: {"budget_usd": 0.0, "budget_exceeded": False},
        )

        def _make_ctx(prompt: str) -> FallbackContext:
            return FallbackContext(
                enabled=True,
                order=["codex", "antigravity_acp", "openai_api"],
                allow_paid_api=False,
                current_provider="codex",
                tried_providers=set(),
                mutating_actions=[],
                manual_disconnect={},
                codex_available=True,
                codex_provider=None,
                acp_available=False,
                acp_provider=None,
                acp_models=[],
                openai_api_configured=True,
                openai_api_provider=free_prov,
                openai_api_model="z-ai/glm-5.3:free",
                user_text=prompt,
            )

        sec_dec = choose_fallback(_make_ctx("Muhafız güvenlik uyarısı ve parola deposu erişimini incele"))
        self.assertFalse(sec_dec.should_fallback)
        self.assertIn("openai_api", sec_dec.skipped)

        desk_dec = choose_fallback(_make_ctx("Masaüstünde fare imleciyle uygulamaya tıkla"))
        self.assertFalse(desk_dec.should_fallback)

        chat_dec = choose_fallback(_make_ctx("Bu Türkçe metni kısaca özetle"))
        self.assertTrue(chat_dec.should_fallback)
        self.assertEqual(chat_dec.target_provider, "openai_api")

    def test_reliable_recovery_returns_to_trusted_provider_without_loop_or_paid_api(self) -> None:
        free_prov = SimpleNamespace(is_free_service=True)
        base = FallbackContext(
            enabled=True,
            order=["codex", "antigravity_acp", "openai_api"],
            allow_paid_api=True,  # must still be ignored by reliable recovery
            current_provider="openai_api",
            tried_providers=set(),
            mutating_actions=[],
            manual_disconnect={},
            codex_available=True,
            codex_provider=None,
            acp_available=True,
            acp_provider=None,
            acp_models=[{"id": "gemini-4-hydrogen"}],
            openai_api_configured=True,
            openai_api_provider=free_prov,
            openai_api_model="z-ai/glm-5.3:free",
            user_text="Bana kısa bir özet yaz",
        )
        rec1 = choose_reliable_recovery(base)
        self.assertTrue(rec1.should_fallback)
        self.assertEqual(rec1.target_provider, "codex")

        # Anti-loop: once openai_api was already tried, recovery never loops again
        loop_ctx = FallbackContext(**{**base.__dict__, "tried_providers": {"codex", "openai_api"}})
        rec_loop = choose_reliable_recovery(loop_ctx)
        self.assertFalse(rec_loop.should_fallback)

    def test_preferences_default_free_quota_saver_is_opt_in_and_summary_plain_turkish(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefs = Preferences(Path(td) / "prefs.json")
            self.assertFalse(prefs.values["freeQuotaSaverEnabled"])
            self.assertEqual(prefs.values["chatProvider"], "codex")
            self.assertEqual(prefs.values["openaiApiService"], "openai")

        s = free_api.free_provider_summary(key_saved=False, connected=False)
        self.assertIn("OpenRouter", s["provider_name"])
        self.assertIn("50", s["limits"])
        self.assertIn("Anahtar kayıtlı değil", s["connection_status"])
        self.assertIn("sohbet", s["suitable_tasks"].lower())
        self.assertIn("güvenlik", s["restricted_tasks"].lower())


if __name__ == "__main__":
    unittest.main()
