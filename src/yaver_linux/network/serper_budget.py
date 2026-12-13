"""Separate non-renewing credit tracker for Serper.dev (default 2,500 credits).

Distinguishes local tracked usage, uncertain failed/timed-out attempts, and
unverified server balance. Never stores queries, API keys, or response bodies.
"""
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import stat
from threading import RLock
from PySide6.QtCore import QFileSystemWatcher, QObject, Property, QThread, Signal

from ..security import redact
from .errors import ResearchError

DEFAULT_SERPER_CREDITS = 2500
BALANCE_SOURCE_NOTE = 'Yerel sayaç (Serper sunucu bakiyesi API üzerinden doğrulanamadı)'


def _safe_error(text):
    return redact(str(text or '')).strip()[:240]


def _default_state(total=DEFAULT_SERPER_CREDITS):
    return {
        'known': False,
        'state': 'unknown',
        'used': 0,
        'uncertain': 0,
        'total': total,
        'remaining': total,
        'lastUsed': '',
        'lastError': '',
        'serverExhausted': False,
        'serverVerified': False,
        'balanceSource': BALANCE_SOURCE_NOTE,
    }


class SerperBudget:
    """Non-renewing local credit ledger for Serper.dev."""

    default_credits = DEFAULT_SERPER_CREDITS

    def __init__(self, path=None, clock=None, total_credits=None):
        self.path = Path(path) if path is not None else None
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.total_credits = max(0, int(self.default_credits if total_credits is None else total_credits))
        self.lock = RLock()
        self._mem = {
            'total': self.total_credits,
            'used': 0,
            'uncertain': 0,
            'last_used': '',
            'last_error': '',
            'server_exhausted': 0,
        }

    def _open_rw(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
                raise ValueError('Serper kredi defterinin güvenli dosya izinleri doğrulanamadı; istek yapılmadı.')
        finally:
            os.close(fd)
        conn = sqlite3.connect(str(self.path), timeout=0.25, isolation_level=None)
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(
            'CREATE TABLE IF NOT EXISTS serper_ledger ('
            'id INTEGER PRIMARY KEY CHECK (id = 1), '
            'total INTEGER NOT NULL, '
            'used INTEGER NOT NULL, '
            'uncertain INTEGER NOT NULL, '
            'last_used TEXT NOT NULL, '
            'last_error TEXT NOT NULL, '
            'server_exhausted INTEGER NOT NULL DEFAULT 0'
            ')'
        )
        row = conn.execute(
            'SELECT total, used, uncertain, last_used, last_error, server_exhausted FROM serper_ledger WHERE id = 1'
        ).fetchone()
        if row is None:
            conn.execute(
                'INSERT INTO serper_ledger (id, total, used, uncertain, last_used, last_error, server_exhausted) '
                'VALUES (1, ?, 0, 0, "", "", 0)',
                (self.total_credits,),
            )
            row = (self.total_credits, 0, 0, '', '', 0)
        return conn, {
            'total': row[0],
            'used': row[1],
            'uncertain': row[2],
            'last_used': row[3],
            'last_error': row[4],
            'server_exhausted': row[5],
        }

    def _read_row(self):
        if self.path is None:
            return dict(self._mem)
        if not self.path.exists():
            return {
                'total': self.total_credits,
                'used': 0,
                'uncertain': 0,
                'last_used': '',
                'last_error': '',
                'server_exhausted': 0,
            }
        info = self.path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError('Serper kredi defteri izinleri geçersiz.')
        conn = sqlite3.connect(self.path.absolute().as_uri() + '?mode=ro', uri=True, timeout=0.1)
        try:
            row = conn.execute(
                'SELECT total, used, uncertain, last_used, last_error, server_exhausted FROM serper_ledger WHERE id = 1'
            ).fetchone()
            if row is None:
                return {
                    'total': self.total_credits,
                    'used': 0,
                    'uncertain': 0,
                    'last_used': '',
                    'last_error': '',
                    'server_exhausted': 0,
                }
            return {
                'total': row[0],
                'used': row[1],
                'uncertain': row[2],
                'last_used': row[3],
                'last_error': row[4],
                'server_exhausted': row[5],
            }
        finally:
            conn.close()

    @staticmethod
    def _validate(state):
        for field in ('total', 'used', 'uncertain'):
            if type(state[field]) is not int or state[field] < 0:
                raise ValueError('Serper kredi kaydı geçersiz; istek yapılmadı.')
        effective_used = state['used'] + state['uncertain']
        if state.get('server_exhausted') or effective_used >= state['total']:
            raise ResearchError(
                'quota',
                f"Serper kredi kotası doldu ({state['used']}/{state['total']} yerel sayaç"
                + (f", {state['uncertain']} belirsiz deneme" if state['uncertain'] else '')
                + '). Yeni Google (Serper) araması yapılamadı.',
            )

    def preflight(self):
        with self.lock:
            state = self._read_row()
            self._validate(state)

    def reserve_attempt(self):
        """Conservatively reserve 1 uncertain credit before network I/O."""
        stamp = self.clock().isoformat(timespec='seconds')
        with self.lock:
            if self.path is None:
                self._validate(self._mem)
                self._mem['uncertain'] += 1
                self._mem['last_used'] = stamp
                return
            conn = None
            try:
                conn, state = self._open_rw()
                self._validate(state)
                conn.execute(
                    'UPDATE serper_ledger SET uncertain = ?, last_used = ? WHERE id = 1',
                    (state['uncertain'] + 1, stamp),
                )
                conn.commit()
            except ResearchError:
                if conn is not None:
                    conn.rollback()
                raise
            except (OSError, sqlite3.Error):
                if conn is not None:
                    conn.rollback()
                raise ValueError('Serper kredi kaydı yazılamadı; güvenlik için istek yapılmadı.') from None
            finally:
                if conn is not None:
                    conn.close()

    def finalize(self, outcome, *, credits=1, error=''):
        """Reconcile a reserved attempt into confirmed, not_charged, exhausted, or uncertain."""
        clean_err = _safe_error(error)
        cost = max(1, int(credits)) if isinstance(credits, int) and credits > 0 else 1
        with self.lock:
            if self.path is None:
                self._apply_finalize(self._mem, outcome, cost, clean_err)
                return
            conn = None
            try:
                conn, state = self._open_rw()
                self._apply_finalize(state, outcome, cost, clean_err)
                conn.execute(
                    'UPDATE serper_ledger SET used = ?, uncertain = ?, last_error = ?, server_exhausted = ? WHERE id = 1',
                    (state['used'], state['uncertain'], state['last_error'], state['server_exhausted']),
                )
                conn.commit()
            except (OSError, sqlite3.Error, ValueError):
                if conn is not None:
                    conn.rollback()
            finally:
                if conn is not None:
                    conn.close()

    @staticmethod
    def _apply_finalize(state, outcome, cost, clean_err):
        if outcome == 'confirmed':
            state['uncertain'] = max(0, state['uncertain'] - 1)
            state['used'] += cost
            state['last_error'] = ''
            state['server_exhausted'] = 0
        elif outcome == 'not_charged':
            state['uncertain'] = max(0, state['uncertain'] - 1)
            if clean_err:
                state['last_error'] = clean_err
        elif outcome == 'exhausted':
            state['uncertain'] = max(0, state['uncertain'] - 1)
            state['server_exhausted'] = 1
            state['last_error'] = clean_err or 'Serper kredi kotası doldu.'
        else:
            # 'uncertain': leave uncertain_credits incremented; never guess billing on timeout/5xx.
            state['last_error'] = clean_err or 'Son istek sonucu belirsiz; kredi tüketimi doğrulanamadı.'


def serper_snapshot(path):
    """Read-only presentation snapshot of the Serper local credit ledger."""
    path = Path(path)
    unknown = _default_state()
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            return unknown
        conn = sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True, timeout=0.1)
        try:
            row = conn.execute(
                'SELECT total, used, uncertain, last_used, last_error, server_exhausted FROM serper_ledger WHERE id = 1'
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return unknown
        total, used, uncertain, last_used, last_error, server_exhausted = row
        if any(type(v) is not int or v < 0 for v in (total, used, uncertain)):
            return unknown
        remaining = max(0, total - used - uncertain)
        exhausted = bool(server_exhausted) or remaining <= 0
        return {
            'known': True,
            'state': 'exhausted' if exhausted else 'available',
            'used': used,
            'uncertain': uncertain,
            'total': total,
            'remaining': remaining,
            'lastUsed': str(last_used or ''),
            'lastError': str(last_error or ''),
            'serverExhausted': bool(server_exhausted),
            'serverVerified': False,
            'balanceSource': BALANCE_SOURCE_NOTE,
        }
    except (OSError, ValueError, sqlite3.Error):
        return unknown


class _SerperReader(QThread):
    value = Signal(dict)

    def __init__(self, path, parent):
        super().__init__(parent)
        self.path = path

    def run(self):
        self.value.emit(serper_snapshot(self.path))


class SerperBudgetStatus(QObject):
    """Event-driven read-only watcher for the Serper local credit ledger."""

    changed = Signal()

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = Path(path)
        self.data = _default_state()
        self.job = None
        self.pending = False
        self.closed = False
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self.refresh)
        self.watcher.directoryChanged.connect(self.refresh)
        if self.path.parent.is_dir():
            self.watcher.addPath(str(self.path.parent))
        self.refresh()

    @Property('QVariantMap', notify=changed)
    def status(self):
        return self.data

    def refresh(self, *_):
        if self.closed:
            return
        if not self.path.exists():
            if self.path.parent.is_dir() and str(self.path.parent) not in self.watcher.directories():
                self.watcher.addPath(str(self.path.parent))
            self.update(_default_state())
            return
        if self.job is not None:
            self.pending = True
            return
        if self.path.is_file() and str(self.path) not in self.watcher.files():
            self.watcher.addPath(str(self.path))
        if self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        self.job = _SerperReader(self.path, self)
        self.job.value.connect(self.update)
        self.job.finished.connect(self.done)
        self.job.start()

    def update(self, data):
        if self.closed:
            return
        self.data = data
        self.changed.emit()

    def done(self):
        job = self.job
        self.job = None
        if job:
            job.deleteLater()
        if self.pending:
            self.pending = False
            self.refresh()

    def close(self):
        if self.closed:
            return
        self.closed = True
        # Unregister the native notifier here, before cyclic GC can destroy it
        # from a worker thread.
        from shiboken6 import delete
        delete(self.watcher)
        self.pending = False
        if self.job:
            self.job.wait(3000)
            try:
                self.job.value.disconnect()
            except RuntimeError:
                pass
            try:
                self.job.finished.disconnect()
            except RuntimeError:
                pass
            self.job = None
