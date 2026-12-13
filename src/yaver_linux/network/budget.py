"""Conservative request reservations; no queries, keys or response bodies persisted."""
from datetime import datetime,timezone,timedelta
import os
from pathlib import Path
import sqlite3
import stat
from threading import RLock
from .errors import ResearchError
from ..time_format import TURKEY_TZ


class SearchBudget:
    daily_limit=50
    monthly_limit=500

    def __init__(self,path=None,clock=None,task=None):
        self.path=Path(path) if path is not None else None
        self.clock=clock or (lambda:datetime.now(timezone.utc))
        self.task=task
        self.counts={};self.lock=RLock()

    def _periods(self):
        now=self.clock()
        periods=[(now.strftime('day:%Y-%m-%d'),self.daily_limit),
                 (now.strftime('month:%Y-%m'),self.monthly_limit)]
        if self.task is not None:
            name,limit=self.task
            periods.append(('task:'+name,limit))
        return periods

    def reserve(self):
        """Count uncertain/failed attempts too; cache hits never call this method."""
        periods=self._periods()
        with self.lock:
            if self.path is None:
                self._check([(period,self.counts.get(period,0),limit) for period,limit in periods])
                for period,_ in periods:self.counts[period]=self.counts.get(period,0)+1
                return
            connection=None
            try:
                self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
                fd=os.open(self.path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
                try:
                    info=os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_nlink!=1 or stat.S_IMODE(info.st_mode)!=0o600:
                        raise ValueError('Brave Search bütçe kaydının güvenli dosya izinleri doğrulanamadı; istek yapılmadı.')
                finally:os.close(fd)
                connection=sqlite3.connect(str(self.path),timeout=.25,isolation_level=None)
                connection.execute('BEGIN IMMEDIATE')
                connection.execute('CREATE TABLE IF NOT EXISTS usage (period TEXT PRIMARY KEY, used INTEGER NOT NULL)')
                rows=[]
                for period,limit in periods:
                    row=connection.execute('SELECT used FROM usage WHERE period=?',(period,)).fetchone()
                    rows.append((period,row[0] if row else 0,limit))
                self._check(rows)
                for period,used,_ in rows:
                    connection.execute('INSERT INTO usage VALUES (?,?) ON CONFLICT(period) DO UPDATE SET used=excluded.used',(period,used+1))
                connection.commit()
            except (OSError,sqlite3.Error):
                raise ValueError('Brave Search istek bütçesi kaydedilemedi; güvenlik için istek yapılmadı.') from None
            finally:
                if connection is not None:connection.close()

    def preflight(self):
        """Read counters without creating, reserving or resetting any quota."""
        rows=[]
        if self.path is None:
            rows=[(p,self.counts.get(p,0),limit) for p,limit in self._periods()]
        elif self.path.exists():
            c=sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True)
            try:
                for p,limit in self._periods():
                    row=c.execute('SELECT used FROM usage WHERE period=?',(p,)).fetchone()
                    rows.append((p,row[0] if row else 0,limit))
            finally:c.close()
        else:rows=[(p,0,limit) for p,limit in self._periods()]
        self._check(rows)

    def _check(self,rows):
        for period,used,limit in rows:
            if type(used) is not int or used<0:
                raise ValueError('Brave Search bütçe kaydı geçersiz; istek yapılmadı.')
            if used>=limit:
                if period.startswith('task:'):
                    raise ResearchError('task_budget',f'Canlı testin toplam arama bütçesi doldu ({used}/{limit}). Yeni arama yapılmadı.')
                interval='günlük' if period.startswith('day:') else 'aylık'
                now=self.clock().astimezone(timezone.utc)
                reset=(now+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0) if interval=='günlük' else (now.replace(day=28)+timedelta(days=4)).replace(day=1,hour=0,minute=0,second=0,microsecond=0)
                local=reset.astimezone(TURKEY_TZ)
                months=('Ocak','Şubat','Mart','Nisan','Mayıs','Haziran','Temmuz','Ağustos','Eylül','Ekim','Kasım','Aralık')
                date=f'{local.day} {months[local.month-1]} {local.year}'
                raise ResearchError('quota_daily' if interval=='günlük' else 'quota_monthly',f'Brave {interval} arama kotası doldu ({used}/{limit}). Yeni internet araştırması şu anda yapılamıyor. Kota {date} saat {local:%H.%M} itibarıyla yenilenecek.')
