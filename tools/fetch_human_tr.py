"""Small FLEURS Turkish test subset from Google's original public human corpus."""
import csv,hashlib,io,json,tarfile,urllib.request,wave
import av
from av.audio.resampler import AudioResampler
from pathlib import Path
SOURCE='https://storage.googleapis.com/xtreme_translations/FLEURS/tr_tr.tar.gz'

def prepare(directory):
 directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
 clips={};texts={}
 with urllib.request.urlopen(SOURCE,timeout=45) as response:
  print('FLEURS archive bytes:',response.headers.get('Content-Length','unknown'),flush=True)
  with tarfile.open(fileobj=response,mode='r|gz') as archive:
   for member in archive:
    if not member.isfile():continue
    if member.name.endswith('/test.tsv') or member.name=='test.tsv':
     raw=archive.extractfile(member).read(2000001).decode('utf-8')
     rows=list(csv.reader(io.StringIO(raw),delimiter='\t'))
     print('Test TSV first row:',rows[0][:4],flush=True)
     for row in rows:
      if len(row)>=4:texts[Path(row[1]).name]=(row[0],row[2])
    elif '/test/' in member.name and member.name.endswith('.wav') and len(clips)<20 and member.size<1500000:
     raw=archive.extractfile(member).read()
     pcm=[];resampler=AudioResampler(format='s16',layout='mono',rate=16000)
     with av.open(io.BytesIO(raw)) as container:
      for frame in container.decode(audio=0):
       for converted in resampler.resample(frame):pcm.append(converted.to_ndarray().tobytes())
      for converted in resampler.resample(None):pcm.append(converted.to_ndarray().tobytes())
     pcm=b''.join(pcm)
     if 32000<=len(pcm)<=640000:
      output=io.BytesIO()
      with wave.open(output,'wb') as audio:
       audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(16000);audio.writeframes(pcm)
      clips[Path(member.name).name]=output.getvalue()
    if texts and len([name for name in clips if name in texts])>=12:break
 manifest=[]
 for name,raw in clips.items():
  if name not in texts:continue
  ident,text=texts[name];filename='fleurs-tr-test-'+ident+'.wav';(directory/filename).write_bytes(raw)
  with wave.open(io.BytesIO(raw),'rb') as audio:duration=audio.getnframes()/16000
  manifest.append({'file':filename,'text':text,'synthetic':False,'dataset':'google/fleurs','config':'tr_tr','split':'test',
                   'id':ident,'license':'CC-BY-4.0','source':SOURCE,'seconds':duration,'sha256':hashlib.sha256(raw).hexdigest()})
  if len(manifest)==12:break
 if len(manifest)<10:raise ValueError('At least 10 human test records required')
 (directory/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
 print('Prepared real human Turkish sentences:',len(manifest),flush=True)
 return manifest
