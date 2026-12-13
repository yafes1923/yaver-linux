"""Bounded offline CPU comparison on an existing human WAV manifest. No downloads."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import sys
import time
import wave

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
from benchmark_stt import errors
from yaver_linux.audio.providers import FasterWhisperSTT


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--model',type=Path,required=True)
    parser.add_argument('--manifest',type=Path,required=True)
    parser.add_argument('--threads',type=int,choices=(2,4,6),default=4)
    parser.add_argument('--beam',type=int,choices=(1,3,5),default=5)
    parser.add_argument('--no-timestamps',action='store_true')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    records=json.loads(args.manifest.read_text())
    assert len(records)>=10 and all(r.get('synthetic') is False for r in records)
    from faster_whisper import WhisperModel
    start=time.perf_counter()
    model=WhisperModel(str(args.model),device='cpu',compute_type='int8',cpu_threads=args.threads,
                       num_workers=1,local_files_only=True)
    load=time.perf_counter()-start
    original=model.transcribe
    def transcribe(audio,**options):
        return original(audio,**dict(options,beam_size=args.beam,without_timestamps=args.no_timestamps))
    model.transcribe=transcribe
    engine=FasterWhisperSTT();engine.model=model;engine.path=str(args.model.absolute())
    report={'threads':args.threads,'beam':args.beam,'without_timestamps':args.no_timestamps,
            'manifest_sha256':hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
            'human_speech':True,'personal_recording':False,'model_loads':1,'load_seconds':load,'rows':[]}
    for item in records:
        file=args.manifest.parent/item['file']
        assert hashlib.sha256(file.read_bytes()).hexdigest()==item['sha256']
        with wave.open(str(file),'rb') as source:
            assert (source.getframerate(),source.getnchannels(),source.getsampwidth())==(16000,1,2)
            pcm=source.readframes(source.getnframes())
        start=time.perf_counter();cpu=time.process_time()
        text=engine.transcribe(pcm,str(args.model),language='tr')
        elapsed=time.perf_counter()-start;cpu=time.process_time()-cpu
        wrong,count=errors(item['text'],text)
        report['rows'].append({'file':item['file'],'text':text,'word_errors':wrong,'reference_words':count,
                               'seconds':elapsed,'cpu_seconds':cpu,'audio_seconds':len(pcm)/32000})
        assert engine.model is model
        print(item['file'],wrong,count,round(elapsed,3),flush=True)
    rows=report['rows'];total=sum(r['seconds'] for r in rows)
    report.update(word_errors=sum(r['word_errors'] for r in rows),reference_words=sum(r['reference_words'] for r in rows),
                  mean_seconds=total/len(rows),peak_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,
                  real_time_factor=total/sum(r['audio_seconds'] for r in rows))
    report['wer']=report['word_errors']/report['reference_words']
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='rows'}))


if __name__=='__main__':main()
