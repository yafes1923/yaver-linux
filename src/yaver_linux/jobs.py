"""Bounded asynchronous subprocess jobs. User/model text never enters argv."""
import atexit
import json
import sys
import os
import signal
import weakref
from PySide6.QtCore import QCoreApplication, QObject, QProcess, QTimer, Signal, QProcessEnvironment
from pathlib import Path

_LIVE_WORKERS: weakref.WeakSet = weakref.WeakSet()


def _cleanup_live_workers():
    for worker in list(_LIVE_WORKERS):
        try:
            worker.close()
        except RuntimeError:
            pass


atexit.register(_cleanup_live_workers)


class JsonWorker(QObject):
    result = Signal(dict)
    errorResult = Signal(dict)
    failed = Signal(str)

    def __init__(self, module, parent=None, limit=12_000_000, command=None, *, one_shot=False, idle_ms=0):
        super().__init__(parent)
        self.module, self.limit = module, limit
        self.one_shot = one_shot
        self.command=command or [sys.executable, '-m', self.module]
        self.process = QProcess(self)
        environment=QProcessEnvironment.systemEnvironment()
        environment.insert('PYTHONPATH',str(Path(__file__).resolve().parents[1]))
        environment.insert('MALLOC_ARENA_MAX','2')
        self.process.setProcessEnvironment(environment)
        self._own_group=False
        if sys.platform=='linux' and hasattr(QProcess,'UnixProcessParameters'):
            parameters=QProcess.UnixProcessParameters()
            parameters.flags=QProcess.UnixProcessFlag.CreateNewSession
            self.process.setUnixProcessParameters(parameters)
            self._own_group=True
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.readyReadStandardError.connect(self.process.readAllStandardError)
        self.process.started.connect(self._started)
        self.process.errorOccurred.connect(self._error)
        self.process.finished.connect(self._finished)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self._fail('İşlem zaman aşımına uğradı.'))
        self.idle_timer = QTimer(self)
        self.idle_timer.setSingleShot(True)
        self.idle_timer.setInterval(idle_ms)
        self.idle_timer.timeout.connect(self._retire_idle)
        self.buffer = b''
        self.request = None
        self.busy = False
        self.cancelled = False
        self._closed = False
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.close)
        _LIVE_WORKERS.add(self)
        # Ensure our Python-level worker reaping ALWAYS runs BEFORE PySide6's C++ QCoreApplication teardown (LIFO atexit)
        atexit.unregister(_cleanup_live_workers)
        atexit.register(_cleanup_live_workers)

    def submit(self, request, timeout=90_000):
        if self.busy or self._closed:
            return False
        atexit.unregister(_cleanup_live_workers)
        atexit.register(_cleanup_live_workers)
        self.busy = True
        self.idle_timer.stop()
        self.cancelled = False
        self.buffer = b''
        self.request = request
        self.timer.start(timeout)
        if self.process.state() == QProcess.ProcessState.Running:
            self._started()
        else:
            self.process.start(self.command[0], self.command[1:])
        return True

    def _started(self):
        if self.request is not None and not self.cancelled:
            self.process.write((json.dumps(self.request) + '\n').encode())
            self.request = None

    def _read(self):
        data = bytes(self.process.readAllStandardOutput())
        if self.cancelled or not self.busy:
            return
        self.buffer += data
        if len(self.buffer) > self.limit:
            self._fail('İşlem çıktı sınırını aştı.')
            return
        if self.one_shot and self.process.state() != QProcess.ProcessState.NotRunning:
            return
        if b'\n' not in self.buffer:
            return
        line = self.buffer.split(b'\n', 1)[0]
        self.buffer = b''
        try:
            result = json.loads(line)
            if not isinstance(result, dict):
                raise ValueError
        except (ValueError, TypeError):
            self._fail('Sağlayıcı geçersiz yanıt döndürdü.')
            return
        self.timer.stop()
        self.busy = False
        if not self.one_shot and self.idle_timer.interval() > 0:
            self.idle_timer.start()
        if result.get('error'):
            self.errorResult.emit(result)
            self.failed.emit(str(result['error'])[:400])
        else:
            self.result.emit(result)

    def _error(self, *_):
        if self.busy and not self.cancelled:
            self._fail('Sağlayıcı süreci başlatılamadı veya kesildi.')

    def _finished(self, *_):
        if self.one_shot and self.busy and not self.cancelled:
            self._read()
            if self.process.state() != QProcess.ProcessState.NotRunning:
                return  # Result handler already submitted the next job.
        if self.busy and not self.cancelled:
            self._fail('Sağlayıcı yanıt vermeden kapandı.')

    def _fail(self, message):
        self.cancel()
        self.failed.emit(message)

    def _retire_idle(self):
        if not self._closed and not self.busy:
            self.cancel()

    @property
    def warm(self):
        """Its process runs, so what it loaded is already in memory."""
        return not self._closed and self.process.state() != QProcess.ProcessState.NotRunning

    def release_idle(self):
        """Retire a warm worker when its owning session has ended."""
        self._retire_idle()

    def _reap_process(self, wait_ms=500):
        try:
            from shiboken6 import isValid
            if not isValid(self) or not isValid(self.process):
                return
        except Exception:
            pass
        if self.process.state() != QProcess.ProcessState.NotRunning:
            pid = self.process.processId()
            if self._own_group and pid:
                try:
                    if os.getpgid(pid) == pid:
                        os.killpg(pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            self.process.kill()
            self.process.waitForFinished(wait_ms)

    def cancel(self):
        self.cancelled = True
        self.busy = False
        self.request = None
        self.buffer = b''
        try:
            from shiboken6 import isValid
            if isValid(self.timer):
                self.timer.stop()
            if isValid(self.idle_timer):
                self.idle_timer.stop()
        except Exception:
            pass
        self._reap_process(wait_ms=500)

    def close(self):
        """Reap owned children on application shutdown, disconnecting all signals cleanly."""
        if getattr(self, '_closed', False):
            return
        self._closed = True
        _LIVE_WORKERS.discard(self)
        app = QCoreApplication.instance()
        if app is not None:
            try:
                app.aboutToQuit.disconnect(self.close)
            except (RuntimeError, TypeError):
                pass
        try:
            from shiboken6 import isValid
            if isValid(self.process):
                for sig in (
                    self.process.readyReadStandardOutput,
                    self.process.readyReadStandardError,
                    self.process.started,
                    self.process.errorOccurred,
                    self.process.finished,
                ):
                    try:
                        sig.disconnect()
                    except (RuntimeError, TypeError):
                        pass
        except Exception:
            pass
        self.cancel()
        self._reap_process(wait_ms=2000)

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
