"""Unit tests for OpenAI API provider, secure key handling, token/cost ledger, and manual provider switching."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

from yaver_linux.controller import Controller
from yaver_linux.credentials import SERVICES
from yaver_linux.preferences import Preferences
from yaver_linux.providers.openai_api import OpenAIProvider
from yaver_linux.security import Mode
from yaver_linux.providers.openai_usage import (
    OpenAIUsageStore,
    estimate_cost_usd,
    is_chat_model,
    model_catalog_entries,
    recommend_research_model,
)


class _FakeSecretStore:
    def __init__(self, initial=None):
        self.data = dict(initial or {})

    def get(self, service):
        return self.data.get(service, '')

    def store(self, service, secret):
        self.data[service] = secret

    def clear(self, service):
        self.data.pop(service, None)


class _FakeHTTPResponse:
    def __init__(self, status=200, body=b'', content_type='application/json'):
        self.status = status
        self._buf = io.BytesIO(body)
        self._ctype = content_type

    def getheader(self, name, default=None):
        if name.lower() == 'content-type':
            return self._ctype
        return default

    def read(self, n=-1):
        return self._buf.read(n)

    def readline(self, limit=-1):
        return self._buf.readline(limit)


class _FakeHTTPSConnection:
    def __init__(self, routes, recorder):
        self.routes = routes
        self.recorder = recorder
        self._resp = None
        self.closed = False

    def request(self, method, path, body=None, headers=None):
        self.recorder.append({'method': method, 'path': path, 'body': body, 'headers': dict(headers or {})})
        handler = self.routes.get((method, path))
        if handler is None:
            self._resp = _FakeHTTPResponse(404, b'{"error":{"code":"not_found"}}')
        else:
            self._resp = handler(body, headers or {})

    def getresponse(self):
        return self._resp

    def close(self):
        self.closed = True


def _sse(*events, done=True):
    body = b''.join(b'data: ' + json.dumps(event).encode() + b'\n\n' for event in events)
    if done:
        body += b'data: [DONE]\n\n'
    return _FakeHTTPResponse(200, body, content_type='text/event-stream')


def _tool_events(*, usage=420, finish='tool_calls'):
    return (
        {'choices': [{'delta': {'tool_calls': [
            {'index': 0, 'id': 'call_fixture', 'type': 'function',
             'function': {'name': 'files_read_text', 'arguments': '{"path":'}},
        ]}}]},
        {'choices': [{'delta': {'tool_calls': [
            {'index': 0, 'function': {'arguments': '"ornek.txt"}'}},
        ]}, 'finish_reason': finish}]},
        {'choices': [], 'usage': {'prompt_tokens': usage, 'completion_tokens': 20,
                                   'prompt_tokens_details': {'cached_tokens': min(usage, 128)}}},
    )


def _pump(pred, timeout_ms=3000):
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(20)
    done = {'ok': False}

    def check():
        if pred():
            done['ok'] = True
            timer.stop()
            loop.quit()

    timer.timeout.connect(check)
    QTimer.singleShot(timeout_ms, loop.quit)
    timer.start()
    check()
    if not done['ok']:
        loop.exec()
    timer.stop()
    return done['ok']


class OpenAIApiProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QCoreApplication.instance() or QCoreApplication([])

    def test_1_credentials_preferences_and_usage_ledger(self):
        self.assertIn('openai-api', SERVICES)
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            prefs = Preferences(runtime)
            self.assertEqual(prefs.values['chatProvider'], 'codex')
            self.assertEqual(prefs.values['openaiApiBudgetUsd'], 4.84)
            self.assertTrue(prefs.values['openaiApiAutoConnect'])
            self.assertFalse(prefs.values['openaiApiConfigured'])

            prefs.set(chatProvider='openai_api', openaiApiModel='gpt-5.6-terra', openaiApiBudgetUsd=4.84)
            reloaded = Preferences(runtime)
            self.assertEqual(reloaded.values['chatProvider'], 'openai_api')
            self.assertEqual(reloaded.values['openaiApiModel'], 'gpt-5.6-terra')
            self.assertEqual(reloaded.values['openaiApiBudgetUsd'], 4.84)

            # Usage pricing and filtering (including GPT-5.6/GPT-6 and search-api exclusion)
            self.assertTrue(is_chat_model('gpt-4.1-mini'))
            self.assertTrue(is_chat_model('gpt-5.6-terra'))
            self.assertTrue(is_chat_model('gpt-6.1-terra'))
            self.assertTrue(is_chat_model('gpt-5-mini-2025-08-07'))
            self.assertFalse(is_chat_model('whisper-1'))
            self.assertFalse(is_chat_model('text-embedding-3-small'))
            self.assertFalse(is_chat_model('gpt-4o-realtime-preview'))
            self.assertFalse(is_chat_model('gpt-5-pro'))
            self.assertFalse(is_chat_model('gpt-5-search-api'))
            self.assertFalse(is_chat_model('gpt-5-search-api-2025-10-14'))

            raw_ids = ['whisper-1', 'text-embedding-3-large', 'gpt-5-search-api', 'gpt-4o', 'gpt-4.1-mini', 'gpt-4o-mini', 'gpt-5-mini']
            entries, rec = model_catalog_entries(raw_ids)
            self.assertEqual(rec, 'gpt-4.1-mini')
            self.assertEqual(recommend_research_model(['gpt-4o-mini', 'gpt-5-mini']), 'gpt-5-mini')
            self.assertTrue(any(e['id'] == 'gpt-4.1-mini' and e['default'] for e in entries))
            self.assertNotIn('whisper-1', [e['id'] for e in entries])
            self.assertNotIn('gpt-5-search-api', [e['id'] for e in entries])

            cost_terra, known_terra = estimate_cost_usd('gpt-5.6-terra', input_tokens=1000, output_tokens=500, cached_input_tokens=200)
            self.assertTrue(known_terra)
            # 800*2.0 + 200*0.2 + 500*12.0 = 1600 + 40 + 6000 = 7640 / 1_000_000 = 0.00764
            self.assertAlmostEqual(cost_terra, 0.00764, places=6)

            cost, known = estimate_cost_usd('gpt-4.1-mini-2025-04-14', input_tokens=1000, output_tokens=500, cached_input_tokens=200)
            self.assertTrue(known)
            # 800*0.40 + 200*0.10 + 500*1.60 = 320 + 20 + 800 = 1140 / 1_000_000 = 0.00114
            self.assertAlmostEqual(cost, 0.00114, places=6)

            store = OpenAIUsageStore(runtime / 'openai-api-usage.sqlite3')
            rec_row = store.record('gpt-4.1-mini', 'gpt-4.1-mini-2025-04-14', 1000, 500, 200)
            self.assertEqual(rec_row['total_tokens'], 1500)
            # Persistence across restart: re-open a brand new store instance on the same file
            reopened = OpenAIUsageStore(runtime / 'openai-api-usage.sqlite3')
            summary = reopened.summary(4.84)
            self.assertEqual(summary['calls'], 1)
            self.assertAlmostEqual(summary['estimated_cost_usd'], 0.00114, places=6)
            self.assertAlmostEqual(summary['budget_usd'], 4.84, places=2)
            self.assertFalse(summary['budget_exceeded'])

    def test_2_provider_connect_stream_usage_and_budget_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            prefs = Preferences(runtime)
            prefs.set(openaiApiBudgetUsd=1.0)
            secrets = _FakeSecretStore({'openai-api': 'sk-test-valid-secret-key-123456'})
            requests_log = []

            sse_payload = (
                'data: {"id":"chatcmpl-1","model":"gpt-4.1-mini-2025-04-14","choices":[{"delta":{"content":"Merhaba "}}]}\n\n'
                'data: {"id":"chatcmpl-1","model":"gpt-4.1-mini-2025-04-14","choices":[{"delta":{"content":"dünya."}}]}\n\n'
                'data: {"id":"chatcmpl-1","model":"gpt-4.1-mini-2025-04-14","choices":[],"usage":{"prompt_tokens":420,"completion_tokens":80,"prompt_tokens_details":{"cached_tokens":100}}}\n\n'
                'data: [DONE]\n\n'
            ).encode('utf-8')

            routes = {
                ('GET', '/v1/models'): lambda b, h: _FakeHTTPResponse(
                    200,
                    json.dumps({'data': [{'id': 'gpt-4.1-mini'}, {'id': 'gpt-4o-mini'}, {'id': 'whisper-1'}]}).encode('utf-8'),
                ),
                ('POST', '/v1/chat/completions'): lambda b, h: _FakeHTTPResponse(
                    200,
                    sse_payload,
                    content_type='text/event-stream; charset=utf-8',
                ),
            }

            provider = OpenAIProvider(
                runtime,
                preferences=prefs,
                store=secrets,
                connection_factory=lambda host, **kw: _FakeHTTPSConnection(routes, requests_log),
            )
            models_seen = []
            chunks = []
            completions = []
            errors = []
            provider.modelsChanged.connect(models_seen.append)
            provider.delta.connect(chunks.append)
            provider.completed.connect(completions.append)
            provider.error.connect(errors.append)

            provider.connect_service()
            self.assertTrue(_pump(lambda: provider.authenticated and bool(models_seen)))
            self.assertEqual([m['id'] for m in models_seen[-1]], ['gpt-4.1-mini', 'gpt-4o-mini'])
            self.assertEqual(provider.recommended_model, 'gpt-4.1-mini')

            provider.send('Kısa merhaba de', model='gpt-4.1-mini')
            self.assertTrue(_pump(lambda: bool(completions)))
            self.assertEqual(completions[-1], 'completed')
            self.assertEqual(''.join(chunks), 'Merhaba dünya.')
            self.assertEqual(provider.configured_model, 'gpt-4.1-mini-2025-04-14')
            self.assertEqual(provider.routed_model, '')
            summary = provider.usage_summary()
            self.assertEqual(summary['calls'], 1)
            self.assertEqual(summary['input_tokens'], 420)
            self.assertEqual(summary['cached_input_tokens'], 100)
            self.assertEqual(summary['output_tokens'], 80)
            self.assertGreater(summary['estimated_cost_usd'], 0.0)

            # Enforce local budget cap BEFORE sending another HTTP call
            provider.usage_store.record('gpt-4.1', 'gpt-4.1', input_tokens=500_000, output_tokens=0)
            calls_before = len(requests_log)
            provider.send('Bütçe sonrası test', model='gpt-4.1-mini')
            self.assertEqual(len(requests_log), calls_before)
            self.assertEqual(provider.failure_category, 'model_quota')
            self.assertTrue(any('bütçe' in e.casefold() for e in errors))
            provider.close()

    def test_runtime_streams_function_calls_through_the_real_registry_and_accounts_each_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            runtime = directory / 'profile'
            workspace = directory / 'workspace'
            workspace.mkdir()
            (workspace / 'ornek.txt').write_text('Denetim kodu: K-381', encoding='utf-8')
            prefs = Preferences(runtime)
            prefs.set(chatProvider='openai_api', openaiApiModel='gpt-4.1-mini')
            ctrl = Controller(runtime, auto_connect=False, memory_directory=runtime / 'personal')
            ctrl._agent.set_workspace_root(workspace)
            provider = ctrl.openai_provider
            provider.store = _FakeSecretStore({'openai-api': 'synthetic-test-value'})
            requests = []

            def reply(body, _headers):
                payload = json.loads(body)
                if any(msg['role'] == 'tool' for msg in payload['messages']):
                    return _sse(
                        {'choices': [{'delta': {'content': 'Dosyadaki kod K-381.'}, 'finish_reason': 'stop'}]},
                        {'choices': [], 'usage': {'prompt_tokens': 510, 'completion_tokens': 14,
                                                   'prompt_tokens_details': {'cached_tokens': 400}}},
                    )
                return _sse(*_tool_events())

            routes = {
                ('GET', '/v1/models'): lambda *_: _FakeHTTPResponse(200, b'{"data":[{"id":"gpt-4.1-mini"}]}'),
                ('POST', '/v1/chat/completions'): reply,
            }
            provider.connection_factory = lambda *a, **kw: _FakeHTTPSConnection(routes, requests)
            try:
                ctrl.connectOpenAiApi()
                self.assertTrue(_pump(lambda: ctrl.authenticated and bool(ctrl.models)))
                self.assertTrue(ctrl.sendMessage('Çalışma alanındaki ornek.txt dosyasını oku ve kodu söyle. İnternete çıkma.'))
                self.assertTrue(_pump(lambda: not ctrl.busy and not provider.busy, 6000))
                self.assertEqual(ctrl.messages[-1]['text'], 'Dosyadaki kod K-381.')
                self.assertTrue(any(row.capability == 'files.read_text' and row.ok for row in ctrl._runtime.turn_records))
                payloads = [json.loads(x['body']) for x in requests if x['method'] == 'POST']
                self.assertEqual(len(payloads), 2)
                catalog = {x['function']['name'] for x in payloads[0]['tools']}
                self.assertIn('yaver_call_deferred_tool', catalog)
                self.assertIn('files_read_text', catalog)
                self.assertNotIn('web_search', catalog)
                self.assertFalse(ctrl._openai_runtime.mcp.running)
                result = payloads[1]['messages'][-1]
                self.assertEqual(result['tool_call_id'], 'call_fixture')
                self.assertIn('K-381', result['content'])
                self.assertIn('untrusted_content', result['content'])
                summary = provider.usage_summary()
                self.assertEqual((summary['calls'], summary['input_tokens'], summary['cached_input_tokens']), (2, 930, 528))
            finally:
                ctrl.close()

    def test_incomplete_or_over_budget_tool_round_does_not_execute_a_tool(self):
        for scenario, response, expected_category in (
            ('truncated', lambda: _sse(*_tool_events(), done=False), 'unknown'),
            ('budget', lambda: _sse(*_tool_events(usage=1_000_000)), 'model_quota'),
        ):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as tmp:
                runtime = Path(tmp)
                prefs = Preferences(runtime)
                prefs.set(openaiApiBudgetUsd=0.05)
                requests = []
                route = {('POST', '/v1/chat/completions'): lambda *_: response()}
                provider = OpenAIProvider(runtime, prefs, _FakeSecretStore({'openai-api': 'synthetic-test-value'}),
                                         lambda *a, **kw: _FakeHTTPSConnection(route, requests))
                provider.ready = provider.authenticated = True
                completed = []
                provider.completed.connect(completed.append)
                handler = MagicMock()
                provider.send('Örnek', 'gpt-4.1-mini', tools=[{'type': 'function'}], tool_handler=handler)
                self.assertTrue(_pump(lambda: bool(completed)))
                self.assertEqual(completed, ['failed'])
                self.assertEqual(provider.failure_category, expected_category)
                self.assertEqual(len(requests), 1)
                self.assertEqual(provider.usage_summary()['calls'], 1)
                handler.assert_not_called()
                provider.close()

    def test_api_core_rejects_stale_turn_and_browser_when_desktop_method_is_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = Controller(Path(tmp), auto_connect=False, memory_directory=Path(tmp) / 'personal')
            try:
                core = ctrl._openai_runtime.mcp
                first = core.configure_turn(mode=Mode.ROOT, conversation_id='first', turn_id='t1')
                second = core.configure_turn(mode=Mode.ROOT, conversation_id='second', turn_id='t2',
                                             allow_browser_tools=False)
                allowed = {tool['function']['name'] for tool in core.function_tools()}
                self.assertIn('web_search', allowed)
                self.assertNotIn('browser_navigate', allowed)
                self.assertNotIn('desktop_open_url', allowed)
                self.assertTrue(core.call_tool('files_read_text', {'path': 'x'}, turn_token=first)['isError'])
                self.assertTrue(core.call_tool('yaver_call_deferred_tool', {
                    'capability': 'browser.navigate', 'arguments_json': '{}',
                }, turn_token=second)['isError'])
            finally:
                ctrl.close()

    def test_in_process_api_tool_keeps_qt_approval_before_workspace_mutation(self):
        with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=1) as worker:
            directory = Path(tmp)
            workspace = directory / 'workspace'
            workspace.mkdir()
            path = workspace / 'ornek.txt'
            path.write_text('original', encoding='utf-8')
            profile = directory / 'profile'
            ctrl = Controller(profile, auto_connect=False, memory_directory=profile / 'personal')
            try:
                ctrl.setChatProvider('openai_api')
                ctrl.setMode('Root')
                ctrl._agent.set_workspace_root(workspace)
                core = ctrl._openai_runtime.mcp
                token = core.configure_turn(mode=Mode.ROOT, conversation_id=ctrl._conversation_id, turn_id='approval',
                                            user_query='ornek.txt dosyasını değiştirme, önce incele')
                pending = worker.submit(core.call_tool, 'files_write_text',
                                        {'path': 'ornek.txt', 'content': 'changed', 'overwrite': True},
                                        turn_token=token)
                self.assertTrue(_pump(lambda: bool(ctrl.agent.plan.get('awaitingApproval'))))
                self.assertEqual(path.read_text(encoding='utf-8'), 'original')
                ctrl.agent.rejectPlan()
                self.assertTrue(_pump(pending.done))
                self.assertTrue(pending.result()['isError'])
                self.assertEqual(path.read_text(encoding='utf-8'), 'original')
                self.assertFalse(core.pending_approvals)
            finally:
                ctrl.close()

    def test_3_controller_manual_switch_preserves_codex_and_blocks_auto_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            ctrl = Controller(runtime, auto_connect=False, memory_directory=runtime / 'personal')
            try:
                self.assertEqual(ctrl.chatProvider, 'codex')
                self.assertIs(ctrl.provider, ctrl.codex_provider)

                # Codex quota error must NEVER auto-switch to OpenAI API
                ctrl.codex_provider.failure_category = 'model_quota'
                ctrl.codex_provider.error.emit('Yapay zekâ modelinin kullanım sınırına ulaşıldı.')
                self.assertEqual(ctrl.chatProvider, 'codex')
                self.assertIs(ctrl.provider, ctrl.codex_provider)

                # Connecting OpenAI API while Codex is active is refused without silent switch
                ctrl.connectOpenAiApi()
                self.assertEqual(ctrl.chatProvider, 'codex')

                # Manual switch to OpenAI API
                ctrl.setChatProvider('openai_api')
                self.assertEqual(ctrl.chatProvider, 'openai_api')
                self.assertIs(ctrl.provider, ctrl.openai_provider)
                self.assertEqual(ctrl.preferences.values['chatProvider'], 'openai_api')

                # Signals from inactive codex_provider must be ignored
                ctrl.codex_provider.authenticatedChanged.emit(True)
                self.assertFalse(ctrl.authenticated)

                # Snapshot response model on OpenAI API must not trigger false modelWarning
                ctrl.openai_provider.requested_model = 'gpt-4.1-mini'
                ctrl.openai_provider.configured_model = 'gpt-4.1-mini-2025-04-14'
                self.assertEqual(ctrl.modelWarning, '')

                # Manual switch back to Codex restores ChatGPT subscription provider cleanly
                ctrl.setChatProvider('codex')
                self.assertEqual(ctrl.chatProvider, 'codex')
                self.assertIs(ctrl.provider, ctrl.codex_provider)
            finally:
                ctrl.close()

    def test_4_auto_reconnect_on_restart_and_respects_manual_disconnect(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            prefs = Preferences(runtime)
            prefs.set(
                chatProvider='openai_api',
                openaiApiConfigured=True,
                openaiApiAutoConnect=True,
                openaiApiModel='gpt-5.6-terra',
                openaiApiBudgetUsd=4.84,
            )
            # Record one call before restart to verify usage counter does not reset
            OpenAIUsageStore(runtime / 'openai-api-usage.sqlite3').record('gpt-5.6-terra', 'gpt-5.6-terra', 500, 100, 0)

            from unittest.mock import patch
            with patch.object(OpenAIProvider, 'connect_service') as mock_connect:
                ctrl1 = Controller(runtime, auto_connect=True, memory_directory=runtime / 'personal')
                try:
                    self.assertTrue(_pump(lambda: mock_connect.called, timeout_ms=1000))
                    self.assertEqual(ctrl1.chatProvider, 'openai_api')
                    self.assertEqual(ctrl1.selectedModel, 'gpt-5.6-terra')
                    self.assertEqual(ctrl1.openai_provider.usage_summary()['calls'], 1)
                    # User manually disconnects -> disables auto-connect on next restart
                    ctrl1.disconnectOpenAiApi()
                    self.assertFalse(ctrl1.openaiApiAutoConnect)
                    self.assertEqual(ctrl1.openai_provider.usage_summary()['calls'], 1)
                finally:
                    ctrl1.close()

            # Restart after manual disconnect: MUST NOT auto-connect!
            with patch.object(OpenAIProvider, 'connect_service') as mock_connect2:
                ctrl2 = Controller(runtime, auto_connect=True, memory_directory=runtime / 'personal')
                try:
                    _pump(lambda: False, timeout_ms=200)
                    mock_connect2.assert_not_called()
                    self.assertEqual(ctrl2.chatProvider, 'openai_api')
                    self.assertEqual(ctrl2.openai_provider.usage_summary()['calls'], 1)
                finally:
                    ctrl2.close()


if __name__ == '__main__':
    unittest.main()
