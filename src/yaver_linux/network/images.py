"""Bounded async image queue/cache; every delivery belongs to its original request."""
from concurrent.futures import ThreadPoolExecutor
import time
from PySide6.QtCore import QObject, Qt, Signal, Slot
from ..jobs import JsonWorker
from .web import safe_url

MAX_CACHE = 48
MAX_QUEUE = 48
CACHE_TTL_S = 300.0
ERROR_CACHE_TTL_S = 30.0
POOL_WORKERS = 3


class ImageService(QObject):
    ready = Signal(str, dict)
    _localDone = Signal(int, str, dict)

    def __init__(self, parent=None, worker=None):
        super().__init__(parent)
        self._injected_worker = worker is not None
        if worker is not None:
            self._workers = [worker]
        else:
            self._workers = [
                JsonWorker('yaver_linux.network.image_worker', self, limit=800000, idle_ms=60_000)
                for _ in range(POOL_WORKERS)
            ]
        self.worker = self._workers[0]
        for idx, w in enumerate(self._workers):
            w.result.connect(lambda value, i=idx: self._result(value, i))
            w.failed.connect(lambda message, i=idx: self._error(message, i))
        self._local_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='yaver-local-img')
        self._localDone.connect(self._on_local_done, Qt.ConnectionType.QueuedConnection)
        self.queue: list[str] = []
        self._active_by_worker: dict[int, tuple[str, str]] = {}
        self._local_in_flight: set[str] = set()
        self._waiters: dict[str, list[str]] = {}
        self.cache: dict[str, tuple[float, dict]] = {}
        self._generation = 0
        self.closed = False

    @property
    def current(self):
        return next(iter(self._active_by_worker.values()), None)

    @current.setter
    def current(self, value):
        if value is None:
            self._active_by_worker.clear()
        else:
            self._active_by_worker[0] = value

    @staticmethod
    def _ttl_for(entry: dict) -> float:
        return ERROR_CACHE_TTL_S if isinstance(entry, dict) and 'error' in entry else CACHE_TTL_S

    def _prune_cache(self, now=None):
        now = time.monotonic() if now is None else now
        expired = [k for k, (ts, val) in self.cache.items() if now - ts >= self._ttl_for(val)]
        for k in expired:
            self.cache.pop(k, None)

    def _store_cache(self, key: str, value: dict):
        self.cache.pop(key, None)
        self.cache[key] = (time.monotonic(), dict(value))
        while len(self.cache) > MAX_CACHE:
            self.cache.pop(next(iter(self.cache)))

    def _add_waiter(self, key: str, request_id: str):
        waiters = self._waiters.setdefault(key, [])
        if request_id not in waiters:
            waiters.append(request_id)

    def _is_remote_active(self, url: str) -> bool:
        return any(active_url == url for active_url, _ in self._active_by_worker.values())

    @Slot(str, result='QVariantMap')
    @Slot(str, str, result='QVariantMap')
    def resolve(self, url, request_id=''):
        if self.closed:
            return {'error': 'Görsel hizmeti kapalı.'}
        raw = str(url or '').strip()
        rid = str(request_id or '')
        if raw.startswith('file://'):
            return self._schedule_local_generated(raw, rid)
        try:
            url = safe_url(raw)
        except ValueError:
            return {'error': 'Güvenli olmayan görsel adresi yüklenmedi.'}
        now = time.monotonic()
        self._prune_cache(now)
        old = self.cache.get(url)
        if old and now - old[0] < self._ttl_for(old[1]):
            return dict(old[1], request_id=rid)
        if self._is_remote_active(url) or url in self.queue:
            self._add_waiter(url, rid)
            return {}
        if len(self.queue) >= MAX_QUEUE:
            return {'error': 'Görsel kuyruğu dolu.'}
        self._add_waiter(url, rid)
        self.queue.append(url)
        self._next()
        return {}

    @Slot(str, result='QVariantMap')
    @Slot(str, str, result='QVariantMap')
    def retry(self, url, request_id=''):
        if self.closed:
            return {'error': 'Görsel hizmeti kapalı.'}
        raw = str(url or '').strip()
        key = raw
        if not raw.startswith('file://'):
            try:
                key = safe_url(raw)
            except ValueError:
                return {'error': 'Güvenli olmayan görsel adresi yüklenmedi.'}
        old = self.cache.get(key)
        if old and isinstance(old[1], dict) and 'error' in old[1]:
            self.cache.pop(key, None)
        return self.resolve(raw, request_id)

    def _schedule_local_generated(self, file_uri: str, request_id: str) -> dict:
        now = time.monotonic()
        self._prune_cache(now)
        old = self.cache.get(file_uri)
        if old and now - old[0] < self._ttl_for(old[1]):
            return dict(old[1], request_id=request_id)
        if file_uri in self._local_in_flight:
            self._add_waiter(file_uri, request_id)
            return {}
        if len(self._local_in_flight) >= MAX_QUEUE:
            return {'error': 'Görsel kuyruğu dolu.'}
        self._add_waiter(file_uri, request_id)
        self._local_in_flight.add(file_uri)
        gen = self._generation

        def _work():
            res = self._resolve_local_generated(file_uri, '')
            res.pop('request_id', None)
            if not self.closed:
                try:
                    self._localDone.emit(gen, file_uri, res)
                except RuntimeError:
                    pass

        try:
            self._local_pool.submit(_work)
        except RuntimeError:
            self._local_in_flight.discard(file_uri)
            self._waiters.pop(file_uri, None)
            return {'error': 'Görsel hizmeti kapalı.'}
        return {}

    @Slot(int, str, dict)
    def _on_local_done(self, gen: int, file_uri: str, value: dict):
        if self.closed or gen != self._generation:
            return
        self._local_in_flight.discard(file_uri)
        waiters = self._waiters.pop(file_uri, [])
        self._store_cache(file_uri, value)
        for rid in waiters:
            self.ready.emit(file_uri, dict(value, request_id=rid))

    @staticmethod
    def _resolve_local_generated(file_uri: str, request_id: str) -> dict:
        import base64, io
        from pathlib import Path
        from urllib.parse import unquote, urlparse
        try:
            p = Path(unquote(urlparse(file_uri).path)).resolve()
            if not p.is_file() or p.is_symlink() or p.suffix.lower() not in ('.png', '.jpg', '.jpeg', '.webp'):
                return {'error': 'Yerel görsel dosyası doğrulanamadı.', 'request_id': request_id}
            if p.stat().st_size > 16 * 1024 * 1024:
                return {'error': 'Yerel görsel boyutu önizleme sınırını aşıyor.', 'request_id': request_id}
            from PIL import Image
            with Image.open(p) as im:
                size = p.stat().st_size
                amount = f'{size / 1048576:.1f} MB' if size >= 1048576 else f'{max(1, round(size / 1024))} KB'
                info = f"{im.format or p.suffix[1:].upper()} · {im.width} × {im.height} · {amount.replace('.', ',')}"
                im.thumbnail((1280, 1280))
                if im.mode in ('RGBA', 'LA', 'P'):
                    im = im.convert('RGB')
                buf = io.BytesIO()
                im.save(buf, format='JPEG', quality=84)
            data_url = 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
            return {'data': data_url, 'request_id': request_id, 'file_info': info}
        except Exception:
            return {'error': 'Yerel görsel önizlemesi hazırlanamadı.', 'request_id': request_id}

    def _next(self):
        if self.closed or not self.queue:
            return
        for idx, worker in enumerate(self._workers):
            if idx in self._active_by_worker:
                continue
            if not self.queue:
                break
            url = self.queue.pop(0)
            waiters = self._waiters.get(url) or ['']
            dispatch_id = waiters[0]
            self._active_by_worker[idx] = (url, dispatch_id)
            worker.submit({'url': url, 'request_id': dispatch_id}, timeout=12000)

    def _result(self, value, worker_idx: int = 0):
        active = self._active_by_worker.get(worker_idx)
        if not active:
            return
        if value.get('url') != active[0] or value.get('request_id', '') != active[1]:
            return
        data = value.get('data', '')
        if not isinstance(data, str) or not data.startswith('data:image/jpeg;base64,') or len(data) > 700000:
            self._error('Görsel önizleme yanıtı geçersiz.', worker_idx)
            return
        self._finish({'data': data}, worker_idx)

    def _error(self, message, worker_idx: int = 0):
        self._finish({'error': 'Görsel yüklenemedi.'}, worker_idx)

    def _finish(self, value, worker_idx: int = 0):
        active = self._active_by_worker.pop(worker_idx, None)
        if not active or self.closed:
            return
        url, _dispatch_id = active
        self._store_cache(url, value)
        waiters = self._waiters.pop(url, [])
        for rid in waiters:
            self.ready.emit(url, dict(value, request_id=rid))
        self._next()

    def invalidate(self):
        self._generation += 1
        self.queue = []
        self._active_by_worker.clear()
        self._local_in_flight.clear()
        self._waiters.clear()
        self.cache.clear()
        for worker in self._workers:
            worker.cancel()

    def close(self):
        self.closed = True
        self._generation += 1
        self.queue = []
        self._active_by_worker.clear()
        self._local_in_flight.clear()
        self._waiters.clear()
        for worker in self._workers:
            if hasattr(worker, 'close'):
                worker.close()
            else:
                worker.cancel()
        try:
            self._local_pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        self.cache.clear()
