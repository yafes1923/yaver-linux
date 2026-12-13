"""Bounded async image queue/cache; every delivery belongs to its original request."""
import time
from PySide6.QtCore import QObject,Signal,Slot
from ..jobs import JsonWorker
from .web import safe_url

class ImageService(QObject):
    ready=Signal(str,dict)
    def __init__(self,parent=None,worker=None):
        super().__init__(parent)
        self.worker=worker or JsonWorker('yaver_linux.network.image_worker',self,limit=800000,idle_ms=60_000)
        self.worker.result.connect(self._result);self.worker.failed.connect(self._error)
        self.queue=[];self.current=None;self.cache={};self.closed=False

    def _prune_cache(self, now=None):
        now = time.monotonic() if now is None else now
        expired = [k for k, (ts, _) in self.cache.items() if now - ts >= 300]
        for k in expired:
            self.cache.pop(k, None)

    @Slot(str,result='QVariantMap')
    @Slot(str,str,result='QVariantMap')
    def resolve(self,url,request_id=''):
        if self.closed:return {'error':'Görsel hizmeti kapalı.'}
        try:url=safe_url(url)
        except ValueError:return {'error':'Güvenli olmayan görsel adresi yüklenmedi.'}
        now=time.monotonic()
        self._prune_cache(now)
        old=self.cache.get(url)
        if old and now-old[0]<300:return dict(old[1],request_id=request_id)
        job=(url,request_id)
        if job!=self.current and job not in self.queue:
            if len(self.queue)>=12:return {'error':'Görsel kuyruğu dolu.'}
            self.queue.append(job);self._next()
        return {}

    def _next(self):
        if self.current or not self.queue or self.closed:return
        self.current=self.queue.pop(0)
        self.worker.submit({'url':self.current[0],'request_id':self.current[1]},timeout=10000)

    def _result(self,value):
        if not self.current:return
        if value.get('url')!=self.current[0] or value.get('request_id','')!=self.current[1]:return
        data=value.get('data','')
        if not isinstance(data,str) or not data.startswith('data:image/jpeg;base64,') or len(data)>700000:
            self._error('Görsel önizleme yanıtı geçersiz.');return
        self._finish({'data':data})

    def _error(self,message):self._finish({'error':'Görsel yüklenemedi.'})

    def _finish(self,value):
        if not self.current or self.closed:return
        (url,identity),self.current=self.current,None
        self.cache[url]=(time.monotonic(),value)
        while len(self.cache)>8:self.cache.pop(next(iter(self.cache)))
        self.ready.emit(url,dict(value,request_id=identity));self._next()

    def invalidate(self):
        self.queue=[];self.current=None;self.cache.clear();self.worker.cancel()

    def close(self):
        self.closed=True;self.queue=[];self.current=None
        if hasattr(self.worker, 'close'): self.worker.close()
        else: self.worker.cancel()
        self.cache.clear()
