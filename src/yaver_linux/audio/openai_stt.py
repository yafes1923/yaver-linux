"""Optional paid transcription. Every recording requires explicit one-shot UI consent."""
import io,json,secrets,ssl,wave
from ..credentials import SecretStore
from ..network.services import PinnedHTTPS
from .providers import TECHNICAL_TERMS

def transcribe(pcm,confirmed=False,store=None,connection_factory=None):
    if confirmed is not True: raise ValueError('Ücretli transkripsiyon için bu kayda özel açık izin gerekli.')
    if not pcm or len(pcm)>640000 or len(pcm)%2: raise ValueError('Ses kaydı geçersiz veya 20 saniye sınırını aştı.')
    key=(store or SecretStore()).get('openai-stt')
    if not key: raise ValueError('OpenAI transkripsiyon anahtarı güvenli depoda bulunamadı.')
    audio=io.BytesIO()
    with wave.open(audio,'wb') as out:
        out.setnchannels(1);out.setsampwidth(2);out.setframerate(16000);out.writeframes(pcm)
    boundary='jarvis'+secrets.token_hex(16);parts=[]
    for name,value in (('model','whisper-1'),('language','tr'),('prompt',TECHNICAL_TERMS),('response_format','json')):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()+audio.getvalue()+f'\r\n--{boundary}--\r\n'.encode())
    connection=(connection_factory or PinnedHTTPS)('api.openai.com',timeout=20,context=ssl.create_default_context())
    try:
        connection.request('POST','/v1/audio/transcriptions',body=b''.join(parts),headers={
            'Authorization':'Bearer '+key,'Content-Type':'multipart/form-data; boundary='+boundary,'Accept':'application/json'})
        response=connection.getresponse();raw=response.read(1000001)
        if response.status in (401,403): raise ValueError('OpenAI transkripsiyon anahtarı veya erişim izni reddedildi.')
        if response.status==429: raise ValueError('OpenAI transkripsiyon kotası/sınırı dolu; otomatik tekrar yapılmadı.')
        if response.status!=200 or len(raw)>1000000: raise ValueError('OpenAI transkripsiyon isteği tamamlanamadı; otomatik tekrar yapılmadı.')
        result=json.loads(raw)
        if not isinstance(result.get('text'),str): raise ValueError('OpenAI transkripsiyon yanıtı geçersiz.')
        return result['text'].strip()[:12000]
    except (OSError,ValueError) as exc:
        if isinstance(exc,ValueError) and str(exc).startswith('OpenAI transkripsiyon'): raise
        raise ValueError('OpenAI transkripsiyon bağlantısı başarısız; otomatik tekrar yapılmadı.') from None
    finally: connection.close()
