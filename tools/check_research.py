"""Real public research through the app worker; isolated settings/history, no login."""
import json
import os
import sys
import tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6.QtCore import QCoreApplication, QTimer
from yaver_linux.controller import Controller


def _main() -> int:
    if sys.argv[1:]==['--market-gui-smoke']:
        import subprocess
        result=subprocess.run([sys.executable,str(Path(__file__).with_name('check_market_ui.py'))],timeout=25)
        return result.returncode
    if sys.argv[1:2] in (['--public-smoke'],['--image-smoke']):
        import subprocess
        result=subprocess.run([sys.executable,str(Path(__file__).with_name('check_public_data.py'))]+(['--image'] if sys.argv[1:2] == ['--image-smoke'] else [])+sys.argv[2:],timeout=70)
        return result.returncode
    if sys.argv[1:]==['--direct']:
        import traceback
        from yaver_linux.network.web import research
        from yaver_linux.preferences import Preferences
        endpoint=Preferences(Path(__file__).resolve().parents[1]/'.runtime').values['searchEndpoint']
        from yaver_linux.diagnostics import sanitize
        try:
            result=research('Linux kernel documentation',endpoint)
            print(json.dumps({'sources':result['sources'],'evidence':len(result['evidence'])},ensure_ascii=False))
        except Exception as exc:
            print(type(exc).__name__,sanitize(str(exc))[:300])
            print([(Path(frame.filename).name,frame.name,frame.lineno) for frame in traceback.extract_tb(exc.__traceback__)])
            return 1
        return 0
    os.environ['PYTHONPATH']=str(Path(__file__).resolve().parents[1]/'src')
    gui=sys.argv[1:]==['--gui']
    if gui:
        os.environ['QT_QPA_PLATFORM']='offscreen'
        os.environ['QT_QUICK_BACKEND']='software'
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQuickControls2 import QQuickStyle
        QQuickStyle.setStyle('Basic')
        app=QGuiApplication([])
    else: app=QCoreApplication([])
    with tempfile.TemporaryDirectory(prefix='jarvis-live-research-') as directory:
        os.environ['QML_DISK_CACHE_PATH']=directory
        from yaver_linux.preferences import Preferences
        saved_endpoint=Preferences(Path(__file__).resolve().parents[1]/'.runtime').values['searchEndpoint']
        Preferences(directory).set(searchProvider='searxng',searchEndpoint=saved_endpoint,spokenReplies=False)
        controller=Controller(Path(directory),auto_connect=False)
        engine=None
        if gui:
            from PySide6.QtCore import QUrl
            from PySide6.QtQml import QQmlApplicationEngine,qmlRegisterType
            from yaver_linux.ui.holographic_face import HolographicFaceItem
            qmlRegisterType(HolographicFaceItem,'YaverUi',1,0,'HolographicFace')
            engine=QQmlApplicationEngine()
            engine.rootContext().setContextProperty('backend',controller)
            engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1]/'src/yaver_linux/ui/Main.qml')))
            if not engine.rootObjects(): controller.close(); return 3
        started=False
        def begin():
            nonlocal started
            if not controller.memory.ready or controller.memory.busy:
                QTimer.singleShot(20,begin); return
            started=True
            controller.sendMessage('/ara Linux kernel documentation')
        def done():
            if not started or controller.busy: return
            answer=controller.messages[-1]
            sources=answer.get('sources',[])
            print(json.dumps({'provider':controller.network.searchEndpoint,'sources':sources,
                              'status':answer['status'],'model_summary':False,
                              'answer_characters':len(answer['text'])},ensure_ascii=False),flush=True)
            code=0 if sources and not answer['status'] else 1
            def finish():
                if engine: engine.rootObjects()[0].grabWindow().save(str(Path(__file__).resolve().parents[1]/'.dev/phase32-research.png'))
                app.exit(code)
            QTimer.singleShot(250,finish)
        controller.stateChanged.connect(done)
        QTimer.singleShot(0,begin)
        QTimer.singleShot(95000,lambda: app.exit(2))
        code=app.exec(); controller.stateChanged.disconnect(done)
        if engine:
            from shiboken6 import delete
            delete(engine)
        controller.close()
        return code


if __name__=='__main__':
    raise SystemExit(_main())
