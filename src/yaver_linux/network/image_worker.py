"""Public raster proxy. Never give untrusted remote URLs to Qt's GUI loader."""
import base64,json,sys
from PySide6.QtCore import QBuffer,QByteArray,QIODevice,QCoreApplication,Qt
from PySide6.QtGui import QImageReader
from .web import request,safe_url

MAX_IMAGE_BYTES=1000000

def raster(raw,mime):
    if len(raw)>MAX_IMAGE_BYTES or mime not in ('image/png','image/jpeg','image/webp'):
        raise ValueError('Görsel boyutu veya biçimi desteklenmiyor; SVG/HTML yüklenmedi.')
    buffer=QBuffer();buffer.setData(QByteArray(raw));buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader=QImageReader(buffer)
    reader.setAllocationLimit(32)
    size=reader.size()
    if not size.isValid() or size.width()>4096 or size.height()>4096 or size.width()*size.height()>8000000:
        raise ValueError('Görsel piksel sınırını aştı veya geçersiz.')
    image=reader.read()
    if image.isNull(): raise ValueError('Görsel çözümlenemedi.')
    image=image.scaled(720,480,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
    for key in image.textKeys(): image.setText(key,'')
    output=QBuffer();output.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(output,'JPEG',80) or output.size()>500000: raise ValueError('Görsel önizlemesi oluşturulamadı.')
    return 'data:image/jpeg;base64,'+base64.b64encode(bytes(output.data())).decode()

def load_image(url,fetch=None):
    url=safe_url(url)
    fetch=fetch or (lambda value:request(value,limit=MAX_IMAGE_BYTES,accept='image/png,image/jpeg,image/webp',timeout=6))
    status,headers,raw=fetch(url)
    if status!=200: raise ValueError('Görsel yüklenemedi; yönlendirme veya erişim kısıtı aşılmadı.')
    return {'url':url,'data':raster(raw,headers.get('content-type','').split(';')[0].strip().lower())}

def main():
    app=QCoreApplication([])
    for line in sys.stdin:
        request_data={}
        try:
            if len(line)>6000: raise ValueError('Görsel isteği boyut sınırını aştı.')
            request_data=json.loads(line)
            result=load_image(request_data['url'])
        except ValueError as exc: result={'error':str(exc)}
        except Exception: result={'error':'Görsel yüklenemedi; bağlantı veya biçim hatası.'}
        result['request_id']=request_data.get('request_id','')
        print(json.dumps(result),flush=True)
if __name__=='__main__':main()
