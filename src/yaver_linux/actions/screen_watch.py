"""Session-only local observation; changed frames request bounded cloud analysis.

Pixels/signatures and summaries stay in RAM. The controller owns cloud calls
and rechecks authorization/model state. One frame job and one model turn max.
"""
import base64
import time
from PySide6.QtCore import QObject, QTimer, Signal, Qt
from PySide6.QtGui import QImage


def signature(prepared, region=None):
    url=prepared.get('data_url')
    if not isinstance(url,str) or not (url.startswith('data:image/png;base64,') or url.startswith('data:image/jpeg;base64,')):
        raise ValueError('invalid frame')
    fmt = 'JPG' if url.startswith('data:image/jpeg;base64,') else 'PNG'
    image = QImage()
    image.loadFromData(base64.b64decode(url.split(',', 1)[1], validate=True), fmt)
    if image.isNull():
        raise ValueError('invalid frame')
    if region is not None:
        x, y, width, height = region
        if width > 0 and height > 0:
            image = image.copy(x, y, width, height)
    small = image.scaled(96, 54, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    return bytes(v for y in range(54) for x in range(96)
                 for v in small.pixelColor(x, y).getRgb()[:3])


def different(left, right):
    if left is None or len(left) != len(right):
        return True
    from .. import _native
    if _native.is_available():
        res = _native.screen_rgb_different(left, right)
        if res is not None:
            return res
    changes = [abs(a-b) for a, b in zip(left, right)]
    return sum(v > 20 for v in changes) / len(changes) >= .008 and sum(changes) / len(changes) >= .3


class ScreenWatch(QObject):
    changed = Signal()
    analyze = Signal(dict)

    def __init__(self, portal, can_capture, can_analyze, parent=None, clock=time.monotonic):
        super().__init__(parent)
        self.portal, self.can_capture, self.can_analyze, self.clock = portal, can_capture, can_analyze, clock
        self.timer = QTimer(self); self.timer.setInterval(2000); self.timer.timeout.connect(self.tick)
        self.running = False; self.capturing = False; self.sending = False
        self.epoch = None; self.last_sent = float('-inf'); self.last_seen = 0
        self.current = self.submitted = self.acknowledged = None
        self.summary = ''; self.partial = ''; self.failures = 0; self.error = ''
        self.last_capture_at = self.last_analysis_at = None
        self.portal.captured.connect(self.frame)

    def start(self):
        self.stop()
        self.running = True; self.epoch = self.portal.generation
        self.timer.start(); QTimer.singleShot(0, self.tick); self.changed.emit()

    def stop(self):
        self.timer.stop()
        if self.capturing:
            for job in self.portal.jobs: job.cancelled.set()
        self.running = self.capturing = self.sending = False; self.epoch = None
        self.current = self.submitted = self.acknowledged = None
        self.summary = self.partial = self.error = ''; self.failures = 0
        self.last_sent = float('-inf'); self.last_seen = 0
        self.last_capture_at = self.last_analysis_at = None
        self.changed.emit()

    def preempt_capture(self):
        if self.capturing:
            self.capturing = False
            for job in self.portal.jobs: job.cancelled.set()

    def tick(self):
        if (not self.running or self.failures >= 3 or self.capturing or self.portal.jobs
                or not self.can_capture() or self.epoch != self.portal.generation):
            return
        try:
            from ..workload_state import is_gaming_or_cooldown_active
            if is_gaming_or_cooldown_active(cooldown_s=15.0):
                return
        except Exception:
            pass
        try:
            self.portal.capture_async(); self.capturing = True
        except Exception:
            self.failure('Yerel ekran takibi karesi alınamadı.')

    def frame(self, epoch, prepared):
        if not self.running or not self.capturing or epoch != self.epoch:
            return
        self.capturing = False
        if not self.can_capture(): return
        if prepared.get('error'):
            self.failure('Yerel ekran takibi karesi alınamadı.'); return
        try: self.current = signature(prepared)
        except (ValueError, KeyError, TypeError):
            self.failure('Yerel ekran takibi karesi doğrulanamadı.'); return
        self.last_seen = self.clock()
        self.last_capture_at = self.last_seen
        if (not self.sending and self.can_analyze() and self.clock()-self.last_sent >= 15
                and different(self.acknowledged, self.current)):
            self.last_sent = self.clock(); self.submitted = self.current
            self.sending = True; self.partial = ''; self.error = ''
            self.analyze.emit(dict(prepared, epoch=epoch))
        self.changed.emit()

    def delta(self, text):
        if self.sending and self.running: self.partial = (self.partial + text)[:3000]

    def complete(self, status):
        self.sending = False
        if self.running and status == 'completed' and self.partial.strip():
            self.summary = self.partial; self.acknowledged = self.submitted
            self.last_analysis_at = self.clock()
            self.failures = 0; self.error = ''
        elif self.running and status == 'failed':
            self.failure('Otomatik ekran analizi tamamlanamadı; model bağlantısını ve kotayı kontrol et.')
        self.partial = ''; self.submitted = None; self.changed.emit()

    def failure(self, message):
        self.failures += 1; self.error = message
        self.current = None; self.last_seen = 0
        # A bounded retry delay protects quota; three failures pause until restart.
        self.last_sent = self.clock()+45
        self.changed.emit()

    def context(self):
        if (self.running and self.summary and self.current is not None and self.acknowledged is not None
                and self.clock()-self.last_seen <= 5 and not different(self.acknowledged, self.current)):
            return self.summary
        return ''

    def user_frame(self, prepared):
        """Register fresh question capture without retaining its pixel buffer."""
        observed = signature(prepared)
        self.current = observed; self.last_seen = self.clock(); self.last_capture_at = self.last_seen
        return (observed, self.last_seen)

    def user_answer(self, observed, answer):
        if observed and answer.strip():
            self.acknowledged = observed[0]; self.summary = answer[:3000]
            self.last_analysis_at = self.clock()
            self.error = ''; self.failures = 0
            self.changed.emit()

    def diagnostics(self):
        now = self.clock()
        return {'last_frame_age_ms':None if self.last_capture_at is None else max(0,int((now-self.last_capture_at)*1000)),
                'last_analysis_age_ms':None if self.last_analysis_at is None else max(0,int((now-self.last_analysis_at)*1000)),
                'observation_valid':bool(self.context()), 'watch_capturing':self.capturing,
                'watch_sending':self.sending, 'watch_failures':self.failures}
