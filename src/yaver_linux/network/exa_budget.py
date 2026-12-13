"""Local monthly estimates for Exa. No account, query, or key data is stored."""
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import stat
from threading import RLock

from .errors import ResearchError
from .exa import RATES_MILLS

MONTHLY_MILLS = 10_000
WARNING_MILLS = 8_000


class ExaBudget:
    provider = 'Exa'
    costs = RATES_MILLS

    def _limits(self):
        return MONTHLY_MILLS, WARNING_MILLS

    def __init__(self, path=None, clock=None):
        self.path = Path(path).absolute() if path is not None else None
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._memory = {}
        self._lock = RLock()

    def _month(self):
        return self.clock().astimezone(timezone.utc).strftime('%Y-%m')

    @staticmethod
    def _read(conn, month):
        return conn.execute('SELECT attempts, mills FROM exa_usage WHERE month = ?', (month,)).fetchone() or (0, 0)

    @staticmethod
    def _validate(info):
        if not (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600):
            raise ValueError('invalid_ledger')

    def _check(self, used, cost):
        if used + cost > self._limits()[0]:
            raise ResearchError('quota_monthly', f'{self.provider} yerel aylık tahmini kullanım sınırı doldu.')

    def reserve(self, mode):
        """Reserve before transport. A failed or interrupted HTTP attempt may be charged."""
        month = self._month()
        cost = self.costs[mode]
        with self._lock:
            if self.path is None:
                attempts, used = self._memory.get(month, (0, 0))
                self._check(used, cost)
                self._memory[month] = (attempts + 1, used + cost)
                return
            conn = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
                try:
                    self._validate(os.fstat(fd))
                finally:
                    os.close(fd)
                conn = sqlite3.connect(self.path, timeout=.25, isolation_level=None)
                conn.execute('BEGIN IMMEDIATE')
                conn.execute('CREATE TABLE IF NOT EXISTS exa_usage (month TEXT PRIMARY KEY, attempts INTEGER, mills INTEGER)')
                attempts, used = self._read(conn, month)
                self._check(used, cost)
                conn.execute('INSERT OR REPLACE INTO exa_usage VALUES (?, ?, ?)', (month, attempts + 1, used + cost))
                conn.commit()
            except ResearchError:
                raise
            except (OSError, ValueError, sqlite3.Error):
                raise ResearchError('quota_record', f'{self.provider} kullanım kaydı açılamadı. Koruma için istek gönderilmedi.') from None
            finally:
                if conn is not None:
                    conn.close()

    def status(self):
        month = self._month()
        attempts, used = 0, 0
        known = True
        conn = None
        try:
            if self.path is None:
                with self._lock:
                    attempts, used = self._memory.get(month, (0, 0))
            else:
                self._validate(self.path.lstat())
                conn = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=.25)
                attempts, used = self._read(conn, month)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, sqlite3.Error):
            known = False
        finally:
            if conn is not None:
                conn.close()
        return {'month': month, 'requests': attempts, 'estimatedDollars': used / 1000, 'known': known,
                'nearLimit': used >= self._limits()[1], 'serverVerified': False}
