"""Actual QML settings and transaction consent, with no privileged execution."""
import json,os,sys,tempfile,traceback
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
os.environ.update(QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QTimer,QUrl,QMetaObject,QObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from yaver_linux.controller import Controller
from yaver_linux.actions.package_policy import make_review
from yaver_linux.actions.native_alpm import digest

QQuickStyle.setStyle('Basic');app=QGuiApplication([])
with tempfile.TemporaryDirectory() as temporary:
    with patch('yaver_linux.audio.conversation.discover_models',return_value={}):backend=Controller(Path(temporary))
    backend.preferences.values['spokenReplies']=False
    engine=QQmlApplicationEngine();engine.rootContext().setContextProperty('backend',backend)
    engine.load(QUrl.fromLocalFile(str(ROOT/'src/yaver_linux/ui/Main.qml')))
    def protect(fn):
        def guarded():
            try:fn()
            except Exception:traceback.print_exc();app.exit(1)
        return guarded
    def later(fn):QTimer.singleShot(70,protect(fn))
    def item(name,kind=QQuickItem):
        matches=window.findChildren(kind,name)
        return next((found for found in matches if found.isVisible()),matches[0] if matches else None)
    def begin():
        global window
        if not backend.memory.ready:later(begin);return
        window=engine.rootObjects()[0]
        assert item('appOpenConsentCard') is None
        assert item('desktopSessionPermission') is None
        assert item('conversationTitle').property('text').startswith('Merhaba')
        assert item('messageHistory').property('count') == 0
        window.setProperty('page',window.property('settingsIndex'))
        settings=item('settingsPage');settings.setProperty('currentCategory',2)
        assert item('settingsCategory').property('count')==9
        assert not item('advancedVoiceSettings').isVisible()
        assert item('assistantVoice').isVisible()
        assert item('previewAssistantVoice').isVisible()
        item('showAdvancedVoiceSettings').setProperty('checked',True)
        assert item('advancedVoiceSettings').isVisible()
        assert item('sttEngineSelector').isVisible()
        settings.setProperty('currentCategory',5)
        assert item('privacySettings').isVisible()
        assert item('shareMetrics').isVisible()
        assert not (item('reduceMotion') and item('reduceMotion').isVisible())  # a category is built when it is first shown
        settings.setProperty('currentCategory',6)
        assert item('componentUpdatesPage').isVisible()
        settings.setProperty('currentCategory',7)
        assert item('aboutSettingsPage').isVisible()
        backend.memory.saveMemory('','KDE Plasma kullanıyorum')
        later(check_memory)
    def check_memory():
        if backend.memory.busy:later(check_memory);return
        item('settingsPage').setProperty('currentCategory',0)
        item('generalMemoryCard').setProperty('expanded',True)
        assert item('memoryList').property('count')==1
        assert not item('emptyMemory').isVisible()
        window.setProperty('page',0);backend.setMode('Root')
        submitted=[]
        backend.packages.worker.submit=lambda *args,**kwargs:(submitted.append(args),True)[1]
        assert backend.sendMessage('Discord indir')
        later(lambda: wait_package_prepare(submitted))
    def wait_package_prepare(submitted):
        if not submitted:later(lambda: wait_package_prepare(submitted));return
        rows=[
            {'name':'discord','old':'','new':'1.0','source':'extra','operation':'install','download':12,'installed_size':24},
            {'name':'discord-legacy','old':'0.9','new':'','source':'local','operation':'remove','download':0,'installed_size':20},
        ]
        review=make_review('install','discord','Root',rows)
        backend.packages.worker.result.emit({'review':review,'digest':digest(review)})
        assert backend.packages.canApprove
        assert QMetaObject.invokeMethod(item('approvePackageOperation'),'clicked')
        dialog=next(dialog for dialog in window.findChildren(QObject,'packageConsent') if dialog.property('visible'))
        assert dialog.property('visible')
        backend.packages.presence=lambda:True
        with patch.object(backend.packages,'_trusted'),patch.object(backend.packages,'_check_helper_protocol'),patch.object(backend.packages.process,'start') as start:
            assert QMetaObject.invokeMethod(item('confirmPackageOperation'),'clicked')
            start.assert_called_once();assert backend.packages.busy
            assert backend.packages.state!='Tamamlandı'
            backend.packages._event({'event':'progress','package':'discord','percent':60})
            backend.packages._event({'event':'result','success':True,'text':'İzole kurulum sonucu doğrulandı.','protocol':2,'exit_code':0})
            backend.packages._ended(0)
        assert 'İzole kurulum sonucu' in backend.messages[-1]['text']
        print('QML sade ayarlar, kapalı ses ayrıntıları, gerçek hafıza listesi ve paket onayı doğrulandı.')
        app.exit(0)
    QTimer.singleShot(350,protect(begin));QTimer.singleShot(8000,lambda:app.exit(2))
    code=app.exec();delete(engine);backend.close();raise SystemExit(code)
