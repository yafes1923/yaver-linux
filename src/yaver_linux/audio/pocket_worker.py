"""Python 3.12 entry point. Persistent CPU model, cancellable generation, offline only.

No PySide dependency. Run by filename in the user's approved Pocket environment.
"""
import base64
import contextlib
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time


def main():
    os.environ.update(
        HF_HUB_OFFLINE='1',
        TRANSFORMERS_OFFLINE='1',
        HF_HUB_DISABLE_TELEMETRY='1',
        MALLOC_ARENA_MAX='2',
        OMP_NUM_THREADS='4',
    )
    idle_unload_s = float(os.environ.get('YAVER_POCKET_IDLE_UNLOAD_S', '45') or '45')
    protocol=sys.stdout
    lock=threading.Lock(); jobs=queue.Queue(maxsize=2); pending={}
    def send(value):
        with lock:
            protocol.write(json.dumps(value)+'\n');protocol.flush()
    def _trim_heap():
        try:
            import gc, ctypes
            gc.collect()
            ctypes.CDLL('libc.so.6').malloc_trim(0)
        except Exception:
            pass
    def run():
        model=None; model_path=''; loads=0
        while True:
            try:
                wait_s = idle_unload_s if (model is not None and idle_unload_s > 0) else None
                request,cancelled=jobs.get(timeout=wait_s)
            except queue.Empty:
                if model is not None:
                    model=None; model_path=''
                    _trim_heap()
                continue
            identity=request.get('id')
            try:
                if request.get('op')=='unload':
                    if model is not None:
                        model=None; model_path=''
                        _trim_heap()
                    if identity is not None:
                        send({'id':identity,'unloaded':True})
                    continue
                if cancelled.is_set(): continue
                if sys.version_info[:2]!=(3,12): raise ValueError('Pocket işçisi Python 3.12 gerektirir.')
                started=time.monotonic()
                folder=Path(request['model'])
                voice=request.get('voice','male_1')
                if not folder.is_dir() or not (folder/'voices'/f'{voice}.wav').is_file():
                    raise ValueError('Yerel Pocket TTS modeli veya sesi bulunamadı.')
                text=request['text'].strip()
                import re
                text=re.sub(r'^\s*\[(?:mutlu|üzgün|kızgın|şaşkın|sakin)\]\s*','',text,flags=re.I)
                if not text or len(text)>3000: raise ValueError('Pocket TTS metin sınırı aşıldı.')
                with contextlib.redirect_stdout(sys.stderr):
                    import gc
                    from pocket_tts_turkish import TurkishTTS
                    import numpy as np
                    if model is None or model_path!=str(folder):
                        model=TurkishTTS.from_pretrained(str(folder),device='cpu',token=False)
                        model_path=str(folder);loads+=1
                    loaded=time.monotonic()
                    if cancelled.is_set(): continue
                    chunks=[]; size=0
                    # No emotion argument means neutral in the installed API.
                    # Do NOT wrap in torch.inference_mode(): pocket_tts runs an internal
                    # generation thread that performs in-place KV-cache updates.
                    stream=model.stream(text,voice=voice)
                    try:
                        for piece in stream:
                            if cancelled.is_set(): break
                            samples=np.nan_to_num(np.asarray(piece,dtype=np.float32).reshape(-1))
                            pcm=(np.clip(samples,-1,1)*32767).astype('<i2').tobytes()
                            size+=len(pcm)
                            if size>model.sample_rate*2*90: raise ValueError('Sesli cevap 90 saniye sınırını aştı.')
                            chunks.append(pcm)
                    finally: stream.close()
                    gc.collect()
                    try:
                        import ctypes
                        ctypes.CDLL('libc.so.6').malloc_trim(0)
                    except Exception:
                        pass
                if not cancelled.is_set():
                    send({'id':identity,'pcm':base64.b64encode(b''.join(chunks)).decode(),
                          'sampleRate':model.sample_rate,'engine':'pocket','modelLoads':loads,
                          'loadSeconds':round(loaded-started,3),'generationSeconds':round(time.monotonic()-loaded,3),
                          'audioSeconds':size/(model.sample_rate*2),
                          'seconds':round(time.monotonic()-started,3)})
            except ModuleNotFoundError as exc:
                if not cancelled.is_set():
                    missing = getattr(exc, 'name', '') or 'pocket_tts_turkish'
                    send({'id': identity, 'error': f"Pocket TTS paketi eksik ({missing}; 'pip install pocket-tts-turkish' gerekir); Piper yedeği denenecek."})
            except Exception:
                if not cancelled.is_set(): send({'id':identity,'error':'Pocket TTS yerel üretimi başarısız; Piper yedeği denenecek.'})
            finally:
                with lock: pending.pop(identity,None)
                jobs.task_done()
    threading.Thread(target=run,daemon=True).start()
    for line in sys.stdin:
        try:
            if len(line)>16000: raise ValueError
            request=json.loads(line)
            if request.get('op')=='cancel':
                with lock:
                    event=pending.get(request['id'])
                    if event: event.set()
            elif request.get('op')=='unload':
                event=threading.Event()
                try: jobs.put_nowait((request,event))
                except queue.Full: pass
            elif request.get('op')=='tts' and isinstance(request.get('id'),int):
                event=threading.Event()
                with lock: pending[request['id']]=event
                try: jobs.put_nowait((request,event))
                except queue.Full:
                    with lock: pending.pop(request['id'],None)
                    send({'id':request['id'],'error':'Pocket TTS meşgul; Piper yedeği denenecek.'})
            else: raise ValueError
        except (ValueError,KeyError,TypeError):
            send({'id':None,'error':'Pocket TTS isteği geçersiz.'})
    return 0


if __name__=='__main__': raise SystemExit(main())
