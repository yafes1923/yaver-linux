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


# First streaming chunk target: ~350 ms (~8,400 samples @ 24 kHz) for fast time-to-first-audio.
DEFAULT_FIRST_CHUNK_MS = 350
DEFAULT_NEXT_CHUNK_MS = 750


def emit_streamed_pcm(
    stream_iter,
    *,
    sample_rate: int,
    identity: int,
    send_fn,
    cancelled: threading.Event,
    stream_mode: bool = True,
    first_chunk_ms: int = DEFAULT_FIRST_CHUNK_MS,
    next_chunk_ms: int = DEFAULT_NEXT_CHUNK_MS,
    loads: int = 1,
    started: float = 0.0,
    loaded: float = 0.0,
) -> int:
    """Drain a Pocket TTS float32 generator and emit either streaming chunks or a single PCM payload.

    Returns total PCM bytes emitted (caller should perform heap trimming AFTER this returns).
    """
    import numpy as np

    sr = max(8000, int(sample_rate or 24000))
    max_bytes = sr * 2 * 90
    first_chunk_bytes = max(2, int(sr * max(100, int(first_chunk_ms)) / 1000.0) * 2)
    next_chunk_bytes = max(first_chunk_bytes, int(sr * max(200, int(next_chunk_ms)) / 1000.0) * 2)
    total_size = 0
    chunks: list[bytes] = []
    pending = bytearray()
    sent_chunks = 0

    def _flush_chunk() -> None:
        nonlocal sent_chunks
        if not pending or cancelled.is_set():
            pending.clear()
            return
        raw = bytes(pending)
        pending.clear()
        sent_chunks += 1
        send_fn({
            'ok': True,
            'id': identity,
            'chunk': True,
            'index': sent_chunks,
            'pcm_b64': base64.b64encode(raw).decode(),
            'rate': sr,
            'sampleRate': sr,
            'engine': 'pocket',
        })

    try:
        for piece in stream_iter:
            if cancelled.is_set():
                break
            samples = np.nan_to_num(np.asarray(piece, dtype=np.float32).reshape(-1))
            if samples.size == 0:
                continue
            pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype('<i2').tobytes()
            total_size += len(pcm)
            if total_size > max_bytes:
                raise ValueError('Sesli cevap 90 saniye sınırını aştı.')
            if stream_mode:
                pending.extend(pcm)
                threshold = first_chunk_bytes if sent_chunks == 0 else next_chunk_bytes
                if len(pending) >= threshold:
                    _flush_chunk()
            else:
                chunks.append(pcm)
    finally:
        close_fn = getattr(stream_iter, 'close', None)
        if callable(close_fn):
            close_fn()

    if cancelled.is_set():
        return total_size

    now = time.monotonic()
    meta = {
        'ok': True,
        'id': identity,
        'sampleRate': sr,
        'rate': sr,
        'engine': 'pocket',
        'modelLoads': loads,
        'loadSeconds': round(max(0.0, loaded - started), 3) if started else 0.0,
        'generationSeconds': round(max(0.0, now - loaded), 3) if loaded else 0.0,
        'audioSeconds': total_size / (sr * 2),
        'seconds': round(max(0.0, now - started), 3) if started else 0.0,
    }
    if stream_mode:
        if pending:
            _flush_chunk()
        send_fn({**meta, 'done': True, 'chunks': sent_chunks})
    else:
        send_fn({**meta, 'pcm': base64.b64encode(b''.join(chunks)).decode()})
    return total_size


def _lighten(model) -> bool:
    """Eight-bit weights for the language part, the package's own recommended setting; the sound decoder stays as it is.

    Measured 2026-12-22 on 16 readings of 8 Turkish sentences: 856 -> 662 MB afterwards, first sound 85 -> 41 ms, and the
    same intelligibility. Whatever goes wrong here, the full weights speak."""
    if os.environ.get('YAVER_POCKET_FULL_WEIGHTS') == '1':
        return False
    try:
        from pocket_tts.quantization import RECOMMENDED_CONFIG, apply_dynamic_int8
        apply_dynamic_int8(model._model.flow_lm, RECOMMENDED_CONFIG)
        return True
    except Exception:
        return False


def main():
    os.environ.update(
        HF_HUB_OFFLINE='1',
        TRANSFORMERS_OFFLINE='1',
        HF_HUB_DISABLE_TELEMETRY='1',
        MALLOC_ARENA_MAX='2',
        OMP_NUM_THREADS=str(min(4, len(os.sched_getaffinity(0)))),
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
            trim_after_reply = False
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
                stream_mode = bool(request.get('stream', False))
                with contextlib.redirect_stdout(sys.stderr):
                    from pocket_tts_turkish import TurkishTTS
                    if model is None or model_path!=str(folder):
                        model=TurkishTTS.from_pretrained(str(folder),device='cpu',token=False)
                        model_path=str(folder);loads+=1
                        _lighten(model)
                        _trim_heap()
                    loaded=time.monotonic()
                    if cancelled.is_set(): continue
                    # No emotion argument means neutral in the installed API.
                    # Do NOT wrap in torch.inference_mode(): pocket_tts runs an internal
                    # generation thread that performs in-place KV-cache updates.
                    stream=model.stream(text,voice=voice)
                    emit_streamed_pcm(
                        stream,
                        sample_rate=getattr(model, 'sample_rate', 24000),
                        identity=identity,
                        send_fn=send,
                        cancelled=cancelled,
                        stream_mode=stream_mode,
                        loads=loads,
                        started=started,
                        loaded=loaded,
                    )
                    trim_after_reply = True
            except ModuleNotFoundError as exc:
                if not cancelled.is_set():
                    missing = getattr(exc, 'name', '') or 'pocket_tts_turkish'
                    send({'id': identity, 'error': f"Pocket TTS paketi eksik ({missing}; 'pip install pocket-tts-turkish' gerekir); Piper yedeği denenecek."})
            except Exception:
                if not cancelled.is_set(): send({'id':identity,'error':'Pocket TTS yerel üretimi başarısız; Piper yedeği denenecek.'})
            finally:
                with lock: pending.pop(identity,None)
                jobs.task_done()
                # Trim heap AFTER final response has been flushed to stdout so playback latency is zero-impact.
                if trim_after_reply:
                    _trim_heap()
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
