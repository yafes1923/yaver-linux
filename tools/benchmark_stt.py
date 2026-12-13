"""Offline WER/latency comparison. Manifest records file, text and synthetic flag.

No downloads, no API calls. Human recordings must be provided explicitly.
"""
import argparse,json,os,re,sys,time,wave
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
from yaver_linux.audio.providers import FasterWhisperSTT
from yaver_linux.audio.devices import PcmNormalizer

def words(text): return re.findall(r'\w+',text.translate(str.maketrans({'I':'ı','İ':'i'})).lower())
def errors(reference,hypothesis):
 a,b=words(reference),words(hypothesis);row=list(range(len(b)+1))
 for i,x in enumerate(a,1):
  nxt=[i]
  for j,y in enumerate(b,1): nxt.append(min(row[j]+1,nxt[-1]+1,row[j-1]+(x!=y)))
  row=nxt
 return row[-1],len(a)

def main():
 p=argparse.ArgumentParser();p.add_argument('manifest',type=Path);p.add_argument('--model',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
 records=json.loads(args.manifest.read_text());model=FasterWhisperSTT();started=time.monotonic();model.load(str(args.model))
 report={'model':args.model.name,'load_seconds':round(time.monotonic()-started,3),'human_recordings':all(r.get('synthetic') is False for r in records),'results':[]}
 for item in records[:20]:
  filename=(args.manifest.parent/item['file']).resolve()
  with wave.open(str(filename),'rb') as audio:
   if audio.getsampwidth()!=2 or audio.getnframes()/audio.getframerate()>20: raise ValueError('Only PCM16 <=20 seconds accepted')
   normalizer=PcmNormalizer(audio.getframerate(),audio.getnchannels(),'int16')
   pcm=normalizer.convert(audio.readframes(audio.getnframes()))+normalizer.flush()
  for hints in (False,True):
   started=time.monotonic();text=model.transcribe(pcm,str(args.model),hints=hints);elapsed=time.monotonic()-started
   wrong,count=errors(item['text'],text)
   report['results'].append({'file':item['file'],'hints':hints,'text':text,'seconds':round(elapsed,3),'word_errors':wrong,'reference_words':count,'wer':wrong/count if count else None})
 args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps(report,ensure_ascii=False))
if __name__=='__main__':main()
