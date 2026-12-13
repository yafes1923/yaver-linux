"""Read-only audio enumeration: never opens a capture or playback stream."""
import os
import sys
import tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6.QtCore import QCoreApplication, QTimer
from yaver_linux.audio.process import AudioProcess

if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='jarvis-device-check-') as directory:
        os.environ['QML_DISK_CACHE_PATH']=directory
        os.environ['PYTHONPATH']=str(Path(__file__).resolve().parents[1]/'src')
        app=QCoreApplication([])
        audio=AudioProcess()
        def devices(inputs,outputs):
            print('Giriş aygıtı sayısı:',len(inputs),'· Çıkış aygıtı sayısı:',len(outputs),flush=True)
            print('Kayıt veya oynatma başlatılmadı.',flush=True)
            app.quit()
        def failed(message): print(message,flush=True); app.exit(1)
        audio.devices.connect(devices); audio.failed.connect(failed)
        QTimer.singleShot(0,audio.refresh)
        QTimer.singleShot(10000,lambda: failed('Aygıt denetimi zaman aşımı.'))
        code=app.exec(); audio.close(); raise SystemExit(code)
