"""Read-only, event-driven presentation of the existing local usage ledger."""
import os,sqlite3,stat
from pathlib import Path
from datetime import datetime,timezone,timedelta
from PySide6.QtCore import QCoreApplication,QEvent,QObject,QThread,Signal,Property,QFileSystemWatcher,QTimer
from .budget import SearchBudget
from ..time_format import TURKEY_TZ

def snapshot(path,now=None):
    now=now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)
    unknown={'known':False,'state':'unknown','daily':'Bilgi yok','monthly':'Bilgi yok','renewal':'Bilgi yok'}
    try:
        info=path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o600:return unknown
        c=sqlite3.connect(path.absolute().as_uri()+'?mode=ro',uri=True,timeout=.5)
        try:
            def used(period):
                row=c.execute('SELECT used FROM usage WHERE period=?',(period,)).fetchone();value=row[0] if row else 0
                if type(value) is not int or value<0:raise ValueError
                return value
            daily=used(now.strftime('day:%Y-%m-%d'));monthly=used(now.strftime('month:%Y-%m'))
        finally:c.close()
        day_limit=SearchBudget.daily_limit;month_limit=SearchBudget.monthly_limit
        monthly_full=monthly>=month_limit;daily_full=daily>=day_limit
        reset=(now.replace(day=28)+timedelta(days=4)).replace(day=1,hour=0,minute=0,second=0,microsecond=0) if monthly_full else (now+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)
        local=reset.astimezone(TURKEY_TZ);months=('Ocak','Şubat','Mart','Nisan','Mayıs','Haziran','Temmuz','Ağustos','Eylül','Ekim','Kasım','Aralık')
        return {'known':True,'state':'monthly_limit' if monthly_full else 'daily_limit' if daily_full else 'available','daily':f'{daily}/{day_limit}','monthly':f'{monthly}/{month_limit}','renewal':f'{local.day} {months[local.month-1]} {local.year}, {local:%H.%M}'}
    except (OSError,ValueError,sqlite3.Error):return unknown

class ReadComplete(QEvent):
    event_type = QEvent.Type(QEvent.registerEventType())

    def __init__(self, data):
        super().__init__(self.event_type)
        self.data = data


class Reader(QThread):
    def __init__(self, path, parent):
        super().__init__(parent)
        self.path = path
        self.receiver = parent

    def run(self):
        # A single posted event owns both result delivery and reader cleanup.
        # It cannot lose one of two queued Python signal connections.
        data = None
        try:
            data = snapshot(self.path)
        finally:
            QCoreApplication.postEvent(self.receiver, ReadComplete(data))


class BudgetStatus(QObject):
    changed=Signal()
    def __init__(self,path,parent=None):
        super().__init__(parent);self.path=Path(path);self.data={'known':False,'state':'unknown','daily':'Bilgi yok','monthly':'Bilgi yok','renewal':'Bilgi yok'};self.job=None;self.pending=False;self.closed=False;self._settle_sig=None;self._settle_retries=0
        self.watcher=QFileSystemWatcher(self);self.watcher.fileChanged.connect(self.refresh);self.watcher.directoryChanged.connect(self.refresh)
        if self.path.parent.is_dir():self.watcher.addPath(str(self.path.parent))
        self.reset_timer=QTimer(self);self.reset_timer.setSingleShot(True);self.reset_timer.timeout.connect(self.refresh)
        self.settle_timer=QTimer(self);self.settle_timer.setSingleShot(True);self.settle_timer.timeout.connect(self.refresh)
        self.refresh()
    @Property('QVariantMap',notify=changed)
    def status(self):return self.data
    def refresh(self,*_):
        if self.closed:return
        if self.job is not None:self.pending=True;return
        if not self.path.exists():
            self._settle_sig=None;self._settle_retries=0;self.settle_timer.stop()
            if self.path.parent.is_dir() and str(self.path.parent) not in self.watcher.directories():self.watcher.addPath(str(self.path.parent))
            self.update({'known':False,'state':'unknown','daily':'Bilgi yok','monthly':'Bilgi yok','renewal':'Bilgi yok'});return
        if self.path.is_file() and str(self.path) not in self.watcher.files():self.watcher.addPath(str(self.path))
        self.job=Reader(self.path,self);self.job.start()
    def update(self,data):
        if self.closed:return
        self.data=data;self.changed.emit()
        if data.get('known') and self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        now=datetime.now(timezone.utc);reset=(now+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)
        self.reset_timer.start(max(1,int((reset-now).total_seconds()*1000)))
    def customEvent(self, event):
        if event.type() != ReadComplete.event_type:
            return super().customEvent(event)
        if self.closed:
            return
        job = self.job
        job.wait()
        self.job = None
        job.deleteLater()
        if self.pending:
            self.pending = False
            self.refresh()
        elif event.data is not None:
            self.update(event.data)
            # One-shot settle re-read when a newly created ledger file is still finishing
            # CREATE TABLE / chmod(0o600) / commit during the initial directoryChanged event.
            if not event.data.get('known') and self.path.is_file():
                try:
                    st = self.path.lstat()
                    sig = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                except OSError:
                    sig = None
                if sig is not None and (sig != self._settle_sig or self._settle_retries < 6):
                    self._settle_sig = sig
                    self._settle_retries += 1
                    self.settle_timer.start(60)
            else:
                self._settle_sig = None
                self._settle_retries = 0

    def close(self):
        if self.closed:return
        self.closed=True
        self.reset_timer.stop();self.settle_timer.stop();self.pending=False
        # Close the inotify/socket notifier on its Qt owner thread. Blocking
        # signals alone leaves it active until Python's cyclic GC collects us.
        from shiboken6 import delete
        delete(self.watcher)
        if self.job:
            self.job.wait(3000)
            self.job=None
