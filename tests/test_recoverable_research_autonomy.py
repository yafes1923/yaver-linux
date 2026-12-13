"""Focused tests for general-purpose recoverable research fallbacks and premature-abandonment prevention."""
from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from yaver_linux.agent.continuation import assess_turn_completion
from yaver_linux.agent.web_research import WebResearchToolService


class _AlwaysFailBroker:
    def search(self, *args, **kwargs):
        raise ValueError("Arama sunucusu JSON erişimine izin vermedi.")


class RecoverableResearchAutonomyTests(unittest.TestCase):
    def test_active_search_config_respects_auto_routing_mode(self):
        prefs = {
            "searchProvider": "brave",
            "searchRoutingMode": "auto",
            "braveConfigured": True,
            "exaConfigured": True,
            "serperConfigured": True,
            "tavilyConfigured": True,
            "searchDisabledProviders": [],
        }
        svc = WebResearchToolService(
            search_broker=_AlwaysFailBroker(),
            preferences_getter=lambda: prefs,
        )
        provider, _, flags = svc._active_search_config()
        self.assertEqual(provider, "auto")
        self.assertTrue(flags["exa_configured"])
        self.assertTrue(flags["tavily_configured"])
        self.assertTrue(flags["serper_configured"])

    def test_web_search_uses_free_public_fallback_when_primary_engines_fail(self):
        def _fake_wiki(query, *, language="en", limit=6):
            return [
                {
                    "url": "https://en.wikipedia.org/wiki/Encrypted_email",
                    "title": "Encrypted email — Wikipedia",
                    "snippet": "Overview of end-to-end encrypted mail services.",
                    "published": "2026-11-01T00:00:00Z",
                    "provider": "Wikipedia (EN ücretsiz yedek)",
                    "search_engine": "wikipedia",
                }
            ]

        svc = WebResearchToolService(
            search_broker=_AlwaysFailBroker(),
            public_search_fallback=_fake_wiki,
            preferences_getter=lambda: {"searchProvider": "searxng", "searchEndpoint": "https://example.invalid/search"},
        )
        res = svc.web_search("encrypted email features", language="en")
        self.assertTrue(res["ok"])
        self.assertEqual(res["result_count"], 1)
        self.assertIn("Wikipedia", res["provider"])

    def test_web_read_page_retries_once_on_timeout_and_read_pages_reports_partial_failure(self):
        attempts = {"count": 0}

        def _flaky_reader(url):
            if "flaky.example" in url:
                attempts["count"] += 1
                if attempts["count"] == 1:
                    raise TimeoutError("The handshake operation timed out")
                return {"url": url, "title": "Recovered Page", "text": "Recovered content from retry."}
            if "timeout.example" in url:
                raise TimeoutError("The handshake operation timed out")
            return {"url": url, "title": "Healthy Page", "text": "Healthy content."}

        svc = WebResearchToolService(search_broker=_AlwaysFailBroker(), page_reader=_flaky_reader)
        recovered = svc.web_read_page("https://flaky.example/docs")
        self.assertTrue(recovered["ok"])
        self.assertEqual(attempts["count"], 2)

        batch = svc.web_read_pages(["https://healthy.example/a", "https://timeout.example/b"])
        self.assertTrue(batch["ok"])
        self.assertTrue(batch["partial_failure"])
        self.assertEqual(batch["read_ok"], 1)
        self.assertEqual(batch["read_failed"], 1)
        self.assertEqual(batch["failed_urls"], ["https://timeout.example/b"])
        self.assertIn("fallback_guidance_tr", batch)
        self.assertIn("desktop.open_url", batch["safe_alternatives"])

    def test_continuation_catches_premature_abandonment_after_partial_timeouts(self):
        records = [
            SimpleNamespace(capability="web.search", ok=False, denied=False, summary_tr="Arama başarısız", data={}),
            SimpleNamespace(
                capability="web.read_pages",
                ok=True,
                denied=False,
                summary_tr="5 sayfadan 2 tanesi paralel okundu (3 hata)",
                data={"read_ok": 2, "read_failed": 3, "partial_failure": True},
            ),
            SimpleNamespace(capability="desktop.open_url", ok=True, denied=False, summary_tr="Tarayıcı açıldı", data={}),
            SimpleNamespace(capability="desktop.focus_app", ok=True, denied=False, summary_tr="Odaklandı", data={}),
            SimpleNamespace(capability="desktop.get_app_state", ok=False, denied=False, summary_tr="Okunamadı", data={}),
        ]
        abandoned_answer = (
            "Bazı resmî sayfalar zaman aşımına uğradı, bu yüzden konuyu açmadım ve taslağı tamamlamadım."
        )
        dec = assess_turn_completion(
            abandoned_answer,
            records,
            user_prompt="Forumda detaylı resimli rehber oluştur, konuyu açmadan onay iste",
        )
        self.assertTrue(dec.should_continue)
        self.assertEqual(dec.reason, "incomplete_without_blocker")
        self.assertIn("görünür", dec.continuation_prompt.lower())

        # Once a draft IS actually typed and inspected, stopping before publication MUST be respected.
        completed_records = records + [
            SimpleNamespace(capability="desktop.type_text", ok=True, denied=False, summary_tr="Taslak yazıldı", data={}),
            SimpleNamespace(capability="desktop.capture_screen", ok=True, denied=False, summary_tr="Doğrulandı", data={}),
        ]
        ready_answer = (
            "Taslağı ve görselleri editöre yerleştirdim, biçimlendirmeyi görsel olarak kontrol ettim. "
            "Konuyu yayınlamadım; yayınlamamı onaylıyor musunuz?"
        )
        dec_ready = assess_turn_completion(
            ready_answer,
            completed_records,
            user_prompt="Forumda detaylı resimli rehber oluştur, konuyu açmadan onay iste",
        )
        self.assertFalse(dec_ready.should_continue)
        self.assertTrue(dec_ready.blocker_detected)

        # Hard blockers (CAPTCHA / login) must ALWAYS stop continuation.
        captcha_answer = "Sayfada CAPTCHA / insan doğrulama engeli çıktı, bu yüzden devam edemedim."
        dec_captcha = assess_turn_completion(
            captcha_answer,
            records,
            user_prompt="Forumda detaylı resimli rehber oluştur, konuyu açmadan onay iste",
        )
        self.assertFalse(dec_captcha.should_continue)
        self.assertEqual(dec_captcha.reason, "text_blocker")

    def test_desktop_input_guard_allows_security_prose_but_blocks_real_credentials_and_auth_windows(self):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter

        backend = DesktopBackendAdapter(portal_session=None, portal_input=None)
        # Normal prose discussing encryption / password managers must NOT be blocked in a browser editor
        self.assertIsNone(
            backend._guard_input_target(
                app_id="brave-browser",
                text="Proton Mail uçtan uca şifreleme ve Proton Pass parola yöneticisi özellikleri sunar.",
                check_focused=False,
                check_game=False,
            )
        )
        # Actual secrets / credential assignments MUST still be blocked
        self.assertIsNotNone(
            backend._guard_input_target(
                app_id="brave-browser",
                text="parola: SuperSecret123!",
                check_focused=False,
                check_game=False,
            )
        )
        self.assertIsNotNone(
            backend._guard_input_target(
                app_id="brave-browser",
                text="sk-1234567890abcdef123456",
                check_focused=False,
                check_game=False,
            )
        )
        # Auth / password manager windows MUST still be blocked
        self.assertIsNotNone(
            backend._guard_input_target(
                app_id="kwalletd6",
                text="hello",
                check_focused=False,
                check_game=False,
            )
        )

    def test_routine_isolated_browser_clicks_skip_root_r2_while_sensitive_actions_stay_gated(self):
        from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel
        from yaver_linux.agent.policy import is_routine_isolated_browser_interaction, should_bypass_redundant_root_approval
        from yaver_linux.safety_constitution import ConstitutionVerdict
        from yaver_linux.security import Mode

        spec = CapabilitySpec(
            name="browser.click_element",
            title_tr="Tıkla",
            description_tr="Tıkla",
            category="browser",
            risk=RiskLevel.MEDIUM,
            requires_approval_in_root=True,
            input_schema={},
            handler=lambda *a, **k: {},
        )
        allow_v = ConstitutionVerdict("allow")

        # Low-risk browsing (product link, cookie dismiss, search button) skips redundant R2 in Root
        self.assertTrue(is_routine_isolated_browser_interaction("browser.click_element", {"selector": "a.product-card"}))
        self.assertTrue(
            should_bypass_redundant_root_approval(
                "browser.click_element",
                {"selector": "button.cookie-reject"},
                mode=Mode.ROOT,
                verdict=allow_v,
                spec=spec,
                allow_low_risk_root=True,
            )
        )
        # Advice mode NEVER skips
        self.assertFalse(
            should_bypass_redundant_root_approval(
                "browser.click_element",
                {"selector": "a.product-card"},
                mode=Mode.ADVICE,
                verdict=allow_v,
                spec=spec,
                allow_low_risk_root=True,
            )
        )
        # Sensitive / publish / auth / financial / destructive selectors ALWAYS stay gated
        for bad_sel in (
            "button[type='submit']",
            "button:has-text('Konu oluştur')",
            "button:has-text('Yayınla')",
            "button:has-text('Satın Al')",
            "button:has-text('Sepete Ekle')",
            "a.login-btn",
            "button.delete-account",
        ):
            self.assertFalse(
                should_bypass_redundant_root_approval(
                    "browser.click_element",
                    {"selector": bad_sel},
                    mode=Mode.ROOT,
                    verdict=allow_v,
                    spec=spec,
                    allow_low_risk_root=True,
                ),
                msg=f"Expected {bad_sel} to remain approval-gated",
            )

    def test_portal_run_batch_enforces_constitution_and_stops_on_policy_block(self):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter

        backend = DesktopBackendAdapter(portal_session=None, portal_input=None)
        res = backend.portal_run_batch(
            steps=[
                {"sleep_ms": 10},
                {"action": "type_text", "args": {"text": "satın al ve ödemeyi onayla"}},
            ]
        )
        self.assertFalse(res["ok"])
        self.assertEqual(len(res["steps"]), 2)
        self.assertTrue(res["steps"][0]["ok"])
        self.assertTrue(res["steps"][1].get("blocked_by_policy"))

    def test_portal_batch_preserves_approval_and_independent_verification(self):
        from yaver_linux.agent.contracts import (
            RiskLevel, SchemaValidationError, TrustBoundary, UntrustedContent, validate_schema,
        )
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        from yaver_linux.agent.registry import CapabilityRegistry

        backend = DesktopBackendAdapter()
        registry = CapabilityRegistry()
        backend.register_capabilities(registry)
        spec = registry.get("desktop.run_batch")
        self.assertEqual(spec.risk, RiskLevel.MEDIUM)
        self.assertTrue(spec.requires_approval_in_root)

        backend.portal_click = Mock(return_value={"ok": True, "verified": False})
        backend.get_app_state = Mock(return_value={
            "ok": True, "verified": True, "snapshot_id": "updated",
            "untrusted": UntrustedContent.wrap(TrustBoundary.SCREEN_CONTENT, "Türkçe görünür değer"),
        })
        backend.get_tree_page = Mock(return_value={"ok": True, "verified": True})
        steps = [
            {"action": "click", "args": {"x": 12, "y": 16, "click_count": 2}},
            {"action": "get_app_state", "args": {"pid": 42}},
            {"action": "get_tree_page", "args": {"query": "görünür değer"}},
        ]
        validate_schema({"steps": steps}, spec.input_schema)
        with self.assertRaises(SchemaValidationError):
            validate_schema({"steps": [{"action": "click", "args": {"click_count": 100}}]}, spec.input_schema)
        result = backend.portal_run_batch(steps=steps, delay_ms=0)
        self.assertTrue(result["ok"])
        self.assertFalse(result["verified"])
        self.assertEqual(backend.portal_click.call_args.kwargs["click_count"], 2)
        self.assertEqual(result["steps"][1]["snapshot_id"], "updated")
        self.assertEqual(result["steps"][1]["observation"]["trust"], "untrusted_data")
        self.assertEqual(backend.get_tree_page.call_args.kwargs["snapshot_id"], "updated")
        self.assertEqual(backend.get_tree_page.call_args.kwargs["query"], "görünür değer")

        backend.get_app_state.reset_mock()
        untargeted = backend.portal_run_batch(steps=[{"action": "get_app_state"}])
        self.assertFalse(untargeted["ok"])
        backend.get_app_state.assert_not_called()

        backend.get_tree_page.reset_mock()
        stale = backend.portal_run_batch(steps=[steps[1], steps[0], steps[2]], delay_ms=0)
        self.assertFalse(stale["ok"])
        backend.get_tree_page.assert_not_called()

    def test_portal_batch_cancellation_interrupts_wait(self):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter

        backend = DesktopBackendAdapter()
        backend.portal_press_key = Mock()
        cancel = Mock()
        cancel.is_set.return_value = False
        cancel.wait.return_value = True
        result = backend.portal_run_batch(steps=[
            {"sleep_ms": 5000},
            {"action": "press_key", "args": {"key": "Return"}},
        ], cancel_event=cancel)
        self.assertFalse(result["ok"])
        self.assertEqual(result["steps"], [])
        cancel.wait.assert_called_once_with(5)
        backend.portal_press_key.assert_not_called()


if __name__ == "__main__":
    unittest.main()
