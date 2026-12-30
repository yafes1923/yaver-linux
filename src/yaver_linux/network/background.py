"""Qt scheduler for the isolated, free-only research subprocess."""
from datetime import datetime
import sys

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot

from ..jobs import JsonWorker
from .research_cache import CATEGORIES, INTERVALS
from ..time_format import TURKEY_TZ


class BackgroundResearch(QObject):
    changed = Signal()

    def __init__(self, preferences, network, parent=None, worker=None):
        super().__init__(parent)
        self.preferences = preferences
        self.network = network
        self.path = preferences.path.parent / 'research-cache.sqlite3'
        self.worker = worker or JsonWorker('yaver_linux.network.background_worker', self,
                                           command=[sys.executable, '-m', 'yaver_linux.network.background_worker', str(self.path)], one_shot=True)
        self.worker.result.connect(self._finished)
        self.worker.failed.connect(self._failed)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._scheduled)
        self._inflight = False
        self._closed = False
        self._pending = False
        self._started = False
        self._paused = False
        self._status = ''
        self._last = ''
        self.metrics = {}
        self._retry = 0

    @Property(bool, notify=changed)
    def enabled(self):
        return self.preferences.values['backgroundResearchEnabled']

    @Property(int, notify=changed)
    def interval(self):
        return self.preferences.values['backgroundResearchInterval']

    @Property('QStringList', notify=changed)
    def categories(self):
        return [category for category in CATEGORIES
                if category not in self.preferences.values['backgroundResearchDisabledCategories']]

    @Property(bool, notify=changed)
    def busy(self):
        return self._inflight

    @Property(str, notify=changed)
    def status(self):
        return self._status or ('İlk güncelleme bekleniyor.' if self.enabled else 'Otomatik güncelleme kapalı.')

    @Property(str, notify=changed)
    def lastUpdate(self):
        return self._last

    @Property(str, notify=changed)
    def aiModelsSummary(self):
        ai = (self.metrics.get('categories') or {}).get('ai_models') or {}
        if not ai:
            return 'Henüz güncellenmedi'
        st = ai.get('status', '')
        if st in ('read', 'cached'):
            mode = 'V2 Ücretsiz API' if ai.get('mode') == 'free_api' else 'Herkese Açık Sıralama'
            parts = [f"{mode} · {ai.get('models', 0)} model"]
            if ai.get('agents'):
                parts.append(f"{ai['agents']} kodlama ajanı")
            sq = ai.get('server_quota') or {}
            if sq.get('remaining') is not None:
                parts.append(f"Sunucu kotası: {sq['remaining']}/{sq.get('limit', '?')}")
            elif ai.get('local_requests'):
                parts.append(f"Yerel tahmin: {ai['local_requests']} istek")
            return ' · '.join(parts)
        return 'Erişilemedi (önceki kayıt korunur)'

    @Property('QVariantMap', notify=changed)
    def lastMetrics(self):
        return dict(self.metrics) if isinstance(self.metrics, dict) else {}

    def start(self):
        self._started = True
        # The first frame and model/session startup do not wait for data collection.
        self._schedule(500 if self.enabled else None)
        if not self.enabled and self.path.is_file():
            try:
                from .research_cache import ResearchCache
                cached_state = ResearchCache(self.path).get('state', 'refresh')[0]
                if isinstance(cached_state, dict):
                    self._finished(dict(cached_state, status_only=True))
                else:
                    self._status = 'Otomatik güncelleme kapalı.'
            except Exception:
                self._submit(status_only=True)

    def _schedule(self, delay=None):
        self.timer.stop()
        if self._started and self.enabled and not self._closed and not self._paused and delay is not None:
            self.timer.start(delay)

    def set_paused(self, paused):
        if paused != self._paused:
            self._paused = paused
            if self._started:
                self._schedule(None if paused else 500)

    @Slot(bool)
    def setEnabled(self, value):
        self.preferences.set(backgroundResearchEnabled=value)
        self._status = '' if not value else 'Otomatik yenileme açık.'
        if not value and self._inflight:
            self.worker.cancel()
            self._inflight = self._pending = False
        self._schedule(500 if value else None)
        self.changed.emit()

    @Slot(int)
    def setInterval(self, value):
        if value not in INTERVALS:
            return
        self.preferences.set(backgroundResearchInterval=value)
        self._schedule(value * 60000)
        self.changed.emit()

    @Slot(str, bool)
    def setCategory(self, category, value):
        if category not in CATEGORIES:
            return
        disabled = set(self.preferences.values['backgroundResearchDisabledCategories'])
        if value:
            disabled.discard(category)
        else:
            disabled.add(category)
        self.preferences.set(backgroundResearchDisabledCategories=[item for item in CATEGORIES if item in disabled])
        if self._inflight:
            self.worker.cancel()
            self._inflight = False
        self._schedule(750)
        self.changed.emit()

    @Slot()
    def refreshNow(self):
        self._submit(force=True)

    def _scheduled(self):
        if self.enabled:
            self._submit()

    def _submit(self, force=False, status_only=False):
        if self._closed or self._inflight:
            self._pending |= bool(force and not self._closed)
            return
        payload = dict(interval=self.interval, categories=self.categories, force=force, status_only=status_only)
        if 'weather' in self.categories and self.network.locationUseAllowed:
            payload.update(place=self.network.place, saved_location=self.network.savedLocation)
        self._inflight = True
        self._status = 'Güncelleniyor…'
        self.changed.emit()
        if not self.worker.submit(payload, timeout=80_000):
            self._failed('Arka plan işçisi başlatılamadı.')

    def _finished(self, result):
        self._inflight = False
        self.metrics = result
        if raw := result.get('last_success'):
            self._last = datetime.fromisoformat(raw).astimezone(TURKEY_TZ).strftime('%d.%m.%Y %H:%M')
        state = result.get('status', '')
        self._status = {
            'updated': 'Güncel kayıtlar hazır.' if result.get('cached') else 'Güncelleme tamamlandı.',
            'unavailable': 'Yeni veri alınamadı. Mevcut kayıtlar korundu.',
            'no_categories': 'Arka plan kategorisi seçilmedi.',
            'already_running': 'Diğer Yaver penceresi güncelliyor.',
        }.get(state, '')
        if not self.enabled and result.get('status_only'):
            self._status = 'Otomatik güncelleme kapalı.'
        if state == 'unavailable':
            self._retry += 1
        else:
            self._retry = 0
        self.changed.emit()
        if self._pending:
            self._pending = False
            self._submit(force=True)
        elif state == 'already_running':
            self._schedule(90_000)
        elif result.get('cached') and isinstance(result.get('refresh_in_ms'), int):
            self._schedule(max(1, min(self.interval * 60000, result['refresh_in_ms'])))
        else:
            self._schedule(min(self.interval, 10 * 2 ** min(self._retry - 1, 3)) * 60000
                           if self._retry else self.interval * 60000)

    def _failed(self, _):
        self._finished({'status': 'unavailable'})

    def close(self):
        self._closed = True
        self._pending = False
        self.timer.stop()
        self.worker.close()
