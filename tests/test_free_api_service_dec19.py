"""The free service must be opt-in, must never reach a paid model and must fit the existing fallback chain."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QCoreApplication

try:
    from tests.test_openai_api_provider import _FakeHTTPResponse, _FakeHTTPSConnection, _pump, _sse
except ImportError:
    from test_openai_api_provider import _FakeHTTPResponse, _FakeHTTPSConnection, _pump, _sse
from yaver_linux.preferences import Preferences
from yaver_linux.providers import free_api
from yaver_linux.providers.fallback import FallbackContext, choose_fallback
from yaver_linux.providers.openai_api import OpenAIProvider

APP = QCoreApplication.instance() or QCoreApplication([])
ZERO = {"prompt": "0", "completion": "0"}
GLM = "z-ai/glm-5.3:free"


def row(mid, **kw):
    return {"id": mid, "pricing": ZERO, "context_length": 262144, "supported_parameters": ["tools"],
            "architecture": {"input_modalities": ["text"]}, **kw}


ROWS = [row(GLM), row("google/gemma-4-31b-it:free", architecture={"input_modalities": ["text", "image"]}),
        row("openai/gpt-6"), row("x/paid:free", pricing={"prompt": "0", "completion": "0.01"}),
        row("x/no-price:free", pricing={}), row("x/no-tools:free", supported_parameters=[]),
        row("x/short:free", context_length=8000), row("~z-ai/glm-latest:free"), row("liquid/tiny:free")]


class CatalogTests(unittest.TestCase):
    def test_only_free_tool_capable_models_are_listed(self):
        entries, best = free_api.catalog(ROWS)
        self.assertEqual([e["id"] for e in entries], [GLM, "google/gemma-4-31b-it:free", "liquid/tiny:free"])
        self.assertEqual(best, GLM)
        self.assertEqual(entries[1]["inputModalities"], ["text", "image"])

    def test_no_default_when_only_narrow_models_remain(self):
        self.assertEqual(free_api.catalog([row("liquid/tiny:free")])[1], "")

    def test_paid_model_is_refused_before_the_network(self):
        for model in ("openai/gpt-6", "gpt-6-sol", "", "z-ai/glm-5.3", "a/b:free:paid"):
            with self.assertRaises(ValueError):
                free_api.restrict({"model": model})
        out = free_api.restrict({"model": GLM})["provider"]
        self.assertEqual((out["data_collection"], out["max_price"]), ("deny", {"prompt": 0, "completion": 0}))


class ServiceTests(unittest.TestCase):
    def _provider(self, tmp, post=None, key_status=200, service="openrouter_free"):
        prefs = Preferences(Path(tmp) / "p.json")
        prefs.set(openaiApiService=service)
        self.log, self.hosts = [], []
        ok = lambda: _sse({"model": "z-ai/glm-5.3", "choices": [{"delta": {"content": "Merhaba"}, "finish_reason": "stop"}]},
                  {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 2, "cost": 0}})
        routes = {("GET", "/api/v1/key"): lambda b, h: _FakeHTTPResponse(key_status, b"{}"),
                  ("GET", "/api/v1/models"): lambda b, h: _FakeHTTPResponse(200, json.dumps({"data": ROWS}).encode()),
                  ("POST", "/api/v1/chat/completions"): post or (
                      lambda b, h: ok())}
        store = Mock()
        store.get.side_effect = lambda name: "anahtar-" + name

        def factory(host, **kw):
            self.hosts.append(host)
            return _FakeHTTPSConnection(routes, self.log)
        provider = OpenAIProvider(Path(tmp), preferences=prefs, store=store, connection_factory=factory)
        self.errors, self.done, self.text = [], [], []
        provider.error.connect(self.errors.append)
        provider.completed.connect(self.done.append)
        provider.delta.connect(self.text.append)
        return provider

    def test_default_is_the_existing_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs = Preferences(Path(tmp) / "p.json")
            self.assertEqual(prefs.values["openaiApiService"], "openai")
            self.assertFalse(prefs.values["openrouterFreeConfigured"])
            prefs.set(openaiApiService="bilinmeyen")
            self.assertEqual(prefs.values["openaiApiService"], "openai")
            self.assertFalse(OpenAIProvider(Path(tmp), preferences=prefs, store=Mock()).is_free_service)

    def test_answer_uses_only_the_free_endpoint_and_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self._provider(tmp)
            p.connect_service()
            self.assertTrue(_pump(lambda: p.authenticated))
            p.send("merhaba", model=GLM)
            self.assertTrue(_pump(lambda: bool(self.done)))
            self.assertEqual("".join(self.text), "Merhaba")
            self.assertEqual(set(self.hosts), {"openrouter.ai"})
            self.assertEqual({r["headers"]["Authorization"] for r in self.log}, {"Bearer anahtar-openrouter-free"})
            body = json.loads(self.log[-1]["body"])
            self.assertEqual(body["model"], GLM)
            self.assertEqual(body["provider"]["max_price"], {"prompt": 0, "completion": 0})
            self.assertEqual(p.usage_summary()["estimated_cost_usd"], 0.0)

    def test_paid_model_and_unknown_vision_never_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self._provider(tmp)
            p.connect_service()
            self.assertTrue(_pump(lambda: p.authenticated))
            before = len(self.log)
            p.send("merhaba", model="gpt-6-sol")
            p.send("bu ne", model=GLM, image_url="data:image/png;base64,AAAA")
            self.assertEqual(len(self.errors), 2)
            self.assertEqual(len(self.log), before)

    def test_limit_is_reported_without_a_paid_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self._provider(tmp, post=lambda b, h: _FakeHTTPResponse(429, b'{"error":{"code":429}}'))
            p.connect_service()
            self.assertTrue(_pump(lambda: p.authenticated))
            p.send("merhaba", model=GLM)
            self.assertTrue(_pump(lambda: bool(self.errors)))
            self.assertIn("Ücretli modele geçilmedi", self.errors[-1])
            self.assertEqual(p.failure_category, "model_rate_limit")
            self.assertEqual(sum(r["method"] == "POST" for r in self.log), 1)

    def test_a_reported_charge_stops_the_turn(self):
        bad = _sse({"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0.01}})
        with tempfile.TemporaryDirectory() as tmp:
            p = self._provider(tmp, post=lambda b, h: bad)
            p.connect_service()
            self.assertTrue(_pump(lambda: p.authenticated))
            p.send("merhaba", model=GLM)
            self.assertTrue(_pump(lambda: bool(self.errors)))
            self.assertIn("ücret bildirdi", self.errors[-1])

    def test_messages_name_the_selected_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self._provider(tmp, post=lambda b, h: _FakeHTTPResponse(500, b"{}"))
            p.connect_service()
            self.assertTrue(_pump(lambda: p.authenticated))
            p.send("merhaba", model=GLM)
            self.assertTrue(_pump(lambda: bool(self.errors)))
            self.assertIn("OpenRouter", self.errors[-1])
            self.assertNotIn("OpenAI API", self.errors[-1])

    def test_invalid_key_does_not_connect(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self._provider(tmp, key_status=401)
            p.connect_service()
            self.assertTrue(_pump(lambda: bool(self.errors)))
            self.assertFalse(p.authenticated)
            self.assertNotIn("/api/v1/models", [r["path"] for r in self.log])


class FallbackTests(unittest.TestCase):
    def _choose(self, free, configured=True, enabled=True):
        api = SimpleNamespace(is_free_service=free, usage_summary=lambda: {"budget_usd": 5.0, "budget_exceeded": False})
        return choose_fallback(FallbackContext(
            enabled=enabled, order=["codex", "antigravity_acp", "openai_api"], allow_paid_api=False,
            current_provider="codex", tried_providers=set(), mutating_actions=[], manual_disconnect={},
            codex_available=True, codex_provider=None, acp_available=False, acp_provider=None, acp_models=[],
            openai_api_configured=configured, openai_api_provider=api, openai_api_model=GLM))

    def test_free_service_needs_no_paid_permission_but_paid_still_does(self):
        self.assertEqual(self._choose(True).target_provider, "openai_api")
        self.assertFalse(self._choose(False).should_fallback)

    def test_free_service_stays_optional(self):
        self.assertFalse(self._choose(True, configured=False).should_fallback)
        self.assertFalse(self._choose(True, enabled=False).should_fallback)


if __name__ == "__main__":
    unittest.main()
