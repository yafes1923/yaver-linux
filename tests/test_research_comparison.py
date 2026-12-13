"""Safety checks for the independent experiment; never calls an account/API."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('compare_research', ROOT / 'tools/compare_research.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class ResearchComparisonTests(unittest.TestCase):
    def test_input_accepts_provider_prefix_changes_but_no_whitespace(self):
        self.assertTrue(tool.valid_key_input('AQ.' + 'x' * 40))
        self.assertTrue(tool.valid_key_input('AIza' + 'x' * 32))
        self.assertFalse(tool.valid_key_input('abc'))
        self.assertFalse(tool.valid_key_input('AQ.' + 'x' * 20 + '\n'))

    def test_model_discovery_follows_pagination_without_generation(self):
        with patch.object(tool, 'api', side_effect=[
            (200, {'models': [{'name': 'models/first'}], 'nextPageToken': 'next/page'}),
            (200, {'models': [{'name': 'models/second'}]})]) as api:
            result = tool.list_models('fake-secret-for-test')
        self.assertEqual(len(result['data']['models']), 2)
        self.assertTrue(result['complete'])
        self.assertIn('pageToken=next%2Fpage', api.call_args.args[0])
        self.assertTrue(all('models?' in call.args[0] for call in api.call_args_list))

    def test_public_logs_redact_google_key_and_account(self):
        secret = 'AIza' + 'Z' * 32
        result = tool.clean({'error': secret, 'account': 'example@example.com'})
        self.assertNotIn(secret, result)
        self.assertNotIn('example@example.com', result)

    def test_secret_is_stored_over_stdin_not_arguments(self):
        class Result:
            returncode = 0
            stdout = ''
        with patch.object(tool.subprocess, 'run', return_value=Result()) as run:
            tool.keyring('store', 'fake-secret-for-test')
        args, kwargs = run.call_args
        self.assertNotIn('fake-secret-for-test', str(args))
        self.assertEqual(kwargs['input'], 'fake-secret-for-test')
        self.assertTrue(kwargs['capture_output'])

    def test_keyring_error_never_echoes_provider_output(self):
        class Result:
            returncode = 1
            stdout = 'private-value'
        with patch.object(tool.subprocess, 'run', return_value=Result()):
            with self.assertRaisesRegex(RuntimeError, 'Güvenli') as error:
                tool.keyring('lookup')
        self.assertNotIn('private-value', str(error.exception))

    def test_persisted_results_are_private_and_redacted(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'result.json'
            tool.save(target, {'value': 'AIza' + 'Z' * 32})
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            self.assertIn('[gizlendi]', json.loads(target.read_text())['value'])

    def test_api_refuses_without_local_free_tier_consent(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(tool, 'ROOT', Path(directory)), patch.object(tool, 'api') as api:
                with patch('sys.argv', ['compare_research.py', '--method', 'api', '--output', directory]):
                    with self.assertRaises(SystemExit):
                        tool.main()
            api.assert_not_called()

    def test_recorded_inflight_question_is_not_replayed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'tests/fixtures').mkdir(parents=True)
            (root / 'tests/fixtures/brave15_questions.json').write_text('[{"text":"public question"}]')
            (root / 'agy-01.json').write_text('{"status":"in_flight_no_automatic_replay"}')
            with patch.object(tool, 'ROOT', root), patch.object(tool, 'agy') as agy:
                with patch('sys.argv', ['compare_research.py', '--method', 'agy', '--output', directory]):
                    tool.main()
            agy.assert_not_called()

    def test_api_uses_header_and_refuses_redirects(self):
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, limit): return b'{"models":[]}'
        with patch.object(tool.urllib.request, 'build_opener') as build:
            build.return_value.open.return_value = Response()
            status, data = tool.api('models', 'fake-secret-for-test')
        request = build.return_value.open.call_args.args[0]
        self.assertEqual(status, 200)
        self.assertNotIn('fake-secret-for-test', request.full_url)
        self.assertEqual(request.get_header('X-goog-api-key'), 'fake-secret-for-test')
        self.assertIsNone(build.call_args.args[0].redirect_request(None, None, 302, None, None, None))
