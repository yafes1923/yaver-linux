"""Real UI history bulk-delete & app icon check, isolated SQLite only. Set YAVER_REAL_UI=1 for Wayland."""
import os
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
if os.environ.get('YAVER_REAL_UI') != '1':
    os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')

from PySide6.QtCore import QTimer, QUrl, QObject, QMetaObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickItem
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from unittest.mock import patch
from yaver_linux.app import load_app_icon
from yaver_linux.controller import Controller
from yaver_linux.memory_store import MemoryStore

QQuickStyle.setStyle('Basic')
app = QGuiApplication([])
app_icon = load_app_icon(ROOT)
assert not app_icon.isNull(), 'app_icon must load from assets/yaver-linux.svg'
app.setWindowIcon(app_icon)
temporary = tempfile.TemporaryDirectory(prefix='jarvis-history-delete-test-')
personal = Path(temporary.name) / 'personal'
with patch('yaver_linux.audio.conversation.discover_models', return_value={}):
    b = Controller(Path(temporary.name), memory_directory=personal)
b.preferences.values['spokenReplies'] = False
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty('backend', b)
engine.load(QUrl.fromLocalFile(str(ROOT / 'src/yaver_linux/ui/Main.qml')))
if engine.rootObjects():
    engine.rootObjects()[0].setIcon(app_icon)
stage = 0


def step():
    global stage
    try:
        if not b.memory.ready or b.memory.busy:
            QTimer.singleShot(30, step)
            return
        window = engine.rootObjects()[0]

        def item(name, kind=QQuickItem):
            value = window.findChild(kind, name)
            assert value is not None, name
            return value

        if stage == 0:
            assert not window.icon().isNull()
            logo = item('sidebarLogo')
            assert logo.property('implicitWidth') > 0, f"implicitWidth={logo.property('implicitWidth')}"
            assert not item('sidebarLogoFallback').isVisible()
            b.memory.configure(True, True, True)
            stage = 1
        elif stage == 1:
            b.memory.saveMemory('', 'Kalıcı hafıza notu korunmalı')
            b.memory.request({'op': 'append', 'conversation': 'hist-1', 'messages': [
                {'role': 'user', 'text': 'Merhaba', 'source': 'typed'},
                {'role': 'assistant', 'text': 'Selam', 'source': 'typed'},
            ]})
            stage = 2
        elif stage == 2:
            b.openConversation('hist-1')
            stage = 3
        elif stage == 3:
            if b.busy:
                QTimer.singleShot(30, step)
                return
            assert len(b.messages) == 2
            window.setProperty('page', window.property('settingsIndex'))
            item('settingsPage').setProperty('currentCategory', 0)
            item('generalMemoryCard').setProperty('expanded', True)
            assert b.memory.historyCount == 1 and b.memory.memoryCount == 1
            QMetaObject.invokeMethod(item('clearAllHistory'), 'clicked')
            stage = 4
        elif stage == 4:
            assert b.memory.historyCount == 1
            dialog = item('eraseAllHistoryDialog', QObject)
            assert dialog.property('visible')
            assert dialog.property('reviewedCount') == 1
            QMetaObject.invokeMethod(item('confirmClearHistory'), 'clicked')
            stage = 5
        elif stage == 5:
            assert b.memory.historyCount == 0 and b.memory.conversations == []
            assert b.messages == []
            assert b.memory.memoryCount == 1 and len(b.memory.memories) == 1
            store = MemoryStore(personal)
            try:
                assert store.history_scope()['count'] == 0
                assert store.history_scope()['messages'] == 0
                assert len(store.memories()) == 1
            finally:
                store.close()
            b.memory.refresh()
            stage = 6
        elif stage == 6:
            assert b.memory.conversations == []
            assert item('emptyHistory').isVisible()
            window.setProperty('page', 0)
            assert item('messageHistory').property('count') == 0
            b._messages = [{
                'role': 'assistant',
                'text': 'CachyOS Kasım sürümü yayımlandı.',
                'time': '12:00',
                'status': '',
                'showSources': False,
                'sources': [{'title': 'CachyOS Blog', 'url': 'https://cachyos.org/blog/2511-release/', 'published': '2025-11-05', 'retrieved': '2026-11-08'}],
            }]
            b.messagesChanged.emit()
            stage = 7
        else:
            def walk(root_item):
                yield root_item
                for child in root_item.childItems():
                    yield from walk(child)

            visible = [node for node in walk(window.contentItem()) if node.isVisible()]
            inline = [node for node in visible if node.objectName() == 'inlineSourceLink']
            assert not inline
            assert b.sendMessage('Kaynakları göster')
            app.processEvents()
            visible = [node for node in walk(window.contentItem()) if node.isVisible()]
            links=[node for node in visible if node.objectName()=='sourceLink']
            assert len(links)==1
            with patch('yaver_linux.controller.QDesktopServices.openUrl') as open_url:
                QMetaObject.invokeMethod(links[0], 'clicked')
                assert open_url.called and open_url.call_args.args[0].toString() == 'https://cachyos.org/blog/2511-release/'
            print('PASS: ' + app.platformName() + '; confirmed history UI deletion; SQLite 0 convs/0 msgs; notes preserved; app icon, sidebarLogo, & requested source link OK', flush=True)
            app.exit(0)
            return
        QTimer.singleShot(70, step)
    except Exception:
        traceback.print_exc()
        app.exit(1)


QTimer.singleShot(100, step)
QTimer.singleShot(12000, lambda: app.exit(2))
code = app.exec()
delete(engine)
b.close()
temporary.cleanup()
raise SystemExit(code)
