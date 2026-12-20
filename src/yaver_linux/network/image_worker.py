"""Public raster proxy. Never give untrusted remote URLs to Qt's GUI loader."""
import base64,json,sys
from PySide6.QtCore import QBuffer,QByteArray,QIODevice,QCoreApplication,QSize,Qt
from PySide6.QtGui import QImageReader
from .web import request,safe_url

MAX_IMAGE_BYTES = 8_000_000
MAX_IMAGE_DIMENSION = 4096
MAX_IMAGE_PIXELS = 16_777_216
MAX_PREVIEW_WIDTH = 960
MAX_PREVIEW_HEIGHT = 640
MAX_PREVIEW_BYTES = 500_000


def raster(raw, mime):
    if len(raw) > MAX_IMAGE_BYTES or mime not in ('image/png', 'image/jpeg', 'image/webp'):
        raise ValueError('Görsel boyutu veya biçimi desteklenmiyor; SVG/HTML yüklenmedi.')
    buffer = QBuffer()
    buffer.setData(QByteArray(raw))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    reader.setAllocationLimit(64)
    size = reader.size()
    if (
        not size.isValid()
        or size.width() <= 0
        or size.height() <= 0
        or size.width() > MAX_IMAGE_DIMENSION
        or size.height() > MAX_IMAGE_DIMENSION
        or size.width() * size.height() > MAX_IMAGE_PIXELS
    ):
        raise ValueError('Görsel piksel sınırını aştı veya geçersiz.')
    if size.width() > MAX_PREVIEW_WIDTH or size.height() > MAX_PREVIEW_HEIGHT:
        scaled = size.scaled(MAX_PREVIEW_WIDTH, MAX_PREVIEW_HEIGHT, Qt.AspectRatioMode.KeepAspectRatio)
        reader.setScaledSize(QSize(max(1, scaled.width()), max(1, scaled.height())))
    image = reader.read()
    if image.isNull():
        raise ValueError('Görsel çözümlenemedi.')
    if image.width() > MAX_PREVIEW_WIDTH or image.height() > MAX_PREVIEW_HEIGHT:
        image = image.scaled(
            MAX_PREVIEW_WIDTH,
            MAX_PREVIEW_HEIGHT,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    for key in image.textKeys():
        image.setText(key, '')
    for quality in (80, 68, 56):
        output = QBuffer()
        output.open(QIODevice.OpenModeFlag.WriteOnly)
        if image.save(output, 'JPEG', quality) and output.size() <= MAX_PREVIEW_BYTES:
            return 'data:image/jpeg;base64,' + base64.b64encode(bytes(output.data())).decode()
    raise ValueError('Görsel önizlemesi oluşturulamadı.')


def load_image(url, fetch=None):
    url = safe_url(url)
    fetch = fetch or (
        lambda value: request(value, limit=MAX_IMAGE_BYTES, accept='image/png,image/jpeg,image/webp', timeout=8)
    )
    status, headers, raw = fetch(url)
    if status != 200:
        raise ValueError('Görsel yüklenemedi; yönlendirme veya erişim kısıtı aşılmadı.')
    return {'url': url, 'data': raster(raw, headers.get('content-type', '').split(';')[0].strip().lower())}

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
