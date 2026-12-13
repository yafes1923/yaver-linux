"""Opt-in, one-shot approximate GeoClue location; no IP fallback or background tracking."""
from PySide6.QtCore import QObject, Signal, QTimer, QCoreApplication, QLocationPermission, Qt


class LocationService(QObject):
    located = Signal(dict)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source = None
        self.active = False
        self.timer = QTimer(self); self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self._fail('Konum servisi yanıt vermedi.'))

    def request(self):
        if self.active: return
        self.active = True
        permission = QLocationPermission()
        permission.setAccuracy(QLocationPermission.Accuracy.Approximate)
        permission.setAvailability(QLocationPermission.Availability.WhenInUse)
        app = QCoreApplication.instance()
        status = app.checkPermission(permission)
        if status == Qt.PermissionStatus.Denied:
            self._fail('Konum izni reddedildi.'); return
        if status == Qt.PermissionStatus.Undetermined:
            app.requestPermission(permission, self, self._permission)
        else: self._start()

    def _permission(self, permission):
        if not self.active: return
        if permission.status() == Qt.PermissionStatus.Granted: self._start()
        else: self._fail('Konum izni verilmedi.')

    def _start(self):
        try:
            from PySide6.QtPositioning import QGeoPositionInfoSource
            if 'geoclue2' not in QGeoPositionInfoSource.availableSources():
                self._fail('GeoClue konum kaynağı kullanılamıyor.'); return
            self.source = QGeoPositionInfoSource.createSource('geoclue2', self)
            if self.source is None:
                self._fail('GeoClue başlatılamadı.'); return
            self.source.positionUpdated.connect(self._position)
            self.source.errorOccurred.connect(lambda *_: self._fail('Konum servisi veya izin hatası.'))
            self.source.updateTimeout.connect(lambda: self._fail('Konum servisi zaman aşımına uğradı.'))
            self.timer.start(20000)
            self.source.requestUpdate(15000)
        except (ImportError, RuntimeError): self._fail('Qt/GeoClue konum desteği mevcut değil.')

    def _position(self, position):
        if not self.active: return
        from PySide6.QtCore import QDateTime
        coord = position.coordinate()
        if not position.isValid() or not coord.isValid() or abs(position.timestamp().secsTo(QDateTime.currentDateTimeUtc())) > 300:
            self._fail('Güncel ve geçerli konum alınamadı.'); return
        place={'id':'geoclue','name':'İzinli yaklaşık konum · GPS kesinliği garanti edilmez',
               'latitude':round(coord.latitude(),2),'longitude':round(coord.longitude(),2)}
        self.cancel()
        self.located.emit(place)

    def _fail(self, message):
        if not self.active: return
        self.cancel(); self.failed.emit(message)

    def cancel(self):
        self.active = False; self.timer.stop()
        source,self.source=self.source,None
        if source: source.stopUpdates(); source.deleteLater()
