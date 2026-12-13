"""Real QML consent controls with simulated application discovery and launch."""
import json, os, sys, tempfile, traceback
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')
from PySide6.QtCore import QMetaObject, QTimer, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from yaver_linux.controller import Controller

QQuickStyle.setStyle('Basic')
app = QGuiApplication([])
with tempfile.TemporaryDirectory() as tmp:
    with patch('yaver_linux.audio.conversation.discover_models', return_value={}):
        backend = Controller(Path(tmp), auto_connect=False)
    backend.preferences.values['spokenReplies'] = False
    backend.actions.presence = lambda: True
    backend.actions.registry.verify = Mock()
    backend.actions.launcher = Mock(return_value='Dolphin: Başlatma isteği gönderildi.')
    target = json.dumps({'id': 'org.kde.dolphin.desktop', 'name': 'Dolphin', 'program': '/fixture/dolphin'})
    backend.actions.worker.submit = lambda *a, **k: True
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty('backend', backend)
    engine.load(QUrl.fromLocalFile(str(ROOT / 'src/yaver_linux/ui/Main.qml')))

    def check():
        try:
            window = engine.rootObjects()[0]
            def item(name):
                found = window.findChild(QQuickItem, name)
                assert found is not None, name
                return found
            assert window.findChild(QQuickItem, 'appOpenConsentCard') is None
            backend.setMode('Root')
            backend.setAutoOpenApps(True)
            assert backend.sendMessage("Dolphin'i aç")
            backend.actions.worker.result.emit({'id': backend.actions.request_id, 'target': target})
            backend.actions.launcher.assert_called_once()
            assert backend.actions.state == 'Tamamlandı'
            assert 'Başlatma isteği' in backend.messages[-1]['text']
            backend.setAutoOpenApps(False)
            backend.actions.registry.resolve = Mock(return_value=target)
            assert backend.sendMessage('YouTube aç')
            assert backend.actions.launcher.call_count == 1
            backend.setAutoOpenApps(True)
            assert backend.actions.launcher.call_count == 2
            backend.setMode('Sadece Öneri')
            assert backend.sendMessage("Dolphin'i aç")
            backend.actions.worker.result.emit({'id': backend.actions.request_id, 'target': target})
            assert backend.actions.launcher.call_count == 2
            print('QML doğrudan açma / tek seferlik izin / ret / Öneri modu doğrulandı.')
            app.exit(0)
        except Exception:
            traceback.print_exc()
            app.exit(1)

    QTimer.singleShot(350, check)
    QTimer.singleShot(6000, lambda: app.exit(2))
    code = app.exec()
    delete(engine)
    backend.close()
    raise SystemExit(code)
