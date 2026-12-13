"""Regressions for shared source, package, playback and isolated execution boundaries."""
import hashlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from yaver_linux.agent.app_install import AppInstallService
from yaver_linux.agent.codex_runtime import model_tool_payload
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.agent.task_context import TaskContextStore
from yaver_linux.audio.devices import AudioDevices
from yaver_linux.diagnostics import sample_process_memory


class DeliveryContinuationTests(unittest.TestCase):
    def test_full_links_precede_bounded_page_excerpts_and_keep_dates(self):
        pages = [dict(url=f'https://example.org/article/{i}', published='2026-11-29T04:11:00+03:00',
                      title=f'Article {i}', text_snippet='Lorem ' * 700, ok=True) for i in range(5)]
        payload = model_tool_payload('web.read_pages', {'pages': pages})
        self.assertEqual([r['url'] for r in payload['pages']], [r['url'] for r in pages])
        self.assertTrue(all(r['published'] for r in payload['pages']))
        with tempfile.TemporaryDirectory() as tmp:
            store = TaskContextStore(Path(tmp) / 'context.db')
            store.record_citation('conv', url=pages[0]['url'], published=pages[0]['published'], provenance='page_read')
            store.record_citation('conv', url=pages[0]['url'], provenance='search_lead')
            row = store.load('conv')['citations'][0]
            self.assertEqual(row['published'], pages[0]['published'])
            self.assertEqual(row['provenance'], 'page_read')

    def test_install_completion_waits_for_terminal_receipt_and_package_version(self):
        operations = []

        class Signal:
            def connect(self, slot):
                self.slot = slot

            def disconnect(self, slot):
                self.slot = None

        service = SimpleNamespace(active=False, operationChanged=Signal(), _operation_id='operation-1')
        def prepare(*args):
            service.operationChanged.slot('operation-1', '', 'Onay bekliyor', '')
            service.operationChanged.slot('older-operation', '', 'Tamamlandı', '')
            service.operationChanged.slot('operation-1', '', 'Tamamlandı', '')
            operations.append(args)
            return True
        service.prepare = prepare
        installer = AppInstallService(package_service=service, gui_invoke=lambda f: f(),
                                     controlled_verifier=lambda *a, **kw: {'installed_version': '2.0'})
        result = installer._wait_for_install('fixture-package', None)
        self.assertTrue(result['verified'])
        self.assertEqual(result['operation_id'], 'operation-1')
        self.assertEqual(len(operations), 1)
        self.assertIsNone(service.operationChanged.slot)

    def test_audio_default_uses_system_sink_and_manual_selection_wins(self):
        a = SimpleNamespace(id=lambda: b'headphones')
        b = SimpleNamespace(id=lambda: b'monitor')
        audio = SimpleNamespace(media=SimpleNamespace(audioOutputs=lambda: [a, b], defaultAudioOutput=lambda: a))
        self.assertIs(AudioDevices._route_output(audio, '', 'monitor'), b)
        self.assertIs(AudioDevices._route_output(audio, b'headphones'.hex(), 'monitor'), a)
        self.assertIsNone(AudioDevices._route_output(audio, b'disconnected'.hex(), 'monitor'))

    def test_memory_totals_exclude_unattributed_children(self):
        memory = dict(rss_mib=23, pss_mib=12, uss_mib=6, private_dirty_mib=4)
        with (patch('yaver_linux.diagnostics._descendant_pids', return_value=[2, 3]),
              patch('yaver_linux.diagnostics._worker_role_from_cmdline', side_effect=['audio_device', 'child_other']),
              patch('yaver_linux.diagnostics._read_smaps_rollup_mib', return_value=memory),
              patch('yaver_linux.diagnostics._read_cgroup_memory_mib', return_value={})):
            result = sample_process_memory(1)
        self.assertEqual(result['tree']['pss_mib'], 24)
        self.assertEqual(result['tree']['unattributed_descendants'], 1)

    def test_real_sandbox_dependency_rejection_and_scratch_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = b"from pathlib import Path\np=Path('counter'); n=int(p.read_text()) if p.exists() else 0\np.write_text(str(n+1)); print(n+1)\n"
            (root / 'fixture.py').write_bytes(data)
            sha = hashlib.sha256(data).hexdigest()
            service = SystemOpsService()
            files = FileOperationService(base_root=root)
            bad = service.verify_python_script('fixture.py', sha, file_service=files,
                                               imports=['jarvis_nonexisting_fixture_module'])
            self.assertFalse(bad['ok'])
            self.assertEqual(bad['stage'], 'dependencies')
            good = service.verify_python_script('fixture.py', sha, file_service=files,
                                                imports=['pathlib'], test_runs=2)
            self.assertTrue(good['ok'], good)
            self.assertEqual(good['output'].split(), ['1', '2'])
            self.assertFalse((root / 'counter').exists())

    def test_openai_400_retains_safe_protocol_fields_only(self):
        import json
        from yaver_linux.providers.openai_api import OpenAIProvider
        error = dict(type='invalid_request_error', code='invalid_function_parameters',
                     param='tools[2].function.parameters.PrivateField',
                     message='private message and key')
        kind, summary = OpenAIProvider._classify_http_error(400, json.dumps({'error': error}).encode())
        self.assertEqual(kind, 'invalid_request')
        self.assertIn('invalid_function_parameters, tools', summary)
        self.assertNotIn('PrivateField', summary)
        self.assertNotIn('private message', summary)
        self.assertEqual(OpenAIProvider._classify_http_error(401, b'{}')[0], 'model_auth')
        self.assertEqual(OpenAIProvider._classify_http_error(429, b'{}')[0], 'model_rate_limit')
        self.assertEqual(OpenAIProvider._classify_http_error(503, b'{}')[0], 'network')

    def test_wake_transcript_is_consumed_before_message_signal(self):
        from PySide6.QtCore import QCoreApplication
        from yaver_linux.audio.conversation import VoiceConversation
        from yaver_linux.preferences import Preferences
        app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            prefs = Preferences(Path(tmp))
            prefs.set(voiceEnabled=True, wakeWordEnabled=True, wakeWordChime=False)
            voice = VoiceConversation(prefs)
            voice._active = True
            voice._state = 'transcribing'
            activated, sent = [], []
            voice.wakeWordActivated.connect(lambda engine, score: activated.append(engine))
            voice.message.connect(sent.append)
            voice._transcribed({'text': 'Yaver uyan'})
            self.assertEqual(sent, [])
            self.assertEqual(activated, ['local_transcript'])
            self.assertTrue(voice.continuous)
            voice._state = 'transcribing'
            voice._transcribed({'text': 'Yaver uyan, otuz yedi çarpı on dokuz'})
            self.assertEqual(sent, ['otuz yedi çarpı on dokuz'])
            voice.close()
        self.assertIsNotNone(app)

    def test_registry_local_plan_reuses_schema_and_enforces_read_boundary(self):
        from PySide6.QtCore import QCoreApplication
        from yaver_linux.agent.service import AgentService
        from yaver_linux.security import PolicyError
        app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            service = AgentService(Path(tmp), workspace_root=Path(tmp))
            plan = service.local_read_plan('system.package_check', {'package': 'tk'}, 'local-example')
            self.assertEqual(plan.steps[0].params, {'package': 'tk'})
            with self.assertRaises(ValueError):
                service.local_read_plan('system.package_check', {'shell': 'tk'}, 'local-example')
            for capability in ('files.write_text', 'web.read_page', 'clipboard.read'):
                with self.subTest(capability=capability), self.assertRaises(PolicyError):
                    service.local_read_plan(capability, {}, 'local-example')
        self.assertIsNotNone(app)

    def test_rss_qualified_category_does_not_capture_artifact_requests(self):
        from yaver_linux.network.news_agenda import direct_plan
        from yaver_linux.network.ready_agenda import local_feed_scope
        self.assertEqual(local_feed_scope(direct_plan('Bu hafta Linux dünyasındaki gelişmeler neler?')), 'linux')
        self.assertIsNone(local_feed_scope(direct_plan('Linux haberlerini araştır ve bir PDF oluştur.')))

    def test_rejected_provider_request_is_persisted_without_a_tool_call(self):
        import time
        from PySide6.QtCore import QCoreApplication
        from yaver_linux.controller import Controller
        from yaver_linux.preferences import Preferences
        app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp)
            Preferences(profile).set(chatProvider='openai_api', spokenReplies=False)
            ctrl = Controller(profile, auto_connect=False, memory_directory=profile/'personal')
            provider = ctrl.openai_provider
            provider.authenticated = provider.ready = ctrl._authenticated = True
            ctrl._model = 'gpt-4.1-mini'
            ctrl._models = [dict(id=ctrl._model, inputModalities=['text'])]
            with patch.object(provider, 'send', side_effect=lambda *a, **k: provider._fail(
                    'OpenAI API isteği reddetti (HTTP 400) [unsupported_parameter, tools].', 'invalid_request')):
                try:
                    self.assertTrue(ctrl.sendMessage('Bir müze için kısa bir tanıtım metni yaz.'))
                    deadline = time.monotonic() + 4
                    while ctrl.busy and time.monotonic() < deadline:
                        app.processEvents()
                        time.sleep(.01)
                    self.assertFalse(ctrl.busy)
                    entry = ctrl._actions.store.recent()[0]
                    self.assertEqual(entry['state'], 'Başarısız')
                    self.assertEqual(entry['action_count'], 0)
                    self.assertIn('HTTP 400', entry['error'])
                    self.assertTrue(provider.authenticated)
                    self.assertEqual(ctrl.messages[-1]['status'], 'Tamamlanamadı')
                finally:
                    ctrl.close()

    def test_virtual_display_uses_private_socket_and_persists_only_scratch_state(self):
        for name in ('bwrap', 'kwin_wayland', 'Xwayland', 'dbus-run-session', 'xkbcomp'):
            if not Path('/usr/bin', name).is_file():
                self.skipTest(f'Private virtual display requires {name}')
        from importlib.util import find_spec
        if find_spec('tkinter') is None:
            self.skipTest('Tk test fixture dependency is absent')
        data = b"""import os, tkinter as tk
from pathlib import Path
assert 'WAYLAND_DISPLAY' not in os.environ and 'DBUS_SESSION_BUS_ADDRESS' not in os.environ
assert not Path('/gui').exists() and not Path('/receipt').exists()
app=tk.Tk(); field=tk.Entry(app); field.pack(); field.insert(0, '5')
p=Path('scratch-data')
previous=int(p.read_text()) if p.exists() else 0
button=tk.Button(app, command=lambda: p.write_text(str(previous+int(field.get()))))
button.pack(); app.update(); assert button.winfo_ismapped()
button.invoke(); print('WIDGET_OK', p.read_text()); app.destroy()
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'widget.py').write_bytes(data)
            output = SystemOpsService().verify_python_script(
                'widget.py', hashlib.sha256(data).hexdigest(), file_service=FileOperationService(base_root=root),
                imports=['tkinter'], test_runs=2, virtual_display=True,
            )
            self.assertTrue(output['ok'], output)
            self.assertIn('WIDGET_OK 5', output['output'])
            self.assertIn('WIDGET_OK 10', output['output'])
            self.assertFalse((root / 'scratch-data').exists())

    def test_legacy_audio_device_is_not_an_explicit_override(self):
        import json
        from PySide6.QtCore import QCoreApplication
        from yaver_linux.audio.conversation import VoiceConversation
        from yaver_linux.preferences import Preferences
        app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            device = b'usb_audio'.hex()
            (root / 'preferences.json').write_text(json.dumps({'outputDevice': device}))
            voice = VoiceConversation(Preferences(root))
            self.assertEqual(voice.outputDevice, '')
            voice.close()
            prefs = Preferences(root)
            prefs.set(outputDevice=device)
            voice = VoiceConversation(Preferences(root))
            self.assertEqual(voice.outputDevice, device)
            voice.close()
        self.assertIsNotNone(app)

    def test_generated_launcher_only_resolves_workspace_python(self):
        from yaver_linux.agent.generated_app import GeneratedApplicationService
        from yaver_linux.security import PolicyError
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'ui.py').write_text('print(1)')
            service = GeneratedApplicationService(root/'data', FileOperationService(base_root=root))
            entry = root/'Form.desktop'
            for command in ('sh ui.py', 'python3 ui.py --option', 'python3 ../ui.py', 'env python3 ui.py'):
                entry.write_text(f'[Desktop Entry]\nType=Application\nExec={command}\n')
                with self.subTest(command=command), self.assertRaises(PolicyError):
                    service.resolve('Form.desktop', root)
            entry.write_text('[Desktop Entry]\nType=Application\nExec=python3 ./ui.py\n')
            self.assertEqual(service.resolve('Form.desktop', root)[0], root/'ui.py')

    def test_only_unchanged_files_created_in_same_conversation_can_be_revised(self):
        from yaver_linux.security import PolicyError
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = FileOperationService(base_root=root)
            created = files.create_text_file('form.py', 'safe', conversation_id='current')
            digest = created['content_sha256']
            with self.assertRaises(PolicyError):
                files.revise_created_text('form.py', 'different', digest, conversation_id='other')
            revised = files.revise_created_text('form.py', 'fixed', digest, conversation_id='current')
            self.assertTrue(revised['verified'])
            (root/'form.py').write_text('owner edits')
            with self.assertRaises(PolicyError):
                files.revise_created_text('form.py', 'overwrite', revised['content_sha256'], conversation_id='current')
            self.assertEqual((root/'form.py').read_text(), 'owner edits')

    def test_application_test_imports_only_bound_auxiliary_bytes(self):
        from yaver_linux.security import PolicyError
        source = b"TOTAL = 19\n"
        driver = b"import measure\nassert measure.TOTAL == 19\nprint(measure.TOTAL)\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'measure.py').write_bytes(source)
            (root/'driver.py').write_bytes(driver)
            service = SystemOpsService()
            files = FileOperationService(base_root=root)
            test_hash = hashlib.sha256(driver).hexdigest()
            with self.assertRaises(PolicyError):
                service.verify_python_script('driver.py', test_hash, file_service=files,
                    support_files=[{'path': 'measure.py', 'expected_sha256': '0'*64}])
            result = service.verify_python_script('driver.py', test_hash, file_service=files,
                support_files=[{'path': 'measure.py', 'expected_sha256': hashlib.sha256(source).hexdigest()}])
            self.assertTrue(result['verified'], result)
            self.assertIn('19', result['output'])

    def test_public_download_requires_complete_payload_and_exclusive_destination(self):
        from yaver_linux.security import PolicyError
        from threading import Event

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = FileOperationService(root)
            url = 'https://example.org/resource'
            data = b'complete document'
            with patch('yaver_linux.network.web.request', return_value=(200, {'content-length': '45'}, data)):
                with self.assertRaises(PolicyError):
                    files.download_file(url, 'result.txt')
            self.assertFalse((root / 'result.txt').exists())
            with patch('yaver_linux.network.web.request', side_effect=[
                (302, {'location': 'https://cdn.example.org/resource'}, b''),
                (200, {'content-length': str(len(data))}, data),
            ]) as request:
                receipt = files.download_file(url, 'result.txt')
            self.assertEqual(request.call_count, 2)
            self.assertTrue(receipt['verified'])
            self.assertEqual(hashlib.sha256(data).hexdigest(), receipt['content_sha256'])
            self.assertEqual((root / 'result.txt').read_bytes(), data)
            self.assertEqual((root / 'result.txt').stat().st_mode & 0o777, 0o600)
            cancelled = Event()
            cancelled.set()
            with patch('yaver_linux.network.web.request') as request:
                for destination in ('result.txt', 'other.desktop', '../outside.txt'):
                    with self.assertRaises(PolicyError):
                        files.download_file(url, destination)
                with self.assertRaises(PolicyError):
                    files.download_file(url, 'cancelled.txt', cancel_event=cancelled)
                request.assert_not_called()

    def test_export_metadata_survives_archive_and_long_content_is_scoped(self):
        from yaver_linux.diagnostics import sanitize_export
        from yaver_linux.memory_store import MemoryStore

        secret = 'testSensitiveValue42'
        long_text = ('Bir konuşma bölümü.\n' * 1000) + 'SON SATIR'
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp))
            try:
                store.append_turn('a', [
                    {'role': 'user', 'text': 'Konuşmayı kopyala'},
                    {'role': 'assistant', 'text': long_text, 'operationDetails': [f'desktop.restart_app · token={secret}'],
                     'searchWarning': 'Kaynak süresi doldu.'},
                ])
                restored = store.open_conversation('a')[-1]
                self.assertNotIn(secret, restored['operationDetails'][0])
                self.assertEqual(restored['searchWarning'], 'Kaynak süresi doldu.')
                self.assertNotIn('SON SATIR', restored['text'])
                message_id = restored['fullTextId']
                self.assertEqual(store.conversation_full_texts('a', [message_id])[message_id], long_text)
                self.assertEqual(store.conversation_full_texts('b', [message_id]), {})
            finally:
                store.close()
        sanitized = sanitize_export('Başlık\n- https://example.org/article\n- https://example.org/p?signature=abc123')
        self.assertIn('https://example.org/article', sanitized)
        self.assertNotIn('abc123', sanitized)

    def test_crashed_worker_cleanup_only_unloads_its_aec_nodes(self):
        from yaver_linux.audio.aec import cleanup_worker_aec
        from unittest.mock import call

        listing = (
            '810\tmodule-echo-cancel\tsource_name=jarvis_aec_src_512_1 sink_name=jarvis_aec_sink_512_1\n'
            '811\tmodule-echo-cancel\tsource_name=jarvis_aec_src_5120_1 sink_name=jarvis_aec_sink_5120_1\n'
            '812\tmodule-echo-cancel\tsource_name=jarvis_aec_src_512_2 sink_name=shared\n'
            '813\tmodule-other\tsource_name=jarvis_aec_src_512_2 sink_name=jarvis_aec_sink_512_2\n'
        )
        with patch('yaver_linux.audio.aec.shutil.which', return_value='/usr/bin/pactl'), patch(
            'yaver_linux.audio.aec.subprocess.run', return_value=SimpleNamespace(stdout=listing),
        ) as run:
            cleanup_worker_aec(512)
            self.assertEqual(run.call_args_list, [
                call(['/usr/bin/pactl', 'list', 'short', 'modules'], capture_output=True, text=True, timeout=1.5, check=True),
                call(['/usr/bin/pactl', 'unload-module', '810'], capture_output=True, timeout=1.5, check=False),
            ])
