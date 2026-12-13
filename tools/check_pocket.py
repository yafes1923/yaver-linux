"""Offline Pocket acceptance. Never downloads; no microphone or speaker is opened."""
import base64,json,select,subprocess,sys,tempfile,time,wave
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from yaver_linux.audio.pocket import assets
from yaver_linux.preferences import DEFAULTS

def main():
    python,model=assets(DEFAULTS)
    directory=ROOT/'.dev/nightly-2026-11-03';directory.mkdir(parents=True,exist_ok=True)
    report={'live_pocket':True,'microphone':False,'speaker':False,'requests':[]}
    with tempfile.TemporaryFile() as error:
        process=subprocess.Popen([python,str(ROOT/'src/yaver_linux/audio/pocket_worker.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=error)
        buffer=b''
        def send(value): process.stdin.write((json.dumps(value)+'\n').encode());process.stdin.flush()
        def receive(identity):
            nonlocal buffer
            deadline=time.monotonic()+60
            while time.monotonic()<deadline:
                if b'\n' in buffer:
                    line,buffer=buffer.split(b'\n',1);value=json.loads(line)
                    if value.get('id')==identity: return value
                    raise AssertionError('Cancelled/stale reply received')
                readable,_,_=select.select([process.stdout],[],[],max(0,deadline-time.monotonic()))
                if not readable: break
                part=process.stdout.read1(65536)
                if not part: raise AssertionError('Pocket process exited')
                buffer+=part
            raise TimeoutError('Pocket acceptance deadline')
        try:
            for i,text in enumerate(['Merhaba, ben Yaver. Size nasıl yardımcı olabilirim?',
                                     'Bitcoin, Ethereum, Linux ve Python hakkında konuşabiliriz.',
                                     'Görüşme devam ediyor. Yeni sorunu dinliyorum.'],1):
                started=time.monotonic()
                send({'op':'tts','id':i,'model':model,'voice':'male_1','text':text})
                value=receive(i)
                assert 'error' not in value,value
                pcm=base64.b64decode(value.pop('pcm'))
                assert len(pcm)>2400 and value['modelLoads']==1,value
                with wave.open(str(directory/f'pocket-{i}.wav'),'wb') as output:
                    output.setnchannels(1);output.setsampwidth(2);output.setframerate(value['sampleRate']);output.writeframes(pcm)
                report['requests'].append(dict(value,audio_seconds=len(pcm)/(2*value['sampleRate']),wall_seconds=round(time.monotonic()-started,3)))
            send({'op':'tts','id':4,'model':model,'voice':'male_1','text':'İptal edilecek uzun yanıt. '*15})
            time.sleep(.2)
            send({'op':'cancel','id':4})
            send({'op':'tts','id':5,'model':model,'voice':'male_1','text':'İptal sonrası yeni yanıt.'})
            value=receive(5);assert 'error' not in value and value['modelLoads']==1,value
            report['cancel_then_generate_without_reload']=True
            report['same_pid']=process.pid
            report['success']=True
        finally:
            process.stdin.close()
            try: process.wait(timeout=3)
            except subprocess.TimeoutExpired: process.kill();process.wait(timeout=2)
            process.stdout.close()
    (directory/'pocket-real.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps(report,ensure_ascii=False))
if __name__=='__main__': main()
