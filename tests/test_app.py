import os
from pathlib import Path
import subprocess
import signal
import sys
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[1]
RUNNER = r'''
import os
import signal
import sys
from unittest.mock import patch
from PySide6.QtCore import QTimer, QObject, QMetaObject
from PySide6.QtQuick import QQuickItem
from PySide6.QtQml import QQmlApplicationEngine
from yaver_linux.app import main

scenario = sys.argv[1]
sys.argv = ['jarvis', '--smoke-test']
original_load = QQmlApplicationEngine.load
def load(engine, url):
    if scenario == 'load_failure':
        return
    original_load(engine, url)
    if not engine.rootObjects():
        return
    window = engine.rootObjects()[0]
    # Visit every page and change modes to exercise the live bindings.
    for index in range(window.property('settingsIndex') + 1):
        window.setProperty('page', index)
    backend = engine.rootContext().contextProperty('backend')
    # Installed personal voice models must not turn a GUI fixture into playback.
    backend.voice.preferences.values['spokenReplies'] = False
    backend.setMode('Root')
    if scenario == 'ui31':
        def prepare_ui():
            from PySide6.QtGui import QGuiApplication
            from threading import Thread
            for index in range(window.property('settingsIndex') + 1):
                window.setProperty('page',index)
                assert window.property('page') == index
            assert window.property('settingsIndex') == list(window.property('pageKeys').toVariant()).index('settings')
            settings = window.findChild(QQuickItem, 'settingsPage')
            for category in range(5): settings.setProperty('currentCategory',category)
            backend.showVoiceSetup()
            assert window.property('page') == window.property('settingsIndex')
            assert settings.property('currentCategory') == 2
            window.setWidth(760); window.setHeight(700)
            window.setProperty('page',0)
            backend.images.worker.submit = lambda *args, **kwargs: QTimer.singleShot(10,lambda: backend.images.worker.failed.emit('Fixture image failure')) or True
            backend._messages = [{'role':'assistant','text':'Açıklama\n```sh\nprintf test-only\n```','time':'12:00','status':'','sources':[{'title':'Fixture source','url':'https://news.example.org/a','published':'2020-01-01','retrieved':'2020-01-02'}]}]
            backend._messages[0]['images'] = [{'image_url':'https://images.example.org/image.png','source_url':'https://news.example.org/a','title':'Fixture image','rights':'Doğrulanmadı','association':'Test arama metaverisi'}]
            backend.messagesChanged.emit()
            backend._record('hata','api_key=private-fixture /home/example/private')
            worker = Thread(target=lambda: backend._record('fixture', 'queued operation log'))
            worker.start()
            worker.join()
            backend.copyEvents()
            assert 'private-fixture' not in QGuiApplication.clipboard().text()
            QTimer.singleShot(180, verify_copy)
        def verify_copy():
            from PySide6.QtGui import QGuiApplication
            assert any(event['detail'] == 'queued operation log' for event in backend.store.recent())
            chat = window.findChild(QQuickItem, 'chatPanel')
            def find_named(item,name):
                if item.objectName()==name: return item
                for child in item.childItems():
                    found=find_named(child,name)
                    if found is not None:return found
                return None
            placeholder=find_named(chat,'imagePlaceholder')
            assert placeholder is not None and 'yüklenemedi' in placeholder.property('text'), str(placeholder)

            def find_visible_code(item):
                if item.objectName() == 'copyCode' and item.isVisible(): return item
                for child in item.childItems():
                    found = find_visible_code(child)
                    if found is not None: return found
                return None
            button = find_visible_code(chat)
            assert button is not None
            QMetaObject.invokeMethod(button, 'clicked')
            assert QGuiApplication.clipboard().text() == 'printf test-only'
            QTimer.singleShot(100,window.close)
        QTimer.singleShot(100,prepare_ui)
    elif scenario == 'memory_flow':
        def wait_ready(callback):
            if backend.memory.busy:
                QTimer.singleShot(20, lambda: wait_ready(callback))
            else: callback()
        def save_note():
            assert backend.sendMessage('Yaver, KDE Plasma kullandığımı hatırla.')
            wait_ready(show_history)
        def show_history():
            if backend.busy:
                QTimer.singleShot(20, show_history); return
            assert len(backend.memory.memories) == 1
            assert len(backend.memory.conversations) == 1
            window.setProperty('page', window.property('settingsIndex'))
            popup = window.findChild(QObject, 'savedConversations')
            assert popup is not None
            QMetaObject.invokeMethod(popup, 'open')
            QTimer.singleShot(150, window.close)
        def configure_memory():
            assert backend.memory.ready
            backend.memory.configure(True, True, False)
            wait_ready(save_note)
        QTimer.singleShot(50, lambda: wait_ready(configure_memory))
    elif scenario == 'small_window':
        window.setWidth(760); window.setHeight(700)
        window.setProperty('page', 1)
        QTimer.singleShot(300, window.close)
    elif scenario == 'diagnostics':
        from PySide6.QtGui import QGuiApplication
        from pathlib import Path
        from PySide6.QtCore import QUrl
        backend.copyDiagnostics()
        assert QGuiApplication.clipboard().text().startswith('Yaver Linux tanılama raporu')
        target = Path(os.environ['QML_DISK_CACHE_PATH']) / 'diagnostic.txt'
        assert backend.exportDiagnostics(QUrl.fromLocalFile(str(target)).toString())
        assert not backend.exportDiagnostics(QUrl.fromLocalFile(str(target)).toString())
        QTimer.singleShot(200, window.close)
    elif scenario == 'window_close':
        QTimer.singleShot(200, window.close)
    elif scenario in ('sigint', 'sigterm'):
        sig = signal.SIGINT if scenario == 'sigint' else signal.SIGTERM
        QTimer.singleShot(200, lambda: os.kill(os.getpid(), sig))
    elif scenario == 'voice_animation':
        window.setProperty('page', 0)
        assert window.findChild(QQuickItem, 'jarvisOrb') is None
        backend.setOrbPanelOpen(True)
        voice = backend.voice
        voice._active = True
        voice._set('listening', 'Sahte mikrofon')
        voice._mic_changed(True)
        voice._input_meter(.7)
        def verify_listening():
            assert abs(window.findChild(QQuickItem, 'jarvisOrb').property('energy') - .7) < .01
            voice._set('speaking', 'Sahte ses çıkışı')
            voice._output_meter(.4)
        def verify_speaking():
            assert abs(window.findChild(QQuickItem, 'jarvisOrb').property('energy') - .4) < .01
            voice._set('error', 'Sahte hata')
        QTimer.singleShot(250, verify_listening)
        QTimer.singleShot(500, verify_speaking)
        QTimer.singleShot(750, window.close)

if scenario == 'invalid_screenshot':
    sys.argv += ['--screenshot', '/outside-jarvis-fixture.png']
with patch.object(QQmlApplicationEngine, 'load', load):
    raise SystemExit(main())
'''


class AppLifecycleTests(unittest.TestCase):
    def test_shutdown_paths_have_no_qml_or_worker_warnings(self):
        history = PROJECT / ".runtime/events.sqlite3"
        before = history.stat() if history.exists() else None
        for scenario in ("smoke", "window_close", "sigint", "sigterm", "load_failure", "invalid_screenshot", "voice_animation", "small_window", "diagnostics", "memory_flow", "ui31"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory(prefix="jarvis-qt-test-") as directory:
                env = os.environ.copy()
                env.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                           PYTHONPATH=str(PROJECT / "src"), QML_DISK_CACHE_PATH=directory)
                if os.environ.get('YAVER_TRACE_GUI'): print('GUI scenario:',scenario,flush=True)
                process = subprocess.Popen([sys.executable, "-c", RUNNER, scenario], env=env,
                                           cwd=PROJECT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                           start_new_session=True)
                try:
                    stdout,stderr = process.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    stdout,stderr = process.communicate(timeout=3)
                    self.fail('GUI scenario timed out: '+scenario+'\n'+stdout+'\n'+stderr)
                finally:
                    # Qt and speech workers must not survive a failed fixture.
                    try: os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError: pass
                self.assertEqual(process.returncode, 2 if scenario in ("load_failure", "invalid_screenshot") else 0,
                                 stderr)
                expected = "Ekran görüntüsü proje klasöründe olmalı.\n" if scenario == "invalid_screenshot" else ""
                self.assertEqual(stderr, expected)
        after = history.stat() if history.exists() else None
        self.assertEqual(before, after, "Smoke tests modified real event history")


if __name__ == "__main__":
    unittest.main()
