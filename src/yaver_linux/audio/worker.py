"""Speech process entry point; stdin/stdout carry bounded JSON, never secrets."""
import base64
import ctypes
import gc
import json
import os
import queue
import sys
import threading
import time
from .providers import FasterWhisperSTT, PiperTTS
from .models import stt_files



def stt_request(stt, data):
    """One local STT request. A wake burst whose biased decode matches "Yaver uyan" is confirmed by a
    second decode without the wake prompt/hotword (similar-sounding speech is otherwise steered into the
    wake phrase); an unconfirmed match is returned with `wakeRejected` and the unbiased text."""
    pcm = base64.b64decode(data['pcm'], validate=True)
    if len(pcm) > 640_000:
        raise ValueError('Ses kaydı 20 saniye sınırını aştı.')
    is_wake = bool(data.get('wake', False))
    stt_files(data['model'])
    started = time.perf_counter()
    text = stt.transcribe(
        pcm,
        data['model'],
        language=data.get('language', 'tr'),
        # Keep biased vocabulary out of short live utterances.
        hints=not is_wake and len(pcm) >= 96_000,
        extra_hints=str(data.get('extraHints') or ''),
        wake=is_wake,
    )
    first_confidence = dict(getattr(stt, 'last_confidence', {}) or {})
    load_seconds = stt.last_load_seconds
    result = {}
    if is_wake:
        from .wake_word import confirm_unbiased_wake, match_wake_phrase
        if match_wake_phrase(text)[0]:
            unbiased = stt.transcribe(pcm, data['model'], language=data.get('language', 'tr'),
                                      hints=False, wake=True, bias=False)
            result['unbiasedText'] = unbiased
            if not confirm_unbiased_wake(unbiased, first_confidence=first_confidence):
                result['wakeRejected'] = True
                text = unbiased
            else:
                result['wakeRejected'] = False
    elapsed = time.perf_counter() - started
    result.update({
        'text': text, 'modelLoads': stt.model_loads, 'seconds': elapsed,
        'loadSeconds': load_seconds, 'transcribeSeconds': max(0, elapsed - load_seconds),
        'audioSeconds': len(pcm) / 32000, 'confidence': first_confidence,
    })
    return result

def _trim_heap() -> None:
    gc.collect()
    try:
        libc = ctypes.CDLL('libc.so.6')
        fn = getattr(libc, 'malloc_trim', None)
        if fn is not None:
            fn.argtypes = [ctypes.c_size_t]
            fn.restype = ctypes.c_int
            fn(0)
    except Exception:
        pass


def main():
    # These settings affect only this local speech child, never the system or
    # the parent app. SDK fallback cannot download missing tokenizer assets.
    os.environ.setdefault('MALLOC_ARENA_MAX', '2')
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    idle_unload_s = max(5.0, float(os.environ.get('YAVER_STT_IDLE_UNLOAD_S', '25')))
    stt, tts = FasterWhisperSTT(), PiperTTS()

    req_q: queue.Queue[str | None] = queue.Queue(maxsize=4)

    def _reader() -> None:
        try:
            for line in sys.stdin:
                req_q.put(line)
        finally:
            req_q.put(None)

    threading.Thread(target=_reader, daemon=True, name='jarvis-audio-stdin').start()

    while True:
        try:
            line = req_q.get(timeout=idle_unload_s)
        except queue.Empty:
            if stt.model is not None or getattr(stt, '_silero_gate', None) is not None or tts.voice is not None:
                stt.model = None
                stt.path = ''
                stt._silero_gate = None
                tts.voice = None
                tts.path = ''
                _trim_heap()
            continue
        if line is None:
            break
        trim_after_reply = False
        try:
            if len(line) > 2_000_000:
                raise ValueError('Ses girdi sınırı aşıldı.')
            data = json.loads(line)
            if data['op'] == 'unload':
                stt.model = None
                stt.path = ''
                stt._silero_gate = None
                tts.voice = None
                tts.path = ''
                _trim_heap()
                result = {'unloaded': True}
            elif data['op'] == 'check_stt':
                model = stt.load(data['model'])
                result = {'loaded': True, 'model': stt.path, 'turkish': 'tr' in model.supported_languages}
            elif data['op'] == 'stt':
                result = stt_request(stt, data)
                trim_after_reply = stt.model is not None
            elif data['op'] == 'openai_stt':
                from .openai_stt import transcribe
                result = {'text': transcribe(base64.b64decode(data['pcm'], validate=True), data.get('confirmed', False))}
            elif data['op'] == 'tts':
                pcm, rate = tts.synthesize(data['text'], data['model'], data.get('speed', 0.95))
                result = {'pcm': base64.b64encode(pcm).decode(), 'sampleRate': rate}
                trim_after_reply = True
            else:
                raise ValueError('Bilinmeyen ses işlemi.')
        except ValueError as exc:
            result = {'error': str(exc)}
        except Exception:
            result = {'error': 'Yerel ses motoru çalışamadı. Model ve bağımlılık uyumluluğunu kontrol et.'}
        print(json.dumps(result), flush=True)
        if trim_after_reply:
            _trim_heap()


if __name__ == '__main__':
    main()
