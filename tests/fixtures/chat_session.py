import faulthandler
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', PYTHONPATH=str(ROOT/'src'))
faulthandler.enable()
faulthandler.dump_traceback_later(10)
from PySide6.QtCore import QTimer, QUrl, QMetaObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from yaver_linux.app import finish_item_creation
from yaver_linux.controller import Controller
from yaver_linux.preferences import Preferences

QQuickStyle.setStyle('Basic')
app = QGuiApplication([])
scenario = sys.argv[1] if len(sys.argv) > 1 else 'chat'
with tempfile.TemporaryDirectory(prefix='jarvis-repro-') as runtime:
    os.environ['QML_DISK_CACHE_PATH'] = runtime
    Preferences(Path(runtime)).set(spokenReplies=False)
    backend = Controller(Path(runtime))
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty('backend', backend)
    engine.load(QUrl.fromLocalFile(str(ROOT/'src/yaver_linux/ui/Main.qml')))
    window = engine.rootObjects()[0]
    fixture = Path(__file__).with_name('chat_server.py')
    sources = [{'title':'Fixture haber','url':'https://news.example.org/haber','published':'2026-11-02','retrieved':'2026-11-02'}]

    def fake_network(request, **kwargs):
        if scenario == 'error':
            QTimer.singleShot(5, lambda: backend.network.worker.failed.emit('DNS denetim hatası'))
        else:
            QTimer.singleShot(5, lambda: backend.network.worker.result.emit(dict({'query':'fixture','sources':sources,
                'evidence':[{'url':sources[0]['url'],'title':'Fixture haber','text':'**Türkçe denetim yanıtı**\n\n- Birinci açıklama.\n- İkinci açıklama.\n\n```sh\nprintf test-only\n```\n\n'+'Uzun paragraf için seçilebilir metin ve satır kaydırma denemesi. '*15,'untrusted':True,'published':'2026-11-02','retrieved':'2026-11-02','snippet_only':False}]},**backend.network._request_context)))
        return True

    count = 0
    waiting = False
    inspecting = False

    def items(item):
        yield item
        for child in item.childItems():
            yield from items(child)

    def finish():
        timer.stop()
        assert len(backend.messages) == 10
        if scenario != 'error':
            visible = [item for item in items(window.contentItem()) if item.isVisible()]
            # Research citations are retained with the answer but stay collapsed
            # until the user asks for them.
            assert not any(item.objectName() == 'sourceLink' for item in visible)
            assert not any(item.property('text') == 'Özetle' for item in visible)
            text_items = [item for item in visible if item.objectName() == 'messageText']
            assert text_items
            assert all('**' not in item.property('text') for item in text_items)
            assert all('href=' not in item.property('text') for item in text_items)
            history = window.findChild(QQuickItem, 'messageHistory')
            assert history.property('contentHeight') > history.height()
            # An explicit source request expands the existing answer locally.
            assert backend.sendMessage('Kaynakları göster')
            assert len(backend.messages) == 10
            QTimer.singleShot(80, verify_sources)
        else:
            print('PASS five consecutive messages', flush=True)
            app.exit(0)

    def verify_sources():
        visible = [item for item in items(window.contentItem()) if item.isVisible()]
        if scenario=='source':
            assert any(item.objectName() == 'sourceLink' for item in visible)
            assert any(item.objectName() == 'sourceDetails' and 'https://' in item.property('text') for item in visible)
        else:
            # Model-written links in a plain chat are not recorded research evidence.
            assert not any(item.objectName() == 'sourceLink' for item in visible)
        assert backend.sendMessage('Kaynakları gizle')
        history = window.findChild(QQuickItem, 'messageHistory')
        history.setProperty('followTail', False)
        QMetaObject.invokeMethod(history, 'positionViewAtBeginning')
        QTimer.singleShot(80, verify_scroll)

    def verify_scroll():
        history = window.findChild(QQuickItem, 'messageHistory')
        assert not history.property('atYEnd')
        visible = [item for item in items(window.contentItem()) if item.isVisible()]
        assert not any(item.objectName() == 'sourceLink' for item in visible)
        copies = [item for item in visible if item.objectName() == 'copyCode']
        assert copies
        QMetaObject.invokeMethod(copies[0], 'clicked')
        assert QGuiApplication.clipboard().text() == 'printf test-only'
        screenshot = os.environ.get('YAVER_CHAT_CAPTURE')
        if screenshot:
            window.grabWindow().save(screenshot)
        print('PASS five consecutive messages; sources, Markdown, scrolling, code copy', flush=True)
        app.exit(0)

    def tick():
        global count, waiting, inspecting
        if inspecting: return
        if not backend.memory.ready or backend.memory.busy or not backend.authenticated:
            return
        if backend.busy:
            return
        if waiting:
            print('ANSWER', count, len(backend.messages[-1]['text']), flush=True)
            waiting = False
        if count == 5:
            inspecting = True
            finish()
            return
        count += 1
        query = f'{count}. soruyu kısa Türkçe yanıtla.' if scenario == 'chat' else f'/ara fixture {count}'
        print('SENDING', count, flush=True)
        assert backend.sendMessage(query)
        waiting = True

    with patch('yaver_linux.providers.codex.find_binary', return_value=Path(sys.executable)), \
         patch('yaver_linux.providers.codex.sandbox_command', side_effect=lambda binary,args: [sys.executable,str(fixture),*args]), \
         patch.object(backend.network.worker, 'submit', side_effect=fake_network):
        backend.connectCodex()
        timer = QTimer()
        timer.setInterval(80)
        timer.timeout.connect(tick)
        timer.start()
        QTimer.singleShot(15000, lambda: app.exit(2))
        code = app.exec()
        timer.stop()
        finish_item_creation(engine)
        window.close()
        app.processEvents()
        delete(window)
        app.processEvents()
        delete(engine)
        backend.close()
    faulthandler.cancel_dump_traceback_later()
    raise SystemExit(code)
