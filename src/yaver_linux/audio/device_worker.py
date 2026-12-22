"""Qt audio sidecar. Device discovery may block here, never in the parent GUI."""
import base64
from itertools import count
import json
import os
import sys
import threading
from PySide6.QtCore import QCoreApplication, QSocketNotifier, qInstallMessageHandler, QtMsgType
from .devices import AudioDevices
from ..diagnostics import sanitize


def main():
    app=QCoreApplication(['Yaver Linux'])
    app.setApplicationName('Yaver Linux')
    # Only microphones and speakers are used here. Without a plugin folder Qt does not load its video backend, which brings FFmpeg,
    # Qt Quick and the graphics driver with it: 23 MB instead of 51, with the same devices and the same sound (2026-12-22).
    QCoreApplication.setLibraryPaths([])
    audio=AudioDevices()
    output_lock=threading.Lock()
    def send(event, **data):
        with output_lock:
            sys.stdout.write(json.dumps(dict(event=event,**data))+'\n')
            sys.stdout.flush()
    def uncaught(kind,value,traceback):
        send('diagnostic',message='Qt ses geri çağrısı istisnası',data={'exception':kind.__name__,'detail':sanitize(str(value))[:240]})
        audio.close()
        send('error',message='Qt ses olayı işlenemedi. Ses bağlantısını Yeniden dene ile kurtar.')
    sys.excepthook=uncaught
    def qt_message(kind,context,text):
        if kind in (QtMsgType.QtWarningMsg,QtMsgType.QtCriticalMsg,QtMsgType.QtFatalMsg) and 'No QtMultimedia backends found' not in text:
            send('diagnostic',message='QtMultimedia uyarısı',data={'detail':sanitize(text)[:240]})
    qInstallMessageHandler(qt_message)
    utterance_sequence = count(1)
    audio.utterance.connect(lambda pcm: send(
        'utterance', sequence=next(utterance_sequence), pcm=base64.b64encode(pcm).decode(),
    ))
    audio.earlyUtterance.connect(lambda pcm: send('early_utterance', pcm=base64.b64encode(pcm).decode()))
    audio.bargeIn.connect(lambda cut_ms:send('barge_in',cut_ms=float(cut_ms)))
    audio.wakeWordDetected.connect(lambda score,engine,lat:send('wake_detected',score=float(score),engine=str(engine),latency_ms=float(lat)))
    audio.wakeWordBurst.connect(lambda pcm,score,engine,lat:send('wake_burst',pcm=base64.b64encode(pcm).decode(),score=float(score),engine=str(engine),latency_ms=float(lat)))
    audio.level.connect(lambda value:send('level',value=value))
    audio.outputLevel.connect(lambda value:send('outputLevel',value=value))
    audio.inputActive.connect(lambda value:send('active',value=value))
    audio.playbackDone.connect(lambda:send('done'))
    audio.failed.connect(lambda message:send('error',message=message))
    audio.devices.connect(lambda inputs,outputs:send('devices',inputs=inputs,outputs=outputs))
    audio.diagnostic.connect(lambda message,data:send('diagnostic',message=message,data=data))
    notifier=QSocketNotifier(sys.stdin.fileno(),QSocketNotifier.Type.Read)
    buffer=b''
    def read(*_):
        nonlocal buffer
        data=os.read(sys.stdin.fileno(),65536)
        if not data: audio.close(); app.quit(); return
        buffer+=data
        if len(buffer)>8_000_000: send('error',message='Ses aygıtı girdi sınırı aşıldı.'); app.quit(); return
        while b'\n' in buffer:
            line,buffer=buffer.split(b'\n',1)
            try:
                request=json.loads(line); op=request['op']
                if op=='refresh': audio.refresh()
                elif op=='capture_config': audio.configure_capture(bool(request['continuous']),int(request['silence_ms']),float(request['threshold']),output_device=str(request.get('output_device','')))
                elif op=='set_barge_in': audio.set_barge_in(bool(request.get('enabled',False)))
                elif op=='wake_config': audio.configure_wake_word(bool(request.get('enabled',False)),float(request.get('sensitivity',0.50)),str(request.get('model_dir','')),keep_input=bool(request.get('keep_input',False)))
                elif op=='start_wake': audio.start_wake_standby(str(request.get('device','')))
                elif op=='stop_wake': audio.stop_wake_standby()
                elif op=='start': audio.start_input(request['device'])
                elif op=='stop_input': audio.stop_input()
                elif op=='stop_output': audio.stop_output()
                elif op=='set_output_volume': audio.set_output_volume(float(request.get('volume', 1.0)))
                elif op=='finish': audio.finish_input()
                elif op=='play': audio.play(base64.b64decode(request['pcm'],validate=True),int(request['rate']),request['device'],float(request['volume']),keep_input=bool(request.get('keep_input',False)),epoch=int(request.get('epoch',0)))
                else: raise ValueError
                send('ack',id=request['id'])
            except Exception as exc:
                send('diagnostic',message='Ses aygıtı komutu istisnası',data={'exception':type(exc).__name__})
                send('error',message='Ses aygıtı işlemi tamamlanamadı.')
    notifier.activated.connect(read)
    return app.exec()


if __name__=='__main__': raise SystemExit(main())
