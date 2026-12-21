"""Codex owns credentials. Only a filtered Secret Service socket enters its jail."""
from .paths import project_root as _yaver_root
import os
from pathlib import Path
import shutil
import tempfile
from PySide6.QtCore import QObject, QProcess, QTimer, Signal


class SessionManager(QObject):
    status = Signal(str)
    changed = Signal()

    def __init__(self, provider, parent=None):
        super().__init__(parent)
        self.provider = provider
        self.remember = False
        self.desired = False
        self.attempts = 0
        self.proxy = QProcess(self)
        self.proxy.readyReadStandardError.connect(self.proxy.readAllStandardError)
        self.proxy.errorOccurred.connect(self._proxy_error)
        self.proxy.finished.connect(self._proxy_finished)
        self.directory = None
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.timeout.connect(self._connect)
        self.poll = QTimer(self)
        self.poll.setInterval(25)
        self.poll.timeout.connect(self._proxy_ready)
        self.poll_count = 0
        self.provider.transportLost.connect(self._lost)
        self.provider.authenticatedChanged.connect(self._authenticated)

    def connect_service(self, remember=False):
        self.desired = True
        # A separate profile has its own keyring entry (providers.sandbox.codex_state_home), so remembering
        # its login no longer touches the owner's session.
        self.remember = bool(remember)
        self.attempts = 0
        self._connect()

    def _connect(self):
        if not self.desired:
            return
        if not self.remember:
            self.provider.secret_socket = None
            self.provider.connect_service()
            return
        if self.proxy.state() == QProcess.ProcessState.Running and self.directory:
            self.provider.connect_service()
            return
        binary = shutil.which('xdg-dbus-proxy')
        local = _yaver_root() / '.tools/bin/xdg-dbus-proxy'
        if not binary and local.is_file():
            binary = str(local)
        address = os.environ.get('DBUS_SESSION_BUS_ADDRESS', '')
        if not binary or not address.startswith('unix:'):
            self.status.emit('Kalıcı oturum kullanılamıyor: xdg-dbus-proxy ve Secret Service masaüstü oturumu gerekli. Geçici oturumu ayrıca seçebilirsin.')
            self.desired = False
            self.changed.emit()
            return
        if self.directory:
            self.directory.cleanup()
        self.directory = tempfile.TemporaryDirectory(prefix='jarvis-keyring-')
        socket = str(Path(self.directory.name) / 'bus')
        self.provider.secret_socket = Path(socket)
        # Never expose the host bus or permit arbitrary destination names.
        self.proxy.start(binary, [address, socket, '--filter', '--talk=org.freedesktop.secrets'])
        self.poll_count = 0
        self.poll.start()

    def _proxy_ready(self):
        self.poll_count += 1
        if self.provider.secret_socket and self.provider.secret_socket.exists():
            self.poll.stop()
            self.provider.connect_service()
        elif self.poll_count >= 200:
            self._proxy_error()

    def _proxy_error(self, *_):
        if self.desired and self.remember and self.attempts < 3:
            delay = min(15, 2 ** self.attempts)
            self.attempts += 1
            self.poll.stop()
            self.provider.close()
            self.provider.secret_socket = None
            if self.proxy.state() != QProcess.ProcessState.NotRunning:
                self.proxy.terminate()
                self.proxy.waitForFinished(400)
            self.retry.start(delay * 1000)
            self.status.emit(f'Anahtarlık köprüsü geçici olarak kesildi; {delay} sn sonra yeniden bağlanılacak ({self.attempts}/3). Kayıtlı oturum korundu.')
            self.changed.emit()
            return
        if self.desired:
            self.status.emit('Güvenli anahtarlık bağlantısı açılamadı. Düz metin kimlik dosyasına geçiş yapılmadı.')
            self.disconnect()

    def _proxy_finished(self, *_):
        if self.desired and self.remember:
            self._proxy_error()

    def _authenticated(self, authenticated):
        if authenticated:
            self.attempts = 0
        self.changed.emit()

    def _lost(self):
        if self.desired and self.attempts < 5:
            delay = min(30, 2 ** self.attempts)
            self.attempts += 1
            self.retry.start(delay * 1000)
            self.status.emit(f'Bağlantı kesildi; {delay} saniye sonra yeniden denenecek ({self.attempts}/5). Mesaj otomatik tekrar gönderilmez.')
        elif self.desired:
            self.status.emit('Yeniden bağlantı sınırına ulaşıldı. Bağlan düğmesiyle tekrar deneyebilirsin; kayıtlı oturum silinmedi.')

    def logout(self):
        self.desired = False
        self.retry.stop()
        if not self.provider.ready:
            self.status.emit('Anahtarlıktan güvenli çıkış için önce Codex bağlantısını aç. Oturum silinmiş sayılmadı.')
            return
        self.provider.logout(self.disconnect)

    def disconnect(self):
        self.desired = False
        self.retry.stop()
        self.poll.stop()
        self.provider.close()
        self.provider.secret_socket = None
        if self.proxy.state() != QProcess.ProcessState.NotRunning:
            self.proxy.terminate()
            if not self.proxy.waitForFinished(500):
                self.proxy.kill()
                self.proxy.waitForFinished(500)
        if self.directory:
            self.directory.cleanup()
            self.directory = None
        self.changed.emit()
