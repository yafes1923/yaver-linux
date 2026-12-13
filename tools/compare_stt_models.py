"""Human corpus CPU int8 model/language benchmark, one model per process, no API."""
import argparse,json,os,resource,sys,time,wave
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
from yaver_linux.audio.providers import FasterWhisperSTT
from benchmark_stt import errors

def main():
 p=argparse.ArgumentParser();p.add_argument('--model',required=True,type=Path);p.add_argument('--manifest',required=True,type=Path);p.add_argument('--output',required=True,type=Path);a=p.parse_args()
 records=json.loads(a.manifest.read_text());assert len(records)>=10 and all(r.get('synthetic') is False for r in records)
 engine=FasterWhisperSTT();start=time.monotonic();engine.load(str(a.model));load=time.monotonic()-start
 report={'model':a.model.name,'human_speech':True,'user_recording':False,'load_seconds':load,
         'model_bytes':sum(f.stat().st_size for f in a.model.rglob('*') if f.is_file() and '.cache' not in f.parts),'sentences':[]}
 for item in records:
  with wave.open(str(a.manifest.parent/item['file']),'rb') as audio:
   assert audio.getnchannels()==1 and audio.getsampwidth()==2 and audio.getframerate()==16000
   pcm=audio.readframes(audio.getnframes())
  for language in ('tr','auto'):
   start=time.monotonic();text=engine.transcribe(pcm,str(a.model),language=language);elapsed=time.monotonic()-start
   wrong,count=errors(item['text'],text)
   report['sentences'].append({'file':item['file'],'reference':item['text'],'text':text,'language':language,
        'detected_language':engine.last_language,'seconds':round(elapsed,3),'audio_seconds':len(pcm)/32000,
        'word_errors':wrong,'reference_words':count,'wer':wrong/count})
   print(a.model.name,language,item['file'],'WER',round(wrong/count,3),'seconds',round(elapsed,2),flush=True)
 report['peak_rss_mib']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024
 for language in ('tr','auto'):
  rows=[r for r in report['sentences'] if r['language']==language]
  report[language]={'wer':sum(r['word_errors'] for r in rows)/sum(r['reference_words'] for r in rows),
    'word_errors':sum(r['word_errors'] for r in rows),'reference_words':sum(r['reference_words'] for r in rows),
    'mean_seconds':sum(r['seconds'] for r in rows)/len(rows),'max_seconds':max(r['seconds'] for r in rows),
    'real_time_factor':sum(r['seconds'] for r in rows)/sum(r['audio_seconds'] for r in rows)}
 a.output.write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps({key:value for key,value in report.items() if key!='sentences'},ensure_ascii=False))
if __name__=='__main__':main()
